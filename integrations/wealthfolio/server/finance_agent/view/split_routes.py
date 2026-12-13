# SPDX-License-Identifier: AGPL-3.0-only
"""`/app/view/v1/household/split*` and `/household/common*`: shared expenses, the split rule and the settle-up (SPEC §920).

Every route acts for the caller only (identity from the signed header) inside the household the OPERATOR put them in (SPEC §917). Nothing
here reads a person's accounts or movements: a payer shares an expense by posting its day, amount, bucket and an optional note. No write moves
money (ERI only records who owes whom), so none asks for a phone approval, as the sharing switch of §917 does not.
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..identity import Caller
from ..native.store import NativeStore
from . import split as S
from .contract import (HouseholdSplit, Meta, SharedExpense, SplitBalance, SplitMember, SplitRule, SplitSettlement,
                       SplitTransfer, SplitWeight)
from . import routes as R

router = APIRouter(prefix="/app/view/v1/household", include_in_schema=False)
log = logging.getLogger("finance-agent.view.split")


class _Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    cadence: str = "monthly"
    buckets: Optional[List[str]] = None
    shares: Dict[str, Dict[str, float]] = Field(default_factory=dict)


class _Agree(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rev: int


class _Income(BaseModel):
    model_config = ConfigDict(extra="forbid")
    monthly: Optional[float] = None


class _Expense(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: date
    amount: float
    bucket: str
    note: str = ""
    ref: str = ""


class _Settle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    balance_id: str


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _mutate(st: NativeStore, hid: str, fn: Callable[[Dict[str, Any]], Any]) -> Any:
    """Load, change, save with the optimistic version; a concurrent write is retried on the fresh document."""
    for _ in range(6):
        doc, ver = await st.split_load(hid)
        state = {**S.new_state(), **doc}
        try:
            out = fn(state)
        except S.SplitError as e:
            raise HTTPException(422, str(e))
        if await st.split_save(hid, state, ver):
            return out
    raise HTTPException(409, "the household's shared expenses are being changed: try again")


def _view(st_doc: Dict[str, Any], hid: str, members, me: str, today: date) -> HouseholdSplit:
    import os
    state = {**S.new_state(), **st_doc}
    s = S.settings_of(state)
    ok, waiting = S.agreed(state, members)
    bal = S.compute(state, members, today)
    rule = SplitRule(kind=s["kind"], cadence=s["cadence"], buckets=list(s["buckets"]), shares=s["shares"], agreed=ok,
                     waiting_for=waiting, proposed_by=s["updated_by"], rev=int(s["rev"]), is_default=bool(s.get("default")))
    weights = None
    if s["kind"] == "income-proportional":
        w, _ = S.weights(state, members, "")
        weights = [SplitWeight(person=m, percent=round(w[m] * 100, 1)) for m in members] if w else None
    elif s["kind"] == "equal":
        weights = [SplitWeight(person=m, percent=round(100.0 / len(members), 1)) for m in members]
    exp = [SharedExpense(id=e["id"], paid_by=e["paid_by"], day=date.fromisoformat(e["day"]), amount=e["cents"] / 100.0,
                         bucket=e["bucket"], note=e.get("note", ""), mine=e["paid_by"] == me) for e in S.open_expenses(state)]
    sets = state["settlements"]
    last = sets[-1]["id"] if sets else None
    srows = [SplitSettlement(
        id=r["id"], created_by=r["created_by"], created=datetime.fromisoformat(r["created"]).date(), period=r["period"],
        count=r["count"], transfers=[SplitTransfer(from_person=t["from"], to_person=t["to"], amount=t["amount"]) for t in r["transfers"]],
        can_reopen=r["id"] == last and (today - datetime.fromisoformat(r["created"]).date()).days <= S.UNDO_DAYS)
        for r in reversed(sets[-12:])]
    balance = SplitBalance(
        id=bal["id"], computed=bal["computed"], reason=bal["reason"], due=bal["due"], period_start=bal["period_start"],
        period_end=bal["period_end"], open=bal["open"],
        members=[SplitMember(person=m["person"], is_me=m["person"] == me, income_declared=m["person"] in state["incomes"],
                             paid=m["paid"], owed=m["owed"], net=m["net"]) for m in bal["members"]],
        transfers=[SplitTransfer(from_person=t["from"], to_person=t["to"], amount=t["amount"]) for t in bal["transfers"]])
    meta = Meta(provider="eri-household-split", as_of=today, currency=os.environ.get("FINANCE_BASE_CURRENCY") or "EUR",
                assumptions=["Only expenses a payer chose to share are here; nobody sees another adult's accounts, spending or categories.",
                             "ERI records who owes whom; it never moves money."],
                warnings=([f"Waiting for {', '.join(waiting)} to agree to the rule."] if not ok else [])
                + (["An income is missing: the income-proportional rule cannot be applied yet."] if not bal["computed"] else []),
                capabilities={"household_split": True})
    return HouseholdSplit(meta=meta, household_id=hid, rule=rule, weights=weights, expenses=exp, balance=balance, settlements=srows)


async def _ctx(request: Request, who: Caller):
    st, _sc, (hid, members) = R._household_ctx(request, who)
    return st, hid, list(members), who.user.lower()


async def _answer(st: NativeStore, hid: str, members, me: str) -> HouseholdSplit:
    doc, _ = await st.split_load(hid)
    return _view(doc, hid, members, me, R._A().oggi())


@router.get("/split", dependencies=[Depends(R._on)], response_model=HouseholdSplit)
async def split_view(request: Request, who: Caller = Depends(_caller)):
    st, hid, members, me = await _ctx(request, who)
    return await _answer(st, hid, members, me)


@router.put("/split/settings", dependencies=[Depends(R._on)], response_model=HouseholdSplit)
async def split_propose(body: _Rule, request: Request, who: Caller = Depends(_caller)):
    """Proposes a rule: it is in force for the household only when every adult has agreed (the proposer agrees by proposing)."""
    st, hid, members, me = await _ctx(request, who)
    await _mutate(st, hid, lambda s: S.propose(s, me, members, body.model_dump()))
    return await _answer(st, hid, members, me)


@router.post("/split/settings/agree", dependencies=[Depends(R._on)], response_model=HouseholdSplit)
async def split_agree(body: _Agree, request: Request, who: Caller = Depends(_caller)):
    st, hid, members, me = await _ctx(request, who)
    await _mutate(st, hid, lambda s: S.agree(s, me, body.rev))
    return await _answer(st, hid, members, me)


@router.put("/split/income", dependencies=[Depends(R._on)], response_model=HouseholdSplit)
async def split_income(body: _Income, request: Request, who: Caller = Depends(_caller)):
    """The caller's OWN monthly income for the proportional rule, or null to withdraw it. Only the weights are ever shown."""
    st, hid, members, me = await _ctx(request, who)
    await _mutate(st, hid, lambda s: S.set_income(s, me, body.monthly))
    return await _answer(st, hid, members, me)


