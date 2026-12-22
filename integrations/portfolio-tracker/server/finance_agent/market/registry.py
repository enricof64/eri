# SPDX-License-Identifier: MPL-2.0
"""Market-data provider registry (SPEC 942.5.1), clean-room: behaviour from the spec and public provider docs only.

What it adds on top of the `market/` layer (which stays the only door to the network, through `MarketHttp`):

* :class:`QuoteProvider`: an id, :class:`Capabilities` (kinds, markets, latest, historical, needs a key), a
  priority, ``quote_latest`` / ``quote_range`` returning :class:`PricePoint`\\ s, and ``health``.
* three retry classes (:class:`Terminal`, :class:`FailoverPenalty`, :class:`NextProvider`);
* :class:`Registry`: selects by capability, orders by (preferred provider of the instrument, preferred provider of
  the kind, installer priority), resolves the symbol **per provider** (:class:`SymbolResolver`, fed by
  ``data/exchange_map.json``), reserves a call in the ledger before every call (daily cap, fail closed),
  keeps a **circuit breaker** (three consecutive failures park the provider for six hours, then one half-open probe)
  and a six-hour block after a 429;
* settings (priority, enabled, preferred provider per kind and per instrument) that P3 stores in
  ``finance.market_setting`` (:meth:`MarketSettings.from_rows`).

Keys: every keyed provider reads the person's OWN key from a host file named by ``FINANCE_PRICE_<ID>_KEY_FILE``
(:func:`key_from_file`). A key value in the environment is never read, a key never reaches a URL that is logged, a
cache key, an exception message or the ledger.

The registry never raises for a provider problem: it returns a :class:`Lookup` with ``status`` and the list of
attempts (outcomes only, no URL, no symbol list).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import time
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import core
from .budget import LedgerUnavailable, MarketLedger, MemoryMarketLedger, daily_cap, monthly_cap

log = logging.getLogger("finance-agent.market.registry")

try:    # slice P1 publishes the real types; until they are on main these stand-ins have the same fields
    from ..native.portfolio.types import FxPoint, PricePoint      # type: ignore  # noqa: F401
except ImportError:
    @dataclass(frozen=True)
    class FxPoint:                                         # type: ignore[no-redef]
        """P1's `FxPoint {base, quote, day, rate, source}`: 1 `base` = `rate` `quote`."""
        base: str
        quote: str
        day: date
        rate: Decimal
        source: str = ""

    @dataclass(frozen=True)
    class PricePoint:                                      # type: ignore[no-redef]
        """SPEC 942.15 `PricePoint {listing, day, close, currency, adjusted, source, kind}`.

        ``listing`` is the caller's opaque listing key; ``day`` a `date`; ``close`` a `Decimal`;
        ``adjusted`` True when the provider returns split-adjusted closes; ``kind`` is
        ``provider | derived | manual`` (the values of P1's `PriceKind`)."""
        listing: str
        day: date
        close: Decimal
        currency: str
        adjusted: bool = False
        source: str = ""
        kind: str = "provider"

# ── instrument kinds ─────────────────────────────────────────────────────────

EQUITY, ETF, BOND, FUND, FX, CRYPTO, METAL, RATE = "equity", "etf", "bond", "fund", "fx", "crypto", "metal", "rate"
KINDS = frozenset({EQUITY, ETF, BOND, FUND, FX, CRYPTO, METAL, RATE})

# cache TTL per kind of answer (SPEC 942.5.1 item 4)
TTL_CLOSE = 12 * 3600          # closes: 12 h
TTL_LATEST = 3600              # latest quote of a keyed provider: protects tiny free tiers
TTL_FX_PRICE = core.TTL_FX     # FX: 1 h
TTL_PROFILE = core.TTL_PROFILE  # profiles: 7 days
PARK_SECONDS = 6 * 3600
BREAKER_THRESHOLD = 3


@dataclass(frozen=True)
class Listing:
    """What a provider needs to know about an instrument: identifiers only, never a quantity or an amount."""
    key: str                                   # caller's opaque id; copied into PricePoint.listing
    symbol: str                                # canonical ticker; for FX "EUR/USD"; for a metal "gold" ...
    kind: str = EQUITY
    mic: str = ""
    isin: str = ""
    currency: str = ""                         # trading currency when known
    extra: Mapping[str, Any] = field(default_factory=dict, compare=False)   # e.g. {"symbols": {"yahoo": "X.DE"}}


