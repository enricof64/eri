# SPDX-License-Identifier: MPL-2.0
"""Boerse Frankfurt (opt-in, OFF by default, never in the public default): German and some European listings.

HONEST STATUS, 2026-12-15: a search of the provider's public documentation found **no documented public API** for
Boerse Frankfurt (Deutsche Boerse's own developer platform is a separate, key-gated commercial offering, and no terms were
found for a free price endpoint). The SPEC says only «as far as known a public web endpoint without a key; stability and
terms not verified». So **no URL is in this code or in any default** (the operator note documents the line for the installer
who has checked and accepted the terms; the Wealthfolio custom providers under `integrations/portfolio-tracker/providers/` already
name the same host): the installer supplies the URL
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

**Latest-price mode (SPEC 942.5, opt-in, OFF by default).** Many bonds and money-market funds have no history endpoint that
answers a plain request, but the same site family has a *latest* endpoint (one JSON object: last price, the time of the last
trade, the currency, whether the price is quoted in percent of nominal). ``FINANCE_PRICE_BOERSE_FRANKFURT_LATEST_URL`` is the
installer's https template for it, with the placeholders ``{isin}`` and ``{mic}`` only and a literal host. The shape read is::

    {"lastPrice": 86.125, "timestampLastPrice": "2026-12-15T17:27:01+01:00", "currency": {"originalValue": "EUR"}, ...}

The adapter returns the RAW quoted price (percent stays percent), dated by the **exchange-local date** (Europe/Berlin) of
``timestampLastPrice``, as kind ``derived`` with source ``boerse_frankfurt_latest``: a latest quote is never an official close.
The price sync accumulates one such row a day; the per-instrument unit (percent of nominal to a fraction, or raw) is the
instrument's ``quote_scale``, applied by the sync, never here. Endpoint status: public and undocumented, terms not verified; the
installer who sets the variable accepts them. A 401/403 parks the adapter, an answer of another shape is a malformed answer.
Only the ISIN and the MIC leave the process.
"""
from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta
from typing import Optional
from urllib.parse import quote as urlquote, urlsplit

from .. import core
from ..registry import (BOND, EQUITY, ETF, FUND, TTL_CLOSE, TTL_LATEST, Capabilities, FailoverPenalty, Listing, NextProvider,
                        PriceBatch, PricePoint, QuoteProvider, finite_positive, loads_decimal, parse_day)

URL_ENV = "FINANCE_PRICE_BOERSE_FRANKFURT_URL"
LATEST_URL_ENV = "FINANCE_PRICE_BOERSE_FRANKFURT_LATEST_URL"
LATEST_SOURCE = "boerse_frankfurt_latest"
LATEST_MIC = "XFRA"                      # the MIC sent when the listing names none
EXCHANGE_TZ = "Europe/Berlin"            # XETR and XFRA are German venues: the local date is the Berlin date
MICS = frozenset({"XETR", "XFRA"})
_HOST = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")


def _template(value: Optional[str], allowed: tuple, sample: dict) -> Optional[str]:
    raw = (value or "").strip()
    if not raw or len(raw) > 400:
        return None
    if any(p not in allowed for p in re.findall(r"\{([^}]*)\}", raw)):
        return None
    probe = raw
    for name, value in sample.items():
        probe = probe.replace("{" + name + "}", value)
    sp = urlsplit(probe)
    host = (sp.hostname or "").lower()
    try:
        port = sp.port
    except ValueError:
        return None
    if sp.scheme != "https" or sp.username or sp.password or port or not _HOST.match(host) or "{" in urlsplit(raw).netloc \
            or re.fullmatch(r"[0-9.]+", host):
        return None
    return raw


def template() -> Optional[str]:
    """The installer's URL template if it is valid (https, literal host, only the four placeholders), else None."""
    return _template(os.environ.get("FINANCE_PRICE_BOERSE_FRANKFURT_URL"), ("isin", "mic", "from", "to"),
                     {"isin": "X", "mic": "X", "from": "2024-01-01", "to": "2024-01-31"})


