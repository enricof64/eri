# SPDX-License-Identifier: MPL-2.0
"""Manual entry and approved writes of the native portfolio (SPEC 942.8.2, slice P3).

Two doors to the same functions:

* **the person's own screens** call `create_activity`, `supersede_activity`, `void_activity`, `set_manual_quote`,
  `map_instrument` and `set_cost_method` directly (the person is the owner of what they type);
* **the agent** may only PROPOSE: `execute_approved(operation, person, args)` is what the approval card of SPEC 919
  (`finance_writes.execute_approved` in brain-assist) calls after the person pressed «Approve», with the frozen arguments,
  **as that owner**. The operation names are the tools of 942.8.2: `finance_activity_create`, `finance_activity_supersede`,
  `finance_quote_set`, `finance_instrument_map`, `finance_cost_basis_set`. This service does not ask for the approval itself
  (919.1: «the card is the first line, this is the second»); it re-checks that everything it touches is the owner's, validates
  the arguments (`extra = forbid`, Decimal only, never a float), and answers with ids and counts, never a name or an amount.

Nothing here prompts, nothing here is a route or a tool description: the Finance agent prompt is untouched and the card
wiring lives in brain-assist. Everything is off unless `FINANCE_PORTFOLIO_ENABLED` (needing `FINANCE_NATIVE_ENABLED`).

Corrections are new rows (`supersedes`); a void is a flag; the account is marked dirty from the earliest affected day so the
next recompute rebuilds lots, positions and snapshots from there.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any, Dict, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .store import PortfolioError, PortfolioStore, StoredPrice, portfolio_enabled, utcnow
from . import instruments as ins
from .types import (ADJ_CASH, ADJ_CLOSE_LOT, ADJ_OPEN_LOT, ADJ_REDUCE_COST, CREDIT_BONUS, SHORT, Activity, ActivityType, CostMethod,
                    Flow, PriceKind, PricePoint, ZERO, fingerprint)

AGENT_OPERATIONS = ("finance_activity_create", "finance_activity_supersede", "finance_quote_set", "finance_instrument_map",
                    "finance_cost_basis_set", "finance_order_record")
_CCY = re.compile(r"^[A-Za-z]{3}$")
_ADJ_SUBTYPES = {ADJ_CASH, ADJ_OPEN_LOT, ADJ_CLOSE_LOT, ADJ_REDUCE_COST}
_SIGNED = {ActivityType.CONVERSION}


class Disabled(PortfolioError):
    """FINANCE_PORTFOLIO_ENABLED is off (or FINANCE_NATIVE_ENABLED is)."""


def _no_float(v: Any) -> Any:
    if isinstance(v, (float, bool)):
        raise ValueError("amounts, quantities and prices are strings or integers, never floats")
    return v


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ActivityArgs(_Frozen):
    account_id: str = Field(min_length=1, max_length=80)
    day: date
    type: ActivityType
    instrument: Optional[str] = Field(default=None, max_length=80)
    quantity: Decimal = ZERO
    unit_price: Decimal = ZERO
    amount: Decimal = ZERO
    fee: Decimal = ZERO
    tax: Decimal = ZERO
    currency: str = "EUR"
    fx_rate: Optional[Decimal] = None
    subtype: Optional[str] = Field(default=None, max_length=20)
    split_ratio: Optional[Decimal] = None
    note: str = Field(default="", max_length=300)
    flow: Flow = Flow.EXTERNAL
    pair_id: Optional[str] = Field(default=None, max_length=80)
    rank: int = Field(default=0, ge=0, le=999)     # the n-th identical same-day trade: two identical trades stay two

    nf_check = field_validator("quantity", "unit_price", "amount", "fee", "tax", "fx_rate", "split_ratio", mode="before")(_no_float)

    @field_validator("quantity", "unit_price", "amount", "fee", "tax", "fx_rate", "split_ratio")
    @classmethod
    def _finite(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        if v is not None and not v.is_finite():
            raise ValueError("not a finite number")
        return v


class SupersedeArgs(ActivityArgs):
    replaces: str = Field(min_length=1, max_length=80)


class QuoteArgs(_Frozen):
    instrument: str = Field(min_length=1, max_length=80)
    day: date
    close: Decimal
    currency: str = ""

    nf_check = field_validator("close", mode="before")(_no_float)


class MapArgs(_Frozen):
    instrument: str = Field(min_length=1, max_length=80)
    scheme: str = Field(min_length=1, max_length=40)
    value: str = Field(min_length=1, max_length=80)
    exchange_mic: str = Field(default="", max_length=10)


class CostMethodArgs(_Frozen):
    account_id: str = Field(min_length=1, max_length=80)
    method: CostMethod


def require_enabled(env: Optional[Mapping[str, str]] = None) -> None:
    if not portfolio_enabled(env):
        raise Disabled("the native portfolio is off")


# ── validation: what a ledger row must look like before it is written ───────

def validate(a: ActivityArgs) -> None:
    t = a.type
    if not _CCY.match(a.currency or ""):
        raise PortfolioError("currency must be three letters")
    for name in ("quantity", "unit_price", "fee", "tax"):
        if getattr(a, name) < 0:
            raise PortfolioError(f"{name} is a magnitude: it cannot be negative")
    if a.amount < 0 and t not in _SIGNED and not (t == ActivityType.ADJUSTMENT and a.subtype == ADJ_CASH):
        raise PortfolioError("amount is a magnitude: the type gives the direction")
    if a.fx_rate is not None and a.fx_rate <= 0:
        raise PortfolioError("an exchange rate must be positive")
    if t in (ActivityType.BUY, ActivityType.SELL):
        if not a.instrument or a.quantity <= 0:
            raise PortfolioError(f"{t.value} needs an instrument and a quantity")
        if a.unit_price <= 0 and a.amount <= 0:
            raise PortfolioError(f"{t.value} needs a unit price or an amount")
        if t == ActivityType.SELL and a.subtype not in (None, SHORT):
            raise PortfolioError("a SELL subtype can only be `short`")
    elif t == ActivityType.SPLIT:
        if not a.instrument or a.split_ratio is None or a.split_ratio <= 0:
            raise PortfolioError("SPLIT needs an instrument and a positive ratio (new units per old unit)")
    elif t in (ActivityType.DEPOSIT, ActivityType.WITHDRAWAL, ActivityType.FEE, ActivityType.TAX):
        if a.amount <= 0:
            raise PortfolioError(f"{t.value} needs an amount")
    elif t in (ActivityType.DIVIDEND, ActivityType.INTEREST):
        if a.amount <= 0:
            raise PortfolioError(f"{t.value} needs an amount (net of withholding; the withholding goes in `tax`)")
    elif t in (ActivityType.TRANSFER_IN, ActivityType.TRANSFER_OUT):
        if a.instrument and a.quantity <= 0:
            raise PortfolioError("a securities transfer needs a quantity")
        if not a.instrument and a.amount <= 0:
            raise PortfolioError("a cash transfer needs an amount")
        if a.flow == Flow.INTERNAL and not a.pair_id:
            raise PortfolioError("an internal transfer needs the pair id shared by its two legs")
    elif t == ActivityType.CONVERSION:
        if not a.pair_id or a.amount == 0:
            raise PortfolioError("a conversion leg needs a signed amount and the pair id shared by its two legs")
    elif t == ActivityType.CREDIT:
        if a.amount <= 0 or (a.subtype is not None and a.subtype != CREDIT_BONUS and not re.match(r"^[a-z_]{1,20}$", a.subtype)):
            raise PortfolioError("CREDIT needs an amount; `bonus` counts as new capital, any other subtype is income")
    elif t == ActivityType.ADJUSTMENT:
        if a.subtype not in _ADJ_SUBTYPES:
            raise PortfolioError("ADJUSTMENT needs a subtype: cash | open_lot | close_lot | reduce_cost")
        if a.subtype in (ADJ_OPEN_LOT, ADJ_CLOSE_LOT) and (not a.instrument or a.quantity <= 0):
            raise PortfolioError("this adjustment needs an instrument and a quantity")
        if a.subtype == ADJ_REDUCE_COST and (not a.instrument or a.amount <= 0):
            raise PortfolioError("reduce_cost needs an instrument and an amount")
        if a.subtype == ADJ_CASH and a.amount == 0:
            raise PortfolioError("a cash adjustment needs a signed amount")


def _to_activity(a: ActivityArgs, source: str) -> Activity:
    base = Activity(id="", account_id=a.account_id, day=a.day, type=a.type, seq=0, instrument=a.instrument, quantity=a.quantity,
                    unit_price=a.unit_price, amount=a.amount, fee=a.fee, tax=a.tax, currency=a.currency.upper(), fx_rate=a.fx_rate,
                    flow=a.flow, pair_id=a.pair_id, split_ratio=a.split_ratio, subtype=a.subtype, note=a.note, source=source)
    fp = fingerprint(base, a.rank)
    return Activity(**{**base.__dict__, "fingerprint": fp, "id": "act-" + fp[:24]})


async def _check_instrument(store: PortfolioStore, person: str, instrument: Optional[str]) -> None:
    if instrument and await store.instrument(person, instrument) is None:
        raise PortfolioError("unknown instrument")


async def _next_seq(store: PortfolioStore, person: str, account_id: str, day: date) -> int:
    return 1 + max((x.seq for x in await store.activities(person, [account_id], until=day) if x.day == day), default=-1)


# ── the operations ───────────────────────────────────────────────────────────

async def create_activity(store: PortfolioStore, person: str, args: ActivityArgs, *, created_by: str = "person",
                          source: str = "manual") -> Dict[str, Any]:
    """Write one activity. The same trade twice is refused (`already recorded`) unless it carries its own `rank`."""
    require_enabled()
    validate(args)
    if await store.account(person, args.account_id) is None:
        raise PortfolioError("unknown account")
    await _check_instrument(store, person, args.instrument)
    a = _to_activity(args, source)
    a = Activity(**{**a.__dict__, "seq": await _next_seq(store, person, args.account_id, args.day)})
    new, dup = await store.add_activities(person, args.account_id, [a], created_by)
    if not new:
        raise PortfolioError("this activity is already recorded (give it a higher rank if it is a second identical trade)")
    return {"activity_id": a.id, "day": a.day.isoformat()}


async def supersede_activity(store: PortfolioStore, person: str, args: SupersedeArgs, *, created_by: str = "person") -> Dict[str, Any]:
    """A correction: a new row replaces the old one (which stays, for the audit trail)."""
    require_enabled()
    validate(args)
    old = await store.activity(person, args.replaces)
    if old is None or old.account_id != args.account_id:
        raise PortfolioError("unknown activity")
    if old.voided:
        raise PortfolioError("this activity was voided")
    await _check_instrument(store, person, args.instrument)
    a = _to_activity(args, "manual")
    a = Activity(**{**a.__dict__, "seq": old.seq})
    await store.supersede(person, old.id, a, created_by)
    return {"activity_id": a.id, "replaces": old.id}


async def void_activity(store: PortfolioStore, person: str, activity_id: str) -> Dict[str, Any]:
    require_enabled()
    await store.void(person, activity_id)
    return {"voided": activity_id}


async def restore_activity(store: PortfolioStore, person: str, activity_id: str) -> Dict[str, Any]:
    """Undo a void (the app's undo of a delete). Refused when a live correction of the same row has appeared meanwhile: two live
    successors of one row would be counted twice."""
    require_enabled()
    old = await store.activity(person, activity_id)
    if old is None:
        raise PortfolioError("unknown activity")
    if not old.voided:
        raise PortfolioError("this activity is not voided")
    if old.supersedes and any(r.supersedes == old.supersedes and r.id != old.id and not r.voided
                              for r in await store.activities(person, [old.account_id])):
        raise PortfolioError("this activity was already corrected: correct the newer row instead")
    await store.unvoid(person, activity_id)
    return {"restored": activity_id}


async def set_manual_quote(store: PortfolioStore, person: str, args: QuoteArgs) -> Dict[str, Any]:
    """A manual quote: wins over a provider quote of the same day; later than the last provider quote it is the latest price.
    It belongs to the person: nobody else's valuation changes. The accounts that hold the instrument are marked dirty."""
    require_enabled()
    inst = await store.instrument(person, args.instrument)
    if inst is None:
        raise PortfolioError("unknown instrument")
    if not args.close.is_finite() or args.close <= 0:
        raise PortfolioError("a price must be positive")
    ccy = (args.currency or inst.currency).upper()
    if not _CCY.match(ccy):
        raise PortfolioError("currency must be three letters")
    pt = PricePoint(inst.listing, args.day, args.close, ccy, False, "manual", PriceKind.MANUAL)
    await store.put_prices([StoredPrice(pt, utcnow(), False, person)])
    await touch_instrument(store, person, inst.id, args.day)
    return {"instrument": inst.id, "day": args.day.isoformat()}


async def touch_instrument(store: PortfolioStore, person: str, instrument_id: str, from_day: date) -> int:
    """A new price from `from_day` invalidates the values (not the lots) of the accounts that ever traded the instrument."""
    held = {a.account_id for a in await store.activities(person) if a.instrument == instrument_id}
    for acct in held:
        await store.mark_dirty(person, acct, from_day)
    return len(held)


async def map_instrument(store: PortfolioStore, person: str, args: MapArgs) -> Dict[str, Any]:
    require_enabled()
    await ins.map_identifier(store, person, args.instrument, args.scheme, args.value, args.exchange_mic)
    return {"instrument": args.instrument}


async def set_cost_method(store: PortfolioStore, person: str, args: CostMethodArgs) -> Dict[str, Any]:
    """A method change invalidates the whole account (942.5 recompute triggers)."""
    require_enabled()
    acct = await store.account(person, args.account_id)
    if acct is None:
        raise PortfolioError("unknown account")
    from dataclasses import replace
    await store.save_account(replace(acct, cost_basis_method=args.method))
    await store.mark_dirty(person, args.account_id, None)
    return {"account_id": args.account_id, "method": args.method.value}


async def record_order(store: PortfolioStore, person: str, args: Mapping[str, Any]) -> Dict[str, Any]:
    """An order read from an e-mail, approved as ONE card: the instrument it names when the person has none yet (the card said so), then
    the activity. Retry-safe: the instrument id is deterministic and `create_instrument` is idempotent; the activity is refused when it
    is already recorded."""
    from . import order_prepare as op
    require_enabled()
    parts = op.split_order_args(args)
    act = ActivityArgs(**parts["activity"])
    spec = parts["instrument"]
    if spec is not None:
        if spec.get("kind") not in ("equity", "etf", "fund", "bond"):
            raise PortfolioError("the instrument kind is not valid")
        want = ins.instrument_id(person, str(spec.get("isin") or ""), str(spec.get("ticker") or ""), str(spec.get("exchange_mic") or ""),
                                 str(spec.get("name") or ""))
        if act.instrument != want:                     # checked BEFORE anything is created: a mismatched card writes nothing
            raise PortfolioError("the instrument does not match the activity")
        await ins.create_instrument(store, person, currency=str(spec.get("currency") or ""), name=str(spec.get("name") or ""),
                                    isin=str(spec.get("isin") or ""), ticker=str(spec.get("ticker") or ""),
                                    exchange_mic=str(spec.get("exchange_mic") or ""), kind=str(spec["kind"]))
    out = await create_activity(store, person, act, created_by="agent:approved", source="agent")
    return {**out, "instrument_created": spec is not None}


async def execute_approved(store: PortfolioStore, operation: str, person: str, args: Mapping[str, Any]) -> Dict[str, Any]:
    """What the approval card runs after «Approve», with the frozen arguments, AS the card's owner. Unknown operations and
    arguments the models do not know are refused before anything is written."""
    require_enabled()
    if operation == "finance_activity_create":
        return await create_activity(store, person, ActivityArgs(**args), created_by="agent:approved", source="agent")
    if operation == "finance_activity_supersede":
        return await supersede_activity(store, person, SupersedeArgs(**args), created_by="agent:approved")
    if operation == "finance_quote_set":
        return await set_manual_quote(store, person, QuoteArgs(**args))
    if operation == "finance_instrument_map":
        return await map_instrument(store, person, MapArgs(**args))
    if operation == "finance_cost_basis_set":
        return await set_cost_method(store, person, CostMethodArgs(**args))
    if operation == "finance_order_record":
        return await record_order(store, person, args)
    raise PortfolioError("unknown operation")


__all__ = ["ActivityArgs", "SupersedeArgs", "QuoteArgs", "MapArgs", "CostMethodArgs", "create_activity", "supersede_activity",
           "void_activity", "restore_activity", "set_manual_quote", "map_instrument", "set_cost_method", "execute_approved", "validate",
           "touch_instrument", "record_order", "require_enabled", "Disabled", "AGENT_OPERATIONS"]
