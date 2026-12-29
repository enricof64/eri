# SPDX-License-Identifier: MPL-2.0
"""As-of valuation, the daily series, the FX gap rule, unrealised P&L and allocation (SPEC 942.5, 942.7). PURE.

Prices and FX come through the `PriceSource` / `FxSource` Protocols of `types.py`; nothing here calls a provider.

Price selection for a day D (942.5), in order: a manual price for D; the close of D; the last close before D, `carried`
up to `stale_days` calendar days (default 5: weekends and holidays are normal), `stale` beyond that (still used,
flagged); none at all is `missing` and the position is EXCLUDED from the total (never zero, never cost). A close whose
`adjusted` flag differs from the convention asked for (default: unadjusted, matching as-traded quantities) is refused
as `adjusted_mix`, so a split-adjusted history is never mixed with as-traded quantities (942.6 rule 6).

FX gap rule (942.5): a rate for a day takes the NEAREST observation by distance, ties to the earlier day, for the pair in
either direction (an inverse observation is inverted); no direct pair goes through at most two hops via EUR; no path
means the amount is unconverted, flagged, and left out of the total.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from ...view import engine as _engine
from . import taxonomy as _taxonomy
from .types import (ONE, ZERO, FxPoint, FxSource, PositionDay, PriceKind, PricePoint, PriceSource, SnapshotDay,
                    ValueStatus)

if TYPE_CHECKING:  # pragma: no cover
    from .lots import LedgerResult

HUB = "EUR"
DEFAULT_STALE_DAYS = 5
_SEVERITY = {ValueStatus.FRESH: 0, ValueStatus.MANUAL: 0, ValueStatus.CARRIED: 1, ValueStatus.STALE: 2,
             ValueStatus.MISSING: 3}


# ── in-memory sources (tests, the store of P3 may use its own) ───────────────

class InMemoryPrices:
    def __init__(self, points: Iterable[PricePoint] = ()):
        self._by: Dict[str, List[PricePoint]] = {}
        for p in sorted(points, key=lambda p: (p.listing, p.day, 0 if p.kind == PriceKind.MANUAL else 1)):
            self._by.setdefault(p.listing, []).append(p)

    def on(self, instrument: str, day: date) -> Optional[PricePoint]:
        rows = self._by.get(instrument, [])
        i = bisect_left(rows, day, key=lambda p: p.day)
        while i < len(rows) and rows[i].day == day:
            if rows[i].kind == PriceKind.MANUAL:      # a manual quote wins over a provider quote of the same day
                return rows[i]
            i += 1
        j = bisect_left(rows, day, key=lambda p: p.day)
        return rows[j] if j < len(rows) and rows[j].day == day else None

    def last_before(self, instrument: str, day: date) -> Optional[PricePoint]:
        rows = self._by.get(instrument, [])
        i = bisect_left(rows, day, key=lambda p: p.day)
        return rows[i - 1] if i else None


class InMemoryFx:
    def __init__(self, points: Iterable[FxPoint] = ()):
        self._by: Dict[Tuple[str, str], List[FxPoint]] = {}
        for p in sorted(points, key=lambda p: (p.base, p.quote, p.day)):
            self._by.setdefault((p.base, p.quote), []).append(p)

    def before(self, base: str, quote: str, day: date) -> Optional[FxPoint]:
        rows = self._by.get((base, quote), [])
        i = bisect_right(rows, day, key=lambda p: p.day)
        return rows[i - 1] if i else None

    def after(self, base: str, quote: str, day: date) -> Optional[FxPoint]:
        rows = self._by.get((base, quote), [])
        i = bisect_right(rows, day, key=lambda p: p.day)
        return rows[i] if i < len(rows) else None


# ── FX ───────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class FxRate:
    rate: Decimal            # `quote` units per ONE unit of `base`
    status: str              # exact | carried (an earlier observation) | backfilled (a later one)
    distance: int            # days between `day` and the observation used (worst hop)
    hops: int


def _pair(fx: FxSource, a: str, b: str, day: date) -> Optional[Tuple[Decimal, int, bool]]:
    """(rate a->b, signed day offset obs-day, direct?) nearest by distance, ties earlier, then direct."""
    cands: List[Tuple[int, int, int, Decimal]] = []      # (distance, is_after, is_inverse, rate)
    for inverse, (x, y) in enumerate(((a, b), (b, a))):
        p = fx.before(x, y, day)
        if p is not None and p.rate:
            cands.append(((day - p.day).days, 0, inverse, p.rate if not inverse else ONE / p.rate))
        q = fx.after(x, y, day)
        if q is not None and q.rate:
            cands.append(((q.day - day).days, 1, inverse, q.rate if not inverse else ONE / q.rate))
    if not cands:
        return None
    dist, after, inv, rate = min(cands, key=lambda c: c[:3])
    return rate, (dist if after else -dist), not inv


def fx_rate(fx: FxSource, base: str, quote: str, day: date) -> Optional[FxRate]:
    """How many `quote` for one `base` on `day`, by the gap rule in the module docstring; None when no path."""
    base, quote = base.upper(), quote.upper()
    if base == quote:
        return FxRate(ONE, "exact", 0, 0)
    direct = _pair(fx, base, quote, day)
    if direct is not None:
        rate, off, _ = direct
        return FxRate(rate, _fx_status(off), abs(off), 1)
    if HUB in (base, quote):
        return None
    first = _pair(fx, base, HUB, day)
    second = _pair(fx, HUB, quote, day)
    if first is None or second is None:
        return None
    worst = max(first[1], second[1], key=abs)
    return FxRate(first[0] * second[0], _fx_status(worst), abs(worst), 2)


def _fx_status(offset: int) -> str:
    return "exact" if offset == 0 else ("carried" if offset < 0 else "backfilled")


def convert(fx: Optional[FxSource], amount: Decimal, src: str, dst: str, day: date) -> Optional[Decimal]:
    if not src or src.upper() == dst.upper():
        return amount
    if fx is None:
        return None
    r = fx_rate(fx, src, dst, day)
    return None if r is None else amount * r.rate


# ── prices ───────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class PriceSelection:
    point: Optional[PricePoint]
    status: ValueStatus
    flags: Tuple[str, ...] = ()


def select_price(prices: PriceSource, instrument: str, day: date, stale_days: int = DEFAULT_STALE_DAYS,
                 adjusted: bool = False) -> PriceSelection:
    p = prices.on(instrument, day)
    if p is not None:
        if p.adjusted != adjusted:
            return PriceSelection(None, ValueStatus.MISSING, ("adjusted_mix",))
        if p.kind == PriceKind.MANUAL:
            return PriceSelection(p, ValueStatus.MANUAL, ("manual_price",))
        return PriceSelection(p, ValueStatus.FRESH)
    p = prices.last_before(instrument, day)
    if p is None:
        return PriceSelection(None, ValueStatus.MISSING, ("missing_price",))
    if p.adjusted != adjusted:
        return PriceSelection(None, ValueStatus.MISSING, ("adjusted_mix",))
    flags = ("manual_price",) if p.kind == PriceKind.MANUAL else ()
    age = (day - p.day).days
    return PriceSelection(p, ValueStatus.CARRIED if age <= stale_days else ValueStatus.STALE, flags)


# ── positions and snapshots ──────────────────────────────────────────────────

def value_positions(result: "LedgerResult", account_id: str, day: date, prices: PriceSource,
                    fx: Optional[FxSource] = None, stale_days: int = DEFAULT_STALE_DAYS,
                    adjusted: bool = False) -> List[PositionDay]:
    """Open positions of the account at the end of `day`, valued. Closed positions are left out."""
    st = result.state_at(account_id, day)
    if st is None:
        return []
    base = result.config.base_currency
    out: List[PositionDay] = []
    for inst in sorted(st.positions):
        ps = st.positions[inst]
        if ps.quantity == 0:
            continue
        sel = select_price(prices, inst, day, stale_days, adjusted)
        flags = list(sel.flags)
        value = value_base = None
        status = sel.status
        if sel.point is not None:
            price = sel.point.close
            value = ps.quantity * price
            if sel.point.currency and sel.point.currency != ps.currency:
                flags.append("price_currency_differs")
                value = convert(fx, value, sel.point.currency, ps.currency, day)
            value_base = None if value is None else convert(fx, value, ps.currency, base, day)
            if value_base is None:
                flags.append("fx_missing")
                value = value if value is not None else None
                status = ValueStatus.MISSING
        out.append(PositionDay(account_id, inst, day, ps.quantity, ps.cost_total, ps.cost_total_base, ps.currency,
                               value, value_base if status != ValueStatus.MISSING else None, status,
                               sel.point.close if sel.point else None, sel.point.day if sel.point else None,
                               tuple(flags)))
    return out


@dataclass(frozen=True)
class PositionGain:
    account_id: str
    instrument: str
    currency: str
    gain: Optional[Decimal]                  # local: value - cost
    gain_base: Optional[Decimal]             # value_base - cost at the acquisition rate (includes the currency move)
    gain_ratio: Optional[Decimal]            # gain / cost; None when cost is zero or unknown, never a huge percent


def unrealised(positions: Sequence[PositionDay]) -> List[PositionGain]:
    out = []
    for p in positions:
        gain = None if p.value is None else p.value - p.cost_total
        gain_base = None if p.value_base is None or p.cost_total_base is None else p.value_base - p.cost_total_base
        ratio = gain / p.cost_total if gain is not None and p.cost_total > 0 else None
        out.append(PositionGain(p.account_id, p.instrument, p.currency, gain, gain_base, ratio))
    return out


def _worst(statuses: Iterable[ValueStatus]) -> ValueStatus:
    statuses = list(statuses)
    if not statuses:
        return ValueStatus.FRESH
    worst = max(statuses, key=lambda s: _SEVERITY[s])
    if _SEVERITY[worst] == 0:
        return ValueStatus.MANUAL if ValueStatus.MANUAL in statuses else ValueStatus.FRESH
    return worst


def _flow_base(result: "LedgerResult", ev, prices: PriceSource, fx: Optional[FxSource], stale_days: int,
               adjusted: bool) -> Tuple[Optional[Decimal], Tuple[str, ...]]:
    base = result.config.base_currency
    if ev.kind == "cash":
        if ev.currency in ("", base):
            return ev.amount, ()
        if ev.fx_rate is not None:
            return ev.amount * ev.fx_rate, ()
        v = convert(fx, ev.amount, ev.currency, base, ev.day)
        return v, (() if v is not None else ("flow_fx_missing",))
    # in kind: market value of the day, else the declared cost (flagged)
    sel = select_price(prices, ev.instrument, ev.day, stale_days, adjusted)
    if sel.point is not None:
        local = ev.quantity * sel.point.close
        v = convert(fx, local, sel.point.currency or ev.currency, base, ev.day)
        if v is not None:
            return v, ()
    if ev.amount is not None:
        v = ev.amount * ev.fx_rate if ev.fx_rate is not None else convert(fx, ev.amount, ev.currency, base, ev.day)
        return v, ("flow_at_cost",) if v is not None else ("flow_fx_missing",)
    return None, ("flow_fx_missing",)


def daily_series(result: "LedgerResult", account_id: str, prices: PriceSource, fx: Optional[FxSource] = None,
                 start: Optional[date] = None, end: Optional[date] = None, stale_days: int = DEFAULT_STALE_DAYS,
                 adjusted: bool = False) -> List[SnapshotDay]:
    """Dense daily valuation, one row per calendar day from the account's first activity (or `start`) to `end`
    (default: the last activity day). Rows are values at the END of the day; `flow` is that day's external flow."""
    first = result.first_day(account_id)
    if first is None:
        return []
    start = max(start, first) if start else first
    end = end or result.last_day(account_id)
    if end < start:
        return []
    base = result.config.base_currency
    evs = sorted((e for e in result.flows if e.account_id == account_id), key=lambda e: e.day)
    ev_days = [e.day for e in evs]
    # cumulative contribution before `start`
    contribution = ZERO
    cum_flags: List[str] = []
    for e in evs[:bisect_left(ev_days, start)]:
        v, fl = _flow_base(result, e, prices, fx, stale_days, adjusted)
        contribution += v or ZERO
    out: List[SnapshotDay] = []
    day = start
    while day <= end:
        flow = ZERO
        flags: List[str] = list(cum_flags)
        lo, hi = bisect_left(ev_days, day), bisect_right(ev_days, day)
        for e in evs[lo:hi]:
            v, fl = _flow_base(result, e, prices, fx, stale_days, adjusted)
            flow += v or ZERO
            flags.extend(fl)
        contribution += flow
        positions = value_positions(result, account_id, day, prices, fx, stale_days, adjusted)
        st = result.state_at(account_id, day)
        statuses = [p.value_status for p in positions]
        excluded = sum(1 for p in positions if p.value_base is None)
        pv = sum((p.value_base for p in positions if p.value_base is not None), ZERO)
        cash_value = ZERO
        for ccy in sorted(st.cash) if st else ():
            amt = st.cash[ccy]
            if not amt:
                continue
            v = convert(fx, amt, ccy, base, day)
            if v is None:
                excluded += 1
                statuses.append(ValueStatus.MISSING)
                flags.append("cash_fx_missing")
            else:
                cash_value += v
        for p in positions:
            flags.extend(p.flags)
        if cash_value < 0:
            flags.append("negative_cash")
        if any(p.quantity < 0 for p in positions):
            flags.append("short_position")
        out.append(SnapshotDay(account_id, day, dict(st.cash) if st else {}, cash_value, pv, cash_value + pv,
                               contribution, flow, _worst(statuses), excluded, tuple(sorted(set(flags)))))
        day += timedelta(days=1)
    return out


