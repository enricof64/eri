# SPDX-License-Identifier: AGPL-3.0-only
"""Harness review 2026-10-13, #2: supervised workers with heartbeats,
`/health/deep`, and the latent bugs B2 (scheduler) and B5 (autoresume)."""
import asyncio
import time

import httpx
import pytest

from assist import health, turns, workers


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    workers.reset()
    health.reset()
    monkeypatch.setattr(workers, "BACKOFF_MIN_S", 0.01)
    yield
    workers.reset()
    health.reset()


# ── supervisor ──────────────────────────────────────────────────────────────

def test_supervisor_restarts_a_crashed_loop_and_records_the_error():
    runs = []

    async def loop():
        runs.append(1)
        workers.beat("demo")
        if len(runs) < 3:
            raise RuntimeError("boom")
        await asyncio.sleep(3600)

    async def go():
        t = workers.supervise("demo", loop, stale_after=60, critical=True)
        for _ in range(200):
            if len(runs) >= 3:
                break
            await asyncio.sleep(0.01)
        st = workers.status()["demo"]
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        await asyncio.sleep(0)
        return st
    st = asyncio.run(go())
    assert len(runs) == 3
    assert st["alive"] and not st["stale"] and st["restarts"] == 2
    assert st["last_error"] == "RuntimeError" and st["critical"]
    assert "demo" not in workers.status()          # cancelled = stopped on purpose


def test_supervisor_restarts_a_loop_that_returns():
    runs = []

    async def loop():
        runs.append(1)
        if len(runs) > 1:
            await asyncio.sleep(3600)

    async def go():
        t = workers.supervise("ret", loop, stale_after=60)
        for _ in range(200):
            if len(runs) >= 2:
                break
            await asyncio.sleep(0.01)
        st = workers.status()["ret"]
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        return st
    st = asyncio.run(go())
    assert len(runs) == 2 and st["last_error"] == "returned" and st["restarts"] == 1


def test_stale_heartbeat():
    async def go():
        t = workers.supervise("quiet", lambda: asyncio.sleep(3600), stale_after=5)
        await asyncio.sleep(0)
        later = workers.status(time.time() + 10)["quiet"]
        workers.beat("quiet")
        now = workers.status()["quiet"]
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        return later, now
    later, now = asyncio.run(go())
    assert later["stale"] and later["alive"]
    assert not now["stale"]


# ── /health/deep ────────────────────────────────────────────────────────────

