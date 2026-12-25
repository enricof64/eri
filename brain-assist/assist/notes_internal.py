# SPDX-License-Identifier: MPL-2.0
"""`/v1/notes/*` on ERI's own store (SPEC §243): the other half of `notes.py`.

`notes.py` serves Nextcloud (unchanged); for a person on the internal store each
route there hands over to a function here, which asks eri-brain-api
(`/v1/internal/notes/*`, the service credential, always with the person's
`user_id`) and answers in exactly the same shape: same fields, same headers
(`ETag`, `X-Notes-LastModified`, 304), same status codes and error codes, the
same 412 body carrying the current note. eri-brain-api owns the rules (validation,
versions, the trash, quotas, sniffing); this module only translates.
"""
from __future__ import annotations

import base64
from typing import Any, Dict, Optional

import httpx
from fastapi.responses import JSONResponse, Response

from . import brain, http, trash
from .errors import ApiError

TIMEOUT_S = 30.0


def _quoted(etag: str) -> str:
    e = (etag or "").strip()
    return e if (len(e) >= 2 and e[0] == e[-1] == '"') else f'"{e}"'


async def call(method: str, path: str, user: str, *, params: Optional[dict] = None, json: Any = None,
               content: Optional[bytes] = None, timeout: float = TIMEOUT_S) -> httpx.Response:
    """One call to eri-brain-api for `user`. Transport and server failures are 502/504 `notes.provider_error`.
    For a person on the `files` provider (SPEC 1001) the same call is answered by `notes_files`, in the same shape."""
    from . import notes_files          # here, not at the top: notes_files -> notes_markdown -> notes_internal would be a cycle
    if notes_files.bound(user):
        return await notes_files.handle(method, path, user, params=params, json=json, content=content)
    try:
        return await http.client().request(
            method, brain._m(f"/v1/internal/notes{path}"), params={**(params or {}), "user_id": user},
            json=json, content=content, headers=brain._h(), timeout=timeout)
    except httpx.TimeoutException:
        raise ApiError(504, "notes.timeout", "the notes store did not answer in time")
    except httpx.HTTPError as e:
        raise ApiError(502, "notes.provider_error", f"the notes store is unreachable ({type(e).__name__})")


def _fail(r: httpx.Response) -> Response:
    """eri-brain-api's own `{error:{code,message}, …}` answer, verbatim: it already speaks the public shape."""
    try:
        d = r.json()
    except ValueError:
        d = None
    if r.status_code < 500 and isinstance(d, dict) and isinstance(d.get("error"), dict):
        code = d["error"].get("code")
        if r.status_code == 403 and code == "notes.personal_only":
            raise ApiError(503, "notes.not_configured", "notes are personal: this profile has none")
        if r.status_code in (401, 403):
            raise ApiError(502, "notes.provider_error", "the notes store refused the service credential")
        return JSONResponse(d, status_code=r.status_code)
    if r.status_code in (401, 403):
        raise ApiError(502, "notes.provider_error", "the notes store refused the service credential")
    raise ApiError(502, "notes.provider_error", f"the notes store answered HTTP {r.status_code}")


def _with_etag(d: Dict[str, Any], status: int = 200) -> JSONResponse:
    res = JSONResponse(d, status_code=status)
    if d.get("etag"):
        res.headers["ETag"] = _quoted(d["etag"])
    return res


async def list_notes(user: str, prune_before: Optional[int], category: Optional[str], keep: str,
                     if_none_match: Optional[str]) -> Response:
    params: Dict[str, Any] = {}
    if prune_before:
        params["prune_before"] = prune_before
    if category is not None:
        params["category"] = category
    if keep:
        params["exclude"] = keep
    if if_none_match:
        params["if_none_match"] = if_none_match
    r = await call("GET", "", user, params=params)
    if r.status_code == 304:
        out = Response(status_code=304)
        if if_none_match:
            out.headers["ETag"] = if_none_match
        return out
    if r.status_code != 200:
        return _fail(r)
    d = r.json()
    res = JSONResponse({"notes": d["notes"], "last_modified": d.get("last_modified"), "etag": d.get("etag")})
    if d.get("etag"):
        res.headers["ETag"] = d["etag"]
    if d.get("last_modified") is not None:
        res.headers["X-Notes-LastModified"] = str(d["last_modified"])
    return res


async def categories(user: str) -> Response:
    r = await call("GET", "/categories", user)
    return JSONResponse(r.json()) if r.status_code == 200 else _fail(r)


async def get_note(user: str, note_id: str) -> Response:
    r = await call("GET", f"/{note_id}", user)
    return _with_etag(r.json()) if r.status_code == 200 else _fail(r)


async def create_note(user: str, payload: Dict[str, Any]) -> Response:
    r = await call("POST", "", user, json=payload)
    return _with_etag(r.json(), 201) if r.status_code == 201 else _fail(r)


async def update_note(user: str, note_id: str, payload: Dict[str, Any], etag: str) -> Response:
    r = await call("PUT", f"/{note_id}", user, params={"if_match": etag} if etag else None, json=payload)
    return _with_etag(r.json()) if r.status_code == 200 else _fail(r)


async def delete_note(user: str, note_id: str) -> Response:
    r = await call("DELETE", f"/{note_id}", user)
    return Response(status_code=204) if r.status_code == 204 else _fail(r)


# ── the trash ───────────────────────────────────────────────────────────────

def _days() -> dict:
    return {"retention_days": trash.retention_days()}


async def list_trash(user: str) -> Response:
    r = await call("GET", "/trash", user, params=_days())
    return JSONResponse(r.json()) if r.status_code == 200 else _fail(r)


async def restore(user: str, item: str) -> Response:
    r = await call("POST", f"/trash/{item}/restore", user, params=_days())
    return JSONResponse(r.json()) if r.status_code == 200 else _fail(r)


async def purge(user: str, item: str) -> Response:
    r = await call("DELETE", f"/trash/{item}", user, params=_days())
    return JSONResponse(r.json()) if r.status_code == 200 else _fail(r)


async def empty_trash(user: str) -> Response:
    r = await call("DELETE", "/trash", user)
    return JSONResponse(r.json()) if r.status_code == 200 else _fail(r)


# ── images and drawings ─────────────────────────────────────────────────────

async def add_image(user: str, note_id: str, raw: bytes, mime: str) -> Response:
    r = await call("POST", f"/{note_id}/attachments", user, params={"mime": mime}, content=raw, timeout=60.0)
    return JSONResponse(r.json(), status_code=201) if r.status_code == 201 else _fail(r)


async def save_drawing(user: str, note_id: str, png: bytes, ink: bytes) -> Response:
    r = await call("POST", f"/{note_id}/drawings", user, timeout=60.0,
                   json={"png": base64.b64encode(png).decode(), "ink": base64.b64encode(ink).decode()})
    return JSONResponse(r.json(), status_code=201) if r.status_code == 201 else _fail(r)


async def get_image(user: str, note_id: str, name: str) -> Response:
    r = await call("GET", f"/{note_id}/attachment", user, params={"name": name}, timeout=60.0)
    if r.status_code != 200:
        return _fail(r)
    return Response(content=r.content, media_type=r.headers.get("content-type", "application/octet-stream"),
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


async def get_drawing(user: str, note_id: str, name: str) -> Response:
    r = await call("GET", f"/{note_id}/drawing", user, params={"name": name})
    if r.status_code != 200:
        return _fail(r)
    return Response(content=r.content, media_type="application/json",
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})
