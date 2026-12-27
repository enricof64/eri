# SPDX-License-Identifier: MPL-2.0
"""The reserves of the person (docs/dev/eri-finance-cashflow.md 5.5, 6, slice CF4): what a recurring item that costs a lot once or twice a year needs set
aside each payday, and the cap on the irregular ones. Read only: the numbers are an estimate fed by the person's accepted items, their paydays and
their own earmarks; nothing here moves money, writes a transaction or changes a number of the budget (the reserve is arithmetic for CF5 to subtract
on purpose). The schedule itself is the `cf_reserve_plan` op (`cashflow_match`, Rust or the Python reference).

An item has a reserve only when the person switched it on (`reserve_set`): `sinking` for a dated item (quarterly, semiannual, annual), `smoothed`
for an irregular bucket. A candidate never has one (principle 6). Funding is virtual by default (nothing is stored, the cash stays in a spendable
account); an earmark on one of the person's savings accounts (`earmark_set`) counts as funded for that reserve.

Discretionary spending, the base of the cap, is the average of the last three full calendar months of the person's outflows (those the history
covers), AFTER the own-transfer pairing (internal transfers are out) and without the payments of the person's active recurring items (fixed costs)."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import cashflow_match, cashflow_occurrence as CO, cashflow_period as CP
from .merchants import normalise
from .store_reserve import Earmark
from .store_subs import Item
from .types import PlanTx

DATED = ("quarterly", "semiannual", "annual")
PAYDAYS = 18                      # about a year and a half of paydays: the farthest due date a schedule looks at (an annual one) is under 13 months
FOLLOWING_FALLBACK_DAYS = 30


def _months(today: date, k: int):
    y, m = today.year, today.month
    m -= k
    while m < 1:
        m += 12
        y -= 1
    return y, m


def discretionary_monthly_cents(txs: Sequence[PlanTx], items: Iterable[Item], today: date) -> Optional[int]:
    """The average monthly discretionary outflow of the last three FULL calendar months the history covers; None when no full month is covered.
    Excluded: pending rows, transfers and investments (the own-transfer pairing already retags a paired leg as a transfer), and the payments of the
    person's ACTIVE recurring items (same merchant key and account), which are fixed costs and have their own reserve or line."""
    fixed = {(i.key, i.account) for i in items if i.state == "active" and i.direction == "out" and i.key}
    rows = [t for t in txs if not t.pending]
    if not rows:
        return None
    first = min(t.day for t in rows)
    want = {(y, m) for y, m in (_months(today, k) for k in (1, 2, 3)) if date(y, m, 1) >= first}       # a month is used only when the history covers all of it
    if not want:
        return None
    total = 0
    for t in rows:
        if (t.day.year, t.day.month) not in want or t.cents >= 0 or t.tipo in ("trasferimento", "investimento"):
            continue
        key = normalise(t.desc or t.merchant).key
        if key and (key, t.account) in fixed:
            continue
        total += -t.cents
    return total // len(want)


CYCLE_MONTHS = {"quarterly": 3, "semiannual": 6, "annual": 12}