@dataclass(frozen=True)
class Capabilities:
    kinds: frozenset
    latest: bool = True
    historical: bool = True
    markets: frozenset = frozenset()           # MIC list; empty = any
    needs_key: bool = False


class PriceBatch(list):
    """A list of PricePoint plus whether the data came from a stale cache entry."""
    stale: bool = False

    def __init__(self, items: Iterable = (), stale: bool = False):
        super().__init__(items)
        self.stale = stale


# ── errors with their retry class ────────────────────────────────────────────

class Terminal(core.MarketError):
    """The request is invalid for ANY provider (bad symbol, unsupported currency): stop, do not fail over."""


class FailoverPenalty(core.MarketError):
    """Rate limit, timeout, malformed answer: next provider, and the failure counts for this provider's breaker."""


class NextProvider(core.MarketError):
    """«No data for this range» / unsupported listing: next provider, no penalty."""


class AuthFailed(FailoverPenalty):
    """The provider refused the key: park it for six hours (and say nothing about the key)."""


# ── keys from host files ─────────────────────────────────────────────────────

def key_from_file(env_name: str) -> str:
    """The person's own key, from the file whose PATH is in `env_name` (a `FINANCE_PRICE_<ID>_KEY_FILE`).

    A key value in the environment is never read. Returns "" when unset, unreadable or empty; logs only the
    variable name (never the path contents). A file readable by group/other gets a warning, not a refusal (a
    container secret mount is often 0444)."""
    path = (os.environ.get(env_name) or "").strip()
    if not path:
        return ""
    try:
        st = os.stat(path)
        if st.st_mode & 0o077:
            log.warning("%s: key file is readable by group or others; chmod 0600 is expected", env_name)
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        log.warning("cannot read %s", env_name)
        return ""


def redact(text: str, *secrets: str) -> str:
    for s in secrets:
        if s and len(s) >= 4:
            text = text.replace(s, "***")
    return text


# ── provider interface ───────────────────────────────────────────────────────

class QuoteProvider:
    """Base class of a registry provider. Adapters override the two quote methods and `configured`."""
    id: str = ""
    label: str = ""
    capabilities: Capabilities = Capabilities(frozenset())
    default_priority: int = 100
    key_env: str = ""                          # FINANCE_PRICE_<ID>_KEY_FILE for a keyed provider
    enable_env: str = ""                       # FINANCE_PRICE_<ID>_ENABLED for a keyless opt-in provider
    hosts: Tuple[str, ...] = ()
    explicit_only: bool = False                # asked only when the installer chose it for the instrument or its kind
    accumulate_latest: bool = False            # its latest quote is stored once a day as a derived close by the price sync
    http_name: str = ""                        # the name this provider passes to MarketHttp.fetch ("" = its id)

    def key(self) -> str:
        return key_from_file(self.key_env) if self.key_env else ""

    def configured(self) -> bool:
        if self.capabilities.needs_key:
            return bool(self.key())
        if self.enable_env:
            return (os.environ.get(self.enable_env) or "").strip().lower() in ("1", "true", "yes", "on")
        return True

    def secret_values(self) -> Tuple[str, ...]:
        k = self.key() if self.capabilities.needs_key else ""
        return (k,) if k else ()

    def need_key(self) -> str:
        k = self.key()
        if not k:
            raise core.NotConfigured(self.label or self.id, self.key_env)
        return k

    def open_hosts(self) -> None:
        core.allow_hosts(*self.hosts)

    async def quote_latest(self, listing: Listing) -> PriceBatch:
        raise NextProvider("not supported")

    async def quote_range(self, listing: Listing, start: date, end: date) -> PriceBatch:
        raise NextProvider("not supported")

    def health(self) -> Dict[str, Any]:
        return {"id": self.id, "configured": self.configured(), "needs_key": self.capabilities.needs_key}


# ── symbols per provider ─────────────────────────────────────────────────────

