# SPDX-License-Identifier: MPL-2.0
"""The person's SHARE of a recurring payment (SPEC 1010.1). Pure maths plus one loader; the detector is not touched.

A payment is detected on the FULL amounts (a stable stream, whoever holds the account). Afterwards each row gets the viewer's part, by this precedence:

1. a **loan instalment**: the stream matches the instalment (plus insurance) of one of the person's loan accounts, and that loan is linked to assets the
   person owns a share of: the share is the asset quota times the link's allocation (a 67.97 / 32.03 split stays 67.97 / 32.03);
2. a **joint account**: the share `books.attribution.Resolver` already gives for that account (an agreement of the holders, the person's private row for an
   external holder, else an EQUAL split among the holders: 50% for two);
3. otherwise the person's own account: 100%.

`amount` and `yearly` of the row become the viewer's share; `total_amount`, `total_yearly`, `share_percent` and `share_source` say how. Money is integer
cents and the cut is the largest-remainder one of the attribution module, never float multiplication."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..assets.model import insurance_at
from .types import cents as to_cents

LOAN_TOLERANCE = 0.02            # a variable-rate instalment moves a little: 2% (at least 1.00) around instalment (+ insurance)
SOURCES = ("own", "loan_asset", "joint_default", "joint_agreed", "joint_private")


@dataclass(frozen=True)
class LoanShare:
    loan_id: str
    instalment: float
    insurance: float
    percent: float               # the person's part of the instalment, 0..100


def loan_shares(person: str, terms: Mapping[str, Any], links: Sequence[Any], assets: Sequence[Any], loan_ids: Sequence[str], today: date) -> List[LoanShare]:
    """One entry per loan account of the person that has an instalment and whose assets say which part is theirs. A loan whose allocations do not add up
    to 100% (or an asset the person holds no share of) gives no entry: the payment then falls back to the account rule."""
    by_asset = {a.id: a for a in assets}
    out: List[LoanShare] = []
    for lid in loan_ids:
        t = terms.get(lid)
        if t is None or not t.instalment or t.instalment_every not in (None, "", "month"):
            continue
        ls = [l for l in links if l.kind == "liability" and l.target_id == lid and l.asset_id in by_asset]
        if not ls:
            continue
        alloc = [Fraction(str(l.allocation_percent)) if l.allocation_percent is not None else None for l in ls]
        if len(ls) == 1 and alloc[0] is None:
            alloc = [Fraction(100)]
        if any(a is None for a in alloc) or sum(alloc) != 100:
            continue
        pct = Fraction(0)
        for l, a in zip(ls, alloc):
            mine = next((o.share_percent for o in by_asset[l.asset_id].owners if o.person == person), 0.0)
            pct += a / 100 * Fraction(str(mine))
        out.append(LoanShare(lid, float(t.instalment), insurance_at(t.insurance, today) if t.insurance else 0.0, float(pct)))
    return out


def match_loan(amount: float, cadence: str, loans: Sequence[LoanShare]) -> Optional[LoanShare]:
    """The loan a monthly payment of `amount` is the instalment of, or None (also when two loans fit: never guess)."""
    if cadence != "monthly":
        return None
    hit = [l for l in loans
           if any(abs(amount - v) <= max(1.0, LOAN_TOLERANCE * v) for v in {l.instalment, round(l.instalment + l.insurance, 2)})]
    return hit[0] if len(hit) == 1 else None


def _cut(cents: int, percent: Fraction) -> int:
    """The person's part of `cents` at `percent`, to the cent, half away from zero."""
    num = cents * percent / 100
    return int(num + Fraction(1, 2)) if num >= 0 else -int(-num + Fraction(1, 2))


def decide(row: Mapping[str, Any], today: date, resolver: Any = None, loans: Sequence[LoanShare] = ()) -> Tuple[Fraction, str]:
    """THE rule of 1010.1, in one place: the viewer's `(percent, source)` for one payment. An explicit loan share (the asset quotas and the
    loan's allocations) wins over the joint-account split, which wins over 100%. Used by the Plan rows, the Budget card, the cash forecast
    and the spendable month, so no screen can show a different quota for the same payment."""
    loan = match_loan(row["amount"], row["cadence"], loans) if row.get("direction") == "out" else None
    j = getattr(resolver, "joint", {}) if resolver is not None else {}
    if loan is not None:
        return Fraction(str(loan.percent)), "loan_asset"
    if row.get("account_id") in j and j[row["account_id"]].n >= 2:
        sh_pct, how = resolver.my_percent(row["account_id"], row.get("category") or "", today)
        return sh_pct, "joint_" + how
    return Fraction(100), "own"


def part(cents: int, row: Mapping[str, Any], pct: Fraction, src: str, today: date, resolver: Any = None) -> int:
    """The viewer's part of `cents` of that payment, to the cent: the attribution cut for a joint account (both holders' parts add up), the
    percentage cut for a loan, everything for an own account."""
    if src.startswith("joint_"):
        return resolver.mine(row["account_id"], row.get("category") or "", today, cents)
    if src == "own":
        return cents
    return _cut(cents, pct)


def apply_shares(rows: Sequence[Dict[str, Any]], person: str, today: date, resolver: Any = None, loans: Sequence[LoanShare] = ()) -> List[Dict[str, Any]]:
    """The rows of `read_subs._apply_items` with the viewer's share. Rows are copied; the totals stay in `total_*`."""
    out = []
    for r in rows:
        total_a, total_y = to_cents(r["amount"]), to_cents(r["yearly"])
        pct, src = decide(r, today, resolver, loans)
        a, y = part(total_a, r, pct, src, today, resolver), part(total_y, r, pct, src, today, resolver)
        out.append({**r, "amount": a / 100.0, "yearly": y / 100.0, "total_amount": total_a / 100.0, "total_yearly": total_y / 100.0,
                    "share_percent": float(round(pct, 2)), "share_source": src})
    return out


def occurrence_part(expected_cents: int, cents: int, row: Mapping[str, Any], today: date, shares: Optional[Mapping[str, Any]]) -> int:
    """The viewer's part of one amount (`cents`) of an outgoing occurrence whose expected amount is `expected_cents`: the SAME decision as the
    recurring rows (`decide`, taken on the expected amount so its low and high follow the same quota). `shares` is `view.recurring_shares.load`."""
    if not shares or row.get("direction") != "out":
        return cents
    resolver, loans = shares.get("resolver"), shares.get("loans", ())
    pct, src = decide({**row, "amount": expected_cents / 100.0}, today, resolver, loans)
    return part(cents, row, pct, src, today, resolver)


def scale_debts(debts: Sequence[Any], loans: Sequence[LoanShare]) -> List[Any]:
    """The loan debts of the cash plan at the person's share (SPEC 1010.1): a debt that is the record of one of the person's loans (`liability_id`)
    with a LoanShare pays that percentage of its instalment and of its insurance. Any other debt, or a loan whose quota is not known, stays whole."""
    import dataclasses
    by = {l.loan_id: l for l in loans}
    out = []
    for d in debts:
        l = by.get(getattr(d, "liability_id", "") or "")
        if l is None:
            out.append(d)
            continue
        pct = Fraction(str(l.percent))
        out.append(dataclasses.replace(d, min_payment_cents=_cut(d.min_payment_cents, pct),
                                       insurance=tuple((day, _cut(c, pct)) for day, c in d.insurance)))
    return out
