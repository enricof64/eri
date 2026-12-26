# SPDX-License-Identifier: MPL-2.0
"""Server-side data of the two month charts (SPEC 943.14): the daily-spend calendar heatmap and the month waterfall. PURE, integer cents,
fed with transactions that already went through the single transfer filter (linked transfers never appear). Each answer carries the
numbers a table under the chart needs; a day with no data is 0 spent but listed in `empty_days`, never confused with missing months."""
from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date
from typing import Dict, Iterable, List, Sequence

from .types import PlanTx


def _in_month(t: PlanTx, month: str) -> bool:
    return t.day.strftime("%Y-%m") == month and not t.pending


def daily_spend(txs: Iterable[PlanTx], month: str, week_start: int = 1) -> Dict:
    y, m = int(month[:4]), int(month[5:7])
    n = calendar.monthrange(y, m)[1]
    per: Dict[int, int] = defaultdict(int)
    cnt: Dict[int, int] = defaultdict(int)
    for t in txs:
        if _in_month(t, month) and t.cents < 0 and t.tipo in ("uscita", ""):
            per[t.day.day] += -t.cents
            cnt[t.day.day] += 1
    days = []
    for d in range(1, n + 1):
        wd = date(y, m, d).weekday()                       # Monday = 0
        col = wd if week_start == 1 else (wd + 1) % 7
        days.append({"day": f"{month}-{d:02d}", "spent": per.get(d, 0), "count": cnt.get(d, 0), "weekday": col})
    mx = max((x["spent"] for x in days), default=0)
    return {"month": month, "week_start": week_start, "first_column": days[0]["weekday"], "days": days, "total": sum(per.values()),
            "max": mx, "empty_days": sum(1 for x in days if not x["count"]),
            "basis": "booked outflows of the month; linked transfers between own accounts excluded"}


def day_movements(txs: Iterable[PlanTx], day: str, names: Dict[str, str] = None, limit: int = 100) -> Dict:
    """The booked outflows of ONE day, the ones the heatmap cell adds up (same predicate as `daily_spend`: linked transfers never arrive here).
    Newest id last, capped; `total` and `count` are of the whole day even when the list is capped."""
    names = names or {}
    rows = [t for t in txs if t.day.isoformat() == day and not t.pending and t.cents < 0 and t.tipo in ("uscita", "")]
    items = [{"id": t.id, "amount_cents": -t.cents, "description": t.desc[:80], "category": t.category or None, "account": names.get(t.account, t.account)}
             for t in rows[:limit]]
    return {"day": day, "items": items, "total": sum(-t.cents for t in rows), "count": len(rows),
            "basis": "booked outflows of the day; linked transfers between own accounts excluded"}


def waterfall(txs: Sequence[PlanTx], month: str, fixed_categories: Iterable[str] = (), recurring_keys: Iterable[str] = (),
              groups: Dict[str, str] = None, top: int = 6) -> Dict:
    """income -> fixed -> recurring -> variable (by category group) -> savings/invested -> remaining (or a deficit step)."""
    fixed, rec, groups = set(fixed_categories), set(recurring_keys), groups or {}
    income = fx = rc = inv = 0
    var: Dict[str, int] = defaultdict(int)
    for t in txs:
        if not _in_month(t, month):
            continue
        if t.tipo == "investimento":
            inv += -t.cents
        elif t.cents > 0 and t.tipo in ("entrata", ""):
            income += t.cents
        elif t.cents < 0 and t.tipo in ("uscita", ""):
            if t.category in fixed:
                fx += -t.cents
            elif t.merchant in rec:
                rc += -t.cents
            else:
                var[groups.get(t.category, t.category or "uncategorised")] += -t.cents
    ranked = sorted(var.items(), key=lambda kv: -kv[1])
    shown, rest = ranked[:top], sum(v for _, v in ranked[top:])
    steps = [{"id": "income", "cents": income}, {"id": "fixed", "cents": -fx}, {"id": "recurring", "cents": -rc}]
    steps += [{"id": "variable", "label": k, "cents": -v} for k, v in shown]
    if rest:
        steps.append({"id": "variable", "label": "other", "cents": -rest})
    steps.append({"id": "invested", "cents": -inv})
    left = income - fx - rc - sum(var.values()) - inv
    steps.append({"id": "remaining" if left >= 0 else "deficit", "cents": left})
    return {"month": month, "steps": steps, "income": income, "remaining": left,
            "basis": "booked movements of the month; linked transfers excluded; recurring needs the subscriptions feature"}
