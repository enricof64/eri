# SPDX-License-Identifier: AGPL-3.0-only
"""Finnhub (free key, 60 calls/min): company news and the earnings calendar.
Key from FINANCE_FINNHUB_KEY / _FILE, sent as a header (never in a URL).
Endpoints are the documented ones; not verified live with a key."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

from . import core

BASE = "https://finnhub.io/api/v1/"
PROVIDER = "Finnhub"


async def _get(path: str, params: Dict[str, Any], ttl: float) -> Tuple[Any, core.Provenance]:
    key = core.need_key("Finnhub", "FINANCE_FINNHUB_KEY")
    text, prov = await core.http().fetch("finnhub", BASE + path, params=params, ttl=ttl,
                                         secret_headers={"X-Finnhub-Token": key})
    try:
        doc = json.loads(text)
    except ValueError:
        raise core.ProviderUnavailable("Finnhub: unreadable answer") from None
    prov.provider = PROVIDER
    return doc, prov


async def company_news(symbol: str, start: str, end: str) -> Tuple[List[Dict[str, Any]], core.Provenance]:
    if not core.SYMBOL_RE.match(symbol):
        raise core.MarketError(f"invalid symbol {symbol!r}")
    doc, prov = await _get("company-news", {"symbol": symbol, "from": start, "to": end}, core.TTL_NEWS)
    if not isinstance(doc, list):
        raise core.ProviderUnavailable("Finnhub: unexpected news answer")
    return [{"title": core.clean_text(n.get("headline"), 160), "source": core.clean_text(n.get("source"), 40),
             "date": datetime.fromtimestamp(int(n["datetime"]), tz=timezone.utc).date().isoformat()
             if n.get("datetime") else ""}
            for n in doc if isinstance(n, dict) and n.get("headline")], prov


async def earnings_calendar(start: str, end: str) -> Tuple[List[Dict[str, Any]], core.Provenance]:
    """The WHOLE market's calendar for the window: nothing about the person
    is sent, the caller filters by its own symbols."""
    doc, prov = await _get("calendar/earnings", {"from": start, "to": end}, core.TTL_CALENDAR)
    rows = (doc or {}).get("earningsCalendar") if isinstance(doc, dict) else None
    if rows is None:
        raise core.ProviderUnavailable("Finnhub: unexpected calendar answer")
    return [{"symbol": r.get("symbol"), "date": r.get("date"), "hour": r.get("hour") or "",
             "eps_estimate": r.get("epsEstimate"), "revenue_estimate": r.get("revenueEstimate")}
            for r in rows if r.get("symbol") and r.get("date")], prov
