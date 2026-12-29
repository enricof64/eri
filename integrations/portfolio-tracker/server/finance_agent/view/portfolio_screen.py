# SPDX-License-Identifier: MPL-2.0
"""The person's own screen edits of the native portfolio ledger (docs/dev/eri-finance-app-writes.md): record, correct, delete and restore ONE activity
(buy, sell, dividend, fee, interest, tax, deposit, withdrawal). HIDDEN from the OpenAPI document: none of it is an agent tool.

Not the card route. `/native/portfolio/write` (SPEC 942.8.2) is what an approved card runs and stamps `agent:approved`; this is the
person typing in their own app, stamped `person`, which is what the audit trail has to say. brain-assist is the first line (its own
session, an idempotency key, a confirmation token for the risky ones, rate limits); this service is the second:

- acts ONLY for the signed caller; another person's account or activity is `unknown` (404), never a 403 that tells it exists;
- off unless `FINANCE_PORTFOLIO_SCREEN_WRITES` AND the native portfolio is on AND the caller's own source is `native`
  (a wrapper person edits through the chat card, in the wrapped portfolio, and gets 409 `not_native` here) AND the read path is wired
  (`app.state.portfolio_source` installed, see `native/portfolio/store_source.install_from_env`): otherwise 409 `read_path_off`, so a person
  never records into a ledger whose figures the screens do not show;
- the id of an activity is its content fingerprint, so it IS the version: correcting a row that was corrected, voided or restored
  since the screen read it answers 409 `stale`; recording the same trade twice answers 409 `already_recorded`;
- the body names nobody (`extra=forbid`), every number is a string (a float is refused), errors never carry a value;
- every answer to a write carries the INVERSE operation (`undo`): a create is undone by a void, a correction by voiding the new row
  (the old one is effective again), a void by a restore.
"""
from __future__ import annotations

import logging
import os
from decimal import Decimal
from typing import Any, Dict, Optional

from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..identity import Caller
from ..native.portfolio import entry
from ..native.portfolio.source import enabled as source_enabled
from ..native.portfolio.store import PortfolioError
from ..native.portfolio.types import ActivityType
from . import portfolio_routes as PR
from . import routes as R

router = APIRouter(prefix="/app/view/v1/native/portfolio/screen", include_in_schema=False)
log = logging.getLogger("finance-agent.view.portfolio-screen")
OPERATIONS = ("activity_create", "activity_edit", "activity_void", "activity_restore")
#: what the app can record. Transfers, conversions, splits, adjustments and credits stay chat-only (cards).
APP_TYPES = (ActivityType.BUY, ActivityType.SELL, ActivityType.DIVIDEND, ActivityType.FEE, ActivityType.INTEREST,
             ActivityType.TAX, ActivityType.DEPOSIT, ActivityType.WITHDRAWAL)
MAX_BODY = 4096
MAX_NUMBER = Decimal("1e13")


def screen_enabled() -> bool:
    return (os.environ.get("FINANCE_PORTFOLIO_SCREEN_WRITES") or "").strip().lower() in ("1", "true", "yes", "on")


async def _on(request: Request) -> None:
    if not screen_enabled():
        raise HTTPException(404, "the screen writes of the native portfolio are not enabled (FINANCE_PORTFOLIO_SCREEN_WRITES)")
    await PR._on(request)


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


class OpIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(max_length=40)
    args: Dict[str, Any] = Field(default_factory=dict)


async def person_is_native(request: Request, person: str) -> bool:
    """True when THIS person's investment source is the native ledger (the wrapper people have nothing here to edit)."""
    _ps, ss = await PR._stores(request)
    row = await ss.get(person)
    return bool(row and row.get("source") == "native" and row.get("state", "active") == "active")


def _status_of(msg: str) -> int:
    m = msg.lower()
    if m.startswith("unknown"):
        return 404
    if "already recorded" in m or "already present" in m:
        return 409
    if "already corrected" in m or "was voided" in m or "not voided" in m:
        return 409
    return 422


def _detail(msg: str) -> str:
    """A stable token for the two conflicts the screen reacts to; the rest is the (value-free) message of the domain."""
    m = msg.lower()
    if "already recorded" in m or "already present" in m:
        return "already_recorded"
    if "already corrected" in m or "was voided" in m or "not voided" in m:
        return "stale"
    return msg[:200]


async def _resolve(ps, person: str, a: entry.ActivityArgs) -> entry.ActivityArgs:
    """The app names a holding the way the screen shows it (its symbol). An id of the person's wins; else exactly one of THEIR instruments
    whose ticker, ISIN or name matches (case-insensitive); none is `unknown`, several is a 422 that asks for a more precise name."""
    ref = (a.instrument or "").strip()
    if not ref or await ps.instrument(person, ref) is not None:
        return a
    low = ref.lower()
    hits = {i.id for i in await ps.instruments(person) if low in (i.ticker.lower(), i.isin.lower(), i.name.lower()) and low}
    if not hits:
        raise HTTPException(404, "unknown instrument")
    if len(hits) > 1:
        raise HTTPException(422, "invalid fields: instrument is ambiguous")
    return a.model_copy(update={"instrument": next(iter(hits))})


