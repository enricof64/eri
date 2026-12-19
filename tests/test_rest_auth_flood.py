# SPDX-License-Identifier: MPL-2.0
"""REST auth under a flood of unknown bearer tokens: the lookup runs OFF the event loop, through a bounded
gate (never more than MAX_DB_VERIFY connections), denials are remembered, a noisy peer is answered 429 without
touching the database, and every cache is bounded."""
import hashlib
import importlib
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
import rest_auth  # noqa: E402


class Probe:
    """conn_factory double: records where and how concurrently it is used."""

    def __init__(self, valid=(), delay=0.0):
        self.valid, self.delay = set(valid), delay
        self.calls = 0
        self.threads = set()
        self.open = self.peak = 0
        self._l = threading.Lock()

    def __call__(self):
        probe = self
        with self._l:
            self.calls += 1
            self.open += 1
            self.peak = max(self.peak, self.open)
            self.threads.add(threading.current_thread())

        class Cur:
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def execute(s, sql, params):
                time.sleep(probe.delay)
                s.h = params[0]
            def fetchone(s):
                return ("alice", None) if s.h in probe.valid else None

        class Conn:
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def cursor(s): return Cur()
            def rollback(s): pass
            def close(s):
                with probe._l:
                    probe.open -= 1
        return Conn()


@pytest.fixture
def app_probe(monkeypatch):
    monkeypatch.setenv("REST_AUTH_MODE", "enforce")
    importlib.reload(rest_auth)
    def make(**kw):
        probe = Probe(**kw)
        app = FastAPI()
        rest_auth.install(app, probe)

        @app.get("/x")
        async def x():
            return {"ok": True}
        return TestClient(app), probe
    yield make
    importlib.reload(rest_auth)


def _bearer(t):
    return {"Authorization": f"Bearer {t}"}


def test_lookup_runs_off_the_event_loop(app_probe):
    c, probe = app_probe()
    assert c.get("/x", headers=_bearer("sbmcp_random1")).status_code == 401
    assert probe.calls == 1
    assert threading.main_thread() not in probe.threads and probe.threads


def test_flood_is_capped_and_peer_gets_429_without_db(app_probe):
    c, probe = app_probe(delay=0.01)
    codes = [c.get("/x", headers=_bearer(f"sbmcp_rnd{i}")).status_code for i in range(rest_auth.FAIL_LIMIT + 40)]
    assert codes[:rest_auth.FAIL_LIMIT] == [401] * rest_auth.FAIL_LIMIT
    assert set(codes[rest_auth.FAIL_LIMIT:]) == {429}
    assert probe.calls == rest_auth.FAIL_LIMIT              # the 40 extra never reached the database
    assert probe.peak <= rest_auth.MAX_DB_VERIFY


def test_parallel_flood_never_exceeds_the_connection_cap(app_probe, monkeypatch):
    monkeypatch.setattr(rest_auth, "_fail_window", rest_auth.FailureWindow(10 ** 6))
    c, probe = app_probe(delay=0.05)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(40) as ex:
        codes = list(ex.map(lambda i: c.get("/x", headers=_bearer(f"sbmcp_par{i}")).status_code, range(120)))
    assert set(codes) <= {401, 503}
    assert probe.peak <= rest_auth.MAX_DB_VERIFY


def test_denial_is_cached_and_a_valid_token_still_works(app_probe):
    good = "sbmcp_good"
    c, probe = app_probe(valid={hashlib.sha256(good.encode()).hexdigest()})
    for _ in range(5):
        assert c.get("/x", headers=_bearer("sbmcp_bad")).status_code == 401
    assert probe.calls == 1
    assert c.get("/x", headers=_bearer(good)).status_code == 200
    assert c.get("/x", headers=_bearer(good)).status_code == 200
    assert probe.calls == 2


def test_oversized_token_never_reaches_the_database(app_probe):
    c, probe = app_probe()
    assert c.get("/x", headers=_bearer("a" * 5000)).status_code == 401
    assert probe.calls == 0


def test_caches_are_bounded_and_denials_do_not_evict_grants():
    t = rest_auth._cache
    t.clear()
    rest_auth._bounded_put(t, "keep", (1e18, "alice"), 3)
    for i in range(10):
        rest_auth._bounded_put(rest_auth._neg_cache, f"n{i}", 1e18, 4)
    assert len(rest_auth._neg_cache) == 4 and "keep" in t
    for i in range(10):
        rest_auth._bounded_put(rest_auth._caps, f"c{i}", True, 5)
    assert len(rest_auth._caps) == 5


def test_failure_window_resets():
    w = rest_auth.FailureWindow(2, window=10)
    w.note("ip", 0); w.note("ip", 1)
    assert w.tripped("ip", 2) and not w.tripped("ip", 11) and not w.tripped("other", 2)


def test_bounded_put_is_thread_safe():
    """The caches are written from the threadpool: without a lock `move_to_end` raised KeyError when
    another thread had just evicted the key."""
    table = rest_auth.OrderedDict()
    errors = []

    def worker(n):
        try:
            for i in range(3000):
                rest_auth._bounded_put(table, f"{n}-{i % 50}", i, 8)
        except Exception as e:      # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors, errors[:1]
    assert len(table) <= 8
