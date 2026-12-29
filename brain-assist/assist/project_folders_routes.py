# SPDX-License-Identifier: MPL-2.0
"""Project folders API (SPEC §21.3), under `/v1/history` so the dashboard's
nginx already forwards it. Same authentication and visibility as the history:
a project of a shared account is reachable by its members, anything else 404.
Server folders (provider `local`, §21.10) exist only for their allowed owner."""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from . import project_folders as pf
from . import project_local as local
from . import spaces as spaces_mod
from .auth import Principal, require_principal
from .docstores import StoreError
from .errors import ApiError, body
from .history import service as svc

router = APIRouter(prefix="/v1/history")


def _who(p: Principal) -> Tuple[Optional[str], Optional[str]]:
    """(person, space_scope): in a work space the person is the speaker,
    space_scope is the work scope; in personal space both are None."""
    person = spaces_mod.person(p)
    space_id = spaces_mod.space_id(p)
    space_scope = p.user_id if space_id is not None else None
    return person, space_scope


async def _project(pid: str, p: Principal):
    acc = await svc.access(p)
    pr = svc.store().get_project(pid)
    if (pr is None or not acc.can_read(pr["owner"])
            or (acc.shared(pr["owner"]) and (pr.get("kind") or "user") != "user")
            or not svc.folder_visible(pr, acc)):          # SPEC §54.3
        raise ApiError(404, "history.project_not_found", "project not found")
    return pr, acc


@router.get("/folders")
async def folders(owner: Optional[str] = Query(None, max_length=64),
                  path: str = Query("/", max_length=500), q: str = Query("", max_length=120),
                  provider: str = Query(pf.PROVIDER, max_length=20),
                  p: Principal = Depends(require_principal)):
    """Folder picker: sub-folders of `path`, or a search below it. `providers`
    tells the client which sources this owner can pick from."""
    acc = await svc.access(p)
    person, space_scope = _who(p)
    o = (owner or "").strip().lower() or p.user_id
    if not acc.can_read(o):
        raise ApiError(403, "scope.denied", f"user '{o}' is not this profile nor one of its groups")
    prov = provider.strip().lower()
    if prov not in (pf.PROVIDER, pf.LOCAL):          # an ERI Files folder is not picked here (SPEC 1012)
        raise ApiError(422, "folders.provider_invalid", "unknown provider")
    path = pf.normalize_path(path)
    src = pf.source_owner(o, person, space_scope)
    conf = await pf.conf_for(src)
    providers: List[Dict[str, Any]] = [{"id": pf.PROVIDER, "configured": conf is not None}]
    if local.allowed(src, person):
        providers.append({"id": pf.LOCAL, "configured": True,
                          "roots": sorted(local.roots())})
    out: Dict[str, Any] = {"provider": prov, "configured": False, "owner": o, "path": path,
                           "parent": None if path == "/" else pf._parent(path), "folders": [],
                           "providers": providers}
    if prov == pf.LOCAL:
        if not local.allowed(src, person):
            return out
        out.update(configured=True, root="/")
        try:
            if q.strip():
                out["folders"] = await asyncio.to_thread(local.search_dirs, path, q.strip())
                out["query"] = q.strip()
            else:
                out["folders"] = await asyncio.to_thread(local.browse, path)
        except local.LocalError:
            raise ApiError(404, "folders.not_found", "folder not found")
        return out
    if conf is None:
        return out
    out["configured"] = True
    out["root"] = conf.display("/")
    try:
        if q.strip():
            out["folders"] = await pf.search(conf, path, q.strip())
            out["query"] = q.strip()
        else:
            items = await pf.browse(conf, path)
            if items is None:
                raise ApiError(404, "folders.not_found", "folder not found")
            out["folders"] = items
    except StoreError as e:
        raise pf.provider_error(e)
    return out


def _local_entry(e: local.LEntry) -> Dict[str, Any]:
    return {"name": e.name, "path": e.path, "is_dir": e.is_dir, "size": e.size,
            "mime": e.mime, "modified": e.modified, "link": None}


async def _conversation(cid: str, p: Principal) -> Dict[str, Any]:
    """A conversation as a folder scope (SPEC §21.11): its project's folders
    merged with its own, in its owner's account. Same visibility as the
    conversation itself (404 otherwise)."""
    conv, _acc = await svc.readable(cid, p)
    pr = svc.store().get_project(conv["project_id"]) if conv.get("project_id") else None
    if pr is not None and pr.get("owner") != conv.get("owner"):
        pr = None
    return pf.conversation_scope(conv, pr)


@router.get("/projects/{pid}/files")
async def project_files(pid: str, folder: int = Query(0, ge=0, le=20),
                        path: Optional[str] = Query(None, max_length=1000),
                        p: Principal = Depends(require_principal)):
    pr, _acc = await _project(pid, p)
    return await _files(pr, p, folder, path)