async def _has_live_successor(ps, person: str, cur: Any) -> bool:
    """A row already corrected by a live row is not what the screen should void or edit: the newer row is."""
    return any(r.supersedes == cur.id and not r.voided for r in await ps.activities(person, [cur.account_id]))


class EditArgs(BaseModel):
    """A correction names the row it replaces and ONLY what changes: the account, the kind and the instrument of a row never change
    (to move a trade to another instrument, delete it and record it again)."""
    model_config = ConfigDict(extra="forbid")
    replaces: str = Field(min_length=1, max_length=80)
    day: Optional[date] = None
    quantity: Optional[Decimal] = None
    unit_price: Optional[Decimal] = None
    amount: Optional[Decimal] = None
    fee: Optional[Decimal] = None
    tax: Optional[Decimal] = None
    currency: Optional[str] = Field(default=None, min_length=3, max_length=3)
    note: Optional[str] = Field(default=None, max_length=300)

    nf_check = field_validator("quantity", "unit_price", "amount", "fee", "tax", mode="before")(entry._no_float)


_CHANGES = ("day", "quantity", "unit_price", "amount", "fee", "tax", "currency", "note")


def _merged(old: Any, e: EditArgs) -> entry.SupersedeArgs:
    """The old row with the named fields replaced. Editing a trade's quantity or price drops the stored total (it would be stale)
    unless the person typed a new one."""
    ch = {k: getattr(e, k) for k in _CHANGES if getattr(e, k) is not None}
    if old.type not in APP_TYPES:
        raise HTTPException(422, "this kind of row is corrected in the chat")
    if old.type in (ActivityType.BUY, ActivityType.SELL) and ("quantity" in ch or "unit_price" in ch) and "amount" not in ch:
        ch["amount"] = Decimal(0)
    base = dict(account_id=old.account_id, day=old.day, type=old.type, instrument=old.instrument, quantity=old.quantity,
                unit_price=old.unit_price, amount=old.amount, fee=old.fee, tax=old.tax, currency=old.currency, fx_rate=old.fx_rate,
                subtype=old.subtype, split_ratio=old.split_ratio, note=old.note, flow=old.flow, pair_id=old.pair_id, rank=0)
    return entry.SupersedeArgs(**{**base, **ch, "replaces": old.id})


def _checked(a: entry.ActivityArgs) -> None:
    if a.type not in APP_TYPES:
        raise HTTPException(422, "invalid fields: type")
    try:
        entry.validate(a)
    except PortfolioError as e:
        raise HTTPException(422, str(e)[:200])
    for name in ("quantity", "unit_price", "amount", "fee", "tax", "fx_rate"):
        v = getattr(a, name)
        if v is not None and abs(v) >= MAX_NUMBER:            # the store holds 8 decimals: 1e400 must never reach its quantize
            raise HTTPException(422, "invalid fields: " + name)


def _parse(op: str, args: Dict[str, Any]):
    """The typed arguments of one operation; a bad field is named (never its value)."""
    try:
        if op == "activity_create":
            a = entry.ActivityArgs(**args)
        elif op == "activity_edit":
            return EditArgs(**args)                           # merged with the row it replaces by the caller of `_parse`
        else:
            if set(args) != {"activity_id"} or not isinstance(args["activity_id"], str) or not 1 <= len(args["activity_id"]) <= 80:
                raise HTTPException(422, "invalid fields: activity_id")
            return args["activity_id"]
        _checked(a)
        return a
    except PortfolioError as e:
        raise HTTPException(422, str(e)[:200])
    except ValueError as e:
        raise HTTPException(422, PR._fields(e))


def _row(a: Any) -> Dict[str, Any]:
    """The stored row as the confirmation sheet shows it: strings, the caller's own data."""
    return {"id": a.id, "account_id": a.account_id, "day": a.day.isoformat(), "type": a.type.value, "instrument": a.instrument,
            "quantity": str(a.quantity), "unit_price": str(a.unit_price), "amount": str(a.amount), "fee": str(a.fee),
            "tax": str(a.tax), "currency": a.currency, "note": a.note, "voided": bool(a.voided)}


async def _gate(request: Request, who: Caller):
    ps, _ss = await PR._stores(request)
    if not await person_is_native(request, who.user.lower()):
        raise HTTPException(409, "not_native")
    if getattr(request.app.state, "portfolio_source", None) is None or not source_enabled():
        # a switched person whose screens still read the wrapper would write figures they cannot see: refuse until the read path is wired
        raise HTTPException(409, "read_path_off")
    return ps


