# SPDX-License-Identifier: MPL-2.0
"""The Finance agent's write tool for participations and companies, SPEC 926.4: `finance_entity_write`. One tool with an `op`, exactly like
`finance_asset_write` (the tool-name budget is tight): it asks the finance service to VALIDATE the request and freeze its revision
(`native/assets/prepare`: nothing is written), then puts a `finance_write` approval card in front of the person and stops. The effect runs
only when the person presses «Approve» on their phone, with exactly the frozen arguments; a typed «yes» approves nothing.

* Registered ONLY while `FINANCE_ENTITIES_ENABLED` is on in this process: with it off the tool list is byte-identical to before.
* The card body is ONE generic sentence made by the SERVICE (`card`): the body travels in the push, and SPEC 926.3 keeps names, percentages,
  amounts and loan figures out of every push. What the model gets back is a plain sentence, never a figure the person did not type.
* Reads are the finance service's own visible `native_entities` (ingested from its OpenAPI document like `native_assets`); nothing here reads."""
from __future__ import annotations

import logging
import os
from typing import Any, Dict

from . import view as finance_view, writes as finance_writes
from ..errors import ApiError
from .portfolio_tools import _ask, _gate, _text
from ..tool_core import ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.finance-entity-tools")
NOT_ON = "Not done: participations are not available for this person on this server, so nothing was asked of them."


def enabled() -> bool:
    return (os.environ.get("FINANCE_ENTITIES_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


async def _entity(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    op = _text(a.get("op"), 40)
    if op not in finance_writes.ENTITY_AGENT_OPS:
        return "Not done: op is one of " + ", ".join(finance_writes.ENTITY_AGENT_OPS) + "."
    args = a.get("args")
    if not isinstance(args, dict):
        return "Not done: args is an object with the fields of the operation."
    try:
        prep = await finance_view._call(ctx.principal, "native/assets/prepare", {}, "POST", {"operation": op, "args": args, "via": "card"})
    except ApiError as e:
        report(err=e.code)
        if e.code in ("finance.entity_not_found", "finance.asset_not_found"):
            return "Not done: no such entity or stake among the person's own; ask them, do not guess an id."
        if e.code in ("finance.entity_register_invalid", "finance.stake_invalid", "finance.entity_forbidden"):
            return f"Not done: {e.code} (the register would exceed 100%, the stake is not valid, or the row is not theirs to edit); nothing was asked of them."
        if e.code in ("finance.entity_disabled", "finance.asset_disabled", "finance.not_found", "finance.view_disabled"):
            return NOT_ON
        return f"Not done: {_text(getattr(e, 'message', ''), 200) or 'the request is not valid'}."
    frozen = dict(prep.get("args") or {})
    frozen["rev"] = str(prep.get("rev") or "")
    body = _text(prep.get("card"), 200) or "Approve a change to your participations."
    return await _ask(ctx, who, op, "Participations", op + "|" + str(sorted(frozen.items()))[:90], frozen, "Participations?", body)


FINANCE_ENTITY_WRITE = ServerTool(
    name="finance_entity_write",
    description=(
        "Propose a change to the person's participations and companies. A card asks their approval on the phone; nothing is written before. Read first with "
        "native_entities (ids come from there). Ops: entity_create {name, kind?: company|vehicle|partnership|other, currency, equity?, equity_as_of?, register?: "
        "[{holder: eri_member|external|treasury, person?, label?, percent}]}; shareholder_set {entity, holder, person?, label?, percent, units?, as_of?, shareholder_id?, "
        "remove?} (an ERI member edits only their own row, the owner the external ones; the percentages never add up to more than 100 and are never normalised); "
        "stake_create {name, currency, entity? | entity_name?, stake_percent?, units?, cost_basis?, valuation_method?: stake_value|net_equity|historical_cost, value?, "
        "value_date?, acquired_on?}; stake_set_value {asset, amount?, date?, valuation_method?, cost_basis?}; shareholder_loan_set {asset, loan?, principal_initial, "
        "principal_residual, residual_as_of, rate_annual?, maturity_date?, subordinated?, remove?} (a receivable listed apart from the stake). Never invent a "
        "percentage, a value or a loan the person did not give."),
    parameters={"type": "object", "properties": {
        "op": {"type": "string", "enum": list(finance_writes.ENTITY_AGENT_OPS)},
        "args": {"type": "object", "description": "The fields of the operation (see the description). Money and percentages as decimal strings."}},
        "required": ["op", "args"]},
    handler=_entity, timeout_s=90, source="finance", idempotency="natural")

def register_all() -> None:
    """Registers the tool. Called at import only while the flag is on (the tests call it to check the declarations)."""
    register(FINANCE_ENTITY_WRITE)


if enabled():
    register_all()
