# SPDX-License-Identifier: AGPL-3.0-only
"""`POST /v1/app/pair`: a phone exchanges a «Collega l'app» QR code for its token.

Multi-user audit 2026-10-11, finding 21. The QR no longer carries the token:
it carries a one-time code (5 minutes, single use) that mem0-api minted with
the token (mem0-api/app_pairing.py). The phone knows only this server, so
the exchange goes through here: no bearer (the phone has no token yet), the
code is the credential. This route only forwards it to mem0-api with the
service token and returns what comes back — it stores nothing.

Unauthenticated, so: strict format check before any upstream call, a small
per-IP and global rate limit (a code has 192 random bits; the limit is about
not being a free amplifier), one generic error for unknown/used/expired, and
`Cache-Control: no-store` on the answer.
"""
from __future__ import annotations

import re
import time
from collections import deque
from typing import Deque, Dict

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import brain
from .errors import ApiError

router = APIRouter()

CODE_RE = re.compile(r"^sbpair_[A-Za-z0-9_-]{16,128}$")
WINDOW_S = 60.0
PER_IP = 10
GLOBAL = 60

_by_ip: Dict[str, Deque[float]] = {}
_all: Deque[float] = deque()


def reset() -> None:
    _by_ip.clear()
    _all.clear()


def _limited(ip: str, now: float) -> bool:
    for q in (_all, _by_ip.setdefault(ip, deque())):
        while q and now - q[0] > WINDOW_S:
            q.popleft()
    if len(_all) >= GLOBAL or len(_by_ip[ip]) >= PER_IP:
        return True
    _all.append(now)
    _by_ip[ip].append(now)
    if len(_by_ip) > 1000:   # forget idle addresses
        for k in [k for k, q in _by_ip.items() if not q]:
            _by_ip.pop(k, None)
    return False


class PairIn(BaseModel):
    code: str


_INVALID = ("pairing.invalid", "pairing code unknown, already used or expired: create a new QR")


@router.post("/v1/app/pair")
async def app_pair(body: PairIn, request: Request):
    ip = request.client.host if request.client else "?"
    if _limited(ip, time.monotonic()):
        raise ApiError(429, "pairing.rate_limited", "too many attempts: wait a minute")
    code = (body.code or "").strip()
    if not CODE_RE.match(code):
        raise ApiError(404, *_INVALID)
    try:
        d = await brain._req("POST", brain._m("/v1/app-pairing/redeem"), json={"code": code}, timeout=10)
    except ApiError as e:
        if e.status_code in (404, 410):
            raise ApiError(404, *_INVALID)
        if e.status_code in (401, 403):
            # mem0-api refused OUR service token: a configuration problem, not the phone's.
            raise ApiError(502, "pairing.unavailable", "the server cannot redeem pairing codes right now")
        raise
    token = (d or {}).get("token") if isinstance(d, dict) else None
    if not token:
        raise ApiError(404, *_INVALID)
    return JSONResponse({"token": token, "name": d.get("name"), "label": d.get("label")},
                        headers={"Cache-Control": "no-store"})
