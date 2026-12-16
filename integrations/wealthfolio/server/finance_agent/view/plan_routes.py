# SPDX-License-Identifier: MPL-2.0
"""ERI Finance plan layer routes (SPEC 943.10): the transfers list and the approved-write family `native/plan/{prepare,write}`.

HIDDEN from the OpenAPI document (none is an agent tool; the agent's reads are the visible `native_*` operations of the slices and its
writes are cards in brain-assist). Every route acts ONLY for the caller (signed identity), answers 404 unless the master flag, the
slice flag and the caller's own switch are on. `prepare` validates and returns the current revision plus a safe preview; `write`
executes frozen arguments and refuses (409) when the revision moved (SPEC 943.11). A screen's direct edit calls `write` with the
current `rev`; with `require_cards` on in the person's settings only a card (brain-assist) may write."""
from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..identity import Caller
from ..native.store import StoreError
from ..plan import loaders, read_transfers, registry, runtime, transfer_service as S
from ..plan import ops_plan, ops_rules, ops_transfers  # noqa: F401  register the ops and their stores
from ..plan.opsbase import Ctx, OpError, StaleRequest
from . import routes as R

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
log = logging.getLogger("finance-agent.view.plan")


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    await R._on(request)


@router.get("/transfers", dependencies=[Depends(_on)])
async def transfers(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    setting = await runtime.gate(request, who.user, "TRANSFERS")
    A = R._A()
    t = A.oggi()
    from datetime import timedelta
    rows, _stats, _c = await A._load_txs(request, who, t - timedelta(days=S.T.Params().horizon_days + 30), t)
    store = await loaders.link_store(request)
    accts = await loaders.accounts_of(request, who.user)
    return await read_transfers.transfers_view(who.user, rows, accts, store, setting, t, S.params_from_env())


class OpIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(max_length=40)
    args: Dict[str, Any] = Field(default_factory=dict)
    via: str = Field(default="screen", pattern="^(screen|card)$")


FEATURE_OF = {"transfer": "TRANSFERS", "limit": "ENVELOPES", "rollover": "ENVELOPES", "plan": "ENVELOPES", "rule": "RULES",
              "category": "RULES", "merchant": "SUBSCRIPTIONS", "subscription": "SUBSCRIPTIONS"}


def _op(body: OpIn):
    op = registry.OPS.get(body.operation)
    if op is None:
        raise HTTPException(422, "unknown operation")
    return op, ("MASTER" if body.operation == "plan_setting_set" else FEATURE_OF.get(body.operation.split("_", 1)[0], "ENVELOPES"))


async def _gate(request: Request, person: str, feature: str):
    """`MASTER`: only the master flag (the person's switch itself is written by plan_setting_set, so it cannot require itself)."""
    if feature == "MASTER":
        from ..plan import flags
        if not flags.master():
            raise HTTPException(404, "the plan is not enabled on this server (FINANCE_PLAN_ENABLED)")
        return await runtime.person_setting(request, person)
    return await runtime.gate(request, person, feature)


def _split_rev(args: Dict[str, Any]):
    a = dict(args)
    return a, a.pop("rev", None)


@router.post("/native/plan/prepare", dependencies=[Depends(_on)])
async def plan_prepare(body: OpIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    op, feature = _op(body)
    await _gate(request, who.user, feature)
    ctx = Ctx(request=request, actor="agent_card" if body.via == "card" else "person")
    try:
        args, _ = _split_rev(body.args)
        clean = op.validate(args)
        prep = await op.prepare(ctx, who.user, clean)
    except OpError as e:
        raise HTTPException(422, str(e)[:200])
    except StaleRequest as e:
        raise HTTPException(409, str(e)[:200])
    return {"operation": op.name, "args": clean, "rev": prep.rev, "preview": prep.preview}


@router.post("/native/plan/write", dependencies=[Depends(_on)])
async def plan_write(body: OpIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    op, feature = _op(body)
    setting = await _gate(request, who.user, feature)
    if body.via == "screen" and setting.require_cards:
        raise HTTPException(403, "this person requires a phone approval for every plan change")
    ctx = Ctx(request=request, actor="agent_card" if body.via == "card" else "person")
    try:
        args, rev = _split_rev(body.args)
        clean = op.validate(args)
        if rev:
            clean["rev"] = rev
        done = await op.execute(ctx, who.user, clean)
        await (await runtime.settings_store(request)).audit("agent_card" if body.via == "card" else "person", who.user, f"{op.name}")
    except OpError as e:
        raise HTTPException(422, str(e)[:200])
    except StaleRequest as e:
        raise HTTPException(409, "the data changed since the request: " + str(e)[:160])
    return {"ok": True, "message": done}


class SettingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = None            # type: ignore[assignment]
    lookup_allowed: bool = None     # type: ignore[assignment]
    require_cards: bool = None      # type: ignore[assignment]
    transfers_auto: bool = None     # type: ignore[assignment]


@router.get("/native/plan/setting", dependencies=[Depends(_on)])
async def plan_setting_get(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    from dataclasses import asdict
    from ..plan import flags
    if not flags.master():
        raise HTTPException(404, "the plan is not enabled on this server (FINANCE_PLAN_ENABLED)")
    out = asdict(await runtime.person_setting(request, who.user))
    out.pop("person", None)
    return {"available": True, "features": {f.lower(): flags.feature(f) for f in flags.FEATURES}, **out}


@router.put("/native/plan/setting", dependencies=[Depends(_on)])
async def plan_setting_put(body: SettingIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The person's OWN switches, from their own Finance setup screen (never an agent write: the agent only proposes `transfers_auto`
    through the card op `transfer_auto_set`). Audited; turning the plan off hides everything again and deletes nothing."""
    from dataclasses import asdict
    from ..plan import flags
    if not flags.master():
        raise HTTPException(404, "the plan is not enabled on this server (FINANCE_PLAN_ENABLED)")
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    st = await runtime.settings_store(request)
    try:
        new = await st.put(who.user, patch)
        await st.audit("person", who.user, "setting:" + ",".join(sorted(patch)))
    except ValueError as e:
        raise HTTPException(422, str(e)[:160])
    out = asdict(new)
    out.pop("person", None)
    return out
