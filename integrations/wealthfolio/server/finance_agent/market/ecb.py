# SPDX-License-Identifier: AGPL-3.0-only
"""ECB Data Portal (SDMX 2.1 REST, CSV). Keyless, official, verified live 2026-12-11.

Series used: EXR (reference FX against EUR, daily 14:15 CET), FM (key interest
rates, Euribor monthly averages), EST (€STR), YC (euro-area AAA yield curve),
IRS (long-term government bond yields of single countries, monthly,
Maastricht convergence criterion), ICP (HICP inflation).
"""
from __future__ import annotations

import csv
import io
from typing import Dict, List, Optional, Tuple

from . import core

BASE = "https://data-api.ecb.europa.eu/service/data/"
PROVIDER = "ECB Data Portal"

KEY_RATES = {"deposit facility": "FM/B.U2.EUR.4F.KR.DFR.LEV",
             "main refinancing operations": "FM/B.U2.EUR.4F.KR.MRR_FR.LEV",
             "marginal lending facility": "FM/B.U2.EUR.4F.KR.MLFR.LEV"}
EURIBOR = {"1M": "FM/M.U2.EUR.RT.MM.EURIBOR1MD_.HSTA", "3M": "FM/M.U2.EUR.RT.MM.EURIBOR3MD_.HSTA",
           "6M": "FM/M.U2.EUR.RT.MM.EURIBOR6MD_.HSTA", "12M": "FM/M.U2.EUR.RT.MM.EURIBOR1YD_.HSTA"}
ESTR = "EST/B.EU000A2X2A25.WT"
YC = {"2Y": "YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_2Y", "5Y": "YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_5Y",
      "10Y": "YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y", "30Y": "YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_30Y"}
GOVT_COUNTRIES = ("IT", "FR", "DE", "ES", "NL", "PT", "GR", "AT", "BE", "IE", "FI")
HICP_EA = "ICP/M.U2.N.000000.4.ANR"


def parse_csv(text: str) -> List[Tuple[str, float]]:
    out: List[Tuple[str, float]] = []
    for row in csv.DictReader(io.StringIO(text)):
        try:
            out.append((row["TIME_PERIOD"], float(row["OBS_VALUE"])))
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(out)


async def series(path: str, last: int = 1, start: str = "", ttl: float = core.TTL_FX
                 ) -> Tuple[List[Tuple[str, float]], core.Provenance]:
    params: Dict[str, object] = {"format": "csvdata"}
    if start:
        params["startPeriod"] = start
    else:
        params["lastNObservations"] = max(1, min(int(last), 5000))
    try:
        text, prov = await core.http().fetch("ecb", BASE + path, params=params, ttl=ttl)
    except core.NotFound:
        raise core.NotFound(f"ECB: no series {path}") from None
    obs = parse_csv(text)
    if not obs:
        raise core.NotFound(f"ECB: empty series {path}")
    prov.provider = PROVIDER
    prov.asof = obs[-1][0]
    prov.kind = "monthly" if len(obs[-1][0]) == 7 else "eod"
    return obs, prov


async def eur_rate(ccy: str, last: int = 1, start: str = "") -> Tuple[List[Tuple[str, float]], core.Provenance]:
    """Units of `ccy` per 1 EUR (ECB reference rate). EUR itself is 1."""
    ccy = ccy.upper()
    if not core.CCY_RE.match(ccy):
        raise core.MarketError(f"invalid currency {ccy!r}")
    if ccy == "EUR":
        return [("", 1.0)], core.Provenance(PROVIDER, kind="static")
    return await series(f"EXR/D.{ccy}.EUR.SP00.A", last=last, start=start)


async def cross(base: str, quote: str, last: int = 1, start: str = ""
                ) -> Tuple[List[Tuple[str, float]], core.Provenance]:
    """`quote` per 1 `base`, via EUR (both legs ECB). Dates are the common ones."""
    extra = 0 if start else 3                      # the two legs may end on different days
    b, bp = await eur_rate(base, last + extra, start)
    q, qp = await eur_rate(quote, last + extra, start)
    if base.upper() == "EUR":
        out = list(q)
    elif quote.upper() == "EUR":
        out = [(d, 1.0 / v) for d, v in b]
    else:
        bq = dict(b)
        out = [(d, v / bq[d]) for d, v in q if d in bq and bq[d]]
    if not out:
        raise core.NotFound("ECB: no common dates for the two currencies")
    if not start:
        out = out[-last:]
    prov = qp if base.upper() == "EUR" else bp if quote.upper() == "EUR" else bp.merge(qp)
    prov.asof = out[-1][0]
    return out, prov
