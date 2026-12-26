# SPDX-License-Identifier: MPL-2.0
"""The settings page of ERI Search: an administrator's window on the gateway's admin API (docs/operate/eri-search.md).

Off unless `ERI_SEARCH_URL` and `ERI_SEARCH_ADMIN_TOKEN` are both set (404 `search_gateway.off`). Administrator only, from the
dashboard (`web:<user>`), never with a token. This module forwards a small, fixed set of calls; the gateway validates every change
and refuses a URL, a listen address or a key value. Keys are shown by NAME only (`BRAVE_API_KEY`, present or not); nothing here
reads, stores or logs a key value, and the admin token is never returned or logged. A new client token's value is returned once,
to the administrator who asked for it.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import httpx
from fastapi import APIRouter, Body, Depends

from . import authz, http
from .auth import Principal, require_principal
from .config import settings
from .errors import ApiError

log = logging.getLogger("brain-assist.search_gateway")
router = APIRouter(prefix="/v1/app/search/gateway")
TIMEOUT_S = 10.0


async def _admin(p: Principal) -> Any:
    s = settings()
    if not (s.eri_search_url and s.eri_search_admin_token):
        raise ApiError(404, "search_gateway.off", "ERI Search is not configured on this installation")
    if p.unrestricted or p.token_name != f"web:{p.user_id}":
        raise ApiError(403, "search_gateway.web_only", "the search settings can only be changed from the dashboard, not with a token")
    if not await authz.is_admin(p):
        raise ApiError(403, "search_gateway.admin_only", "only an administrator changes the search settings")
    return s


async def _call(s: Any, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
    try:
        r = await http.client().request(
            method, f"{s.eri_search_url}{path}", timeout=TIMEOUT_S, json=body,
            headers={"Authorization": f"Bearer {s.eri_search_admin_token}"})
    except (httpx.HTTPError, OSError) as e:
        log.warning("search gateway admin error=%s", type(e).__name__)
        raise ApiError(502, "search_gateway.unreachable", "the search gateway does not answer") from None
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code in (401, 404):
        raise ApiError(502, "search_gateway.refused", "the gateway refused the admin token or has no admin API")
    if r.status_code >= 400:
        # the gateway's own message names the setting that was refused; it never carries a value
        raise ApiError(r.status_code if r.status_code < 500 else 502,
                       "search_gateway." + str((data or {}).get("error") or "error"),
                       str((data or {}).get("message") or "the gateway refused the request")[:300])
    return data


@router.get("")
async def get_settings(p: Principal = Depends(require_principal)):
    return await _call(await _admin(p), "GET", "/v1/admin/settings")


@router.put("")
async def put_settings(body: Dict[str, Any] = Body(...), p: Principal = Depends(require_principal)):
    return await _call(await _admin(p), "PUT", "/v1/admin/settings", body)


@router.delete("")
async def reset_settings(p: Principal = Depends(require_principal)):
    return await _call(await _admin(p), "DELETE", "/v1/admin/settings")


@router.get("/usage")
async def usage(p: Principal = Depends(require_principal)):
    return await _call(await _admin(p), "GET", "/v1/admin/usage")


@router.get("/tokens")
async def tokens(p: Principal = Depends(require_principal)):
    return await _call(await _admin(p), "GET", "/v1/admin/tokens")


@router.post("/tokens")
async def token_add(body: Dict[str, Any] = Body(...), p: Principal = Depends(require_principal)):
    return await _call(await _admin(p), "POST", "/v1/admin/tokens", body)


@router.delete("/tokens/{name}")
async def token_revoke(name: str, p: Principal = Depends(require_principal)):
    if not name or len(name) > 40 or not all(c.islower() or c.isdigit() or c in "-_" for c in name):
        raise ApiError(400, "search_gateway.bad_name", "not a token name")
    return await _call(await _admin(p), "DELETE", f"/v1/admin/tokens/{name}")


@router.post("/cache/clear")
async def cache_clear(p: Principal = Depends(require_principal)):
    return await _call(await _admin(p), "POST", "/v1/admin/cache/clear", {})


@router.post("/restart")
async def restart(p: Principal = Depends(require_principal)):
    return await _call(await _admin(p), "POST", "/v1/admin/restart", {})
