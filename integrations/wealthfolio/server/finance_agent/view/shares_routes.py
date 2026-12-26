# SPDX-License-Identifier: MPL-2.0
"""ERI Finance shared ownership: the reads and the approved writes (docs/dev/eri-finance-shared-ownership.md).

Everything answers 404 `finance.shares_disabled` unless FINANCE_SHARES_ENABLED is on; with the flag off the status body, the routes and the OpenAPI document are what they
were. A person reaches an item only as a party of it: a stranger, a declined proposal and a missing item are the SAME 404 (never a 403). What a party reads is decided in
`shares/project.py`. The writes are the ops of `shares/ops.py`: `POST /shared/prepare` then `POST /shared/write` (a card or the person's own screen). Nothing here logs a name,
a label, a percentage or an amount."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..identity import Caller
from ..native import wiring as native
from ..native.store import StoreError, dsn_from_env
from ..plan.opsbase import Ctx, OpError, StaleRequest
from ..shares import calc, enabled as flag_enabled, machine, ops as O, project as P
from ..shares.model import FORBIDDEN, NOT_FOUND, ShareError
from ..shares.store import MemoryShares, PgShares, ShareStore
from . import routes as R

log = logging.getLogger("finance-agent.view.shares")
router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
NOT_ENABLED = "finance.shares_disabled"


def enabled() -> bool:
    return flag_enabled()


def capabilities() -> Dict[str, bool]:
    """Merged into `/status`: ABSENT (not false) while the flag is off, so the flag-off body is byte-identical."""
    return {"shared_ownership": True} if enabled() else {}


async def _on() -> None:
    if not enabled():
        raise HTTPException(404, NOT_ENABLED)


async def store_of(request: Request) -> ShareStore:
    """`app.state.shares_store` (tests), else Postgres from the native DSN, its schema ensured once per process."""
    st = request.app.state
    s = getattr(st, "shares_store", None)
    if s is None:
        dsn = dsn_from_env()
        if not dsn:
            raise HTTPException(503, "the shares store is not available: FINANCE_NATIVE_PG_DSN is not set")
        s = PgShares(dsn)
        st.shares_store = s
    if not getattr(st, "shares_store_ready", False):
        try:
            await s.ensure_schema()
        except StoreError as e:
            raise HTTPException(503, f"the shares store is not available ({str(e)[:80]})") from None
        st.shares_store_ready = True
    return s


def _today() -> date:
    return R._A().oggi()


def _err(e: Exception) -> HTTPException:
    if isinstance(e, StaleRequest):
        return HTTPException(409, "the data changed since the request: " + str(e)[:160])
    if isinstance(e, StoreError):
        return HTTPException(503, "the shares store is not available")
    msg = str(e)[:80]
    return HTTPException(404 if msg == NOT_FOUND else 403 if msg == FORBIDDEN else 422, msg)


def _meta(today: date) -> Dict[str, Any]:
    return {"provider": "eri", "as_of": today.isoformat(), "assumptions": [
        "only your own share counts in your totals; the other holders' shares are never added",
        "an external holder is asserted by the owner and flagged third_party: that person never agreed"]}


@router.get("/shared", dependencies=[Depends(R._on), Depends(_on)])
async def shared_list(request: Request, who: Caller = Depends(R._caller)) -> Dict[str, Any]:
    t = _today()
    try:
        bundles = await (await store_of(request)).bundles(who.user)
    except (StoreError, ShareError) as e:
        raise _err(e) from None
    items = [x for x in (P.project(b, who.user, t) for b in bundles) if x is not None]
    return {"meta": _meta(t), "items": items, "summary": P.summary(who.user, [b for b in bundles if P.access(b, who.user, t) in ("author", "own", "full")], t)}


@router.get("/shared/summary", dependencies=[Depends(R._on), Depends(_on)])
async def shared_summary(request: Request, who: Caller = Depends(R._caller)) -> Dict[str, Any]:
    t = _today()
    try:
        bundles = await (await store_of(request)).bundles(who.user)
    except (StoreError, ShareError) as e:
        raise _err(e) from None
    return {"meta": _meta(t), **P.summary(who.user, bundles, t)}


@router.get("/shared/household", dependencies=[Depends(R._on), Depends(_on)])
async def shared_household(request: Request, who: Caller = Depends(R._caller)) -> Dict[str, Any]:
    """The consolidated family view: net worth, allocation and trend of the members who opted in (the SPEC 917 consent), from their own published totals plus their own
    part of the shared items they accepted. A member who did not opt in has no figure at all (`null`, never zero) and is listed as not shared."""
    st, _sc, (hid, members) = R._household_ctx(request, who)
    t = _today()
    if who.user.lower() not in members:
        raise HTTPException(404, "no household is set up for this person")
    shares = {s.person: s for s in await st.household_shares(list(members)) if s.include}
    store = await store_of(request)
    try:
        bundles = {m: await store.bundles(m) for m in shares}
    except (StoreError, ShareError) as e:
        raise _err(e) from None
    per = {m: P.summary(m, bundles[m], t) for m in shares}
    personal = {m: {"currency": s.currency, "assets": s.assets, "liabilities": s.liabilities, "financial": s.financial, "as_of": s.as_of.isoformat() if s.as_of else None}
                for m, s in shares.items() if s.as_of is not None}
    return {"meta": _meta(t), "household_id": hid, **P.family(list(members), list(shares), per, personal, P.trend(list(shares), bundles, t))}


@router.get("/shared/{item_id}", dependencies=[Depends(R._on), Depends(_on)])
async def shared_one(request: Request, item_id: str, who: Caller = Depends(R._caller)) -> Dict[str, Any]:
    t = _today()
    try:
        b = await (await store_of(request)).bundle(who.user, item_id)
    except (StoreError, ShareError) as e:
        raise _err(e) from None
    out = P.project(b, who.user, t) if b is not None else None
    if out is None:
        raise HTTPException(404, NOT_FOUND)
    return {"meta": _meta(t), "item": out}


@router.get("/shared/{item_id}/split", dependencies=[Depends(R._on), Depends(_on)])
async def shared_split(request: Request, item_id: str, amount: str = Query(max_length=20), on: str = Query("", max_length=10), who: Caller = Depends(R._caller)) -> Dict[str, Any]:
    """Read-only: how an amount WOULD be split on a date (the rule, else the shares of that day). The owner sees every part, a holder only their own."""
    t = _today()
    try:
        cents = calc.cents_of(amount)
        d = date.fromisoformat(on) if on else t
        b = await (await store_of(request)).bundle(who.user, item_id)
    except ValueError:
        raise HTTPException(422, "finance.share_invalid") from None
    except (StoreError, ShareError) as e:
        raise _err(e) from None
    lvl = P.access(b, who.user, t) if b is not None else None
    if lvl not in ("author", "own", "full"):
        raise HTTPException(404, NOT_FOUND)
    w = machine.weights_at(b, d)
    if not w:
        raise HTTPException(422, "finance.share_invalid")
    parts = calc.allocate(cents, w)
    mine = "p:" + who.user
    return {"meta": _meta(t), "on_date": d.isoformat(), "amount": calc.money(cents),
            "parts": {k: calc.money(v) for k, v in sorted(parts.items())} if lvl == "author" else {"mine": calc.money(parts.get(mine, 0))}}


class OpIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(max_length=40)
    args: Dict[str, Any] = Field(default_factory=dict)
    via: str = Field(default="screen", pattern="^(screen|card)$")


def _op(body: OpIn):
    op = O.SHARE_OPS.get(body.operation)
    if op is None:
        raise HTTPException(422, "unknown operation")
    if body.via == "card" and op.name not in O.AGENT_OPS:
        raise HTTPException(403, "finance.share_screen_only")           # consent and shares are never decided by an agent card
    return op


async def _ctx(request: Request, via: str) -> Ctx:
    ctx = Ctx({"shares": await store_of(request)}, request=request, actor="agent_card" if via == "card" else "person")
    t = _today()
    ctx.today = lambda: t                                               # type: ignore[attr-defined]
    return ctx


@router.post("/shared/prepare", dependencies=[Depends(R._on), Depends(_on)])
async def shared_prepare(body: OpIn, request: Request, who: Caller = Depends(R._caller)) -> Dict[str, Any]:
    op = _op(body)
    ctx = await _ctx(request, body.via)
    try:
        clean = op.validate(dict(body.args))
        prep = await op.prepare(ctx, who.user, clean)
    except (OpError, StaleRequest, StoreError, ShareError) as e:
        raise _err(e) from None
    return {"operation": op.name, "args": {k: v for k, v in clean.items() if k != "rev"}, "rev": prep.rev, "preview": prep.preview, "card": O.CARD_TEXT[op.name]}


@router.post("/shared/write", dependencies=[Depends(R._on), Depends(_on)])
async def shared_write(body: OpIn, request: Request, who: Caller = Depends(R._caller)) -> Dict[str, Any]:
    op = _op(body)
    ctx = await _ctx(request, body.via)
    try:
        rev = body.args.get("rev")
        clean = op.validate({k: v for k, v in body.args.items() if k != "rev"})
        if rev:
            clean["rev"] = rev
        done = await op.execute(ctx, who.user, clean)
    except (OpError, StaleRequest, StoreError, ShareError) as e:
        raise _err(e) from None
    log.info("shares: %s done", op.name)                               # never an id, a name or an amount in a log line
    return {"ok": True, "message": done}


def install(app: Any) -> None:
    app.include_router(router)
