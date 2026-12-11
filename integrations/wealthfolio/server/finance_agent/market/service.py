# SPDX-License-Identifier: AGPL-3.0-only
"""Orchestration: identifier resolution, base-currency price series and the
holdings → weights step. Only symbols/ISINs/ranges go to providers; weights
and euro amounts are computed here, after the data came back."""
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import core, openfigi, yahoo
from . import analytics as an

PREFERRED_EXCHANGES = ("Milan", "Paris", "XETRA", "Amsterdam", "Frankfurt", "London", "NYSE", "NASDAQ")


def base_ccy() -> str:
    c = (os.environ.get("FINANCE_BASE_CURRENCY") or "EUR").strip().upper()
    return c if core.CCY_RE.match(c) else "EUR"


def default_benchmark() -> str:
    b = (os.environ.get("FINANCE_DEFAULT_BENCHMARK") or "IWDA.AS").strip()
    return b if core.SYMBOL_RE.match(b) else "IWDA.AS"


async def resolve(identifier: str) -> Tuple[str, str, str]:
    """(yahoo symbol, ISIN or '', note). Accepts a ticker or an ISIN."""
    ident = (identifier or "").strip()
    up = ident.upper()
    if core.ISIN_RE.match(up) and core.isin_ok(up):
        try:
            res, _ = await yahoo.search(up, count=8)
            quotes = res["quotes"]
            quotes.sort(key=lambda q: (PREFERRED_EXCHANGES.index(q["exchange"]) if q["exchange"] in PREFERRED_EXCHANGES else 99))
            if quotes:
                q = quotes[0]
                return q["symbol"], up, f"ISIN {up} resolved to {q['symbol']} ({q['exchange']}); other listings may trade in other currencies"
        except core.MarketError:
            pass
        try:
            rows, _ = await openfigi.by_isin(up)
            for r in rows:
                if r["yahoo_symbol"]:
                    return r["yahoo_symbol"], up, f"ISIN {up} resolved through OpenFIGI to {r['yahoo_symbol']}"
        except core.MarketError:
            pass
        raise core.NotFound(f"no listing found for ISIN {up}; try search_instrument with the fund's name")
    if core.ISIN_RE.match(up) and not core.isin_ok(up):
        raise core.MarketError(f"{up!r} looks like an ISIN but the check digit is wrong")
    if not core.SYMBOL_RE.match(ident):
        raise core.MarketError(f"invalid identifier {ident!r}: use a ticker (e.g. IWDA.AS) or an ISIN")
    return ident, "", ""


async def load_series(symbol: str, rng: str, interval: str, base: Optional[str] = None, adjusted: bool = True
                      ) -> Dict[str, Any]:
    """Price series in the base currency: {symbol, name, currency, series, fx_note, prov, dividends}."""
    base = base or base_ccy()
    c, prov = await yahoo.chart(symbol, rng, interval, events=False)
    ccy = c["currency"] or base
    scale = 1.0
    if ccy == "GBp":                              # pence
        ccy, scale = "GBP", 0.01
    idx = 2 if adjusted else 1
    series = {p[0]: p[idx] * scale for p in c["points"]}
    fx_note, out_ccy = "", base
    if ccy != base:
        try:
            fx, _ = await yahoo.chart(f"{base}{ccy}=X", rng, interval)
            fxs = {p[0]: 1.0 / p[1] for p in fx["points"] if p[1]}
            series = an.convert(series, fxs)
            fx_note = f"{ccy}->{base} converted with daily FX"
        except core.MarketError:
            fx_note, out_ccy = f"{symbol}: FX {ccy}->{base} unavailable, left in {ccy}", ccy
    return {"symbol": c["symbol"], "name": c["name"], "currency": out_ccy,
            "series": series, "fx_note": fx_note, "prov": prov, "type": c["type"]}


async def load_many(symbols: Sequence[str], rng: str, interval: str) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    res = await asyncio.gather(*(load_series(s, rng, interval) for s in symbols), return_exceptions=True)
    ok: Dict[str, Dict[str, Any]] = {}
    bad: Dict[str, str] = {}
    for s, r in zip(symbols, res):
        if isinstance(r, core.MarketError):
            bad[s] = str(r)
        elif isinstance(r, BaseException):
            raise r
        else:
            ok[s] = r
    return ok, bad


def holdings_weights(rows: Sequence[Dict[str, Any]], top: int) -> Tuple[Dict[str, float], Dict[str, float], float, float]:
    """(weights over the kept holdings, value by symbol, total invested value, kept share).
    `rows` come from portfolio.holding_rows. Symbols that cannot be a ticker are dropped."""
    by: Dict[str, float] = {}
    for r in rows:
        s = str(r.get("simbolo") or "").strip()
        if core.SYMBOL_RE.match(s) and r.get("valore", 0) > 0:
            by[s] = by.get(s, 0.0) + float(r["valore"])
    total = sum(float(r.get("valore") or 0) for r in rows if (r.get("valore") or 0) > 0)
    kept = dict(sorted(by.items(), key=lambda kv: -kv[1])[:top])
    ksum = sum(kept.values())
    return ({k: v / ksum for k, v in kept.items()} if ksum else {}), kept, total, (ksum / total if total else 0.0)


def parse_mix(spec: str, what: str = "benchmark") -> Dict[str, float]:
    """'IWDA.AS' or 'IWDA.AS=70,AGGH.MI=30' -> normalised weights."""
    out: Dict[str, float] = {}
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        sym, sep, w = part.partition("=")
        sym = sym.strip()
        if not core.SYMBOL_RE.match(sym):
            raise core.MarketError(f"{what}: invalid symbol {sym!r}")
        try:
            out[sym] = float(w) if sep else 1.0
        except ValueError:
            raise core.MarketError(f"{what}: format SYMBOL or SYMBOL=weight,SYMBOL=weight") from None
        if out[sym] <= 0:
            raise core.MarketError(f"{what}: weights must be positive")
    if not out or len(out) > 6:
        raise core.MarketError(f"{what}: 1 to 6 symbols")
    tot = sum(out.values())
    return {k: v / tot for k, v in out.items()}
