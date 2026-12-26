# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer, slice CF13 (docs/dev/eri-finance-cashflow.md Appendix A): the goal ETA and the debt payoff what-ifs. Two hidden READ routes behind
`FINANCE_PLAN_CASHFLOW_APPENDIX`, `GET /cashflow/goals/{goal}/whatif` and `GET /cashflow/debts/whatif` (the shapes of 18); they write nothing and change no number of the spendable
amount. Saving the debt plan is the approved write `debt_plan_set` (the generic `plan/prepare` and `plan/write`, which need the same part). The arithmetic is the Python
reference of the `cf_goal_eta` and `cf_debt_payoff` engine ops (both deterministic and integer, held to the Rust ops by the shared golden file), so the routes answer
without the engine."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request

from ..identity import Caller
from ..plan import flags, registry, runtime
from ..plan import ops_cashflow, ops_goals, store_goal, store_subs  # noqa: F401  register the ops and the stores
from . import cashflow_routes as CF, routes as R

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
MAX_EXTRAS = 20


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    await R._on(request)


async def _gate(request: Request, who: Caller):
    """404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_APPENDIX` and the person's own cash-flow switch are on."""
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not (s.cashflow_enabled and flags.cashflow_part("APPENDIX")):
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return s


def _extras(raw: Optional[str]) -> List[int]:
    if not raw:
        return []
    try:
        out = [int(x) for x in raw.split(",") if x.strip() != ""]
    except ValueError:
        raise HTTPException(422, "extra is a list of whole numbers of cents, separated by commas") from None
    if len(out) > MAX_EXTRAS or any(x < 0 for x in out):
        raise HTTPException(422, f"extra is at most {MAX_EXTRAS} amounts of cents, none negative")
    return out


@router.get("/cashflow/goals/{goal}/whatif", dependencies=[Depends(_on)])
async def goal_eta(request: Request, goal: str = Path(..., min_length=1, max_length=64), target_cents: int = Query(..., ge=1), current_cents: int = Query(0, ge=0),
                   contribution_cents: Optional[int] = Query(None, ge=0), kind: Optional[str] = Query(None, pattern="^(per_payday|per_month)$"),
                   extra: Optional[str] = Query(None, max_length=400), annual_rate_bp: int = Query(0, ge=0, le=10000), target_date: Optional[date] = Query(None),
                   months: int = Query(36, ge=1, le=120), who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """When the goal `goal` is reached (A.1): from today's `current_cents` toward `target_cents`, with the standing contribution of the goal (or `contribution_cents`) landing
    on the paydays of your confirmed income schedule for the next `months` months, optionally growing at `annual_rate_bp` (a nominal yearly rate in basis points, daily
    compounding), and for each amount in `extra` (cents per payday, comma separated) the date it would be reached, the days saved and what each payday would have to be to
    reach `target_date` (the goal's own date when it has one). Money in whole cents; an estimate; read only."""
    from ..plan import cashflow_appendix as AP, cashflow_appendix_read as AR
    await _gate(request, who)
    today, _txs, pay, _setting = await CF._reserve_facts(request, who)
    goals = await runtime.store(request, "goalsrc", registry.FACTORIES["goalsrc"])
    g = await goals.goal(who.user, goal)
    if g is None:
        raise HTTPException(404, "that goal is not one of yours")
    st = await runtime.store(request, "roles", registry.FACTORIES["roles"])
    k = kind or (g.kind if g is not None else "per_month")
    contrib = contribution_cents if contribution_cents is not None else (g.contribution_cents if g is not None else 0)
    td = target_date or (g.target_date if g is not None else None)
    end = date.fromisoformat(pay["period"]["end"]) if pay.get("period") else None
    params, notes = AR.goal_params(today=today, target_cents=target_cents, current_cents=current_cents, contribution_cents=contrib, kind=k, extras=_extras(extra),
                                   annual_rate_bp=annual_rate_bp, target_date=td, schedules=await st.schedules(who.user), streams=pay.get("streams", ()), months=months,
                                   fallback_end=end, holidays=flags.holidays())
    try:
        res = AP.goal_eta(params)
    except ValueError as e:
        raise HTTPException(422, str(e)[:200]) from None
    return {"capability": "cashflow", "unit": "cents", **res, "kind": k, "goal": goal, "notes": notes,
            "basis": "A projection with the paydays of your income schedule and the rate you gave, not a promise. ERI moves no money."}


@router.get("/cashflow/debts/whatif", dependencies=[Depends(_on)])
async def debt_payoff(request: Request, strategy: Optional[str] = Query(None, pattern="^(snowball|avalanche|custom)$"), extra_cents: Optional[int] = Query(None, ge=0),
                      roll: Optional[bool] = Query(None), order: Optional[str] = Query(None, max_length=1600), max_months: Optional[int] = Query(None, ge=1, le=1200),
                      who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """When your debts are paid off (A.2): the debts you entered or that have a loan record, with a balance, a rate and a minimum; `strategy` (snowball: smallest balance
    first; avalanche: highest rate first; custom: `order`, debt ids separated by commas), `extra_cents` more per month, `roll` the freed minimums onto the next debt. What
    you do not give comes from your saved plan (`debt_plan_set`). The payoff month and interest of each debt, the order of closing, the months and interest saved against
    paying the minimums only, and the schedule by month. An estimate; read only."""
    from ..plan import cashflow_appendix as AP, cashflow_appendix_read as AR
    await _gate(request, who)
    today, _txs, _pay, _setting = await CF._reserve_facts(request, who)
    goals = await runtime.store(request, "goalsrc", registry.FACTORIES["goalsrc"])
    plan = await goals.debt_plan(who.user)
    q = {"strategy": strategy, "extra_cents": extra_cents, "roll": roll, "order": [o for o in (order or "").split(",") if o], "max_months": max_months}
    params, skipped, notes = AR.debt_params(await goals.debts(who.user), plan, q, today)
    if not params["debts"]:
        return {"capability": "cashflow", "unit": "cents", "estimate": True, "debts": [], "skipped": skipped, "notes": notes, "saved_plan": AR.saved(plan)}
    try:
        res = AP.debt_payoff(params)
    except ValueError as e:
        raise HTTPException(422, str(e)[:200]) from None
    return {"capability": "cashflow", "unit": "cents", **AR.present_debt(res, skipped, notes, plan)}
