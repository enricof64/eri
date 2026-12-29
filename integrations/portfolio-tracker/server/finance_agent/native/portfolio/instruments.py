# SPDX-License-Identifier: MPL-2.0
"""Instruments and identifier mapping (SPEC 942.3.1, slice P3).

An instrument is the security; its identifiers (ISIN, ticker with its exchange, FIGI, a provider symbol, the id a wrapper
used) are **aliases** of it, per person. Resolution of an unknown identifier, in this order:

1. the person's own mapping (an alias already stored);
2. a listing resolver chain (`ListingResolver`: ISIN to listings through the market layer, then OpenFIGI). Network-free by
   default: `resolve` without resolvers only uses 1 and 3;
3. a manual instrument (the person types it).

**An ambiguous result is never auto-picked.** Two or more distinct listings, or a resolver that finds none, store the identifier
as `unresolved` with its candidates and return that status; the rows of an import that need it stop there (and only those
rows, 942.8.1) until `confirm` records the person's choice. ISIN check digits are validated (`core.isin_ok`) before anything
else, so a mistyped ISIN is refused instead of looked up.
"""
from __future__ import annotations

import hashlib
import re
from decimal import Decimal, InvalidOperation
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Protocol, Sequence

from ...market import core
from . import taxonomy as tx
from .store import Instrument, PortfolioError, PortfolioStore, listing_key

SCHEMES = ("isin", "ticker", "figi", "wealthfolio", "name")
_CCY = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True)
class Candidate:
    """One possible listing of an identifier."""
    symbol: str
    name: str = ""
    exchange: str = ""
    exchange_mic: str = ""
    currency: str = ""
    provider: str = ""            # the provider whose symbol this is (yahoo ...)
    kind: str = ""


class ListingResolver(Protocol):
    async def candidates(self, scheme: str, value: str) -> List[Candidate]: ...


@dataclass
class Resolution:
    status: str                   # resolved | ambiguous | unresolved | invalid
    instrument_id: str = ""
    candidates: List[Candidate] = field(default_factory=list)
    message: str = ""
    pending: Optional[Instrument] = None     # `create=False`: the instrument a commit would create (nothing was written)


def norm_value(scheme: str, value: str) -> str:
    v = (value or "").strip()
    return v.upper() if scheme in ("isin", "ticker", "figi") else v


def detect_scheme(identifier: str) -> str:
    up = (identifier or "").strip().upper()
    return "isin" if core.ISIN_RE.match(up) else "ticker"


def instrument_id(person: str, isin: str = "", ticker: str = "", exchange_mic: str = "", name: str = "") -> str:
    """A stable id from the person and the best identifier: the same security always gets the same id."""
    basis = isin.upper() or (f"{ticker.upper()}@{exchange_mic.upper()}" if ticker else f"name:{name.strip().lower()}")
    return "ins-" + hashlib.sha1(f"{person}|{basis}".encode("utf-8")).hexdigest()[:14]


