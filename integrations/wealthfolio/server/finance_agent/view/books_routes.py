# SPDX-License-Identifier: MPL-2.0
"""ERI Finance books routes (docs/dev/eri-finance-settings.md section 12): the person's own settings and workflows.

HIDDEN from the OpenAPI document (none is an agent tool). Every route acts ONLY for the caller (the signed identity, never a parameter),
answers 404 unless `FINANCE_BOOKS_ENABLED` (plus the native store and the view) is on, and never reads another person's row. Writes are the
pair `books/prepare` (validate, current revision, a safe preview) and `books/write` (frozen arguments, refuses a stale revision with 409,
idempotent). A body never names another person (`extra=forbid`)."""
from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable, Dict

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..books import accounts as _accounts, attribution as _attribution, categories as _categories, classify as _classify, flags, registry, securities as _securities, sales as _sales   # noqa: F401  register the ops
from ..books import read_a
from ..books.ctx import BooksCtx
from ..identity import Caller
from ..plan.opsbase import OpError, StaleRequest
from . import routes as R

router = APIRouter(prefix="/app/view/v1/books", include_in_schema=False)
log = logging.getLogger("finance-agent.view.books")

# GET name -> reader(ctx, person); a slice appends to it
READS: Dict[str, Callable[..., Awaitable[Dict[str, Any]]]] = {
    "accounts": read_a.accounts_view, "securities": read_a.securities_view, "security-links": read_a.links_view, "sale-matches": _sales.matches_view,
    "categories": _classify.categories_view, "classification": _classify.classification_view, "attribution": _attribution.attribution_view}


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    if not flags.enabled():
        raise HTTPException(404, "the finance books are not enabled on this server (FINANCE_BOOKS_ENABLED)")
    await R._on(request)


def _ctx(request: Request, actor: str = "person") -> BooksCtx:
    return BooksCtx(request=request, actor=actor)


@router.get("/{name}", dependencies=[Depends(_on)])
async def read(name: str, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    fn = READS.get(name)
    if fn is None:
        raise HTTPException(404, "unknown books view")
    try:
        return await fn(_ctx(request), who.user.lower())
    except StaleRequest as e:                      # `Unavailable`: say why, safely
        raise HTTPException(409, str(e)[:200])
    except OpError as e:
        raise HTTPException(422, str(e)[:200])


class OpIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(max_length=40)
    args: Dict[str, Any] = Field(default_factory=dict)
    via: str = Field(default="screen", pattern="^(screen|card)$")


def _split_rev(args: Dict[str, Any]):
    a = dict(args)
    return a, a.pop("rev", None)


@router.post("/prepare", dependencies=[Depends(_on)])
async def prepare(body: OpIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    op = registry.OPS.get(body.operation)
    if op is None:
        raise HTTPException(422, "unknown operation")
    ctx = _ctx(request, "agent_card" if body.via == "card" else "person")
    try:
        args, _ = _split_rev(body.args)
        clean = op.validate(args)
        prep = await op.prepare(ctx, who.user.lower(), clean)
    except OpError as e:
        raise HTTPException(422, str(e)[:200])
    except StaleRequest as e:
        raise HTTPException(409, str(e)[:200])
    out = {"operation": op.name, "args": clean, "rev": prep.rev, "preview": prep.preview}
    if op.name in registry.SHEETS:                                   # the confirmation sheet: the exact effect, before anything is written
        try:
            out["sheet"] = await registry.SHEETS[op.name](ctx, who.user.lower(), clean)
        except OpError as e:
            raise HTTPException(422, str(e)[:200])
        except StaleRequest as e:
            raise HTTPException(409, str(e)[:200])
    return out


@router.post("/write", dependencies=[Depends(_on)])
async def write(body: OpIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    op = registry.OPS.get(body.operation)
    if op is None:
        raise HTTPException(422, "unknown operation")
    ctx = _ctx(request, "agent_card" if body.via == "card" else "person")
    person = who.user.lower()
    if body.via == "screen":
        from ..plan import runtime
        if (await runtime.person_setting(request, person)).require_cards:      # the person's own rule: every change by phone approval
            raise HTTPException(403, "this person requires a phone approval for every change")
    try:
        args, rev = _split_rev(body.args)
        clean = op.validate(args)
        if rev:
            clean["rev"] = rev
        done = await op.execute(ctx, person, clean)
        await _audit(request, ctx, person, op.name)
    except OpError as e:
        raise HTTPException(422, str(e)[:200])
    except StaleRequest as e:
        raise HTTPException(409, "the data changed since the request: " + str(e)[:160])
    return {"ok": True, "message": done}


async def _audit(request: Request, ctx: BooksCtx, person: str, op: str) -> None:
    """The op's NAME only: never an amount, a name, a percentage or a label."""
    try:
        from ..plan import runtime
        await (await runtime.settings_store(request)).audit(ctx.actor, person, "books:" + op)
    except Exception:  # noqa: BLE001 - an audit store that is down must not undo a finished write; the access log still has the route
        log.warning("books audit line could not be written")
