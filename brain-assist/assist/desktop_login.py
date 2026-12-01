# SPDX-License-Identifier: AGPL-3.0-only
"""Sign in ERI Desktop through the system browser (SPEC §208).

The desktop app cannot do a passkey login inside its embedded web view, so the
person signs in in the system browser (the normal web login, behind
oauth2-proxy) and the app receives the resulting session cookie:

  POST /v1/desktop/handoff   the signed-in BROWSER asks for a one-time ticket,
                             giving the S256 challenge of a verifier only the app knows
  POST /v1/desktop/claim     the APP trades `{ticket, verifier}` for the cookies

`handoff` is authenticated like the rest of the dashboard: the trusted-proxy
identity of an OIDC login (`identity_source == "oidc"`) AND the session cookie
itself in the `Cookie` header (oauth2-proxy's, forwarded by the dashboard's
nginx). Only the cookies whose name is an allowed session cookie are kept
(`DESKTOP_COOKIE_PREFIXES`, default `_oauth2_proxy,_oauth2_chat`; also their
`_0`, `_1`… split parts), never the other cookies of the browser.

`claim` is unauthenticated BY DESIGN: the app has no session yet. Possession of
the 256-bit ticket plus the verifier whose SHA-256 is the stored challenge is
the authentication. The ticket is burned on the FIRST attempt, right or wrong,
every refusal looks the same, it is rate limited per source address and
answered with `Cache-Control: no-store`. Neither tickets, verifiers nor cookie
values are ever logged.

Tickets live in this process's memory: they do not survive a restart (the
person just signs in again), and the container runs a single uvicorn worker.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Tuple

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import auth
from .errors import ApiError

log = logging.getLogger("brain-assist.desktop_login")
router = APIRouter(prefix="/v1/desktop")

TICKET_TTL_S = 90.0
PER_PERSON = 5            # outstanding (unclaimed, unexpired) tickets of one person
MAX_TICKETS = 200         # in the whole process: bounds memory
WINDOW_S = 60.0
CLAIM_PER_IP = 10
CLAIM_GLOBAL = 60
MAX_CLAIM_BODY = 2048
MAX_COOKIE_VALUE = 4096
DEFAULT_PREFIXES = "_oauth2_proxy,_oauth2_chat"
DEFAULT_MAX_AGE_HOURS = 720   # oauth2-proxy's --cookie-expire default (30 days)

# RFC 7636 S256: 32 random bytes, base64url without padding = 43 characters.
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
# RFC 6265 cookie-octet: no controls, space, double quote, comma, semicolon, backslash.
_COOKIE_VALUE = re.compile(r"^[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]+$")
_COOKIE_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_PREFIX_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")


@dataclass
class _Ticket:
    cookies: List[Tuple[str, str]]
    person: str
    challenge: str
    expires: float


_tickets: Dict[str, _Ticket] = {}
_by_ip: Dict[str, Deque[float]] = {}
_all: Deque[float] = deque()


def reset() -> None:
    _tickets.clear()
    _by_ip.clear()
    _all.clear()


def prefixes() -> Tuple[str, ...]:
    raw = os.environ.get("DESKTOP_COOKIE_PREFIXES")
    raw = DEFAULT_PREFIXES if raw is None else raw
    return tuple(p for p in (x.strip() for x in raw.split(",")) if _PREFIX_RE.match(p))


def max_age_s() -> int:
    try:
        h = float(os.environ.get("DESKTOP_COOKIE_MAX_AGE_HOURS") or DEFAULT_MAX_AGE_HOURS)
    except ValueError:
        h = DEFAULT_MAX_AGE_HOURS
    return int(min(max(h, 1.0), 24 * 365) * 3600)


def b64url_sha256(text: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(text.encode("ascii")).digest()).rstrip(b"=").decode()


def session_cookies(header: str, allowed: Tuple[str, ...]) -> List[Tuple[str, str]]:
    """The session cookies of a `Cookie` header: a name that IS an allowed
    prefix or `<prefix>_<n>` (oauth2-proxy splits a big session in `_0`, `_1`…;
    its `_csrf` cookie is deliberately not one). Parsed by hand (a malformed
    cookie must not hide the ones after it); values are validated as RFC 6265
    cookie-octets and capped; the first of a repeated name wins."""
    out: List[Tuple[str, str]] = []
    seen = set()
    for part in (header or "").split(";"):
        name, eq, value = part.strip().partition("=")
        if not eq or name in seen or not _COOKIE_NAME.match(name):
            continue
        if not any(name == p or re.fullmatch(re.escape(p) + r"_\d{1,2}", name) for p in allowed):
            continue
        if not value or len(value) > MAX_COOKIE_VALUE or not _COOKIE_VALUE.match(value):
            continue
        seen.add(name)
        out.append((name, value))
    return out


def _purge(now: float) -> None:
    for k in [k for k, t in _tickets.items() if t.expires <= now]:
        _tickets.pop(k, None)


def _limited(ip: str, now: float) -> bool:
    for q in (_all, _by_ip.setdefault(ip, deque())):
        while q and now - q[0] > WINDOW_S:
            q.popleft()
    if len(_all) >= CLAIM_GLOBAL or len(_by_ip[ip]) >= CLAIM_PER_IP:
        return True
    _all.append(now)
    _by_ip[ip].append(now)
    if len(_by_ip) > 1000:
        for k in [k for k, q in _by_ip.items() if not q]:
            _by_ip.pop(k, None)
    return False


def _no_store(payload: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(payload, status_code=status, headers={"Cache-Control": "no-store"})


class HandoffIn(BaseModel):
    challenge: str


@router.post("/handoff")
async def handoff(body: HandoffIn, request: Request):
    # Who: the OIDC web identity ONLY. `identity_source` is "oidc" just for the
    # login port of the dashboard; a bearer token (""), the LAN identity ("lan")
    # and a missing source are all refused here.
    p = await auth.principal_from_headers(request.headers)
    if p is None:
        raise ApiError(401, "auth.missing", "sign in on the web first")
    if p.identity_source != "oidc":
        raise ApiError(403, "desktop.web_only", "this needs a web login (OIDC), not a token or the LAN port")
    if not TOKEN_RE.match(body.challenge or ""):
        raise ApiError(400, "desktop.bad_challenge", "challenge must be 43 base64url characters (S256)")
    cookies = session_cookies(request.headers.get("cookie", ""), prefixes())
    if not cookies:
        raise ApiError(403, "desktop.no_session_cookie", "no session cookie in this request")
    person = p.speaker or p.user_id
    now = time.time()
    _purge(now)
    if len(_tickets) >= MAX_TICKETS or sum(1 for t in _tickets.values() if t.person == person) >= PER_PERSON:
        raise ApiError(429, "desktop.too_many", "too many pending sign-ins: wait a minute")
    ticket = secrets.token_urlsafe(32)          # 43 characters, 256 bits
    _tickets[ticket] = _Ticket(cookies, person, body.challenge, now + TICKET_TTL_S)
    log.info("desktop.handoff user=%s cookies=%d", person, len(cookies))
    return _no_store({"ticket": ticket, "expires_in": int(TICKET_TTL_S)})


def _refused() -> JSONResponse:
    # one answer for unknown, expired, used and wrong-verifier alike
    return _no_store({"error": {"code": "desktop.claim_refused", "message": "ticket refused"}}, 400)


@router.post("/claim")
async def claim(request: Request):
    ip = request.client.host if request.client else "?"
    now = time.time()
    if _limited(ip, time.monotonic()):
        return _no_store({"error": {"code": "desktop.rate_limited", "message": "too many attempts: wait a minute"}}, 429)
    raw = await request.body()
    try:
        data = json.loads(raw) if 0 < len(raw) <= MAX_CLAIM_BODY else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return _refused()
    ticket, verifier = data.get("ticket"), data.get("verifier")
    if not (isinstance(ticket, str) and isinstance(verifier, str)
            and TOKEN_RE.match(ticket) and TOKEN_RE.match(verifier)):
        return _refused()
    # Burn first, check after, with no await in between: a second attempt on
    # the same ticket (right or wrong) always finds nothing.
    t = _tickets.pop(ticket, None)
    if t is None or t.expires <= now:
        log.info("desktop.claim refused reason=%s", "unknown" if t is None else "expired")
        return _refused()
    if not hmac.compare_digest(b64url_sha256(verifier).encode(), t.challenge.encode()):
        log.warning("desktop.claim refused reason=verifier user=%s", t.person)
        return _refused()
    age = max_age_s()
    log.info("desktop.claim ok user=%s cookies=%d", t.person, len(t.cookies))
    out: dict = {"cookies": [{"name": n, "value": v, "max_age": age} for n, v in t.cookies]}
    from . import desktops
    dev = desktops.mint(t.person)          # None while DESKTOP_COMPUTER_ENABLED is off (the default)
    if dev is not None:
        out["device"] = dev                # the token is shown once; only its hash is stored
    return _no_store(out)