async def create_instrument(store: PortfolioStore, person: str, *, currency: str, name: str = "", isin: str = "", ticker: str = "",
                            exchange_mic: str = "", figi: str = "", kind: str = "", quote_mode: str = "provider",
                            provider_symbols: Optional[Mapping[str, str]] = None, asset_class: str = "", country: str = "",
                            hint: str = "") -> Instrument:
    """Create (or complete) the person's instrument and register its identifiers as aliases. Idempotent: the same security
    twice is one instrument. Refuses a bad ISIN, an invalid currency and an identifier that already names another instrument.
    A new instrument's `kind` / `asset_class` come from the caller when it states them (a provider's quote type, an import column) and
    otherwise from the deterministic rules of `taxonomy.infer` (stored as `class_source = auto`); a generic `equity` hint is checked
    against the name too, because a wrapper's default is not a statement. The person changes them with `set_class` (`manual`)."""
    ccy = (currency or "").strip().upper()
    if not _CCY.match(ccy):
        raise PortfolioError("an instrument needs a three-letter currency")
    isin = (isin or "").strip().upper()
    if isin and not core.isin_ok(isin):
        raise PortfolioError("the ISIN looks wrong (check digit)")
    ticker = (ticker or "").strip()
    if not (isin or ticker or name.strip()):
        raise PortfolioError("an instrument needs an ISIN, a ticker or a name")
    mic = (exchange_mic or "").strip().upper()
    existing = None
    for scheme, value, m in (("isin", isin, ""), ("ticker", ticker.upper(), mic)):
        if value:
            found = await store.find_alias(person, scheme, value, m)
            if found:
                existing = await store.instrument(person, found)
                break
    if existing is not None:
        # an existing instrument KEEPS its listing, currency and kind (a second broker's row must not move what is priced): only
        # empty fields are filled; the identifiers of this call become aliases below.
        inst = replace(existing, name=existing.name or name, isin=existing.isin or isin, figi=existing.figi or figi.upper(),
                       ticker=existing.ticker or ticker, exchange_mic=existing.exchange_mic or (mic if not existing.ticker else ""),
                       provider_symbols={**dict(provider_symbols or {}), **dict(existing.provider_symbols)},
                       asset_class=existing.asset_class or asset_class, country=existing.country or country)
        if (inst.ticker, inst.exchange_mic) != (existing.ticker, existing.exchange_mic):
            inst = replace(inst, listing=listing_key(inst))
    else:
        if kind and kind != "equity" and not tx.is_kind(kind):
            raise PortfolioError("unknown instrument kind: " + " | ".join(tx.KINDS))
        if asset_class and not tx.is_asset_class(asset_class):
            raise PortfolioError("unknown asset class: " + " | ".join(tx.ASSET_CLASSES))
        if quote_mode == "manual" and not kind:
            kind = "manual"
        prop = tx.infer(name, isin or ticker, hint) if kind in ("", "equity") else None
        kind = prop.kind if prop else kind
        asset_class = asset_class or (prop.asset_class if prop else tx.default_class(kind))
        inst = Instrument(id=instrument_id(person, isin, ticker, mic, name), person=person, currency=ccy, kind=kind, name=name,
                          isin=isin, ticker=ticker, exchange_mic=mic, figi=figi.upper(), quote_mode=quote_mode,
                          provider_symbols=dict(provider_symbols or {}), asset_class=asset_class, country=country,
                          class_source=tx.SOURCE_RULE)
        inst = replace(inst, listing=listing_key(inst))
    await store.save_instrument(inst)
    for scheme, value, m in (("isin", isin, ""), ("ticker", ticker.upper(), mic), ("figi", figi.upper(), "")):
        if value:
            await _alias(store, person, inst.id, scheme, value, m)
    if ticker:                                       # a bare ticker in a statement resolves too, unless it already names another security
        await _alias(store, person, inst.id, "ticker", ticker.upper(), "", strict=False)
    for pid, sym in (provider_symbols or {}).items():
        await _alias(store, person, inst.id, f"provider:{pid}", sym, "", strict=False)
    return inst


async def _alias(store: PortfolioStore, person: str, iid: str, scheme: str, value: str, mic: str, strict: bool = True) -> None:
    cur = await store.find_alias(person, scheme, value, mic)
    if cur == iid:
        return
    if cur is not None:
        if strict:
            raise PortfolioError("this identifier already names another instrument")
        return
    await store.add_alias(person, iid, scheme, value, mic)


