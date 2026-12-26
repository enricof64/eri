# SPDX-License-Identifier: MPL-2.0
"""The price and FX data layer of the native portfolio (SPEC 942.5, slice P3).

What it does, in the order of the spec's fallback list (942.5 «Provider fallback order»):

1. a **manual quote** of the person (kind `manual`) wins over a provider quote of the same day and, dated later than the last
   provider quote, is the latest price; an instrument with `quote_mode = manual` never reaches a provider;
2. the installer's providers through the **registry** (`market/registry.py`: priority, per-kind and per-instrument choice,
   breaker, daily cap in the ledger, fail closed). FX prefers the **ECB** (free, keyless, official: `ECBProvider` below),
   Yahoo and Alpha Vantage stay as fallbacks;
3. the stored history and the registry's stale cache answer (`stale`: stored, but never marked as covered);
4. nothing: the engine reports `missing`, never zero.

**Backfill by range.** One request per listing per run, never per day; the span asked is the bounding span of what the
`finance.price_coverage` rows do not yet cover, so a range already held is not requested again and a delisted instrument that
answered «no data» is not asked every day. Coverage is written ONLY for an `ok` answer or for a genuine «no data» (every
provider answered empty); never for a cap, an open breaker, a failure, a stale answer or an unreadable ledger, so one capped
day cannot mark a listing as permanently empty. `dry_run` plans and calls nothing.

**Unadjusted prices.** The engine reads quantities as traded, so it refuses adjusted closes (`adjusted_mix`). Providers such as
Yahoo return split-ADJUSTED closes. The rows are stored exactly as received (flag and fetch time kept) and read back at the
as-traded level here: `close x product of the ratios of the splits S with row.day < S.day <= row.fetched_at.date()` (a row
fetched before a split is already at the raw level for it). The split history is the person's recorded SPLIT activities
(deduplicated per instrument, day and ratio: the same split recorded in two accounts counts once) plus explicit
`finance.split_event` rows. A one-day move above the threshold (`FINANCE_PORTFOLIO_SUSPECT_PCT`, default 40), compared on that
basis and across any recorded split, is **kept and flagged `suspect`**, never used to rewrite history: a recorded split does not
trip it, an unrecorded one does. The flag is computed AT READ TIME from the reader's own split history (the stored rows are shared
market data: a flag written by whoever ran the sync would be wrong for everybody who recorded a different split history).

**Latest quote, accumulated daily (opt-in).** A provider that declares `accumulate_latest` and is switched on (today only Boerse
Frankfurt with its LATEST url) is asked, once per run, for the latest price of every instrument that is still held, has no official
close in the last `LATEST_LOOKBACK_DAYS` (a manual or imported row does not count, except a manual quote for today), and is not `quote_mode = manual`. The answer is stored as that
EXCHANGE-LOCAL day's close, kind `derived`, source `<provider>_latest` (never `provider`): one row per (listing, day), so a second
run of the same day refreshes the same row, and a day that already has a manual or provider close is left alone. The row is stored AS
RECEIVED (a bond's percent price stays a percent); the instrument's `quote_scale` (0.01 = percent of nominal to a fraction, 1 = as
quoted) is applied when the book is read, to the `*_latest` rows only, so correcting a wrong scale needs no data repair and the shared
market row never depends on how one person holds the position. The engine's carried-forward rule is untouched.

Only identifiers, currency codes and date ranges leave the server (SPEC 942.12): a request is built from a `Listing` and two dates.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from ...market import core, ecb
from ...market.budget import LedgerUnavailable, MarketLedger
from ...market.registry import (BOND, CRYPTO, EQUITY, ETF, FUND, FX, METAL, Capabilities, Listing, MarketSettings, NextProvider,
                                PriceBatch, QuoteProvider, Registry, build_registry)
from ...market.registry import PricePoint as RegPricePoint
from .store import (CoverageRow, Instrument, PortfolioStore, StoredFx, StoredPrice, merge_coverage, utcnow)
from .types import (ActivityType, FxPoint, PriceKind, PricePoint, ONE)
from .valuation import InMemoryFx, InMemoryPrices

log = logging.getLogger("finance-agent.portfolio.pricesync")

SUSPECT_PCT_ENV = "FINANCE_PORTFOLIO_SUSPECT_PCT"
DEFAULT_SUSPECT_PCT = Decimal(40)
LATEST_SUFFIX = "_latest"           # source of a stored latest quote: `<provider id>_latest`, kind derived
LATEST_LOOKBACK_DAYS = 7            # a provider close this recent means the latest endpoint is not needed
LEAD_DAYS = 7                       # the first request starts a week before the first activity (prices of the day before)
_KIND = {"equity": EQUITY, "etf": ETF, "fund": FUND, "bond": BOND, "crypto": CRYPTO, "metal": METAL, "cash_equivalent": FUND}


def suspect_threshold(env: Optional[Mapping[str, str]] = None) -> Decimal:
    e = os.environ if env is None else env
    raw = (e.get("FINANCE_PORTFOLIO_SUSPECT_PCT") or "").strip()
    try:
        v = Decimal(raw)
    except Exception:  # noqa: BLE001
        return DEFAULT_SUSPECT_PCT
    return v if v.is_finite() and v > 0 else DEFAULT_SUSPECT_PCT


# ── ECB as a registry provider for FX ────────────────────────────────────────

class ECBProvider(QuoteProvider):
    """ECB euro reference rates (SPEC 942.5.1, coordinator decision): free, keyless, official. FX only. Priority 5, so FX asks
    it before Yahoo (10). The ECB publishes euro crosses: any pair is derived from the two EUR legs, in `Decimal` (never through
    `ecb.cross`, which divides floats). A currency the ECB does not publish is `NextProvider` (no penalty): Yahoo answers it."""
    id = "ecb"
    label = "ECB reference rates"
    default_priority = 5
    capabilities = Capabilities(frozenset({FX}), latest=True, historical=True)
    http_name = "ecb"

    @staticmethod
    def _pair(listing: Listing) -> Tuple[str, str]:
        parts = (listing.symbol or "").upper().replace(" ", "/").split("/")
        if len(parts) != 2 or not all(len(p) == 3 and p.isalpha() for p in parts):
            raise NextProvider("not a currency pair")
        return parts[0], parts[1]

    async def _legs(self, base: str, quote: str, start: str, last: int) -> Tuple[Dict[str, Decimal], Dict[str, Decimal], bool]:
        stale = False
        try:
            b: Dict[str, Decimal] = {}
            q: Dict[str, Decimal] = {}
            if base != "EUR":
                rows, prov = await ecb.eur_rate(base, last, start)
                b, stale = {d: Decimal(str(v)) for d, v in rows}, stale or prov.stale
            if quote != "EUR":
                rows, prov = await ecb.eur_rate(quote, last, start)
                q, stale = {d: Decimal(str(v)) for d, v in rows}, stale or prov.stale
        except core.NotFound:
            raise NextProvider("the ECB does not publish this currency") from None
        except core.MarketError as e:
            if isinstance(e, (core.NotConfigured, core.RateLimited, core.AuthRejected, core.ProviderUnavailable)):
                raise
            raise NextProvider("ECB: no data") from None
        return b, q, stale

    @staticmethod
    def _combine(base: str, quote: str, b: Dict[str, Decimal], q: Dict[str, Decimal]) -> List[Tuple[str, Decimal]]:
        out: List[Tuple[str, Decimal]] = []
        if base == "EUR":
            out = [(d, v) for d, v in q.items()]
        elif quote == "EUR":
            out = [(d, ONE / v) for d, v in b.items() if v]
        else:
            out = [(d, q[d] / v) for d, v in b.items() if v and d in q]
        return sorted((d, r.quantize(Decimal("1e-12"))) for d, r in out if r > 0)

    def _batch(self, listing: Listing, rows: List[Tuple[str, Decimal]], stale: bool) -> PriceBatch:
        _, quote = self._pair(listing)
        out = PriceBatch((RegPricePoint(listing.key, date.fromisoformat(d), r, quote, False, "ecb", "provider")
                          for d, r in rows if len(d) == 10), stale=stale)
        return out

    async def quote_latest(self, listing: Listing) -> PriceBatch:
        base, quote = self._pair(listing)
        b, q, stale = await self._legs(base, quote, "", 4)
        return self._batch(listing, self._combine(base, quote, b, q)[-1:], stale)

    async def quote_range(self, listing: Listing, start: date, end: date) -> PriceBatch:
        base, quote = self._pair(listing)
        b, q, stale = await self._legs(base, quote, start.isoformat(), 0)
        rows = [(d, r) for d, r in self._combine(base, quote, b, q) if start.isoformat() <= d <= end.isoformat()]
        return self._batch(listing, rows, stale)


def build_pricing_registry(ledger: MarketLedger, settings: Optional[MarketSettings] = None,
                           extra: Sequence[QuoteProvider] = ()) -> Registry:
    """The registry the portfolio uses: every built-in provider plus the ECB for FX, FX preferring the ECB (an explicit
    per-kind setting of the installer wins). The ledger is REQUIRED (Postgres: `PgMarketLedger`)."""
    if ledger is None:
        raise ValueError("a market ledger is required: an in-memory default would reset the daily caps at every restart")
    st = settings or MarketSettings()
    st.preferred_kind.setdefault(FX, "ecb")
    reg = build_registry(ledger, st)
    for p in [ECBProvider(), *extra]:
        reg.providers.setdefault(p.id, p)
        if p.configured():
            p.open_hosts()
    return reg


# ── split history and unadjusted prices ──────────────────────────────────────

async def split_history(store: PortfolioStore, person: str, instruments: Optional[Sequence[str]] = None
                        ) -> Dict[str, List[Tuple[date, Decimal]]]:
    """instrument -> [(day, ratio)] oldest first. Recorded SPLIT activities (non-voided, non-superseded) plus explicit events;
    the same (instrument, day) recorded twice counts ONCE (an explicit event wins over an activity)."""
    from .lots import effective
    found: Dict[Tuple[str, date], Decimal] = {}
    for a in effective(await store.activities(person)):
        if a.type == ActivityType.SPLIT and a.instrument and a.split_ratio and a.split_ratio > 0:
            if instruments is None or a.instrument in instruments:
                found.setdefault((a.instrument, a.day), a.split_ratio)
    for s in await store.split_events(person, instruments):
        found[(s.instrument, s.day)] = s.ratio
    out: Dict[str, List[Tuple[date, Decimal]]] = {}
    for (inst, day), ratio in sorted(found.items()):
        out.setdefault(inst, []).append((day, ratio))
    return out


def unadjust(p: StoredPrice, splits: Sequence[Tuple[date, Decimal]]) -> Decimal:
    """The as-traded close of a stored row. Only a row flagged `adjusted` changes, by the splits that came AFTER its day and
    were already known to the provider when the row was fetched."""
    pt = p.point
    if not pt.adjusted:
        return pt.close
    fetched = p.fetched_at.date() if isinstance(p.fetched_at, datetime) else p.fetched_at
    f = ONE
    for day, ratio in splits:
        if pt.day < day <= fetched:
            f *= ratio
    return pt.close * f


def flag_suspect(rows: Sequence[StoredPrice], splits: Sequence[Tuple[date, Decimal]], previous: Optional[StoredPrice] = None,
                 threshold: Optional[Decimal] = None) -> List[StoredPrice]:
    """Mark a row `suspect` when its as-traded close moved more than the threshold against the previous day's, comparing both
    on the unadjusted basis. Kept, flagged, never altered."""
    thr = (suspect_threshold() if threshold is None else threshold) / Decimal(100)
    out: List[StoredPrice] = []
    prev_val: Optional[Decimal] = unadjust(previous, splits) if previous is not None else None
    prev_day: Optional[date] = previous.point.day if previous is not None else None
    for r in sorted(rows, key=lambda r: r.point.day):
        v = unadjust(r, splits)
        flagged = r.suspect
        if prev_val and prev_val > 0 and prev_day is not None:
            f = ONE
            for sday, ratio in splits:                   # a recorded split on the way is a RECORDED change of level, not a move
                if prev_day < sday <= r.point.day:
                    f *= ratio
            if abs(v * f / prev_val - 1) > thr:
                flagged = True
        out.append(replace(r, suspect=flagged))
        prev_val, prev_day = v, r.point.day
    return out


def is_latest_row(p: StoredPrice) -> bool:
    return p.point.kind == PriceKind.DERIVED and p.point.source.endswith(LATEST_SUFFIX)


def scaled(p: StoredPrice, scale: Decimal) -> StoredPrice:
    """A latest-quote row in the instrument's unit (`quote_scale`); every other row, and scale 1, is returned unchanged."""
    if scale == ONE or not is_latest_row(p):
        return p
    return replace(p, point=replace(p.point, close=(p.point.close * scale).quantize(Decimal("1e-8"))))


