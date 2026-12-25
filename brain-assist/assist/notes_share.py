# SPDX-License-Identifier: MPL-2.0
"""Sharing one note (SPEC 1001, slice N3, first half): a note on the `files` provider is a file, so sharing it is a file-level grant of ERI Files.

    POST   /v1/notes/{id}/shares            {member, role: read|write}   grant on the note's `.md`, same role on `_attachments/<id>/`
    GET    /v1/notes/{id}/shares            who has it (direct grants and inherited ones, as the Files server lists them)
    DELETE /v1/notes/{id}/shares/{member}   stop sharing with that scope (idempotent)
    GET    /v1/notes/shared                 «Shared with me»: the notes other people gave me, read as me
    GET    /v1/notes/shared/{uid}           one of them, by its Files item id

Only the owner of the space manages grants: the Files server decides (403 for anybody else); this module never widens it. It is the PERSON's own
short-lived Files session that makes every call, never a service credential. `member` is a scope (a person, or `family`), as everywhere in Files.

The recipient's own notes are untouched: a shared note comes with the OWNER's id, which means nothing in the recipient's id space, so it is
addressed by its Files item id (`uid`), carries `owner`, and is `readonly` (`role` says what the grant allows; writing through a file grant is
not part of this slice). The recipient learns nothing else of the owner's space: no other note, folder or name.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import notes_backend, notes_files as nf
from .auth import Principal
from .errors import ApiError

router = APIRouter(prefix="/v1/notes")
ROLES = ("read", "write")
MEMBER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")      # the same shape ShareIn accepts: never `..`, `/` or an empty name


class ShareIn(BaseModel):
    member: str = Field(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    role: str = Field("read", pattern="^(read|write)$")


def _fail(e: nf.FilesErr) -> ApiError:
    if e.code in ("forbidden",) or e.status == 403:
        return ApiError(403, "notes.share_forbidden", "only the owner of the notes space can share a note")
    if e.status == 404:
        return ApiError(404, "notes.not_found", "note not found")
    return ApiError(502, "notes.provider_error", f"the notes space refused the request ({e.code})")


async def _owner_service(p: Principal) -> "nf.Service":
    b = await notes_backend.resolve(p)
    if b.kind != "files":
        raise ApiError(409, "notes.files_only", "sharing one note needs your notes in ERI Files (assist.notes_migrate --to files)")
    try:
        return await nf.open_service(p)
    except nf.NoteError as e:
        raise _api(e)


def _api(e: "nf.NoteError") -> ApiError:
    return ApiError(e.status, e.code, e.message)


def _live(svc: "nf.Service", note_id: str) -> "nf.Row":
    try:
        return svc._live(note_id)
    except nf.NoteError as e:
        raise _api(e)


async def _grant_path(io: "nf.FilesIO", uid: str, member: str, role: str | None) -> None:
    base = f"/v1/files/{io.space}/items/{uid}/members/{member}"
    r = await io.req("PUT", base, json={"role": role}) if role else await io.req("DELETE", base)
    if role is None and r.status_code == 404:
        return                                               # nothing to remove: the same end state
    if r.status_code in (401, 403):
        raise nf.FilesErr(403, "forbidden")
    io._ok(r)


async def _attachments_uid(svc: "nf.Service", nid: int, create: bool) -> str:
    if create:
        await svc.io.mkdirs([nf.ATTACH_DIR, str(nid)])
    root = next((k for k in await svc.io.children(svc.io.root) if k.get("is_dir") and k.get("name") == nf.ATTACH_DIR), None)
    d = next((k for k in await svc.io.children(str(root["id"])) if k.get("is_dir") and k.get("name") == str(nid)), None) if root else None
    return str(d["id"]) if d else ""


@router.post("/{note_id}/shares", status_code=200)
async def share(note_id: str, body: ShareIn, p: Principal = Depends(notes_backend.require_notes_principal)):
    svc = await _owner_service(p)
    if body.member == p.user_id:
        raise ApiError(422, "notes.invalid", "a note is already yours")
    async with svc.ix.lock:
        try:
            await svc.fresh()
        except nf.NoteError as e:
            raise _api(e)
        row = _live(svc, note_id)
        try:
            att = await _attachments_uid(svc, row.id, create=True)        # first, so a picture added later is shared too
            if att:
                await _grant_path(svc.io, att, body.member, body.role)
            await _grant_path(svc.io, row.uid, body.member, body.role)
        except nf.FilesErr as e:
            raise _fail(e)
    return {"note": row.id, "member": body.member, "role": body.role}


@router.get("/{note_id}/shares")
async def shares(note_id: str, p: Principal = Depends(notes_backend.require_notes_principal)):
    svc = await _owner_service(p)
    async with svc.ix.lock:
        try:
            await svc.fresh()
        except nf.NoteError as e:
            raise _api(e)
        row = _live(svc, note_id)
        r = await svc.io.req("GET", f"/v1/files/{svc.io.space}/items/{row.uid}/members")
        try:
            d = svc.io._ok(r).json()
        except nf.FilesErr as e:
            raise _fail(e)
    return {"note": row.id, "members": [{"member": m["member"], "role": m["role"]} for m in d.get("members") or []],
            "inherited": [{"member": m["member"], "role": m["role"], "from": m.get("from")} for m in d.get("inherited") or []]}


@router.delete("/{note_id}/shares/{member}", status_code=204)
async def unshare(note_id: str, member: str, p: Principal = Depends(notes_backend.require_notes_principal)):
    if not MEMBER_RE.match(member or ""):
        raise ApiError(422, "notes.invalid", "member is not a valid scope name")
    svc = await _owner_service(p)
    async with svc.ix.lock:
        try:
            await svc.fresh()
        except nf.NoteError as e:
            raise _api(e)
        row = _live(svc, note_id)
        try:
            await _grant_path(svc.io, row.uid, member.lower(), None)
            att = await _attachments_uid(svc, row.id, create=False)
            if att:
                await _grant_path(svc.io, att, member.lower(), None)
        except nf.FilesErr as e:
            raise _fail(e)


async def _recipient_io(p: Principal) -> "nf.FilesIO":
    from . import share_eri
    if not nf.configured():
        raise ApiError(503, "notes.not_configured", "ERI Files is not set up on this server")
    try:
        return nf.FilesIO(p.user_id, share_eri.session_token(p))
    except share_eri.ShareError:
        raise ApiError(503, "notes.not_configured", "this profile cannot reach ERI Files")


def _shared_note(entry: Dict[str, Any], raw: bytes) -> Dict[str, Any]:
    text = raw.decode("utf-8", "replace")
    fm, body = nf.md.parse_note(text)
    nid = int(fm.get("eri_id") or 0) if isinstance(fm.get("eri_id"), int) else 0
    stem = str(entry.get("name") or "")[:-3] if str(entry.get("name") or "").lower().endswith(".md") else str(entry.get("name") or "")
    return {"uid": entry["item"], "space": entry.get("space"), "owner": entry.get("owner"), "role": entry.get("role"),
            "readonly": True, "title": str(fm.get("title") or "") or stem, "category": str(fm.get("category") or ""),
            "content": nf.from_file_body(body, nid) if nid else body, "favorite": bool(fm.get("favorite")),
            "modified": nf.md._ts(fm.get("modified")) or 0}


@router.get("/shared")
async def shared_with_me(p: Principal = Depends(notes_backend.require_notes_principal)):
    io = await _recipient_io(p)
    r = await io.req("GET", "/v1/files/shared")
    if r.status_code == 404:
        return {"notes": []}                                  # folder sharing is off on this server: nothing is shared
    try:
        d = io._ok(r).json()
    except nf.FilesErr as e:
        raise _fail(e)
    out: List[Dict[str, Any]] = []
    for e in d.get("with_me") or []:
        if e.get("kind") != "file" or not str(e.get("name") or "").lower().endswith(".md") or not e.get("item"):
            continue
        g = await io.req("GET", f"/v1/files/{e['space']}/items/{e['item']}/content")
        if g.status_code != 200:
            continue                                          # revoked between the two calls: it is simply not there
        out.append(_shared_note(e, g.content))
    out.sort(key=lambda n: (-n["modified"], n["uid"]))
    return {"notes": out}


@router.get("/shared/{uid}")
async def shared_one(uid: str, p: Principal = Depends(notes_backend.require_notes_principal)):
    io = await _recipient_io(p)
    r = await io.req("GET", "/v1/files/shared")
    try:
        d = io._ok(r).json()
    except nf.FilesErr as e:
        raise _fail(e)
    e = next((x for x in d.get("with_me") or [] if x.get("item") == uid and x.get("kind") == "file"), None)
    if e is None:
        raise ApiError(404, "notes.not_found", "note not found")           # not shared with me, or not there: the same answer
    g = await io.req("GET", f"/v1/files/{e['space']}/items/{uid}/content")
    if g.status_code != 200:
        raise ApiError(404, "notes.not_found", "note not found")
    return _shared_note(e, g.content)