async def resolve(store: PortfolioStore, person: str, identifier: str, *, scheme: str = "", exchange_mic: str = "",
                  currency: str = "", name: str = "", resolvers: Sequence[ListingResolver] = (), create: bool = True
                  ) -> Resolution:
    """Resolve an identifier to the person's instrument, creating it only when the answer is unambiguous. `create=False` is a
    read-only run (an import preview): it writes nothing and reports the instrument it WOULD create in `pending`."""
    scheme = scheme or detect_scheme(identifier)
    if scheme not in SCHEMES:
        return Resolution("invalid", message="unknown identifier scheme")
    value = norm_value(scheme, identifier)
    if not value:
        return Resolution("invalid", message="empty identifier")
    if scheme == "isin" and not core.isin_ok(value):
        return Resolution("invalid", message="the ISIN looks wrong (check digit)")
    mic = exchange_mic.strip().upper()
    hit = await store.find_alias(person, scheme, value, mic) or (await store.find_alias(person, scheme, value, "") if mic else None)
    if hit:
        return Resolution("resolved", hit)
    cands: List[Candidate] = []
    for r in resolvers:
        try:
            cands = await r.candidates(scheme, value)
        except core.MarketError:
            cands = []
        if cands:
            break
    distinct = {(c.symbol, c.exchange_mic or c.exchange) for c in cands}
    if len(distinct) == 1:
        c = cands[0]
        ccy = (c.currency or currency).upper()
        if not _CCY.match(ccy):
            if create:
                await store.save_unresolved(person, scheme, value, mic, [_cand(c)])
            return Resolution("unresolved", candidates=cands, message="the trading currency is unknown: confirm the listing")
        if not create:
            inst = Instrument(id=instrument_id(person, value if scheme == "isin" else "", c.symbol, c.exchange_mic, c.name or name),
                              person=person, currency=ccy, name=c.name or name, isin=value if scheme == "isin" else "",
                              ticker=c.symbol, exchange_mic=c.exchange_mic,
                              kind=c.kind or tx.infer(c.name or name, value).kind, provider_symbols={c.provider: c.symbol} if c.provider else {})
            return Resolution("resolved", inst.id, cands, pending=replace(inst, listing=listing_key(inst)))
        inst = await create_instrument(store, person, currency=ccy, name=c.name or name, isin=value if scheme == "isin" else "",
                                       ticker=c.symbol, exchange_mic=c.exchange_mic, kind=c.kind,
                                       provider_symbols={c.provider: c.symbol} if c.provider else None)
        await store.add_alias(person, inst.id, scheme, value, mic)
        await store.clear_unresolved(person, scheme, value, mic)
        return Resolution("resolved", inst.id, cands)
    if create:
        await store.save_unresolved(person, scheme, value, mic, [_cand(c) for c in cands])
    return Resolution("ambiguous" if cands else "unresolved", candidates=cands,
                      message="several listings: choose one" if cands else "no listing found: type the instrument by hand")


def _cand(c: Candidate) -> Dict[str, Any]:
    return {"symbol": c.symbol, "name": c.name, "exchange": c.exchange, "exchange_mic": c.exchange_mic, "currency": c.currency,
            "provider": c.provider, "kind": c.kind}


async def confirm(store: PortfolioStore, person: str, scheme: str, value: str, choice: Candidate, *, exchange_mic: str = "",
                  currency: str = "") -> Instrument:
    """The person's one-tap decision for an unresolved identifier: creates the instrument and maps the identifier to it."""
    value = norm_value(scheme, value)
    mic = exchange_mic.strip().upper()
    inst = await create_instrument(store, person, currency=(choice.currency or currency), name=choice.name,
                                   isin=value if scheme == "isin" else "", ticker=choice.symbol, exchange_mic=choice.exchange_mic,
                                   kind=choice.kind, provider_symbols={choice.provider: choice.symbol} if choice.provider else None)
    await store.add_alias(person, inst.id, scheme, value, mic)
    await store.clear_unresolved(person, scheme, value, mic)
    return inst


async def map_identifier(store: PortfolioStore, person: str, instrument: str, scheme: str, value: str, exchange_mic: str = "") -> None:
    """An explicit mapping (for example the id a wrapper used) onto an instrument the person already has."""
    if scheme not in SCHEMES and not scheme.startswith("provider:"):
        raise PortfolioError("unknown identifier scheme")
    v = norm_value(scheme, value) if scheme in SCHEMES else value.strip()
    if scheme == "isin" and not core.isin_ok(v):
        raise PortfolioError("the ISIN looks wrong (check digit)")
    await store.add_alias(person, instrument, scheme, v, exchange_mic.upper())
    await store.clear_unresolved(person, scheme, v, exchange_mic.upper())


def _yahoo_kind(q: Mapping[str, Any]) -> str:
    """The kind a Yahoo search hit states (`ETF`, `MUTUALFUND`, `EQUITY`, ...); empty when it states none we know, so the rules decide."""
    return tx.infer(str(q.get("name", "")), hint=str(q.get("type", ""))).kind if q.get("type") else ""