# ── the books the engine reads (synchronous, preloaded) ──────────────────────

@dataclass
class Book:
    """Preloaded, in-memory sources for the pure engine, plus what the person must be told."""
    prices: InMemoryPrices
    fx: InMemoryFx
    suspect: List[Tuple[str, date]] = field(default_factory=list)       # (instrument, day): kept, flagged
    no_price: List[str] = field(default_factory=list)                   # instruments with no stored price at all
    manual: List[str] = field(default_factory=list)                     # instruments priced by hand


async def load_book(store: PortfolioStore, person: str, instruments: Optional[Sequence[Instrument]] = None,
                    start: Optional[date] = None, end: Optional[date] = None, currencies: Iterable[str] = (),
                    base: str = "EUR") -> Book:
    """Read prices (unadjusted, manual wins per day) and FX from the store into the engine's sources. The engine's key is the
    instrument id; `PricePoint.listing` is rewritten to it."""
    insts = list(instruments) if instruments is not None else await store.instruments(person)
    start, end = start or date(1990, 1, 1), end or date(2999, 12, 31)
    splits = await split_history(store, person, [i.id for i in insts])
    pts: List[PricePoint] = []
    suspect: List[Tuple[str, date]] = []
    no_price: List[str] = []
    manual: List[str] = []
    for i in insts:
        rows = await store.prices(i.listing, start, end, person)
        before = await store.last_price_before(i.listing, start, person) if start > date(1990, 1, 1) else None
        if before is not None:
            rows = [before, *rows]
        rows = [scaled(r, i.quote_scale) for r in rows]
        if not rows:
            no_price.append(i.id)
            continue
        if i.quote_mode == "manual":
            manual.append(i.id)
        by_day: Dict[date, StoredPrice] = {}
        for r in rows:                                   # manual > provider > derived, one point per day
            cur = by_day.get(r.point.day)
            if cur is None or _rank(r) < _rank(cur):
                by_day[r.point.day] = r
        sp = splits.get(i.id, ())
        # provider closes only: a manual quote is the person's own word, not a data error to flag
        series = [by_day[d] for d in sorted(by_day)]
        flagged = flag_suspect([r for r in series if r.point.kind != PriceKind.MANUAL], sp)
        bad = {r.point.day for r in flagged if r.suspect}
        for r in series:
            pts.append(PricePoint(i.id, r.point.day, unadjust(r, sp), r.point.currency, False, r.point.source, r.point.kind))
            if r.point.day in bad:
                suspect.append((i.id, r.point.day))
    fx_pts: List[FxPoint] = []
    for ccy in sorted({c.upper() for c in currencies if c} - {base.upper()}):
        for sf in await store.fx(base.upper(), ccy, start, end, person):
            fx_pts.append(sf.point)
    return Book(InMemoryPrices(pts), InMemoryFx(fx_pts), sorted(set(suspect)), no_price, manual)


