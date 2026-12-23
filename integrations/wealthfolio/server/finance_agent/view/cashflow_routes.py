# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer, slice CF0 (docs/dev/eri-finance-cashflow.md): ONE hidden route, the status of the layer.

It answers 404 unless the master flag, `FINANCE_PLAN_CASHFLOW` and the caller's own plan switch are on (the same gate as every plan route), and
then reports which parts are on. Nothing is computed here and nothing is written: the later slices add their routes behind the same gate."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request

from ..identity import Caller
from ..plan import flags, registry, runtime
from ..plan import ops_cashflow, store_subs  # noqa: F401  register the `roles` and `subs` stores
from . import routes as R

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    await R._on(request)


@router.get("/cashflow/status", dependencies=[Depends(_on)])
async def status(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not s.cashflow_enabled:
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return {"capability": "cashflow", "parts": {p.lower(): flags.cashflow_part(p) for p in flags.CASHFLOW_PARTS},
            "setting": {"period_mode": s.period_mode, "notify_trend": s.notify_trend, "quiet_from": s.quiet_from, "quiet_to": s.quiet_to}}


# ── CF1: the pay period and the account roles (docs/dev/eri-finance-cashflow.md 3.1, 3.9, 4) ───────────────────────────────

HISTORY_DAYS = 400


async def _gate_roles(request: Request, who: Caller):
    """404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_ROLES` and the person's own cash-flow switch are on."""
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not (s.cashflow_enabled and flags.cashflow_part("ROLES")):
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return s


async def _facts(request: Request, who: Caller):
    from datetime import timedelta
    from ..plan import loaders
    from ..plan.types import to_plan_txs
    A = R._A()
    today = A.oggi()
    rows, _stats, _c = await A._load_txs(request, who, today - timedelta(days=HISTORY_DAYS), today)
    accounts = await loaders.accounts_of(request, who.user)
    return today, to_plan_txs(rows), accounts


def _stream_view(s: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": s["id"], "label": s["key"], "account": s["account"], "rule": s["rule"], "anchor": s["anchor"], "jitter_days": s["jitter_days"],
            "confidence": s["confidence"], "primary": s["primary"], "occurrences": s["n"], "last": s["last_date"], "next": s["next_date"],
            "typical": round(s["median_cents"] / 100, 2)}


@router.get("/cashflow/period", dependencies=[Depends(_on)])
async def period(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The pay period (start, end, days left, basis) derived from the income account, with the income streams it came from. Read only."""
    from ..plan import cashflow_match
    s = await _gate_roles(request, who)
    today, txs, accounts = await _facts(request, who)
    st = await runtime.store(request, "roles", registry.FACTORIES["roles"])
    roles, sched = await st.roles(who.user), await st.schedules(who.user)
    pick = next((x.stream_id for x in sched if x.is_primary), "")
    income = [r.account_id for r in roles if r.role == "income"]
    res = await cashflow_match.pay_period(txs, list(accounts.values()), today, holidays=flags.holidays(), mode=s.period_mode, day=s.period_day,
                                          primary=pick, income=income)
    p = res["period"]
    return {"capability": "cashflow", "as_of": today.isoformat(), "engine": res["engine"], "period": {**p, "confidence": p["confidence"]},
            "streams": [_stream_view(x) for x in res["streams"]], "income_accounts": income, "estimate": False,
            "basis": "Derived from the credits of your income accounts (transfers between your own accounts, refunds and pending movements left out)."}


@router.get("/cashflow/roles", dependencies=[Depends(_on)])
async def roles(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The roles the person confirmed and, for the other accounts, what ERI suggests with its reasons. A suggestion is never applied."""
    from ..plan import cashflow_match
    s = await _gate_roles(request, who)
    today, txs, accounts = await _facts(request, who)
    st = await runtime.store(request, "roles", registry.FACTORIES["roles"])
    mine = {r.account_id: r for r in await st.roles(who.user)}
    pick = next((x.stream_id for x in await st.schedules(who.user) if x.is_primary), "")
    income = [a for a, r in mine.items() if r.role == "income"]
    per = await cashflow_match.pay_period(txs, list(accounts.values()), today, holidays=flags.holidays(), mode="auto", primary=pick, income=income)
    sug = await cashflow_match.account_roles(txs, list(accounts.values()), per["streams"], today,
                                             flagged=[a for a, r in mine.items() if r.role == "side_activity"])
    name = lambda a: accounts[a].name if a in accounts else ""   # noqa: E731
    return {"capability": "cashflow", "as_of": today.isoformat(), "engine": sug["engine"],
            "roles": [{"account": a, "name": name(a), "role": r.role, "origin": r.origin} for a, r in sorted(mine.items()) if a in accounts],
            "suggestions": [{"account": x["account"], "name": name(x["account"]), "role": x["role"], "confidence": x["confidence"], "reasons": x["reasons"]}
                            for x in sug["suggestions"] if x["account"] in accounts and x["account"] not in mine],
            "unassigned": sorted(a for a in accounts if a not in mine and not accounts[a].is_card and a not in {x["account"] for x in sug["suggestions"]}),
            "note": "Nothing is applied until you confirm a role (finance_plan_write: role_set)."}


# ── CF2: the annual and irregular recurring costs (docs/dev/eri-finance-cashflow.md 5) ─────────────────────────────────────

async def _gate_reserves(request: Request, who: Caller):
    """404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_RESERVES` and the person's own cash-flow switch are on."""
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not (s.cashflow_enabled and flags.cashflow_part("RESERVES")):
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return s


async def _recurring_facts(request: Request, who: Caller):
    from datetime import timedelta
    from ..plan import cashflow_recurring as CR
    from ..plan.types import to_plan_txs
    A = R._A()
    today = A.oggi()
    rows, _stats, _c = await A._load_txs(request, who, today - timedelta(days=CR.HISTORY_DAYS), today)
    return today, to_plan_txs(rows)


@router.get("/cashflow/recurring", dependencies=[Depends(_on)])
async def recurring(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The review queue: annual and irregular candidates with their range, season, drift and reasons, and the regularity profiles. Read only: a
    candidate is never counted and never creates a reserve; accepting is the approved op `recurring_set`."""
    from ..plan import cashflow_recurring as CR
    await _gate_reserves(request, who)
    today, txs = await _recurring_facts(request, who)
    store = await runtime.store(request, "subs", registry.FACTORIES["subs"])
    return {"capability": "cashflow", **await CR.queue(store, who.user, txs, today)}