class MarketListingResolver:
    """ISIN or ticker to listings through the market layer (Yahoo search, then OpenFIGI). Only an identifier leaves the server.
    Returns EVERY distinct symbol found: choosing is `resolve`'s job (never silently) and the person's when there are several."""

    async def candidates(self, scheme: str, value: str) -> List[Candidate]:
        from ...market import openfigi, yahoo
        out: List[Candidate] = []
        if scheme == "isin":
            try:
                res, _ = await yahoo.search(value, count=8)
                out = [Candidate(q["symbol"], q.get("name", ""), q.get("exchange", ""), provider="yahoo",
                                 kind=_yahoo_kind(q)) for q in res["quotes"]]
            except core.MarketError:
                out = []
            if not out:
                try:
                    rows, _ = await openfigi.by_isin(value)
                    out = [Candidate(r["yahoo_symbol"], r.get("name") or "", r.get("exchange_code") or "", provider="yahoo")
                           for r in rows if r.get("yahoo_symbol")]
                except core.MarketError:
                    out = []
        elif scheme == "ticker" and core.SYMBOL_RE.match(value):
            out = [Candidate(value, provider="yahoo")]
        seen, uniq = set(), []
        for c in out:
            if c.symbol not in seen:
                seen.add(c.symbol)
                uniq.append(c)
        return uniq


__all__ = ["Candidate", "ListingResolver", "Resolution", "resolve", "confirm", "create_instrument", "map_identifier",
           "instrument_id", "detect_scheme", "MarketListingResolver", "SCHEMES", "set_class", "reclassify", "Reclass", "VenuePlan",
           "plan_venue", "set_venue"]


def parse_scale(text: str) -> Decimal:
    """`percent` (a percent-quoted bond held as nominal: x0.01), `raw` (as quoted) or a plain positive decimal."""
    t = (text or "").strip().lower()
    if t in ("percent", "pct", "percent_of_nominal_to_fraction"):
        return Decimal("0.01")
    if t in ("raw", "as_quoted", ""):
        return Decimal(1)
    try:
        v = Decimal(t)
    except InvalidOperation:
        raise PortfolioError("the scale is `percent`, `raw` or a positive number") from None
    if not v.is_finite() or v <= 0 or v > 1000:
        raise PortfolioError("the scale must be a positive number up to 1000")
    return v


async def set_quote_scale(store: PortfolioStore, person: str, instrument_id: str, scale: Decimal) -> Instrument:
    """The unit of the instrument's LATEST-quote source (see `pricesync`): 0.01 for a percent-quoted bond held as nominal, 1 as
    quoted. Read-time only: no stored price changes; the accounts holding it are marked dirty (whole history) so the next
    recompute re-reads."""
    inst = await store.instrument(person, instrument_id)
    if inst is None:
        raise PortfolioError("unknown instrument")
    inst = replace(inst, quote_scale=scale)
    await store.save_instrument(inst)
    for acct in {a.account_id for a in await store.activities(person) if a.instrument == instrument_id}:
        await store.mark_dirty(person, acct, None)
    return inst


async def set_class(store: PortfolioStore, person: str, instrument_id: str, *, kind: str = "", asset_class: str = "",
                    source: str = tx.SOURCE_MANUAL) -> Instrument:
    """Set the kind and/or asset class of the person's instrument. By default the person's own choice (`manual`): no import, rule or
    reclassify run changes it afterwards. A kind alone also resets the asset class to what the kind implies unless one is given;
    an asset class alone keeps the kind. The accounts holding the instrument are NOT marked dirty: classes do not enter the lots."""
    inst = await store.instrument(person, instrument_id)
    if inst is None:
        raise PortfolioError("unknown instrument")
    if not kind and not asset_class:
        raise PortfolioError("give a kind, an asset class or both")
    if kind and not tx.is_kind(kind):
        raise PortfolioError("unknown instrument kind: " + " | ".join(tx.KINDS))
    if asset_class and not tx.is_asset_class(asset_class):
        raise PortfolioError("unknown asset class: " + " | ".join(tx.ASSET_CLASSES))
    if source not in (tx.SOURCE_RULE, tx.SOURCE_MANUAL):
        raise PortfolioError("the source of a classification is auto or manual")
    new_kind = kind or inst.kind
    new_class = asset_class or (tx.default_class(kind) if kind else inst.asset_class or tx.default_class(new_kind))
    inst = replace(inst, kind=new_kind, asset_class=new_class, class_source=source)
    await store.save_instrument(inst)
    return inst


