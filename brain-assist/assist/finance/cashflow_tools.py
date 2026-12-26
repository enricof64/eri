# SPDX-License-Identifier: MPL-2.0
"""The Finance agent's write tool for the cash-flow layer, CF12 of docs/dev/eri-finance-cashflow.md: `finance_cashflow_write`. One tool with an `op`,
like `finance_plan_write`: it asks the finance service to VALIDATE the request and freeze its revision (`native/plan/prepare`, nothing is written),
then puts a `finance_write` approval card in front of the person and stops. The effect runs only when the person presses «Approve» on their phone,
with exactly the frozen arguments, and the service refuses it when the data moved since. A typed «yes» approves nothing.

* Registered ONLY while `FINANCE_CASHFLOW_AGENT_ENABLED` is on in this process: with it off the tool list is byte-identical to before. The service
  still gates every op on the master plan flag, the cash-flow part and the person's own switch (404 -> «not available»).
* The ops are `finance_writes.CASHFLOW_AGENT_OPS`: reserves, earmarks, expected occurrences (mark paid, skip), recurring items, a goal contribution,
  the snooze of an alert and the two Allocation ops of the month (`allocation_set`, `allocation_reduce`). Account roles, own-transfer pairs and debt terms stay on the screens, and so do the person's switches and thresholds.
* The READ family (docs/dev/eri-finance-cashflow.md 18), registered under the same flag: `cashflow_spendable`, `cashflow_forecast`, `cashflow_upcoming`,
  `cashflow_reserves`, `cashflow_year`, `cashflow_regularity`, `cashflow_allocation`, `cashflow_alerts`. Each is one GET of the finance service for the
  person's own session (no approval, nothing written); the service gates it on the master plan flag, the part and the person's switch (404 -> «not
  available»). They are sensitive tools: refused on a non-local model like the rest of finance.
* What the model gets back is a plain sentence: never an id of a card, a figure the person did not type, or a nonce."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional, Tuple

from . import view as finance_view, writes as finance_writes
from .plan_tools import _request
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report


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
        "reference of the alert, until: YYYY-MM-DD or null to end the silence}; allocation_set {month? (the current one), targets: [{id, target_cents}]} "
        "(the month's amounts of the flexible envelopes, from cashflow_allocation); allocation_reduce {month?} (trim them proportionally when they exceed "
        "the spendable month). Amounts are whole cents. Never move money: a reserve is an earmark in "
        "ERI's books."),
    parameters={"type": "object", "properties": {
        "op": {"type": "string", "enum": list(finance_writes.CASHFLOW_AGENT_OPS)},
        "args": {"type": "object", "description": "The fields of the operation (see the description). Money in whole cents."}},
        "required": ["op", "args"]},
    handler=_cashflow, timeout_s=90, source="finance", idempotency="natural")
# idempotency "natural": the tool only asks for a card (an identical pending one is refused as a duplicate, a refused one is not asked again for 30
# minutes); the effect runs only on the person's approval, once, and every op is idempotent and stale-safe on the service side.


# ── the read family (no card: one GET each) ────────────────────────────────

NOT_AVAILABLE = "The cash-flow plan is not available for this person on this server."
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _int_in(v: Any, lo: int, hi: int) -> Tuple[Optional[int], str]:
    if v is None or v == "":
        return None, ""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None, f"must be a whole number from {lo} to {hi}"
    return (n, "") if lo <= n <= hi else (None, f"must be a whole number from {lo} to {hi}")


async def _read(ctx: ToolContext, path: str, params: Dict[str, str]) -> str:
    from ..tools import files as ftools
    if not ftools.allowed(ctx) or getattr(ctx.principal, "space", None) is not None or ctx.principal.unrestricted:
        return "Not done: the cash-flow views are read from a person's own session only."
    try:
        d = await finance_view._call(ctx.principal, path, params)
    except ApiError as e:
        report(err=e.code)
        if getattr(e, "status", 0) == 404 or e.code in ("finance.not_found", "finance.view_disabled"):
            return NOT_AVAILABLE
        return f"Not read: {str(getattr(e, 'message', '') or e.code)[:200]}."
    return json.dumps(d, ensure_ascii=False, separators=(",", ":"), default=str)


async def _spendable(ctx: ToolContext, a: Dict[str, Any]) -> str:
    return await _read(ctx, "cashflow/spendable", {})


async def _forecast(ctx: ToolContext, a: Dict[str, Any]) -> str:
    n, bad = _int_in(a.get("days"), 7, 120)
    if bad:
        return f"Not read: days {bad}."
    return await _read(ctx, "cashflow/forecast", {"days": str(n)} if n else {})


async def _upcoming(ctx: ToolContext, a: Dict[str, Any]) -> str:
    return await _read(ctx, "cashflow/occurrences", {})


async def _reserves(ctx: ToolContext, a: Dict[str, Any]) -> str:
    return await _read(ctx, "cashflow/reserves", {})


async def _year(ctx: ToolContext, a: Dict[str, Any]) -> str:
    n, bad = _int_in(a.get("months"), 1, 18)
    if bad:
        return f"Not read: months {bad}."
    return await _read(ctx, "cashflow/year", {"months": str(n)} if n else {})


async def _regularity(ctx: ToolContext, a: Dict[str, Any]) -> str:
    return await _read(ctx, "cashflow/recurring", {})


async def _allocation(ctx: ToolContext, a: Dict[str, Any]) -> str:
    m = str(a.get("month") or "").strip()
    if m and not _MONTH.match(m):
        return "Not read: month is YYYY-MM."
    return await _read(ctx, "cashflow/allocation", {"month": m} if m else {})


async def _alerts(ctx: ToolContext, a: Dict[str, Any]) -> str:
    return await _read(ctx, "cashflow/alerts", {})


_NONE = {"type": "object", "properties": {}}
_TAIL = " Read only: an estimate in whole cents; nothing is moved. Say the figures plainly and name the uncertainty the answer carries."


def _read_tool(name: str, description: str, handler, props: Optional[Dict[str, Any]] = None) -> ServerTool:
    return ServerTool(name=name, description=description + _TAIL, parameters={"type": "object", "properties": props or {}}, handler=handler,
                      timeout_s=60, source="finance", idempotency="natural", max_chars=9000)


READ_TOOLS: Tuple[ServerTool, ...] = (
    _read_tool("cashflow_spendable", "How much the person can spend: «available until payday» (cash, with the daily allowance) and «spendable this month», "
               "with every term behind them (reserves, goals, debts, expected bills).", _spendable),
    _read_tool("cashflow_forecast", "The projected cash of each of the person's pools for the next days, with a low/expected/high band, the lowest day, the "
               "first day under their buffer and the calendar of upcoming items by week.", _forecast,
               {"days": {"type": "integer", "minimum": 7, "maximum": 120, "description": "Horizon in days; omit for the person's own setting."}}),
    _read_tool("cashflow_upcoming", "The expected payments of the person's recurring items (45 days back to 120 ahead) with their state: expected, paid, late, "
               "missing, skipped, or a suggested match waiting for them. Ids for `occurrence_set` come from here.", _upcoming),
    _read_tool("cashflow_reserves", "The reserves the person switched on for annual and irregular costs: planned amount, due date, earmarked and funded, what to set "
               "aside this payday, and the irregular costs with their cap. Ids for `reserve_set` and `earmark_set` come from here.", _reserves),
    _read_tool("cashflow_year", "The big expenses of the coming months: date window, expected amount and range, probability, the cash on the day before, the margin "
               "(covered, watch, short) and the monthly set-aside each needs.", _year,
               {"months": {"type": "integer", "minimum": 1, "maximum": 18, "description": "How many months ahead; default 12."}}),
    _read_tool("cashflow_regularity", "The review queue of annual and irregular recurring costs found in the person's history (range, season, drift, reasons) and "
               "their regularity profiles. Ids for `recurring_set` come from here.", _regularity),
    _read_tool("cashflow_allocation", "How the spendable month is split among the flexible envelopes: the pool, each envelope's target, spent and available, the "
               "remainder, a banner when the targets exceed the pool, and a suggested split. Ids for `allocation_set` come from here.", _allocation,
               {"month": {"type": "string", "description": "YYYY-MM; only the current month has a pool. Default: the current one."}}),
    _read_tool("cashflow_alerts", "The person's cash-flow alert settings, the alerts derived now, what would be sent and why it waits, and what was sent before. "
               "References for `alert_snooze` come from here.", _alerts),
)


def register_all() -> None:
    """Registers the tools. Called at import only while the flag is on (the tests call it to check the declarations)."""
    register(FINANCE_CASHFLOW_WRITE)
    for t in READ_TOOLS:
        register(t)


if finance_writes.cashflow_agent_enabled():
    register_all()
