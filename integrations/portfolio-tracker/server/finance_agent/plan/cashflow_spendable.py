# SPDX-License-Identifier: MPL-2.0
"""The spendable amount, computed ONCE (docs/dev/eri-finance-cashflow.md 3.2, 3.3, 3.4, 3.8, 3.9, slice CF5). Pure arithmetic on integer cents: `spendable()` takes plain
inputs and returns both figures, so nothing here has a store, a clock or a network (10.1 places the safe-to-spend arithmetic in Python, next to `afford.py`).

* «Disponibile fino alla paga» (`until_payday`, 3.2): `safe = L - R - E - S - G - D - C - P`, from the CASH side of the personal pool. The buffer and the expected
  variable spend are NOT in it (3.2), so `afford(X=0, include_variable=false, buffer=0)` equals it when the two look at the same window (a test asserts it).
* «Spendibile nel mese» (`month`, 3.8): the income-based plan of one calendar month, `income - fixed - household - reserve set-aside - goals - debts`; the same
  function, the same terms. The Allocation (CF8) spends from it and never recomputes it.

No double count (3.4): a bill counts in `R` as `max(0, A - F)` once it is due inside the period; before that a reserve counts in `S` as the accrued target at the
period end minus what is funded, never both; a bill that a goal or a debt already carries counts there only; a bill paid from another pool is not in the personal
numbers; a manual-paid bill counts in `P` until the booked movement arrives. The headline can be negative and is never clamped; the daily allowance is.

Nothing is advice and nothing is moved: a reserve is an earmark in ERI's books, a goal contribution and a debt minimum are the person's own numbers."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

LIVE_STATES = ("expected", "late")           # an occurrence that still has to be paid; paid, changed, early, duplicate and skipped are out; suggested and review are booked
MONTHLY_FULL_DAYS = 25                       # a pay period at least this long carries one monthly amount; a shorter one carries a share of it


def per_period(monthly_cents: int, days_total: int) -> int:
    """A monthly amount that has no date, for one pay period: the whole of it for a period of 25 days or more, else the share of 30 days (half up)."""
    return monthly_cents if days_total >= MONTHLY_FULL_DAYS else (monthly_cents * max(1, days_total) + 15) // 30


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    days_total: int
    days_elapsed: int
    days_left: int
    basis: str = "schedule"


@dataclass(frozen=True)
class Bill:
    """An occurrence of a recurring item (CF3) as the spendable reads it. `amount_cents` is the EXPECTED amount; `funded_cents` what a reserve already holds."""
    id: str
    label: str
    due: date
    amount_cents: int
    state: str = "expected"              # expected | late (other states are filtered by the caller; the function ignores them too)
    pool: str = "personal"
    funded_cents: int = 0
    reserve: bool = False
    covered_by: str = ""                 # "goal" or "debt": that term carries it, so it is not also in R (3.4)
    direction: str = "out"


@dataclass(frozen=True)
class ReserveIn:
    id: str
    label: str
    due: date
    planned_cents: int
    funded_cents: int
    accrued_end_cents: int               # the accrued target AFTER the first payday (the period end), from `cf_reserve_plan`
    set_aside_cents: int                 # the set-aside of this payday
    per_month_cents: int


@dataclass(frozen=True)
class Household:
    basis: str = "none"                  # transfer (the person's own recurring transfer) | share (the assumed share of the household account's costs) | none
    monthly_cents: int = 0
    due: Optional[date] = None           # the usual day of the transfer; None for a share
    booked_this_month: bool = False      # a contribution already left this calendar month
    assumed_bp: int = 0                  # share only: the person's share of the household account's costs (5000 = 50%)
    attributed: bool = False             # share only: at least one movement was split by an agreed or private attribution (books slice C), not by the equal default


@dataclass(frozen=True)
class GoalIn:
    id: str
    name: str
    contribution_cents: int
    kind: str = "per_month"
    covers: str = ""                     # the recurring item that is this standing order


@dataclass(frozen=True)
class DebtIn:
    id: str
    label: str
    min_cents: int
    due: Optional[date] = None           # the next instalment date, when known
    covers: str = ""
    every: str = "month"
    insurance_cents: int = 0             # the loan insurance due with the instalment, apart from `min_cents` (principal + interest)


@dataclass(frozen=True)
class MonthIn:
    month: str                           # YYYY-MM
    income: Sequence[Tuple[str, int]] = ()                 # (label, cents) of each confirmed income landing in the month
    fixed: Sequence[Tuple[str, int]] = ()                  # (label, cents) of each confirmed recurring bill of the month with no reserve and paid from the personal pool
    paydays: int = 1                                       # paydays in the month (the base of a per-payday goal), at least 1
    actual_variable_cents: int = 0
    activity_sweep_cents: int = 0                          # 23.5: zero unless the person enabled it
    activity_sweep_landed_cents: int = 0                   # what of it has already landed in the personal pool inside the window (an own transfer, paired)
    mode: str = "calendar"                                 # calendar | pay_aligned (3.8: from one payday to the day before the next)
    window: Optional[Tuple[date, date]] = None             # the first and last day of the month plan when it is pay-aligned


@dataclass(frozen=True)
class Inputs:
    today: date
    period: Period
    liquidity: Optional[int]
    bills: Sequence[Bill] = ()
    manual_paid: Sequence[Tuple[str, int]] = ()
    reserves: Sequence[ReserveIn] = ()
    irregular_cents: int = 0             # the capped monthly set-aside of the irregular buckets (6.2), one month of it is held per period
    household: Household = field(default_factory=Household)
    goals: Sequence[GoalIn] = ()
    debts: Sequence[DebtIn] = ()
    envelopes_cents: int = 0             # E: the unspent part of the protected and fixed limits (the afford term, 3.2)
    pending_cards: int = 0               # C
    month: Optional[MonthIn] = None
    spent_variable_cents: int = 0        # variable spend since the period start (the opening value is derived, nothing is stored)
    median_daily_variable_cents: Optional[int] = None
    stale: Sequence[str] = ()
    missing: Sequence[str] = ()
    other_pool_bills: int = 0            # how many bills were left out because another pool pays them (shown, not counted)


def _inside(d: date, today: date, end: date) -> bool:
    return today <= d <= end


def _household_due(h: Household, today: date, end: date, days_total: int) -> int:
    if h.basis == "transfer" and h.monthly_cents > 0:
        return h.monthly_cents if h.due is not None and not h.booked_this_month and _inside(h.due, today, end) else 0
    if h.basis == "share":
        return per_period(h.monthly_cents, days_total)
    return 0


def _goal_period(g: GoalIn, days_total: int) -> int:
    return g.contribution_cents if g.kind == "per_payday" else per_period(g.contribution_cents, days_total)


def _debt_period(d: DebtIn, today: date, end: date, days_total: int) -> int:
    total = d.min_cents + d.insurance_cents
    if d.due is None:
        return per_period(total, days_total)
    return total if _inside(d.due, today, end) else 0


def spendable(x: Inputs) -> Dict[str, Any]:
    p, today = x.period, x.today
    live = [b for b in x.bills if b.direction == "out" and b.state in LIVE_STATES and b.due <= p.end]
    mine = [b for b in live if b.pool == "personal"]
    counted = [b for b in mine if not b.covered_by]
    r_rows = [{"id": b.id, "label": b.label, "due": b.due.isoformat(), "state": b.state, "expected_cents": b.amount_cents, "funded_cents": b.funded_cents,
               "cents": max(0, b.amount_cents - b.funded_cents), "reserve": b.reserve} for b in sorted(counted, key=lambda b: (b.due, b.id))]
    r_bills = sum(r["cents"] for r in r_rows)
    r_house = _household_due(x.household, today, p.end, p.days_total)
    R = r_bills + r_house
    due_ids = {b.id.split(":")[0] for b in live if b.reserve}
    s_rows = []
    for r in sorted(x.reserves, key=lambda r: r.id):
        if r.due <= p.end or r.id in due_ids:       # due inside the period: it counts in R (minus what is funded), never also here (3.4)
            continue
        s_rows.append({"id": r.id, "label": r.label, "due": r.due.isoformat(), "cents": max(0, r.accrued_end_cents - r.funded_cents), "set_aside_cents": r.set_aside_cents})
    S = sum(r["cents"] for r in s_rows) + x.irregular_cents
    flow = sum(r["set_aside_cents"] for r in s_rows) + x.irregular_cents
    g_rows = [{"id": g.id, "name": g.name, "cents": _goal_period(g, p.days_total), "kind": g.kind} for g in sorted(x.goals, key=lambda g: g.id) if g.contribution_cents > 0]
    G = sum(r["cents"] for r in g_rows)
    d_rows = [{"id": d.id, "label": d.label, "cents": _debt_period(d, today, p.end, p.days_total), "due": d.due.isoformat() if d.due else None,
               **({"insurance_cents": d.insurance_cents} if d.insurance_cents else {})}
              for d in sorted(x.debts, key=lambda d: d.id) if d.min_cents > 0]
    D = sum(r["cents"] for r in d_rows)
    P = sum(c for _, c in x.manual_paid)
    E, C = x.envelopes_cents, x.pending_cards
    notes: List[str] = []
    if x.household.basis == "share":
        if x.household.attributed:
            notes.append(f"household share {x.household.assumed_bp / 100:g}% of the household account's costs, from your attribution of it (no recurring contribution found)")
        else:
            notes.append(f"household share assumed {x.household.assumed_bp / 100:g}% of the household account's costs (no recurring contribution found)")
    if x.other_pool_bills:
        notes.append(f"{x.other_pool_bills} bill(s) paid from another pool are not in these numbers")
    if p.basis != "schedule":
        notes.append("the pay period is a fallback or a fixed rule, not a detected payday")
    L = x.liquidity
    safe = None if L is None else L - R - E - S - G - D - C - P
    allowance = None if safe is None else max(0, safe) // p.days_left
    out: Dict[str, Any] = {
        "period": {"start": p.start.isoformat(), "end": p.end.isoformat(), "days_total": p.days_total, "days_elapsed": p.days_elapsed, "days_left": p.days_left, "basis": p.basis},
        "until_payday": None,
        "terms": {"L": L, "R": R, "E": E, "S": S, "G": G, "D": D, "C": C, "P": P},
        "lines": {"R": {"bills": r_rows, "household": r_house, "household_basis": x.household.basis}, "S": {"reserves": s_rows, "irregular": x.irregular_cents},
                  "G": g_rows, "D": d_rows, "P": [{"id": i, "cents": c} for i, c in x.manual_paid]},
        "set_aside_this_payday_cents": flow, "notes": notes, "stale": list(x.stale), "missing": list(x.missing), "estimate": True,
    }
    if safe is not None:
        spent = x.spent_variable_cents
        # «variable spend since the start over itself plus what is still safe»: the share of the opening safe amount (safe + spent) already used. The opening value is
        # derived, not stored: the bills that left the balance since the start also left R, so only the variable spend moved the figure.
        used = None if spent + max(0, safe) <= 0 else spent * 10000 // (spent + max(0, safe))
        pace = None
        if x.median_daily_variable_cents is not None:
            usual = x.median_daily_variable_cents * p.days_left
            pace = {"median_daily_cents": x.median_daily_variable_cents, "usual_until_payday_cents": usual, "left_or_short_cents": safe - usual}
        out["until_payday"] = {"safe_to_spend_cents": safe, "shortfall": safe < 0, "daily_allowance_cents": allowance,
                               "allowance_remainder_cents": max(0, safe) - allowance * p.days_left, "period_used_bp": p.days_elapsed * 10000 // p.days_total,
                               "spend_used_bp": used, "pace": pace}
    out["month"] = _month(x) if x.month is not None else None
    return out


def _month(x: Inputs) -> Dict[str, Any]:
    m = x.month
    assert m is not None
    income = sum(c for _, c in m.income)
    fixed = sum(c for _, c in m.fixed)
    household = x.household.monthly_cents if x.household.basis in ("transfer", "share") else 0
    reserve = sum(r.per_month_cents for r in x.reserves) + x.irregular_cents
    goals = sum(g.contribution_cents * (max(1, m.paydays) if g.kind == "per_payday" else 1) for g in x.goals if g.contribution_cents > 0)
    debts = sum(d.min_cents + d.insurance_cents for d in x.debts if d.min_cents > 0)
    spendable_month = income + m.activity_sweep_cents - fixed - household - reserve - goals - debts
    out = {"month": m.month, "spendable_month_cents": spendable_month,
           "lines": {"income_expected": income, "activity_sweep": m.activity_sweep_cents, "fixed_recurring": fixed, "household_contribution": household,
                     "reserve_set_aside": reserve, "goals": goals, "debt_minimums": debts},
           "actual_variable_cents": m.actual_variable_cents, "paydays": max(1, m.paydays),
           "why_it_differs": "the month is an income-based plan; «until payday» is cash-based: it also reflects what you already spent and today's balance"}
    if m.activity_sweep_cents:                                     # additive: absent (and the bytes unchanged) while the sweep is off
        out["lines"]["activity_sweep_landed"] = m.activity_sweep_landed_cents
    if m.mode == "pay_aligned" and m.window is not None:
        out["window"] = {"mode": "pay_aligned", "from": m.window[0].isoformat(), "to": m.window[1].isoformat()}
    return out


# ── facts the assembler needs: variable spend, income dates ───────────────────────────────────────────

def daily_variable(rows: Iterable[Tuple[date, int, str, str]], fixed: Iterable[Tuple[str, str]], personal: Iterable[str], today: date, start: date) -> Tuple[Optional[int], int]:
    """`(usual (mean, outlier-capped) daily variable spend of the last three FULL months, variable spend since `start`)` in cents (9.1). `rows` are (day, cents, merchant key, account) of the person's
    movements AFTER the own-transfer pairing and without transfers, investments and pending ones; `fixed` the (key, account) of the person's active recurring items, whose payments
    are fixed costs and not variable spend. Only the personal pool's accounts. No full month the history covers: no figure. (The field keeps its historical name `median_daily_variable_cents`.)"""
    fx, acc = frozenset(fixed), frozenset(personal)
    mine = [(d, c, k, a) for d, c, k, a in rows if a in acc and c < 0 and not (k and (k, a) in fx)]
    since = sum(-c for d, c, _, _ in mine if start <= d <= today)
    every = [d for d, _, _, _ in rows]
    if not every:
        return None, since
    first = min(every)
    months = []
    y, m = today.year, today.month
    for _ in range(3):
        m -= 1
        if m < 1:
            m, y = 12, y - 1
        months.append((y, m))
    covered = [(y, m) for y, m in months if date(y, m, 1) >= first]
    if not covered:
        return None, since
    per: Dict[date, int] = {}
    for d, c, _, _ in mine:
        if (d.year, d.month) in covered:
            per[d] = per.get(d, 0) - c
    days = []
    for y, m in covered:
        n = (date(y + (m == 12), m % 12 + 1, 1) - date(y, m, 1)).days
        days += [per.get(date(y, m, k), 0) for k in range(1, n + 1)]
    return _usual_daily(days), since