def _rank(r: StoredPrice) -> int:
    return {PriceKind.MANUAL: 0, PriceKind.PROVIDER: 1, PriceKind.DERIVED: 2}.get(r.point.kind, 3)


# ── the sync ─────────────────────────────────────────────────────────────────

@dataclass
class Planned:
    """One planned request: identifiers and dates only (never a quantity, an amount or a person)."""
    key: str
    kind: str
    start: date
    end: date
    providers: Tuple[str, ...]


@dataclass
class Outcome:
    key: str
    status: str          # ok | no_data | deferred | stale | failed | unsupported | no_provider | skipped
    points: int = 0
    provider: str = ""
    detail: str = ""


@dataclass
class SyncReport:
    dry_run: bool
    planned: List[Planned] = field(default_factory=list)
    outcomes: List[Outcome] = field(default_factory=list)
    requests: int = 0
    aborted: str = ""    # "" | ledger_unavailable

    def count(self, status: str) -> int:
        return sum(1 for o in self.outcomes if o.status == status)


def _sub(start: date, end: date, cov: Sequence[Tuple[date, date, str]]) -> List[Tuple[date, date]]:
    """[start, end] minus the covered intervals."""
    gaps: List[Tuple[date, date]] = []
    cur = start
    for a, b, _ in sorted(cov):
        if b < cur:
            continue
        if a > end:
            break
        if a > cur:
            gaps.append((cur, min(a - timedelta(days=1), end)))
        cur = max(cur, b + timedelta(days=1))
        if cur > end:
            break
    if cur <= end:
        gaps.append((cur, end))
    return gaps


