# SPDX-License-Identifier: MPL-2.0
"""Import of the owner's existing Wealthfolio activity history into the native portfolio (SPEC 942.8.4, slice P5).

    python -m finance_agent.native.portfolio.wf_import {accounts|alias|preview|commit|methods} ...

Clean-room: Wealthfolio is AGPL-3.0, nothing of it is copied. The only inputs are its public activity vocabulary and the REST
shapes the wrapper in this repository already reads (`wealthfolio.py`, `view/adapters.py`). Whatever is an ASSUMPTION about a
field is written once, in the `MAPPING` section below, and is listed as unverified in the operator note.

Shape (the same as the cash history import of SPEC 934, `native/history.py`):

* **Read-only source.** Wealthfolio is reached only through the `WealthfolioSource` Protocol. `RestWealthfolioSource` wraps the
  wrapper's own client behind `ReadOnlyWealthfolio` (a facade that has no write method); the tests use an in-memory fake. This
  module makes no call by itself and never writes to Wealthfolio.
* **Hard boundary.** `--boundary YYYY-MM-DD` on EVERY run, no default, no environment variable: history is imported strictly
  BEFORE it, native entry starts at it. The boundary of each account is recorded (host file `FINANCE_PORTFOLIO_BOUNDARIES_FILE`,
  not the cash feed's file: an investment account must never switch the bank feed on) and a run with another date is refused.
* **Preview, then commit.** `preview` writes nothing and prints counts. `commit` recomputes the plan and refuses unless
  `--expect-new` and `--expect-doubtful` are the preview's numbers.
* **Idempotent.** The fingerprint of an imported row is `hash(version, native account, Wealthfolio activity id)`; the content hash
  lives in `Activity.source` (`wealthfolio:<10 hex>`). A second run adds nothing; an activity that changed upstream is REPORTED
  (`changed_upstream`), never overwritten; one that disappeared is reported (`gone_upstream`), never voided.
* **Instruments** map by identifier through the store's aliases (the `wealthfolio` asset id, the ISIN, the ticker). Nothing is
  picked silently: an unmapped or ambiguous instrument goes to the review list and stops ONLY its own rows. With
  `--create-instruments` an instrument is created from the exact identifiers Wealthfolio states (valid ISIN or ticker, plus a
  quote currency); no provider is asked.
* **Accounts** map through `finance.account_alias` (system `wealthfolio`), the table of SPEC 934.
* **Cost-basis method and currency** are read from the Wealthfolio account when it states them and are only PROPOSED: applying
  them is a separate, explicit step (`methods --apply`).
* Activities the native feed of SPEC 935 wrote into Wealthfolio (comment tag `[eri-feed:...]`) are skipped: they come from ERI's
  own store already.

Output is counts and opaque handles. No name, description, ticker, ISIN, comment or Wealthfolio id is ever printed; the review
file (`--review-file`, mode 0600, written only on request) is the one place where the identifiers are kept, for the operator.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple

from ...market import core
from .. import boundary as B
from .. import history as H
from ..boundary import Boundary, BoundaryError
from ..rawdb import SourceError
from ..store import StoreError
from .. import wfexport
from . import entry as ent
from . import instruments as ins
from .store import PortfolioError, PortfolioStore, portfolio_enabled
from .types import ZERO, Activity, ActivityType, CostMethod, Flow

T = ActivityType
ENV_BOUNDARIES = "FINANCE_PORTFOLIO_BOUNDARIES_FILE"
SOURCE_PREFIX = "wealthfolio:"
CREATED_BY = "import:wealthfolio"
FP_VERSION = 1
READ_LIMIT = 100_000                  # activities read per account; a longer history is REFUSED, never cut
FUZZY_NOTE = 200

# ── MAPPING: every assumption about Wealthfolio's fields, in one place (all listed as unverified in the operator note) ──────────
MAPPING: Dict[str, Any] = {
    # Wealthfolio activity type -> native type (the vocabulary is the same; anything else is unsupported and listed by name)
    "types": {t.value: t for t in (T.BUY, T.SELL, T.DIVIDEND, T.INTEREST, T.FEE, T.TAX, T.SPLIT, T.TRANSFER_IN, T.TRANSFER_OUT,
                                   T.DEPOSIT, T.WITHDRAWAL, T.CREDIT)},
    "id": ("id",),
    "day": ("date", "activityDate"),                       # the first 10 characters; time zone not verified
    "asset_id": ("assetId",),
    "ticker": ("assetSymbol", "symbol"),
    "isin": ("isin",),
    "mic": ("exchangeMic",),
    "quote_ccy": ("quoteCcy",),
    "name": ("symbolName", "assetName"),
    "kind_hint": ("instrumentType", "assetKind", "quoteType"),   # what the wrapper states the security IS (an unknown word is ignored)
    "currency": ("currency",),
    "split_ratio": ("splitRatio", "split_ratio"),           # else `amount` (assumption: a SPLIT carries its ratio there)
    "fx": ("fxRate",),                                      # base per unit of the activity currency (direction not verified)
    "cost_method": ("costBasisMethod", "cost_basis_method"),     # key on the ACCOUNT, not verified: absent = nothing proposed
    "methods": {"fifo": CostMethod.FIFO, "lifo": CostMethod.LIFO, "hifo": CostMethod.HIFO, "average": CostMethod.AVERAGE,
                "wac": CostMethod.AVERAGE, "average_cost": CostMethod.AVERAGE, "moving_average": CostMethod.AVERAGE},
    "cash_prefixes": ("$CASH", "CASH:", "CASH-"),
    "no_instrument": (T.DEPOSIT, T.WITHDRAWAL, T.FEE, T.TAX, T.INTEREST, T.CREDIT),
}
BLOCK_OTHER_BEFORE = "the native ledger already holds other rows before the boundary (they would be on both sides)"
BLOCK_IMPORTED_AFTER = "imported history exists on or after the boundary (an earlier run used a later boundary)"
BLOCK_BOUNDARY = "a different boundary is already recorded for this account"
BLOCK_FEED = "the bank feed has a different history boundary recorded for this account"
BLOCK_UNLISTED = "Wealthfolio does not list this account"
_CCY = re.compile(r"^[A-Z]{3}$")
_SLUG = re.compile(r"[^a-z_]")


class WfImportError(Exception):
    """A refusal with a message that is safe to print (no row content)."""


# ── the read-only source ─────────────────────────────────────────────────────

class WealthfolioSource(Protocol):
    """What the importer (and the parity checker, which extends it) may ask Wealthfolio. Reads only: there is no write method."""

    async def accounts(self) -> List[Mapping[str, Any]]:
        """Wealthfolio accounts as dicts (`id`, `currency`, `accountType`, optionally a cost-basis key)."""

    async def activities(self, account: str) -> List[Mapping[str, Any]]:
        """EVERY activity of the account, any order. Raises `SourceError` rather than returning a truncated history."""


class RestWealthfolioSource:
    """The REST implementation: the wrapper's own client, reached through `ReadOnlyWealthfolio` (no write method exists on it).
    Credentials come from the same host files the cash feed uses (`legacy_feed.wf_from_env`): there is no second credential store.
    Not exercised against a live instance by this slice (the PR says so)."""

    def __init__(self, wf: Any):
        from ...view.adapters import ReadOnlyWealthfolio
        self._wf = wf if isinstance(wf, ReadOnlyWealthfolio) else ReadOnlyWealthfolio(wf)

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "RestWealthfolioSource":
        from ..legacy_feed import wf_from_env
        return cls(wf_from_env(dict(env) if env is not None else None))

    async def accounts(self) -> List[Mapping[str, Any]]:
        return list(await self._wf.accounts())

    async def activities(self, account: str) -> List[Mapping[str, Any]]:
        # No date filter: Wealthfolio paginates date-filtered searches wrongly (see `Wealthfolio.activities`); a full read is
        # filtered here. A result as long as the limit may be cut: refuse instead of importing a partial history.
        rows = await self._wf.activities(account=account, limit=READ_LIMIT)
        if len(rows) >= READ_LIMIT:
            raise SourceError("the activity history is longer than the read limit: nothing was imported")
        return list(rows)

    async def aclose(self) -> None:
        try:
            await self._wf.aclose()
        except AttributeError:      # pragma: no cover
            pass


# ── parsing one row ──────────────────────────────────────────────────────────

class Skip(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _first(a: Mapping[str, Any], keys: Sequence[str]) -> Any:
    for k in keys:
        if a.get(k) not in (None, ""):
            return a.get(k)
    return None


def _num(v: Any) -> Decimal:
    if v is None or v == "":
        return ZERO
    if isinstance(v, bool):
        raise Skip("number")
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise Skip("number") from None
    if not d.is_finite():
        raise Skip("number")
    return d


def _canon(x: Optional[Decimal]) -> str:
    if x is None or x == 0:
        return "0"
    return format(x.normalize(), "f")


@dataclass(frozen=True)
class Identity:
    """How Wealthfolio names an instrument. Local only: never printed, never logged."""
    asset_id: str = ""
    ticker: str = ""
    isin: str = ""
    mic: str = ""
    currency: str = ""
    name: str = ""
    kind_hint: str = ""

    @property
    def key(self) -> Tuple[str, str, str, str]:
        return (self.asset_id, self.isin.upper(), self.ticker.upper(), self.mic.upper())

    @property
    def empty(self) -> bool:
        return not (self.asset_id or self.ticker or self.isin)

    def handle(self, person: str) -> str:
        """Stable, opaque, salted with the person: what the plan prints instead of the identifiers."""
        return "inst-" + hashlib.sha256(("rv1|" + person + "|" + "|".join(self.key)).encode("utf-8")).hexdigest()[:8]


@dataclass(frozen=True)
class WfRow:
    wf_id: str
    day: date
    type: str
    ident: Identity
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal
    fee: Decimal
    tax: Decimal
    currency: str
    fx: Optional[Decimal]
    subtype: str
    ratio: Optional[Decimal]
    note: str
    draft: bool
    feed_tag: bool


def parse_row(a: Mapping[str, Any]) -> WfRow:
    """Raw Wealthfolio activity -> typed row. Raises `Skip(reason)` with a reason CODE (never row content)."""
    raw_day = _first(a, MAPPING["day"])
    try:
        day = date.fromisoformat(str(raw_day)[:10])
    except ValueError:
        raise Skip("date") from None
    asset_id = str(_first(a, MAPPING["asset_id"]) or "")
    ticker = str(_first(a, MAPPING["ticker"]) or "").strip()
    if ticker and ticker == asset_id:
        ticker = ""                                          # the id echoed as a symbol is not a ticker
    ccy = str(_first(a, MAPPING["currency"]) or "").strip().upper()
    ident = Identity(asset_id=asset_id, ticker=ticker, isin=str(_first(a, MAPPING["isin"]) or "").strip().upper(),
                     mic=str(_first(a, MAPPING["mic"]) or "").strip().upper(),
                     currency=str(_first(a, MAPPING["quote_ccy"]) or ccy or "").strip().upper(),
                     name=str(_first(a, MAPPING["name"]) or "").strip(),
                     kind_hint=str(_first(a, MAPPING["kind_hint"]) or "").strip())
    if any(p in (ident.asset_id.upper(), ident.ticker.upper()) or ident.asset_id.upper().startswith(p) or
           ident.ticker.upper().startswith(p) for p in MAPPING["cash_prefixes"]):
        ident = Identity()                                   # a cash pseudo-asset is not an instrument
    fx = _num(_first(a, MAPPING["fx"]))
    ratio = _first(a, MAPPING["split_ratio"])
    comment = str(a.get("comment") or "")
    return WfRow(wf_id=str(_first(a, MAPPING["id"]) or ""), day=day, type=str(a.get("activityType") or "").strip().upper(),
                 ident=ident, quantity=abs(_num(a.get("quantity"))), unit_price=abs(_num(a.get("unitPrice"))),
                 amount=abs(_num(a.get("amount"))), fee=abs(_num(a.get("fee"))), tax=abs(_num(a.get("tax"))), currency=ccy,
                 fx=fx if fx > 0 else None, subtype=str(a.get("subtype") or "").strip(),
                 ratio=abs(_num(ratio)) if ratio is not None else None, note=" ".join(comment.split())[:FUZZY_NOTE],
                 draft=a.get("isDraft") is True, feed_tag=wfexport.tag_of(comment) is not None)


def content_hash(r: WfRow) -> str:
    raw = "|".join((r.type, r.day.isoformat(), "|".join(r.ident.key), _canon(r.quantity), _canon(r.unit_price), _canon(r.amount),
                    _canon(r.fee), _canon(r.tax), r.currency, _canon(r.fx), r.subtype.lower(), _canon(r.ratio)))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]


def wf_fingerprint(account_id: str, wf_id: str) -> str:
    """hash(version, native account, Wealthfolio activity id). The id itself is never stored."""
    return hashlib.sha256(f"wf|{FP_VERSION}|{account_id}|{wf_id}".encode("utf-8")).hexdigest()


def content_fingerprint(account_id: str, r: WfRow, rank: int) -> str:
    """Fallback for a row without an id: the content, plus the rank among identical rows of the account."""
    raw = "|".join(("wfc", str(FP_VERSION), account_id, content_hash(r), str(rank)))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _build(r: WfRow, account_id: str, account_ccy: str, instrument: Optional[str]) -> Activity:
    """The native activity for a row (instrument already resolved). Raises `Skip(reason)` for what cannot be represented."""
    t = MAPPING["types"].get(r.type)
    if t is None:
        raise Skip("type")
    ccy = r.currency or account_ccy
    qty, price, amount, fee, tax = r.quantity, r.unit_price, r.amount, r.fee, r.tax
    subtype: Optional[str] = None
    ratio: Optional[Decimal] = None
    out_amount, out_fee, out_tax = amount, fee, tax
    if t in (T.BUY, T.SELL):
        if qty <= 0:
            raise Skip("quantity")
        if price <= 0:
            if amount <= 0:
                raise Skip("price")
            # amount includes the fee (942.3.3): the unit price is what is left once the fee (and a sale's tax) is taken out
            price = ((amount - fee) if t == T.BUY else (amount + fee + tax)) / qty
            if price <= 0:
                raise Skip("price")
        out_amount = ZERO                          # the engine derives qty*price (+fee / -fee-tax): a fee is never counted twice
    elif t == T.SPLIT:
        ratio = r.ratio if r.ratio is not None else amount
        if ratio is None or ratio <= 0:
            raise Skip("split_ratio")
        qty, price, out_amount, out_fee, out_tax = ZERO, ZERO, ZERO, ZERO, ZERO
    elif t in (T.DIVIDEND, T.INTEREST):
        if amount <= 0:
            raise Skip("amount")
    elif t in (T.FEE, T.TAX):
        out_amount = amount or (fee if t == T.FEE else tax)
        out_fee = out_tax = ZERO
        if out_amount <= 0:
            raise Skip("amount")
    elif t in (T.DEPOSIT, T.WITHDRAWAL):
        out_amount = amount or qty * price
        if out_amount <= 0:
            raise Skip("amount")
    elif t in (T.TRANSFER_IN, T.TRANSFER_OUT):
        if instrument:
            if qty <= 0:
                raise Skip("quantity")
            out_amount = qty * price if price > 0 else ZERO          # a declared cost, only when Wealthfolio states a price
        else:
            out_amount = amount or qty * price
            if out_amount <= 0:
                raise Skip("amount")
            qty, price = ZERO, ZERO
    elif t == T.CREDIT:
        if amount <= 0:
            raise Skip("amount")
        sub = r.subtype.lower()
        subtype = "bonus" if sub == "bonus" else (_SLUG.sub("", sub)[:20] or None)
    else:   # pragma: no cover - the table above is the whole vocabulary
        raise Skip("type")
    act = Activity(id="", account_id=account_id, day=r.day, type=t, seq=0, instrument=instrument, quantity=qty, unit_price=price,
                   amount=out_amount, fee=out_fee, tax=out_tax, currency=ccy, fx_rate=r.fx, flow=Flow.EXTERNAL, pair_id=None,
                   split_ratio=ratio, subtype=subtype, note=r.note, source=SOURCE_PREFIX + content_hash(r))
    try:
        ent.validate(ent.ActivityArgs(account_id=account_id, day=act.day, type=t, instrument=instrument, quantity=act.quantity,
                                      unit_price=act.unit_price, amount=act.amount, fee=act.fee, tax=act.tax, currency=ccy,
                                      fx_rate=act.fx_rate, subtype=subtype, split_ratio=ratio, note=""))
    except (PortfolioError, ValueError):
        raise Skip("invalid") from None
    return act


# ── instruments ──────────────────────────────────────────────────────────────

@dataclass
class Resolved:
    status: str                       # resolved | pending | ambiguous | unresolved
    instrument: str = ""
    create: Optional[Dict[str, Any]] = None


async def _resolve(store: PortfolioStore, person: str, ident: Identity, create_ok: bool) -> Resolved:
    hits: List[str] = []
    for scheme, value, mic in (("wealthfolio", ident.asset_id, ""), ("isin", ident.isin, ""), ("ticker", ident.ticker, ident.mic)):
        if not value:
            continue
        got = await ins.resolve(store, person, value, scheme=scheme, exchange_mic=mic, resolvers=(), create=False)
        if got.status == "resolved" and got.instrument_id and got.instrument_id not in hits:
            hits.append(got.instrument_id)
    if len(hits) == 1:
        return Resolved("resolved", hits[0])
    if len(hits) > 1:
        return Resolved("ambiguous")
    ccy = ident.currency
    good_isin = bool(ident.isin) and core.isin_ok(ident.isin)
    if create_ok and _CCY.match(ccy or "") and (good_isin or ident.ticker):
        iid = ins.instrument_id(person, ident.isin if good_isin else "", ident.ticker, ident.mic, ident.name)
        return Resolved("pending", iid, {"currency": ccy, "name": ident.name, "isin": ident.isin if good_isin else "",
                                         "ticker": ident.ticker, "exchange_mic": ident.mic, "asset_id": ident.asset_id,
                                         "kind_hint": ident.kind_hint})
    return Resolved("unresolved")


# ── accounts: aliases, boundary, method ─────────────────────────────────────

def _boundaries_env(env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    e = os.environ if env is None else env
    return {B.ENV_FILE: (e.get("FINANCE_PORTFOLIO_BOUNDARIES_FILE") or "").strip()}


def recorded_boundary(account_id: str, env: Optional[Mapping[str, str]] = None) -> Optional[date]:
    """The boundary the portfolio import recorded for a native account (its own file; None = nothing imported yet)."""
    return B.boundary_for(account_id, _boundaries_env(env))


def record_boundary(account_id: str, day: date, env: Optional[Mapping[str, str]] = None) -> None:
    """Refuses to change a recorded date (`BoundaryError`)."""
    B.set_boundary(account_id, day, _boundaries_env(env))


def method_of(account: Mapping[str, Any]) -> Optional[CostMethod]:
    raw = str(_first(account, MAPPING["cost_method"]) or "").strip().lower().replace(" ", "_").replace("-", "_")
    return MAPPING["methods"].get(raw)


# ── the plan ────────────────────────────────────────────────────────────────

@dataclass
class AccountPlan:
    ref: str                              # the Wealthfolio account id the operator typed
    account_id: str = ""
    rows: int = 0
    before: int = 0                       # before the boundary
    from_boundary: int = 0                # on or after it: not imported, native entry starts there
    feed_skipped: int = 0                 # [eri-feed:...] rows
    drafts: int = 0
    present: int = 0
    new: int = 0
    doubtful: int = 0                     # the same Wealthfolio id twice in one account: not imported, never merged
    changed_upstream: int = 0
    gone_upstream: int = 0
    waiting: int = 0                      # rows of an unmapped / ambiguous instrument
    skipped: Dict[str, int] = field(default_factory=dict)       # reason code -> rows
    unsupported_types: Dict[str, int] = field(default_factory=dict)
    splits: int = 0
    paired: int = 0
    unpaired_transfers: int = 0           # transfer legs left external (no unique counterpart, or a leg was imported in an earlier run)
    first: str = ""
    last: str = ""
    method: Optional[str] = None          # proposal, only when it differs from the native setting
    currency: Optional[str] = None
    blocked: List[str] = field(default_factory=list)
    new_rows: List[Activity] = field(default_factory=list, repr=False)
    built: List[Activity] = field(default_factory=list, repr=False)                       # every row mapped this run (parity reads it)
    changed_pairs: List[Tuple[Activity, Activity]] = field(default_factory=list, repr=False)   # (mapped now, stored)
    gone_rows: List[Activity] = field(default_factory=list, repr=False)                   # stored, no longer in Wealthfolio
    waiting_keys: List[str] = field(default_factory=list, repr=False)                     # opaque keys of the rows waiting for an instrument
    pairs: List[Tuple[Activity, Activity]] = field(default_factory=list, repr=False)      # (mapped now, stored) for every row already held
    income: Dict[Tuple[int, str], Decimal] = field(default_factory=dict, repr=False)      # Wealthfolio's own dividend+interest by (year, currency)

    def as_dict(self) -> Dict[str, Any]:
        d = {k: v for k, v in self.__dict__.items()
             if k not in ("new_rows", "first", "last", "built", "changed_pairs", "gone_rows", "waiting_keys", "pairs", "income")}
        d["range"] = [self.first, self.last]
        return d


@dataclass
class ReviewItem:
    handle: str
    status: str
    rows: int
    local: Identity = field(repr=False)


@dataclass
class Plan:
    boundary: str
    person: str
    accounts: List[AccountPlan]
    unmapped: List[str]
    review: List[ReviewItem] = field(default_factory=list)
    to_create: Dict[str, Dict[str, Any]] = field(default_factory=dict, repr=False)

    @property
    def new(self) -> int:
        return sum(a.new for a in self.accounts)

    @property
    def doubtful(self) -> int:
        return sum(a.doubtful for a in self.accounts)

    @property
    def sha(self) -> str:
        h = hashlib.sha256(self.boundary.encode())
        for a in sorted(self.accounts, key=lambda x: x.ref):
            h.update(f"|{a.ref}>{a.account_id}".encode())
            for fp in sorted(r.fingerprint for r in a.new_rows):
                h.update(fp.encode())
        for iid in sorted(self.to_create):
            h.update(iid.encode())
        return h.hexdigest()[:16]

    @property
    def refusals(self) -> List[str]:
        out = [f"Wealthfolio account {u} has no alias (alias set REF NATIVE_ACCOUNT_ID)" for u in self.unmapped]
        out += [f"{a.ref}: {b}" for a in self.accounts for b in a.blocked]
        return out

    def as_dict(self) -> Dict[str, Any]:
        return {"boundary": self.boundary, "person": self.person, "new": self.new, "doubtful": self.doubtful,
                "present": sum(a.present for a in self.accounts), "plan_sha": self.sha, "unmapped": self.unmapped,
                "instruments_to_create": len(self.to_create), "waiting_rows": sum(a.waiting for a in self.accounts),
                "review": [{"handle": r.handle, "status": r.status, "rows": r.rows} for r in self.review],
                "refusals": self.refusals, "accounts": [a.as_dict() for a in self.accounts]}


async def build_plan(source: WealthfolioSource, store: PortfolioStore, aliases: H.AliasStore, person: str, boundary: Boundary,
                     refs: Sequence[str], *, create_instruments: bool = False, env: Optional[Mapping[str, str]] = None) -> Plan:
    """Read, map and classify. Writes NOTHING (the instruments it would create are only listed)."""
    if not refs:
        raise WfImportError("name at least one Wealthfolio account (--account); list them with `accounts`")
    amap = await aliases.aliases(person)
    mine = {a.account_id: a for a in await store.accounts(person)}
    unmapped = [r for r in refs if amap.get(r) not in mine]
    todo = [r for r in refs if r not in unmapped]
    wf_accounts = {str(a.get("id")): a for a in await source.accounts()} if todo else {}
    plans: List[AccountPlan] = []
    built: Dict[str, List[Tuple[AccountPlan, WfRow, Activity]]] = {}
    haves: Dict[str, Dict[str, Activity]] = {}
    cache: Dict[Tuple[str, str, str, str], Resolved] = {}
    waiting: Dict[Tuple[str, str, str, str], ReviewItem] = {}
    to_create: Dict[str, Dict[str, Any]] = {}
    for ref in todo:
        acct = mine[amap[ref]]
        ap = AccountPlan(ref=ref, account_id=acct.account_id)
        plans.append(ap)
        wfa = wf_accounts.get(ref)
        if wfa is None:
            ap.blocked.append(BLOCK_UNLISTED)
            continue
        prop = method_of(wfa)
        if prop is not None and prop != acct.cost_basis_method:
            ap.method = prop.value
        wf_ccy = str(wfa.get("currency") or "").strip().upper()
        if _CCY.match(wf_ccy) and wf_ccy != acct.base_currency.upper():
            ap.currency = wf_ccy
        existing = [a for a in await store.activities(person, [acct.account_id]) if not a.voided]
        have = {a.fingerprint: a for a in existing}
        if any(not a.source.startswith(SOURCE_PREFIX) and boundary.is_history(a.day) for a in existing):
            ap.blocked.append(BLOCK_OTHER_BEFORE)
        if any(a.source.startswith(SOURCE_PREFIX) and boundary.is_native(a.day) for a in existing):
            ap.blocked.append(BLOCK_IMPORTED_AFTER)
        rec = recorded_boundary(acct.account_id, env)
        if rec is not None and rec != boundary.day:
            ap.blocked.append(BLOCK_BOUNDARY)
        cash_rec = B.boundary_for(acct.account_id)
        if cash_rec is not None and cash_rec != boundary.day:
            ap.blocked.append(BLOCK_FEED)
        raw = list(await source.activities(ref))
        ap.rows = len(raw)
        parsed: List[WfRow] = []
        seen_ids: set = set()
        seen_fps: set = set()
        for a in raw:
            try:
                r = parse_row(a)
            except Skip as s:
                ap.skipped[s.reason] = ap.skipped.get(s.reason, 0) + 1
                continue
            if r.feed_tag:
                ap.feed_skipped += 1
                continue
            if r.draft:
                ap.drafts += 1
                continue
            if boundary.is_native(r.day):
                ap.from_boundary += 1
                continue
            ap.before += 1
            if r.type in ("DIVIDEND", "INTEREST") and r.amount > 0:
                k = (r.day.year, r.currency or acct.base_currency.upper())
                ap.income[k] = ap.income.get(k, ZERO) + r.amount
            if r.wf_id:
                if r.wf_id in seen_ids:
                    ap.doubtful += 1
                    continue
                seen_ids.add(r.wf_id)
                seen_fps.add(wf_fingerprint(acct.account_id, r.wf_id))
            parsed.append(r)
        if parsed:
            ap.first, ap.last = min(r.day for r in parsed).isoformat(), max(r.day for r in parsed).isoformat()
        parsed.sort(key=lambda r: (r.day, r.wf_id, r.type))
        ranks: Counter = Counter()
        seq: Dict[date, int] = defaultdict(int)
        rows: List[Tuple[AccountPlan, WfRow, Activity]] = []
        for r in parsed:
            if r.type not in MAPPING["types"]:
                ap.unsupported_types[r.type or "?"] = ap.unsupported_types.get(r.type or "?", 0) + 1
                continue
            instrument: Optional[str] = None
            if MAPPING["types"][r.type] not in MAPPING["no_instrument"] and not r.ident.empty:
                got = cache.get(r.ident.key)
                if got is None:
                    got = cache[r.ident.key] = await _resolve(store, person, r.ident, create_instruments)
                if got.status in ("resolved", "pending"):
                    instrument = got.instrument
                    if got.create is not None:
                        to_create[got.instrument] = got.create
                else:
                    item = waiting.setdefault(r.ident.key, ReviewItem(r.ident.handle(person), got.status, 0, r.ident))
                    item.rows += 1
                    ap.waiting += 1
                    ap.waiting_keys.append(r.wf_id or content_hash(r))
                    continue
            elif MAPPING["types"][r.type] in (T.BUY, T.SELL, T.SPLIT):
                ap.skipped["instrument"] = ap.skipped.get("instrument", 0) + 1
                continue
            try:
                act = _build(r, acct.account_id, acct.base_currency, instrument)
            except Skip as s:
                ap.skipped[s.reason] = ap.skipped.get(s.reason, 0) + 1
                continue
            if r.wf_id:
                fp = wf_fingerprint(acct.account_id, r.wf_id)
            else:
                k = content_hash(r)
                fp = content_fingerprint(acct.account_id, r, ranks[k])
                ranks[k] += 1
                seen_fps.add(fp)
            seq[r.day] += 1
            act = replace(act, fingerprint=fp, id="act-" + fp[:24], seq=seq[r.day])
            if act.type == T.SPLIT:
                ap.splits += 1
            rows.append((ap, r, act))
        built[ref] = rows
        ap.gone_rows = [a for a in existing if a.source.startswith(SOURCE_PREFIX) and boundary.is_history(a.day)
                        and a.fingerprint not in seen_fps]
        ap.gone_upstream = len(ap.gone_rows)
        haves[ref] = have
    _pair_transfers(built, haves)
    for ref, rows in built.items():
        ap = next(p for p in plans if p.ref == ref)
        have = haves[ref]
        for _, _r, act in rows:
            old = have.get(act.fingerprint)
            ap.built.append(act)
            if old is None:
                ap.new += 1
                ap.new_rows.append(act)
            elif old.source != act.source:
                ap.changed_upstream += 1
                ap.changed_pairs.append((act, old))
                ap.pairs.append((act, old))
            else:
                ap.present += 1
                ap.pairs.append((act, old))
            if act.flow == Flow.INTERNAL:
                ap.paired += 1
    return Plan(boundary.day.isoformat(), person, plans, unmapped, sorted(waiting.values(), key=lambda r: r.handle), to_create)


def _pair_transfers(built: Dict[str, List[Tuple[AccountPlan, WfRow, Activity]]], haves: Mapping[str, Mapping[str, Activity]]) -> None:
    """Two legs are ONE internal transfer only when exactly one TRANSFER_OUT and one TRANSFER_IN of two different imported accounts
    agree on day, instrument (or cash currency) and size AND both are new in this run. A leg already held keeps the flow it was
    written with (import the accounts of a transfer in the same run: pairing one new leg with a stored external one would count
    a flow out with no flow in). Anything else stays external and is counted (`unpaired_transfers`)."""
    groups: Dict[Tuple, List[Tuple[str, int, Activity]]] = defaultdict(list)
    for ref, rows in built.items():
        for i, (ap, r, a) in enumerate(rows):
            old = haves.get(ref, {}).get(a.fingerprint)
            if old is not None:
                rows[i] = (ap, r, replace(a, flow=old.flow, pair_id=old.pair_id))
                continue
            if a.type in (T.TRANSFER_IN, T.TRANSFER_OUT):
                size = a.quantity if a.instrument else a.amount
                groups[(a.day, a.instrument or "cash:" + a.currency, _canon(size))].append((ref, i, a))
    for legs in groups.values():
        outs = [x for x in legs if x[2].type == T.TRANSFER_OUT]
        ins_ = [x for x in legs if x[2].type == T.TRANSFER_IN]
        if len(outs) == 1 and len(ins_) == 1 and outs[0][0] != ins_[0][0]:
            pid = "xfer-" + hashlib.sha256((outs[0][2].fingerprint + "|" + ins_[0][2].fingerprint).encode()).hexdigest()[:20]
            for ref, i, a in (outs[0], ins_[0]):
                p, r, _ = built[ref][i]
                built[ref][i] = (p, r, replace(a, flow=Flow.INTERNAL, pair_id=pid))
    for ref, rows in built.items():
        for p, _r, a in rows:
            if a.type in (T.TRANSFER_IN, T.TRANSFER_OUT) and a.flow == Flow.EXTERNAL:
                p.unpaired_transfers += 1


# ── commit ──────────────────────────────────────────────────────────────────

async def commit(store: PortfolioStore, person: str, plan: Plan, expect_new: Optional[int], expect_doubtful: Optional[int], *,
                 env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    ent.require_enabled(env)
    if plan.refusals:
        raise WfImportError("refused: " + "; ".join(plan.refusals))
    if not _boundaries_env(env)[B.ENV_FILE]:
        raise WfImportError(f"{ENV_BOUNDARIES} is not set: the boundary of each account must be recorded")
    if expect_new is None or expect_doubtful is None:
        raise WfImportError("commit needs --expect-new and --expect-doubtful, copied from a preview")
    if (expect_new, expect_doubtful) != (plan.new, plan.doubtful):
        raise WfImportError(f"the plan changed since the preview (now new={plan.new} doubtful={plan.doubtful}): run the preview again")
    created = 0
    for iid, spec in sorted(plan.to_create.items()):
        asset_id = spec.get("asset_id", "")
        inst = await ins.create_instrument(store, person, currency=spec["currency"], name=spec["name"], isin=spec["isin"],
                                           ticker=spec["ticker"], exchange_mic=spec["exchange_mic"], hint=spec.get("kind_hint", ""))
        if inst.id != iid:
            raise WfImportError("an instrument id differs from the previewed one: run the preview again")
        if asset_id:
            await ins.map_identifier(store, person, inst.id, "wealthfolio", asset_id, "")
        created += 1
    added = dup = 0
    for ap in plan.accounts:
        if not ap.new_rows:
            continue
        n, d = await store.add_activities(person, ap.account_id, ap.new_rows, CREATED_BY)
        added, dup = added + n, dup + d
    if (added, dup) != (plan.new, 0):
        raise WfImportError(f"the store reports added={added} duplicates={dup} against a plan of new={plan.new}: check the dump before going on")
    day = Boundary.parse(plan.boundary).day
    for ap in plan.accounts:                                    # recorded on every successful run, so a re-run keeps it
        record_boundary(ap.account_id, day, env)
    return {"added": added, "instruments_created": created, "plan_sha": plan.sha, "boundaries_recorded": len(plan.accounts),
            "waiting_rows": sum(a.waiting for a in plan.accounts)}


async def apply_method(store: PortfolioStore, person: str, aliases: H.AliasStore, source: WealthfolioSource, ref: str) -> Dict[str, Any]:
    """The person's explicit confirmation of the proposed cost-basis method of one account (`methods --apply`)."""
    ent.require_enabled()
    amap = await aliases.aliases(person)
    nid = amap.get(ref)
    if nid is None or await store.account(person, nid) is None:
        raise WfImportError("that Wealthfolio account has no alias to one of your native accounts")
    wfa = next((a for a in await source.accounts() if str(a.get("id")) == ref), None)
    m = method_of(wfa) if wfa else None
    if m is None:
        raise WfImportError("Wealthfolio does not state a cost-basis method for this account: nothing to apply")
    return await ent.set_cost_method(store, person, ent.CostMethodArgs(account_id=nid, method=m))


