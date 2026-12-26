# SPDX-License-Identifier: MPL-2.0
"""Feeds the goal and debt what-ifs from what the person has (docs/dev/eri-finance-cashflow.md Appendix A, slice CF13). Read only: nothing here writes, and nothing here
changes `G` or `D` of the spendable amount (A.2.2: `D` only ever holds the MINIMUMS; an extra is the person's own and is shown, never subtracted).

* Paydays of a goal (A.1): the dates the person's CONFIRMED primary income schedule expects over the next months (so irregular pay dates are exact); a goal that is
  `per_month` takes the first payday of each calendar month, a `per_payday` goal every payday. With no confirmed schedule the next payday of the pay period and a month
  apart after it are used, and the answer says so.
* Debts (A.2): the person's active debts that have a balance (a manual entry or a loan record of §922). A debt without a balance is left out and named, never guessed. A
  loan paid every quarter or year is carried as its monthly equivalent (rounded half up), said in the notes. A debt owned jointly is read at the share the debt store
  already holds (A.2.1)."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import cashflow_appendix as AP, cashflow_spendable_read as CSR
from .cashflow_forecast import add_months
from .store_goal import DebtPlan, DebtTerm

EVERY_MONTHS = {"month": 1, "quarter": 3, "year": 12}
MAX_MONTHS = 120


def paydays(schedules: Sequence[Any], streams: Sequence[Mapping[str, Any]], today: date, months: int, kind: str, fallback_end: Optional[date],
            holidays: Iterable[date] = ()) -> Tuple[List[date], List[str]]:
    """The dates a contribution of `kind` (`per_payday` or `per_month`) lands over `months` calendar months from today's month: `(dates, notes)`."""
    hol = frozenset(holidays)
    by = {s["id"]: s for s in streams}
    notes: List[str] = []
    primary = [s for s in schedules if s.is_primary and s.stream_id in by and s.rule_kind != "irregular"]
    out: List[date] = []
    if primary:
        first = today.replace(day=1)
        for k in range(months):
            a = add_months(first, k)
            b = add_months(a, 1)
            last = date.fromordinal(b.toordinal() - 1)
            month_days = sorted({d for sch in primary for d in CSR._income_dates(sch, by[sch.stream_id], a, last, hol) if d >= today})
            out += month_days[:1] if kind == "per_month" else month_days
    else:
        notes.append("no income schedule is confirmed: the contributions are placed one month apart from the next payday of the pay period")
        start = fallback_end if fallback_end is not None and fallback_end >= today else today
        out = [add_months(start, k) for k in range(months)]
    return sorted(set(out)), notes


def goal_params(*, today: date, target_cents: int, current_cents: int, contribution_cents: int, kind: str, extras: Sequence[int], annual_rate_bp: int,
                target_date: Optional[date], schedules: Sequence[Any], streams: Sequence[Mapping[str, Any]], months: int, fallback_end: Optional[date],
                holidays: Iterable[date] = ()) -> Tuple[Dict[str, Any], List[str]]:
    days, notes = paydays(schedules, streams, today, months, kind, fallback_end, holidays)
    p: Dict[str, Any] = {"today": today.isoformat(), "target_cents": target_cents, "current_cents": current_cents, "contribution_cents": contribution_cents,
                         "paydays": [d.isoformat() for d in days], "annual_rate_bp": annual_rate_bp, "what_if": [{"extra_cents": x} for x in extras]}
    if target_date is not None:
        p["target_date"] = target_date.isoformat()
        if days and target_date > days[-1]:
            notes.append("the target date is past the paydays that were looked at: raise `months` to see it")
    if contribution_cents == 0:
        notes.append("no standing contribution is set for this goal: the line shows what the what-ifs add")
    return p, notes


def _monthly(d: DebtTerm) -> int:
    k = EVERY_MONTHS.get(d.every, 1)
    return d.min_payment_cents if k == 1 else (d.min_payment_cents + k // 2) // k


def debt_params(debts: Sequence[DebtTerm], plan: Optional[DebtPlan], query: Mapping[str, Any], today: date) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[str]]:
    """The request of `cf_debt_payoff`, the debts left out (with why) and the notes. `query` (strategy, extra_cents, roll, order, max_months) wins over the saved plan."""
    used, skipped, notes = [], [], []
    for d in sorted(debts, key=lambda x: x.id):
        if d.balance_cents is None:
            skipped.append({"id": d.id, "label": d.label, "why": "no balance is known"})
            continue
        if d.balance_cents == 0 or d.state != "active":
            continue
        if EVERY_MONTHS.get(d.every, 1) > 1:
            notes.append(f"«{d.label or d.id}» is paid every {d.every}: its monthly equivalent is used")
        used.append({"id": d.id, "balance_cents": d.balance_cents, "apr_bp": d.apr_bp, "min_payment_cents": _monthly(d), **({"due_day": d.due_day} if d.due_day else {})})
    base = plan or DebtPlan()
    strategy = query.get("strategy") or base.strategy
    p: Dict[str, Any] = {"start": today.strftime("%Y-%m"), "debts": used, "strategy": strategy,
                         "extra_cents": base.extra_cents if query.get("extra_cents") is None else query["extra_cents"],
                         "roll_freed_minimums": base.roll_freed_minimums if query.get("roll") is None else query["roll"]}
    if strategy == "custom":
        ids = {u["id"] for u in used}
        order = [o for o in (query.get("order") or list(base.order)) if o in ids]
        p["order"] = order
    if query.get("max_months"):
        p["max_months"] = query["max_months"]
    if not used:
        notes.append("no debt with a known balance: enter one with `debt_terms_set` (with its balance and rate) to see the payoff")
    return p, skipped, notes


def saved(plan: Optional[DebtPlan]) -> Optional[Dict[str, Any]]:
    return None if plan is None else {"strategy": plan.strategy, "extra_cents": plan.extra_cents, "roll_freed_minimums": plan.roll_freed_minimums, "order": list(plan.order)}


def present_debt(res: Mapping[str, Any], skipped: Sequence[Mapping[str, Any]], notes: Sequence[str], plan: Optional[DebtPlan]) -> Dict[str, Any]:
    return {**res, "skipped": list(skipped), "notes": list(notes), "saved_plan": saved(plan),
            "basis": "A projection with the rates and minimums you entered, assuming every payment is made. The baseline pays the minimums only. ERI pays nothing and moves nothing."}
