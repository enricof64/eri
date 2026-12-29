# SPDX-License-Identifier: MPL-2.0
"""`/v1/internal/finance/brief`: a person's net worth and accounts for the OTHER services of the install.

eri-brain-api uses it for the finance layer of `/v1/ask`, so that layer reads ERI Finance (the native ledger and the bank
feed) instead of calling the external portfolio wrapper itself. Same auth as the other internal routes (the internal service
token, container to container only); the caller decides `user_id` and has already authorised it. The answer is slim and
stable: no transaction, no account number, only names and totals the person's own screens already show.
"""
from __future__ import annotations

import logging
import re
from types import SimpleNamespace
from typing import Any, Dict

from fastapi import APIRouter, Depends, Query

from ..errors import ApiError
from ..internal import require_internal
from . import view

log = logging.getLogger("brain-assist.finance")

router = APIRouter(prefix="/v1/internal/finance", dependencies=[Depends(require_internal)])
_USER_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
# a finance service that is off, unlinked or down is "not configured" for this layer: the ask layer then stays empty
_PASS = {"finance.unavailable", "finance.not_linked", "finance.view_disabled", "finance.no_bank_accounts",
         "finance.provider_error", "finance.timeout"}


@router.get("/brief")
async def brief(user_id: str = Query(..., min_length=1, max_length=64)) -> Dict[str, Any]:
    u = user_id.strip().lower()
    if not _USER_RE.match(u):
        raise ApiError(422, "finance.invalid", "user_id is required")
    if not view.enabled():
        return {"configured": False, "reason": "view_disabled"}
    who = SimpleNamespace(user_id=u)
    try:
        nw = await view._call(who, "net-worth", {"period": "1M"})        # type: ignore[arg-type]
        acc = await view._call(who, "accounts", {})                      # type: ignore[arg-type]
    except ApiError as e:
        if getattr(e, "code", "") in _PASS:
            return {"configured": False, "reason": e.code}
        raise
    totals = {t.get("view"): t.get("value") for t in nw.get("totals") or []}
    meta = nw.get("meta") or {}
    return {"configured": True, "as_of": meta.get("as_of") or "", "currency": meta.get("currency") or "EUR",
            "net": totals.get("net"), "total": totals.get("total"),
            "warnings": [str(w)[:200] for w in (meta.get("warnings") or [])[:5]],
            "accounts": [{"id": a.get("id"), "name": a.get("name"), "kind": a.get("kind"), "group": a.get("group") or "",
                          "value": a.get("value"), "as_of": a.get("as_of") or ""}
                         for a in (acc.get("accounts") or []) if a.get("active", True)][:60]}
