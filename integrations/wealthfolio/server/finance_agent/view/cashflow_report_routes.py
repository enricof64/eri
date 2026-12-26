# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer, slice CF9 (docs/dev/eri-finance-cashflow.md 17, 18): the monthly report and the «best month». ONE hidden read route, `GET /cashflow/report`, behind
`FINANCE_PLAN_CASHFLOW_PLAN` (the part of the month view: spendable, Allocation, report). It reads the person's own movements after the own-transfer pairing, their active
recurring items and their envelopes; it writes nothing. The aggregation is `plan/cashflow_report.py`, the same function the agent will call."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..identity import Caller
from ..cashflow import fold
from ..native.store import StoreError
from ..plan import income_review as IR
from ..plan import cashflow_report as REP, cashflow_spendable_read as CSR, flags, registry, runtime
from ..plan import ops_cashflow, ops_plan, store_subs  # noqa: F401  register the stores
from . import cashflow_routes as CF, routes as R

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    await R._on(request)


def _first_of(today: date, months: int) -> date:
    idx = today.year * 12 + today.month - 1 - (months - 1)
    return date(idx // 12, idx % 12 + 1, 1)


async def report_for(request: Request, who: Caller, s, months: int) -> Dict[str, Any]:
    from ..books import attribution
    from ..plan import loaders
    from ..plan.merchants import normalise
    from ..plan.types import to_plan_txs
    from . import plan_env_routes as PE
    A = R._A()
    today = A.oggi()
    rows, _stats, _c = await A._load_txs(request, who, _first_of(today, months), today, force_pairs=True)
    txs = await attribution.apply_for(request, who.user, to_plan_txs(rows, PE.native_currency()), "plan")
    accounts = await loaders.accounts_of(request, who.user)
    st = await runtime.store(request, "roles", registry.FACTORIES["roles"])
    roles = [(r.account_id, r.role, r.activity_id) for r in await st.roles(who.user) if r.account_id in accounts] if flags.cashflow_part("ROLES") else []
    pools = CSR.pools_of(accounts, roles)
    items = await (await runtime.store(request, "subs", registry.FACTORIES["subs"])).items(who.user)
    envs = []
    if flags.feature("ENVELOPES"):
        defs, _ov = await PE._envs(request, who)
        envs = [{"id": d.id, "name": d.name, "categories": list(d.category_ids)} for d in defs if not d.archived]
    set_aside = None
    if flags.cashflow_part("RESERVES"):
        try:
            from ..plan import cashflow_reserves as CRes
            _t, rtxs, pay, setting = await CF._reserve_facts(request, who)
            got = await CRes.read(await runtime.store(request, "subs", registry.FACTORIES["subs"]), await runtime.store(request, "reserve", registry.FACTORIES["reserve"]), who.user,
                                  rtxs, today, pay, holidays=flags.holidays(), min_runway=setting.min_runway_periods, cap_bp=setting.irregular_cap_bp)
            set_aside = int(round(sum(r["per_month"] for r in got["reserves"]) * 100)) + int(round(got["totals"]["irregular_per_month"] * 100))
        except Exception:  # noqa: BLE001 - the report never breaks because of the reserves
            set_aside = None
    marks: Dict[str, str] = {}
    try:                                                    # a store that is down leaves every large credit in review: the safe side
        marks = await (await runtime.store(request, "credit_mark", registry.FACTORIES["credit_mark"])).marks(who.user)
    except StoreError:
        marks = {}
    try:
        schedules = await (await runtime.store(request, "roles", registry.FACTORIES["roles"])).schedules(who.user) if flags.cashflow_part("ROLES") else []
    except StoreError:
        schedules = []
    review = IR.as_config(IR.threshold_cents(), marks, [s.stream_id for s in schedules])
    params = {"today": today.isoformat(), "months": months, "personal": sorted(a for a, p in pools.items() if p["pool"] == "personal"),
              "fixed": [{"key": i.key, "account": i.account} for i in items if i.state == "active" and i.direction == "out" and i.key], "envelopes": envs, "set_aside_cents": set_aside,
              "history_from": min(t.day for t in txs).isoformat() if txs else None,
              "rows": [{"day": t.day.isoformat(), "cents": t.cents, "account": t.account, "key": normalise(t.desc or t.merchant).key, "category": t.category, "tipo": t.tipo,
                        "pending": t.pending, "id": t.id, "hint": IR.hint(fold(t.desc)) if t.cents > 0 else ""} for t in txs],
              "review": review}
    return REP.report(params)


@router.get("/cashflow/report", dependencies=[Depends(_on)])
async def report(request: Request, months: int = Query(12, ge=1, le=REP.MAX_MONTHS), who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """Month by month (the last `months`, the last of them the current one): what came in, the recurring bills, the other spending, what was kept, the share of income that went to
    recurring costs, where the money went by envelope; the best month (the highest `kept` among the full months, ties to the latest) and the trend. Transfers between your own
    accounts are neither income nor spending. The set-aside of your reserves is its own line (a plan, current month only) and is not in `kept`. Whole cents, read only."""
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not (s.cashflow_enabled and flags.cashflow_part("PLAN")):
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return {"capability": "cashflow", "unit": "cents", "estimate": False, **await report_for(request, who, s, months),
            "basis": "Your own movements on your personal-pool accounts, after the pairing of transfers between your own accounts. «Bills» are the payments of your active recurring items; "
                     "«kept» is in minus bills minus spending. A large credit (default 5,000 in the account currency) that matches no confirmed income schedule waits in `review` and is not counted "
                     "as income until you mark it; loans paid out and the proceeds of a sale are never income, and a refund nets against spending. The current month is not finished, so it never wins."}
