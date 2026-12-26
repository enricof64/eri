# SPDX-License-Identifier: MPL-2.0
"""ERI Finance: the arithmetic behind the read contract (SPEC §900).

Pure functions, no I/O, no vendor. Every one has a shared test vector in
`integrations/portfolio-tracker/contract/finance-read-v1/golden_vectors.json`
(invented numbers): the same file feeds the Kotlin and the web tests, so the
three implementations cannot drift.

Conventions (written here once, on purpose):
- a return series is `(day, value_at_end_of_day, flow_during_the_day)`; a flow
  (deposit +, withdrawal -) is assumed to land at the END of its day, so the
  return of that day excludes it and it counts as capital from the next day;
- fractions, never percentages (0.052 = 5.2 %);
- the money-weighted return is the annualised internal rate of return of the
  dated flows plus the final value; the time-weighted return is the chained
  sub-period return. They answer different questions and are always labelled.
"""
from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .. import cashflow, portfolio
from .contract import PERIODS

EPS = 1e-9


# ── periods ─────────────────────────────────────────────────────────────────

def period_start(code: str, today: date, first: Optional[date] = None) -> date:
    """Start day of a period chip; `ALL` starts at `first` (or one year ago)."""
    code = (code or "ALL").upper()
    if code not in PERIODS:
        raise ValueError(f"period must be one of {', '.join(PERIODS)}")
    if code == "1D":
        return today - timedelta(days=1)
    if code == "7D":
        return today - timedelta(days=7)
    if code == "1M":
        return month_back(today, 1)
    if code == "3M":
        return month_back(today, 3)
    if code == "6M":
        return month_back(today, 6)
    if code == "YTD":
        return date(today.year, 1, 1)
    if code == "1Y":
        return month_back(today, 12)
    return first or month_back(today, 12)


def month_back(d: date, n: int) -> date:
    """`d` shifted `n` months back (a negative `n` goes forward), the day clamped to the target month's length.

    Plain divmod on the month index, so any `n` and any month wrap the year correctly (December + 1 is January).
    Raises ValueError when the result falls outside the years `date` can hold."""
    y, m0 = divmod(d.year * 12 + d.month - 1 - n, 12)
    if not 1 <= y <= 9999:
        raise ValueError("month out of range")
    return date(y, m0 + 1, min(d.day, calendar.monthrange(y, m0 + 1)[1]))


# ── returns ─────────────────────────────────────────────────────────────────

def twr(points: Sequence[Tuple[date, float, float]]) -> Optional[float]:
    """Chained time-weighted return over `(day, end_value, flow)` points sorted
    by day (the first point is the opening value, its flow is ignored).
    None when there is nothing to chain (fewer than 2 points) or a sub-period
    starts from a non-positive value."""
    pts = sorted(points, key=lambda p: p[0])
    if len(pts) < 2:
        return None
    growth = 1.0
    prev = pts[0][1]
    for _, value, flow in pts[1:]:
        if prev <= EPS:
            if abs(value - flow) <= EPS:        # nothing was invested in this sub-period: skip it
                prev = value
                continue
            return None
        growth *= (value - flow) / prev
        prev = value
    return growth - 1.0


def modified_dietz(start_value: float, end_value: float, flows: Sequence[Tuple[date, float]],
                   start: date, end: date) -> Optional[float]:
    """Return over a period with dated flows, each weighted by the time it was
    invested. The approximation of the time-weighted return when the daily
    values are not available."""
    span = (end - start).days
    if span <= 0:
        return None
    weighted = sum(f * ((end - d).days / span) for d, f in flows if start <= d <= end)
    base = start_value + weighted
    if base <= EPS:
        return None
    return (end_value - start_value - sum(f for d, f in flows if start <= d <= end)) / base


def mwr(flows: Sequence[Tuple[date, float]], end_value: float, end: date) -> Optional[float]:
    """Annualised money-weighted return. `flows` are the investor's contributions (deposits
    positive, withdrawals negative); the end value is paid back at `end`."""
    series = [(d, -a) for d, a in flows if a] + [(end, end_value)]
    return portfolio.xirr(series)


def annualise(ratio: Optional[float], days: int) -> Optional[float]:
    """A return over `days` as a yearly rate. Under 30 days it is not meaningful: None."""
    if ratio is None or days < 30 or ratio <= -1:
        return None
    return (1 + ratio) ** (365.0 / days) - 1


def on_track(start: Optional[date], target_date: Optional[date], today: date, progress: float,
             tolerance: float = 0.05) -> Optional[bool]:
    """Linear test: by today a goal should have covered the share of its time
    that has passed. None without a start or a target date."""
    if start is None or target_date is None or target_date <= start:
        return None
    if today >= target_date:
        return progress >= 1.0
    expected = max(0.0, min(1.0, (today - start).days / (target_date - start).days))
    return progress + tolerance >= expected


# ── allocation ──────────────────────────────────────────────────────────────

