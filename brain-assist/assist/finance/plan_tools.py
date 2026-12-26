# SPDX-License-Identifier: MPL-2.0
"""The Finance agent's three multi-operation write tools for the plan layer (SPEC 943.10): `finance_transfer_write`,
`finance_plan_write` and `finance_rule_write`. Each one asks the finance service to VALIDATE the request and freeze its revision
(`native/plan/prepare`: nothing is written), then puts a `finance_write` approval card in front of the person (the same kind, executor,
nonce, biometric and expiry as SPEC §919/§936/§942) and stops: the effect runs only when the person presses «Approve» on their phone,
with exactly the frozen arguments, and the service refuses it when the data moved since. A typed «yes» approves nothing.

* Off with the rest of the finance writes (`FINANCE_WRITES_ENABLED`) and while the plan is off for the person (the service answers 404
  and the tool says so). Never auto, never batched, never from a space/unrestricted/secretary/channel token.
* What the model gets back is a plain sentence: never an id of a card, a figure the person did not type, or a nonce.
* The finance AGENT PROMPT is not touched: the guidance lives in these descriptions (zero new names in the agent's `tools`: the
  `finance_*` family is already allowed).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Tuple

from . import view as finance_view, writes as finance_writes
from ..errors import ApiError
from .portfolio_tools import _ask, _gate, _text
from ..tool_core import ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.finance-plan-tools")
NOT_ON = "Not done: the plan is not available for this person on this server, so nothing was asked of them."


async def _request(ctx: ToolContext, ops: Tuple[str, ...], label: str, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    op = _text(a.get("op"), 40)
    if op not in ops:
        return "Not done: op is one of " + ", ".join(ops) + "."
    args = a.get("args")
    if not isinstance(args, dict):
        return "Not done: args is an object with the fields of the operation."
    try:
        prep = await finance_view._call(ctx.principal, "native/plan/prepare", {}, "POST", {"operation": op, "args": args, "via": "card"})
    except ApiError as e:
        report(err=e.code)
        msg = _text(getattr(e, "message", ""), 200)
        return NOT_ON if getattr(e, "status", 0) == 404 or e.code == "finance.not_found" else f"Not done: {msg or 'the request is not valid'}."
    frozen = dict(prep.get("args") or {})
    if not str(prep.get("rev") or "").strip():                       # a write without the revision of its prepare is refused by the service: no card for it
        return "Not done: the service gave no revision to freeze, so nothing was asked of the person."
    frozen["rev"] = str(prep.get("rev"))
    preview = _text(prep.get("preview"), 600)
    return await _ask(ctx, who, op, label, op + "|" + str(sorted(frozen.items()))[:90], frozen, f"{label}?", preview)


async def _transfer(ctx: ToolContext, a: Dict[str, Any]) -> str:
    return await _request(ctx, finance_writes.TRANSFER_OPS, "Transfers between your accounts", a)


async def _plan(ctx: ToolContext, a: Dict[str, Any]) -> str:
    return await _request(ctx, finance_writes.PLAN_WRITE_OPS, "Spending limits and plan settings", a)


async def _rule(ctx: ToolContext, a: Dict[str, Any]) -> str:
    return await _request(ctx, finance_writes.RULE_OPS, "Rules, categories and merchants", a)


def _tool(name: str, description: str, ops: Tuple[str, ...], handler) -> ServerTool:
    props = {"op": {"type": "string", "enum": list(ops)},
             "args": {"type": "object", "description": "The fields of the operation (see the description). Money as decimal strings."}}
    return register(ServerTool(name=name, description=description,
                               parameters={"type": "object", "properties": props, "required": ["op", "args"]},
                               handler=handler, timeout_s=90, source="finance", idempotency="natural"))
# idempotency "natural": a tool only asks for a card (an identical pending one is refused as a duplicate, a refused one is not asked
# again for 30 minutes); the effect runs only on the person's approval, once, and every op is idempotent on the service side.


TRANSFER = _tool(
    "finance_transfer_write",
    "Propose a change to how transfers between the person's OWN accounts are treated (they are neither spending nor income). A card asks "
    "their approval; nothing is written before. Read the queue first with native_transfers_review (ids come from there). Ops: "
    "transfer_link {out_tx, in_tx}; transfer_unlink {link_id}; transfer_mark_external {tx, label, kind?} (a movement to or from an own "
    "account ERI does not read); transfer_rule_set {account_a, account_b, text_pattern?, amount?, cadence?, kind?} or {delete: true, "
    "rule_id}; transfer_confirm_queue {pairs: [{out_tx, in_tx}] up to 25}; transfer_auto_set {on: true|false} (link clear matches "
    "automatically, each undoable). Never propose a link the person did not ask for.",
    finance_writes.TRANSFER_OPS, _transfer)
PLAN = _tool(
    "finance_plan_write",
    "Propose spending limits (monthly category limits with optional rollover) or plan settings. A card asks the person's approval. Ops: "
    "limit_set {id | name, target, category_ids? (to create), kind? fixed|flexible, protect?, month?}; limit_archive {id, archived?}; "
    "rollover_set {id, rollover: none|carry|cap, cap_amount?}; limits_apply_suggested {items: [{category, target}]} (limits suggested "
    "from the last three full months); plan_setting_set {buffer_mode?, buffer_value?, afford_include_variable?, afford_include_reserve?, "
    "week_start?}. Amounts are decimal strings. This is arithmetic on the person's own data, not financial advice.",
    finance_writes.PLAN_WRITE_OPS, _plan)
RULE = _tool(
    "finance_rule_write",
    "Propose categorisation rules, a category for a merchant, or the definition of what a merchant or subscription IS (so ERI recognises "
    "every future payment to it). A card asks the person's approval; the card shows how many past payments it will match. Ops: "
    "rule_add / rule_update / rule_delete (category rules with a grouped condition tree); category_set (one movement); "
    "category_apply_batch (several); merchant_define (the person's own definition, optional amount band or account); "
    "merchant_alias_delete; subscription_set (confirm, dismiss, pause, rename, cadence hint). ERI never cancels or changes anything "
    "at a merchant or bank: the person does it. Only the merchant's NAME can ever be looked up on the web, never an amount or account.",
    finance_writes.RULE_OPS, _rule)
