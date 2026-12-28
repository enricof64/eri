# SPDX-License-Identifier: MPL-2.0
"""`/c/*`: the PUBLIC guest page of a video call and its join API. Unauthenticated by design: the credential is the signed link.

Rules (the tests in `tests/test_video_calls.py` pin each):

- Everything answers 404 until `VIDEO_CALLS_ENABLED`; the host is checked first (`VIDEO_CALL_PUBLIC_HOST`), and `main` installs a
  guard so that on that host ONLY `/c/` exists. It must be a different host from the booking host.
- ONE page shell for every call id: it does not reveal whether a call exists. Validity is decided by `POST /c/api/join`.
- The link token travels in a POST body, never in a header or log line; the page strips `?t=` and `#key` from the address bar at
  once. The E2EE key lives in the URL fragment: the browser never sends it. This module never sees it, except in the recording
  start request the HOST's own page makes on purpose.
- Strict headers on every response (CSP allowing this origin plus the LiveKit address, no framing, no referrer, no indexing).
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from .. import clientip
from ..errors import ApiError, body as error_body
from . import service, settings, texts, tokens

router = APIRouter(prefix="/c")
HERE = os.path.dirname(os.path.abspath(__file__))
MAX_BODY = 8 * 1024
FILES = {"guest.js": "text/javascript", "guest.css": "text/css",
         "vendor/livekit-client.umd.js": "text/javascript", "vendor/livekit-client.e2ee.worker.js": "text/javascript"}


def _csp() -> str:
    lk = urlsplit(settings.livekit_url())
    origins = ""
    if lk.netloc:
        http = "https" if lk.scheme == "wss" else "http"
        origins = f" {lk.scheme}://{lk.netloc} {http}://{lk.netloc}"
    return ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob: mediastream:; "
            f"connect-src 'self'{origins}; worker-src 'self' blob:; form-action 'none'; frame-ancestors 'none'; base-uri 'none'")


def _hdrs(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    h = {"Content-Security-Policy": _csp(), "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
         "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store",
         "Permissions-Policy": "camera=(self), microphone=(self), display-capture=(self), geolocation=()"}
    h.update(extra or {})
    return h


def host_ok(request: Request) -> bool:
    if not settings.enabled():
        return False
    if settings.allow_any_host():
        return True
    want = settings.public_host()
    host = (request.headers.get("host") or "").lower().split(":", 1)[0]
    return bool(want) and host == want


def _not_found() -> Response:
    return PlainTextResponse("not found", status_code=404, headers=_hdrs())


def _json(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers=_hdrs())


def _err(e: ApiError) -> JSONResponse:
    return JSONResponse(error_body(e.code, e.message), status_code=e.status_code, headers=_hdrs())


def _lang(request: Request) -> str:
    return texts.pick(request.query_params.get("lang") or request.headers.get("accept-language"))


def _page(lang: str) -> HTMLResponse:
    bundle = json.dumps(texts.bundle(lang), ensure_ascii=False).replace("<", "\\u003c")
    doc = (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
           '<meta name="viewport" content="width=device-width, initial-scale=1">'
           '<meta name="robots" content="noindex, nofollow"><meta name="referrer" content="no-referrer">'
           f'<title>{texts.bundle(lang)["page_title"]}</title><link rel="stylesheet" href="/c/static/guest.css"></head>'
           '<body><main id="app" class="vc" aria-live="polite"></main>'
           f'<noscript><p class="vc-msg">{texts.bundle(lang)["e_nojs"]}</p></noscript>'
           f'<script type="application/json" id="i18n">{bundle}</script>'
           '<script src="/c/static/vendor/livekit-client.umd.js"></script><script src="/c/static/guest.js"></script></body></html>')
    return HTMLResponse(doc, headers=_hdrs())


_STATIC: Dict[str, bytes] = {}


def _static(name: str) -> bytes:
    if name not in _STATIC:
        with open(os.path.join(HERE, "static", name), "rb") as f:
            _STATIC[name] = f.read()
    return _STATIC[name]


@router.get("/static/{name:path}")
async def static_route(name: str, request: Request):
    if not host_ok(request) or name not in FILES:
        return _not_found()
    return Response(_static(name), media_type=FILES[name], headers=_hdrs({"Cache-Control": "public, max-age=300"}))


class JoinIn(BaseModel):
    t: str = Field(..., max_length=160)
    name: str = Field("", max_length=80)
    password: str = Field("", max_length=128)
    wait_id: str = Field("", max_length=40)


class RecIn(BaseModel):
    t: str = Field(..., max_length=160)
    action: str = Field(..., max_length=8)
    e2ee_key: Optional[str] = Field(None, max_length=64)
    indicator: Optional[bool] = None


@router.post("/api/join")
async def join_route(body: JoinIn, request: Request):
    if not host_ok(request):
        return _not_found()
    try:
        out = await service.join(body.t, clientip.client_ip(request), name=body.name, password=body.password, wait_id=body.wait_id)
    except ApiError as e:
        return _err(e)
    return _json(out, 202 if out.get("status") == "waiting" else 200)


@router.post("/api/recording")
async def recording_route(body: RecIn, request: Request):
    """The host's record button on the call page: only a HOST link token (kind `h`) is accepted."""
    if not host_ok(request):
        return _not_found()
    try:
        if not service.LIMITS.hit("rec", clientip.client_ip(request), 30, 60):
            raise ApiError(429, "call.rate_limited", "too many attempts")
        row, kind = service.check_link(body.t)
        if kind != "h":
            raise ApiError(403, "call.host_only", "only the host can do this")
        out = await service.recording(row["owner"], row["id"], body.action, key=body.e2ee_key, indicator=body.indicator, row=row)
    except ApiError as e:
        return _err(e)
    return _json(out)


@router.get("/{call_id}")
async def page_route(call_id: str, request: Request):
    if not host_ok(request) or not tokens.CALL_ID.match(call_id):
        return _not_found()
    return _page(_lang(request))


class HostGuard:
    """ASGI middleware. On the public call host ONLY `/c/` is served (everything else a plain 404, so a proxy mistake cannot
    expose the rest of brain-assist there); on any other host `/c/` is a 404 unless the dev switch is on. Caps the body of POSTs."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        host = next((v.decode("latin-1").lower().split(":", 1)[0] for k, v in scope.get("headers") or [] if k == b"host"), "")
        want = settings.public_host()
        on_public = bool(want) and host == want
        path = scope.get("path", "")
        is_c = path == "/c" or path.startswith("/c/")
        if scope["type"] == "websocket":
            if on_public:
                await receive()
                return await send(dict(type="websocket.close", code=1008))   # an ASGI message, not an ERI event
            return await self.app(scope, receive, send)
        if (on_public and not is_c) or (is_c and not on_public and not settings.allow_any_host()):
            return await PlainTextResponse("not found", status_code=404)(scope, receive, send)
        if is_c and scope["method"] in ("POST", "PUT", "PATCH"):
            seen = 0
            inner = receive

            async def limited():
                nonlocal seen
                msg = await inner()
                if msg["type"] == "http.request":
                    seen += len(msg.get("body", b""))
                    if seen > MAX_BODY:
                        return {"type": "http.request", "body": b"", "more_body": False}
                return msg
            return await self.app(scope, limited, send)
        return await self.app(scope, receive, send)
