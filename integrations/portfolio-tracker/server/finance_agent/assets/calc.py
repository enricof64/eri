# SPDX-License-Identifier: MPL-2.0
"""The arithmetic of SPEC 922 (equity, LTV, split-loan allocation, rental yields), pure and shared with the golden vectors
(`contract/finance-read-v1/golden_vectors_assets.json`). No store, no network. «Insufficient data» answers `None` with a warning, never 0."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

INCOME_KINDS = ("rent", "rent_short")                  # a fixed lease, and short-term stays (platform payouts)
COST_KINDS = ("condominium", "property_tax", "insurance", "maintenance", "utilities", "mortgage_interest", "mortgage_principal",
              "agency_fee", "other")
FINANCING = ("mortgage_interest", "mortgage_principal")


def r2(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x + 0.0, 2)


def debt(parts: Iterable[Tuple[float, Optional[float]]]) -> float:
    """Σ residual × allocation%, where `allocation_percent` None means the whole loan (100)."""
    return sum(res * (100.0 if alloc is None else alloc) / 100.0 for res, alloc in parts)


def my_share_of_debt(debt_total: float, share_percent: Optional[float]) -> float:
    """The part of a linked loan that goes with a person's share of the asset (None = the whole asset, 100%). It only shapes ONE person's view:
    the household total counts the loan once, on its holder's account, and is not computed from this."""
    return debt_total * (100.0 if share_percent is None else share_percent) / 100.0


def equity(value_my_share: Optional[float], debt_total: Optional[float]) -> Optional[float]:
    return None if value_my_share is None or debt_total is None else r2(value_my_share - debt_total)


def ltv(value_my_share: Optional[float], debt_total: Optional[float]) -> Optional[float]:
    """Debt ÷ value, as a percentage; `None` without a positive value."""
    if value_my_share is None or debt_total is None or value_my_share <= 0:
        return None
    return round(debt_total / value_my_share * 100.0, 2)


def my_share(value_total: Optional[float], share_percent: Optional[float]) -> Optional[float]:
    return None if value_total is None or share_percent is None else r2(value_total * share_percent / 100.0)


def gain(value_total: Optional[float], price: Optional[float], share_percent: Optional[float]) -> Tuple[Optional[float], Optional[float]]:
    """Gain since purchase: `(my share of value_total - price, percent on the price)`. Both are the WHOLE asset's figures (`purchase.price` is the whole price), so
    the person's gain is the whole gain times their share. No value or no positive price = `(None, None)`, never 0."""
    if value_total is None or price is None or price <= 0:
        return None, None
    whole = value_total - price
    return r2(whole * (100.0 if share_percent is None else share_percent) / 100.0), round(whole / price * 100.0, 2)


def split_ok(allocs: Sequence[float]) -> bool:
    """The allocations of ONE loan across assets must not exceed 100%."""
    return all(0 < a <= 100 for a in allocs) and sum(allocs) <= 100.0 + 1e-9


