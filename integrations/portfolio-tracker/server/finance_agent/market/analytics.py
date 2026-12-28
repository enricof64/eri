# SPDX-License-Identifier: MPL-2.0
"""Portfolio analytics: pure functions over price series, no I/O, no numpy
(the image has none). Series are `{ISO date: price}` dicts. Everything here is
tested with hand-computed numbers in tests/test_market_analytics.py."""
from __future__ import annotations

import bisect
import math
import random
from datetime import date
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

Series = Dict[str, float]

PPY = {"1d": 252, "1wk": 52, "1mo": 12}

# Historical stress windows (peak → trough of the broad equity market). Dates
# are public market history, not opinions.
SCENARIOS: Dict[str, Tuple[str, str, str]] = {
    "2008 global financial crisis": ("2008-09-12", "2009-03-09", "Lehman week to the equity trough"),
    "2011 euro sovereign crisis": ("2011-04-29", "2011-10-03", "peripheral spreads blow out"),
    "2020 covid crash": ("2020-02-19", "2020-03-23", "fastest 30%+ drop on record"),
    "2022 rates shock": ("2022-01-03", "2022-10-12", "stocks AND bonds fell together"),
}


# ── basic statistics ────────────────────────────────────────────────────────

def mean(x: Sequence[float]) -> float:
    return sum(x) / len(x) if x else 0.0


def stdev(x: Sequence[float]) -> float:
    n = len(x)
    if n < 2:
        return 0.0
    m = mean(x)
    return math.sqrt(sum((v - m) ** 2 for v in x) / (n - 1))


def returns(prices: Sequence[float]) -> List[float]:
    return [prices[i] / prices[i - 1] - 1 for i in range(1, len(prices)) if prices[i - 1] > 0]


def ann_vol(rets: Sequence[float], ppy: int) -> float:
    return stdev(rets) * math.sqrt(ppy)


def total_return(prices: Sequence[float]) -> float:
    return prices[-1] / prices[0] - 1 if len(prices) >= 2 and prices[0] > 0 else 0.0


def years_between(d0: str, d1: str) -> float:
    return max((date.fromisoformat(d1) - date.fromisoformat(d0)).days, 1) / 365.25


def cagr(prices: Sequence[float], d0: str, d1: str) -> float:
    if len(prices) < 2 or prices[0] <= 0 or prices[-1] <= 0:
        return 0.0
    return (prices[-1] / prices[0]) ** (1 / years_between(d0, d1)) - 1


def max_drawdown(prices: Sequence[float], dates: Sequence[str]) -> Dict[str, object]:
    """Largest peak-to-trough fall (negative number) with its dates."""
    peak_i, best, best_peak, best_trough = 0, 0.0, 0, 0
    for i, p in enumerate(prices):
        if p > prices[peak_i]:
            peak_i = i
        dd = p / prices[peak_i] - 1
        if dd < best:
            best, best_peak, best_trough = dd, peak_i, i
    recovered = None
    if best < 0:
        recovered = next((dates[j] for j in range(best_trough, len(prices)) if prices[j] >= prices[best_peak]), None)
    return {"drawdown": best, "peak": dates[best_peak] if dates else "", "trough": dates[best_trough] if dates else "",
            "recovered": recovered}


def sharpe(rets: Sequence[float], rf_annual: float, ppy: int) -> Optional[float]:
    s = stdev(rets)
    if s == 0:
        return None
    return (mean(rets) - rf_annual / ppy) / s * math.sqrt(ppy)


def sortino(rets: Sequence[float], rf_annual: float, ppy: int) -> Optional[float]:
    t = rf_annual / ppy
    down = [min(0.0, r - t) for r in rets]
    dd = math.sqrt(sum(d * d for d in down) / len(down)) if down else 0.0
    if dd == 0:
        return None
    return (mean(rets) - t) / dd * math.sqrt(ppy)


def covariance(a: Sequence[float], b: Sequence[float]) -> float:
    n = min(len(a), len(b))
    if n < 2:
        return 0.0
    ma, mb = mean(a[:n]), mean(b[:n])
    return sum((a[i] - ma) * (b[i] - mb) for i in range(n)) / (n - 1)


