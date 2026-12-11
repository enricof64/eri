# SPDX-License-Identifier: AGPL-3.0-only
"""Yahoo Finance (unofficial, keyless, best effort).

Verified live 2026-12-11 from the host: `v8/finance/chart` (price, history,
dividends, splits, currency, exchange) and `v1/finance/search` (name/ISIN/ticker
search + a few news items) answer without a key or cookie. `v10/quoteSummary`
answers 401 «Invalid Crumb» (needs a cookie+crumb dance): NOT used. The
endpoints can change or be blocked at any time: every caller has to treat this
provider as best effort.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from . import core

CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"
SEARCH = "https://query2.finance.yahoo.com/v1/finance/search"

RANGES = ("1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max")
INTERVALS = ("1d", "1wk", "1mo")
PROVIDER = "Yahoo Finance (unofficial)"


def _day(ts: Any) -> str:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).date().isoformat()


async def chart(symbol: str, rng: str = "1mo", interval: str = "1d", events: bool = False,
                ttl: Optional[float] = None) -> Tuple[Dict[str, Any], core.Provenance]:
    if not core.SYMBOL_RE.match(symbol or ""):
        raise core.MarketError(f"invalid symbol {symbol!r}")
    if rng not in RANGES or interval not in INTERVALS:
        raise core.MarketError("invalid range/interval")
    params = {"range": rng, "interval": interval, "includeAdjustedClose": "true"}
    if events:
        params["events"] = "div,split"
    try:
        text, prov = await core.http().fetch("yahoo", CHART + symbol, params=params,
                                             ttl=ttl or (core.TTL_QUOTE if rng in ("1d", "5d") else core.TTL_DAILY))
    except core.NotFound:
        raise core.NotFound(f"Yahoo Finance: no data for symbol {symbol!r}") from None
    prov.provider = PROVIDER
    try:
        doc = json.loads(text)
        res = (doc.get("chart") or {}).get("result")
        if not res:
            err = ((doc.get("chart") or {}).get("error") or {}).get("description") or "no data"
            raise core.NotFound(f"Yahoo Finance: {symbol}: {err}")
        r = res[0]
        meta = r.get("meta") or {}
        ts = r.get("timestamp") or []
        q = ((r.get("indicators") or {}).get("quote") or [{}])[0]
        adj = (((r.get("indicators") or {}).get("adjclose")) or [{}])[0].get("adjclose") or []
        closes = q.get("close") or []
    except (ValueError, KeyError, IndexError, TypeError):
        raise core.ProviderUnavailable("Yahoo Finance: unreadable answer (format changed?)") from None
    pts: List[Tuple[str, float, float]] = []
    for i, t in enumerate(ts):
        c = closes[i] if i < len(closes) else None
        if c is None:
            continue
        a = adj[i] if i < len(adj) and adj[i] is not None else c
        pts.append((_day(t), float(c), float(a)))
    divs = sorted((_day(v.get("date") or k), float(v.get("amount") or 0))
                  for k, v in ((r.get("events") or {}).get("dividends") or {}).items())
    mt = meta.get("regularMarketTime")
    out = {"symbol": meta.get("symbol") or symbol, "name": meta.get("longName") or meta.get("shortName") or "",
           "currency": meta.get("currency") or "", "exchange": meta.get("fullExchangeName") or meta.get("exchangeName") or "",
           "type": meta.get("instrumentType") or "", "price": meta.get("regularMarketPrice"),
           "market_time": datetime.fromtimestamp(int(mt), tz=timezone.utc).isoformat(timespec="minutes") if mt else "",
           "high52": meta.get("fiftyTwoWeekHigh"), "low52": meta.get("fiftyTwoWeekLow"),
           "points": pts, "dividends": divs}
    prov.asof = out["market_time"] or (pts[-1][0] if pts else "")
    prov.kind = "delayed"
    return out, prov


def previous_close(c: Dict[str, Any]) -> Optional[float]:
    """Last close strictly before the day of the latest market time."""
    day = (c.get("market_time") or "")[:10]
    prev = [p for p in c["points"] if p[0] < day] if day else c["points"][:-1]
    return prev[-1][1] if prev else None


async def search(query: str, count: int = 6, news: int = 0) -> Tuple[Dict[str, Any], core.Provenance]:
    q = " ".join((query or "").split())[:60]
    if not q:
        raise core.MarketError("empty query")
    text, prov = await core.http().fetch("yahoo", SEARCH, params={"q": q, "quotesCount": count, "newsCount": news},
                                         ttl=core.TTL_SEARCH if not news else core.TTL_NEWS)
    prov.provider = PROVIDER
    try:
        doc = json.loads(text)
    except ValueError:
        raise core.ProviderUnavailable("Yahoo Finance: unreadable search answer") from None
    quotes = [{"symbol": x.get("symbol"), "name": x.get("longname") or x.get("shortname") or "",
               "type": x.get("quoteType") or x.get("typeDisp") or "", "exchange": x.get("exchDisp") or x.get("exchange") or ""}
              for x in doc.get("quotes") or [] if x.get("symbol") and x.get("isYahooFinance", True)]
    items = [{"title": n.get("title"), "publisher": n.get("publisher"),
              "time": _day(n["providerPublishTime"]) if n.get("providerPublishTime") else ""}
             for n in doc.get("news") or []]
    prov.kind = "delayed"
    return {"quotes": quotes, "news": items}, prov
