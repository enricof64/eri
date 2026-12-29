# SPDX-License-Identifier: MPL-2.0
"""The arithmetic of SPEC 922 (equity, LTV, split-loan allocation, rental yields), pure and shared with the golden vectors
(`contract/finance-read-v1/golden_vectors_assets.json`). No store, no network. «Insufficient data» answers `None` with a warning, never 0."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

INCOME_KINDS = ("rent", "rent_short")                  # a fixed lease, and short-term stays (platform payouts)
COST_KINDS = ("condominium", "property_tax", "insurance", "maintenance", "utilities", "mortgage_interest", "mortgage_principal",
              "agency_fee", "other", "condominium_extraordinary", "works", "furnishing")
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


# ── acquisition cost and the return over the whole holding (SPEC 922.13) ──────

ACQ_KINDS = ("notary", "agency", "furniture", "renovation", "tax", "other")   # a purchase line; apart from COST_KINDS (those are running costs of a rental)
EXPECTED_RUNNING = ("condominium", "property_tax", "insurance")               # a LET property: named as missing when it shows none of them
RESIDENCE_COSTS = ("condominium", "condominium_extraordinary", "works")       # own use: only what belongs to the property (bills, insurance and furniture are the owner's own)
LET_COSTS = RESIDENCE_COSTS + ("furnishing", "utilities", "insurance", "property_tax", "maintenance", "other")


def line_kinds(subtype: Optional[str]) -> Tuple[str, ...]:
    """The cost kinds a typed line may take, by use: a let property carries its whole activity, an own-use one only the condominium and the works. The loan's interest is financing, allowed for both."""
    return (LET_COSTS if subtype == "rental" else RESIDENCE_COSTS) + ("mortgage_interest",)


def acq_kinds(subtype: Optional[str]) -> Tuple[str, ...]:
    """Furniture and fit-out is part of a let property's cost; for an own-use one it stays the owner's."""
    return ACQ_KINDS if subtype == "rental" else tuple(k for k in ACQ_KINDS if k != "furniture")


@dataclass
class Acquisition:
    price: Optional[float] = None
    fees: Optional[float] = None                  # the old lump sum of `purchase.fees`
    lines_total: Optional[float] = None           # the KNOWN lines only
    total: Optional[float] = None                 # price + fees + known lines; None while the price is missing
    complete: bool = False                        # False while a line is still "amount to add later"
    missing: List[str] = field(default_factory=list)


def acquisition(price: Optional[float], fees: Optional[float], lines: Sequence[Dict[str, Any]]) -> Acquisition:
    """Total acquisition cost = price + the old lump `fees` + every line with an amount. A line without an amount (`amount: None`) is a cost the
    person knows exists and has not priced yet: it is NAMED in `missing` and the total is flagged incomplete, never counted as 0. A cost that does
    not exist (no agency fee) is simply not a line. `fees` is the legacy lump: do not enter the same cost in both places."""
    a = Acquisition(price=price, fees=fees)
    known = [x["amount"] for x in lines if x.get("amount") is not None]
    a.lines_total = r2(sum(known)) if known else None
    a.missing = [str(x.get("kind") or "other") for x in lines if x.get("amount") is None]
    a.complete = price is not None and not a.missing
    if price is not None:
        a.total = r2(price + (fees or 0.0) + (a.lines_total or 0.0))
    return a


_STEP = {"month": 1, "quarter": 3, "year": 12}


def expand_line(day_: date, until: Optional[date], every: Optional[str], amount: float, kind: str, start: date, end: date, cap: int = 600) -> List[Entry]:
    """A manual line is one dated amount, or a series (`every` month|quarter|year from its date to `until`, else to the end of the period)."""
    if every is None:
        return [Entry(day_, amount, kind)] if start <= day_ <= end else []
    step, out, y, m = _STEP[every], [], day_.year, day_.month
    last = min(until, end) if until else end
    while len(out) < cap:
        try:
            d = date(y, m, min(day_.day, 28 if m == 2 else 30 if m in (4, 6, 9, 11) else 31))
        except ValueError:
            break
        if d > last:
            break
        if d >= start:
            out.append(Entry(d, amount, kind))
        m += step
        y += (m - 1) // 12
        m = (m - 1) % 12 + 1
    return out


