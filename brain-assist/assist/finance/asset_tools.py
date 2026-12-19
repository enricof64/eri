# SPDX-License-Identifier: MPL-2.0
"""The Finance agent's write tool for assets («Beni»), SPEC 922.8: `finance_asset_write`. One tool with an `op` (the tool-name budget is
tight, like the plan tools). It asks the finance service to VALIDATE the request and freeze its revision (`native/assets/prepare`: nothing is
written), then puts a `finance_write` approval card in front of the person (same kind, executor, nonce, biometric and expiry as SPEC
§919/§936/§942/§943) and stops: the effect runs only when the person presses «Approve» on their phone, with exactly the frozen arguments,
and the service refuses it when the data moved since. A typed «yes» approves nothing.

* Off with the rest of the finance writes (`FINANCE_WRITES_ENABLED`) and while the assets are off on the service (404, the tool says so).
* The card body is ONE generic sentence made by the SERVICE (`card`): the body travels in the push, and SPEC 922.3 keeps values and names out of it. What the model gets back is a plain
  sentence: never a card id, a nonce, or a figure the person did not type.
* The finance AGENT PROMPT is not touched: the guidance lives in this description (no new name beyond this one in the agent's tools)."""
from __future__ import annotations

import logging
from typing import Any, Dict

from . import view as finance_view, writes as finance_writes
from ..errors import ApiError
from .portfolio_tools import _ask, _gate, _text
from ..tool_core import ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.finance-asset-tools")
NOT_ON = "Not done: assets are not available for this person on this server, so nothing was asked of them."


async def _asset(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    op = _text(a.get("op"), 40)
    if op not in finance_writes.ASSET_AGENT_OPS:
        return "Not done: op is one of " + ", ".join(finance_writes.ASSET_AGENT_OPS) + "."
    args = a.get("args")
    if not isinstance(args, dict):
        return "Not done: args is an object with the fields of the operation."
    try:
        prep = await finance_view._call(ctx.principal, "native/assets/prepare", {}, "POST", {"operation": op, "args": args, "via": "card"})
    except ApiError as e:
        report(err=e.code)
        msg = _text(getattr(e, "message", ""), 200)
        if e.code == "finance.asset_not_found":
            return "Not done: no such asset among the person's own; ask them, do not guess an id."
        return NOT_ON if e.code in ("finance.asset_disabled", "finance.not_found", "finance.view_disabled") else f"Not done: {msg or 'the request is not valid'}."
    frozen = dict(prep.get("args") or {})
    frozen["rev"] = str(prep.get("rev") or "")
    # the card body travels in the push: ONE generic sentence from the service, never the preview with its figures (SPEC 922.3)
    body = _text(prep.get("card"), 200) or "Approve a change to your assets."
    return await _ask(ctx, who, op, "Assets", op + "|" + str(sorted(frozen.items()))[:90], frozen, "Assets?", body)


FINANCE_ASSET_WRITE = register(ServerTool(
    name="finance_asset_write",
    description=(
        "Propose a change to the person's assets (property, vehicles, watches, metals, art...). A card asks their approval on the phone; nothing is "
        "written before. Read first with native_assets (ids come from there). Ops: asset_create {name, category: real_estate|vehicle|watch|"
        "precious_metal|art|collection|jewellery|business|other, currency, subtype?, owners?, value?, value_date?, purchase?, rental?, attributes?}; "
        "asset_set_value {asset, amount, date?, note?} (a manual value); asset_link_transaction {asset, transactions: [movement ids up to 25], "
        "cost_kind: rent|condominium|property_tax|insurance|maintenance|utilities|mortgage_interest|mortgage_principal|agency_fee|other, remove?}; "
        "asset_link_document {asset, document, role?}; asset_link_liability {asset, liability, allocation_percent?}; asset_accept_estimate "
        "{asset, valuation_id} (approve a provider estimate that is waiting). Never invent a value or a link the person did not ask for."),
    parameters={"type": "object", "properties": {
        "op": {"type": "string", "enum": list(finance_writes.ASSET_AGENT_OPS)},
        "args": {"type": "object", "description": "The fields of the operation (see the description). Money as decimal strings."}},
        "required": ["op", "args"]},
    handler=_asset, timeout_s=90, source="finance", idempotency="natural"))