def _shift_months(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    m += 1
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return date(y, m, min(d.day, (nxt - timedelta(days=1)).day))


def sinking_accrued_cents(planned: int, due: date, cadence: str, today: date, period_start: date, paydays: Sequence[date]) -> Tuple[int, int]:
    """What a sinking fund for `planned` cents due on `due` should hold at the START and at the END of the current pay period, accruing EVENLY from the previous
    occurrence (one cycle before the due date) and carried forward from period to period: `planned * k / n` where `n` is the number of
    pay periods of the whole cycle and `k` the number up to and including the next payday. The past periods are counted from the typical
    period length (the spacing of the coming paydays), because the history of paydays is not kept. Integer cents, deterministic.
    With no payday left before the due date the whole amount is due. A cycle that has just started holds one period's share."""
    ahead = [d for d in paydays if today <= d < due]
    if not ahead:
        return planned, planned
    gaps = sorted((b - a).days for a, b in zip(paydays, paydays[1:]) if b > a)
    step = gaps[len(gaps) // 2] if gaps else FOLLOWING_FALLBACK_DAYS
    cycle_start = _shift_months(due, -CYCLE_MONTHS.get(cadence, 12))
    elapsed = max(0, (period_start - cycle_start).days)
    past = int(elapsed / step + 0.5)
    n = past + len(ahead)
    return planned * past // n, min(planned, planned * (past + 1) // n)


def upcoming_paydays(pay: Mapping[str, Any], today: date, holidays: Iterable[date] = (), count: int = PAYDAYS) -> List[date]:
    """The next period boundaries from the `pay_period` answer (either engine): the end of the current period, then the primary income's own rule. With no
    regular income the boundaries are 30 days apart (the same fallback the period itself uses)."""
    hol = frozenset(holidays)
    end = date.fromisoformat(pay["period"]["end"])
    primary = next((s for s in pay.get("streams", ()) if s.get("primary")), None)
    out = [end] if end >= today else []
    cur = end
    while len(out) < count:
        if primary is None or primary["rule"] == "irregular":
            nxt = cur + timedelta(days=FOLLOWING_FALLBACK_DAYS)
        elif primary["rule"] == "every_n_weeks":
            nxt = cur + timedelta(days=primary["anchor"]["days"])
        else:
            nxt = CP._next_monthly(primary["rule"], primary["anchor"], cur, hol)
        if nxt <= cur:
            nxt = cur + timedelta(days=FOLLOWING_FALLBACK_DAYS)
        out.append(nxt)
        cur = nxt
    return out


def _planned(it: Item) -> int:
    edit = (it.flags or {}).get("edit") or {}
    if isinstance(edit.get("amount_cents"), int) and edit["amount_cents"] > 0:
        return edit["amount_cents"]
    planned = (it.flags or {}).get("planned_cents")
    return planned if isinstance(planned, int) and planned > 0 else int(round(it.last_amount * 100))


def _bucket_cents(it: Item) -> int:
    """The yearly weight of an irregular item: the person's edited amount (read as the amount per YEAR) wins, then the detector's annualised figure."""
    edited = ((it.flags or {}).get("edit") or {}).get("amount_cents")
    if isinstance(edited, int) and not isinstance(edited, bool) and edited > 0:
        return edited
    if it.annualised:
        return int(it.annualised)
    planned = (it.flags or {}).get("planned_cents")
    return planned if isinstance(planned, int) and planned > 0 else int(round(it.last_amount * 100))


async def read(items_store, reserve_store, person: str, txs: Sequence[PlanTx], today: date, pay: Mapping[str, Any], *, holidays: Iterable[date] = (),
               min_runway: int = 3, cap_bp: int = 1500, env=None, transport=None) -> Dict[str, Any]:
    items = await items_store.items(person)
    earmarks = await reserve_store.earmarks(person)
    funded: Dict[str, int] = {}
    for e in earmarks:
        funded[e.sid] = funded.get(e.sid, 0) + e.amount_cents
    mine = [i for i in items if i.state == "active" and i.reserve_mode in ("sinking", "smoothed")]
    reserves, buckets, due_of = [], [], {}
    for it in sorted(mine, key=lambda i: i.sid):
        if it.reserve_mode == "sinking" and it.cadence in DATED:
            due = CO.next_due(it, today)
            if due is not None and _planned(it) > 0:
                due_of[it.sid] = due
                reserves.append({"id": it.sid, "planned_cents": _planned(it), "funded_cents": funded.get(it.sid, 0), "due": due.isoformat()})
        elif it.reserve_mode == "smoothed" and it.cadence == "irregular" and _bucket_cents(it) > 0:
            buckets.append({"id": it.sid, "annualised_cents": _bucket_cents(it)})
    paydays = upcoming_paydays(pay, today, holidays)
    pstart = date.fromisoformat(pay["period"]["start"])
    cad = {i.sid: i.cadence for i in mine}
    accrued = {r["id"]: sinking_accrued_cents(r["planned_cents"], date.fromisoformat(r["due"]), cad.get(r["id"], "annual"), today, pstart, paydays)
               for r in reserves}
    disc = discretionary_monthly_cents(txs, items, today)
    plan = await cashflow_match.reserve_plan(today, {"paydays": [d.isoformat() for d in paydays], "min_runway_periods": min_runway, "irregular_cap_bp": cap_bp,
                                                     "discretionary_monthly_cents": disc, "reserves": reserves, "buckets": buckets}, env=env, transport=transport)
    label = {i.sid: (i.user_label or i.key) for i in items}
    euro = lambda c: round(c / 100, 2)   # noqa: E731
    out = []
    this = 0
    stock = 0
    for r in plan["reserves"]:
        first = r["schedule"][0]
        after = r["accrued_target_by_period"][0]["accrued_target_cents"]
        # a virtual reserve is not re-planned from zero each period: it accrues from the previous occurrence and carries forward
        before, after = accrued[r["id"]][0], max(after, accrued[r["id"]][1])
        set_aside = max(0, after - max(before, r["funded_cents"]))
        s = max(0, after - r["funded_cents"])
        this += set_aside
        stock += s
        out.append({"sid": r["id"], "label": label.get(r["id"], ""), "due": r["due"], "planned": euro(r["planned_cents"]), "funded": euro(r["funded_cents"]),
                    "need": euro(r["need_cents"]), "set_aside_this_payday": euro(set_aside), "next_payday": first["payday"],
                    "earmarked_so_far": euro(s), "per_month": euro(r["per_month_cents"]), "status": r["status"], "catch_up": r["catch_up"],
                    "runway_periods": r["runway_periods"], "schedule": [{"payday": x["payday"], "set_aside": euro(x["set_aside_cents"])} for x in r["schedule"]]})
    brows = [{"sid": b["id"], "label": label.get(b["id"], ""), "annualised": euro(b["annualised_cents"]), "per_month": euro(b["per_month_cents"]),
              "reserved": b["reserved"], "reason": b["reason"]} for b in plan["buckets"]]
    irr = plan["irregular"]
    return {"as_of": today.isoformat(), "engine": plan.get("engine", ""), "estimate": True, "reserves": out, "buckets": brows,
            "totals": {"set_aside_this_payday": euro(this), "earmarked_so_far": euro(stock), "irregular_per_month": euro(irr["total_cents"]),
                       "irregular_uncapped_per_month": euro(irr["uncapped_total_cents"]), "irregular_cap": None if irr["cap_cents"] is None else euro(irr["cap_cents"]),
                       "discretionary_monthly": None if disc is None else euro(disc), "over_cap": irr["over_cap"]},
            "paydays": [d.isoformat() for d in paydays[:6]],
            "basis": "An estimate from your accepted recurring items, your next paydays and your own earmarks. Nothing is moved and no other number changes: the money "
                     "stays where it is until the spendable amount (a later step) uses these figures."}