def merge_snapshots(series: Sequence[Sequence[SnapshotDay]], scope_id: str = "scope") -> List[SnapshotDay]:
    """A group or a person's total: values and flows summed per day over the accounts that exist that day, never an
    average of returns (942.6). Internal transfers cancel because they are no flow in either account."""
    by_day: Dict[date, List[SnapshotDay]] = {}
    for s in series:
        for row in s:
            by_day.setdefault(row.day, []).append(row)
    out: List[SnapshotDay] = []
    for day in sorted(by_day):
        rows = by_day[day]
        cash: Dict[str, Decimal] = {}
        for r in rows:
            for c, v in r.cash.items():
                cash[c] = cash.get(c, ZERO) + v
        out.append(SnapshotDay(scope_id, day, cash, sum((r.cash_value for r in rows), ZERO),
                               sum((r.positions_value for r in rows), ZERO), sum((r.total_value for r in rows), ZERO),
                               sum((r.net_contribution for r in rows), ZERO), sum((r.flow for r in rows), ZERO),
                               _worst(r.status for r in rows), sum(r.excluded for r in rows),
                               tuple(sorted({f for r in rows for f in r.flags}))))
    return out


# ── allocation ───────────────────────────────────────────────────────────────

DIMENSIONS = ("asset", "type", "class", "currency", "region", "sector")
UNCLASSIFIED = "unclassified"


