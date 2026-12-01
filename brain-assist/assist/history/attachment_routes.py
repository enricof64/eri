# SPDX-License-Identifier: AGPL-3.0-only
"""Open an attachment of a chat message (SPEC attachment viewer).

    GET  /v1/history/attachments/{id}[?variant=thumb][&disposition=inline|attachment]
    POST /v1/history/attachments/{id}/link   -> {url, expires_at}  (short-lived signed URL)
    GET  /v1/history/attachments/{id}/signed?variant=&disposition=&exp=&sig=

Authorisation is the conversation's: the attachment row names its
conversation and `svc.readable` decides (own chats, shared accounts, work
spaces and projects). Anything unreadable, missing or not stored answers 404,
never 403. The type served comes from an allow-list keyed by the type
SNIFFED at upload (`attachment_files.policy`), never from the client's label.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
import urllib.parse
from typing import Any, Dict, Iterator, Optional, Tuple

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response, StreamingResponse

from .. import attachment_files as af
from ..attachments import safe_filename
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import service as svc

router = APIRouter(prefix="/v1/history")
_CHUNK = 64 * 1024


def _nf() -> ApiError:
    return ApiError(404, "attachment.not_found", "attachment not found")


def _row(aid: str) -> Dict[str, Any]:
    if not af.ID_RE.fullmatch(aid or ""):
        raise _nf()
    r = svc.store().attachment(aid)
    if not r or not r.get("stored"):
        raise _nf()
    return r


def _disposition(kind: str, name: str) -> str:
    quoted = urllib.parse.quote(name, safe="")
    if quoted == name:
        return f'{kind}; filename="{name}"'
    ascii_name = re.sub(r"[^A-Za-z0-9._ -]", "_", name) or "file"
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quoted}"


def _stream(fd: int, start: int, length: int) -> Iterator[bytes]:
    with os.fdopen(fd, "rb") as f:
        f.seek(start)
        left = length
        while left > 0:
            chunk = f.read(min(_CHUNK, left))
            if not chunk:
                return
            left -= len(chunk)
            yield chunk


def _range(header: str, size: int) -> Optional[Tuple[int, int]]:
    """Single `bytes=a-b` / `a-` / `-n`; None = no (usable) Range; ApiError 416 when unsatisfiable."""
    m = re.fullmatch(r"\s*bytes=(\d*)-(\d*)\s*", header or "")
    if not m or (m.group(1) == "" and m.group(2) == ""):
        return None
    if m.group(1) == "":
        n = int(m.group(2))
        if n == 0:
            raise ApiError(416, "range.invalid", "range not satisfiable")
        return max(0, size - n), size - 1
    a = int(m.group(1))
    b = int(m.group(2)) if m.group(2) else size - 1
    if a >= size or a > b:
        raise ApiError(416, "range.invalid", "range not satisfiable")
    return a, min(b, size - 1)


def serve(row: Dict[str, Any], variant: str, disposition: str, range_header: str,
          cross_origin: bool = False, thumb_got: Optional[Tuple[int, int]] = None) -> Response:
    thumb = variant == "thumb"
    pol = af.policy(row.get("mime") or "")
    name = safe_filename(row.get("name"))
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300",
               "Accept-Ranges": "bytes", "Cross-Origin-Resource-Policy": "cross-origin" if cross_origin else "same-origin",
               "Referrer-Policy": "no-referrer"}
    if thumb:
        if not row.get("thumb"):
            raise _nf()
        got = thumb_got
        if not got:
            raise _nf()
        media, inline, sandbox = "image/webp", True, True
        name = os.path.splitext(name)[0] + ".webp"
    else:
        got = af.open_fd(row["id"])
        if not got:
            raise _nf()
        media, sandbox = pol["serve"], pol["sandbox"]
        # PDFs, images and media open in place by default; text only when asked
        # (and then as text/plain: HTML/SVG/XML are never served as themselves);
        # everything else is a download.
        if pol["as_text"]:
            inline = disposition == "inline"
        else:
            inline = pol["inline"] and disposition != "attachment"
    fd, size = got
    headers["Content-Disposition"] = _disposition("inline" if inline else "attachment", name)
    if sandbox:
        headers["Content-Security-Policy"] = ("sandbox; default-src 'none'; img-src 'self'; media-src 'self'; "
                                                  "style-src 'unsafe-inline'")
    else:       # the browser's own PDF viewer needs plugin content, and no framing by others
        headers["Content-Security-Policy"] = "default-src 'none'; object-src 'self'; frame-ancestors 'self'"
    try:
        rng = _range(range_header, size)
    except ApiError:
        os.close(fd)
        return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})
    if rng is None:
        headers["Content-Length"] = str(size)
        return StreamingResponse(_stream(fd, 0, size), media_type=media, headers=headers)
    a, b = rng
    headers["Content-Range"] = f"bytes {a}-{b}/{size}"
    headers["Content-Length"] = str(b - a + 1)
    return StreamingResponse(_stream(fd, a, b - a + 1), status_code=206, media_type=media, headers=headers)


def _check(variant: str, disposition: str) -> None:
    if variant not in ("original", "thumb") or disposition not in ("", "inline", "attachment"):
        raise ApiError(422, "attachment.param", "bad variant or disposition")


def _limit(who: str, limit: Optional[int] = None) -> None:
    if not af.rate_ok(who, limit):
        raise ApiError(429, "attachment.rate_limited", "too many requests, slow down")


@router.get("/attachments/{aid}")
async def get_attachment(aid: str, request: Request, variant: str = "original",
                         disposition: str = "", p: Principal = Depends(require_principal)):
    _check(variant, disposition)
    _limit(p.user_id)
    r = _row(aid)
    await svc.readable(r["conversation_id"], p)        # 404 when the person cannot read the chat
    got = await asyncio.to_thread(af.thumb, aid) if variant == "thumb" and r.get("thumb") else None
    return serve(r, variant, disposition, request.headers.get("range", ""), thumb_got=got)


@router.post("/attachments/{aid}/link")
async def make_link(aid: str, variant: str = "original", disposition: str = "",
                    p: Principal = Depends(require_principal)):
    """A signed URL for clients that cannot send the Authorization header
    (WebView, `<video>`, PDF viewer, share sheet). Valid `LINK_TTL_S`."""
    _check(variant, disposition)
    _limit(p.user_id, 120)
    r = _row(aid)
    await svc.readable(r["conversation_id"], p)
    exp = int(time.time()) + af.LINK_TTL_S
    q = urllib.parse.urlencode({"variant": variant, "disposition": disposition, "exp": exp,
                                "sig": af.sign(aid, variant, exp, disposition)})
    return {"url": f"/v1/history/attachments/{aid}/signed?{q}", "expires_at": exp}


@router.get("/attachments/{aid}/signed")
async def get_signed(aid: str, request: Request, variant: str = "original", disposition: str = "",
                     exp: int = Query(...), sig: str = Query(...)):
    _check(variant, disposition)
    if not af.verify(aid, variant, exp, disposition, sig):
        raise _nf()
    _limit("sig:" + aid)
    r = _row(aid)
    conv = svc.store().get_conversation(r["conversation_id"])
    if not conv or conv.get("deleted_at"):      # trashed after the link was made
        raise _nf()
    got = await asyncio.to_thread(af.thumb, aid) if variant == "thumb" and r.get("thumb") else None
    # a capability URL for native players, WebViews and viewers: CORP must not block them
    return serve(r, variant, disposition, request.headers.get("range", ""), cross_origin=True, thumb_got=got)
