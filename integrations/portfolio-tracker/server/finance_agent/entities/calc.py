# SPDX-License-Identifier: MPL-2.0
"""The arithmetic of SPEC 926, pure and shared with the golden vectors (`contract/finance-read-v1/golden_vectors_entities.json`).
No store, no network. «Insufficient data» is `None` (the caller adds a warning), never 0."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# SPEC 926.2: the kinds a stake's movement can have (`asset_link.cost_kind` of a `transaction` link); the sign is the direction of the money for the person
INCOMING = ("dividend", "capital_return", "shareholder_loan_repayment", "shareholder_loan_interest")
OUTGOING = ("capital_contribution", "shareholder_loan_out", "fee")
STAKE_KINDS = INCOMING + OUTGOING
LOAN_KINDS = ("shareholder_loan_out", "shareholder_loan_repayment", "shareholder_loan_interest")
EPS = 1e-9


def r2(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x + 0.0, 2)


# ── the register ────────────────────────────────────────────────────────────

def register_ok(percents: Sequence[float]) -> bool:
    """SPEC 926.3: less than 100 is allowed (shown as not listed), more than 100 or a negative one is refused, nothing is normalised."""
    return all(0 <= p <= 100 for p in percents) and sum(percents) <= 100.0 + EPS


def unlisted(percents: Iterable[float]) -> float:
    return round(max(0.0, 100.0 - sum(percents)), 4)


# ── stake value ─────────────────────────────────────────────────────────────

def net_equity_estimate(equity: Optional[float], stake_percent: Optional[float]) -> Optional[float]:
    """The whole entity's net equity times the stake, floored at 0: a company in deficit is not a negative asset (limited liability)."""
    if equity is None or stake_percent is None:
        return None
    return r2(max(0.0, equity * stake_percent / 100.0))


def cost_basis(initial: float, contributed: float, returned: float) -> float:
    """initial + contributions - capital returned, never below 0 (a return above the basis is a gain, not a negative cost)."""
    return r2(max(0.0, initial + contributed - returned))


# ── returns ─────────────────────────────────────────────────────────────────

@dataclass
class Flow:
    day: date
    amount: float          # positive magnitude
    kind: str              # a member of STAKE_KINDS


@dataclass
class Returns:
    distributions_received: Optional[float] = None
    capital_returned: Optional[float] = None
    contributed: Optional[float] = None
    fees: Optional[float] = None
    cost_basis: Optional[float] = None
    yield_on_cost: Optional[float] = None
    yield_on_value: Optional[float] = None
    total_gain: Optional[float] = None
    multiple: Optional[float] = None
    money_weighted_return: Optional[float] = None
    warnings: List[str] = field(default_factory=list)


def money_weighted(flows: Sequence[Tuple[date, float]]) -> Optional[float]:
    """Annualised rate (percent) that zeroes the net present value of the dated flows (negative = money in, positive = money out/terminal value).
    Bisection on [-99%, 10000%], 200 steps, deterministic. `None` with fewer than two flows or with no sign change (no root)."""
    fl = sorted((d, a) for d, a in flows if a)
    if len(fl) < 2 or not (any(a < 0 for _, a in fl) and any(a > 0 for _, a in fl)):
        return None
    t0 = fl[0][0]

    def npv(rate: float) -> float:
        return sum(a / (1.0 + rate) ** (((d - t0).days) / 365.0) for d, a in fl)
    lo, hi = -0.99, 100.0
    flo, fhi = npv(lo), npv(hi)
    if flo * fhi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2.0
        fm = npv(mid)
        if abs(fm) < 1e-9:
            lo = hi = mid
            break
        if flo * fm < 0:
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return round((lo + hi) / 2.0 * 100.0, 2)


def returns(flows: Sequence[Flow], start: date, end: date, initial_basis: float, value_my_share: Optional[float], acquired_on: Optional[date],
            today: date) -> Returns:
    """SPEC 926.1 `AssetProfitability` for a stake. `flows` are the CONFIRMED movements (loan movements are left out of every figure here: a loan
    is a receivable of its own and its principal is not a return of the stake). Distributions and the two yields are over [start, end]; the
    basis, the total gain, the multiple and the money-weighted return are since the first flow."""
    r = Returns()
    own = [f for f in flows if f.kind not in LOAN_KINDS]
    inw = [f for f in own if start <= f.day <= end]
    s = lambda fs, k: sum(f.amount for f in fs if f.kind == k)          # noqa: E731
    contributed, returned = s(own, "capital_contribution"), s(own, "capital_return")
    r.contributed, r.capital_returned, r.fees = r2(contributed), r2(returned), r2(s(own, "fee"))
    r.cost_basis = cost_basis(initial_basis, contributed, returned)
    if not inw:
        r.warnings.append("no confirmed movement in the period: distributions are not computed")
    else:
        r.distributions_received = r2(s(inw, "dividend"))
        if r.cost_basis and r.cost_basis > 0:
            r.yield_on_cost = round(r.distributions_received / r.cost_basis * 100, 2)
        else:
            r.warnings.append("no positive cost basis: the yield on cost is not computed")
        if value_my_share and value_my_share > 0:
            r.yield_on_value = round(r.distributions_received / value_my_share * 100, 2)
        else:
            r.warnings.append("no value: the yield on value is not computed")
    invested = initial_basis + contributed
    if value_my_share is None:
        r.warnings.append("no value: total gain, multiple and money-weighted return are not computed")
        return r
    received = s(own, "dividend") + returned
    r.total_gain = r2(value_my_share + received - invested - r.fees)
    if invested > 0:
        r.multiple = round((value_my_share + received) / invested, 4)
    else:
        r.warnings.append("nothing invested: the multiple is not computed")
    ds: List[Tuple[date, float]] = []
    if initial_basis > 0 and acquired_on:
        ds.append((acquired_on, -initial_basis))
    elif initial_basis > 0:
        r.warnings.append("no acquisition date: the money-weighted return is not computed")
    for f in own:
        ds.append((f.day, -f.amount if f.kind in OUTGOING else f.amount))
    ds.append((today, value_my_share))
    if not (initial_basis > 0 and not acquired_on):
        r.money_weighted_return = money_weighted(ds)
        if r.money_weighted_return is None:
            r.warnings.append("fewer than two flows or no sign change: the money-weighted return is not computed")
    return r


def sign_ok(kind: str, cents: int) -> bool:
    """A dividend or a return is money in, a contribution or a fee money out; `other` kinds are refused by the caller."""
    return cents > 0 if kind in INCOMING else cents < 0 if kind in OUTGOING else False