@router.get("/conversations/{cid}/files")
async def conversation_files(cid: str, folder: int = Query(0, ge=0, le=20),
                             path: Optional[str] = Query(None, max_length=1000),
                             p: Principal = Depends(require_principal)):
    return await _files(await _conversation(cid, p), p, folder, path)


async def _files(pr: Dict[str, Any], p: Principal, folder: int, path: Optional[str]):
    person, space_scope = _who(p)
    f = await pf.for_project(pr, p.user_id, person, space_scope)
    out = {"configured": True,
           "folders": [{"index": i, **x, "available": pf.usable(pr, x, p.user_id, person, space_scope)}
                       for i, x in enumerate(f.folders)],
           "folder": folder, "path": None, "entries": []}
    if not f.folders:
        out["configured"] = f.conf is not None
        return out
    fo = f.folder(folder)
    out["provider"] = fo["provider"]
    if fo["provider"] == pf.LOCAL:
        target = f.check(path, pf.LOCAL)[1] if path else fo["path"]
        if pf.inside(target, [fo]) is None:
            raise ApiError(404, "projects.path_outside", "path is not inside the project's folders")
        out["path"], out["link"] = target, None
        try:
            kids = await asyncio.to_thread(local.children, target)
        except local.LocalError:
            raise ApiError(404, "folders.not_found", "folder not found")
        out["entries"] = [_local_entry(e) for e in kids[:pf.API_LIST_MAX]]
        out["truncated"] = len(kids) > pf.API_LIST_MAX
        return out
    out["configured"] = f.conf is not None
    conf = f.require()
    target = f.check(path, pf.PROVIDER)[1] if path else fo["path"]
    out["path"] = target
    out["link"] = pf.link(conf, target, True)
    try:
        kids = await pf.children(conf, target)
        if kids is None:
            raise ApiError(404, "folders.not_found", "folder not found")
        href = await pf.folder_href(conf, target)
    except StoreError as e:
        raise pf.provider_error(e)
    shown = kids[:pf.API_LIST_MAX]
    idx = await pf.index_of(conf, pr["owner"], href, shown) if href else {}
    entries = []
    for e in shown:
        d = pf.public_entry(conf, e)
        if not e.is_dir:
            d["index"] = pf.index_status(e, idx.get(e.path))
        entries.append(d)
    out["entries"] = entries
    out["truncated"] = len(kids) > pf.API_LIST_MAX
    return out


@router.get("/projects/{pid}/files/preview")
async def preview(pid: str, path: str = Query(..., max_length=1000),
                  provider: Optional[str] = Query(None, max_length=20),
                  p: Principal = Depends(require_principal)):
    pr, _acc = await _project(pid, p)
    return await _preview(pr, p, path, provider)


@router.get("/conversations/{cid}/files/preview")
async def conversation_preview(cid: str, path: str = Query(..., max_length=1000),
                               provider: Optional[str] = Query(None, max_length=20),
                               p: Principal = Depends(require_principal)):
    return await _preview(await _conversation(cid, p), p, path, provider)


async def _preview(pr: Dict[str, Any], p: Principal, path: str, provider: Optional[str]):
    f = await pf.for_project(pr, p.user_id, *_who(p))
    fo, target = f.check(path, provider)
    c = pf.cfg()
    if fo["provider"] == pf.LOCAL:
        try:
            e, text = await asyncio.to_thread(local.text_of, target)
        except local.LocalError:
            raise ApiError(404, "projects.file_not_found", "file not found")
        except ApiError:
            e, text = await asyncio.to_thread(local.stat, target), None
        out = {"name": e.name, "path": target, "mime": e.mime, "size": e.size, "provider": pf.LOCAL,
               "kind": "text" if text else "other", "truncated": False, "link": None}
        if text:
            out["text"], out["truncated"] = text[:c["preview_chars"]], len(text) > c["preview_chars"]
        return out
    conf = f.require()
    try:
        meta = await pf.stat(conf, target)
        if meta is None or meta.is_dir:
            raise ApiError(404, "projects.file_not_found", "file not found")
        out = {"name": meta.name, "path": target, "mime": meta.mime, "size": meta.size,
               "kind": "other", "truncated": False, "link": pf.link(conf, target),
               "provider": pf.PROVIDER}
        ft = await pf.file_text(conf, pr["owner"], target, c["preview_chars"])
    except StoreError as e:
        raise pf.provider_error(e)
    out.update({"mime": ft.mime or meta.mime, "kind": pf.attachments.kind_of(ft.mime or meta.mime),
                "index": ft.index, "text_source": ft.source})
    if ft.text:
        out["text"] = ft.text[:c["preview_chars"]]
        out["truncated"] = len(ft.text) > c["preview_chars"]
        if out["kind"] == "other":
            out["kind"] = "text"
    if ft.pages:
        out["pages"] = ft.pages
    return out


