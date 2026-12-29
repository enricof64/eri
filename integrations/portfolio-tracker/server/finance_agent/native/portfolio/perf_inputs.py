# SPDX-License-Identifier: MPL-2.0
"""Inputs of the performance figures (SPEC 942.6) and the calls into `view/engine.py`, which stays the single implementation
of TWR, XIRR, modified Dietz, annualisation and period starts and is NOT edited here.

Daily snapshots go in as `SnapshotDay` (base currency, `Decimal`); `(day, end_value, flow)` points come out as floats at the
boundary only. Conventions of 942.6, each pinned by a test:
- the flow of a day is the EXTERNAL flow (deposits, withdrawals, external securities transfers at market value, bonus
  credits, cash/lot adjustments), never dividends, interest, fees, taxes, internal transfers or conversions; it lands at the
  END of its day: `engine.twr` chains `(V_t - F_t) / V_{t-1}`;
- the first point is the opening value, its flow is ignored; an opening value <= 0 with nothing invested is skipped, with
  a positive flow it starts the chain, and `V_{t-1} <= 0` with `V_t - F_t > 0` is undefined (None), never infinity (engine);
- a day with a `stale` price stays in the chain at the last known price (flow neutralised on its own day); a day with a
  `missing` price or FX rate does not enter the chain, and its flow is applied at the START of the gap (right after the last
  good value), so a deposit across a gap is never performance; both make the result `quality = estimated`;
- negative cash and short positions are computed, never hidden, and named in `notes`;
- `ALL` starts at the scope's first activity day; periods start from `engine.period_start`;
- money-weighted: XIRR of the opening value (paid in on the start day) and the external flows after it, with the end
  value paid back (`engine.mwr`, actual/365, bisection); annualised only from 30 days (`engine.annualise`), else None;
  the modified Dietz figure is always supplied as the fallback;
- a benchmark is compared only when it has a close at both ends and no gap longer than the stale window in between;
  the excess is a DIFFERENCE of fractions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from ...view import engine as _engine
from ...view.contract import PERIODS
from .types import PriceSource, SnapshotDay, ValueStatus
from .valuation import DEFAULT_STALE_DAYS, select_price

Point = Tuple[date, float, float]


@dataclass(frozen=True)
class ChainInput:
    points: List[Point]
    quality: str                       # exact | estimated
    notes: List[str] = field(default_factory=list)
    dropped: int = 0                   # incomplete days left out of the chain


@dataclass(frozen=True)
class Performance:
    period: str
    start: date
    end: date
    days: int
    twr: Optional[float]
    twr_annualised: Optional[float]
    mwr_annualised: Optional[float]
    modified_dietz: Optional[float]
    quality: str
    notes: List[str]


@dataclass(frozen=True)
class BenchmarkComparison:
    benchmark_return: Optional[float]
    twr: Optional[float]
    excess: Optional[float]            # twr - benchmark_return, a difference of fractions
    label: str
    status: str                        # ok | gap | no_prices | no_twr


def _rows(series: Sequence[SnapshotDay], start: Optional[date], end: Optional[date]) -> List[SnapshotDay]:
    rows = sorted(series, key=lambda r: r.day)
    return [r for r in rows if (start is None or r.day >= start) and (end is None or r.day <= end)]


def _notes(rows: Sequence[SnapshotDay]) -> List[str]:
    flags = {f for r in rows for f in r.flags}
    out = []
    if "negative_cash" in flags:
        out.append("negative_cash")
    if "short_position" in flags:
        out.append("short_position")
    if "flow_at_cost" in flags:
        out.append("flow_at_cost")
    return out


def chain_points(series: Sequence[SnapshotDay], start: Optional[date] = None, end: Optional[date] = None) -> ChainInput:
    """`(day, end_value, flow)` for `engine.twr` over [start, end], with the gap rule applied.

    - A day whose worst price is only STALE keeps its place in the chain: its value uses the last known price, and its flow is neutralised on
      the day it occurs. One old manual price therefore no longer removes every day of the series. The result is marked `estimated`.
    - A day with a MISSING price or FX rate has an understated value (the position is left out), so it cannot be chained. Its flow is
      still neutralised in the sub-period it belongs to: it is treated as arriving at the START of the gap, right after the last good
      value, so the market move over the gap is measured on the enlarged base and a deposit is never counted as performance. Flows of a
      gap before the first good day belong to the opening value."""
    rows = _rows(series, start, end)
    pts: List[Point] = []
    carry = 0.0
    dropped = stale = 0
    for r in rows:
        if r.complete or r.status == ValueStatus.STALE:
            stale += 0 if r.complete else 1
            if carry and pts:
                # flows of the missing days precede this point: put them on the last good value (a no-return step on a larger base)
                last_day, last_value, _ = pts[-1]
                pts.append((last_day, last_value + carry, carry))
            carry = 0.0
            pts.append((r.day, float(r.total_value), float(r.flow)))
            continue
        dropped += 1
        carry += float(r.flow)
    quality = "estimated" if dropped or stale else "exact"
    notes = _notes(rows)
    if dropped or stale:
        notes.append("gap_linked")
    if stale:
        notes.append("stale_price_carried")
    return ChainInput(pts, quality, notes, dropped)


def time_weighted(series: Sequence[SnapshotDay], start: Optional[date] = None, end: Optional[date] = None
                  ) -> Tuple[Optional[float], ChainInput]:
    chain = chain_points(series, start, end)
    return _engine.twr(chain.points), chain


def time_weighted_flow_at_start(series: Sequence[SnapshotDay], start: Optional[date] = None, end: Optional[date] = None) -> Optional[float]:
    """The same chain as `time_weighted` (same points, same gap rule) under the OTHER timing convention: a day's external flow
    arrives at the START of the day, so the day's return is `V_t / (V_{t-1} + F_t) - 1`, where the engine's (the published figure) is
    `(V_t - F_t) / V_{t-1} - 1`. The two agree when flows are small against the value; they part when a large flow lands on a day whose
    closing value is not the cost of what came in (a purchase valued below cost on its first day is charged to the SMALL opening base
    in the end-of-day convention and to the enlarged base in this one). It exists for the parity check against a tool that uses this
    convention, and for nothing else: the figure the app shows stays the engine's. None when the chain has fewer than two points or a
    base is not positive."""
    pts = chain_points(series, start, end).points
    if len(pts) < 2:
        return None
    factor = 1.0
    for (_, prev, _), (_, value, flow) in zip(pts, pts[1:]):
        base = prev + flow
        if base <= 0:
            return None
        factor *= value / base
    return factor - 1.0


def money_weighted(series: Sequence[SnapshotDay], start: date, end: date) -> Tuple[Optional[float], Optional[float]]:
    """(annualised XIRR or None, modified Dietz or None) over [start, end]. The opening value counts as paid in at `start`."""
    rows = _rows(series, start, end)
    complete = [r for r in rows if r.complete]
    if len(complete) < 2:
        return None, None
    o, last = complete[0], complete[-1]
    span = (last.day - o.day).days
    flows: List[Tuple[date, float]] = []
    if o.total_value > 0:
        flows.append((o.day, float(o.total_value)))
    for r in rows:                       # each external flow is dated on the day it happened, also across a gap of missing prices
        if o.day < r.day <= last.day and r.flow:
            flows.append((r.day, float(r.flow)))
    xirr = _engine.mwr(flows, float(last.total_value), last.day) if span >= 30 else None
    dietz = _engine.modified_dietz(float(o.total_value), float(last.total_value),
                                   [(d, f) for d, f in flows if d > o.day], o.day, last.day)
    return xirr, dietz


def performance(series: Sequence[SnapshotDay], period: str, today: date) -> Optional[Performance]:
    """One period chip of one scope. None when the scope has no rows by `today`."""
    rows = sorted((r for r in series if r.day <= today), key=lambda r: r.day)
    if not rows:
        return None
    first = rows[0].day
    start = max(_engine.period_start(period, today, first), first)
    end = rows[-1].day
    twr, chain = time_weighted(rows, start, end)
    days = (end - start).days
    xirr, dietz = money_weighted(rows, start, end)
    return Performance(period.upper(), start, end, days, twr, _engine.annualise(twr, days), xirr, dietz, chain.quality,
                       chain.notes)


def all_periods(series: Sequence[SnapshotDay], today: date) -> Dict[str, Optional[Performance]]:
    return {p: performance(series, p, today) for p in PERIODS}


def compare_benchmark(twr: Optional[float], prices: PriceSource, instrument: str, start: date, end: date,
                      stale_days: int = DEFAULT_STALE_DAYS, adjusted: bool = False) -> BenchmarkComparison:
    """Price return of `instrument` over [start, end] against the portfolio's TWR. A benchmark with no close at either end,
    or with a run of days without a close longer than `stale_days`, is not compared (942.6)."""
    label = "adjusted-close return" if adjusted else "price return, not total return"
    if twr is None:
        return BenchmarkComparison(None, None, None, label, "no_twr")
    first = select_price(prices, instrument, start, stale_days, adjusted)
    last = select_price(prices, instrument, end, stale_days, adjusted)
    if first.point is None or last.point is None or first.status in (ValueStatus.STALE, ValueStatus.MISSING) \
            or last.status in (ValueStatus.STALE, ValueStatus.MISSING):
        return BenchmarkComparison(None, twr, None, label, "no_prices")
    day, run = start, 0
    while day <= end:
        if prices.on(instrument, day) is None:
            run += 1
            if run > stale_days:
                return BenchmarkComparison(None, twr, None, label, "gap")
        else:
            run = 0
        day += timedelta(days=1)
    if not first.point.close:
        return BenchmarkComparison(None, twr, None, label, "no_prices")
    ret = float(last.point.close / first.point.close - 1)
    return BenchmarkComparison(ret, twr, twr - ret, label, "ok")
