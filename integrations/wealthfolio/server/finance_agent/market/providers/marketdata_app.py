# SPDX-License-Identifier: MPL-2.0
"""MarketData.app (keyed, opt-in): US equities and ETFs, daily candles.

Documentation read on 2026-12-15 (marketdata.app/docs/api/stocks/candles, /rate-limiting, /authentication):

* ``GET https://api.marketdata.app/v1/stocks/candles/D/{symbol}/`` with ``from``, ``to`` (inclusive) or ``countback``
  (mutually exclusive), ``adjustsplits``, ``adjustdividends``. Daily candles default to adjusted for both, so we send
  ``adjustsplits=false&adjustdividends=false`` (sending only one of them is an HTTP 400) and store RAW closes
  (``adjusted=False``);
* answer ``{"s": "ok", "t": [unix], "o": [], "h": [], "l": [], "c": [], "v": []}``; ``"s": "no_data"`` (optional
  ``nextTime``) when nothing matches; ``"s": "error"`` with ``errmsg``; ``t`` is midnight US Eastern of the session date;
* authentication: header ``Authorization: Bearer <token>`` (the provider recommends it over the ``token`` URL parameter
  because it keeps the token out of stored URLs: this adapter only uses the header);
* free plan, from the provider's documentation on 2026-12-15: the **Free Forever plan has 100 API credits per day**, reset
  at 9:30 Eastern; a normal successful candles answer costs 1 credit; error answers cost none; a 429 means the credit
  limit or the concurrency limit was reached and stays until the window resets. The free plan is delayed data, pricing
  endpoints only. Default cap of this adapter: **80 calls a day**.
* HTTP codes other than 400 are not described on the pages read: a 429 is handled by the market layer's backoff and
  then blocks the provider for six hours.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from .. import core
from ..registry import (EQUITY, ETF, TTL_CLOSE, TTL_LATEST, Capabilities, FailoverPenalty, Listing, NextProvider,
                        PriceBatch, PricePoint, QuoteProvider, Terminal, finite_positive, loads_decimal)

BASE = "https://api.marketdata.app/v1/stocks/candles/D/"
KEY_ENV = "FINANCE_PRICE_MARKETDATA_KEY_FILE"
US_MICS = frozenset({"XNYS", "XNAS", "ARCX", "BATS"})


class MarketDataApp(QuoteProvider):
    id = "marketdata"
    label = "MarketData.app"
    default_priority = 55
    key_env = KEY_ENV
    hosts = ("api.marketdata.app",)
    capabilities = Capabilities(frozenset({EQUITY, ETF}), latest=True, historical=True, markets=US_MICS, needs_key=True)

    async def _candles(self, listing: Listing, params: dict, ttl: float) -> PriceBatch:
        key = self.need_key()
        if not core.SYMBOL_RE.match(listing.symbol):
            raise Terminal("invalid symbol")
        params = {**params, "adjustsplits": "false", "adjustdividends": "false"}
        url = BASE + listing.symbol + "/"
        text, prov = await core.http().fetch("marketdata", url, params=params, ttl=ttl,
                                             secret_headers={"Authorization": f"Bearer {key}"}, max_bytes=2_000_000)
        try:
            doc: Any = loads_decimal(text)
            status = doc.get("s")
        except (ValueError, AttributeError):
            raise FailoverPenalty("MarketData.app: unreadable answer") from None
        if status == "no_data":
            return PriceBatch([], stale=prov.stale)
        if status != "ok":
            core.http().forget("marketdata", url, params)
            raise FailoverPenalty("MarketData.app: error answer")
        t, c = doc.get("t"), doc.get("c")
        if not isinstance(t, list) or not isinstance(c, list) or len(t) != len(c):
            raise FailoverPenalty("MarketData.app: malformed candles")
        ccy = listing.currency or "USD"
        out = []
        for ts, close in zip(t, c):
            p = finite_positive(close)
            try:
                day = datetime.fromtimestamp(int(ts), tz=timezone.utc).date()
            except (ValueError, OverflowError, OSError, TypeError):
                continue
            if p:
                out.append(PricePoint(listing.key, day, p, ccy, False, "marketdata", "provider"))
        return PriceBatch(out, stale=prov.stale)

    async def quote_latest(self, listing: Listing) -> PriceBatch:
        return await self._candles(listing, {"countback": 1}, TTL_LATEST)

    async def quote_range(self, listing: Listing, start: date, end: date) -> PriceBatch:
        return await self._candles(listing, {"from": start.isoformat(), "to": end.isoformat()}, TTL_CLOSE)
