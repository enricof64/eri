# SPDX-License-Identifier: MPL-2.0
"""The connection pool of get_conn() (D0 of the data plane), offline.

`psycopg2.pool` is a double here with the same contract as psycopg2's ThreadedConnectionPool
(the real one runs in tests-realdb/test_rag_pool_real.py). What is pinned: a connection is
reused instead of opened per request, it goes back rolled back, a broken one is thrown away, an
idle one is pinged, a full pool falls back to a plain connection, long-running work and
RAG_PG_POOL_MAX=0 never touch the pool."""
from __future__ import annotations

import sys
import types

import pytest

import test_search as ts

srv = ts.srv


class Info:
    def __init__(self):
        self.transaction_status = 0


class Conn:
    n = 0

    def __init__(self):
        Conn.n += 1
        self.id = Conn.n
        self.closed = 0
        self.rollbacks = 0
        self.info = Info()
        self.dead = False
        self.executed = []

    def cursor(self, *a, **k):
        conn = self

        class Cur:
            def execute(self, sql, args=None):
                if conn.dead:
                    raise RuntimeError("server closed the connection unexpectedly")
                conn.executed.append(sql)
                conn.info.transaction_status = 2      # in transaction until rollback/commit

            def fetchone(self):
                return (1,)

            def close(self):
                pass
        return Cur()

    def rollback(self):
        if self.dead:
            raise RuntimeError("connection already closed")
        self.rollbacks += 1
        self.info.transaction_status = 0

    def commit(self):
        self.info.transaction_status = 0

    def __enter__(self):          # psycopg2: the block is a transaction, the connection stays open
        return self

    def __exit__(self, et, *_):
        self.commit() if et is None else self.rollback()

    def close(self):
        self.closed = 1


class FakeThreadedPool:
    """psycopg2.pool.ThreadedConnectionPool's contract, without locks."""

    def __init__(self, minconn, maxconn):
        self.minconn, self.maxconn = minconn, maxconn
        self._pool, self._used, self._rused, self._keys = [], {}, {}, 0

    def _connect(self, key=None):
        raise AssertionError("the subclass must override _connect")

    def getconn(self):
        self._keys += 1
        if self._pool:
            c = self._pool.pop()
            self._used[self._keys] = c
            self._rused[id(c)] = self._keys
            return c
        if len(self._used) == self.maxconn:
            raise RuntimeError("connection pool exhausted")
        return self._connect(self._keys)

    def putconn(self, conn, close=False):
        key = self._rused.pop(id(conn))
        del self._used[key]
        if close or len(self._pool) >= self.minconn:
            conn.close()
        else:
            self._pool.append(conn)

    def closeall(self):
        for c in self._pool + list(self._used.values()):
            c.close()


@pytest.fixture
def pool(monkeypatch):
    fake = types.ModuleType("psycopg2.pool")
    fake.ThreadedConnectionPool = FakeThreadedPool
    monkeypatch.setitem(sys.modules, "psycopg2.pool", fake)
    opened = []
    monkeypatch.setattr(srv, "_open_conn", lambda long_running=False: opened.append(long_running) or Conn())
    monkeypatch.setattr(srv, "PG_POOL_MAX", 2)
    monkeypatch.setattr(srv, "PG_POOL_WAIT_S", 0.01)
    monkeypatch.setattr(srv, "_POOL", {"pool": None})
    yield opened


def test_a_connection_is_reused_not_opened_per_request(pool):
    a = srv.get_conn()
    real = a._conn
    a.cursor().execute("SELECT 1")
    a.close()
    b = srv.get_conn()
    assert b._conn is real and len(pool) == 1
    b.close()


def test_close_rolls_back_what_the_route_left_open(pool):
    a = srv.get_conn()
    a.cursor().execute("SELECT * FROM eri_rag")     # a read-only route never commits
    a.close()
    assert a._conn.rollbacks >= 1 and a._conn.info.transaction_status == 0 and not a._conn.closed
    assert a.closed                                 # to the route, it is closed
    a.close()                                       # twice is harmless
    b = srv.get_conn()
    b.close()


def test_with_conn_commits_and_close_returns_it(pool):
    """rest_auth._verify_hash does `with conn, conn.cursor() as cur:` then `conn.close()`."""
    c = srv.get_conn()
    with c:
        pass
    c.close()
    assert len(srv._POOL["pool"]._pool._pool) == 1


def test_a_broken_connection_is_discarded(pool):
    a = srv.get_conn()
    a._conn.dead = True
    a.close()
    assert a._conn.closed
    b = srv.get_conn()
    assert b._conn is not a._conn and len(pool) == 2
    b.close()


def test_an_idle_connection_is_pinged_and_replaced_when_dead(pool, monkeypatch):
    a = srv.get_conn()
    real = a._conn
    a.close()
    p = srv._POOL["pool"]
    p._idle_since[id(real)] -= 3600                 # idle for an hour
    real.dead = True                                # e.g. Postgres restarted meanwhile
    b = srv.get_conn()
    assert b._conn is not real and real.closed and p.stats["discarded"] == 1
    b.close()


def test_a_full_pool_falls_back_to_a_plain_connection(pool):
    a, b = srv.get_conn(), srv.get_conn()
    c = srv.get_conn()                              # size 2: the third waits 10 ms, then opens its own
    assert isinstance(c, Conn) and srv._POOL["pool"].stats["overflow"] == 1
    c.close()
    assert c.closed
    a.close(); b.close()
    d = srv.get_conn()                              # and the pool is usable again
    assert not isinstance(d, Conn)
    d.close()


def test_long_running_work_never_uses_the_pool(pool):
    c = srv.get_conn(long_running=True)
    assert isinstance(c, Conn) and pool == [True] and srv._POOL["pool"] is None


def test_the_switch_turns_it_off(pool, monkeypatch):
    monkeypatch.setattr(srv, "PG_POOL_MAX", 0)
    c = srv.get_conn()
    assert isinstance(c, Conn) and srv._POOL["pool"] is None


def test_a_failed_connect_frees_the_slot(pool, monkeypatch):
    def boom(long_running=False):
        raise RuntimeError("could not connect")
    monkeypatch.setattr(srv, "_open_conn", boom)
    for _ in range(3):                              # more than the pool size: no slot leaks
        with pytest.raises(RuntimeError, match="could not connect"):
            srv.get_conn()
    assert srv._POOL["pool"].stats["overflow"] == 0


def test_an_empty_setting_means_the_default_not_off(monkeypatch):
    """`RAG_PG_POOL_MAX=` (an empty line in an env file) must not silently turn the pool or the caches off."""
    monkeypatch.setenv("RAG_PG_POOL_MAX", "")
    assert srv._env_num("RAG_PG_POOL_MAX", "8", int) == 8
    monkeypatch.delenv("RAG_PG_POOL_MAX")
    assert srv._env_num("RAG_PG_POOL_MAX", "8", int) == 8
    monkeypatch.setenv("RAG_PG_POOL_MAX", "0")
    assert srv._env_num("RAG_PG_POOL_MAX", "8", int) == 0
    monkeypatch.setenv("ERI_AUTH_CACHE_TTL_S", "")
    assert srv._env_num("ERI_AUTH_CACHE_TTL_S", "60") == 60.0