def _usual_daily(days: Sequence[int]) -> int:
    """The expected variable spend of one day, from the daily totals of the covered months: their MEAN (the estimator of a sum), with the days
    above the 95th percentile of the NON-zero days capped at it so one exceptional purchase does not drive the pace. The median is wrong here:
    with lumpy spending most days are zero and it reads 0 although the month is not (10 days of 90 in a 30-day month: mean 30, median 0)."""
    spend = sorted(d for d in days if d > 0)
    cap = spend[max(0, -(-95 * len(spend) // 100) - 1)] if spend else 0
    return int(round(sum(min(d, cap) for d in days) / len(days))) if days else 0


def month_window(today: date, period_start: date, period_end: date, mode: str) -> Tuple[date, date, str, bool]:
    """`(first day, last day, label, pay-aligned)` of the month plan (3.8). `pay_aligned` is the pay period itself, from one payday to the day before the next, labelled by
    the month it starts in; a period with no day in it falls back to the calendar month."""
    if mode == "pay_aligned":
        last = period_end - timedelta(days=1)
        if last >= period_start:
            return period_start, last, period_start.strftime("%Y-%m"), True
    first, last = month_bounds(today)
    return first, last, today.strftime("%Y-%m"), False


def month_bounds(today: date) -> Tuple[date, date]:
    first = today.replace(day=1)
    nxt = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    return first, nxt - timedelta(days=1)
