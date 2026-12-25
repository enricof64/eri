# SPDX-License-Identifier: MPL-2.0
"""The Finance agent's write tool for the cash-flow layer, CF12 of docs/dev/eri-finance-cashflow.md: `finance_cashflow_write`. One tool with an `op`,
like `finance_plan_write`: it asks the finance service to VALIDATE the request and freeze its revision (`native/plan/prepare`, nothing is written),
then puts a `finance_write` approval card in front of the person and stops. The effect runs only when the person presses «Approve» on their phone,
with exactly the frozen arguments, and the service refuses it when the data moved since. A typed «yes» approves nothing.

* Registered ONLY while `FINANCE_CASHFLOW_AGENT_ENABLED` is on in this process: with it off the tool list is byte-identical to before. The service
  still gates every op on the master plan flag, the cash-flow part and the person's own switch (404 -> «not available»).
* The ops are `finance_writes.CASHFLOW_AGENT_OPS`: reserves, earmarks, expected occurrences (mark paid, skip), recurring items, a goal contribution and
  the snooze of an alert. Account roles, own-transfer pairs and debt terms stay on the screens, and so do the person's switches and thresholds.
* What the model gets back is a plain sentence: never an id of a card, a figure the person did not type, or a nonce."""
from __future__ import annotations

from typing import Any, Dict

from . import writes as finance_writes
from .plan_tools import _request
from ..tool_core import ServerTool, ToolContext, register


async def _cashflow(ctx: ToolContext, a: Dict[str, Any]) -> str:
    return await _request(ctx, finance_writes.CASHFLOW_AGENT_OPS, "Cash flow and reserves", a)


FINANCE_CASHFLOW_WRITE = ServerTool(
    name="finance_cashflow_write",
    description=(
        "Propose a change to the person's cash-flow plan: how they set money aside for annual and irregular costs, and what they expect to pay. A card asks "
        "their approval; nothing is written before. Read first with the cash-flow views (ids and references come from there, never invent one). Ops: "
        "reserve_set {sid, action: set|clear} (set money aside for a recurring cost); earmark_set {sid, account, amount_cents} (mark money already put "
        "aside in a savings account; 0 clears it); occurrence_set {sid, due: YYYY-MM-DD, action: mark_paid|skip|confirm|reject|undo, tx? for confirm/"
        "reject, amount_cents? and paid_on? for mark_paid}; recurring_set {sid, action: accept|ignore|edit, label?, amount_cents?, month?, day? (edit "
        "only)}; goal_contribution_set {goal, amount_cents, kind: per_payday|per_month, recurring_sid?} (0 removes it); alert_snooze {item: the "
        "reference of the alert, until: YYYY-MM-DD or null to end the silence}. Amounts are whole cents. Never move money: a reserve is an earmark in "
        "ERI's books."),
    parameters={"type": "object", "properties": {
        "op": {"type": "string", "enum": list(finance_writes.CASHFLOW_AGENT_OPS)},
        "args": {"type": "object", "description": "The fields of the operation (see the description). Money in whole cents."}},
        "required": ["op", "args"]},
    handler=_cashflow, timeout_s=90, source="finance", idempotency="natural")
# idempotency "natural": the tool only asks for a card (an identical pending one is refused as a duplicate, a refused one is not asked again for 30
# minutes); the effect runs only on the person's approval, once, and every op is idempotent and stale-safe on the service side.


def register_all() -> None:
    """Registers the tool. Called at import only while the flag is on (the tests call it to check the declarations)."""
    register(FINANCE_CASHFLOW_WRITE)


if finance_writes.cashflow_agent_enabled():
    register_all()