def correlation(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    sa, sb = stdev(a), stdev(b)
    if sa == 0 or sb == 0:
        return None
    return covariance(a, b) / (sa * sb)


def beta(rets: Sequence[float], bench: Sequence[float]) -> Optional[float]:
    v = stdev(bench) ** 2
    return covariance(rets, bench) / v if v > 0 else None


def quantile(x: Sequence[float], q: float) -> float:
    """Linear interpolation (numpy default)."""
    if not x:
        return 0.0
    s = sorted(x)
    pos = (len(s) - 1) * q
    lo, hi = int(math.floor(pos)), int(math.ceil(pos))
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def hist_var(rets: Sequence[float], level: float = 0.95) -> float:
    """Historical value at risk as a POSITIVE loss fraction."""
    return max(0.0, -quantile(rets, 1 - level))


def hist_cvar(rets: Sequence[float], level: float = 0.95) -> float:
    cut = quantile(rets, 1 - level)
    tail = [r for r in rets if r <= cut]
    return max(0.0, -mean(tail)) if tail else 0.0


def rolling_sum_returns(rets: Sequence[float], k: int) -> List[float]:
    """Compounded k-period returns over overlapping windows (for 1-month VaR)."""
    out = []
    for i in range(len(rets) - k + 1):
        g = 1.0
        for r in rets[i:i + k]:
            g *= 1 + r
        out.append(g - 1)
    return out


# ── series plumbing ─────────────────────────────────────────────────────────

def align(series: Mapping[str, Series]) -> Tuple[List[str], Dict[str, List[float]]]:
    """Common dates of all series, ascending."""
    if not series:
        return [], {}
    common = set.intersection(*(set(s) for s in series.values()))
    dates = sorted(common)
    return dates, {k: [s[d] for d in dates] for k, s in series.items()}


def convert(prices: Series, fx: Series) -> Series:
    """Multiply prices by the last known fx on or before each date (forward fill).
    `fx` = value of 1 unit of the price currency in the base currency."""
    fd = sorted(fx)
    out: Series = {}
    for d, p in prices.items():
        i = bisect.bisect_right(fd, d) - 1
        if i >= 0:
            out[d] = p * fx[fd[i]]
    return out


def window(prices: Series, start: str, end: str) -> Optional[Tuple[float, float, str, str]]:
    """(first price on/after start, last price on/before end, d0, d1) or None
    when the series does not cover the window (starts later or ends earlier by
    more than 10 days)."""
    ds = sorted(prices)
    if not ds:
        return None
    i = bisect.bisect_left(ds, start)
    j = bisect.bisect_right(ds, end) - 1
    if i >= len(ds) or j < 0 or j <= i:
        return None
    d0, d1 = ds[i], ds[j]
    if (date.fromisoformat(d0) - date.fromisoformat(start)).days > 10 or \
            (date.fromisoformat(end) - date.fromisoformat(d1)).days > 10:
        return None
    return prices[d0], prices[d1], d0, d1


def portfolio_returns(rets: Mapping[str, Sequence[float]], weights: Mapping[str, float]) -> List[float]:
    """Constant-weight (rebalanced every period) portfolio return series."""
    keys = [k for k in weights if k in rets]
    tot = sum(weights[k] for k in keys) or 1.0
    n = min(len(rets[k]) for k in keys) if keys else 0
    return [sum(weights[k] / tot * rets[k][i] for k in keys) for i in range(n)]


def series_from_returns(rets: Sequence[float], start: float = 100.0) -> List[float]:
    out, v = [start], start
    for r in rets:
        v *= 1 + r
        out.append(v)
    return out


# ── stress ──────────────────────────────────────────────────────────────────

# Stand-ins for a holding whose own history does not cover a stress window, by asset class. Series are total-return (adjusted close) in the
# base currency. A class with no entry, or whose stand-in does not cover the window, is NOT stressed: no number is invented for it.
# `FLAT` means "assumed unchanged" (money-market funds and cash: carry is ignored, capital loss is not modelled).
FLAT = "flat"
STAND_INS: Dict[str, str] = {
    "equity": "^SP500TR",          # S&P 500 total return: a US large-cap stand-in, not the holding's own market
    "bond": "AGG",                 # US aggregate bond ETF, adjusted close
    "money_market": FLAT,
    "real_estate": "VNQ",          # US listed real estate ETF
    "commodity": "GLD",            # gold ETF: a stand-in for commodities in general
    "crypto": "BTC-USD",
}
_CLASS_WORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("money_market", ("money market", "moneymarket", "monetario", "overnight", "ultrashort", "ultra short", "cash")),
    ("bond", ("bond", "fixed income", "fixed-income", "treasury", "treasuries", "aggregate", "obblig", "gilt", "govt", "government")),
    ("real_estate", ("real estate", "reit", "property", "immobil")),
    ("crypto", ("crypto", "bitcoin", "ethereum")),
    ("commodity", ("commodit", "gold", "silver", "oro fisico", "precious")),
    ("equity", ("equity", "stock", "azion", "msci", "s&p", "ftse", "stoxx", "nasdaq", "dax", "nikkei", "russell")),
)


