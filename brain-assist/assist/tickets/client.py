# SPDX-License-Identifier: MPL-2.0
"""eri-brain-api's internal ticket routes, AS a person (SPEC §59).

brain-assist holds the service credential; eri-brain-api applies the person's own
space rules to ``as_user`` (membership, project scope, capabilities), exactly
as if they had called. Errors keep eri-brain-api's ``X-Error-Code``.
"""
from __future__ import annotations

from typing import Any, Dict, Optional
from urllib.parse import quote

import httpx

from .. import brain, http
from ..errors import ApiError


class TicketError(ApiError):
    """An answer of eri-brain-api's ticket routes that is not a success."""

    def __init__(self, status: int, code: str, message: str, detail: Any = None):
        super().__init__(status, code, message)
        # not .detail: that is HTTPException's, the body brain-assist answers with
        self.upstream_detail = detail


QUARANTINED = "quarantined external ticket, approve it in the dashboard"


def _q(v: str) -> str:
    return quote(str(v or ""), safe=":")


async def call(method: str, path: str, *, as_user: str, via: str = "eri",
               params: Optional[Dict[str, Any]] = None, json: Any = None,
               headers: Optional[Dict[str, str]] = None, timeout: float = 15.0) -> Any:
    """``/v1/internal<path>`` as `as_user`. `path` starts with ``/spaces/…``
    or ``/me/…`` and is already quoted by the caller (:func:`space_path`)."""
    q = {**(params or {}), "as_user": as_user, "via": via}
    try:
        r = await http.client().request(method, brain._m("/v1/internal" + path),
                                        headers={**brain._h(), **(headers or {})},
                                        params=q, json=json, timeout=timeout)
    except httpx.TimeoutException:
        raise TicketError(504, "upstream.timeout", "tickets: timeout")
    except httpx.HTTPError as e:
        raise TicketError(502, "upstream.unreachable", type(e).__name__)
    if r.status_code >= 400:
        code = r.headers.get("X-Error-Code") or ("upstream.error" if r.status_code >= 500
                                                 else "tickets.error")
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = None
        msg = detail if isinstance(detail, str) else (detail or {}).get("message", "") \
            if isinstance(detail, dict) else ""
        raise TicketError(502 if r.status_code >= 500 else r.status_code, code,
                          msg or f"HTTP {r.status_code}", detail)
    try:
        out = r.json()
    except ValueError:
        return {}
    if isinstance(out, dict) and out.get("quarantined") is True and "id" not in out:
        # eri-brain-api's stub for held external tracker text (0043): one choke point, so no caller
        # ever reads a quarantined ticket as a normal one
        raise TicketError(403, "tickets.quarantined", str(out.get("message") or QUARANTINED))
    return out


def space_path(space_id: str, *parts: str) -> str:
    return "/spaces/" + _q(space_id) + "".join("/" + _q(p) for p in parts)
