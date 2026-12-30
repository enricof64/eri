# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer, slice CF6 (docs/dev/eri-finance-cashflow.md 7, 9, 3.5, 10.9): the projected cash with bands, the lowest day and the calendar. ONE hidden read route,
`GET /cashflow/forecast`, behind `FINANCE_PLAN_CASHFLOW_FORECAST`; it writes nothing (the scheduled flows come from what the person already set: their occurrences, income
schedules, goal contributions, debt minimums and standing own transfers)."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..identity import Caller
from ..plan import flags, registry, runtime
from ..plan import ops_cashflow, store_goal, store_subs  # noqa: F401  register the stores
from . import cashflow_routes as CF, routes as R

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
PATHS = 2000


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    await R._on(request)


async def _gate(request: Request, who: Caller):
    """404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_FORECAST` and the person's own cash-flow switch are on."""
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not (s.cashflow_enabled and flags.cashflow_part("FORECAST")):
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return s


async def _income_model(request: Request, who: Caller, today, days: int, env, transport):
    """CF16, behind `FINANCE_PLAN_CASHFLOW_INCOME` (off): the confirmed income versions and the tax reserve for the forecast. Any failure means the forecast stays on the
    transactions: it is logged by kind only, never with a value."""
    import logging
    from ..plan import cashflow_income, store_income  # noqa: F401  (the import registers the `income` store)
    from ..tax import store as _tax_store  # noqa: F401  (registers the `tax` store)
    try:
        return await cashflow_income.model_for_forecast(await runtime.store(request, "income", registry.FACTORIES["income"]), await runtime.store(request, "tax", registry.FACTORIES["tax"]),
                                                        who.user, today, days, env=env, transport=transport)
    except Exception as e:  # noqa: BLE001 - the forecast must not fail because the income model does
        logging.getLogger("finance-agent.plan.cashflow").warning("the income model is not available (%s)", type(e).__name__)
        return None


async def forecast_for(request: Request, who: Caller, s, days: int, env=None, transport=None) -> Dict[str, Any]:
    from datetime import timedelta
    from ..books import attribution
    from . import recurring_shares
    from ..plan import cashflow_engine, cashflow_forecast_read as FR, cashflow_pairs, cashflow_spendable_read as CSR, loaders, read_afford
    from . import plan_env_routes as PE
    today, txs, pay, setting = await CF._reserve_facts(request, who)
    accounts = await loaders.accounts_of(request, who.user)
    _accts, bal, last = await PE._accounts(request, who)
    bal = await attribution.scale_balances(request, who.user, bal, today)
    st = await runtime.store(request, "roles", registry.FACTORIES["roles"])
    roles = [(r.account_id, r.role, r.activity_id) for r in await st.roles(who.user) if r.account_id in accounts] if flags.cashflow_part("ROLES") else []
    A = R._A()
    raw, _stats, _c = await A._load_txs(request, who, today - timedelta(days=CSR.FLOW_BACK_DAYS), today, pairs=False)
    links = await loaders.link_store(request)
    found = await cashflow_pairs.propose(links, st, who.user, raw, accounts, today)
    pairs = list(found.get("pairs", ()))
    pairs += [{"out_account": l.out_account, "in_account": l.in_account, "amount_cents": l.amount_cents, "out_day": l.out_day.isoformat()}
              for l in await links.links(who.user, ("confirmed",)) if "cashflow_pair" in l.reason and l.out_day]
    buffer = int(round(setting.buffer_value * 100)) if setting.buffer_mode == "amount" else int(round(setting.buffer_value * read_afford.essential_month(txs, today)))
    income_model = await _income_model(request, who, today, days, env, transport) if flags.cashflow_part("INCOME") else None
    built = await FR.assemble(person=who.user, today=today, days=days, paths=PATHS, pay=pay, txs=txs, accounts=accounts, balances=bal, last_booked=last, roles=roles,
                              schedules=await st.schedules(who.user), items_store=await runtime.store(request, "subs", registry.FACTORIES["subs"]),
                              occ_store=await runtime.store(request, "occ", registry.FACTORIES["occ"]), reserve_store=await runtime.store(request, "reserve", registry.FACTORIES["reserve"]),
                              goal_store=await runtime.store(request, "goalsrc", registry.FACTORIES["goalsrc"]), pairs=pairs, buffer_cents=buffer, auto=bool(s.transfers_auto),
                              holidays=flags.holidays(), stale_days=flags.stale_days(), split_personal=bool(s.split_personal), attr=await attribution.household_attr(request, who.user), env=env, transport=transport, income_model=income_model,
                              sweep_months=flags.sweep_months() if flags.cashflow_part("SWEEP") else 0,
                              shares=await recurring_shares.load(request, who.user, today))       # the quota of the recurring rows (SPEC 1010.1)
    try:
        res = await cashflow_engine.forecast(built["params"], env=env, transport=transport)
    except ValueError as e:
        raise HTTPException(422, str(e)[:200]) from None
    return FR.present(res, built, buffer, today)


@router.get("/cashflow/forecast", dependencies=[Depends(_on)])
async def forecast(request: Request, days: Optional[int] = Query(None, ge=7, le=120), who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The projected cash of each of your pools for `days` days (7 to 120; without it, your own horizon setting, 90 by default): `low`, `expected` and `high` are the 10th, 50th and 90th percentile of the simulated worlds
    (the three are equal when only the deterministic line is available: `bands: false`), the lowest day with its words, the first day under your buffer, what is earmarked
    (a reserve is a reminder, not an outflow) and the calendar of the same items by week. An estimate, read only; money is whole cents."""
    s = await _gate(request, who)
    if days is None:                                                  # CF5b: the person's own horizon (CF0 column, default 90) when the caller gives none
        days = max(7, min(120, int(s.forecast_horizon_days)))
    return {"capability": "cashflow", "unit": "cents", **await forecast_for(request, who, s, days),
            "basis": "Built from your bills, income, goal contributions, debt minimums and standing transfers between your own accounts, plus your usual variable spending of the "
                     "last 12 months. It is a projection with its assumptions, not a promise."}