def classify_asset(*texts: object) -> Optional[str]:
    """Asset class of a holding from the labels the portfolio tool gives it (class, sub-class, name), or None when they say nothing usable.
    The first label that matches a class wins, so give the most specific one first."""
    for t in texts:
        low = str(t or "").strip().lower()
        if not low:
            continue
        for cls, words in _CLASS_WORDS:
            if any(w in low for w in words):
                return cls
    return None


def stress_scenario(prices: Mapping[str, Series], weights: Mapping[str, float], start: str, end: str,
                    proxies: Optional[Mapping[str, object]] = None, classes: Optional[Mapping[str, Optional[str]]] = None) -> Dict[str, object]:
    """Weighted return of the holdings over the window. A holding whose history does not cover the window takes the stand-in of ITS asset
    class (`classes[symbol]` looked up in `proxies`: a price series, or the marker `FLAT` = unchanged) and is
    listed in `proxied`; a holding with no class, or whose class has no stand-in covering the window, is listed in `missing` ("not stressed
    (no proxy)") and left out: the remaining weights are renormalised and `coverage` says how much of the portfolio the number describes.
    An equity index is never applied to another class."""
    parts: Dict[str, float] = {}
    proxied: List[str] = []
    used: Dict[str, str] = {}
    missing: List[str] = []
    for sym, w in weights.items():
        win = window(prices[sym], start, end) if sym in prices else None
        if win and win[0] > 0:
            parts[sym] = win[1] / win[0] - 1
            continue
        cls = (classes or {}).get(sym)
        px = (proxies or {}).get(cls) if cls else None
        pw = window(px, start, end) if isinstance(px, dict) else None
        if px == FLAT or (pw and pw[0] > 0):
            parts[sym] = 0.0 if px == FLAT else pw[1] / pw[0] - 1  # type: ignore[index]
            proxied.append(sym)
            used[sym] = cls or ""
        else:
            missing.append(sym)
    covered = sum(weights[s] for s in parts)
    total = sum(weights.values()) or 1.0
    ret = sum(weights[s] * r for s, r in parts.items()) / covered if covered else None
    return {"return": ret, "per_holding": parts, "proxied": proxied, "proxy_class": used, "missing": missing,
            "coverage": covered / total}


def shock_grid(class_values: Mapping[str, float], equity_shocks: Sequence[float], rate_shocks: Sequence[float],
               duration: float) -> List[Dict[str, float]]:
    """Instant shocks on the current allocation by asset class. `equity_shocks`
    are fractions (-0.3), `rate_shocks` percentage points (+1.0); bonds move by
    -duration × Δrate; cash and other classes do not move."""
    eq = sum(v for k, v in class_values.items() if "equit" in k.lower() or "stock" in k.lower())
    bd = sum(v for k, v in class_values.items() if "fixed" in k.lower() or "bond" in k.lower())
    total = sum(class_values.values()) or 1.0
    rows = []
    for es in equity_shocks:
        for rs in rate_shocks:
            pnl = eq * es + bd * (-duration * rs / 100.0)
            rows.append({"equity_shock": es, "rate_shock": rs, "pnl": pnl, "pct_of_total": pnl / total})
    return rows