def allocation(items: Iterable[Tuple[str, str, float]], top: Optional[int] = None,
               other_label: str = "Other") -> List[Dict]:
    """Group `(key, label, value)` into slices with their share of the total.
    Non-positive values are ignored; slices beyond `top` fold into `other`.
    Shares sum to 1 (the last slice absorbs the rounding)."""
    agg: Dict[str, List] = {}
    for key, label, value in items:
        if value is None or value <= EPS:
            continue
        if key in agg:
            agg[key][1] += value
        else:
            agg[key] = [label, value]
    rows = sorted(((k, v[0], v[1]) for k, v in agg.items()), key=lambda r: (-r[2], r[1]))
    if top is not None and len(rows) > top:
        tail = rows[top:]
        rows = rows[:top] + [("other", other_label, sum(r[2] for r in tail))]
    total = sum(r[2] for r in rows)
    if total <= EPS:
        return []
    out = [{"key": k, "label": lbl, "value": round(v, 2), "ratio": round(v / total, 6)} for k, lbl, v in rows]
    out[-1]["ratio"] = round(1.0 - sum(s["ratio"] for s in out[:-1]), 6)
    return out


# ── bank feed: flows, categories, sankey ────────────────────────────────────

def month_flows(txs: Sequence[cashflow.Tx], start: date, end: date) -> List[Dict]:
    rows = cashflow.monthly(list(txs), start.strftime("%Y-%m"), end.strftime("%Y-%m"))
    return [{"month": m["mese"], "income": round(m["entrate"], 2), "expenses": round(m["uscite"], 2),
             "net": round(m["netto"], 2), "invested": round(m["investito"], 2),
             "savings_ratio": None if m["tasso_risparmio"] is None else round(m["tasso_risparmio"], 6),
             "count": m["n"]} for m in rows]


def category_trend(txs: Sequence[cashflow.Tx], category: str, months: Sequence[str]) -> List[float]:
    by: Dict[str, float] = defaultdict(float)
    for t in txs:
        if t.tipo == "uscita" and t.categoria == category:
            by[t.mese] += -t.amount
    return [round(by.get(m, 0.0), 2) for m in months]


def sankey(txs: Sequence[cashflow.Tx], top: int = 8, other_label: str = "Other") -> Dict:
    """Income sources -> `hub` -> expense categories, invested, savings.
    Transfers between the person's own accounts are never in the feed totals.
    When the period spent more than it earned the gap enters the hub from a
    `deficit` node, so every node balances (in == out)."""
    income: Dict[str, float] = defaultdict(float)
    spend: Dict[str, float] = defaultdict(float)
    invested = 0.0
    for t in txs:
        if t.tipo == "trasferimento":
            continue
        if t.tipo == "investimento":
            invested += -t.amount
        elif t.amount > 0:
            income[t.categoria or "income"] += t.amount
        else:
            spend[t.categoria or "expenses"] += -t.amount
    inc_total = sum(income.values())
    spend_rows = sorted(spend.items(), key=lambda kv: -kv[1])
    if len(spend_rows) > top:
        tail = spend_rows[top:]
        spend_rows = spend_rows[:top] + [("other_expenses", sum(v for _, v in tail))]
    out_total = sum(v for _, v in spend_rows) + max(invested, 0.0)
    nodes = [{"id": "hub", "label": "hub", "kind": "hub"}]
    links: List[Dict] = []
    for k, v in sorted(income.items(), key=lambda kv: -kv[1]):
        nodes.append({"id": f"in:{k}", "label": k, "kind": "income"})
        links.append({"source": f"in:{k}", "target": "hub", "value": round(v, 2)})
    gap = out_total - inc_total
    if gap > 0.005:
        nodes.append({"id": "deficit", "label": "deficit", "kind": "deficit"})
        links.append({"source": "deficit", "target": "hub", "value": round(gap, 2)})
    for k, v in spend_rows:
        label = other_label if k == "other_expenses" else k
        nodes.append({"id": f"out:{k}", "label": label, "kind": "expense"})
        links.append({"source": "hub", "target": f"out:{k}", "value": round(v, 2)})
    if invested > 0.005:
        nodes.append({"id": "invested", "label": "invested", "kind": "invested"})
        links.append({"source": "hub", "target": "invested", "value": round(invested, 2)})
    if -gap > 0.005:
        nodes.append({"id": "savings", "label": "savings", "kind": "savings"})
        links.append({"source": "hub", "target": "savings", "value": round(-gap, 2)})
    return {"nodes": nodes, "links": links, "income": round(inc_total, 2), "outflow": round(out_total, 2)}


def balanced(links: Sequence[Dict]) -> bool:
    """Every internal node of a Sankey sends out what it receives."""
    inflow: Dict[str, float] = defaultdict(float)
    outflow: Dict[str, float] = defaultdict(float)
    for ln in links:
        outflow[ln["source"]] += ln["value"]
        inflow[ln["target"]] += ln["value"]
    return all(abs(inflow[n] - outflow[n]) <= 0.02 for n in set(inflow) & set(outflow))