DATA = Path(__file__).with_name("data") / "exchange_map.json"
ENV_EXCHANGE_MAP = "FINANCE_MARKET_EXCHANGE_MAP_FILE"
_FX_RE = re.compile(r"^([A-Za-z]{3})[/ ]?([A-Za-z]{3})$")


def split_pair(symbol: str) -> Optional[Tuple[str, str]]:
    m = _FX_RE.match((symbol or "").strip())
    return (m.group(1).upper(), m.group(2).upper()) if m else None


class SymbolResolver:
    """A canonical listing (ticker + MIC) becomes each provider's own symbol.

    `exchange_map.json` maps a MIC to a suffix per provider id; `null` means «this provider does not serve this
    market». An unknown non-empty MIC resolves to nothing (never a guess). Per-listing overrides win:
    ``listing.extra["symbols"][provider_id]``. The installer extends the map with `FINANCE_MARKET_EXCHANGE_MAP_FILE`."""

    def __init__(self, data: Optional[Mapping[str, Any]] = None):
        self.data = data if data is not None else load_exchange_map()

    def symbol(self, provider_id: str, listing: Listing) -> Optional[str]:
        over = (listing.extra.get("symbols") or {}).get(provider_id) if isinstance(listing.extra, Mapping) else None
        if over:
            return str(over)
        sym = (listing.symbol or "").strip()
        if not sym:
            return None
        if listing.kind == FX:
            pair = split_pair(sym)
            if not pair:
                return None
            tpl = (self.data.get("fx") or {}).get(provider_id)
            return tpl.format(base=pair[0], quote=pair[1]) if tpl else f"{pair[0]}/{pair[1]}"
        if listing.kind == METAL:
            return (self.data.get("metals") or {}).get(sym.lower(), sym.upper())
        mic = (listing.mic or "").strip().upper()
        if not mic:
            return sym
        mics = self.data.get("mics") or {}
        if mic not in mics:
            return None
        row = mics[mic]
        if provider_id not in row or row[provider_id] is None:
            return None
        return sym + str(row[provider_id])


