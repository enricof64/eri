# SPDX-License-Identifier: AGPL-3.0-only
"""Eurostat dissemination API (JSON-stat 2.0). Keyless, official, verified live 2026-12-11."""
from __future__ import annotations

import json
from typing import Dict, List, Tuple

from . import core

BASE = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/"
PROVIDER = "Eurostat"
COUNTRIES = ("IT", "FR", "DE", "ES", "NL", "PT", "BE", "AT", "IE", "FI", "GR", "EU27_2020", "EA")
# indicator → (dataset, fixed filters, unit label, frequency label)
INDICATORS: Dict[str, Tuple[str, Dict[str, str], str, str]] = {
    "inflation": ("prc_hicp_manr", {"coicop": "CP00", "unit": "RCH_A"}, "% y/y (HICP)", "monthly"),
    "unemployment": ("une_rt_m", {"s_adj": "SA", "age": "TOTAL", "sex": "T", "unit": "PC_ACT"}, "% of labour force", "monthly"),
    "gdp_growth": ("namq_10_gdp", {"unit": "CLV_PCH_PRE", "s_adj": "SCA", "na_item": "B1GQ"}, "% q/q, chain-linked", "quarterly"),
}


def parse(doc: dict) -> List[Tuple[str, float]]:
    """JSON-stat with every dimension but time fixed to one category."""
    idx = (((doc.get("dimension") or {}).get("time") or {}).get("category") or {}).get("index") or {}
    vals = doc.get("value") or {}
    if isinstance(vals, list):
        vals = {str(i): v for i, v in enumerate(vals) if v is not None}
    out = [(t, float(vals[str(i)])) for t, i in idx.items() if str(i) in vals and vals[str(i)] is not None]
    return sorted(out)


async def series(indicator: str, geo: str, last: int = 13) -> Tuple[List[Tuple[str, float]], core.Provenance]:
    if indicator not in INDICATORS:
        raise core.MarketError("indicator: " + " | ".join(INDICATORS))
    geo = geo.upper()
    if geo not in COUNTRIES:
        raise core.MarketError("country: " + " | ".join(COUNTRIES))
    dataset, flt, _, freq = INDICATORS[indicator]
    cands = ["EA21", "EA20", "EA"] if geo == "EA" else [geo]
    for g in cands:
        text, prov = await core.http().fetch("eurostat", BASE + dataset, ttl=core.TTL_MACRO,
                                             params={**flt, "geo": g, "format": "JSON",
                                                     "lastTimePeriod": max(1, min(last, 120))})
        try:
            obs = parse(json.loads(text))
        except ValueError:
            raise core.ProviderUnavailable("Eurostat: unreadable answer") from None
        if obs:
            prov.provider = PROVIDER
            prov.asof = obs[-1][0]
            prov.kind = "monthly" if freq == "monthly" else "static"
            prov.note = f"{freq} series"
            return obs, prov
    raise core.NotFound(f"Eurostat: no {indicator} data for {geo}")
