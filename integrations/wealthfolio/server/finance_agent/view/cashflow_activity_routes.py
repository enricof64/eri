# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer, slice CF14 (docs/dev/eri-finance-cashflow.md 23): the activity ledger. Two hidden READ routes behind `FINANCE_PLAN_CASHFLOW_ACTIVITY` (off by default) and the
person's own cash-flow switch: `GET /cashflow/activities` and `GET /cashflow/activities/{id}/ledger`. They write nothing and change no number of the spendable amount: an activity
pool is never in the personal one (23.2). The records are the person's own; another person's activity is a 404."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request

from ..identity import Caller
from ..plan import flags, registry, runtime
from ..plan import store_activity, store_roles  # noqa: F401  register the stores
from . import cashflow_routes as CF, routes as R

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
MAX_MONTHS = 36


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    await R._on(request)


async def _gate(request: Request, who: Caller):
    """404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_ACTIVITY` and the person's own cash-flow switch are on."""
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not (s.cashflow_enabled and flags.cashflow_part("ACTIVITY")):
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return s


@router.get("/cashflow/activities", dependencies=[Depends(_on)])
async def activities(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The person's activities (a let property, a freelance job): id, label, kind, state. Read only."""
    await _gate(request, who)
    st = await runtime.store(request, "activity", registry.FACTORIES["activity"])
    return {"capability": "cashflow", "activities": [{"id": a.id, "label": a.label, "kind": a.kind, "state": a.state} for a in await st.activities(who.user)]}


@router.get("/cashflow/activities/{activity}/ledger", dependencies=[Depends(_on)])
async def ledger(request: Request, activity: int = Path(..., ge=1), months: int = Query(12, ge=1, le=MAX_MONTHS), to: Optional[date] = Query(None),
                 who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The ledger of one activity over the last `months` calendar months ending at `to` (default today): income, costs, net, the interim tax reserve and capital items per
    month and per year, with the categories behind them. What belongs to the activity: the movements of the accounts you tagged side activity and bound to it, and the
    movements you assigned to it. Transfers between your own accounts are neither. Money in whole cents; an estimate; read only."""
    from ..plan import cashflow_activity as CA, loaders
    await _gate(request, who)
    st = await runtime.store(request, "activity", registry.FACTORIES["activity"])
    book = await st.book(who.user, activity)
    if book is None:
        raise HTTPException(404, "that activity is not one of yours")
    today, txs, _pay, _setting = await CF._reserve_facts(request, who)
    end = min(to or today, today)
    first = _back(end, months)
    roles = await (await runtime.store(request, "roles", registry.FACTORIES["roles"])).roles(who.user)
    mine = set((await loaders.accounts_of(request, who.user)).keys())
    ids = sorted(r.account_id for r in roles if r.role == "side_activity" and r.activity_id == activity and r.account_id in mine)
    out = CA.ledger(book, txs, ids, first, end)
    return {"capability": "cashflow", "unit": "cents", "estimate": True, **out, "accounts": len(ids),
            "basis": "Income, costs and net of this activity from your own movements; the tax reserve is the stop-gap you set, not a tax calculation. ERI moves no money."}


def _back(end: date, months: int) -> date:
    y, m = end.year, end.month - (months - 1)
    while m < 1:
        y, m = y - 1, m + 12
    return date(y, m, 1)
