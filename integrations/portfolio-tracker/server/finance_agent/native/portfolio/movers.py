# SPDX-License-Identifier: MPL-2.0
"""Movers: what each open position gained or lost over a period (SPEC 942.7). PURE.

Per instrument, summed over the accounts of the scope (a person's total), in base currency:

    change_abs   = value_end - value_start - net_flow
    change_ratio = modified Dietz of the instrument (`view/engine.modified_dietz`): change_abs over the start value plus
                   the flows weighted by the time they were invested

`value_*` are values at the END of the day. A flow of an instrument is money put into it: a purchase at its cost (fee
included), minus the net proceeds of a sale, an external securities transfer or an in-kind adjustment at the market value
of the day (negative when units leave). Only flows dated AFTER the start day count (those of the start day are already in
the start value). Dividends and interest are NOT flows and not part of the change: a mover is the price move of what is
still held. A position opened inside the period starts at 0 and its purchase is the flow, which is the same as "start at
cost" of the spec without subtracting the purchase twice. Internal transfers between two accounts of the scope are no flow.

A position is left out (never shown with a zero) when it has no valued price at the end, when it was held at the start and
had no valued price then, or when one of its flows could not be converted to the base currency: `skipped` names them.
A period that starts exactly on the first day of the scope (`ALL`) starts the day before, so the purchases of that day are flows.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, List, Optional, Sequence, Tuple

from ...view import engine as _engine
from . import lots as _lots
from . import valuation as _val
from .types import ZERO, Activity, ActivityType, FxSource, PriceSource

T = ActivityType
TOP = 5
_NO_EFFECT = {_lots.OVERSOLD, _lots.BAD_ACTIVITY, _lots.BAD_SUBTYPE, _lots.CURRENCY_MIXED}


@dataclass(frozen=True)
class MoverRow:
    instrument: str
    value_end: Decimal
    value_start: Decimal
    net_flow: Decimal
    change_abs: float
    change_ratio: Optional[float]


@dataclass(frozen=True)
class MoversResult:
    start: date
    end: date
    rows: List[MoverRow]
    skipped: List[Tuple[str, str]] = field(default_factory=list)       # (instrument, reason)


def _trade_amount(a: Activity) -> Decimal:
    if a.amount:
        return abs(a.amount)
    gross = a.quantity * a.unit_price
    return gross + a.fee if a.type == T.BUY else gross - a.fee - a.tax


def _to_base(amount: Decimal, a: Activity, base: str, fx: Optional[FxSource]) -> Optional[Decimal]:
    if a.currency in ("", base):
        return amount
    if a.fx_rate is not None:
        return amount * a.fx_rate
    return _val.convert(fx, amount, a.currency, base, a.day)


def _values(result, accounts: Sequence[str], day: date, prices: PriceSource, fx: Optional[FxSource], stale_days: int
            ) -> Dict[str, Optional[Decimal]]:
    """Base value of every open instrument at the end of `day` (None: held but without a valued price)."""
    out: Dict[str, Optional[Decimal]] = {}
    for acct in accounts:
        for p in _val.value_positions(result, acct, day, prices, fx, stale_days):
            cur = out.get(p.instrument, ZERO)
            if p.value_base is None or cur is None:
                out[p.instrument] = None
            else:
                out[p.instrument] = cur + p.value_base
    return out


def compute(result, activities: Sequence[Activity], prices: PriceSource, fx: Optional[FxSource],
            accounts: Sequence[str], start: date, end: date, stale_days: int = _val.DEFAULT_STALE_DAYS) -> MoversResult:
    """Movers of `accounts` between the end of `start` and the end of `end`. `activities` are the EFFECTIVE ones of those accounts."""
    base = result.config.base_currency
    firsts = [d for d in (result.first_day(a) for a in accounts) if d is not None]
    if not firsts or end <= start:
        return MoversResult(start, end, [])
    if start == min(firsts):          # `ALL` starts on the first day: the purchases of that day must still be flows
        start = start - timedelta(days=1)
    v_end = _values(result, accounts, end, prices, fx, stale_days)
    v_start = _values(result, accounts, start, prices, fx, stale_days)
    refused = {i.activity_id for i in result.issues if i.code in _NO_EFFECT}
    scope = set(accounts)
    flows: Dict[str, List[Tuple[date, Decimal]]] = {}
    bad: set = set()

    def add(inst: Optional[str], day: date, v: Optional[Decimal]) -> None:
        if not inst:
            return
        if v is None:
            bad.add(inst)
        else:
            flows.setdefault(inst, []).append((day, v))

    for a in activities:
        if a.account_id not in scope or not (start < a.day <= end) or a.id in refused or a.voided:
            continue
        if a.type in (T.BUY, T.SELL) and a.instrument:
            v = _to_base(_trade_amount(a), a, base, fx)
            add(a.instrument, a.day, None if v is None else (v if a.type == T.BUY else -v))
    for ev in result.flows:      # external securities transfers and in-kind adjustments, at the market value of the day
        if ev.kind != "in_kind" or ev.account_id not in scope or not (start < ev.day <= end) or ev.activity_id in refused:
            continue
        v, _flags = _val._flow_base(result, ev, prices, fx, stale_days, False)
        add(ev.instrument, ev.day, v)

    rows: List[MoverRow] = []
    skipped: List[Tuple[str, str]] = []
    for inst in sorted(v_end):
        ve = v_end[inst]
        if ve is None:
            skipped.append((inst, "no_price_at_end"))
            continue
        if inst in bad:
            skipped.append((inst, "flow_not_converted"))
            continue
        vs = v_start.get(inst, ZERO)
        if vs is None:
            skipped.append((inst, "no_price_at_start"))
            continue
        fl = flows.get(inst, [])
        net = sum((v for _, v in fl), ZERO)
        change = float(ve - vs - net)
        ratio = _engine.modified_dietz(float(vs), float(ve), [(d, float(v)) for d, v in fl], start, end)
        rows.append(MoverRow(inst, ve, vs, net, change, ratio))
    return MoversResult(start, end, rows, skipped)


def best_worst(rows: Sequence[MoverRow], n: int = TOP) -> Tuple[List[MoverRow], List[MoverRow]]:
    """Best: the largest positive `change_abs`; worst: the most negative, both ranked by `change_abs` (spec 942.7)."""
    best = sorted((r for r in rows if r.change_abs > 0), key=lambda r: (-r.change_abs, r.instrument))[:n]
    worst = sorted((r for r in rows if r.change_abs < 0), key=lambda r: (r.change_abs, r.instrument))[:n]
    return best, worst