@router.post("/check", dependencies=[Depends(_on)])
async def screen_check(body: OpIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """Validates and says what the write would touch (the row as it is NOW, for a before/after). Writes nothing."""
    if body.operation not in OPERATIONS:
        raise HTTPException(422, "unknown operation")
    ps = await _gate(request, who)
    person = who.user.lower()
    parsed = _parse(body.operation, body.args)
    out: Dict[str, Any] = {"valid": True, "operation": body.operation, "before": None}
    if body.operation == "activity_create":
        if await ps.account(person, parsed.account_id) is None:
            raise HTTPException(404, "unknown account")
        await _resolve(ps, person, parsed)
        return out
    target = parsed if isinstance(parsed, str) else parsed.replaces
    cur = await ps.activity(person, target)
    if cur is None:
        raise HTTPException(404, "unknown activity")
    out["before"] = _row(cur)
    if body.operation == "activity_edit":
        if cur.voided:
            raise HTTPException(409, "stale")
        merged = _merged(cur, parsed)
        _checked(merged)
        out["after"] = {**_row(cur), **{k: (v.isoformat() if hasattr(v, "isoformat") else str(v)) for k, v in
                                        ((k, getattr(merged, k)) for k in _CHANGES)}, "id": None}
    if body.operation in ("activity_void", "activity_edit") and await _has_live_successor(ps, person, cur):
        raise HTTPException(409, "stale")
    if body.operation == "activity_void" and cur.voided:
        out["noop"] = True
    if body.operation == "activity_restore" and not cur.voided:
        raise HTTPException(409, "stale")
    return out


class OrderSpec(BaseModel):
    """What a forwarded order states, as the mail side extracted it. Strings only; nothing here names anybody."""
    model_config = ConfigDict(extra="forbid")
    account_hint: str = Field(default="", max_length=80)
    type: str = Field(max_length=20)
    day: str = Field(max_length=10)
    isin: str = Field(default="", max_length=20)
    ticker: str = Field(default="", max_length=20)
    name: str = Field(default="", max_length=80)
    kind: str = Field(default="", max_length=20)
    exchange_mic: str = Field(default="", max_length=4)
    quantity: str = Field(default="", max_length=30)
    unit_price: str = Field(default="", max_length=30)
    amount: str = Field(default="", max_length=30)
    fee: str = Field(default="", max_length=30)
    currency: str = Field(default="", max_length=3)


@router.post("/order/prepare", dependencies=[Depends(_on)])
async def order_prepare(body: OrderSpec, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """READ-ONLY: resolve the account and the instrument of an order read from an e-mail, check it is not already recorded, and return what
    an approval card must freeze (`finance_order_record`). Writes nothing; the person approves on their phone."""
    from ..native import wiring
    from ..native.portfolio import order_prepare as OP
    ps = await _gate(request, who)
    person = who.user.lower()
    names: Dict[str, Any] = {}
    ns = wiring.get_store(request)
    if ns is not None:
        for a in await ns.accounts(person):
            names[a.id] = (a.name, a.institution)
    return await OP.prepare(ps, person, body.model_dump(), names, PR._today())


@router.post("/write", dependencies=[Depends(_on)])
async def screen_write(body: OpIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    if body.operation not in OPERATIONS:
        raise HTTPException(422, "unknown operation")
    ps = await _gate(request, who)
    person = who.user.lower()
    parsed = _parse(body.operation, body.args)
    try:
        if body.operation == "activity_void":
            cur = await ps.activity(person, parsed)
            if cur is not None and not cur.voided and await _has_live_successor(ps, person, cur):
                raise PortfolioError("this activity was already corrected: correct the newer row instead")
        if body.operation == "activity_create":
            r = await entry.create_activity(ps, person, await _resolve(ps, person, parsed), created_by="person", source="manual")
            undo = {"operation": "activity_void", "activity_id": r["activity_id"]}
        elif body.operation == "activity_edit":
            old = await ps.activity(person, parsed.replaces)
            if old is None:
                raise PortfolioError("unknown activity")
            merged = _merged(old, parsed)
            _checked(merged)
            r = await entry.supersede_activity(ps, person, merged, created_by="person")
            undo = {"operation": "activity_void", "activity_id": r["activity_id"]}
        elif body.operation == "activity_void":
            r = await entry.void_activity(ps, person, parsed)
            undo = {"operation": "activity_restore", "activity_id": parsed}
        else:
            r = await entry.restore_activity(ps, person, parsed)
            undo = {"operation": "activity_void", "activity_id": parsed}
    except PortfolioError as e:
        raise HTTPException(_status_of(str(e)), _detail(str(e)))
    log.info("screen write: %s", body.operation)          # the operation only: no person, no id, no value
    return {**r, "operation": body.operation, "undo": undo}


def capability(request: Optional[Request] = None) -> bool:
    """`/status.capabilities.app_portfolio_writes` for a person whose source is native (the caller checks that part)."""
    from ..native.portfolio.store import portfolio_enabled
    return screen_enabled() and portfolio_enabled()
