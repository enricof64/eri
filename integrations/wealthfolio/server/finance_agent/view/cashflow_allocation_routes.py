# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer, slice CF8 (docs/dev/eri-finance-cashflow.md 12, 18): the Allocation («Ripartizione») of the spendable month. ONE hidden read route, `GET /cashflow/allocation`,
behind `FINANCE_PLAN_CASHFLOW_PLAN` (and the envelopes feature, whose month targets it reads): the pool is the spendable month of CF5, the targets are the flexible envelopes' own
month targets, the remainder is live and never forced to zero, and a banner with two choices appears when the targets add up to more than the pool. The writes are the approved ops
`allocation_set` and `allocation_reduce` (through `native/plan/prepare` and `native/plan/write`). Nothing is changed by a read."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..identity import Caller
from ..plan import cashflow_allocation_read as AR, flags, runtime
from ..plan import ops_allocation, ops_plan  # noqa: F401  register the ops and the `env` store
from . import cashflow_routes as CF, plan_env_routes as PE, routes as R

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
_MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    await R._on(request)


@router.get("/cashflow/allocation", dependencies=[Depends(_on)])
async def allocation(request: Request, month: str = Query("", pattern=f"^({_MONTH[1:-1]})?$"), who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The Allocation of the month: the spendable month (the pool of `/cashflow/spendable`), the flexible envelopes with their target, spent and available, the live remainder
    (a positive one is «unassigned» and may stay), the suggested split (the median of the last three full months, scaled down to the pool, never applied by itself) and, when
    the targets exceed the pool, the banner with its two choices and the proportional reduction as a preview. Only the current month has a pool. An estimate, read only."""
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not (s.cashflow_enabled and flags.cashflow_part("PLAN") and flags.feature("ENVELOPES")):
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    A = R._A()
    today = A.oggi()
    m = month or today.strftime("%Y-%m")
    current = m == today.strftime("%Y-%m")
    defs, ov = await PE._envs(request, who)
    txs = await PE._txs(request, who, m)
    rows = AR.flexible_rows(defs, ov, txs, m, today)
    pool = None
    if current:
        try:
            got = (await CF.spendable_for(request, who, s)).get("month")
            pool = int(got["spendable_month_cents"]) if got else None
        except Exception:  # noqa: BLE001 - a failed computation leaves the targets visible and compares nothing
            pool = None
    return {"capability": "cashflow", "unit": "cents", "estimate": True, **AR.view(rows, m, pool, current),
            "basis": "The pool is your spendable month: reserves, fixed bills, goals and debts are already taken out of it, so they are not envelopes you can take from. "
                     "The targets are your envelopes' own targets for the month: this is the one place that edits them for a month. Nothing changes without your approval."}