# ── Monte Carlo ─────────────────────────────────────────────────────────────

def arithmetic_from_cagr(cagr: float, sigma: float) -> float:
    """The ARITHMETIC annual mean return `mu` that makes the simulated MEDIAN growth equal a historical compound rate `cagr`, for annual
    volatility `sigma` (both fractions). `monte_carlo` draws log returns with mean `ln(1+mu) - sigma^2/2`, so the median path grows at
    `(1+mu) * exp(-sigma^2/2)`; inverting that gives `(1+cagr) * exp(sigma^2/2) - 1`. Feeding a CAGR straight in as `mu` would subtract the
    volatility drag a second time."""
    return (1 + cagr) * math.exp(0.5 * sigma * sigma) - 1



def monte_carlo(initial: float, monthly: float, years: int, mu: float, sigma: float, goal: float,
                inflation: float = 0.0, cost: float = 0.0, contribution_growth: float = 0.0,
                paths: int = 5000, seed: int = 42) -> Dict[str, object]:
    """Lognormal monthly returns. `mu` is the expected ARITHMETIC annual NOMINAL
    return, `sigma` the annual volatility, `cost` the annual cost (TER) taken
    from the return; `goal` is in TODAY's money (real): terminal values are
    deflated by `inflation`. Contributions are made at the start of each month
    and grow by `contribution_growth` per year. Seeded: same inputs, same
    answer."""
    rng = random.Random(seed)
    n = years * 12
    net = max(-0.99, mu - cost)
    m_log = math.log(1 + net) - 0.5 * sigma * sigma          # so that E[growth] = 1 + net
    mm, ss = m_log / 12, sigma / math.sqrt(12)
    finals: List[float] = []
    by_year: Dict[int, List[float]] = {y: [] for y in range(1, years + 1)}
    paid = initial
    c = monthly
    for y in range(years):
        paid += c * 12
        c *= 1 + contribution_growth
    for _ in range(paths):
        v, c = initial, monthly
        for t in range(n):
            if t % 12 == 0 and t > 0:
                c *= 1 + contribution_growth
            v = (v + c) * math.exp(rng.gauss(mm, ss))
            if (t + 1) % 12 == 0:
                by_year[(t + 1) // 12].append(v / (1 + inflation) ** ((t + 1) / 12))
        finals.append(v / (1 + inflation) ** years)
    hit = sum(1 for v in finals if v >= goal) / paths
    pct = {p: quantile(finals, p / 100) for p in (5, 10, 25, 50, 75, 90, 95)}
    yearly = {y: (quantile(v, 0.1), quantile(v, 0.5), quantile(v, 0.9)) for y, v in by_year.items() if v}
    return {"probability": hit, "percentiles": pct, "yearly": yearly, "paid_in": paid, "paths": paths, "seed": seed}


# ── holdings overlap ────────────────────────────────────────────────────────

def overlap(a: Sequence[Mapping[str, object]], b: Sequence[Mapping[str, object]]) -> Dict[str, object]:
    """Overlap of two lists of top holdings (`name`, `weight_pct`, optional
    `isin`): sum of min(weight) over common holdings. It is a LOWER BOUND:
    only the published top holdings are compared."""
    def key(h: Mapping[str, object]) -> str:
        return str(h.get("isin") or str(h.get("name", "")).strip().lower())
    wb = {key(h): float(h.get("weight_pct") or 0) for h in b}
    common = []
    for h in a:
        k = key(h)
        if k in wb:
            common.append((str(h.get("name")), min(float(h.get("weight_pct") or 0), wb[k])))
    return {"overlap_pct": sum(w for _, w in common), "common": common}
