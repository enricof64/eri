# SPDX-License-Identifier: MPL-2.0
"""US Treasury daily par yield curve (keyless, opt-in with FINANCE_PRICE_USTREASURY_ENABLED=1).

Documentation read on 2026-12-15 (home.treasury.gov, «Treasury Daily Interest Rate XML Feed»):

* ``GET https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve
  &field_tdr_date_value=<yyyy>`` returns an XML (OData Atom) feed, one ``<entry>`` per business day; ``..._month=<yyyymm>``
  selects a month; the data goes back to 1990. The page states no usage limit or terms; it points to the site's
  policies (check them before a public installation). The curve's fixed maturities are 1, 1.5, 2, 3, 4 and 6 months and 1, 2,
  3, 5, 7, 10, 20 and 30 years.
* NOT verified here (the field names are in an image on that page): the entry's properties are read as
  ``NEW_DATE`` and ``BC_<n>MONTH`` / ``BC_<n>YEAR`` (``BC_1_5MONTH``), values in percent. The parser accepts any ``BC_*``
  property with that pattern and ignores the rest.

Two uses:

1. ``kind=rate`` (symbol ``UST:10Y``, ``UST:6M`` ...): the par yield in percent, as a rates source next to FRED
   (the `PricePoint.close` is a percent, currency tag ``PCT``).
2. ``kind=bond`` (``extra={"coupon": "4.25", "maturity": "2034-02-15"}``; face 100): a **derived** clean price, never a
   market quote. Convention, documented so it can be checked by hand:

   * yield ``y`` = the curve's par yield at the remaining maturity (linear interpolation between the published
     maturities; none outside 1 month .. 30 years), an approximation of the bond's own yield;
   * notes and bonds: semiannual coupons ``c/2``; the next coupon date is the maturity moved back by whole six-month
     steps; ``w`` = days to the next coupon / days of the coupon period (actual/actual); dirty price
     ``P = sum_{i=0}^{n-1} (c/2) / (1+y/2)^(w+i) + 100 / (1+y/2)^(w+n-1)``; accrued interest
     ``AI = (c/2) * (1 - w)``; **clean = dirty - AI**;
   * bills (maturity of one year or less, no coupon): ``P = 100 / (1 + y * d/365)`` with ``d`` the days to maturity
     (bond-equivalent yield).

All points carry ``kind="derived"``. Pacing is 1 s, the default cap 10 calls a day (one request is a whole year).
"""
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from .. import core
from ..registry import (BOND, RATE, TTL_CLOSE, Capabilities, FailoverPenalty, Listing, NextProvider, PriceBatch,
                        PricePoint, QuoteProvider, Terminal, finite_positive, parse_day)

URL = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
ENABLE_ENV = "FINANCE_PRICE_USTREASURY_ENABLED"
_FIELD = re.compile(r"^BC_(\d+(?:_\d+)?)(MONTH|YEAR)$")
_SYM = re.compile(r"^UST:(\d+(?:\.\d+)?)(M|Y)$")


def parse_curves(text: str) -> Dict[date, List[Tuple[float, float]]]:
    """{day: [(maturity in years, par yield in percent), ...]} from the Atom feed. A DOCTYPE or an entity (the way an
    XML bomb is built) is refused before parsing."""
    up = text.upper()
    if "<!DOCTYPE" in up or "<!ENTITY" in up:
        raise FailoverPenalty("US Treasury: refused XML with a DTD")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise FailoverPenalty("US Treasury: unreadable XML") from None
    out: Dict[date, List[Tuple[float, float]]] = {}
    for el in root.iter():
        if not el.tag.endswith("}properties") and el.tag != "properties":
            continue
        day, pts = None, []
        for child in el:
            name = child.tag.rsplit("}", 1)[-1]
            if name == "NEW_DATE":
                day = parse_day(child.text or "")
                continue
            m = _FIELD.match(name)
            if not m:
                continue
            txt = (child.text or "").strip()
            v = finite_positive(txt) if txt else None
            if v is None:
                continue
            n = float(m.group(1).replace("_", "."))
            pts.append((n / 12 if m.group(2) == "MONTH" else n, float(v)))
        if day and pts:
            out[day] = sorted(pts)
    return out


