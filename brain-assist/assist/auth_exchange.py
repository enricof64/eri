# SPDX-License-Identifier: MPL-2.0
"""Sign in with an identity provider, from the apps and the CLI (SPEC §94).

  GET  /v1/auth/providers  which providers this server accepts (public)
  POST /v1/auth/exchange   provider id_token -> the device's `sbmcp_` token
  POST /v1/auth/logout     revoke the calling device token

The device signs in at the provider (device grant in the CLI, authorization
code + PKCE in the apps) and sends the `id_token` here ONCE. It is verified
and mapped to one ERI user by assist/auth_providers.py (fail closed), then
eri-brain-api mints the same token «Collega l'app» gives (scope @me, 365 days,
`app-<user>-<device>`), so it shows up in the person's «Telefoni collegati».
Nothing of the provider is stored; no token is logged.

Public routes, so: strict input checks before any upstream call, the same
per-IP and global rate limit as /v1/app/pair, `Cache-Control: no-store`.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import time
import unicodedata
from collections import deque
from typing import Deque, Dict, Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import auth, auth_providers, brain, clientip
from .errors import ApiError

log = logging.getLogger("brain-assist.auth_exchange")
router = APIRouter()

WINDOW_S = 60.0
PER_IP = 10
GLOBAL = 60
TOKEN_DAYS = 365
APPS = ("brain", "chat", "notes", "tasks", "finance", "mail", "cli")

_by_ip: Dict[str, Deque[float]] = {}
_all: Deque[float] = deque()


def reset() -> None:
    _by_ip.clear()
    _all.clear()


def _limited(ip: str, now: float) -> bool:
    clientip.prune(_by_ip, now, WINDOW_S)
    for q in (_all, _by_ip.setdefault(ip, deque())):
        while q and now - q[0] > WINDOW_S:
            q.popleft()
    if len(_all) >= GLOBAL or len(_by_ip[ip]) >= PER_IP:
        return True
    _all.append(now)
    _by_ip[ip].append(now)
    return False


class DeviceIn(BaseModel):
    kind: str = "app"
    name: str = ""
    app: Optional[str] = None


class ExchangeIn(BaseModel):
    provider: str
    id_token: Optional[str] = None
    nonce: Optional[str] = None
    #: a TOTP or recovery code, only when the server's second-factor policy asks for one (403 auth.second_factor_required)
    second_factor: Optional[str] = None
    device: DeviceIn = DeviceIn()


def slug(text: str, limit: int = 24) -> str:
    """`Pixel 9` -> `pixel-9`: what mcp_tokens.name accepts."""
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:limit].strip("-") or "device"


def token_name(user_id: str, kind: str, device: str) -> str:
    base = f"app-{user_id}-" + ("eri-cli-" if kind == "cli" else "")
    return (base + slug(device, max(8, 60 - len(base))))[:60].rstrip("-")


@router.get("/v1/auth/providers")
async def list_providers():
    out = []
    for p in auth_providers.providers():
        item = p.public()
        if p.type == "oidc":
            d = await auth_providers.discovery(p)
            for k in ("authorization_endpoint", "token_endpoint", "device_authorization_endpoint"):
                if d.get(k):
                    item[k] = d[k]
        out.append(item)
    return JSONResponse({"providers": out, "default": out[0]["id"] if out else None},
                        headers={"Cache-Control": "public, max-age=300"})


# `amr` values (RFC 8176) that name a second factor or a phishing-resistant method; the same list as
# brain_core.auth.second_factor.DEFAULT_TRUSTED_AMR (that package is not part of this image)
DEFAULT_TRUSTED_AMR = frozenset({"mfa", "otp", "hwk", "fido", "pop", "sc"})


def idp_second_factor(claims: Dict) -> str:
    """`strong` when the VERIFIED id_token proves a second factor (amr / acr), else `unknown`. A missing claim is never a pass.
    ERI_2FA_TRUSTED_AMR / ERI_2FA_TRUSTED_ACR (comma separated) override the defaults."""
    amr_ok = {x.strip() for x in (os.getenv("ERI_2FA_TRUSTED_AMR") or "").split(",") if x.strip()} or DEFAULT_TRUSTED_AMR
    acr_ok = {x.strip() for x in (os.getenv("ERI_2FA_TRUSTED_ACR") or "").split(",") if x.strip()}
    amr = claims.get("amr")
    amr = [amr] if isinstance(amr, str) else (amr if isinstance(amr, list) else [])
    acr = str(claims.get("acr") or "")
    return "strong" if (set(map(str, amr)) & amr_ok) or (acr and acr in acr_ok) else "unknown"


async def _second_factor_gate(uid: str, claims: Dict, code: Optional[str], provider: str, tag: str) -> None:
    """Ask eri-brain-api whether the person's sign-in satisfies the second-factor policy (default off: always yes).
    A server without the route (older eri-brain-api) answers 404: no policy to apply."""
    strong = idp_second_factor(claims) == "strong"
    try:
        d = await brain._req("POST", brain._m("/v1/internal/2fa/gate"), timeout=10,
                             json={"user_id": uid, "idp_strong": strong, "code": (code or "").strip() or None})
    except ApiError as e:
        if e.status_code in (404, 405, 422) and e.code != "upstream.unreachable":
            return
        raise ApiError(503, "auth.unavailable", "the server cannot sign you in right now")
    if isinstance(d, dict) and d.get("allowed") is False:
        reason = str(d.get("reason") or "")
        log.warning("auth.exchange second factor refused provider=%s sub=%s user=%s reason=%s", provider, tag, uid, reason)
        if reason == "locked":
            raise ApiError(429, "auth.second_factor_locked", "too many wrong codes: wait and retry")
        if reason == "bad_code":
            raise ApiError(403, "auth.second_factor_bad", "wrong code")
        if d.get("enrolled"):
            raise ApiError(403, "auth.second_factor_required", "send the code of your second factor as `second_factor`")
        raise ApiError(403, "auth.second_factor_enrol", "enrol a second factor in the web settings first, then sign in again")
    if isinstance(d, dict) and d.get("reason") not in (None, "not_required"):
        log.info("auth.exchange second factor ok provider=%s sub=%s user=%s via=%s", provider, tag, uid, d.get("reason"))


@router.post("/v1/auth/exchange")
async def exchange(body: ExchangeIn, request: Request):
    ip = clientip.client_ip(request)
    if _limited(ip, time.monotonic()):
        raise ApiError(429, "auth.rate_limited", "too many attempts: wait a minute")
    p = auth_providers.get(body.provider)
    if p is None:
        raise ApiError(404, "auth.provider_unknown", "this server does not accept that provider")
    kind = (body.device.kind or "app").strip().lower()
    app = (body.device.app or ("cli" if kind == "cli" else "brain")).strip().lower()
    if kind not in ("app", "cli") or app not in APPS or len(body.device.name or "") > 120:
        raise ApiError(400, "auth.bad_request", "device: kind app|cli, app brain|chat|notes|tasks|finance|mail|cli")
    if p.type == "oidc" and not (body.id_token or "").strip():
        raise ApiError(400, "auth.bad_request", "id_token is required")
    claims = await auth_providers.verify(p, body.model_dump())
    tag = auth_providers.sub_tag(claims)
    try:
        uid = await auth_providers.map_user(p, claims)
    except ApiError as e:
        log.warning("auth.exchange refused provider=%s sub=%s reason=%s", p.id, tag, e.code)
        raise
    await _second_factor_gate(uid, claims, body.second_factor, p.id, tag)
    device = (body.device.name or "").strip() or ("terminal" if kind == "cli" else "phone")
    name = token_name(uid, kind, device)
    try:
        d = await brain._req("POST", brain._m("/v1/app-login/mint"), timeout=10, json={
            "user_id": uid, "name": name, "provider": p.id, "expires_days": TOKEN_DAYS,
            "label": device[:60]})
    except ApiError as e:
        if e.status_code in (403, 404, 422) and e.code != "upstream.unreachable":
            # eri-brain-api: not a registered, active, human user (or our service
            # credential is refused): nothing minted, the same answer.
            log.warning("auth.exchange mint refused provider=%s sub=%s user=%s http=%s",
                        p.id, tag, uid, e.status_code)
            raise ApiError(403, "auth.identity_unknown", "this account is not linked to an ERI user")
        raise ApiError(503, "auth.unavailable", "the server cannot sign you in right now")
    token = (d or {}).get("token") if isinstance(d, dict) else None
    if not token:
        raise ApiError(503, "auth.unavailable", "the server cannot sign you in right now")
    reg = await brain.registry()
    disp = ((reg.get("users") or {}).get(uid) or {}).get("display_name") or uid.capitalize()
    log.info("auth.exchange ok provider=%s sub=%s user=%s token=%s", p.id, tag, uid, d.get("name"))
    return JSONResponse({"token": token, "name": d.get("name"), "user_id": uid,
                         "label": f"{disp} · {device[:40]}", "expires_at": d.get("expires_at")},
                        headers={"Cache-Control": "no-store"})


@router.post("/v1/auth/logout")
async def logout(request: Request):
    tok = auth._bearer(request.headers)
    auth.set_peer(request)
    p = await auth.verify_token(tok)     # 401 when missing/invalid: nothing to revoke
    h = hashlib.sha256(tok.encode()).hexdigest()
    try:
        d = await brain._req("POST", brain._m("/v1/app-login/revoke"), json={"token_hash": h}, timeout=10)
    except ApiError as e:
        if e.status_code == 404:
            d = {"revoked": None}
        else:
            raise ApiError(503, "auth.unavailable", "the server cannot revoke the token right now")
    auth._cache.pop(h, None)
    log.info("auth.logout user=%s token=%s", p.user_id, p.token_name)
    return JSONResponse({"revoked": (d or {}).get("revoked")}, headers={"Cache-Control": "no-store"})