def month_keys(a: date, b: date) -> List[str]:
    out, y, m = [], a.year, a.month
    while (y, m) <= (b.year, b.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _lease_months(months: List[str], start: Optional[date], end: Optional[date]) -> List[str]:
    if start is None:
        return []
    out = []
    for k in months:
        y, m = int(k[:4]), int(k[5:])
        first = date(y, m, 1)
        last = date(y + (m == 12), 1 if m == 12 else m + 1, 1)
        if start < last and (end is None or end >= first):
            out.append(k)
    return out


@dataclass
class Entry:
    day: date
    amount: float            # positive magnitude in the asset's currency (FX already applied by the caller)
    kind: str                # a key of INCOME_KINDS or COST_KINDS


@dataclass
class Profit:
    rent_received: Optional[float] = None
    costs_by_kind: Dict[str, float] = field(default_factory=dict)
    operating_costs: Optional[float] = None
    noi: Optional[float] = None
    gross_yield: Optional[float] = None
    net_yield: Optional[float] = None
    gross_yield_purchase: Optional[float] = None
    net_yield_purchase: Optional[float] = None
    cash_on_cash: Optional[float] = None
    versus_expected: Optional[float] = None
    reference: Optional[str] = None
    cash_base: Optional[str] = None
    vacancy_months: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    income_by_kind: Dict[str, float] = field(default_factory=dict)
    monthly: List[Dict[str, Any]] = field(default_factory=list)      # [{month, income, costs, net}] over every month of the period, zeros included
    months: int = 0
    months_with_income: int = 0
    financing: Optional[float] = None                                # interest + principal paid in the period
    cash_flow: Optional[float] = None                                # noi - financing
    monthly_avg_noi: Optional[float] = None                          # noi / months of the period


def profitability(entries: Sequence[Entry], start: date, end: date, value: Optional[float], purchase_price: Optional[float],
                  down_payment: Optional[float], equity_now: Optional[float], rent_expected_monthly: Optional[float] = None,
                  lease_start: Optional[date] = None, lease_end: Optional[date] = None,
                  equity_avg: Optional[float] = None) -> Profit:
    """SPEC 922.5 over the CONFIRMED entries of the period. `mortgage_principal` is a transfer, never a cost."""
    p = Profit()
    es = [e for e in entries if start <= e.day <= end]
    if not es:
        p.warnings.append("no confirmed movement in the period: nothing is computed")
        return p
    p.rent_received = r2(sum(e.amount for e in es if e.kind in INCOME_KINDS))
    for e in es:
        if e.kind in COST_KINDS:
            p.costs_by_kind[e.kind] = r2(p.costs_by_kind.get(e.kind, 0.0) + e.amount)
    p.operating_costs = r2(sum(v for k, v in p.costs_by_kind.items() if k not in FINANCING))
    p.noi = r2(p.rent_received - p.operating_costs)
    for e in es:
        if e.kind in INCOME_KINDS:
            p.income_by_kind[e.kind] = r2(p.income_by_kind.get(e.kind, 0.0) + e.amount)
    keys = month_keys(start, end)
    inc = {k: 0.0 for k in keys}
    cost = {k: 0.0 for k in keys}
    for e in es:
        k = f"{e.day.year:04d}-{e.day.month:02d}"
        if e.kind in INCOME_KINDS:
            inc[k] += e.amount
        elif e.kind in COST_KINDS and e.kind not in FINANCING:
            cost[k] += e.amount
    p.monthly = [{"month": k, "income": r2(inc[k]), "costs": r2(cost[k]), "net": r2(inc[k] - cost[k])} for k in keys]
    p.months, p.months_with_income = len(keys), sum(1 for k in keys if inc[k] > 0)
    p.financing = r2(sum(p.costs_by_kind.get(k, 0.0) for k in FINANCING))
    p.cash_flow = r2(p.noi - p.financing)
    p.monthly_avg_noi = r2(p.noi / len(keys))
    ref, p.reference = (value, "value") if value and value > 0 else (purchase_price, "purchase") if purchase_price and purchase_price > 0 else (None, None)
    if ref is None:
        p.warnings.append("no value and no purchase price: yields are not computed")
    else:
        p.gross_yield, p.net_yield = round(p.rent_received / ref * 100, 2), round(p.noi / ref * 100, 2)
    if purchase_price and purchase_price > 0:
        p.gross_yield_purchase, p.net_yield_purchase = round(p.rent_received / purchase_price * 100, 2), round(p.noi / purchase_price * 100, 2)
    # SPEC 922.5: the base is the average equity over the period (monthly samples, see `service.average_equity`), else the down payment, else today's equity
    base, p.cash_base = ((equity_avg, "average_equity") if equity_avg and equity_avg > 0 else (down_payment, "down_payment") if down_payment and down_payment > 0
                         else (equity_now, "equity") if equity_now and equity_now > 0 else (None, None))
    if base is None:
        p.warnings.append("no positive equity and no down payment: cash-on-cash is not computed")
    else:
        flow = p.noi - p.costs_by_kind.get("mortgage_interest", 0.0) - p.costs_by_kind.get("mortgage_principal", 0.0)
        p.cash_on_cash = round(flow / base * 100, 2)
    lease = _lease_months(month_keys(start, end), lease_start, lease_end)
    if rent_expected_monthly and lease:
        p.versus_expected = round(p.rent_received / (rent_expected_monthly * len(lease)) - 1, 4)
        paid = {f"{e.day.year:04d}-{e.day.month:02d}" for e in es if e.kind in INCOME_KINDS}
        p.vacancy_months = [k for k in lease if k not in paid]
    elif rent_expected_monthly:
        p.warnings.append("no active lease in the period: the comparison with the expected rent is not computed")
    return p