def interp(curve: List[Tuple[float, float]], years: float) -> Optional[float]:
    if not curve or years < curve[0][0] or years > curve[-1][0]:
        return None
    for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
        if x0 <= years <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (years - x0) / (x1 - x0)
    return curve[-1][1] if years == curve[-1][0] else None


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    m += 1
    last = [31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return date(y, m, min(d.day, last))


def price_from_yield(settle: date, maturity: date, coupon_pct: float, yield_pct: float, face: float = 100.0) -> Optional[Decimal]:
    """Clean price per `face` from a yield (formula in the module docstring). None when matured or the inputs are absurd."""
    if maturity <= settle or yield_pct <= -50 or coupon_pct < 0 or face <= 0:
        return None
    y = yield_pct / 100.0
    days = (maturity - settle).days
    if coupon_pct == 0 and days <= 366:
        return _q(face / (1 + y * days / 365.0))
    k = 0
    while _add_months(maturity, -6 * (k + 1)) > settle:
        k += 1
    nxt = _add_months(maturity, -6 * k)
    prev = _add_months(nxt, -6)
    n = k + 1                                         # coupons left, the next one included
    w = (nxt - settle).days / max(1, (nxt - prev).days)
    cpn = coupon_pct / 100.0 / 2.0 * face
    r = 1 + y / 2.0
    if r <= 0:
        return None
    dirty = sum(cpn / r ** (w + i) for i in range(n)) + face / r ** (w + n - 1)
    clean = dirty - cpn * (1 - w)
    return _q(clean) if math.isfinite(clean) and clean > 0 else None


def _q(x: float) -> Decimal:
    return Decimal(str(round(x, 4)))


class UsTreasury(QuoteProvider):
    id = "ustreasury"
    label = "US Treasury (par yield curve)"
    default_priority = 30
    enable_env = ENABLE_ENV
    hosts = ("home.treasury.gov",)
    capabilities = Capabilities(frozenset({RATE, BOND}), latest=True, historical=True, needs_key=False)

    async def _year(self, year: int) -> Dict[date, List[Tuple[float, float]]]:
        params = {"data": "daily_treasury_yield_curve", "field_tdr_date_value": str(year)}
        text, prov = await core.http().fetch("ustreasury", URL, params=params, ttl=TTL_CLOSE, max_bytes=4_000_000)
        curves = parse_curves(text)
        if not curves:
            core.http().forget("ustreasury", URL, params)
        return curves

    async def _curves(self, start: date, end: date) -> Dict[date, List[Tuple[float, float]]]:
        out: Dict[date, List[Tuple[float, float]]] = {}
        for y in range(start.year, end.year + 1):
            out.update(await self._year(y))
        return {d: c for d, c in out.items() if start <= d <= end}

    async def quote_latest(self, listing: Listing) -> PriceBatch:
        today = date.today()
        b = await self.quote_range(listing, today - timedelta(days=10), today)
        return PriceBatch(b[-1:], stale=b.stale)

    async def quote_range(self, listing: Listing, start: date, end: date) -> PriceBatch:
        curves = await self._curves(start, end)
        out: List[PricePoint] = []
        if listing.kind == RATE:
            m = _SYM.match((listing.symbol or "").upper())
            if not m:
                raise Terminal("rate symbol must look like UST:10Y or UST:6M")
            yrs = float(m.group(1)) / (12 if m.group(2) == "M" else 1)
            for d, curve in sorted(curves.items()):
                v = interp(curve, yrs)
                if v is not None:
                    out.append(PricePoint(listing.key, d, _q(v), "PCT", False, "ustreasury", "provider"))
            return PriceBatch(out)
        try:
            coupon = float(Decimal(str(listing.extra.get("coupon", "0"))))
            maturity = date.fromisoformat(str(listing.extra.get("maturity", "")))
        except (ValueError, ArithmeticError, TypeError):
            raise NextProvider("a bond needs extra coupon and maturity") from None
        for d, curve in sorted(curves.items()):
            yrs = (maturity - d).days / 365.25
            y = interp(curve, yrs) if yrs > 0 else None
            if y is None:
                continue
            p = price_from_yield(d, maturity, coupon, y)
            if p:
                out.append(PricePoint(listing.key, d, p, "USD", False, "ustreasury", "derived"))
        return PriceBatch(out)
