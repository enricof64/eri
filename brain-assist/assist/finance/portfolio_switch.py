# SPDX-License-Identifier: MPL-2.0
"""ERI Finance: the person's own choice of where their INVESTMENTS are read from, the wrapper or ERI's native portfolio, behind a phone
approval (SPEC 942.11, building on the source switch of §924/§937).

A SEPARATE setting from the bank-data source (`finance_source`): a person can be native for banking and still on the wrapper for
investments. `POST /v1/finance/portfolio/source` validates, asks the finance service whether the switch is possible (it knows the
probation), builds a card (`approvals.create_custom`, kind `finance_portfolio_switch`: frozen arguments, the same nonce / biometric /
expiry flow as every sensitive action, never auto-approved, never batched) and answers `202 approval_pending`. Only the card's
«Approve» runs the executor, which calls the finance service as the CARD'S OWNER. The route needs the person's own token (no agent
token, no work space) and NO AGENT TOOL creates this card: the agent says where to do it.

* To native only when the probation allows it. An **override** (an explicit written reason, at least ten characters) is possible and is
  loud: the card says so in its title and body, the finance service writes an audit row. The flag of the server is never overridable.
* To wrapper at any time, with no reason. Nothing is copied, moved or deleted either way.
* The export (`POST /v1/finance/portfolio/export`) is a read of the person's own data: no card, but the same personal-session gate, and
  the finance service audits it before it answers.

Off unless the finance writes and the screens are on (`FINANCE_WRITES_ENABLED`, `FINANCE_VIEW_ENABLED`).
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, Tuple

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from .. import approvals
from . import view as finance_view, writes as finance_writes
from ..auth import Principal
from .guard import require_finance_principal
from ..errors import ApiError

log = logging.getLogger("brain-assist.finance-portfolio-switch")
router = APIRouter(prefix="/v1/finance/portfolio")
KIND = "finance_portfolio_switch"
OP = "set_portfolio_source"
SOURCES = ("wrapper", "native")
NAMES = {"wrapper": "your portfolio app", "native": "ERI's own portfolio"}
MIN_REASON = 10
MAX_REASON = 200


class SourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str
    override_reason: str = Field(default="", max_length=MAX_REASON)


def _reason(v: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", v or "").strip()[:MAX_REASON]


@router.post("/source", status_code=202)
async def switch_source(body: SourceIn, p: Principal = Depends(require_finance_principal)):
    who = finance_writes._gate(p)
    if body.source not in SOURCES:
        raise ApiError(422, "finance.invalid", "source: wrapper or native")
    st = await finance_view._call(p, "native/portfolio/status", {})
    if not st.get("enabled"):
        raise ApiError(404, "finance.portfolio_disabled", "the native portfolio is not enabled on this server")
    if st.get("source") == body.source:
        return {"status": "no_change", "current": st.get("source")}
    reason, override = _reason(body.override_reason), False
    if body.source == "native":
        can = (st.get("can_switch") or {}).get("native") or {}
        if not can.get("ok"):
            if not reason:
                raise ApiError(409, "finance.switch_not_ready", str(can.get("reason") or "the native portfolio is not ready")[:200])
            if not can.get("overridable"):
                raise ApiError(409, "finance.switch_not_ready", str(can.get("reason") or "not possible")[:200])
            if len(reason) < MIN_REASON:
                raise ApiError(422, "finance.invalid", f"an override needs a written reason of at least {MIN_REASON} characters")
            override = True
    pl: Dict[str, Any] = {"op": OP, "owner": who, "source": body.source, "from": str(st.get("source") or "")}
    if override:
        pl["override_reason"] = reason
        pl["why_not_ready"] = str((st.get("can_switch") or {}).get("native", {}).get("reason") or "")[:200]
        title = "Switch to ERI's own portfolio WITHOUT finishing the check?"
        text = (f"The comparison with your current portfolio app is not finished ({pl['why_not_ready']}). You are overriding it with "
                f"your reason: «{reason}». The override is recorded in an audit trail. Figures may differ from your current app. "
                "Nothing is copied, moved or deleted, and you can switch back from here at any time.")
    elif body.source == "native":
        title = "Use ERI's own portfolio for your investments?"
        text = ("The comparison with your current portfolio app passed. Only the source your investment screens read changes. "
                "Nothing is copied, moved or deleted: your portfolio app keeps all its data, and you can switch back from here at any time.")
    else:
        title = "Go back to your portfolio app for your investments?"
        text = ("Only the source your investment screens read changes. ERI's own portfolio keeps all its data, ready for a later switch.")
    res = await approvals.create_custom(p, {"channel": "finance"}, None, KIND, OP, body.source, f"Use {NAMES[body.source]} for investments",
                                        pl, title, text, "finance")
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "finance.approval_unavailable",
                       f"cannot ask for the approval ({res.get('status')}: {res.get('reason') or res.get('error') or ''})"[:200])
    return {"status": "approval_pending", "approval_id": res["row"]["id"], "override": override}


@router.post("/export")
async def export_portfolio(include_provider_prices: bool = False, p: Principal = Depends(require_finance_principal)):
    """The person's whole native portfolio in the documented format `eri.finance.portfolio.export/v1` (one zip, base64). The finance
    service audits the export before answering; the content is never logged here."""
    who = finance_writes._gate(p)
    return await finance_writes._send(who, "/portfolio/export", params={"provider_prices": "true"} if include_provider_prices else None,
                                      json_body={})


async def execute_approved(row: Dict[str, Any]) -> Tuple[bool, str, str]:
    label = str(row.get("label") or "Investment source")
    try:
        pl = json.loads(row.get("payload") or "{}")
    except ValueError:
        return False, f"Not done: {label}", "the request is unreadable"
    owner = str(row.get("owner") or "")
    if pl.get("op") != OP or not owner or str(pl.get("owner")) != owner or pl.get("source") not in SOURCES:
        return False, f"Not done: {label}", "the request does not belong to its requester"
    if not finance_writes.enabled_for(owner):
        return False, f"Not done: {label}", "finance writes are not enabled on this server"
    body = {"source": pl["source"]}
    if pl.get("override_reason"):
        body["override_reason"] = str(pl["override_reason"])[:MAX_REASON]
    try:
        r = await finance_writes._send(owner, "/portfolio/source", json_body=body)
    except ApiError as e:
        return False, f"Not done: {label}", str(getattr(e, "message", e))[:200]
    note = ("Nothing changed: it was already the source." if r.get("changed") is False
            else "Your investment screens now read it." + (" The override was recorded." if r.get("override") else ""))
    return True, f"Switched: {NAMES[pl['source']]}", note


approvals.register_executor(KIND, execute_approved)
