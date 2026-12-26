# SPDX-License-Identifier: MPL-2.0
"""Metals spot prices (Metal Price API style: gold, silver, platinum, palladium), keyed, opt-in.

Documentation read on 2026-12-15 (metalpriceapi.com/documentation, /faq):

* base URL ``https://api.metalpriceapi.com/v1`` (EU: ``https://api-eu.metalpriceapi.com/v1``, switch with
  ``FINANCE_PRICE_METALPRICE_EU=1``); key in the ``X-API-KEY`` header (the provider also accepts ``api_key`` in the URL;
  this adapter only uses the header);
* ``/latest?base=EUR&currencies=XAU,XAG,XPT,XPD``: ``{"success": true, "base": "EUR", "timestamp": <unix>, "rates":
  {"XAU": <ounces per 1 base>, "EURXAU": <base per ounce>, ...}}``. Rates are per **troy ounce**; the ``unit`` parameter
  (gram, kilogram) is for paid plans, so grams are computed here (1 troy oz = 31.1034768 g). Metal codes: ``XAU``,
  ``XAG`` in the page's examples; platinum and palladium (``XPT``, ``XPD``) are the provider's listed codes in its
  ``/currencies`` page, not shown in the page read: NOT verified;
* ``/{YYYY-MM-DD}`` historical day; ``/timeframe?start_date&end_date`` (at most 365 days per request; whether it is in
  the free plan was not stated: NOT verified, an error answer simply makes the registry move on);
* errors: HTTP 200 with ``{"success": false, "error": {"code": N, "info": ...}}``. Codes read: 101 no key, 102 invalid
  key, 103 account not active, 104 too many requests, 105 monthly allowance reached, 201 invalid base, 300 no
  results, 404 unknown function;
* quota, from the provider's documentation on 2026-12-15: the docs page does not state it; the provider's pricing/home
  page advertises **100 requests a month** on the free plan (non-commercial use, attribution required, free live rates are
  delayed by one day). Defaults here: **3 calls a day and 60 a month**, and ONE request returns all four metals for one
  base currency, so a day costs one call however many assets hold metal (the request is identical for every
  metal and is shared through the market cache for 12 h).

Beni (SPEC §922.6): :class:`MetalValuation` is the ``ValuationProvider`` for the ``precious_metal`` category. It sends
only a base currency and a date; weight and fineness never leave the process. The result is an **estimate** (the person
approves it, §922.6); the spot price of a *listed* instrument is a quote and needs no approval.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Dict, Mapping, Optional

from .. import core
from ..registry import (METAL, TTL_CLOSE, AuthFailed, Capabilities, FailoverPenalty, Listing, NextProvider, PriceBatch,
                        PricePoint, QuoteProvider, Terminal, finite_positive, loads_decimal, parse_day)

KEY_ENV = "FINANCE_PRICE_METALPRICE_KEY_FILE"
EU_ENV = "FINANCE_PRICE_METALPRICE_EU"
METALS = ("XAU", "XAG", "XPT", "XPD")
NAMES = {"gold": "XAU", "silver": "XAG", "platinum": "XPT", "palladium": "XPD"}
GRAMS_PER_TROY_OZ = Decimal("31.1034768")
_UNITS_G = {"g": Decimal(1), "gram": Decimal(1), "kg": Decimal(1000), "oz": GRAMS_PER_TROY_OZ,
            "troy_oz": GRAMS_PER_TROY_OZ, "ozt": GRAMS_PER_TROY_OZ}


def _base_url() -> str:
    eu = (os.environ.get(EU_ENV) or "").strip().lower() in ("1", "true", "yes", "on")
    return "https://api-eu.metalpriceapi.com/v1" if eu else "https://api.metalpriceapi.com/v1"


class MetalPrice(QuoteProvider):
    id = "metalprice"
    label = "Metal Price API"
    default_priority = 20
    key_env = KEY_ENV
    hosts = ("api.metalpriceapi.com", "api-eu.metalpriceapi.com")
    capabilities = Capabilities(frozenset({METAL}), latest=True, historical=True, needs_key=True)

    async def _get(self, path: str, params: Dict[str, Any], ttl: float) -> Dict[str, Any]:
        key = self.need_key()
        url = _base_url() + path
        http = core.http()
        text, _prov = await http.fetch("metalprice", url, params=params, ttl=ttl, secret_headers={"X-API-KEY": key},
                                       max_bytes=1_000_000)
        try:
            doc = loads_decimal(text)
        except ValueError:
            raise FailoverPenalty("Metal Price API: unreadable answer") from None
        if not isinstance(doc, dict):
            raise FailoverPenalty("Metal Price API: unexpected answer")
        if doc.get("success") is False or "rates" not in doc:
            http.forget("metalprice", url, params)
            self._classify(doc)
        return doc

    @staticmethod
    def _classify(doc: Mapping[str, Any]) -> None:
        err = doc.get("error") if isinstance(doc.get("error"), dict) else {}
        code = err.get("code")
        try:
            code = int(code)
        except (TypeError, ValueError):
            code = 0
        if code in (101, 102, 103):
            raise AuthFailed("Metal Price API refused the key")
        if code in (104, 105):
            raise core.RateLimited("Metal Price API: allowance reached")
        if code == 201:
            raise Terminal("Metal Price API: invalid base currency")
        if code in (300, 404):
            raise NextProvider("Metal Price API: no results")
        raise FailoverPenalty("Metal Price API: error answer")

    @staticmethod
    def _per_ounce(rates: Mapping[str, Any], base: str, code: str) -> Optional[Decimal]:
        """Base-currency price of one troy ounce of the metal: the reciprocal key if the provider sends it, else 1/rate."""
        direct = finite_positive(rates.get(base + code))
        if direct:
            return direct
        inv = finite_positive(rates.get(code))
        return (Decimal(1) / inv) if inv else None

    def _day_of(self, doc: Mapping[str, Any]) -> date:
        try:
            return datetime.fromtimestamp(int(doc.get("timestamp")), tz=timezone.utc).date()
        except (TypeError, ValueError, OverflowError, OSError):
            return datetime.now(timezone.utc).date()

    async def quote_latest(self, listing: Listing) -> PriceBatch:
        code = _code(listing)
        base = (listing.currency or "").upper()
        if not base:
            raise NextProvider("quote currency unknown")
        params = {"base": base, "currencies": ",".join(METALS)}
        if len(base) != 3 or not base.isalpha():
            raise Terminal("invalid currency")
        doc = await self._get("/latest", params, TTL_CLOSE)
        price = self._per_ounce(doc.get("rates") or {}, base, code)
        if not price:
            return PriceBatch([])
        return PriceBatch([PricePoint(listing.key, self._day_of(doc), price, base, False, "metalprice", "provider")])

    async def quote_range(self, listing: Listing, start: date, end: date) -> PriceBatch:
        code = _code(listing)
        base = (listing.currency or "").upper()
        if len(base) != 3 or not base.isalpha():
            raise Terminal("invalid currency")
        out = []
        if start == end:                                  # one dated day: the historical endpoint, no timeframe plan needed
            doc = await self._get("/" + start.isoformat(), {"base": base, "currencies": ",".join(METALS)}, TTL_CLOSE)
            price = self._per_ounce(doc.get("rates") or {}, base, code)
            return PriceBatch([PricePoint(listing.key, start, price, base, False, "metalprice", "provider")] if price else [])
        cur = start
        while cur <= end:                                  # the /timeframe endpoint is split in <=365-day windows
            stop = min(end, date.fromordinal(cur.toordinal() + 364))
            doc = await self._get("/timeframe", {"base": base, "currencies": ",".join(METALS),
                                                 "start_date": cur.isoformat(), "end_date": stop.isoformat()}, TTL_CLOSE)
            rows = doc.get("rates")
            if not isinstance(rows, dict):
                raise FailoverPenalty("Metal Price API: malformed timeframe")
            for d, rates in rows.items():
                day = parse_day(d)
                price = self._per_ounce(rates, base, code) if (day and isinstance(rates, dict)) else None
                if price:
                    out.append(PricePoint(listing.key, day, price, base, False, "metalprice", "provider"))
            cur = date.fromordinal(stop.toordinal() + 1)
        return PriceBatch(out)


def _code(listing: Listing) -> str:
    sym = (listing.symbol or "").strip()
    code = NAMES.get(sym.lower(), sym.upper())
    if code not in METALS:
        raise NextProvider("not a supported metal")
    return code


# ── Beni: ValuationProvider for `precious_metal` (SPEC 922.6) ─────────────────

@dataclass(frozen=True)
class Estimate:
    """The fields SPEC 922.6 gives `Estimate`; the glue maps it onto the assets module's own class."""
    amount: Decimal
    currency: str
    as_of: date
    method: str
    source_label: str
    range: Optional[tuple] = None
    confidence: Optional[str] = None