@dataclass
class ReturnYear:
    year: int
    months: int                                   # months of this year inside the holding
    partial: bool
    income: Optional[float] = None
    operating_costs: Optional[float] = None
    interest: Optional[float] = None              # None = a loan is linked and no interest movement is known for the year: MISSING, not 0
    principal: Optional[float] = None
    noi: Optional[float] = None
    net_after_interest: Optional[float] = None
    cash_flow: Optional[float] = None             # after the whole debt service
    gross_yield: Optional[float] = None           # percent on the acquisition cost, NOT annualised (see `partial`)
    net_yield: Optional[float] = None
    missing: List[str] = field(default_factory=list)


@dataclass
class Return:
    start: Optional[date] = None
    end: Optional[date] = None
    years_held: Optional[float] = None
    cost_basis: Optional[float] = None
    cost_basis_complete: bool = False
    income: Optional[float] = None
    operating_costs: Optional[float] = None
    interest: Optional[float] = None
    noi: Optional[float] = None
    net_after_interest: Optional[float] = None
    avg_gross_yield: Optional[float] = None       # percent PER YEAR: the whole-holding total divided by the years held
    avg_net_yield: Optional[float] = None
    avg_net_yield_after_interest: Optional[float] = None
    cash_invested: Optional[float] = None
    cash_on_cash: Optional[float] = None          # percent per year, after the whole debt service, on the cash invested
    cumulative_cash_flow: Optional[float] = None
    payback_progress: Optional[float] = None      # percent of the cash invested already recovered
    payback_date: Optional[date] = None           # first month the cumulative cash flow reaches the cash invested
    payback_years_remaining: Optional[float] = None   # an assumption: the average monthly cash flow so far continues
    by_year: List[ReturnYear] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def _months_in(year: int, start: date, end: date) -> int:
    a, b = max(start, date(year, 1, 1)), min(end, date(year, 12, 31))
    return 0 if a > b else (b.year - a.year) * 12 + b.month - a.month + 1


def _rd(x: Optional[float], n: int = 2) -> Optional[float]:
    return None if x is None else round(x + 0.0, n)