@dataclass(frozen=True)
class Classification:
    """Supplied classification of one instrument (the source and its precedence are P4's business, 942.7)."""
    name: str = ""
    kind: str = ""                                  # instrument kind: equity, etf, bond ...
    asset_class: str = ""                           # equity, bond, cash, commodity, real_estate, other
    currency: str = ""                              # exposure currency override; default the listing's currency
    regions: Mapping[str, Decimal] = field(default_factory=dict)    # weights summing to 1, or partial
    sectors: Mapping[str, Decimal] = field(default_factory=dict)


@dataclass(frozen=True)
class AllocationResult:
    dimension: str
    slices: List[Dict]                              # {key, label, value, ratio}, as view.engine.allocation
    coverage_ratio: float                           # share of the value that has data for this dimension
    total: Decimal


def allocate(positions: Sequence[PositionDay], classes: Mapping[str, Classification], dimension: str,
             cash_base: Optional[Mapping[str, Decimal]] = None, top: Optional[int] = None) -> AllocationResult:
    """Allocation by `asset|type|class|currency|region|sector` as of the given positions, using today's classification
    data. Valued positions only; short and unvalued positions are left out. Cash (by currency, base value) counts for
    `asset`, `type`, `class` and `currency` only. A weight vector under 1 leaves the rest in `unclassified`; one over 1
    is scaled down."""
    if dimension not in DIMENSIONS:
        raise ValueError(f"dimension must be one of {', '.join(DIMENSIONS)}")
    items: List[Tuple[str, str, float]] = []
    covered = ZERO
    total = ZERO

    def add(key: str, label: str, v: Decimal, known: bool = True) -> None:
        nonlocal covered, total
        total += v
        if known:
            covered += v
        items.append((key, label, float(v)))

    for p in positions:
        if p.value_base is None or p.value_base <= 0:
            continue
        c = classes.get(p.instrument)
        v = p.value_base
        if dimension == "asset":
            add(p.instrument, (c.name if c and c.name else p.instrument), v)
        elif dimension == "type":
            k = (c.kind if c and c.kind else UNCLASSIFIED)
            k = "cash" if k == "cash_equivalent" else k            # a money-market fund counts as liquidity, like the cash balances
            add(k, _taxonomy.label(k) if k != UNCLASSIFIED else k, v, k != UNCLASSIFIED)
        elif dimension == "class":
            k = c.asset_class if c and c.asset_class else UNCLASSIFIED
            add(k, k, v, k != UNCLASSIFIED)
        elif dimension == "currency":
            k = (c.currency if c and c.currency else p.currency) or UNCLASSIFIED
            add(k, k, v, k != UNCLASSIFIED)
        else:
            weights = (c.regions if dimension == "region" else c.sectors) if c else {}
            wsum = sum(weights.values(), ZERO)
            if wsum <= 0:
                add(UNCLASSIFIED, UNCLASSIFIED, v, False)
                continue
            scale = ONE / wsum if wsum > ONE else ONE
            for k in sorted(weights):
                add(k, k, v * weights[k] * scale)
            rest = v * (ONE - wsum * scale)
            if rest > ZERO:
                add(UNCLASSIFIED, UNCLASSIFIED, rest, False)
    if dimension in ("asset", "type", "class", "currency"):
        for ccy, v in sorted((cash_base or {}).items()):
            if v <= 0:
                continue
            if dimension == "asset":
                add(f"cash:{ccy}", f"Cash {ccy}", v)
            elif dimension == "type":
                add("cash", _taxonomy.label("cash"), v)
            elif dimension == "class":
                add("cash", "cash", v)
            else:
                add(ccy, ccy, v)
    slices = _engine.allocation(items, top=top)
    cov = float(covered / total) if total > 0 else 0.0
    return AllocationResult(dimension, slices, round(cov, 6), total)
