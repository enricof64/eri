# SPDX-License-Identifier: MPL-2.0
"""Boerse Frankfurt (opt-in, OFF by default, never in the public default): German and some European listings.

HONEST STATUS, 2026-12-15: a search of the provider's public documentation found **no documented public API** for
Boerse Frankfurt (Deutsche Boerse's own developer platform is a separate, key-gated commercial offering, and no terms were
found for a free price endpoint). The SPEC says only «as far as known a public web endpoint without a key; stability and
terms not verified». So **no endpoint, path or parameter name is shipped in this repository**: the installer supplies the URL
template of the endpoint they have checked and accepted the terms of, and the adapter only does the generic work around it
(pacing, cap, breaker, cache, ISIN validation, parsing the usual ``{"data": [{"date": ..., "close": ...}]}`` shape,
refusing anything else).

* Switch on with ``FINANCE_PRICE_BOERSE_FRANKFURT_URL`` = an https URL template with the placeholders ``{isin}``, ``{mic}``,
  ``{from}``, ``{to}`` and a literal host (the host joins the market allow-list only then). Without it the adapter is
  unconfigured and never called.
* Conservative pacing (3 s) and cap (50 calls a day); never ordered before Yahoo.
* No attempt is made to imitate a web client's request signing: a 401/403 is an authentication refusal, parks the adapter
  for six hours and the registry fails over.
* An answer that does not look like the shape above is malformed (a breaker penalty), never a guess.

Identifiers sent: ISIN, MIC and a date range. Nothing else.
"""
from __future__ import annotations

import os
import re
from datetime import date, timedelta
from typing import Optional
from urllib.parse import quote as urlquote, urlsplit

from .. import core
from ..registry import (BOND, EQUITY, ETF, FUND, TTL_CLOSE, Capabilities, FailoverPenalty, Listing, NextProvider,
                        PriceBatch, PricePoint, QuoteProvider, finite_positive, loads_decimal, parse_day)

URL_ENV = "FINANCE_PRICE_BOERSE_FRANKFURT_URL"
MICS = frozenset({"XETR", "XFRA"})
_HOST = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")


def template() -> Optional[str]:
    """The installer's URL template if it is valid (https, literal host, only the four placeholders), else None."""
    raw = (os.environ.get(URL_ENV) or "").strip()
    if not raw or len(raw) > 400:
        return None
    if any(p not in ("isin", "mic", "from", "to") for p in re.findall(r"\{([^}]*)\}", raw)):
        return None
    sp = urlsplit(raw.replace("{isin}", "X").replace("{mic}", "X").replace("{from}", "2024-01-01").replace("{to}", "2024-01-31"))
    host = (sp.hostname or "").lower()
    try:
        port = sp.port
    except ValueError:
        return None
    if sp.scheme != "https" or sp.username or sp.password or port or not _HOST.match(host) or "{" in urlsplit(raw).netloc \
            or re.fullmatch(r"[0-9.]+", host):
        return None
    return raw


class BoerseFrankfurt(QuoteProvider):
    id = "boerse_frankfurt"
    label = "Boerse Frankfurt (installer-supplied endpoint)"
    default_priority = 60
    enable_env = URL_ENV
    capabilities = Capabilities(frozenset({EQUITY, ETF, BOND, FUND}), latest=True, historical=True, markets=MICS)

    def configured(self) -> bool:
        return template() is not None

    def open_hosts(self) -> None:
        t = template()
        if t:
            core.allow_hosts(urlsplit(t.replace("{", "").replace("}", "")).hostname or "")

    async def quote_range(self, listing: Listing, start: date, end: date) -> PriceBatch:
        tpl = template()
        if not tpl:
            raise core.NotConfigured(self.label, URL_ENV)
        isin = (listing.isin or "").upper()
        if not core.isin_ok(isin):
            raise NextProvider("needs a valid ISIN")
        mic = (listing.mic or "XETR").upper()
        if mic not in MICS:
            raise NextProvider("market not served")
        url = (tpl.replace("{isin}", urlquote(isin, safe="")).replace("{mic}", mic)
               .replace("{from}", start.isoformat()).replace("{to}", end.isoformat()))
        text, prov = await core.http().fetch("boerse_frankfurt", url, ttl=TTL_CLOSE, max_bytes=2_000_000)
        try:
            doc = loads_decimal(text)
            rows = doc["data"]
            if not isinstance(rows, list):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            core.http().forget("boerse_frankfurt", url)
            raise FailoverPenalty("Boerse Frankfurt: unexpected answer") from None
        ccy = listing.currency or "EUR"
        out = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            day, close = parse_day(r.get("date")), finite_positive(r.get("close"))
            if day and close:
                out.append(PricePoint(listing.key, day, close, ccy, False, "boerse_frankfurt", "provider"))
        return PriceBatch(out, stale=prov.stale)

    async def quote_latest(self, listing: Listing) -> PriceBatch:
        today = date.today()
        b = await self.quote_range(listing, today - timedelta(days=10), today)
        return PriceBatch(sorted(b, key=lambda p: p.day)[-1:], stale=b.stale)