def return_summary(entries: Sequence[Entry], acq: Acquisition, start: Optional[date], end: date, has_loan: bool, down_payment: Optional[float],
                   expected: Sequence[str] = EXPECTED_RUNNING) -> Return:
    """The return of a property over its whole holding, and year by year (SPEC 922.13). Only dated facts count; what is not known is `None` and named.

    Definitions (also in docs/operate/finance-property-return.md):
    - cost basis: the acquisition cost; yields are on it.  Gross = income / basis, net = (income - operating costs) / basis, both in percent.
    - the whole-holding yields are an AVERAGE PER YEAR (total / years held), never a total over ten years.  A year yield is not annualised: its `partial` flag
      says that the property was held for less than the whole year.
    - operating costs exclude the loan; interest is shown apart; principal is a transfer.  With a loan linked and no interest known in a year, that year's
      interest is missing and so are its figures after interest.
    - cash invested: the whole acquisition cost, or, with a loan, the down payment plus the acquisition costs other than the price (down payment missing = missing).
    - cash-on-cash: average yearly (income - operating costs - interest - principal) / cash invested.
    - payback: the first month in which the cumulative (income - operating costs - interest - principal) reaches the cash invested; None while it has not.
      The remaining time is a projection of the average monthly cash flow so far, given only when that is positive."""
    r = Return(end=end, cost_basis=acq.total, cost_basis_complete=acq.complete)
    if start is None:
        r.warnings.append("no purchase date: the whole-holding figures are not computed")
    elif start > end:
        r.warnings.append("the purchase date is in the future: nothing is computed")
        start = None
    r.start = start
    if acq.total is None:
        r.warnings.append("no purchase price: yields on the cost basis are not computed")
    if acq.missing:
        r.warnings.append("acquisition cost incomplete, still to add: " + ", ".join(acq.missing))
    es = sorted((e for e in entries if start is None or e.day >= start), key=lambda e: e.day)
    if not es and start is None:
        return r
    first = start or es[0].day
    years = list(range(first.year, end.year + 1))
    interest_any_year = {e.day.year for e in es if e.kind == "mortgage_interest"}
    for y in years:
        ye = [e for e in es if e.day.year == y and e.day <= end]
        months = _months_in(y, first, end)
        row = ReturnYear(year=y, months=months, partial=months < 12)
        row.income = r2(sum(e.amount for e in ye if e.kind in INCOME_KINDS))
        row.operating_costs = r2(sum(e.amount for e in ye if e.kind in COST_KINDS and e.kind not in FINANCING))
        row.noi = r2(row.income - row.operating_costs)
        row.principal = r2(sum(e.amount for e in ye if e.kind == "mortgage_principal")) if has_loan else 0.0
        if has_loan:
            if y in interest_any_year:
                row.interest = r2(sum(e.amount for e in ye if e.kind == "mortgage_interest"))
            else:
                row.missing.append("mortgage_interest")
        else:
            row.interest = 0.0
        if row.interest is not None:
            row.net_after_interest = r2(row.noi - row.interest)
            if row.principal is not None:
                row.cash_flow = r2(row.net_after_interest - row.principal)
        if acq.total:
            row.gross_yield, row.net_yield = _rd(row.income / acq.total * 100), _rd(row.noi / acq.total * 100)
        r.by_year.append(row)
    r.missing = [k for k in expected if not any(e.kind == k for e in es)]
    if r.missing and es:
        r.warnings.append("no running cost recorded for: " + ", ".join(r.missing) + "; the net yield is an upper bound")
    r.income = r2(sum(x.income or 0.0 for x in r.by_year))
    r.operating_costs = r2(sum(x.operating_costs or 0.0 for x in r.by_year))
    r.noi = r2(r.income - r.operating_costs)
    if start is None:
        return r
    r.years_held = round(max((end - start).days + 1, 1) / 365.25, 2)
    if acq.total and r.years_held:
        r.avg_gross_yield, r.avg_net_yield = _rd(r.income / r.years_held / acq.total * 100), _rd(r.noi / r.years_held / acq.total * 100)
    if all(x.interest is not None for x in r.by_year):
        r.interest = r2(sum(x.interest or 0.0 for x in r.by_year))
        r.net_after_interest = r2(r.noi - r.interest)
        if acq.total and r.years_held:
            r.avg_net_yield_after_interest = _rd(r.net_after_interest / r.years_held / acq.total * 100)
    elif has_loan:
        r.warnings.append("a loan is linked but its interest is unknown for some years: figures after interest are not computed")
    # cash invested, cash-on-cash and payback need the whole debt service known
    if acq.total is not None:
        if has_loan:
            if down_payment is not None and acq.price is not None:
                r.cash_invested = r2(down_payment + (acq.total - acq.price))
            else:
                r.warnings.append("a loan is linked and no down payment is set: cash-on-cash and payback are not computed")
        else:
            r.cash_invested = acq.total
    if r.cash_invested and r.cash_invested > 0 and all(x.cash_flow is not None for x in r.by_year):
        r.cumulative_cash_flow = r2(sum(x.cash_flow or 0.0 for x in r.by_year))
        if r.years_held:
            r.cash_on_cash = _rd(r.cumulative_cash_flow / r.years_held / r.cash_invested * 100)
        r.payback_progress = _rd(r.cumulative_cash_flow / r.cash_invested * 100)
        run, k = 0.0, None
        for key in month_keys(first, end):
            for e in es:
                if f"{e.day.year:04d}-{e.day.month:02d}" == key:
                    if e.kind in INCOME_KINDS:
                        run += e.amount
                    elif e.kind in COST_KINDS:
                        run -= e.amount
            if run >= r.cash_invested:
                k = key
                break
        if k:
            r.payback_date = date(int(k[:4]), int(k[5:]), 1)
        else:
            n = len(month_keys(first, end))
            monthly = r.cumulative_cash_flow / n if n else 0
            if monthly > 0:
                r.payback_years_remaining = _rd((r.cash_invested - r.cumulative_cash_flow) / monthly / 12, 1)
    return r