class PriceSync:
    """Backfill and incremental sync of prices and FX for one person's portfolio, through the registry and its ledger."""

    def __init__(self, store: PortfolioStore, registry: Registry, *, clock: Callable[[], datetime] = utcnow,
                 threshold: Optional[Decimal] = None):
        self.store, self.registry, self.clock, self.threshold = store, registry, clock, threshold

    # what is needed ---------------------------------------------------------

    async def _first_days(self, person: str) -> Tuple[Dict[str, date], Dict[str, date], Dict[str, str]]:
        """instrument -> first activity day; currency -> first day it matters; and the account base currencies."""
        first: Dict[str, date] = {}
        ccy: Dict[str, date] = {}
        for a in await self.store.activities(person):
            if a.voided:
                continue
            if a.instrument:
                first[a.instrument] = min(first.get(a.instrument, a.day), a.day)
            if a.currency:
                ccy[a.currency.upper()] = min(ccy.get(a.currency.upper(), a.day), a.day)
        for i in await self.store.instruments(person):                      # a listing priced in another currency needs its rate too
            if i.id in first and i.currency:
                ccy[i.currency.upper()] = min(ccy.get(i.currency.upper(), first[i.id]), first[i.id])
        bases = {x.account_id: x.base_currency for x in await self.store.accounts(person)}
        return first, ccy, bases

    @staticmethod
    def listing_of(i: Instrument) -> Listing:
        return Listing(key=i.listing, symbol=i.ticker or i.isin, kind=_KIND.get(i.kind, EQUITY), mic=i.exchange_mic, isin=i.isin,
                       currency=i.currency, extra={"symbols": dict(i.provider_symbols)})

    async def plan(self, person: str, today: Optional[date] = None) -> List[Planned]:
        """The requests a run would make: no call, no ledger write."""
        today = today or self.clock().date()
        first, ccy, bases = await self._first_days(person)
        out: List[Planned] = []
        seen: set = set()
        for i in await self.store.instruments(person):
            if i.quote_mode == "manual" or i.id not in first or i.listing in seen:
                continue
            seen.add(i.listing)
            gap = await self._gap(i.listing, first[i.id] - timedelta(days=LEAD_DAYS), today)
            if gap:
                lst = self.listing_of(i)
                out.append(Planned(i.listing, "price", gap[0], gap[1], tuple(self.registry.plan(lst, historical=True))))
        for base in sorted({b.upper() for b in bases.values()} or {"EUR"}):
            for c in sorted(ccy):
                if c == base:
                    continue
                key = f"fx:{base}{c}"
                gap = await self._gap(key, ccy[c] - timedelta(days=LEAD_DAYS), today)
                if gap:
                    lst = self.registry._fx_listing(base, c)
                    out.append(Planned(key, "fx", gap[0], gap[1], tuple(self.registry.plan(lst, historical=True)) if lst else ()))
        # fairness under a small daily cap: what was covered least recently goes first, so a never-covered listing is not starved
        # forever by listings that only need their one incremental day
        last = {pl.key: max((c.to_day for c in await self.store.coverage(pl.key)), default=date.min) for pl in out}
        out.sort(key=lambda pl: (last[pl.key], pl.key))
        return out

    async def _open_instruments(self, person: str) -> set:
        """Ids of the instruments still held: the net of their BUY/TRANSFER_IN and SELL/TRANSFER_OUT quantities is not zero (a split
        changes the unit, not whether something is held, so it is ignored here). A sold-out or matured position is not polled forever."""
        from .lots import effective
        net: Dict[str, Decimal] = {}
        for a in effective(await self.store.activities(person)):
            if not a.instrument:
                continue
            if a.type in (ActivityType.BUY, ActivityType.TRANSFER_IN):
                net[a.instrument] = net.get(a.instrument, Decimal(0)) + a.quantity
            elif a.type in (ActivityType.SELL, ActivityType.TRANSFER_OUT):
                net[a.instrument] = net.get(a.instrument, Decimal(0)) - a.quantity
        return {k for k, v in net.items() if v != 0}

    @staticmethod
    def _accumulating(p: QuoteProvider) -> bool:
        return bool(getattr(p, "accumulate_latest", False))

    async def plan_latest(self, person: str, today: Optional[date] = None) -> List[Tuple[Instrument, Planned]]:
        """The latest-quote requests a run would make (no call, no ledger write). Empty unless an accumulating provider is on."""
        today = today or self.clock().date()
        held = await self._open_instruments(person)
        out: List[Tuple[Instrument, Planned]] = []
        seen: set = set()
        for i in await self.store.instruments(person):
            if i.quote_mode == "manual" or i.id not in held or i.listing in seen:
                continue
            lst = self.listing_of(i)
            provs = tuple(p.id for p in self.registry.candidates(lst, historical=False) if self._accumulating(p))
            if not provs:
                continue
            recent = await self.store.prices(i.listing, today - timedelta(days=LATEST_LOOKBACK_DAYS), today, person)
            # a PROVIDER close in the look-back means a real history source feeds the listing: nothing to accumulate. Manual and
            # imported rows do NOT block it (a CSV backfill up to yesterday is exactly when accumulation must start); only a
            # manual quote for today itself does (the write guard of `_settle_latest` protects the other days)
            if any(r.point.kind == PriceKind.PROVIDER or (r.point.kind == PriceKind.MANUAL and r.point.day == today) for r in recent):
                continue
            seen.add(i.listing)
            out.append((i, Planned(i.listing, "latest", today, today, provs)))
        out.sort(key=lambda t: t[1].key)
        return out

    async def _gap(self, key: str, start: date, end: date) -> Optional[Tuple[date, date]]:
        """The bounding span of what the coverage rows do not hold: ONE request per listing, never one per day."""
        gaps = _sub(start, end, merge_coverage(await self.store.coverage(key)))
        return (gaps[0][0], gaps[-1][1]) if gaps else None

    # the run ----------------------------------------------------------------

    async def run(self, person: str, today: Optional[date] = None, dry_run: bool = False,
                  max_requests: Optional[int] = None) -> SyncReport:
        """Backfill what the coverage rows do not hold. Fails closed: with an unreadable ledger nothing is requested."""
        today = today or self.clock().date()
        rep = SyncReport(dry_run=dry_run)
        rep.planned = await self.plan(person, today)
        latest = await self.plan_latest(person, today)
        if dry_run:
            rep.planned.extend(pl for _, pl in latest)
            return rep
        try:
            self.registry.ledger.count("probe", today.isoformat())            # fail closed BEFORE any request
        except LedgerUnavailable:
            rep.aborted = "ledger_unavailable"
            return rep
        by_key = {i.listing: i for i in await self.store.instruments(person)}
        for pl in rep.planned:
            if max_requests is not None and rep.requests >= max_requests:
                rep.outcomes.append(Outcome(pl.key, "deferred", detail="run limit"))
                continue
            if pl.kind == "price":
                inst = by_key[pl.key]
                res = await self.registry.range(self.listing_of(inst), pl.start, pl.end)
            else:
                b, q = pl.key[3:6], pl.key[6:9]
                res = await self.registry.fx_range(b, q, pl.start, pl.end)
            if res.status == "ledger_unavailable":
                rep.aborted = "ledger_unavailable"
                return rep
            wire = [a for a in res.attempts if a.outcome not in ("cap_reached", "breaker_open", "no_symbol", "blocked")]
            rep.requests += len(wire)
            out = await self._settle(pl, res, today)
            rep.outcomes.append(out)
        for inst, pl in latest:
            if max_requests is not None and rep.requests >= max_requests:
                rep.outcomes.append(Outcome(pl.key, "deferred", detail="run limit"))
                continue
            res = await self.registry.latest(self.listing_of(inst), only=self._accumulating)
            if res.status == "ledger_unavailable":
                rep.aborted = "ledger_unavailable"
                return rep
            rep.requests += len([a for a in res.attempts if a.outcome not in ("cap_reached", "breaker_open", "no_symbol", "blocked")])
            rep.outcomes.append(await self._settle_latest(person, inst, res))
        return rep

    async def _settle_latest(self, person: str, inst: Instrument, res) -> Outcome:
        """Store the answer as ONE derived row of the exchange-local day it is dated; never over an official or manual close."""
        key = inst.listing
        outcomes = {a.outcome for a in res.attempts}
        if res.points and res.status == "ok":
            p = res.points[0]
            src = (p.source or res.provider) + ("" if (p.source or res.provider).endswith(LATEST_SUFFIX) else LATEST_SUFFIX)
            if any(not is_latest_row(r) for r in await self.store.prices(key, p.day, p.day, person)):
                return Outcome(key, "skipped", provider=res.provider, detail="an official or manual close exists for that day")
            now = self.clock()
            await self.store.put_prices([StoredPrice(PricePoint(key, p.day, p.close, p.currency, False, src, PriceKind.DERIVED), now)])
            from .entry import touch_instrument            # lazy: entry imports the store layer, not the other way round
            await touch_instrument(self.store, person, inst.id, p.day)
            return Outcome(key, "ok", 1, res.provider)
        if res.points:
            return Outcome(key, "stale", len(res.points), res.provider, "served from a stale cache: asked again next run")
        if not res.attempts:
            return Outcome(key, "no_provider", detail="no accumulating provider is enabled for this listing")
        if outcomes <= {"empty", "ok"}:
            return Outcome(key, "no_data")
        if outcomes <= {"cap_reached", "breaker_open", "blocked", "rate_limited"}:
            return Outcome(key, "deferred", detail=",".join(sorted(outcomes)))
        if outcomes <= {"no_symbol", "unsupported"}:
            return Outcome(key, "unsupported", detail=",".join(sorted(outcomes)))
        return Outcome(key, "failed", detail=",".join(sorted(outcomes)))

    async def _settle(self, pl: Planned, res, today: date) -> Outcome:
        now = self.clock()
        outcomes = {a.outcome for a in res.attempts}
        cov_to = min(pl.end, today - timedelta(days=1))
        if res.points:
            if res.status != "ok":
                # a stale cache answer is NOT stored: its fetch time would say «now» for closes that predate it (the unadjusted
                # rule reads the fetch time), and what it holds was stored when it was first fetched anyway
                return Outcome(pl.key, "stale", len(res.points), res.provider, "served from a stale cache: asked again next run")
            if pl.kind == "price":
                await self.store.put_prices([StoredPrice(replace(p, listing=pl.key, kind=PriceKind(p.kind)), now) for p in res.points])
            else:
                await self.store.put_fx([StoredFx(FxPoint(p.base, p.quote, p.day, p.rate, p.source), now) for p in res.points])
            if cov_to >= pl.start:
                await self.store.add_coverage(CoverageRow(pl.key, pl.start, cov_to, res.provider, "ok", now))
            return Outcome(pl.key, "ok", len(res.points), res.provider)
        if not res.attempts:
            return Outcome(pl.key, "no_provider", detail="no enabled provider serves this listing")
        if outcomes and outcomes <= {"empty", "ok"}:        # answered, nothing in THIS range (a weekend, a delisting)
            if cov_to >= pl.start:
                await self.store.add_coverage(CoverageRow(pl.key, pl.start, cov_to, "", "no_data", now))
            return Outcome(pl.key, "no_data")
        if outcomes <= {"cap_reached", "breaker_open", "blocked", "rate_limited"}:
            return Outcome(pl.key, "deferred", detail=",".join(sorted(outcomes)))
        if outcomes <= {"no_symbol", "unsupported"}:
            return Outcome(pl.key, "unsupported", detail=",".join(sorted(outcomes)))
        return Outcome(pl.key, "failed", detail=",".join(sorted(outcomes)))


__all__ = ["ECBProvider", "build_pricing_registry", "split_history", "unadjust", "flag_suspect", "load_book", "Book", "PriceSync",
           "SyncReport", "Outcome", "Planned", "scaled", "is_latest_row", "LATEST_SUFFIX", "suspect_threshold", "DEFAULT_SUSPECT_PCT"]