class MetalValuation:
    """`ValuationProvider` for the `precious_metal` category: spot price x weight x fineness.

    The price lookup goes through the **registry** (so the daily and monthly caps, the breaker and the ledger apply: a loop
    of valuations at different dates cannot burn the free tier). ``asset_ref``: ``{"metal": "gold|silver|platinum|palladium",
    "weight": "<number>", "unit": "g|kg|oz", "fineness": "0.999" (optional, 1 when absent), "currency": "EUR"}``. Weight
    and fineness stay local."""
    id = "metalprice"
    categories = ("precious_metal",)
    needs = ("metal", "weight", "unit", "currency")

    def __init__(self, registry):
        self.registry = registry

    def health(self) -> Dict[str, Any]:
        p = self.registry.providers.get("metalprice")
        return p.health() if p else {"id": self.id, "configured": False}

    async def valuate(self, asset_ref: Mapping[str, Any], as_of: Optional[date] = None) -> Optional[Estimate]:
        p = self.registry.providers.get("metalprice")
        if p is None or not p.configured():
            raise core.NotConfigured("Metal Price API", KEY_ENV)
        metal = str(asset_ref.get("metal") or "").lower()
        code = NAMES.get(metal)
        weight = finite_positive(asset_ref.get("weight"))
        grams_per = _UNITS_G.get(str(asset_ref.get("unit") or "g").lower())
        fineness = finite_positive(asset_ref.get("fineness", 1))
        ccy = str(asset_ref.get("currency") or "").upper()
        if not (code and weight and grams_per and fineness and fineness <= 1 and len(ccy) == 3 and ccy.isalpha()):
            return None
        today = datetime.now(timezone.utc).date()
        lst = Listing(key=f"metal:{code}:{ccy}", symbol=metal, kind=METAL, currency=ccy)
        if as_of is None or as_of >= today:
            res = await self.registry.latest(lst)
        else:
            res = await self.registry.range(lst, as_of, as_of)
        if not res.points or res.provider != "metalprice":
            return None
        per_oz = res.points[-1].close
        amount = (per_oz * (weight * grams_per / GRAMS_PER_TROY_OZ) * fineness).quantize(Decimal("0.01"))
        return Estimate(amount, ccy, as_of or today, "spot price x weight x fineness",
                        "Metal Price API spot (delayed on the free plan)", None, "medium")