@dataclass(frozen=True)
class Reclass:
    instrument: str
    old_kind: str
    old_class: str
    kind: str
    asset_class: str
    rule: str

    @property
    def changes(self) -> bool:
        return (self.old_kind, self.old_class) != (self.kind, self.asset_class)


async def reclassify(store: PortfolioStore, person: str, *, apply: bool = False, redo_auto: bool = False) -> List[Reclass]:
    """Propose (and with `apply` store, as `auto`) the rule-based kind and asset class of every instrument the person never classified
    (`class_source` empty; with `redo_auto` also those a rule classified before). A `manual` instrument is NEVER touched. The dry run
    (the default) writes nothing. Returns one row per instrument examined."""
    out: List[Reclass] = []
    for i in await store.instruments(person):
        if i.class_source == tx.SOURCE_MANUAL or (i.class_source == tx.SOURCE_RULE and not redo_auto):
            continue
        p = tx.infer(i.name, i.isin or i.ticker)
        r = Reclass(i.id, i.kind, i.asset_class, p.kind, p.asset_class, p.rule)
        out.append(r)
        if apply and (r.changes or i.class_source != tx.SOURCE_RULE):
            await store.save_instrument(replace(i, kind=p.kind, asset_class=p.asset_class, class_source=tx.SOURCE_RULE))
    return out


_MIC = re.compile(r"^[A-Z0-9]{4}$")


@dataclass(frozen=True)
class VenuePlan:
    """What changing an instrument's venue would move. Counts and keys only."""
    instrument: str
    old_mic: str
    new_mic: str
    old_listing: str
    new_listing: str
    prices: int
    coverage: int
    moved: Optional[Dict[str, int]] = None      # the counts the store REPORTS it moved (set after an apply)

    @property
    def changes(self) -> bool:
        return self.old_listing != self.new_listing


async def plan_venue(store: PortfolioStore, person: str, instrument_id: str, mic: str) -> "tuple[VenuePlan, Instrument]":
    """Read-only: the instrument as it would be after the change, and what the change moves. Refuses a manually quoted instrument
    (its listing is `inst:<id>`, no venue), one without a ticker (the listing would not carry the venue), and a malformed MIC."""
    inst = await store.instrument(person, instrument_id)
    if inst is None:
        raise PortfolioError("unknown instrument")
    new_mic = (mic or "").strip().upper()
    if new_mic and not _MIC.match(new_mic):
        raise PortfolioError("a venue is a four-character MIC (for example XFRA), or empty")
    if inst.quote_mode == "manual" or not inst.ticker:
        raise PortfolioError("only an instrument priced by a provider and keyed by a ticker has a venue")
    new = replace(inst, exchange_mic=new_mic)
    new = replace(new, listing=listing_key(new))
    prices = len(await store.prices(inst.listing, date.min, date.max, person))
    coverage = len(await store.coverage(inst.listing))
    return VenuePlan(inst.id, inst.exchange_mic, new_mic, inst.listing, new.listing, prices, coverage), new


async def set_venue(store: PortfolioStore, person: str, instrument_id: str, mic: str, *, apply: bool = False) -> VenuePlan:
    """Move an instrument to another venue: its price rows, coverage and ticker alias are re-keyed together with the listing, in one
    transaction, so nothing is priced twice or left under the old key. Dry run by default. Reversible: run it again with the old venue
    (the plan reports it). The holding accounts are marked dirty so the next recompute re-reads the prices. Never raw SQL."""
    plan, new = await plan_venue(store, person, instrument_id, mic)
    if not apply or not plan.changes:
        return plan
    moved = await store.move_listing(person, instrument_id, new)
    for acct in {a.account_id for a in await store.activities(person) if a.instrument == instrument_id}:
        await store.mark_dirty(person, acct, None)
    return replace(plan, moved=dict(moved))
