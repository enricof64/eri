# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer, slice CF0 (docs/dev/eri-finance-cashflow.md): ONE hidden route, the status of the layer.

It answers 404 unless the master flag, `FINANCE_PLAN_CASHFLOW` and the caller's own plan switch are on (the same gate as every plan route), and
then reports which parts are on. Nothing is computed here and nothing is written: the later slices add their routes behind the same gate."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request

from ..identity import Caller
from ..plan import flags, runtime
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