# ── review file ──────────────────────────────────────────────────────────────

def write_review(path: str, plan: Plan) -> None:
    """The ONE place the identifiers of the instruments waiting for a decision are written: a local file, mode 0600, on request."""
    rows = [{"handle": r.handle, "status": r.status, "rows": r.rows, "asset_id": r.local.asset_id, "isin": r.local.isin,
             "ticker": r.local.ticker, "mic": r.local.mic, "currency": r.local.currency, "name": r.local.name}
            for r in plan.review]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=1, sort_keys=True)
    os.chmod(path, 0o600)


# ── command line ────────────────────────────────────────────────────────────

def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="finance_agent.native.portfolio.wf_import", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("accounts", help="list the Wealthfolio accounts (id, currency, type, whether a cost-basis method is stated)")
    a = sub.add_parser("alias", help="map a Wealthfolio account id to a native investment account")
    a.add_argument("action", choices=["set", "list"])
    a.add_argument("--person", required=True)
    a.add_argument("ref", nargs="?")
    a.add_argument("account_id", nargs="?")
    for name in ("preview", "commit"):
        s = sub.add_parser(name)
        s.add_argument("--person", required=True)
        s.add_argument("--boundary", required=True, help="YYYY-MM-DD: history is strictly before it")
        s.add_argument("--account", action="append", default=[], help="Wealthfolio account id (repeatable)")
        s.add_argument("--create-instruments", action="store_true", help="create instruments from the exact identifiers Wealthfolio states")
        s.add_argument("--review-file", default="", help="write the instruments waiting for a decision here (mode 0600)")
        s.add_argument("--json", action="store_true")
        if name == "commit":
            s.add_argument("--expect-new", type=int)
            s.add_argument("--expect-doubtful", type=int)
    m = sub.add_parser("methods", help="show (or with --apply, confirm) the cost-basis method Wealthfolio states for an account")
    m.add_argument("--person", required=True)
    m.add_argument("--account", required=True)
    m.add_argument("--apply", action="store_true")
    return ap


