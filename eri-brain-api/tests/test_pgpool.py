# SPDX-License-Identifier: MPL-2.0
"""The request-time connection pool: reuse, reset on the way back, never blocking, never a different behaviour."""
from __future__ import annotations

import types

from conftest import srv  # noqa: F401  (wires the brain_api package)
from brain_api.pgpool import Pool, PooledConn


class FakeConn:
    opened = 0

    def __init__(self):
        FakeConn.opened += 1
        self.closed = 0
        self.autocommit = False
        self.status = 0                     # TRANSACTION_STATUS_IDLE
        self.rollbacks = 0
        self.alive = True
        owner = self

        class Info:
            transaction_status = property(lambda _s: owner.status)
        self.info = Info()

    def rollback(self):
        self.rollbacks += 1
        if not self.alive:
            raise RuntimeError("gone")
        self.status = 0

    def close(self):
        self.closed = 1

    def cursor(self):
        c = self

        class Cur:
            def execute(self, sql):
                if not c.alive:
                    raise RuntimeError("gone")

            def fetchone(self):
                return (1,)

            def close(self):
                pass
        return Cur()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.status = 0
        return False


def _pool(**kw):
    FakeConn.opened = 0
    return Pool(FakeConn, **kw)


def test_a_returned_connection_is_reused():
    p = _pool()
    a = p.acquire(); raw = a._conn; a.close()
    b = p.acquire()
    assert b._conn is raw and FakeConn.opened == 1 and p.stats["hits"] == 1


def test_close_rolls_back_and_resets_autocommit():
    p = _pool()
    a = p.acquire(); a.autocommit = True; a._conn.status = 2        # left idle-in-transaction
    raw = a._conn; a.close()
    assert raw.autocommit is False and raw.rollbacks == 1 and raw.closed == 0
    assert p.acquire()._conn is raw


def test_a_connection_that_cannot_be_reset_is_closed_not_reused():
    p = _pool()
    a = p.acquire(); raw = a._conn; raw.alive = False; a.close()
    assert raw.closed == 1
    assert p.acquire()._conn is not raw


def test_still_busy_after_rollback_is_closed():
    p = _pool()
    a = p.acquire(); raw = a._conn
    raw.rollback = lambda: setattr(raw, "status", 2)                  # rollback did not bring it back to idle
    a.close()
    assert raw.closed == 1


def test_never_blocks_and_never_keeps_more_than_max_idle():
    p = _pool(max_idle=2)
    held = [p.acquire() for _ in range(5)]                            # five at once: five connections, no waiting
    assert FakeConn.opened == 5
    raws = [h._conn for h in held]
    for h in held:
        h.close()
    assert sum(r.closed for r in raws) == 3 and len(p._idle) == 2


def test_idle_longer_than_ping_is_checked_and_a_dead_one_replaced(monkeypatch):
    p = _pool(ping_s=10)
    a = p.acquire(); raw = a._conn; a.close()
    raw.alive = False
    import time as _t
    real = _t.monotonic
    monkeypatch.setattr("brain_api.pgpool.time.monotonic", lambda: real() + 60)
    b = p.acquire()
    assert b._conn is not raw and raw.closed == 1 and p.stats["discarded"] == 1


def test_close_twice_and_context_manager_return_it_once_and_a_dropped_wrapper_never_does():
    p = _pool()
    a = p.acquire()
    with a as same:
        assert same is a
    a.close(); a.close()
    assert len(p._idle) == 1
    b = p.acquire(); raw = b._conn
    del b                                                            # dropped without close(): NOT handed back (a cursor may still use it)
    import gc; gc.collect()
    assert len(p._idle) == 0 and raw.closed == 0


def test_closed_reads_true_after_close():
    p = _pool()
    a = p.acquire(); assert not a.closed
    a.close(); assert a.closed


def test_store_get_pg_conn_modes(monkeypatch):
    from brain_api import store
    made = []
    monkeypatch.setattr(store, "_connect", lambda long_running=False: made.append(long_running) or FakeConn())
    monkeypatch.setattr(store, "_pool", None)
    monkeypatch.setattr(store, "PG_POOL_MAX", 3)
    c1 = store.get_pg_conn(); assert isinstance(c1, PooledConn); c1.close()
    c2 = store.get_pg_conn(); assert c2._conn is not None and made == [False]      # reused: no second connect
    c2.close()
    assert not isinstance(store.get_pg_conn(pooled=False), PooledConn)             # session state: always fresh
    assert not isinstance(store.get_pg_conn(long_running=True), PooledConn)
    monkeypatch.setattr(store, "PG_POOL_MAX", 0)
    assert not isinstance(store.get_pg_conn(), PooledConn)                         # switched off
