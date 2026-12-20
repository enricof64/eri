# SPDX-License-Identifier: MPL-2.0
"""A small, non-blocking pool of request-time Postgres connections (Phase 0: "connection per request").

`get_pg_conn()` used to open a new connection on every call: ~9-10 ms of TCP, authentication and session set-up
before the first query (measured in the 19/12 baseline). Now a request takes an idle connection and `close()` hands
it back.

Rules, chosen so that no caller can tell the difference:

* It never waits and never refuses: with nothing idle it opens a new connection (exactly what happened before), and
  on `close()` a connection that does not fit in the idle set is really closed.
* `close()` rolls back whatever the caller left open (a read-only route never commits), puts `autocommit` back to
  False and keeps the connection only if it is then idle; a broken or still-busy one is closed.
* A connection idle for more than `ping_s` is checked with `SELECT 1` before reuse (a Postgres restart or an
  idle-session timeout kills it silently).
* A wrapper that is dropped without `close()` hands its connection back when it is garbage collected: a leak costs
  nothing more than it did before.
* `BRAIN_PG_POOL_MAX=0` turns the pool off. Long-running work and the session-level advisory lock of
  `POST /v1/sessions/` never use it.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, Optional, Tuple

try:  # the unit tests' psycopg2 double has no `extensions`
    import psycopg2.extensions as _ext
    _TX_IDLE = _ext.TRANSACTION_STATUS_IDLE
except Exception:  # pragma: no cover
    _TX_IDLE = 0


class PooledConn:
    """The pool's connection as the routes see it: everything is the real connection's, except `close()`."""

    __slots__ = ("_conn", "_owner", "_returned")

    def __init__(self, conn, owner):
        object.__setattr__(self, "_conn", conn)
        object.__setattr__(self, "_owner", owner)
        object.__setattr__(self, "_returned", False)

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __setattr__(self, name, value):
        setattr(self._conn, name, value)

    def __enter__(self):
        self._conn.__enter__()
        return self

    def __exit__(self, *exc):
        return self._conn.__exit__(*exc)

    @property
    def closed(self):
        return 1 if self._returned else self._conn.closed

    def close(self):
        if not self._returned:
            object.__setattr__(self, "_returned", True)
            self._owner.release(self._conn)

    def __del__(self):
        try:
            self.close()
        except Exception:  # noqa: BLE001 - interpreter shutdown
            pass


class Pool:
    def __init__(self, factory: Callable[[], Any], max_idle: int = 6, ping_s: float = 30.0):
        self._factory = factory
        self.max_idle = max_idle
        self.ping_s = ping_s
        self._idle: Deque[Tuple[Any, float]] = deque()
        self._lock = threading.Lock()
        self.stats: Dict[str, int] = {"hits": 0, "opened": 0, "discarded": 0}

    def acquire(self) -> PooledConn:
        while True:
            with self._lock:
                item: Optional[Tuple[Any, float]] = self._idle.pop() if self._idle else None
            if item is None:
                break
            conn, since = item
            if not conn.closed and (self.ping_s <= 0 or time.monotonic() - since < self.ping_s or self._alive(conn)):
                self.stats["hits"] += 1
                return PooledConn(conn, self)
            self.stats["discarded"] += 1
            self._close(conn)
        self.stats["opened"] += 1
        return PooledConn(self._factory(), self)

    @staticmethod
    def _alive(conn) -> bool:
        try:
            cur = conn.cursor()
            cur.execute("SELECT 1")
            cur.fetchone()
            cur.close()
            conn.rollback()
            return True
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _close(conn) -> None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    def release(self, conn) -> None:
        keep = False
        try:
            if not conn.closed:
                if getattr(conn, "autocommit", False):
                    conn.autocommit = False
                conn.rollback()     # what a read-only route left open; a no-op when idle
                keep = conn.info.transaction_status == _TX_IDLE
        except Exception:  # noqa: BLE001
            keep = False
        if keep:
            with self._lock:
                if len(self._idle) < self.max_idle:
                    self._idle.append((conn, time.monotonic()))
                    return
        self.stats["discarded"] += 1
        self._close(conn)

    def close_all(self) -> None:
        with self._lock:
            items, self._idle = list(self._idle), deque()
        for conn, _ in items:
            self._close(conn)
