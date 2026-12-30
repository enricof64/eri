# SPDX-License-Identifier: MPL-2.0
"""Feeds `cashflow_spendable.spendable` from what the person has (docs/dev/eri-finance-cashflow.md 3.2, 3.8, 3.9, slice CF5): the cash of the personal pool by account role, the
occurrences of CF3, the reserves of CF4, the goal contributions and debt minimums, the household contribution and the confirmed income. Read only; every store is passed in, so
the same function serves the route, the tests and a later agent tool. The pools are the role groups of 3.9: the personal pool is income + spending (merged), the household pool
is the shared account, savings are reserves, and a side activity is out of the personal numbers. With no role set the stored `liquidity_role` decides, as before."""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import cashflow_occurrence as CO, cashflow_period as CP, cashflow_reserves as CRes, recurring_share as RS
from .cashflow_spendable import (Bill, DebtIn, GoalIn, Household, Inputs, MonthIn, Period, ReserveIn, daily_variable, month_bounds, month_window)
from .merchants import normalise
from .types import PlanAccount, PlanTx

Attr = Callable[[PlanTx], Optional[Tuple[int, str]]]     # the person's part of one movement (cents, signed) and the source of the split, None when not joint

LIVE = ("expected", "late")
SHARE_BP = 5000                      # 3.9: the equal split of §920, said on the screen as «assumed 50%». The fallback only: with the attribution on (books slice C) the person's own share is used
HOUSEHOLD_MONTHS = 3
FLOW_BACK_DAYS = 130


def _c(euros: float) -> int:
    return int(round(euros * 100))


def pools_of(accounts: Mapping[str, PlanAccount], roles: Iterable[Tuple[str, str, Optional[int]]]) -> Dict[str, Dict[str, Any]]:
    """`{account: {pool, liquidity, roles}}`: the pool that PAYS from an account and its cash class. A tagged account follows its tags (3.9: the union of the pools, the most
    cautious class); an untagged one follows its stored liquidity role (`spendable` is the personal pool, `reserve` savings, anything else out of the numbers)."""
    res = CP.resolve_roles(roles)
    out: Dict[str, Dict[str, Any]] = {}
    for a, acc in accounts.items():
        if a in res:
            pools = res[a]["pools"]
            pool = "personal" if "personal" in pools else "household" if "household" in pools else (pools[0] if pools else "other")
            out[a] = {"pool": pool, "liquidity": res[a]["liquidity"], "roles": res[a]["roles"]}
        else:
            liq = acc.role
            out[a] = {"pool": {"spendable": "personal", "reserve": "savings"}.get(liq, "other"), "liquidity": liq, "roles": []}
    return out


def liquidity(accounts: Mapping[str, PlanAccount], pools: Mapping[str, Mapping[str, Any]], balances: Mapping[str, Optional[int]],
              last_booked: Mapping[str, Optional[date]], today: date, stale_days: int) -> Tuple[Optional[int], List[str], List[str]]:
    """`(L, stale labels, missing notes)`: the booked balances of the personal pool's cash accounts (class `spendable`), never a card, never a household or activity account."""
    cash = sorted(a for a, p in pools.items() if p["liquidity"] == "spendable" and a in accounts and not accounts[a].is_card)
    unknown = [a for a in cash if balances.get(a) is None]
    missing = [f"{len(unknown)} account(s) of the personal pool have no balance"] if unknown else []
    stale = [accounts[a].name or a for a in cash if last_booked.get(a) is None or (today - last_booked[a]).days > stale_days]
    if not cash or len(unknown) == len(cash):
        return None, stale, missing + ([] if cash else ["no account of the personal pool has a balance"])
    return sum(balances[a] for a in cash if balances.get(a) is not None), stale, missing


def _flow_pairs(pairs: Sequence[Mapping[str, Any]], pools: Mapping[str, Mapping[str, Any]]) -> List[Tuple[date, int, str, str]]:
    """The person's own transfers between two POOLS (24.1: a pool flow, never income or spend): `(day, cents, from pool, to pool)`."""
    out = []
    for p in pairs:
        a, b = pools.get(p["out_account"]), pools.get(p["in_account"])
        if a and b and a["pool"] != b["pool"]:
            out.append((date.fromisoformat(p["out_day"]), int(p["amount_cents"]), a["pool"], b["pool"]))
    return sorted(out)


def _months(today: date, k: int) -> List[Tuple[int, int]]:
    y, m = today.year, today.month
    out = []
    for _ in range(k):
        m -= 1
        if m < 1:
            m, y = 12, y - 1
        out.append((y, m))
    return out


