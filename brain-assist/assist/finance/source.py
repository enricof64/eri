# SPDX-License-Identifier: MPL-2.0
"""ERI Finance: the person's own choice of data source, wrapper or native, behind a phone approval (SPEC §937, building on §924).

`POST /v1/finance/source` validates, builds a card (`approvals.create_custom`, kind `finance_source_switch`: frozen arguments, the
same nonce / biometric / expiry flow as every sensitive action, never auto-approved, never batched) and answers `202
approval_pending`. Only the card's «Approve» runs the executor, which calls the finance service as the CARD'S OWNER. The route needs
the person's own token (no agent token, no work space), and NO AGENT TOOL creates this card: the agent says where to do it. A
switch flips one row on the finance side: nothing is copied, moved or deleted, the source left is not touched, and the same card
switches back. Off unless the finance writes and the screens are on (`FINANCE_WRITES_ENABLED`, `FINANCE_VIEW_ENABLED`).
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Tuple

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from .. import approvals, spaces
from . import view as finance_view, writes as finance_writes
from ..auth import Principal
from .guard import require_finance_principal
from ..errors import ApiError

log = logging.getLogger("brain-assist.finance-source")
router = APIRouter(prefix="/v1/finance/source")
KIND = "finance_source_switch"
OP = "set_source"
SOURCES = ("wrapper", "native")
NAMES = {"wrapper": "your portfolio app", "native": "ERI's own finance system"}


class SourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str


@router.get("")
async def source_state(p: Principal = Depends(require_finance_principal)):
    """Which source answers the caller, and whether each switch is possible (counts and reasons only)."""
    if not finance_writes.enabled_for(str(spaces.person(p) or p.user_id)):
        raise ApiError(404, "finance.writes_disabled", "finance writes from the apps are not enabled on this server")
    return await finance_view._call(p, "native/source", {})


@router.post("", status_code=202)
async def switch_source(body: SourceIn, p: Principal = Depends(require_finance_principal)):
    who = finance_writes._gate(p)
    if body.source not in SOURCES:
        raise ApiError(422, "finance.invalid", "source: wrapper or native")
    st = await finance_view._call(p, "native/source", {})
    if st.get("current") == body.source:
        return {"status": "no_change", "current": st.get("current")}
    can = (st.get("can_switch") or {}).get(body.source) or {}
    if not can.get("ok"):
        raise ApiError(409, "finance.switch_not_ready", str(can.get("reason") or "the other source is not ready")[:200])
    pl = {"op": OP, "owner": who, "source": body.source, "from": str(st.get("current") or "")}
    res = await approvals.create_custom(
        p, {"channel": "finance"}, None, KIND, OP, body.source, f"Use {NAMES[body.source]} for ERI Finance", pl,
        f"Switch ERI Finance to {NAMES[body.source]}?",
        "Only the source your finance screens read changes. Nothing is copied, moved or deleted: the other source keeps all "
        "its data, and you can switch back from here at any time.", "finance")
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "finance.approval_unavailable",
                       f"cannot ask for the approval ({res.get('status')}: {res.get('reason') or res.get('error') or ''})"[:200])
    return {"status": "approval_pending", "approval_id": res["row"]["id"]}


async def execute_approved(row: Dict[str, Any]) -> Tuple[bool, str, str]:
    label = str(row.get("label") or "Finance source")
    try:
        pl = json.loads(row.get("payload") or "{}")
    except ValueError:
        return False, f"Not done: {label}", "the request is unreadable"
    owner = str(row.get("owner") or "")
    if pl.get("op") != OP or not owner or str(pl.get("owner")) != owner or pl.get("source") not in SOURCES:
        return False, f"Not done: {label}", "the request does not belong to its requester"
    if not finance_writes.enabled():
        return False, f"Not done: {label}", "finance writes are not enabled on this server"
    try:
        r = await finance_writes._send(owner, "/source", json_body={"source": pl["source"]})
    except ApiError as e:
        return False, f"Not done: {label}", str(getattr(e, "message", e))[:200]
    note = "Nothing changed: it was already the source." if r.get("changed") is False else "Your finance screens now read it."
    return True, f"Switched: {NAMES[pl['source']]}", note


approvals.register_executor(KIND, execute_approved)
