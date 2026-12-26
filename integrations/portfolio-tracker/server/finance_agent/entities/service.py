# SPDX-License-Identifier: MPL-2.0
"""Turns the entities store's records into the contract's models (SPEC 926.1). Pure over what it is given: the routes load the records."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..assets.model import AssetRec, Valuation
from ..view import contract as C
from . import calc
from .model import EntityRec, FlowRec, LoanRec, Member, Shareholder, StakeRec

LOAN_STALE_DAYS = 120
EXTERNAL = "external holder"
TREASURY = "treasury shares"


def stake_percent(st: StakeRec, register: Sequence[Shareholder]) -> Optional[float]:
    """SPEC 926.3: a linked stake reads `stake_percent` from its register row (the live truth); otherwise the typed (or last-known) one."""
    row = next((r for r in register if r.id == st.shareholder_id), None) if st.shareholder_id else None
    return row.percent if row is not None else st.stake_percent


def summary(register: Sequence[Shareholder]) -> str:
    """A line for a member: how many holders and how much is not listed. No name, no label."""
    return f"{len(register)} holder(s) listed, {calc.unlisted(r.percent for r in register):g}% not listed"


def register_rows(register: Sequence[Shareholder], person: str) -> Tuple[List[C.RegisterRow], float]:
    rows = []
    for r in sorted(register, key=lambda x: (-x.percent, x.id)):
        if r.kind == "eri_member":
            kind, label = ("me" if r.person == person else "eri_member"), (r.label or r.person or "")
        elif r.kind == "external":
            kind, label = "external", r.label or EXTERNAL
        else:
            kind, label = "treasury", r.label or TREASURY
        rows.append(C.RegisterRow(holder_label=label, kind=kind, percent=r.percent, units=r.units, as_of=r.as_of, third_party=r.kind == "external"))  # type: ignore[arg-type]
    return rows, calc.unlisted(r.percent for r in register)


def entity_basis(rec: EntityRec, register: Sequence[Shareholder]) -> C.TotalBasis:
    return C.TotalBasis(includes=["the register as the members typed it"], excludes=["the entity's own accounts and assets (counted through the stake, never added)"],
                        source="ERI entities", as_of=rec.equity_as_of,
                        note="percentages are not normalised: under 100 the rest is shown as not listed; the equity is the one the owner declared")


def entity_model(rec: EntityRec, member: Member, register: Sequence[Shareholder], members: Sequence[Member], person: str, detail: bool = True) -> C.Entity:
    if not member.accepted:                      # an invitation: the name and the role, nothing else
        return C.Entity(id=rec.id, name=rec.name, kind=rec.kind, currency=rec.currency, status=rec.status, role=member.role, accepted=False)  # type: ignore[arg-type]
    rows, unl = register_rows(register, person)
    return C.Entity(id=rec.id, name=rec.name, kind=rec.kind, currency=rec.currency, status=rec.status, role=member.role,  # type: ignore[arg-type]
                    equity=rec.equity, equity_as_of=rec.equity_as_of, basis=entity_basis(rec, register), register=rows if detail else [],
                    unlisted_percent=unl, members=sorted(m.person for m in members if m.accepted) if detail else [])


def adjusted_basis(st: StakeRec, flows: Sequence[FlowRec]) -> float:
    c = sum(f.amount for f in flows if f.kind == "capital_contribution")
    r = sum(f.amount for f in flows if f.kind == "capital_return")
    return calc.cost_basis(st.cost_basis, c, r)


def stake_model(st: StakeRec, register: Optional[Sequence[Shareholder]], flows: Sequence[FlowRec]) -> C.AssetStake:
    return C.AssetStake(entity_id=st.entity_id, entity_name=st.entity_name, stake_percent=stake_percent(st, register or []), shareholder_id=st.shareholder_id,
                        units=st.units, cost_basis=adjusted_basis(st, flows), valuation_method=st.valuation_method,  # type: ignore[arg-type]
                        shareholders_summary=summary(register) if register else None)


def historical_cost_valuation(rec: AssetRec, st: StakeRec, flows: Sequence[FlowRec], today: date) -> Optional[Valuation]:
    """`historical_cost`: the value IS the adjusted basis, dated by the acquisition (else today). A synthetic row, never stored."""
    if st.valuation_method != "historical_cost":
        return None
    return Valuation(rec.id, rec.acquired_on or today, adjusted_basis(st, flows), rec.currency, "historical_cost", "declared", True, "", method="historical_cost")


def loan_model(l: LoanRec, today: date) -> C.ShareholderLoan:
    return C.ShareholderLoan(id=l.id, asset_id=l.asset_id, entity_id=l.entity_id, principal_initial=l.principal_initial, principal_residual=l.principal_residual,
                             residual_as_of=l.residual_as_of, rate_annual=l.rate_annual, maturity_date=l.maturity_date, subordinated=l.subordinated,
                             stale=(today - l.residual_as_of).days > LOAN_STALE_DAYS)


def loans_basis(loans: Sequence[LoanRec]) -> C.TotalBasis:
    return C.TotalBasis(includes=[f"{len(loans)} shareholder loan(s) at their typed residual"],
                        excludes=["the stake's value", "any total: a loan is a receivable listed apart"], source="ERI shareholder loans",
                        as_of=min((l.residual_as_of for l in loans), default=None),
                        note="not discounted, and it carries the credit risk of the company; the principal is not a return of the stake")
