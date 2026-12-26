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
    """The person's activities (a let property, a freelance job): id, label, kind, state, with their categories, assignment rules and tax rule. Read only."""
    await _gate(request, who)
    st = await runtime.store(request, "activity", registry.FACTORIES["activity"])
    out = []
    for a in await st.activities(who.user):
        b = await st.book(who.user, a.id)
        out.append({"id": a.id, "label": a.label, "kind": a.kind, "state": a.state, "categories": [{"key": k, "kind": v} for k, v in sorted(b.categories.items())],
                    "rules": [{"id": r.id, "category_key": r.category_key, "priority": r.priority, "conditions": r.conditions} for r in sorted(b.rules, key=lambda x: (x.priority, x.id))],
                    "tax": {"method": b.tax.method, "rate_bp": b.tax.rate_bp, "amount_cents": b.tax.amount_cents}})
    return {"capability": "cashflow", "activities": out}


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


async def _bound(request: Request, who: Caller, activity: int):
    from ..plan import loaders
    roles = await (await runtime.store(request, "roles", registry.FACTORIES["roles"])).roles(who.user)
    mine = set((await loaders.accounts_of(request, who.user)).keys())
    return sorted(r.account_id for r in roles if r.role == "side_activity" and r.activity_id == activity and r.account_id in mine)


@router.get("/cashflow/activities/{activity}/plan", dependencies=[Depends(_on)])
async def plan(request: Request, activity: int = Path(..., ge=1), months: int = Query(12, ge=1, le=24), who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The activity's own reserves (its irregular annual costs smoothed per month, the interim tax reserve) and its forecast pool over the next `months`: what it earns, what it holds
    back, what is free to pass on to your personal pool. It never enters your spendable cash and moves no money: passing money on is your own transfer. Whole cents; an estimate."""
    from ..books import attribution  # noqa: F401
    from ..plan import cashflow_activity as CA, cashflow_activity_plan as CP
    from . import plan_env_routes as PE
    await _gate(request, who)
    st = await runtime.store(request, "activity", registry.FACTORIES["activity"])
    book = await st.book(who.user, activity)
    if book is None:
        raise HTTPException(404, "that activity is not one of yours")
    today, txs, _pay, _setting = await CF._reserve_facts(request, who)
    ids = await _bound(request, who, activity)
    led = CA.ledger(book, txs, ids, _back(today, CP.WINDOW), today)
    _accts, bal, _last = await PE._accounts(request, who)
    cash = None if not ids or any(bal.get(i) is None for i in ids) else sum(bal[i] for i in ids)
    tax = {"method": book.tax.method, "rate_bp": book.tax.rate_bp, "amount_cents": book.tax.amount_cents}
    return {"capability": "cashflow", "unit": "cents", "estimate": True, "activity": led["activity"], "accounts": len(ids), "tax_method": book.tax.method,
            "reserves": CP.reserves(led, today, tax), "forecast": CP.forecast(led, today, tax, cash, months),
            "basis": "Twelve-month averages of this activity's own movements carried forward; the tax reserve is the stop-gap you set, not a tax calculation. ERI moves no money: passing "
                     "money to your personal account is your own transfer."}


@router.get("/cashflow/role-report", dependencies=[Depends(_on)])
async def role_report(request: Request, month: Optional[str] = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """For one calendar month (default the current one): money in, out and net per ROLE of your accounts (income, spending, shared household, side activity, savings, other), and
    per activity its own net. Transfers between your own accounts are shown apart, never as in or out. Read only."""
    from ..plan import cashflow_activity as CA, cashflow_activity_plan as CP, loaders
    await _gate(request, who)
    today, txs, _pay, _setting = await CF._reserve_facts(request, who)
    month = month or f"{today.year:04d}-{today.month:02d}"
    mine = set((await loaders.accounts_of(request, who.user)).keys())
    rows = [r for r in await (await runtime.store(request, "roles", registry.FACTORIES["roles"])).roles(who.user) if r.account_id in mine]
    got = CP.role_report([(r.account_id, r.role) for r in rows], txs, month)
    st = await runtime.store(request, "activity", registry.FACTORIES["activity"])
    first = date(int(month[:4]), int(month[5:]), 1)
    acts = []
    for a in await st.activities(who.user):
        book = await st.book(who.user, a.id)
        ids = sorted(r.account_id for r in rows if r.role == "side_activity" and r.activity_id == a.id)
        led = CA.ledger(book, txs, ids, first, _month_end(first))
        m = led["months"][0] if led["months"] else None
        acts.append({"id": a.id, "label": a.label, "income_cents": m["income_cents"] if m else 0, "cost_cents": m["cost_cents"] if m else 0, "net_cents": m["net_cents"] if m else 0,
                     "tax_reserve_cents": m["tax_reserve_cents"] if m else 0})
    return {"capability": "cashflow", "unit": "cents", **got, "activities": acts}


def _month_end(first: date) -> date:
    y, m = (first.year + 1, 1) if first.month == 12 else (first.year, first.month + 1)
    from datetime import timedelta
    return date(y, m, 1) - timedelta(days=1)


def _back(end: date, months: int) -> date:
    y, m = end.year, end.month - (months - 1)
    while m < 1:
        y, m = y - 1, m + 12
    return date(y, m, 1)