@router.post("/common", dependencies=[Depends(R._on)], response_model=HouseholdSplit)
async def common_add(body: _Expense, request: Request, who: Caller = Depends(_caller)):
    st, hid, members, me = await _ctx(request, who)
    today = R._A().oggi()
    await _mutate(st, hid, lambda s: S.add_expense(s, me, body.day, body.amount, body.bucket, body.note, body.ref, today))
    return await _answer(st, hid, members, me)


@router.delete("/common/{expense_id}", dependencies=[Depends(R._on)], response_model=HouseholdSplit)
async def common_remove(expense_id: int, request: Request, who: Caller = Depends(_caller)):
    st, hid, members, me = await _ctx(request, who)
    await _mutate(st, hid, lambda s: S.remove_expense(s, me, expense_id))
    return await _answer(st, hid, members, me)


@router.post("/split/settle", dependencies=[Depends(R._on)], response_model=HouseholdSplit)
async def split_settle(body: _Settle, request: Request, who: Caller = Depends(_caller)):
    """Records that the household settled up what the caller was shown (`balance_id`). It moves no money."""
    st, hid, members, me = await _ctx(request, who)
    today = R._A().oggi()
    await _mutate(st, hid, lambda s: S.settle(s, me, members, body.balance_id, today))
    return await _answer(st, hid, members, me)


@router.delete("/split/settle/{settlement_id}", dependencies=[Depends(R._on)], response_model=HouseholdSplit)
async def split_reopen(settlement_id: int, request: Request, who: Caller = Depends(_caller)):
    st, hid, members, me = await _ctx(request, who)
    today = R._A().oggi()
    await _mutate(st, hid, lambda s: S.reopen(s, me, members, settlement_id, today))
    return await _answer(st, hid, members, me)
