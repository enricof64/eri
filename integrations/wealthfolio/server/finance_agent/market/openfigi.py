# SPDX-License-Identifier: AGPL-3.0-only
"""OpenFIGI mapping (ISIN → listings). Keyless: 25 requests/minute. Verified live 2026-12-11."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Tuple

from . import core

URL = "https://api.openfigi.com/v3/mapping"
PROVIDER = "OpenFIGI"
# Bloomberg exchange code → Yahoo suffix, for the usual European/US listings
YAHOO_SUFFIX = {"IM": ".MI", "FP": ".PA", "GY": ".DE", "GR": ".DE", "NA": ".AS", "LN": ".L", "SW": ".SW",
                "SM": ".MC", "US": "", "UN": "", "UQ": "", "UW": "", "UA": "", "UP": ""}


async def by_isin(isin: str) -> Tuple[List[Dict[str, Any]], core.Provenance]:
    isin = (isin or "").strip().upper()
    if not core.isin_ok(isin):
        raise core.MarketError(f"invalid ISIN {isin!r}")
    text, prov = await core.http().fetch("openfigi", URL, method="POST", ttl=core.TTL_PROFILE,
                                         json_body=[{"idType": "ID_ISIN", "idValue": isin}],
                                         headers={"Content-Type": "application/json"})
    try:
        rows = (json.loads(text)[0] or {}).get("data") or []
    except (ValueError, IndexError, AttributeError):
        raise core.ProviderUnavailable("OpenFIGI: unreadable answer") from None
    if not rows:
        raise core.NotFound(f"OpenFIGI: no listing for {isin}")
    out = []
    for r in rows:
        suffix = YAHOO_SUFFIX.get(r.get("exchCode") or "")
        out.append({"ticker": r.get("ticker"), "name": r.get("name"), "exchange_code": r.get("exchCode"),
                    "type": r.get("securityType2") or r.get("securityType"),
                    "yahoo_symbol": (r["ticker"] + suffix) if suffix is not None and r.get("ticker") else ""})
    prov.provider = PROVIDER
    prov.kind = "static"
    return out, prov
