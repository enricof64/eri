# SPDX-License-Identifier: MPL-2.0
"""Call budget for market providers (SPEC 942.5, the discipline of the bank call guard of §932, in market terms).

Market providers have no legal quota per session, but the free tiers are tiny and a loop must never burn them.
This module is the ledger interface the registry asks BEFORE every provider call:

* a **daily cap per provider** (`FINANCE_PORTFOLIO_MAX_CALLS_PER_PROVIDER_DAY`, default 300; each provider ships a lower
  default of its own when its free tier is smaller, overridable with `FINANCE_PRICE_<ID>_MAX_CALLS_DAY`);
* an optional **monthly cap** (a provider whose free tier is counted per month);
* a persisted **block** (the breaker's six hours, the 429 block of six hours);
* **fail closed**: a ledger that cannot be read or written raises :class:`LedgerUnavailable` and the registry makes no
  call at all.

The ledger stores counts, days and statuses. Never a URL, a symbol, an amount or a key. The Postgres implementation
(`finance.market_call`) comes with slice P3 and implements the same :class:`MarketLedger` protocol; the SQLite and memory
ledgers here are what the registry runs on until then (and what the tests use).
"""
from __future__ import annotations

import os
import sqlite3
import threading
from typing import Dict, Optional, Protocol, Tuple

DEFAULT_CAP = 300
# Default daily caps below each provider's published free tier (see the provider modules for the documented limits).
PROVIDER_DEFAULT_CAPS: Dict[str, int] = {
    "yahoo": 300, "finnhub": 300, "alphavantage": 20, "marketdata": 80, "boerse_frankfurt": 50,
    "metalprice": 3, "ustreasury": 10, "custom": 50,
}
PROVIDER_MONTHLY_CAPS: Dict[str, int] = {"metalprice": 60}

# Literal names so `scripts/env-audit.py` sees them.
ENV_GLOBAL_CAP = "FINANCE_PORTFOLIO_MAX_CALLS_PER_PROVIDER_DAY"
ENV_PROVIDER_CAP = {
    "alphavantage": "FINANCE_PRICE_ALPHAVANTAGE_MAX_CALLS_DAY",
    "marketdata": "FINANCE_PRICE_MARKETDATA_MAX_CALLS_DAY",
    "boerse_frankfurt": "FINANCE_PRICE_BOERSE_FRANKFURT_MAX_CALLS_DAY",
    "metalprice": "FINANCE_PRICE_METALPRICE_MAX_CALLS_DAY",
    "ustreasury": "FINANCE_PRICE_USTREASURY_MAX_CALLS_DAY",
    "custom": "FINANCE_PRICE_CUSTOM_MAX_CALLS_DAY",
    "yahoo": "FINANCE_PRICE_YAHOO_MAX_CALLS_DAY",
    "finnhub": "FINANCE_PRICE_FINNHUB_MAX_CALLS_DAY",
}


class LedgerUnavailable(Exception):
    """The ledger cannot be read or written: the registry makes no call (fail closed)."""


def _int_env(name: str) -> Optional[int]:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return None
    try:
        v = int(raw)
    except ValueError:
        return None
    return v if v >= 0 else None


def daily_cap(provider: str) -> int:
    """Explicit per-provider override, else min(provider default, global cap)."""
    if provider.startswith("custom_"):
        provider = "custom"
    env = ENV_PROVIDER_CAP.get(provider)
    over = _int_env(env) if env else None
    if over is not None:
        return over
    glob = _int_env(ENV_GLOBAL_CAP)
    glob = DEFAULT_CAP if glob is None else glob
    return min(PROVIDER_DEFAULT_CAPS.get(provider, DEFAULT_CAP), glob)


def monthly_cap(provider: str) -> Optional[int]:
    return PROVIDER_MONTHLY_CAPS.get(provider)


class MarketLedger(Protocol):
    def reserve(self, provider: str, day: str, cap: int, monthly: Optional[int] = None) -> bool: ...
    def adjust(self, provider: str, day: str, delta: int) -> None: ...
    def count(self, provider: str, day: str) -> int: ...
    def month_count(self, provider: str, month: str) -> int: ...
    def note(self, provider: str, day: str, status: str) -> None: ...
    def blocked_until(self, provider: str) -> Optional[float]: ...
    def block(self, provider: str, until: float, reason: str) -> None: ...
    def clear_block(self, provider: str) -> None: ...