def _clamp(y: int, m: int, day: int) -> date:
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))


def household(pairs: Sequence[Mapping[str, Any]], pools: Mapping[str, Mapping[str, Any]], txs: Sequence[PlanTx], today: date, first_day: Optional[date], attr: Optional[Attr] = None) -> Household:
    """3.9: the person's recurring contribution to the household account when one exists (an own transfer personal -> household, seen in the last three full months),
    else the person's share of the household account's own costs: the attribution's (`attr`, books slice C: an agreed or private percentage) where it knows one,
    else the assumed 50%. `attr(tx)` is the person's part of that movement in cents (negative for an outflow) and where it comes from (`agreed`, `private`, `default`), or None
    for an account that is not joint. Never both: counted once."""
    flows = [f for f in _flow_pairs(pairs, pools) if f[2] == "personal" and f[3] == "household"]
    full = [(y, m) for y, m in _months(today, HOUSEHOLD_MONTHS) if first_day is None or date(y, m, 1) >= first_day]
    by_month: Dict[Tuple[int, int], int] = {}
    for d, c, _a, _b in flows:
        by_month[(d.year, d.month)] = by_month.get((d.year, d.month), 0) + c
    seen = [by_month[k] for k in full if k in by_month]
    booked = (today.year, today.month) in by_month
    if seen:
        days = sorted(d.day for d, _, _, _ in flows if (d.year, d.month) in full)
        day = days[len(days) // 2]
        due = _clamp(today.year, today.month, day)
        if due < today:
            y, m = (today.year + (today.month == 12), today.month % 12 + 1)
            due = _clamp(y, m, day)
        return Household("transfer", sum(seen) // len(seen), due, booked)
    hh = {a for a, p in pools.items() if p["pool"] == "household"}
    if not hh or not full:
        return Household()
    plain = mine = 0                    # the outflows with no attribution (taken at SHARE_BP) and the person's own part of the others
    out = 0
    explicit = False
    for t in txs:
        if t.account in hh and not t.pending and t.cents < 0 and t.tipo not in ("trasferimento", "investimento") and (t.day.year, t.day.month) in full:
            out += -t.cents
            a = attr(t) if attr else None
            if a is None:
                plain += -t.cents
            else:
                mine += -a[0]
                explicit = explicit or a[1] != "default"
    if not out:
        return Household()
    n = len(full)
    monthly = (plain // n) * SHARE_BP // 10000 + mine // n
    return Household("share", monthly, None, False, (plain * SHARE_BP // 10000 + mine) * 10000 // out, explicit)


def _income_dates(sch, stream: Mapping[str, Any], first: date, last: date, hol: frozenset) -> List[date]:
    """The dates a CONFIRMED income schedule expects inside [first, last] (the rule of the schedule; an irregular one has none)."""
    if sch.rule_kind == "irregular":
        return []
    if sch.rule_kind == "every_n_weeks":
        step = int(sch.anchor.get("days") or 0)
        if step <= 0:
            return []
        d = date.fromisoformat(stream["last_date"])
        while d < first:
            d += timedelta(days=step)
        out = []
        while d <= last:
            out.append(d)
            d += timedelta(days=step)
        return out
    out: List[date] = []
    y, m = first.year, first.month
    while date(y, m, 1) <= last:                                  # a calendar month is one pass; a pay-aligned month (3.8) can span two
        e = CP.expected(sch.rule_kind, sch.anchor, y, m, hol)
        if e is not None and first <= e <= last:
            out.append(e)
        y, m = y + (m == 12), m % 12 + 1
    return out


def month_income(schedules: Sequence[Any], streams: Sequence[Mapping[str, Any]], first: date, last: date, hol: frozenset) -> Tuple[List[Tuple[str, int]], int, List[str]]:
    by = {s["id"]: s for s in streams}
    rows: List[Tuple[str, int]] = []
    paydays = 0
    notes: List[str] = []
    for sch in sorted(schedules, key=lambda s: s.stream_id):
        s = by.get(sch.stream_id)
        if s is None:
            notes.append("a confirmed income schedule has no stream in the history now: it is not counted")
            continue
        days = _income_dates(sch, s, first, last, hol)
        if sch.rule_kind == "irregular":
            notes.append("an irregular income is not counted in the month plan")
        for _ in days:
            rows.append((s["key"], int(s["median_cents"])))
        if sch.is_primary:
            paydays += len(days)
    return rows, paydays, notes


async def assemble(*, person: str, today: date, pay: Mapping[str, Any], txs: Sequence[PlanTx], accounts: Mapping[str, PlanAccount], balances: Mapping[str, Optional[int]],
                   last_booked: Mapping[str, Optional[date]], roles: Iterable[Tuple[str, str, Optional[int]]], schedules: Sequence[Any], items_store, occ_store, reserve_store,
                   goal_store, pairs: Sequence[Mapping[str, Any]], env_rows: Sequence[Any] = (), auto: bool = False, holidays: Iterable[date] = (), min_runway: int = 3,
                   cap_bp: int = 1500, stale_days: int = 3, pending_cards: int = 0, month_mode: str = "calendar", activity_sweep_cents: int = 0, attr: Optional[Attr] = None, env=None, transport=None, sweep_months: int = 0,
                   shares: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Everything `spendable()` needs, plus `extra` (the numbers the screen shows beside it). Nothing is written."""
    hol = frozenset(holidays)
    pl = pay["period"]
    period = Period(date.fromisoformat(pl["start"]), date.fromisoformat(pl["end"]), pl["days_total"], pl["days_elapsed"], pl["days_left"], pl["basis"])
    pools = pools_of(accounts, roles)
    L, stale, missing = liquidity(accounts, pools, balances, last_booked, today, stale_days)
    items = await items_store.items(person)
    item_of = {i.sid: i for i in items}
    recent = [t for t in txs if (today - t.day).days <= CO.HISTORY_DAYS]
    occ = await CO.read(items_store, occ_store, person, recent, today, auto=auto, env=env, transport=transport)
    res = await CRes.read(items_store, reserve_store, person, txs, today, pay, holidays=hol, min_runway=min_runway, cap_bp=cap_bp, env=env, transport=transport)
    goals = await goal_store.goals(person)
    debts = RS.scale_debts(await goal_store.debts(person), (shares or {}).get("loans", ()))       # SPEC 1010.1: a loan's instalment at the person's quota
    carried = {g.recurring_sid: "goal" for g in goals if g.recurring_sid and not g.achieved}
    carried.update({d.recurring_sid: "debt" for d in debts if d.recurring_sid})
    rmap = {r["sid"]: r for r in res["reserves"]}
    has_reserve = {i.sid for i in items if i.state == "active" and i.reserve_mode in ("sinking", "smoothed")}
    bills: List[Bill] = []
    manual: List[Tuple[str, int]] = []
    other_pool = 0
    first, last, label, aligned = month_window(today, period.start, period.end, month_mode)
    fixed: List[Tuple[str, int]] = []
    for r in occ["occurrences"]:
        it = item_of.get(r["sid"])
        if it is None or r["direction"] != "out":
            continue
        pool = pools.get(it.account, {}).get("pool", "personal" if not pools else "other")
        row = {"direction": r["direction"], "cadence": it.cadence, "account_id": it.account}
        mine = lambda v, _r=r, _row=row: RS.occurrence_part(_c(_r["expected"]), _c(v), _row, today, shares)  # noqa: E731 — the quota of the recurring rows (SPEC 1010.1)
        cents = mine(r["expected"])
        d = date.fromisoformat(r["due"])
        if r["state"] == "manual_paid" and pool == "personal":
            manual.append((r["occ"], mine(r.get("manual_paid_amount", r["expected"]))))
        if r["state"] in LIVE:
            if pool != "personal":
                other_pool += 1 if d <= period.end else 0
            else:
                rs = rmap.get(r["sid"])
                bills.append(Bill(r["occ"], r["label"], d, cents, r["state"], pool, _c(rs["funded"]) if rs else 0, rs is not None, carried.get(r["sid"], ""), "out"))
        if pool == "personal" and first <= d <= last and r["state"] != "skipped" and r["sid"] not in has_reserve and r["sid"] not in carried:
            fixed.append((r["label"], cents))
    reserves = [ReserveIn(r["sid"], r["label"], date.fromisoformat(r["due"]), _c(r["planned"]), _c(r["funded"]), _c(r["earmarked_so_far"]) + _c(r["funded"]),
                          _c(r["set_aside_this_payday"]), _c(r["per_month"])) for r in res["reserves"]]
    gin = [GoalIn(g.goal_id, g.name, g.contribution_cents, g.kind, g.recurring_sid) for g in goals if not g.achieved]
    nxt: Dict[str, date] = {}
    for r in occ["occurrences"]:
        if r["state"] in LIVE and r["sid"] in carried:
            due = max(date.fromisoformat(r["due"]), today) if r["state"] == "late" else date.fromisoformat(r["due"])     # an overdue payment is still owed: due today
            nxt[r["sid"]] = min(nxt[r["sid"]], due) if r["sid"] in nxt else due
    din = []
    for d in debts:
        due: Optional[date] = None
        if d.recurring_sid:
            due = nxt.get(d.recurring_sid, date.max)
        elif d.next_due is not None:
            due = d.next_due
        elif d.due_day:
            due = _clamp(today.year, today.month, d.due_day)
            if due < today:
                due = _clamp(today.year + (today.month == 12), today.month % 12 + 1, d.due_day)
        din.append(DebtIn(d.id, d.label, d.min_payment_cents, due, d.recurring_sid, d.every, d.insurance_cents(due if due is not None and due != date.max else today)))
    committed = [e for e in env_rows if getattr(e, "kind", "") != "system" and (getattr(e, "protect", False) or getattr(e, "kind", "") == "fixed")]
    E = sum(max(0, e.available) for e in committed)
    pa = {a for a, p in pools.items() if p["pool"] == "personal"}
    rows = [(t.day, t.cents, normalise(t.desc or t.merchant).key, t.account) for t in txs if not t.pending and t.tipo not in ("trasferimento", "investimento")]
    fx = [(i.key, i.account) for i in items if i.state == "active" and i.direction == "out" and i.key]
    median, spent = daily_variable(rows, fx, pa, today, period.start)
    inc_rows, paydays, notes = month_income(schedules, pay.get("streams", ()), first, last, hol)
    h = household(pairs, pools, txs, today, min((t.day for t in txs), default=None), attr)
    if not schedules:
        missing.append("no income schedule is confirmed: the month plan has no income")
    if activity_sweep_cents <= 0 and sweep_months:                  # nothing configured: the mean of the past sweeps stands in (a configured amount always wins)
        from . import cashflow_sweep as SW
        learned = SW.learn(pairs, pools, today, sweep_months)
        activity_sweep_cents = learned.monthly_cents if learned else 0
    sweep, landed = _sweep(activity_sweep_cents, pools, pairs, first, last, notes)
    month = MonthIn(label, inc_rows, fixed, max(1, paydays), spent_variable_in_month(txs, fx, pa, first, today), sweep, landed, "pay_aligned" if aligned else "calendar",
                    (first, last) if aligned else None)
    x = Inputs(today=today, period=period, liquidity=L, bills=bills, manual_paid=manual, reserves=reserves, irregular_cents=_c(res["totals"]["irregular_per_month"]),
               household=h, goals=gin, debts=din, envelopes_cents=E, pending_cards=pending_cards, month=month, spent_variable_cents=spent,
               median_daily_variable_cents=median, stale=stale, missing=missing, other_pool_bills=other_pool)
    return {"inputs": x, "notes": notes, "engine": {"occurrences": occ["engine"], "reserves": res["engine"]}}


def _sweep(configured: int, pools: Mapping[str, Mapping[str, Any]], pairs: Sequence[Mapping[str, Any]], first: date, last: date, notes: List[str]) -> Tuple[int, int]:
    """23.5, the part that needs no activity ledger: the fixed monthly amount the person expects from their side activity, as its own line of the month plan, and what of
    it has already LANDED (a paired own transfer from an activity account to the personal pool inside the window). In cash terms it counts only once it has landed: the
    balance of the personal pool already holds it, so `until_payday` is untouched. `(0, 0)` while it is off or there is no activity account (said in `notes`)."""
    if configured <= 0:
        return 0, 0
    if not any(p["pool"] == "activity" for p in pools.values()):
        notes.append("an expected sweep from a side activity is set but no account has the side-activity role: it is not in the month plan")
        return 0, 0
    landed = sum(c for d, c, a, b in _flow_pairs(pairs, pools) if a == "activity" and b == "personal" and first <= d <= last)
    return configured, landed


def spent_variable_in_month(txs: Sequence[PlanTx], fixed: Iterable[Tuple[str, str]], personal: Iterable[str], first: date, today: date) -> int:
    fx, acc = frozenset(fixed), frozenset(personal)
    total = 0
    for t in txs:
        if t.pending or t.tipo in ("trasferimento", "investimento") or t.cents >= 0 or t.account not in acc or not first <= t.day <= today:
            continue
        k = normalise(t.desc or t.merchant).key
        if not (k and (k, t.account) in fx):
            total -= t.cents
    return total
