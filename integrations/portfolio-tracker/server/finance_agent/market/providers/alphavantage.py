# SPDX-License-Identifier: MPL-2.0
"""Alpha Vantage (keyed, opt-in): daily closes of global equities/ETFs and FX.

Documentation read on 2026-12-15 (alphavantage.co/documentation, /support):

* one endpoint, ``https://www.alphavantage.co/query`` with ``function``, ``symbol``, ``outputsize``, ``datatype``,
  ``apikey``; exchange suffixes for non-US listings (``TSCO.LON``);
* ``TIME_SERIES_DAILY``: ``outputsize=compact`` (the default) returns the latest 100 data points, ``full`` (20+ years)
  **requires a premium key**; ``TIME_SERIES_DAILY_ADJUSTED`` is premium too. So this adapter asks for ``compact`` only
  and returns the points of the requested range that fall inside that window (a range older than ~100 trading days
  is answered partially: the registry moves on for the rest);
* free tier, from the provider's documentation on 2026-12-15 (support page): **25 requests per day**. The page names no
  per-minute limit (third-party summaries say 5 per minute); pacing here is 13 s per call (``core.LIMITS``). Default cap
  of this adapter: **20 calls a day** (``FINANCE_PRICE_ALPHAVANTAGE_MAX_CALLS_DAY`` overrides).

NOT confirmed from the documentation text in this session (the JSON examples are not in the text we could read, so
the shapes below follow the provider's widely published examples and are covered by hand-written fixtures only): the
keys ``Meta Data`` / ``Time Series (Daily)`` / ``Time Series FX (Daily)`` with ``"4. close"`` and the error carriers
``Error Message``, ``Information`` and ``Note``. A limit or premium message arrives as HTTP 200 with a JSON body that has no
series: it is classified, and never cached.

The key goes in the ``apikey`` query parameter (the provider offers no header): it is passed as a *secret* parameter, so it is not in
the cache key, not in ``MarketHttp.sent`` and not in any message of this module.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Dict, List, Optional

from .. import core
from ..registry import (CRYPTO, EQUITY, ETF, FX, TTL_CLOSE, AuthFailed, Capabilities, FailoverPenalty, Listing,
                        NextProvider, PriceBatch, PricePoint, QuoteProvider, Terminal, finite_positive, parse_day,
                        split_pair)

BASE = "https://www.alphavantage.co/query"
KEY_ENV = "FINANCE_PRICE_ALPHAVANTAGE_KEY_FILE"


class AlphaVantage(QuoteProvider):
    id = "alphavantage"
    label = "Alpha Vantage"
    default_priority = 50
    key_env = KEY_ENV
    hosts = ("www.alphavantage.co",)
    capabilities = Capabilities(frozenset({EQUITY, ETF, FX}), latest=True, historical=True, needs_key=True)

    async def _daily(self, listing: Listing) -> PriceBatch:
        key = self.need_key()
        if listing.kind == FX:
            pair = split_pair(listing.symbol)
            if not pair:
                raise Terminal("invalid currency pair")
            params = {"function": "FX_DAILY", "from_symbol": pair[0], "to_symbol": pair[1], "outputsize": "compact"}
            series_key, ccy = "Time Series FX (Daily)", pair[1]
        else:
            if not core.SYMBOL_RE.match(listing.symbol):
                raise Terminal("invalid symbol")
            if not listing.currency:
                raise NextProvider("trading currency unknown (the daily series carries none)")
            params = {"function": "TIME_SERIES_DAILY", "symbol": listing.symbol, "outputsize": "compact"}
            series_key, ccy = "Time Series (Daily)", listing.currency
        http = core.http()
        text, prov = await http.fetch("alphavantage", BASE, params=params, ttl=TTL_CLOSE,
                                      secret_params={"apikey": key}, max_bytes=2_000_000)
        try:
            doc = json.loads(text)
        except ValueError:
            raise FailoverPenalty("Alpha Vantage: unreadable answer") from None
        if not isinstance(doc, dict):
            http.forget("alphavantage", BASE, params)
            raise FailoverPenalty("Alpha Vantage: unexpected answer")
        series = doc.get(series_key)
        if not isinstance(series, dict):
            http.forget("alphavantage", BASE, params)           # an error body must not be served from the cache
            self._classify(doc)
        pts: List[PricePoint] = []
        for d, row in series.items():
            day = parse_day(d)
            close = finite_positive(row.get("4. close")) if isinstance(row, dict) else None
            if day and close:
                pts.append(PricePoint(listing.key, day, close, ccy, False, "alphavantage", "provider"))
        pts.sort(key=lambda p: p.day)
        return PriceBatch(pts, stale=prov.stale)

    @staticmethod
    def _classify(doc: Dict[str, Any]) -> None:
        msg = " ".join(str(doc.get(k) or "") for k in ("Information", "Note", "Error Message")).lower()
        if "apikey" in msg and ("invalid" in msg or "missing" in msg):
            raise AuthFailed("Alpha Vantage refused the key")
        if any(w in msg for w in ("rate limit", "requests per day", "call frequency", "per minute", "per day")):
            raise core.RateLimited("Alpha Vantage: rate limit reached")
        if "premium" in msg:
            raise NextProvider("Alpha Vantage: premium-only request")
        if doc.get("Error Message"):
            raise NextProvider("Alpha Vantage: unknown symbol")
        raise FailoverPenalty("Alpha Vantage: answer without a series (format changed?)")

    async def quote_latest(self, listing: Listing) -> PriceBatch:
        b = await self._daily(listing)
        return PriceBatch(b[-1:], stale=b.stale)

    async def quote_range(self, listing: Listing, start: date, end: date) -> PriceBatch:
        b = await self._daily(listing)
        return PriceBatch([p for p in b if start <= p.day <= end], stale=b.stale)
