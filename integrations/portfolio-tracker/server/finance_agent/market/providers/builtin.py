# SPDX-License-Identifier: MPL-2.0
"""Thin registry adapters over the two providers the market layer already has (Yahoo, Finnhub).

`yahoo.py` and `finnhub.py` are not modified: the adapters call their public functions, so every existing tool and test
keeps its behaviour. Yahoo is the free default and the first in priority; it works with no key.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Dict

from .. import core, finnhub, yahoo
from ..registry import (BOND, CRYPTO, EQUITY, ETF, FUND, FX, METAL, TTL_LATEST, Capabilities, FailoverPenalty, Listing,
                        NextProvider, PriceBatch, PricePoint, QuoteProvider, D, finite_positive)

US_MICS = frozenset({"XNYS", "XNAS", "ARCX", "BATS"})
_RANGE_DAYS = (("5d", 5), ("1mo", 31), ("3mo", 92), ("6mo", 183), ("1y", 366), ("2y", 731), ("5y", 1827), ("10y", 3653))


def _yahoo_range(start: date, today: date) -> str:
    age = (today - start).days
    for name, days in _RANGE_DAYS:
        if age <= days:
            return name
    return "max"


class YahooProvider(QuoteProvider):
    """Yahoo Finance chart endpoint (unofficial, keyless). Closes are split-adjusted, not dividend-adjusted, so
    `adjusted=True` (the engine reads them back with the stored flag)."""
    id = "yahoo"
    label = "Yahoo Finance (unofficial)"
    default_priority = 10
    capabilities = Capabilities(frozenset({EQUITY, ETF, FUND, BOND, FX, CRYPTO}), latest=True, historical=True)

    def _points(self, listing: Listing, doc: Dict, pts) -> PriceBatch:
        ccy = doc.get("currency") or listing.currency or ""      # case kept: Yahoo's «GBp» means pence
        if not ccy:
            raise FailoverPenalty("Yahoo: answer without a currency")
        return PriceBatch(PricePoint(listing.key, date.fromisoformat(d), D(c), ccy, True, "yahoo", "provider")
                          for d, c in pts if finite_positive(c))

    async def quote_latest(self, listing: Listing) -> PriceBatch:
        doc, prov = await yahoo.chart(listing.symbol, "5d", "1d")
        price, mt = doc.get("price"), (doc.get("market_time") or "")[:10]
        pts = [(mt, price)] if price and mt else [(d, c) for d, c, _ in doc["points"][-1:]]
        out = self._points(listing, doc, pts)
        out.stale = prov.stale
        return out

    async def quote_range(self, listing: Listing, start: date, end: date) -> PriceBatch:
        today = datetime.now(timezone.utc).date()
        doc, prov = await yahoo.chart(listing.symbol, _yahoo_range(start, today), "1d", ttl=12 * 3600)
        out = self._points(listing, doc, [(d, c) for d, c, _ in doc["points"] if start <= date.fromisoformat(d) <= end])
        out.stale = prov.stale
        return out


class FinnhubProvider(QuoteProvider):
    """Finnhub `quote` (latest only: its candle endpoint is not in the free plan). Key: the existing
    FINANCE_FINNHUB_KEY / _FILE of the market layer, unchanged."""
    id = "finnhub"
    label = "Finnhub"
    default_priority = 40
    capabilities = Capabilities(frozenset({EQUITY, ETF}), latest=True, historical=False, markets=US_MICS, needs_key=True)
    hosts = ("finnhub.io",)

    def key(self) -> str:
        return core.env_secret("FINANCE_FINNHUB_KEY")

    async def quote_latest(self, listing: Listing) -> PriceBatch:
        if not core.SYMBOL_RE.match(listing.symbol):
            raise NextProvider("symbol not valid for Finnhub")
        key = self.need_key()
        text, prov = await core.http().fetch("finnhub", finnhub.BASE + "quote", params={"symbol": listing.symbol},
                                             ttl=TTL_LATEST, secret_headers={"X-Finnhub-Token": key})
        try:
            import json
            doc = json.loads(text)
            price, t = doc.get("c"), doc.get("t")
            if not isinstance(doc, dict):
                raise TypeError
        except (ValueError, TypeError, AttributeError):
            raise core.ProviderUnavailable("Finnhub: unreadable answer") from None
        if not price or not t:        # Finnhub answers zeros for an unknown symbol
            return PriceBatch([], stale=prov.stale)
        ccy = listing.currency or ("USD" if (not listing.mic or listing.mic.upper() in US_MICS) else "")
        if not ccy:
            raise NextProvider("currency unknown")
        day = datetime.fromtimestamp(int(t), tz=timezone.utc).date()
        p = finite_positive(price)
        return PriceBatch([PricePoint(listing.key, day, p, ccy, False, "finnhub", "provider")] if p else [], stale=prov.stale)
