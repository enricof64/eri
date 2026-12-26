# SPDX-License-Identifier: MPL-2.0
"""Engine results -> the payloads of `finance-read-v1` (SPEC 942.10, slice P4). Pure: no I/O, no clock, no environment.

`PortfolioView` replays one person's activities ONCE (`replay(..., until=today)`: no look-ahead) and answers, per account,
exactly the fields the screens already read: positions, lots, movements, dividends, returns, the account's value, and
for the person: allocation items, movers, history values, attention cards. All amounts are in the base currency of the
engine; fractions are ratios. Rules written once:

- A position with no valued price (`missing`, or a price that cannot be converted) is NEVER sent: `Position.value` is not
  optional and a zero would be a lie. It is left out of `positions` and of every total, and is named in the warnings, in
  `basis.excludes` and in an attention card. A `carried` or `stale` price is used and shows its OLD date in `as_of`.
- `Position.cost` is the sum of the open lots' cost at the acquisition rate; `gain` = value - cost (so it includes the
  currency move), `gain_ratio` = gain / cost, `None` when the cost is unknown or zero. For a short the credit received is
  the cost and `gain` = cost + value (value is negative).
- Returns come from `perf_inputs.performance` (which calls `view/engine.py`); `source` is `computed` (the contract has no
  `native` value and v1 may not change, see the PR). Realised, income and fees are those of the period, in base currency.
- Dividend rows are the GROSS income in base (withholding is reported apart by the engine).
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from ...view import engine as _engine
from ...view.contract import (AttentionCard, Dividend, Lot as LotModel, Mover, Movement, Position, Returns, Source)
from . import classify, lots, movers as _movers, perf_inputs
from . import valuation as _val
from .source import PortfolioData
from .types import ZERO, Activity, ActivityType, PositionDay, PriceKind, Side, SnapshotDay, ValueStatus

T = ActivityType
MOVEMENT_LIMIT = 200
_SIGNED = (T.CONVERSION, T.ADJUSTMENT)
_NOTE = {
    "gap_linked": "the return crosses days without a usable price: it is linked in one sub-period and is an estimate",
    "negative_cash": "negative cash (a margin loan or an unrecorded deposit): the return is computed, not hidden",
    "short_position": "short positions are counted as liabilities",
    "flow_at_cost": "an in-kind transfer without a price is counted at its declared cost",
}
_REFUSED = {lots.OVERSOLD, lots.BAD_ACTIVITY, lots.BAD_SUBTYPE, lots.CURRENCY_MIXED}


def _r(x: Optional[Decimal], n: int = 2) -> Optional[float]:
    return None if x is None else round(float(x), n)


@dataclass(frozen=True)
class AllocItems:
    items: List[Tuple[str, str, float]]       # (key, label, base value), ready for `engine.allocation`
    coverage: float
    total: float


class PortfolioView:
    def __init__(self, data: PortfolioData, accounts: Sequence[str], today: date):
        self.data, self.today = data, today
        self.base = data.config.base_currency
        mine = set(accounts)
        self.acts: List[Activity] = [a for a in lots.effective(data.activities) if a.account_id in mine]
        self.result = lots.replay(self.acts, data.config, until=today)
        self.accounts: List[str] = [a for a in self.result.accounts if a in mine]
        self.resolved = classify.resolve(data.classifications, today)
        self._pos: Dict[str, List[PositionDay]] = {}
        self._snap: Dict[str, Optional[SnapshotDay]] = {}

    # ── instruments ─────────────────────────────────────────────────────────
    def symbol(self, inst: str) -> str:
        info = self.data.instruments.get(inst)
        return (info.symbol if info and info.symbol else inst)

    def name(self, inst: str) -> str:
        info = self.data.instruments.get(inst)
        if info and info.name:
            return info.name
        c = self.resolved.classes.get(inst)
        return c.name if c and c.name else ""

    # ── per account ─────────────────────────────────────────────────────────
    def positions_day(self, acct: str) -> List[PositionDay]:
        if acct not in self._pos:
            self._pos[acct] = _val.value_positions(self.result, acct, self.today, self.data.prices, self.data.fx,
                                                   self.data.stale_days)
        return self._pos[acct]

    def snapshot(self, acct: str) -> Optional[SnapshotDay]:
        if acct not in self._snap:
            rows = _val.daily_series(self.result, acct, self.data.prices, self.data.fx, self.today, self.today,
                                     self.data.stale_days)
            self._snap[acct] = rows[0] if rows else None
        return self._snap[acct]

    def value(self, acct: str) -> float:
        s = self.snapshot(acct)
        return round(float(s.total_value), 2) if s else 0.0

    def cash(self, acct: str) -> float:
        s = self.snapshot(acct)
        return round(float(s.cash_value), 2) if s else 0.0

    def invested(self, acct: str) -> float:
        s = self.snapshot(acct)
        return round(float(s.positions_value), 2) if s else 0.0

    def valued(self, acct: str) -> List[PositionDay]:
        return [p for p in self.positions_day(acct) if p.value_base is not None]

    def excluded(self, acct: str) -> List[PositionDay]:
        return [p for p in self.positions_day(acct) if p.value_base is None]

    def stale(self, acct: str) -> List[PositionDay]:
        return [p for p in self.valued(acct) if p.value_status == ValueStatus.STALE]

    def as_of(self, acct: str) -> date:
        """The OLDEST price date among the valued positions (the figure is only as fresh as its oldest price), else today."""
        days = [p.price_as_of for p in self.valued(acct) if p.price_as_of]
        return min(days) if days else self.today

    def method(self, acct: str) -> str:
        return self.data.config.method(acct).value

    # ── capabilities ────────────────────────────────────────────────────────
    def has_data(self) -> bool:
        return bool(self.accounts)

    def _has(self, dim: str) -> bool:
        for acct in self.accounts:
            for p in self.valued(acct):
                c = self.resolved.classes.get(p.instrument)
                if c and (c.regions if dim == "region" else c.sectors):
                    return True
        return False

    def capabilities(self) -> Dict[str, bool]:
        return {"positions": True, "lots": True, "movers": True, "movers_period": True, "dividends": True,
                "allocation_region": self._has("region"), "allocation_sector": self._has("sector")}

    # ── payload pieces ──────────────────────────────────────────────────────
    @staticmethod
    def gain(p: PositionDay) -> Tuple[Optional[Decimal], Optional[float]]:
        if p.value_base is None or p.cost_total_base is None:
            return None, None
        g = p.cost_total_base + p.value_base if p.quantity < 0 else p.value_base - p.cost_total_base
        ratio = float(g / p.cost_total_base) if p.cost_total_base > 0 else None
        return g, ratio

    def positions(self, acct: str) -> List[Position]:
        snap = self.snapshot(acct)
        total = snap.total_value if snap else ZERO
        out = []
        for p in sorted(self.valued(acct), key=lambda p: -abs(p.value_base)):
            g, ratio = self.gain(p)
            out.append(Position(symbol=self.symbol(p.instrument), name=self.name(p.instrument), quantity=round(float(p.quantity), 8),
                                value=_r(p.value_base), cost=_r(p.cost_total_base) if p.cost_total_base else None,
                                gain=_r(g), gain_ratio=None if ratio is None else round(ratio, 6),
                                weight=round(float(p.value_base / total), 6) if total else 0.0,
                                currency=p.currency, as_of=p.price_as_of))
        return out

    def lots(self, acct: str) -> List[LotModel]:
        out = []
        for lt in sorted(self.result.open_lots(acct), key=lambda l: (self.symbol(l.instrument), l.opened_on, l.id)):
            q = float(lt.quantity_open) * (-1 if lt.side == Side.SHORT else 1)
            out.append(LotModel(symbol=self.symbol(lt.instrument), opened=lt.opened_on, quantity=round(q, 8),
                                unit_cost=round(float(lt.unit_cost), 6)))
        return out

    def movements(self, acct: str) -> List[Movement]:
        rows = sorted((a for a in self.acts if a.account_id == acct and a.day <= self.today), key=lambda a: (a.day, a.id),
                      reverse=True)[:MOVEMENT_LIMIT]
        out = []
        for a in rows:
            amount = a.amount if a.type in _SIGNED else abs(_movers._trade_amount(a) if a.type in (T.BUY, T.SELL) else a.amount)
            out.append(Movement(id=a.id, date=a.day, type=a.type.value, symbol=self.symbol(a.instrument) if a.instrument else "",
                                quantity=round(float(a.quantity), 8) if a.quantity else None,
                                price=round(float(a.unit_price), 6) if a.unit_price else None, amount=round(float(amount), 2),
                                fee=round(float(a.fee), 2), currency=a.currency or self.base, note=a.note))
        return out

    def dividends(self, acct: str) -> List[Dividend]:
        rows = [r for r in self.result.income if r.account_id == acct and r.kind in ("dividend", "interest") and r.gross_base is not None]
        return [Dividend(date=r.day, symbol=self.symbol(r.instrument) if r.instrument else "", amount=round(float(r.gross_base), 2))
                for r in sorted(rows, key=lambda r: (r.day, r.activity_id), reverse=True)]

    def returns(self, acct: str, period: str) -> Returns:
        code = period.upper()
        first = self.result.first_day(acct)
        ret = Returns(period=code)
        if first is None:
            ret.notes.append("returns are not available: no activity yet")
            return ret
        start = max(_engine.period_start(code, self.today, first), first)
        series = _val.daily_series(self.result, acct, self.data.prices, self.data.fx, start, self.today, self.data.stale_days)
        perf = perf_inputs.performance(series, code, self.today)
        if perf is not None:
            ret.twr = None if perf.twr is None else round(perf.twr, 6)
            ret.twr_annualised = None if perf.twr_annualised is None else round(perf.twr_annualised, 6)
            ret.mwr_annualised = None if perf.mwr_annualised is None else round(perf.mwr_annualised, 6)
            ret.notes.extend(_NOTE.get(n, n) for n in perf.notes)
            if perf.quality == "estimated" and "gap_linked" not in perf.notes:
                ret.notes.append(_NOTE["gap_linked"])
            ok = [r.day for r in series if r.complete]
            if series and ok and max(ok) < series[-1].day and perf.quality == "estimated":
                ret.notes.append(f"returns are computed up to {max(ok).isoformat()}, the last day with every position priced")
            if any(x is not None for x in (ret.twr, ret.mwr_annualised)):
                ret.source = "computed"
        if ret.source == "none":
            ret.notes.append("returns are not available for this period (too few priced days)")
        since = None if start <= first else start + timedelta(days=1)
        real = self.result.realised(acct, since, self.today)
        inc = self.result.income_total(acct, since, self.today)
        fees = self.result.fees_total(acct, since, self.today)
        ret.realised_gain = _r(real.realised_base)
        ret.dividends = _r(inc["dividend"] + inc["interest"])
        ret.fees = _r(fees["fee"] + fees["tax"])
        gains = [self.gain(p)[0] for p in self.valued(acct)]
        ret.unrealised_gain = _r(sum((g for g in gains if g is not None), ZERO)) if gains else 0.0
        skipped = real.unconverted + int(inc["unconverted"]) + int(fees["unconverted"])
        if skipped or any(g is None for g in gains):
            ret.notes.append("some amounts have no exchange rate and are left out of the gain figures")
        return ret

    # ── sources, warnings, basis ────────────────────────────────────────────
    def sources(self, accts: Sequence[str]) -> List[Source]:
        by: Dict[Tuple[str, str], date] = {}
        for acct in accts:
            for p in self.valued(acct):
                if p.price_as_of is None:
                    continue
                pt = self.data.prices.on(p.instrument, p.price_as_of)
                src = (pt.source if pt and pt.source else "unknown")
                kind = "manual" if pt is not None and pt.kind == PriceKind.MANUAL else "provider"
                k = (src, kind)
                by[k] = max(by.get(k, p.price_as_of), p.price_as_of)
        out = [Source(id="native-portfolio", label="ERI portfolio engine (activities, prices, exchange rates)", kind="computed",
                      as_of=self.today)]
        for (src, kind), d in sorted(by.items()):
            out.append(Source(id=f"price:{src}", label=f"Prices: {src}", kind=kind, as_of=d))        # type: ignore[arg-type]
        return out

    def warnings(self, accts: Sequence[str], names: Mapping[str, str]) -> List[str]:
        out: List[str] = []
        for acct in accts:
            label = names.get(acct, acct)
            miss = [self.symbol(p.instrument) for p in self.excluded(acct)]
            if miss:
                out.append(f"{label}: no usable price for {', '.join(miss)}: left out of the totals")
            old = self.stale(acct)
            if old:
                worst = min(p.price_as_of for p in old if p.price_as_of)
                out.append(f"{label}: old price for {', '.join(self.symbol(p.instrument) for p in old)} "
                           f"(oldest {worst.isoformat()})")
            n = sum(1 for i in self.result.issues if i.account_id == acct and i.code in _REFUSED)
            if n:
                out.append(f"{label}: {n} activity(ies) could not be applied (a sale beyond the quantity held or an invalid row)")
        return out

    def assumptions(self, accts: Sequence[str]) -> List[str]:
        methods = sorted({self.method(a) for a in accts})
        return [f"Cost basis method: {', '.join(methods)}; the figures are for information, not tax advice.",
                "Gains in the base currency use the exchange rate of the purchase day, so they include the currency move."]

    # ── the person's total ──────────────────────────────────────────────────
    def cash_base(self, accts: Sequence[str]) -> Dict[str, Decimal]:
        out: Dict[str, Decimal] = {}
        for acct in accts:
            s = self.snapshot(acct)
            for ccy, amt in (s.cash.items() if s else ()):
                v = _val.convert(self.data.fx, amt, ccy, self.base, self.today) if amt else ZERO
                if v is not None:
                    out[ccy] = out.get(ccy, ZERO) + v
        return out

    def _classes(self) -> Dict[str, _val.Classification]:
        """Classification keyed by SYMBOL with the display name filled in (positions are re-keyed the same way)."""
        out: Dict[str, _val.Classification] = {}
        for inst in {p.instrument for a in self.accounts for p in self.valued(a)}:
            c = self.resolved.classes.get(inst) or _val.Classification()
            out[self.symbol(inst)] = dataclasses.replace(c, name=self.name(inst) or self.symbol(inst))
        return out

    def allocation(self, dim: str) -> AllocItems:
        pos = [dataclasses.replace(p, instrument=self.symbol(p.instrument)) for a in self.accounts for p in self.valued(a)]
        res = _val.allocate(pos, self._classes(), dim, self.cash_base(self.accounts))
        return AllocItems([(s["key"], s["label"], s["value"]) for s in res.slices], res.coverage_ratio, float(res.total))

    def movers(self, period: str) -> Tuple[List[Mover], List[Mover], _movers.MoversResult]:
        first = min((d for d in (self.result.first_day(a) for a in self.accounts) if d), default=self.today)
        start = _engine.period_start(period, self.today, first)
        res = _movers.compute(self.result, self.acts, self.data.prices, self.data.fx, self.accounts, start, self.today,
                              self.data.stale_days)
        best, worst = _movers.best_worst(res.rows)

        def model(r: _movers.MoverRow) -> Mover:
            return Mover(symbol=self.symbol(r.instrument), name=self.name(r.instrument), value=_r(r.value_end),
                         change_abs=round(r.change_abs, 2), change_ratio=None if r.change_ratio is None else round(r.change_ratio, 6))
        return [model(r) for r in best], [model(r) for r in worst], res

    def at(self, acct: str, day: date) -> Tuple[float, float]:
        """(total value, cumulative external flow) at the end of `day`; zeros before the account's first activity."""
        rows = _val.daily_series(self.result, acct, self.data.prices, self.data.fx, day, day, self.data.stale_days)
        return (float(rows[0].total_value), float(rows[0].net_contribution)) if rows else (0.0, 0.0)

    def attention(self, names: Mapping[str, str]) -> List[AttentionCard]:
        cards: List[AttentionCard] = []
        for acct in self.accounts:
            label = names.get(acct, acct)
            miss = self.excluded(acct)
            if miss:
                cards.append(AttentionCard(kind="missing_price", severity="warn", title=label, account_id=acct,
                                           detail="no price for " + ", ".join(self.symbol(p.instrument) for p in miss)
                                           + ": left out of the totals"))
            old = self.stale(acct)
            if old:
                since = min(p.price_as_of for p in old if p.price_as_of)
                cards.append(AttentionCard(kind="stale_prices", severity="warn", title=label, account_id=acct, since=since,
                                           detail="old price for " + ", ".join(self.symbol(p.instrument) for p in old)))
            s = self.snapshot(acct)
            if s is not None and s.cash_value < ZERO:
                cards.append(AttentionCard(kind="negative_cash", severity="alert", title=label, account_id=acct,
                                           detail=f"cash {float(s.cash_value):.2f}"))
        return cards
