# SPDX-License-Identifier: MPL-2.0
"""Guasti reali del 2026-12-08/10 e le difese aggiunte: temporanei SQLite, fette di FC,
isolamento dei flussi, stato/salute, replay, tentativi sul POST."""
import json
import time
import urllib.error
from zoneinfo import ZoneInfo

import pytest

from noop_bridge import bridge
from noop_bridge.store import BridgeState, NoopStore

from test_bridge import DEV, SRC, FakeNoopSync, FakeOW, env  # noqa: F401  (env è una fixture)

TZ = ZoneInfo("Europe/Rome")
T0 = 1_760_000_000 - 1_760_000_000 % 3600


def test_store_keeps_sqlite_temp_files_in_memory(env):  # noqa: F811
    s, noop, state = env
    db = NoopStore(noop.path)._connect()
    assert db.execute("PRAGMA temp_store").fetchone()[0] == 2        # 2 = MEMORY
    assert db.execute("PRAGMA query_only").fetchone()[0] == 1


def test_long_hr_run_is_sliced_but_complete(env, monkeypatch):  # noqa: F811
    s, noop, state = env
    monkeypatch.setattr(bridge, "HR_SLICE_S", 3600)                  # fette da un'ora
    for i in range(0, 5 * 3600, 20):                                 # 5 h, un campione ogni 20 s
        noop.hr(T0 + i, 60 + (i // 3600))
    ow = FakeOW()
    n = bridge.sync_heart_rate("alice", NoopStore(noop.path), ow, state, TZ, 60, 0)
    got = {r["startDate"]: r["value"] for r in ow.items("records")}
    assert n == len(got) == 5 * 60                                   # un secchio al minuto, nessuno perso
    assert max(got.values()) == 64.0 and min(got.values()) == 60.0


def test_hr_failure_does_not_block_daily_items(env, monkeypatch):  # noqa: F811
    s, noop, state = env
    noop.upsert("dailyMetric", {"day": "2026-10-10"}, {"restingHr": 51}, day="2026-10-10")
    noop.hr(T0, 70)

    def boom(*a, **k):
        raise RuntimeError("disk I/O error")
    monkeypatch.setattr(bridge, "sync_heart_rate", boom)
    ow = FakeOW()
    with pytest.raises(RuntimeError):
        bridge.sync_user("alice", noop.path, {}, s, state, ow=ow)
    assert [r["type"] for r in ow.items("records")] == ["RESTING_HEART_RATE"]   # la giornata è partita


def test_run_once_records_failures_and_recovery_in_status(env, monkeypatch):  # noqa: F811
    s, noop, state = env
    noop.hr(T0, 70)
    conns = {"users": {"alice": {"url": "http://ow", "token": "t", "user_id": "u"}}}
    s.wearables_bases = ("http://ow",)
    s.brain_token = "svc"
    monkeypatch.setattr(bridge, "sync_user", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    for _ in range(3):
        bridge.run_once(s, state, {}, fetch=lambda *a: conns)
    bridge.write_status(s, state)
    status = json.loads((s.heartbeat.parent / "status.json").read_text())
    st = status["users"]["alice"]
    assert st["consecutive_failures"] == 3 and st["last_error"].startswith("RuntimeError")
    assert st["hr_backlog_rows"] == 1
    assert bridge.health_problems(status, s.interval_min)            # 3 fallimenti → non sano
    monkeypatch.setattr(bridge, "sync_user", lambda *a, **k: {"units": 0, "hr": 0})
    bridge.run_once(s, state, {}, fetch=lambda *a: conns)
    bridge.write_status(s, state)
    status = json.loads((s.heartbeat.parent / "status.json").read_text())
    assert bridge.health_problems(status, s.interval_min) == []


def test_health_flags_stale_status():
    old = {"written": int(time.time()) - 7200, "users": {}}
    assert "fermato" in bridge.health_problems(old, 15)[0]


def test_replay_resends_recent_days_only(env):  # noqa: F811
    s, noop, state = env
    now = int(time.time())
    for i in range(0, 600, 20):
        noop.hr(now - 10 * 86400 + i, 60)                            # vecchio (10 giorni fa)
    for i in range(0, 600, 20):
        noop.hr(now - 3600 + i, 80)                                  # recente (inserito dopo)
    noop.upsert("dailyMetric", {"day": "2026-10-10"}, {"restingHr": 51}, day="2026-10-10")
    bridge.sync_user("alice", noop.path, {}, s, state, ow=FakeOW())
    store = NoopStore(noop.path)
    rid = store.hr_rowid_before(now - 2 * 86400)
    state.put("alice", "hr_rowid", str(rid))
    assert state.forget_mutable("alice") == 1                        # solo la giornata: le notti restano
    ow = FakeOW()
    out = bridge.sync_user("alice", noop.path, {}, s, state, ow=ow)
    assert out["units"] == 1                                         # la giornata è rimandata
    assert {r["value"] for r in ow.items("records") if r["type"] == "HEART_RATE"} == {80.0}


class _Resp:
    def __init__(self, status): self.status = status
    def __enter__(self): return self
    def __exit__(self, *a): return False


def test_post_retries_transient_errors_then_succeeds():
    calls = []

    def opener(req, timeout):
        calls.append(1)
        if len(calls) < 3:
            raise urllib.error.URLError("down")
        return _Resp(202)
    ow = bridge.OpenWearables("http://ow", "k", "u", opener=opener)
    ow.post({"x": 1})
    assert len(calls) == 3


def test_post_does_not_retry_client_errors():
    calls = []

    def opener(req, timeout):
        calls.append(1)
        raise urllib.error.HTTPError("http://ow", 401, "no", {}, None)
    ow = bridge.OpenWearables("http://ow", "k", "u", opener=opener)
    with pytest.raises(bridge.DeliveryError) as e:
        ow.post({"x": 1})
    assert not e.value.retryable and len(calls) == 1