def latest_template() -> Optional[str]:
    """The installer's template of the LATEST-price endpoint (https, literal host, only `{isin}` and `{mic}`), else None."""
    return _template(os.environ.get("FINANCE_PRICE_BOERSE_FRANKFURT_LATEST_URL"), ("isin", "mic"), {"isin": "X", "mic": "X"})


def exchange_day(stamp: object) -> Optional[date]:
    """The exchange-local date of an ISO timestamp: an aware stamp is converted to Europe/Berlin (so 23:30Z is the next local
    day), a naive one is taken as already local. Anything else is None."""
    if not isinstance(stamp, str) or len(stamp) < 10:
        return None
    try:
        dt = datetime.fromisoformat(stamp.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.date()
    try:
        from zoneinfo import ZoneInfo
        return dt.astimezone(ZoneInfo(EXCHANGE_TZ)).date()
    except Exception:  # noqa: BLE001  (no tz database: the stamp's own offset is the exchange's offset for this venue)
        return dt.date()


class BoerseFrankfurt(QuoteProvider):
    id = "boerse_frankfurt"
    label = "Boerse Frankfurt (installer-supplied endpoint)"
    default_priority = 60
    enable_env = URL_ENV
    _KINDS = frozenset({EQUITY, ETF, BOND, FUND})
    # the latest-price mode is accumulated into daily derived rows by the price sync (see `PriceSync.run`)
    accumulate_latest = True

    @property
    def capabilities(self) -> Capabilities:               # type: ignore[override]
        """What is switched on decides what is offered: a history template makes it historical, either makes it latest."""
        return Capabilities(self._KINDS, latest=template() is not None or latest_template() is not None,
                            historical=template() is not None, markets=MICS)

    def configured(self) -> bool:
        return template() is not None or latest_template() is not None

    def open_hosts(self) -> None:
        for t in (template(), latest_template()):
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
        if latest_template() is not None:
            return await self._latest_endpoint(listing)
        today = date.today()
        b = await self.quote_range(listing, today - timedelta(days=10), today)
        return PriceBatch(sorted(b, key=lambda p: p.day)[-1:], stale=b.stale)

    async def _latest_endpoint(self, listing: Listing) -> PriceBatch:
        tpl = latest_template()
        if not tpl:
            raise core.NotConfigured(self.label, LATEST_URL_ENV)
        isin = (listing.isin or "").upper()
        if not isin and core.isin_ok((listing.symbol or "").upper()):
            isin = listing.symbol.upper()                  # an instrument whose ticker IS the ISIN (how a bond often arrives)
        if not core.isin_ok(isin):
            raise NextProvider("needs a valid ISIN")
        mic = (listing.mic or LATEST_MIC).upper()
        if mic not in MICS:
            raise NextProvider("market not served")
        url = tpl.replace("{isin}", urlquote(isin, safe="")).replace("{mic}", mic)
        text, prov = await core.http().fetch("boerse_frankfurt", url, ttl=TTL_LATEST, max_bytes=100_000)
        try:
            doc = loads_decimal(text)
            if not isinstance(doc, dict):
                raise TypeError
            price = finite_positive(doc.get("lastPrice"))
            day = exchange_day(doc.get("timestampLastPrice"))
            cur = doc.get("currency")
            ccy = (cur.get("originalValue") if isinstance(cur, dict) else cur) or listing.currency
            ccy = str(ccy or "").strip()
            if price is None or day is None or not re.fullmatch(r"[A-Za-z]{3}", ccy):
                raise ValueError
            if day > date.today() + timedelta(days=1):          # a stamp from the future is not a quote
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            core.http().forget("boerse_frankfurt", url)
            raise FailoverPenalty("Boerse Frankfurt: unexpected answer") from None
        return PriceBatch([PricePoint(listing.key, day, price, ccy.upper(), False, LATEST_SOURCE, "derived")], stale=prov.stale)
