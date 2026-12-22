# SPDX-License-Identifier: MPL-2.0
"""`POST /v1/files/session`: the person's ERI app token for a short-lived ERI Files token.

The long-lived ERI token (`sbmcp_*`) stays on the channel app <-> brain-assist and is never sent to the Files host. The app calls this
route with it and gets a compact signed assertion (Ed25519, the broker's key and JWKS) that the Files server verifies OFFLINE:

    {iss, aud: "eri-files", sub: <person>, dev: <device id>, rd: [readable scopes], wr: [writable scopes], iat, nbf, exp, jti}

with header `typ: eri-files-session+jwt`. It lives `FILES_SESSION_TTL_S` (default 600 s, 120..900). Refresh = call this again.

What it will not mint (each is a 403 with its own code, nothing is signed): a token narrowed to some capabilities or one project
(`require_principal` already refuses it: a chat-only token never becomes a Files session), the service credential `all` (no person to speak
for), a work-space request. `wr` is the person's own writable scopes (itself and the groups it belongs to): a reader grant never becomes
write. Revoking the ERI token stops new sessions at once; sessions already out live until `exp` (<= 15 minutes) unless the Files host is told
to deny the device (`POST /v1/files/auth/invalidate`).

A token narrowed with `capabilities: ["files"]` cannot get a session either (the general rule above): once an ERI Files host stops
accepting long-lived `sbmcp_` tokens, such a token has no way in and needs an `erif_` device token instead. A deliberate limit.

Rate limit: `FILES_SESSION_PER_MIN` (default 12) per person on top of the general per-user tier. Audit line: person, device id, expiry. Never the token.
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
import time
from collections import deque
from typing import Deque, Dict

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from brain_core import files_session as spec

from .auth import Principal, _bearer, require_principal
from .errors import ApiError
from .mcp_client import broker

log = logging.getLogger("brain-assist.files-session")
router = APIRouter()

_hits: Dict[str, Deque[float]] = {}


def reset() -> None:
    _hits.clear()


def ttl_s() -> int:
    try:
        return max(120, min(int(os.getenv("FILES_SESSION_TTL_S", "600")), spec.MAX_TTL_S))
    except ValueError:
        return 600


def _per_min() -> int:
    try:
        return max(1, int(os.getenv("FILES_SESSION_PER_MIN", "12")))
    except ValueError:
        return 12


def audience() -> str:
    return os.getenv("FILES_SESSION_AUDIENCE", spec.AUDIENCE).strip() or spec.AUDIENCE


def device_id(token: str) -> str:
    """A stable id of THIS app token (so one device can be denied), never the token itself."""
    return hashlib.sha256(b"eri-files-dev\0" + token.encode()).hexdigest()[:24]


def _limited(person: str, now: float) -> bool:
    q = _hits.setdefault(person, deque())
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= _per_min():
        return True
    q.append(now)
    if len(_hits) > 4096:
        for k in [k for k, v in _hits.items() if not v or now - v[-1] > 60]:
            _hits.pop(k, None)
    return False


def mint(p: Principal, token: str, now: float) -> dict:
    if p.unrestricted:
        raise ApiError(403, "files_session.no_person", "the service credential has no person: use a person's app token")
    if p.space is not None or p.shared_folder or p.project_agent is not None:
        raise ApiError(403, "files_session.not_personal", "a Files session is for the person, not for a space or an agent turn")
    readable = sorted({s for s in p.scopes if s})
    writable = sorted({s for s in p.writable_scopes() if s in readable})
    if not readable or p.user_id not in readable:
        raise ApiError(403, "files_session.no_scope", "token carries no scope for a person")
    ttl = ttl_s()
    claims = {"iss": spec.ISSUER, "aud": audience(), "sub": p.user_id, "dev": device_id(token),
              "rd": readable, "wr": writable, "iat": int(now), "nbf": int(now), "exp": int(now) + ttl,
              "jti": secrets.token_urlsafe(16)}
    return {"token": broker.sign(claims, typ=spec.TYP), "expires_at": claims["exp"], "expires_in": ttl, "sub": p.user_id}


@router.post("/v1/files/session")
async def files_session(request: Request, p: Principal = Depends(require_principal)):
    now = time.time()
    if _limited(p.user_id, now):
        raise ApiError(429, "files_session.rate_limited", "too many sessions: wait a minute")
    tok = _bearer(request.headers)
    if not tok:  # a trusted-proxy identity has no app token to bind a device to
        raise ApiError(403, "files_session.needs_app_token", "ask for a Files session with the app's ERI token")
    out = mint(p, tok, now)
    log.info("files session minted sub=%s dev=%s exp=%s", p.user_id, device_id(tok), out["expires_at"])
    return JSONResponse(out, headers={"Cache-Control": "no-store"})