def test_health_stays_static(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_health_deep_ok(client, fake):
    fake.routes["GET llm/v1/models"] = lambda req: httpx.Response(200, json={"data": []})
    r = client.get("/health/deep")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "ok" and d["failing"] == []
    assert d["checks"]["db.history"]["ok"] and d["checks"]["db.background"]["ok"]
    assert d["checks"]["data"]["ok"] and d["checks"]["llm"]["ok"]
    assert "Authorization" not in r.text and "svc" not in r.text


def _fake_worker(name, critical, beat_age):
    w = workers.Worker(name, 60.0, critical, time.time() - beat_age, last_beat=time.time() - beat_age)

    class _T:
        def done(self):
            return False
    w.task = _T()
    workers._REG[name] = w


def test_health_deep_fails_on_a_stale_critical_worker(client, fake):
    fake.routes["GET llm/v1/models"] = lambda req: httpx.Response(200, json={})
    _fake_worker("scheduler", True, 600)
    _fake_worker("bgtasks", False, 1)
    r = client.get("/health/deep")
    assert r.status_code == 503
    d = r.json()
    assert d["status"] == "fail" and d["failing"] == ["worker:scheduler"]
    assert d["workers"]["scheduler"]["stale"] and not d["workers"]["bgtasks"]["stale"]


def test_health_deep_non_critical_worker_is_degraded(client, fake):
    fake.routes["GET llm/v1/models"] = lambda req: httpx.Response(200, json={})
    _fake_worker("calls", False, 600)
    r = client.get("/health/deep")
    assert r.status_code == 200 and r.json()["status"] == "degraded"
    assert r.json()["degraded"] == ["worker:calls"]


def test_health_deep_llm_down(client, fake, monkeypatch):
    def down(req):
        raise httpx.ConnectError("refused")
    fake.routes["GET llm/v1/models"] = down
    r = client.get("/health/deep")
    assert r.status_code == 200 and r.json()["status"] == "degraded"
    assert r.json()["checks"]["llm"] == {"ok": False, "error": "ConnectError"}
    monkeypatch.setenv("HEALTH_LLM_CRITICAL", "1")
    health.reset()
    r = client.get("/health/deep")
    assert r.status_code == 503 and r.json()["failing"] == ["llm"]


def test_health_deep_names_the_alias_whose_generation_fails(client, fake, monkeypatch):
    """Reliability audit R4: `/models` was green while the key had lost access to the model (403)."""
    fake.routes["GET llm/v1/models"] = lambda req: httpx.Response(200, json={"data": []})

    async def denied(alias, now):
        return {"ok": False, "status": 403}
    monkeypatch.setattr(health, "_probe_models", lambda: ["alias-nothink"])
    monkeypatch.setattr(health, "_gen_probe", denied)
    d = client.get("/health/deep").json()
    assert d["status"] == "degraded" and d["degraded"] == ["llm:alias-nothink"]
    assert d["checks"]["llm"]["models"]["alias-nothink"]["status"] == 403
    monkeypatch.setenv("HEALTH_LLM_CRITICAL", "1")
    health.reset()
    r = client.get("/health/deep")
    assert r.status_code == 503 and r.json()["failing"] == ["llm:alias-nothink"]


def test_gen_probe_fails_on_4xx_5xx_and_is_thinking_off(monkeypatch):
    import asyncio
    seen = []

    class _C:
        def __init__(self, status):
            self.status = status

        async def post(self, url, json=None, headers=None, timeout=None):
            seen.append((url, json, timeout))
            return httpx.Response(self.status)

    for status, ok in ((200, True), (403, False), (500, False)):
        health.reset()
        monkeypatch.setattr(health.http, "client", lambda st=status: _C(st))
        out = asyncio.run(health._gen_probe("alias-nothink", 1.0))
        assert out["ok"] is ok and out["status"] == status
    url, body, timeout = seen[-1]
    assert url.endswith("/chat/completions") and body["max_tokens"] <= 8
    assert body["chat_template_kwargs"] == {"enable_thinking": False} and timeout >= 10


def test_deep_reports_failing_alias_and_dedups_models(monkeypatch):
    import asyncio
    calls = []

    async def probe(alias, now):
        calls.append(alias)
        return {"ok": alias != "bad", "status": 200 if alias != "bad" else 403}

    class _C:
        async def get(self, *a, **k):
            return httpx.Response(200, json={})

    health.reset()
    monkeypatch.setattr(health, "_probe_models", lambda: ["good", "bad"])
    monkeypatch.setattr(health, "_gen_probe", probe)
    monkeypatch.setattr(health.http, "client", lambda: _C())
    out = asyncio.run(health._llm(100.0))
    assert out["ok"] is False and out["failed_models"] == ["bad"] and calls == ["good", "bad"]


def test_probe_models_dedups_skips_paid_and_honours_the_override(monkeypatch):
    from types import SimpleNamespace
    from assist import llm
    monkeypatch.setattr(health, "settings", lambda: SimpleNamespace(model_default="alias-a", batch_model="alias-a"))
    monkeypatch.setattr(llm, "_is_cloud", lambda m: m == "paid-model")
    assert health._probe_models() == ["alias-a"]
    monkeypatch.setattr(health, "settings", lambda: SimpleNamespace(model_default="alias-a", batch_model="paid-model"))
    assert health._probe_models() == ["alias-a"]
    monkeypatch.setenv("HEALTH_GEN_MODELS", "alias-b, paid-model ,alias-c")
    assert health._probe_models() == ["alias-b", "alias-c"]


def test_health_deep_db_down(client, fake, monkeypatch):
    fake.routes["GET llm/v1/models"] = lambda req: httpx.Response(200, json={})
    from assist import bgtasks

    def broken(*a, **k):
        import sqlite3
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(bgtasks, "_exec", broken)
    r = client.get("/health/deep")
    assert r.status_code == 503
    assert r.json()["checks"]["db.background"] == {"ok": False, "error": "OperationalError"}


def test_lifespan_registers_the_workers(fake, monkeypatch):
    """With the loops on (as in production), every worker shows up."""
    for k in ("TIMERS_WORKER", "CHECKINS_WORKER", "TASKS_SHARED_WORKER", "SCHEDULES_WORKER"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv("APPROVALS_SWEEP", "1")
    from fastapi.testclient import TestClient
    from assist.main import app
    fake.routes["GET llm/v1/models"] = lambda req: httpx.Response(200, json={})
    with TestClient(app) as c:
        d = c.get("/health/deep").json()
    assert {"approvals", "timers", "checkins", "tasks_shared", "scheduler"} <= set(d["workers"])
    assert d["workers"]["scheduler"]["critical"] and not d["workers"]["tasks_shared"]["critical"]


# ── B2: the scheduler survives a failing next_due() ─────────────────────────

def test_scheduler_survives_next_due_errors(monkeypatch):
    from assist.schedules import runner, store
    ticks = []
    monkeypatch.setattr(runner, "tick", lambda *a, **k: ticks.append(1) or [])

    async def nothing(*a, **k):
        return []
    monkeypatch.setattr(runner, "run_pending", nothing)

    def broken():
        raise RuntimeError("database is locked")
    monkeypatch.setattr(store, "next_due", broken)

    async def go():
        runner._WAKE = asyncio.Event()
        t = asyncio.get_running_loop().create_task(runner._worker())
        await asyncio.sleep(0.05)
        alive_after_error = not t.done()
        runner._WAKE.set()                      # next iteration
        await asyncio.sleep(0.05)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        return alive_after_error
    assert asyncio.run(go())
    assert len(ticks) == 2


# ── B5: an approval outcome during a running turn continues afterwards ─────

def test_autoresume_queued_starts_after_the_running_turn(fake, monkeypatch):
    from assist import autoresume
    from assist.history import service as history
    started = []
    notes = []
    monkeypatch.setattr(history, "can_note", lambda cid, owner: True)
    monkeypatch.setattr(history, "append_note", lambda *a, **k: notes.append(a) or "m1")
    monkeypatch.setattr(history, "set_turn_status", lambda *a, **k: None)
    monkeypatch.setattr(autoresume, "_start",
                        lambda row, cid, owner, prompt, note_id: started.append((cid, prompt, note_id)))

    async def quiet(run, status):
        return None
    monkeypatch.setattr(turns, "_notify", quiet)
    row = {"id": "a1", "conversation_id": "c1", "owner": "alice", "status": "executed"}

    async def go():
        run = turns.TurnRun("t1", "alice", "chat", "hi")
        run.conversation_id = "c1"
        turns._RUNS["c1"] = run
        how = await autoresume.after_approval(row, "Fatto", "riavviato", "")
        before = list(started)
        assert notes == []      # §45.2: the outcome entry waits for the running turn too
        await turns.finish(run, "done")
        await asyncio.sleep(0.2)      # the debounce of §26.7 (0.05 s in tests)
        return how, before
    how, before = asyncio.run(go())
    assert how == "queued" and before == []
    assert started == [("c1", "[Esito dell'approvazione] Fatto. riavviato", "m1")]
    turns.reset()
