# SPDX-License-Identifier: MPL-2.0
"""The settings page of the web-search gateway (eri-search), as a thin, authenticated pass-through.

The dashboard never talks to the gateway's admin API directly and never holds its token: it calls
`/v1/app/search-admin/<path>` here, as the signed-in person, and this module forwards the call with the admin token that lives
only in this container's environment (`SEARCH_ADMIN_TOKEN`, or `SEARCH_ADMIN_TOKEN_FILE`).

Rules, in code:

- administrators only (the person behind the token, never a service token): 403 for everyone else;
- only the paths of the gateway's admin API (a fixed list), JSON bodies only, a short timeout; nothing of the caller's headers
  is forwarded, and the answer's headers are not copied;
- off (503, `not_configured`) until `SEARCH_ADMIN_URL` is set; the address is an operator setting, never a request value.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Optional

from fastapi import APIRouter, Depends, Request, Response

from . import authz, http
from .auth import Principal, require_principal
from .errors import ApiError

router = APIRouter(prefix="/v1/app/search-admin")

_PATH = re.compile(r"^(state|usage|config|config/versions|config/rollback|reload|cache/purge|tokens|tokens/[a-z0-9_-]{2,40})$")
_MAX_BODY = 64 * 1024


def _base() -> str:
    return (os.getenv("SEARCH_ADMIN_URL") or "").strip().rstrip("/")


def _token() -> str:
    path = (os.getenv("SEARCH_ADMIN_TOKEN_FILE") or "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""
    return (os.getenv("SEARCH_ADMIN_TOKEN") or "").strip()


def configured() -> bool:
    return bool(_base() and _token())


@router.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def forward(path: str, request: Request, p: Principal = Depends(require_principal)) -> Response:
    if not await authz.is_admin(p):
        raise ApiError(403, "forbidden", "Only an administrator can change the web search settings.")
    if not _PATH.match(path):
        raise ApiError(404, "not_found", "No such page.")
    if not configured():
        raise ApiError(503, "not_configured", "The web search gateway admin API is not set up (SEARCH_ADMIN_URL, SEARCH_ADMIN_TOKEN).")
    body: Optional[bytes] = None
    if request.method in ("POST", "PUT"):
        body = await request.body()
        if len(body) > _MAX_BODY:
            raise ApiError(413, "too_large", "The request is too large.")
        if body:
            try:
                json.loads(body)
            except ValueError:
                raise ApiError(400, "bad_request", "The body must be JSON.") from None
    try:
        r = await http.client().request(
            request.method, f"{_base()}/admin/v1/{path}", content=body, timeout=10.0,
            headers={"Authorization": f"Bearer {_token()}", "Content-Type": "application/json", "Accept": "application/json"})
    except Exception:  # noqa: BLE001 — never the error text: it could carry the address
        raise ApiError(502, "unreachable", "The web search gateway could not be reached.") from None
    # The gateway refusing OUR token is a set-up problem, not the person's session: a 401 here would make the browser think the
    # login expired.
    if r.status_code in (401, 403):
        raise ApiError(502, "gateway_auth", "The web search gateway refused the admin token: check SEARCH_ADMIN_TOKEN.")
    if len(r.content) > _MAX_BODY * 8:
        raise ApiError(502, "too_large", "The web search gateway's answer is too large.")
    out: Any = r.content
    return Response(content=out, status_code=r.status_code, media_type="application/json")