@router.get("/projects/{pid}/files/raw")
async def raw(pid: str, path: str = Query(..., max_length=1000),
              provider: Optional[str] = Query(None, max_length=20),
              p: Principal = Depends(require_principal)):
    pr, _acc = await _project(pid, p)
    return await _raw(pr, p, path, provider)


@router.get("/conversations/{cid}/files/raw")
async def conversation_raw(cid: str, path: str = Query(..., max_length=1000),
                           provider: Optional[str] = Query(None, max_length=20),
                           p: Principal = Depends(require_principal)):
    return await _raw(await _conversation(cid, p), p, path, provider)


async def _raw(pr: Dict[str, Any], p: Principal, path: str, provider: Optional[str]):
    f = await pf.for_project(pr, p.user_id, *_who(p))
    fo, target = f.check(path, provider)
    c = pf.cfg()
    if fo["provider"] == pf.LOCAL:
        try:
            e, data = await asyncio.to_thread(local.read_bytes, target, int(local.cfg()["raw_max"]))
        except local.LocalError:
            raise ApiError(404, "projects.file_not_found", "file not found")
        name = e.name
    else:
        conf = f.require()
        try:
            meta = await pf.stat(conf, target)
            if meta is None or meta.is_dir:
                raise ApiError(404, "projects.file_not_found", "file not found")
            if meta.size > c["raw_max"]:
                raise ApiError(413, "projects.file_too_large", "file too large")
            _e, data = await pf.download(conf, target, c["raw_max"])
        except StoreError as e:
            raise pf.provider_error(e)
        name = meta.name
    mime = pf.attachments.sniff(data, None, name)
    inline = mime in pf.INLINE_MIME
    disp = "inline" if inline else "attachment"
    ascii_name = name.encode("ascii", "replace").decode().replace('"', "_")
    return Response(content=data, media_type=mime if inline else "application/octet-stream",
                    headers={"Content-Disposition":
                             f"{disp}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
                             "X-Content-Type-Options": "nosniff",
                             "Content-Security-Policy": "sandbox",
                             "Cache-Control": "private, no-store"})


@router.post("/projects/{pid}/reindex", status_code=202)
async def reindex(pid: str, p: Principal = Depends(require_principal)):
    pr, _acc = await _project(pid, p)
    return await _reindex(pr, p)


@router.post("/conversations/{cid}/reindex", status_code=202)
async def conversation_reindex(cid: str, p: Principal = Depends(require_principal)):
    return await _reindex(await _conversation(cid, p), p)


async def _reindex(pr: Dict[str, Any], p: Principal):
    f = await pf.for_project(pr, p.user_id, *_who(p))
    if not f.nc_folders:
        raise ApiError(409, "projects.no_folders", "this project has no Nextcloud folders")
    try:
        return pf.start_reindex(f)
    except pf.RateLimited as e:
        b = body(e.code, e.message)
        b["error"]["retry_after"] = e.retry_after
        return JSONResponse(b, status_code=429, headers={"Retry-After": str(e.retry_after)})


@router.get("/projects/{pid}/reindex")
async def reindex_status(pid: str, p: Principal = Depends(require_principal)):
    pr, _acc = await _project(pid, p)
    return pf.reindex_state(pr["id"])


@router.get("/conversations/{cid}/reindex")
async def conversation_reindex_status(cid: str, p: Principal = Depends(require_principal)):
    return pf.reindex_state((await _conversation(cid, p))["id"])


class SaveIn(BaseModel):
    # None = the project's first Nextcloud folder
    folder: Optional[int] = Field(None, ge=0, le=20)
    filename: Optional[str] = Field(None, max_length=120)
    dry_run: bool = False


@router.post("/conversations/{cid}/messages/{mid}/save-to-project")
async def save_to_project(cid: str, mid: str, req: SaveIn,
                          p: Principal = Depends(require_principal)):
    conv, _acc = await svc.readable(cid, p)
    m = svc.store().get_message(mid)
    if m is None or m["conversation_id"] != conv["id"]:
        raise ApiError(404, "history.message_not_found", "message not found")
    if m["role"] != "assistant" or not (m.get("content") or "").strip():
        raise ApiError(422, "projects.not_an_answer", "only an answer can be saved")
    # the project's folders and the conversation's own (SPEC §21.11)
    f = await pf.for_project(await _conversation(cid, p), p.user_id, *_who(p))
    if not f.nc_folders:
        raise ApiError(409, "projects.no_folders", "the conversation has no Nextcloud folders")
    res = await pf.save_answer(f, req.folder, req.filename, m["content"],
                               conv.get("title") or "", m.get("created_at") or time.time(),
                               req.dry_run)
    if req.dry_run:
        return res
    return JSONResponse(res, status_code=201)
