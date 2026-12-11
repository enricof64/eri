# SPDX-License-Identifier: AGPL-3.0-only
"""Market-data provider layer: HTTP with cache, rate limit, retry and provenance.

Rules every provider module follows (they are what the tests pin):

* Only instrument identifiers (symbols, ISINs, currency codes), date ranges and
  public series ids ever leave this process. Never an amount, a quantity, a
  holding list with sizes, an account name or a person. Weights and euro
  figures are computed locally, after the data came back.
* Every call goes through :class:`MarketHttp`: host allow-list, per-provider
  minimum interval, timeout, retry with backoff on 429/5xx, a sqlite cache with
  a TTL per kind of data and, when the network fails, the last cached answer
  served as ``stale``.
* Every answer carries a :class:`Provenance` (provider, as-of, kind).
* A provider that needs a key and has none raises :class:`NotConfigured`; the
  routes turn it into a plain «not configured» result, not an error.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Tuple

import httpx

log = logging.getLogger("finance-agent.market")

# Defence in depth next to the compose egress allow-list: a bug that builds a URL
# from user text cannot reach any other host.
ALLOWED_HOSTS = frozenset({
    "query1.finance.yahoo.com", "query2.finance.yahoo.com",
    "data-api.ecb.europa.eu", "ec.europa.eu",
    "api.stlouisfed.org",
    "finnhub.io",
    "data.sec.gov", "www.sec.gov",
    "www.justetf.com",
    "api.openfigi.com",
})

UA = "ERI-Finance/1.0"

# seconds
TTL_QUOTE = 60
TTL_INTRADAY = 300
TTL_DAILY = 3600
TTL_SEARCH = 6 * 3600
TTL_FX = 3600
TTL_MACRO = 12 * 3600
TTL_NEWS = 900
TTL_CALENDAR = 6 * 3600
TTL_PROFILE = 7 * 86400
STALE_MAX = 7 * 86400          # an expired answer older than this is never served


class MarketError(Exception):
    """Base: the data could not be had (the message is for the model)."""


class NotConfigured(MarketError):
    def __init__(self, provider: str, env: str):
        super().__init__(f"{provider}: not configured (the operator must set {env}); this data is unavailable.")
        self.provider, self.env = provider, env


class NotFound(MarketError):
    pass


class ProviderUnavailable(MarketError):
    pass


@dataclass
class Provenance:
    provider: str
    asof: str = ""                 # ISO date/time of the data, "" when unknown
    kind: str = "delayed"          # realtime | delayed | eod | monthly | static | derived
    cached: bool = False
    stale: bool = False
    note: str = ""

    def line(self) -> str:
        bits = [self.provider]
        if self.asof:
            bits.append(f"as of {self.asof}")
        bits.append({"eod": "end of day", "delayed": "may be delayed", "realtime": "real time",
                     "monthly": "monthly data", "static": "static reference", "derived": "derived"}.get(self.kind, self.kind))
        if self.stale:
            bits.append("STALE: provider unreachable, last saved answer")
        elif self.cached:
            bits.append("cached")
        if self.note:
            bits.append(self.note)
        return "Source: " + ", ".join(bits)

    def merge(self, other: "Provenance") -> "Provenance":
        names = self.provider if other.provider in self.provider else f"{self.provider} + {other.provider}"
        return Provenance(names, max(self.asof, other.asof), "derived" if self.kind != other.kind else self.kind,
                          self.cached and other.cached, self.stale or other.stale)


def env_secret(name: str) -> str:
    """`NAME` from the environment, else the contents of the file `NAME_FILE`."""
    v = (os.environ.get(name) or "").strip()
    if v:
        return v
    path = (os.environ.get(name + "_FILE") or "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            log.warning("cannot read %s_FILE", name)
    return ""


def need_key(provider: str, env: str) -> str:
    k = env_secret(env)
    if not k:
        raise NotConfigured(provider, f"{env} or {env}_FILE")
    return k


# ── cache ────────────────────────────────────────────────────────────────────

class Cache:
    """sqlite key/value with expiry. Falls back to memory when the file cannot
    be opened (read-only container): then it only lives as long as the process."""

    def __init__(self, path: str = ""):
        self._lock = threading.Lock()
        self._puts = 0
        self.path = path
        try:
            if path and path != ":memory:":
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            self._db = sqlite3.connect(path or ":memory:", check_same_thread=False)
        except (sqlite3.Error, OSError):
            log.warning("market cache %r not writable: in-memory cache", path)
            self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL, "
                         "stored REAL NOT NULL, expires REAL NOT NULL)")

    def get(self, key: str, now: float, allow_stale: bool = False) -> Optional[Tuple[str, float, bool]]:
        with self._lock:
            row = self._db.execute("SELECT v, stored, expires FROM kv WHERE k=?", (key,)).fetchone()
        if not row:
            return None
        v, stored, expires = row
        if expires >= now:
            return v, stored, False
        if allow_stale and now - stored <= STALE_MAX:
            return v, stored, True
        return None

    def put(self, key: str, value: str, ttl: float, now: float) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO kv VALUES (?,?,?,?)", (key, value, now, now + ttl))
            self._puts += 1
            if self._puts % 200 == 0:
                self._db.execute("DELETE FROM kv WHERE stored < ?", (now - STALE_MAX,))
            self._db.commit()

    def prune(self, now: float) -> None:
        with self._lock:
            self._db.execute("DELETE FROM kv WHERE stored < ?", (now - STALE_MAX,))
            self._db.commit()


# ── per-provider limits ──────────────────────────────────────────────────────

@dataclass(frozen=True)
class Limits:
    min_interval: float            # seconds between two requests to this provider
    timeout: float = 12.0
    retries: int = 2


LIMITS: Dict[str, Limits] = {
    "yahoo": Limits(0.4), "ecb": Limits(0.25), "eurostat": Limits(0.25), "fred": Limits(0.6),
    "finnhub": Limits(1.1), "edgar": Limits(0.25, 15.0), "justetf": Limits(2.0, 20.0, 1),
    "openfigi": Limits(2.6),
}


class MarketHttp:
    """The only door to the internet for market data."""

    def __init__(self, cache: Optional[Cache] = None, transport: Optional[httpx.AsyncBaseTransport] = None,
                 backoff: Optional[float] = None, clock=time.time):
        self.cache = cache or Cache("")
        self.transport = transport
        self.backoff = float(os.environ.get("FINANCE_MARKET_BACKOFF", "0.6")) if backoff is None else backoff
        self.clock = clock
        self._next: Dict[str, float] = {}
        self.sent: deque = deque(maxlen=200)    # last requests actually sent: tests assert on it

    @staticmethod
    def enabled() -> bool:
        return (os.environ.get("FINANCE_MARKET_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off"))

    def _key(self, provider: str, method: str, url: str, params: Optional[Mapping], body: Any) -> str:
        raw = json.dumps([provider, method, url, sorted((params or {}).items()), body], sort_keys=True, default=str)
        return hashlib.sha256(raw.encode()).hexdigest()

    async def _pace(self, provider: str) -> None:
        lim = LIMITS.get(provider, Limits(0.5))
        now = time.monotonic()
        slot = max(now, self._next.get(provider, 0.0))
        self._next[provider] = slot + lim.min_interval
        if slot > now:
            await asyncio.sleep(slot - now)

    async def fetch(self, provider: str, url: str, *, params: Optional[Mapping[str, Any]] = None,
                    headers: Optional[Mapping[str, str]] = None, method: str = "GET", json_body: Any = None,
                    ttl: float = TTL_DAILY, secret_params: Optional[Mapping[str, str]] = None,
                    secret_headers: Optional[Mapping[str, str]] = None) -> Tuple[str, Provenance]:
        """Returns (response text, Provenance with cached/stale set). `secret_*`
        go on the wire but are NOT part of the cache key and never logged."""
        if not self.enabled():
            raise NotConfigured(provider, "FINANCE_MARKET_ENABLED=1 (market data is switched off)")
        host = httpx.URL(url).host
        if host not in ALLOWED_HOSTS:
            raise MarketError(f"host {host!r} is not on the market-data allow-list")
        params = {k: v for k, v in (params or {}).items() if v is not None}
        key = self._key(provider, method, url, params, json_body)
        now = self.clock()
        hit = self.cache.get(key, now)
        if hit:
            return hit[0], Provenance(provider, cached=True)
        lim = LIMITS.get(provider, Limits(0.5))
        hdrs = {"User-Agent": UA, "Accept": "*/*", **(headers or {}), **(secret_headers or {})}
        wire = {**params, **(secret_params or {})}
        last_err = ""
        async with httpx.AsyncClient(timeout=lim.timeout, transport=self.transport, follow_redirects=False) as cli:
            for attempt in range(lim.retries + 1):
                await self._pace(provider)
                self.sent.append((method, url, dict(params), json_body))
                try:
                    r = await cli.request(method, url, params=wire or None, headers=hdrs, json=json_body)
                except httpx.HTTPError as e:
                    last_err = type(e).__name__
                else:
                    if r.status_code == 404:
                        raise NotFound(f"{provider}: not found")
                    if r.status_code in (429, 500, 502, 503, 504):
                        last_err = f"HTTP {r.status_code}"
                        try:
                            wait = min(5.0, float(r.headers.get("retry-after", "")))
                        except ValueError:
                            wait = 0.0
                        if attempt < lim.retries:
                            await asyncio.sleep(max(wait, self.backoff * (2 ** attempt)))
                        continue
                    if r.status_code >= 400:
                        raise ProviderUnavailable(f"{provider}: HTTP {r.status_code}")
                    text = r.text
                    self.cache.put(key, text, ttl, now)
                    return text, Provenance(provider)
                if attempt < lim.retries:
                    await asyncio.sleep(self.backoff * (2 ** attempt))
        stale = self.cache.get(key, now, allow_stale=True)
        if stale:
            return stale[0], Provenance(provider, cached=True, stale=True)
        raise ProviderUnavailable(f"{provider}: unreachable ({last_err})")


_HTTP: Optional[MarketHttp] = None


def http() -> MarketHttp:
    global _HTTP
    if _HTTP is None:
        _HTTP = MarketHttp(Cache(os.environ.get("FINANCE_MARKET_CACHE", "/tmp/finance-market-cache.sqlite")))
    return _HTTP


def set_http(h: Optional[MarketHttp]) -> None:
    """Tests (and nothing else) swap the client."""
    global _HTTP
    _HTTP = h


# ── input validation shared by providers and routes ──────────────────────────

SYMBOL_RE = re.compile(r"^[A-Za-z0-9^][A-Za-z0-9.=^_\-]{0,19}$")
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
CCY_RE = re.compile(r"^[A-Za-z]{3}$")


def isin_ok(s: str) -> bool:
    """Format and Luhn check digit."""
    s = (s or "").strip().upper()
    if not ISIN_RE.match(s):
        return False
    digits = "".join(str(int(c, 36)) for c in s)
    tot = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            d = d - 9 if d > 9 else d
        tot += d
    return tot % 10 == 0


def clean_text(s: Any, n: int = 200) -> str:
    """External text → one short line, no control characters."""
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", str(s or ""))
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"
