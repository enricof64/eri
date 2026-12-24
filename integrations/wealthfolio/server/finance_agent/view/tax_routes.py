# SPDX-License-Identifier: MPL-2.0
"""ERI Fiscale (docs/dev/eri-finance-cashflow.md 27, flag `FINANCE_PLAN_CASHFLOW_TAX`): the hidden read route `/cashflow/tax` and the approved writes.

It answers 404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_TAX` and the caller's own plan and cash-flow switches are on (the gate of every
cash-flow route), and it is not in the OpenAPI document. Read only and informational: an ESTIMATE, not tax advice, from the Rust engine (never from Python: with no engine
the state is `unavailable`). Writes go through `prepare` and `write`: a card may only PROPOSE an item; confirming, overrides and everything else are the person's own
screen (403 to a card). Nothing is filed anywhere. A log line never carries a person, an amount or a kind."""
from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..identity import Caller
from ..native.store import StoreError
from ..plan import flags, runtime
from ..plan.opsbase import Ctx, OpError, StaleRequest
from ..tax import model as M, ops as O, proposals, service, store as _tax_store  # noqa: F401  (the import registers the `tax` store)
from . import routes as R

log = logging.getLogger("finance-agent.tax")
router = APIRouter(prefix="/app/view/v1", include_in_schema=False)


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    await R._on(request)


async def _gate_tax(request: Request, who: Caller):
    """404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_TAX` and the person's own cash-flow switch are on."""
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not (s.cashflow_enabled and flags.cashflow_part("TAX")):
        raise HTTPException(404, "the tax module is not turned on for this person")
    return s


async def _store(request: Request):
    from ..plan import registry
    return await runtime.store(request, "tax", registry.FACTORIES["tax"])


@router.get("/cashflow/tax", dependencies=[Depends(_on)])
async def tax(request: Request, year: int = Query(0, ge=0, le=2100), who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The estimate of the income year (default: the current one) for the caller only: liability and balance with a low-expected-high range, the reserve to set aside, the tax
    advanced against the tax due (informational), the declared items with their state, and which numbers are the person's own (custom, unverified). An estimate, not tax advice."""
    await _gate_tax(request, who)
    today = R._A().oggi()
    y = year or today.year
    if y < 2000:
        raise HTTPException(422, "tax_year is between 2000 and 2100")
    try:
        got = await service.read(await _store(request), who.user, y, today)
    except StoreError:
        raise HTTPException(503, "the tax store is not available") from None
    return {"capability": "cashflow", **got}


class CandidatesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tax_year: int = Field(ge=2000, le=2100)
    tags: list = Field(min_length=1, max_length=12)
    amount_cents: int = Field(ge=1, le=10 ** 13)
    paid_on: str = Field(default="", max_length=10)
    evidence_ref: str = Field(default="", max_length=64)
    source_ref: str = Field(default="", max_length=64)


@router.post("/cashflow/tax/candidates", dependencies=[Depends(_on)])
async def tax_candidates(body: CandidatesIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """«This expense may be deductible»: the candidates of the person's country catalogue for an expense (tags, amount, date), each with the rule citation and its date, the
    conditions, the evidence needed and the effect on the estimate. Read only (it is a POST only to carry the expense): nothing is added, counted or filed. An agent card
    proposes with `tax_item_propose`; the person confirms on their own screen."""
    await _gate_tax(request, who)
    today = R._A().oggi()
    try:
        req = proposals.clean({k: v for k, v in body.model_dump().items() if v not in ("", None)})
        got = await proposals.candidates(await _store(request), who.user, req, today)
    except M.TaxError as e:
        raise HTTPException(422, str(e)[:200]) from None
    except StoreError:
        raise HTTPException(503, "the tax store is not available") from None
    return {"capability": "cashflow", **got}


class OpIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(max_length=40)
    args: Dict[str, Any] = Field(default_factory=dict)
    via: str = Field(default="screen", pattern="^(screen|card)$")


def _op(body: OpIn):
    op = O.TAX_OPS.get(body.operation)
    if op is None:
        raise HTTPException(422, "unknown operation")
    if body.via == "card" and op.name not in O.AGENT_OPS:
        raise HTTPException(403, "finance.tax_screen_only")           # an agent proposes; only a person confirms, adds, overrides or removes
    return op


async def _ctx(request: Request, who: Caller, via: str) -> Ctx:
    ctx = Ctx({"tax": await _store(request)}, request=request, actor="agent_card" if via == "card" else "person")
    t = R._A().oggi()
    ctx.today = lambda: t                                               # type: ignore[attr-defined]
    return ctx


def _err(e: Exception) -> HTTPException:
    if isinstance(e, StaleRequest):
        return HTTPException(409, "the data changed since the request: " + str(e)[:160])
    if isinstance(e, StoreError):
        return HTTPException(503, "the tax store is not available")
    return HTTPException(422, str(e)[:200])


@router.post("/cashflow/tax/prepare", dependencies=[Depends(_on)])
async def tax_prepare(body: OpIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    op = _op(body)
    await _gate_tax(request, who)
    ctx = await _ctx(request, who, body.via)
    try:
        clean = op.validate({k: v for k, v in body.args.items() if k != "rev"})
        prep = await op.prepare(ctx, who.user, clean)
    except (OpError, StaleRequest, StoreError) as e:
        raise _err(e) from None
    return {"operation": op.name, "args": clean, "rev": prep.rev, "preview": prep.preview, "card": O.CARD_TEXT[op.name]}


@router.post("/cashflow/tax/write", dependencies=[Depends(_on)])
async def tax_write(body: OpIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    op = _op(body)
    await _gate_tax(request, who)
    ctx = await _ctx(request, who, body.via)
    try:
        clean = op.validate({k: v for k, v in body.args.items() if k != "rev"})
        if body.args.get("rev"):
            clean["rev"] = body.args["rev"]
        done = await op.execute(ctx, who.user, clean)
    except (OpError, StaleRequest, StoreError) as e:
        raise _err(e) from None
    log.info("tax: %s done", op.name)                                  # never a person, an id, a kind or an amount in a log line
    return {"ok": True, "message": done}
