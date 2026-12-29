# SPDX-License-Identifier: MPL-2.0
"""The expected inflow of an income-producing side activity, learned from its past sweeps (a rental property is the typical case). A side activity has its own account
(role `side_activity`, the activity pool); its income counts for the personal budget ONLY when that account actually sweeps money to the personal pool, which the cash
layer already sees as a paired own transfer `activity -> personal` (a pool flow, never income or spend elsewhere).

For the forecast the sweep is predicted from history: the trailing months are summed per calendar month and the mean is taken over the months that HAD a sweep, so a
month without one (a vacancy, a late payout) does not drag the estimate down. At least `MIN_MONTHS` months are needed, otherwise nothing is projected. The usual day is
the median day of the sweeps. When this month's sweep has already landed it is REAL: it is in the balance, it is not projected again, and it joins the average, so the
next months follow it. Pure: no I/O, no clock, integer cents."""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

MIN_MONTHS = 2
DEFAULT_MONTHS = 6
MAX_MONTHS = 24
PERSONAL_POOLS = ("personal", "personal_income")


@dataclass(frozen=True)
class Sweep:
    monthly_cents: int          # the mean monthly sweep over the months that had one
    day: int                    # the usual day of the month (median of the sweeps)
    months_seen: int            # how many of the trailing months had a sweep
    window_months: int          # the window asked for
    booked_this_month: int      # cents already swept this calendar month (real), 0 when none
    last_cents: int             # the most recent month's total, for the screen


def _is_activity(pool: str) -> bool:
    return pool.startswith("activity")


def sweeps(pairs: Sequence[Mapping[str, Any]], pools: Mapping[str, Mapping[str, Any]]) -> List[Tuple[date, int]]:
    """The own transfers from an activity account to a personal-pool account: `(day, cents)`, oldest first."""
    out: List[Tuple[date, int]] = []
    for p in pairs:
        a, b = pools.get(p["out_account"]), pools.get(p["in_account"])
        if a and b and _is_activity(a["pool"]) and b["pool"] in PERSONAL_POOLS:
            c = int(p["amount_cents"])
            if c > 0:
                out.append((date.fromisoformat(p["out_day"]), c))
    return sorted(out)


def learn(pairs: Sequence[Mapping[str, Any]], pools: Mapping[str, Mapping[str, Any]], today: date, months: int = DEFAULT_MONTHS) -> Optional[Sweep]:
    """None when fewer than `MIN_MONTHS` months of the window had a sweep."""
    months = max(MIN_MONTHS, min(MAX_MONTHS, int(months)))
    idx = today.year * 12 + today.month - 1
    by_month: Dict[int, int] = {}
    days: List[int] = []
    for d, c in sweeps(pairs, pools):
        if d > today:
            continue
        k = d.year * 12 + d.month - 1
        if idx - months <= k <= idx:                    # the trailing `months` full months and the current one (a landed sweep is complete)
            by_month[k] = by_month.get(k, 0) + c
            days.append(d.day)
    if len(by_month) < MIN_MONTHS:
        return None
    totals = [by_month[k] for k in sorted(by_month)]
    mean = (sum(totals) + len(totals) // 2) // len(totals)
    if mean <= 0:
        return None
    days.sort()
    return Sweep(mean, days[len(days) // 2], len(totals), months, by_month.get(idx, 0), totals[-1])


def next_due(s: Sweep, today: date) -> date:
    """The next projected sweep: this month at the usual day while this month's sweep has not landed and the day is still ahead, otherwise next month. A sweep that is late
    (the usual day passed, nothing landed) is not counted until it lands: the balance is the truth, and the notes say so."""
    def clamp(y: int, m: int) -> date:
        return date(y, m, min(s.day, calendar.monthrange(y, m)[1]))
    here = clamp(today.year, today.month)
    if s.booked_this_month == 0 and here >= today:
        return here
    return clamp(today.year + (today.month == 12), today.month % 12 + 1)


def forecast_item(s: Sweep, today: date, has_activity_pool: bool) -> Dict[str, Any]:
    """The monthly repeating line for `cashflow_forecast_read.assemble`: a transfer activity -> personal when the activity pool is simulated, else an income of the
    personal pool. Labelled as an estimate; its `_source` is `sweep`."""
    due = next_due(s, today).isoformat()
    label = "rental and side-activity sweep (estimated)"
    row = {"id": "sweep:activity", "window": [due, due], "expected_cents": s.monthly_cents, "p": 1.0, "repeat": {"every_months": 1}, "_label": label, "_source": "sweep", "_state": "expected"}
    if has_activity_pool:
        return {**row, "from": "activity", "to": "personal"}
    return {**row, "kind": "income", "pool": "personal", "low_cents": s.monthly_cents, "high_cents": s.monthly_cents, "_account": ""}


def notes_for(s: Optional[Sweep], today: date) -> List[str]:
    if s is None:
        return ["no regular sweep from a side-activity account to the personal pool was seen: no estimated side-activity income is in the forecast"]
    out = [f"the estimated side-activity inflow is the mean of the {s.months_seen} month(s) with a sweep in the last {s.window_months}; a real sweep replaces the estimate as soon as it lands"]
    if s.booked_this_month == 0 and next_due(s, today).month != today.month:
        out.append("this month's sweep has not landed yet: it is not counted until it does")
    return out