async def run(argv: Sequence[str], *, source: Optional[WealthfolioSource] = None, store: Optional[PortfolioStore] = None,
              aliases: Optional[H.AliasStore] = None, env: Optional[Mapping[str, str]] = None,
              out: Callable[[str], None] = print, today: Optional[date] = None) -> int:
    ns = _parser().parse_args(list(argv))
    if not portfolio_enabled(env):
        out("refused: the native portfolio is off (FINANCE_PORTFOLIO_ENABLED needs FINANCE_NATIVE_ENABLED)")
        return 2
    close = None
    try:
        if store is None:
            from ..store import dsn_from_env
            from .store import PgPortfolioStore
            dsn = dsn_from_env(dict(env) if env is not None else None)
            if not dsn:
                out("refused: no native database configured (FINANCE_NATIVE_PG_DSN)")
                return 2
            store = PgPortfolioStore(dsn)
        await store.ensure_schema()
        if aliases is None:
            aliases = H.PgAliasStore(store._pg)                      # type: ignore[attr-defined]
        await aliases.ensure_schema()
        if ns.cmd == "alias":
            if ns.action == "list":
                for r, a in sorted((await aliases.aliases(ns.person)).items()):
                    out(f"{r}\t{a}")
                return 0
            if not ns.ref or not ns.account_id:
                out("usage: alias set --person P WEALTHFOLIO_ID NATIVE_ACCOUNT_ID")
                return 2
            if await store.account(ns.person, ns.account_id) is None:
                out("refused: that native investment account does not exist for this person")
                return 2
            await aliases.set(ns.person, ns.ref, ns.account_id)
            out("ok")
            return 0
        if source is None:
            source = RestWealthfolioSource.from_env(env)
            close = source.aclose
        if ns.cmd == "accounts":
            for a in await source.accounts():
                out(f"{a.get('id')}\t{str(a.get('currency') or '')}\t{str(a.get('accountType') or '')}\t"
                    f"method={'stated' if method_of(a) else 'not stated'}")
            return 0
        if ns.cmd == "methods":
            if ns.apply:
                res = await apply_method(store, ns.person, aliases, source, ns.account)
                out(json.dumps(res, sort_keys=True))
                return 0
            wfa = next((a for a in await source.accounts() if str(a.get("id")) == ns.account), None)
            m = method_of(wfa) if wfa else None
            out(f"proposal: {m.value}" if m else "Wealthfolio does not state a cost-basis method for this account")
            return 0 if m else 1
        boundary = Boundary.parse(ns.boundary, today or date.today())
        plan = await build_plan(source, store, aliases, ns.person, boundary, ns.account, create_instruments=ns.create_instruments, env=env)
        if ns.review_file and plan.review:
            write_review(ns.review_file, plan)
        if ns.cmd == "preview":
            out(json.dumps(plan.as_dict(), indent=2, sort_keys=True) if ns.json else
                f"new={plan.new} doubtful={plan.doubtful} present={sum(a.present for a in plan.accounts)} "
                f"waiting_rows={sum(a.waiting for a in plan.accounts)} plan_sha={plan.sha}"
                + "".join(f"\nrefused: {r}" for r in plan.refusals))
            return 0 if not plan.refusals and not plan.review else 1
        res = await commit(store, ns.person, plan, ns.expect_new, ns.expect_doubtful, env=env)
        out(f"added={res['added']} instruments_created={res['instruments_created']} waiting_rows={res['waiting_rows']} plan_sha={res['plan_sha']}")
        return 0 if not res["waiting_rows"] else 1
    except (WfImportError, SourceError, StoreError, BoundaryError, PortfolioError, OSError, ValueError) as e:
        out(f"refused: {e}" if not isinstance(e, OSError) else "refused: cannot read or write a file")
        return 2
    finally:
        if close is not None:
            await close()


def main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover - thin wrapper
    return asyncio.run(run(list(sys.argv[1:] if argv is None else argv)))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