def load_exchange_map(path: Optional[str] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = json.loads(DATA.read_text(encoding="utf-8"))
    extra = path or (os.environ.get(ENV_EXCHANGE_MAP) or "").strip()
    if extra:
        try:
            ext = json.loads(Path(extra).read_text(encoding="utf-8"))
            for sect in ("mics", "fx", "metals"):
                if isinstance(ext.get(sect), dict):
                    cur = out.setdefault(sect, {})
                    for k, v in ext[sect].items():
                        cur[k] = {**cur.get(k, {}), **v} if isinstance(v, dict) and isinstance(cur.get(k), dict) else v
        except (OSError, ValueError, AttributeError):
            log.warning("cannot read %s", ENV_EXCHANGE_MAP)
    return out


# ── settings ─────────────────────────────────────────────────────────────────

@dataclass
class MarketSettings:
    """Stored per installation in `finance.market_setting {scope, key, value}` (P3); here a plain object."""
    priority: Dict[str, int] = field(default_factory=dict)
    enabled: Dict[str, bool] = field(default_factory=dict)
    preferred_kind: Dict[str, str] = field(default_factory=dict)
    preferred_instrument: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_rows(cls, rows: Iterable[Tuple[str, str, str]]) -> "MarketSettings":
        s = cls()
        for scope, key, value in rows:
            if scope == "priority":
                try:
                    s.priority[key] = int(value)
                except ValueError:
                    continue
            elif scope == "enabled":
                s.enabled[key] = str(value).strip().lower() in ("1", "true", "yes", "on")
            elif scope == "kind":
                s.preferred_kind[key] = str(value)
            elif scope == "instrument":
                s.preferred_instrument[key] = str(value)
        return s

    def to_rows(self) -> List[Tuple[str, str, str]]:
        return ([("priority", k, str(v)) for k, v in sorted(self.priority.items())]
                + [("enabled", k, "1" if v else "0") for k, v in sorted(self.enabled.items())]
                + [("kind", k, v) for k, v in sorted(self.preferred_kind.items())]
                + [("instrument", k, v) for k, v in sorted(self.preferred_instrument.items())])


# ── result ───────────────────────────────────────────────────────────────────

@dataclass
class Attempt:
    provider: str
    outcome: str     # ok | empty | stale | blocked | breaker_open | cap_reached | no_symbol | rate_limited | auth | failed | terminal | unsupported


@dataclass
class Lookup:
    points: List[PricePoint]
    provider: str = ""
    status: str = "missing"        # ok | stale | missing | ledger_unavailable
    attempts: List[Attempt] = field(default_factory=list)

    @property
    def stale(self) -> bool:
        return self.status == "stale"


# ── registry ─────────────────────────────────────────────────────────────────

def _clean(points: Iterable[PricePoint]) -> List[PricePoint]:
    """Drop non-positive and non-finite closes, keep one point per day (the last), oldest first."""
    by_day: Dict[date, PricePoint] = {}
    for p in points:
        try:
            if p.close is None or not Decimal(p.close).is_finite() or Decimal(p.close) <= 0:
                continue
        except Exception:
            continue
        by_day[p.day] = p
    return [by_day[d] for d in sorted(by_day)]


class Registry:
    def __init__(self, providers: Sequence[QuoteProvider], *, ledger: Optional[MarketLedger] = None,
                 settings: Optional[MarketSettings] = None, resolver: Optional[SymbolResolver] = None,
                 clock: Callable[[], float] = time.time, threshold: int = BREAKER_THRESHOLD,
                 park_seconds: float = PARK_SECONDS):
        self.providers: Dict[str, QuoteProvider] = {p.id: p for p in providers}
        self.ledger = ledger if ledger is not None else MemoryMarketLedger()
        self.settings = settings or MarketSettings()
        self.resolver = resolver or SymbolResolver()
        self.clock, self.threshold, self.park = clock, threshold, park_seconds
        self._fails: Dict[str, int] = {}
        self._probing: set = set()
        self._locks: Dict[str, asyncio.Lock] = {}

    # selection --------------------------------------------------------------

    def priority(self, p: QuoteProvider) -> int:
        return self.settings.priority.get(p.id, p.default_priority)

    def is_enabled(self, p: QuoteProvider) -> bool:
        """An explicit setting wins; otherwise a provider is on when the person configured it (key file / enable flag).
        A provider that is not configured is never called, whatever the setting says."""
        if not p.configured():
            return False
        return self.settings.enabled.get(p.id, True)

    def candidates(self, listing: Listing, *, historical: bool) -> List[QuoteProvider]:
        out = []
        for p in self.providers.values():
            c = p.capabilities
            if listing.kind not in c.kinds or not (c.historical if historical else c.latest):
                continue
            if c.markets and listing.mic and listing.mic.upper() not in c.markets:
                continue
            if not self.is_enabled(p):
                continue
            out.append(p)
        pref_i = self.settings.preferred_instrument.get(listing.key)
        pref_k = self.settings.preferred_kind.get(listing.kind)
        out = [p for p in out if not p.explicit_only or p.id in (pref_i, pref_k)]
        out.sort(key=lambda p: (0 if p.id == pref_i else 1, 0 if p.id == pref_k else 1, self.priority(p), p.id))
        return out

    def plan(self, listing: Listing, *, historical: bool = False) -> List[str]:
        """Dry run: the order in which providers would be asked, no call made."""
        return [p.id for p in self.candidates(listing, historical=historical)]

    # breaker ----------------------------------------------------------------

    def _state(self, pid: str) -> str:
        """closed | open | half_open (the park time has passed: ONE probe is allowed)."""
        until = self.ledger.blocked_until(pid)
        if until is None:
            return "closed"
        if self.clock() < until:
            return "open"
        return "half_open"

    def breaker_state(self, pid: str) -> str:
        try:
            return self._state(pid)
        except LedgerUnavailable:
            return "unknown"

    def _success(self, pid: str) -> None:
        self._fails[pid] = 0
        self._probing.discard(pid)
        if self.ledger.blocked_until(pid) is not None:
            self.ledger.clear_block(pid)

    def _failure(self, pid: str, *, hard: bool = False) -> None:
        n = self._fails.get(pid, 0) + 1
        self._fails[pid] = n
        was_probe = pid in self._probing
        self._probing.discard(pid)
        if hard or was_probe or n >= self.threshold:   # a failed half-open probe re-opens at once
            self.ledger.block(pid, self.clock() + self.park, "breaker" if not hard else "rate_limit")

    # calls ------------------------------------------------------------------

    async def fx_range(self, base: str, quote: str, start: date, end: date) -> Lookup:
        """Daily FX observations for one pair as `FxPoint`s (1 `base` = `rate` `quote`). One request per pair, never per position."""
        lst = self._fx_listing(base, quote)
        res = await self.range(lst, start, end) if lst else Lookup([], attempts=[])
        res.points = [FxPoint(base.upper(), quote.upper(), p.day, p.close, p.source) for p in res.points]
        return res

    async def fx_latest(self, base: str, quote: str) -> Lookup:
        lst = self._fx_listing(base, quote)
        res = await self.latest(lst) if lst else Lookup([], attempts=[])
        res.points = [FxPoint(base.upper(), quote.upper(), p.day, p.close, p.source) for p in res.points]
        return res

    @staticmethod
    def _fx_listing(base: str, quote: str) -> Optional[Listing]:
        b, q = (base or "").upper(), (quote or "").upper()
        if not (re.fullmatch(r"[A-Z]{3}", b) and re.fullmatch(r"[A-Z]{3}", q)) or b == q:
            return None
        return Listing(key=f"fx:{b}{q}", symbol=f"{b}/{q}", kind=FX, currency=q)

    async def latest(self, listing: Listing, only: Optional[Callable[[QuoteProvider], bool]] = None) -> Lookup:
        """The latest quote. `only` restricts the providers asked (the price sync's daily accumulation asks only the providers
        that declare `accumulate_latest`, so a keyless default such as Yahoo is never called for it)."""
        return await self._run(listing, historical=False, call=lambda p, l: p.quote_latest(l), only=only)

    async def range(self, listing: Listing, start: date, end: date) -> Lookup:
        res = await self._run(listing, historical=True, call=lambda p, l: p.quote_range(l, start, end))
        res.points = [p for p in res.points if start <= p.day <= end]
        if not res.points and res.status in ("ok", "stale"):
            res.status = "missing"
        return res

    async def _run(self, listing: Listing, *, historical: bool, call, only: Optional[Callable[[QuoteProvider], bool]] = None) -> Lookup:
        res = Lookup([], attempts=[])
        stale_hold: Optional[Tuple[str, List[PricePoint]]] = None
        today = datetime.fromtimestamp(self.clock(), tz=timezone.utc).date().isoformat()
        for p in self.candidates(listing, historical=historical):
            if only is not None and not only(p):
                continue
            pid = p.id
            try:
                state = self._state(pid)
                if state == "open":
                    res.attempts.append(Attempt(pid, "breaker_open"))
                    continue
                if state == "half_open" and pid in self._probing:
                    res.attempts.append(Attempt(pid, "breaker_open"))
                    continue
                sym = self.resolver.symbol(pid, listing)
                if sym is None:
                    res.attempts.append(Attempt(pid, "no_symbol"))
                    continue
                lock = self._locks.setdefault(pid, asyncio.Lock())
                async with lock:
                    if not self.ledger.reserve(pid, today, daily_cap(pid), monthly_cap(pid)):
                        res.attempts.append(Attempt(pid, "cap_reached"))
                        continue
                    if state == "half_open":
                        self._probing.add(pid)
                    outcome, pts, stale = await self._one(p, replace(listing, symbol=sym), call, today)
                res.attempts.append(Attempt(pid, outcome))
                if outcome == "ok":
                    res.points, res.provider, res.status = pts, pid, "ok"
                    return res
                if outcome == "stale" and stale_hold is None:
                    stale_hold = (pid, pts)
                if outcome == "terminal":
                    break
            except LedgerUnavailable:
                log.error("market ledger unavailable: no provider call made")
                return Lookup([], status="ledger_unavailable", attempts=res.attempts)
        if stale_hold:
            res.provider, res.points, res.status = stale_hold[0], stale_hold[1], "stale"
        return res

    async def _one(self, p: QuoteProvider, listing: Listing, call, today: str) -> Tuple[str, List[PricePoint], bool]:
        pid = p.id
        h = core.http()
        hname = p.http_name or pid
        before = h.requests_by.get(hname, 0)
        outcome, pts, stale = "failed", [], False
        try:
            batch = await call(p, listing)
            pts = _clean(batch)
            stale = bool(getattr(batch, "stale", False))
            if stale:
                outcome = "stale"
                self._failure(pid)
            elif not pts:
                outcome = "empty"
                self._success(pid)          # reachable and answering: «no data» is not a failure
            else:
                outcome = "ok"
                self._success(pid)
        except core.NotConfigured:
            outcome = "unsupported"
            self._probing.discard(pid)
        except Terminal as e:
            outcome = "terminal"
            self._probing.discard(pid)
            log.info("market %s: terminal (%s)", pid, redact(type(e).__name__, *p.secret_values()))
        except NextProvider:
            outcome = "empty"
            self._success(pid)
        except core.NotFound:
            outcome = "empty"
            self._success(pid)
        except (AuthFailed, core.AuthRejected):
            outcome = "auth"
            self._failure(pid, hard=True)
        except core.RateLimited:
            outcome = "rate_limited"
            self._failure(pid, hard=True)
        except Exception as e:                    # a provider bug or a hostile answer is a penalty, never an escape
            outcome = "failed"
            self._failure(pid)
            log.info("market %s: failed (%s)", pid, type(e).__name__)
        finally:
            made = h.requests_by.get(hname, 0) - before
            self.ledger.adjust(pid, today, made - 1)         # 1 was reserved; a cache hit refunds it, a retry adds
            try:
                self.ledger.note(pid, today, outcome)
            except LedgerUnavailable:
                pass
        return outcome, pts, stale

    # status -----------------------------------------------------------------

    def status(self) -> List[Dict[str, Any]]:
        """For the operator and the agent: per provider, no secrets."""
        day = datetime.fromtimestamp(self.clock(), tz=timezone.utc).date().isoformat()
        rows = []
        for p in sorted(self.providers.values(), key=lambda x: (self.priority(x), x.id)):
            try:
                used, until = self.ledger.count(p.id, day), self.ledger.blocked_until(p.id)
            except LedgerUnavailable:
                used, until = None, None
            rows.append({"id": p.id, "label": p.label, "configured": p.configured(), "enabled": self.is_enabled(p),
                         "priority": self.priority(p), "breaker": self.breaker_state(p.id), "calls_today": used,
                         "daily_cap": daily_cap(p.id), "blocked_until": until, "needs_key": p.capabilities.needs_key})
        return rows


def D(x: Any) -> Decimal:
    """A provider number as an exact Decimal, never through binary floating point text surprises."""
    return Decimal(str(x))


def finite_positive(x: Any) -> Optional[Decimal]:
    try:
        d = D(x)
    except Exception:
        return None
    return d if d.is_finite() and d > 0 else None


def parse_day(s: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def loads_decimal(text: str) -> Any:
    """json.loads with exact decimals; a hostile nesting depth is a ValueError, not a crash."""
    try:
        return json.loads(text, parse_float=Decimal)
    except RecursionError:
        raise ValueError("nesting too deep") from None


def default_providers() -> List[QuoteProvider]:
    """The built-in set (imported lazily so the registry module itself has no provider dependency)."""
    from .providers import (alphavantage, boerse_frankfurt, builtin, custom_source, marketdata_app, metalprice,
                            ustreasury)
    out: List[QuoteProvider] = [builtin.YahooProvider(), builtin.FinnhubProvider(), alphavantage.AlphaVantage(),
                                marketdata_app.MarketDataApp(), boerse_frankfurt.BoerseFrankfurt(),
                                metalprice.MetalPrice(), ustreasury.UsTreasury()]
    out.extend(custom_source.load_custom_providers())
    return out


def build_registry(ledger: MarketLedger, settings: Optional[MarketSettings] = None) -> Registry:
    """Registry with every built-in provider. The ledger is REQUIRED (the SQLite one, or P3's Postgres one): an
    in-memory default would reset the daily caps at every restart. A provider's hosts join the allow-list only if it is
    configured."""
    provs = default_providers()
    for p in provs:
        if p.configured():
            p.open_hosts()
    return Registry(provs, ledger=ledger, settings=settings)