class MemoryMarketLedger:
    """In-process ledger (tests, dry runs). Atomic under a lock."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._n: Dict[Tuple[str, str], int] = {}
        self._status: Dict[Tuple[str, str, str], int] = {}
        self._block: Dict[str, Tuple[float, str]] = {}
        self.broken = False                      # tests: simulate an unreadable ledger

    def _check(self) -> None:
        if self.broken:
            raise LedgerUnavailable("market ledger unavailable")

    def count(self, provider: str, day: str) -> int:
        self._check()
        return self._n.get((provider, day), 0)

    def month_count(self, provider: str, month: str) -> int:
        self._check()
        return sum(n for (p, d), n in self._n.items() if p == provider and d.startswith(month))

    def reserve(self, provider: str, day: str, cap: int, monthly: Optional[int] = None) -> bool:
        with self._lock:
            self._check()
            if self._n.get((provider, day), 0) >= cap:
                return False
            if monthly is not None and self.month_count(provider, day[:7]) >= monthly:
                return False
            self._n[(provider, day)] = self._n.get((provider, day), 0) + 1
            return True

    def adjust(self, provider: str, day: str, delta: int) -> None:
        with self._lock:
            self._check()
            self._n[(provider, day)] = max(0, self._n.get((provider, day), 0) + delta)

    def note(self, provider: str, day: str, status: str) -> None:
        with self._lock:
            self._check()
            k = (provider, day, status)
            self._status[k] = self._status.get(k, 0) + 1

    def statuses(self, provider: str, day: str) -> Dict[str, int]:
        return {s: n for (p, d, s), n in self._status.items() if p == provider and d == day}

    def blocked_until(self, provider: str) -> Optional[float]:
        self._check()
        b = self._block.get(provider)
        return b[0] if b else None

    def block(self, provider: str, until: float, reason: str) -> None:
        with self._lock:
            self._check()
            self._block[provider] = (until, reason[:40])

    def clear_block(self, provider: str) -> None:
        with self._lock:
            self._check()
            self._block.pop(provider, None)


class SqliteMarketLedger:
    """File-backed ledger, same contract: a restart or a `docker exec` cannot reset the day's count."""

    def __init__(self, path: str) -> None:
        self._lock = threading.Lock()
        try:
            self._db = sqlite3.connect(path, check_same_thread=False)
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS market_call (provider TEXT NOT NULL, day TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, "
                "PRIMARY KEY (provider, day));"
                "CREATE TABLE IF NOT EXISTS market_call_status (provider TEXT NOT NULL, day TEXT NOT NULL, status TEXT NOT NULL, "
                "n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (provider, day, status));"
                "CREATE TABLE IF NOT EXISTS market_block (provider TEXT PRIMARY KEY, until REAL NOT NULL, reason TEXT NOT NULL);")
            self._db.commit()
        except (sqlite3.Error, OSError) as e:
            raise LedgerUnavailable(f"market ledger cannot be opened ({type(e).__name__})") from None

    def _x(self, sql: str, args: tuple = (), *, write: bool = False):
        try:
            with self._lock:
                cur = self._db.execute(sql, args)
                row = cur.fetchall()
                if write:
                    self._db.commit()
                return row
        except sqlite3.Error as e:
            raise LedgerUnavailable(f"market ledger unavailable ({type(e).__name__})") from None

    def count(self, provider: str, day: str) -> int:
        r = self._x("SELECT n FROM market_call WHERE provider=? AND day=?", (provider, day))
        return r[0][0] if r else 0

    def month_count(self, provider: str, month: str) -> int:
        r = self._x("SELECT COALESCE(SUM(n),0) FROM market_call WHERE provider=? AND day LIKE ?", (provider, month + "%"))
        return int(r[0][0])

    def reserve(self, provider: str, day: str, cap: int, monthly: Optional[int] = None) -> bool:
        try:
            with self._lock:
                self._db.execute("BEGIN IMMEDIATE")
                try:
                    r = self._db.execute("SELECT n FROM market_call WHERE provider=? AND day=?", (provider, day)).fetchone()
                    used = r[0] if r else 0
                    ok = used < cap
                    if ok and monthly is not None:
                        m = self._db.execute("SELECT COALESCE(SUM(n),0) FROM market_call WHERE provider=? AND day LIKE ?",
                                             (provider, day[:7] + "%")).fetchone()[0]
                        ok = m < monthly
                    if ok:
                        self._db.execute("INSERT INTO market_call (provider, day, n) VALUES (?,?,1) "
                                         "ON CONFLICT(provider, day) DO UPDATE SET n = n + 1", (provider, day))
                    self._db.execute("COMMIT")
                    return ok
                except Exception:
                    self._db.execute("ROLLBACK")
                    raise
        except sqlite3.Error as e:
            raise LedgerUnavailable(f"market ledger unavailable ({type(e).__name__})") from None

    def adjust(self, provider: str, day: str, delta: int) -> None:
        self._x("INSERT INTO market_call (provider, day, n) VALUES (?,?,MAX(0,?)) "
                "ON CONFLICT(provider, day) DO UPDATE SET n = MAX(0, n + ?)", (provider, day, delta, delta), write=True)

    def note(self, provider: str, day: str, status: str) -> None:
        self._x("INSERT INTO market_call_status (provider, day, status, n) VALUES (?,?,?,1) "
                "ON CONFLICT(provider, day, status) DO UPDATE SET n = n + 1", (provider, day, status[:24]), write=True)

    def blocked_until(self, provider: str) -> Optional[float]:
        r = self._x("SELECT until FROM market_block WHERE provider=?", (provider,))
        return r[0][0] if r else None

    def block(self, provider: str, until: float, reason: str) -> None:
        self._x("INSERT OR REPLACE INTO market_block VALUES (?,?,?)", (provider, until, reason[:40]), write=True)

    def clear_block(self, provider: str) -> None:
        self._x("DELETE FROM market_block WHERE provider=?", (provider,), write=True)
