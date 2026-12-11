# SPDX-License-Identifier: AGPL-3.0-only
"""FRED (St. Louis Fed). Free API key (FINANCE_FRED_KEY / _FILE). Not verified
live with a key (none available): the keyless `fredgraph.csv` timed out from
the host, so the documented keyed JSON API is used."""
from __future__ import annotations

import json
from typing import Dict, List, Tuple

from . import core

URL = "https://api.stlouisfed.org/fred/series/observations"
PROVIDER = "FRED (St. Louis Fed)"
# whitelisted series: the tool never forwards free text to FRED
SERIES: Dict[str, Tuple[str, str]] = {
    "us_fed_funds": ("FEDFUNDS", "US effective federal funds rate, %"),
    "us_10y": ("DGS10", "US Treasury 10-year yield, %"),
    "us_2y": ("DGS2", "US Treasury 2-year yield, %"),
    "us_10y_minus_2y": ("T10Y2Y", "US 10y minus 2y spread, pp (curve inversion if negative)"),
    "us_inflation_cpi": ("CPIAUCSL", "US CPI all items, index 1982-84=100 (compute y/y yourself)"),
    "us_unemployment": ("UNRATE", "US unemployment rate, %"),
    "us_real_gdp_growth": ("A191RL1Q225SBEA", "US real GDP growth, % annualised q/q"),
    "eur_usd_fred": ("DEXUSEU", "USD per EUR (daily, FRED copy of the Fed H.10)"),
    "vix": ("VIXCLS", "CBOE volatility index"),
    "ig_credit_spread": ("BAMLC0A0CM", "US investment-grade OAS, %"),
    "hy_credit_spread": ("BAMLH0A0HYM2", "US high-yield OAS, %"),
}


async def observations(name: str, start: str = "", last: int = 24) -> Tuple[List[Tuple[str, float]], core.Provenance]:
    if name not in SERIES:
        raise core.MarketError("series: " + " | ".join(SERIES))
    key = core.need_key("FRED", "FINANCE_FRED_KEY")
    sid = SERIES[name][0]
    params = {"series_id": sid, "file_type": "json", "sort_order": "desc", "limit": max(1, min(last, 400))}
    if start:
        params["observation_start"] = start
    text, prov = await core.http().fetch("fred", URL, params=params, ttl=core.TTL_MACRO, secret_params={"api_key": key})
    try:
        rows = json.loads(text).get("observations") or []
    except ValueError:
        raise core.ProviderUnavailable("FRED: unreadable answer") from None
    obs: List[Tuple[str, float]] = []
    for r in rows:
        try:
            obs.append((r["date"], float(r["value"])))
        except (KeyError, ValueError, TypeError):
            continue                       # "." = missing value
    if not obs:
        raise core.NotFound(f"FRED: no data for {sid}")
    obs.sort()
    prov.provider = PROVIDER
    prov.asof = obs[-1][0]
    prov.kind = "eod"
    return obs, prov
