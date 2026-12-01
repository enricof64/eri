# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §424: overlap, catch-up, backoff with jitter, one notice per failure streak, local-model protection."""
import asyncio
import random
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from conftest import bearer

from assist import notify
from assist.schedules import reliability, runner, store

TZ = "Europe/Paris"
H = bearer("sbmcp_alice")
WEEKLY = {"kind": "weekly", "days": ["mon"], "time": "08:00"}
HOURLY = {"kind": "hourly", "every_hours": 1, "minute": 0}


def at(*a) -> float:
    return datetime(*a, tzinfo=ZoneInfo(TZ)).timestamp()


T0 = at(2026, 10, 12, 8, 0)


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None, **kw):
        self.sent.append(payload)
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1")


@pytest.fixture
def env(fake, monkeypatch, tmp_path):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    monkeypatch.setenv("SCHEDULES_STORE", str(tmp_path / "schedules.sqlite"))
    monkeypatch.setenv("SCHEDULES_TZ", TZ)
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    runner.register_agent_resolver(None)
    reliability.reset_warnings()
    from assist import brain
    brain.reset_cache()
    yield fn
    runner.register_agent_resolver(None)


def mk(client, sched=WEEKLY, when=T0):
    r = client.post("/v1/schedules", json={"name": "W", "prompt": "p", "schedule": sched}, headers=H)
    d = r.json()
    store.update(d["id"], {"next_run": when})
    return d


def break_llm(fake):
    orig = fake.handler

    def broken(req):
        if req.url.path == "/v1/chat/completions":
            fake.calls.append(req)
            return httpx.Response(500, text="down")
        return orig(req)
    from assist import http
    http.reset(httpx.MockTransport(broken))


def test_delay_schedule_and_jitter():
    rng = random.Random(7)
    base = [15 * 60 * 2 ** i for i in range(5)]
    for n, b in zip(range(1, 6), base):
        d = reliability.delay_s(n, random.Random(7))
        assert min(b, 4 * 3600) * 0.8 <= d <= min(b, 4 * 3600) * 1.2
    assert reliability.delay_s(20, rng) <= 4 * 3600 * 1.2
    assert reliability.delay_s(1, random.Random(1)) == reliability.delay_s(1, random.Random(1))   # seeded


def test_backoff_flag_off_no_change(client, fake, env):
    d = mk(client)
    runner.tick(T0)
    break_llm(fake)
    asyncio.run(runner.run_pending(T0))
    s = store.get(d["id"])
    assert s["failures"] == 0 and s["backoff_until"] is None and s["next_run"] == at(2026, 10, 19, 8, 0)


def test_backoff_retry_sooner_and_one_notice_per_streak(client, fake, env, monkeypatch):
    monkeypatch.setenv("AGENT_SCHEDULE_BACKOFF", "1")
    d = mk(client)
    break_llm(fake)
    runner.tick(T0)
    asyncio.run(runner.run_pending(T0))
    s = store.get(d["id"])
    assert s["failures"] == 1 and 0.8 * 900 <= s["backoff_until"] - T0 <= 1.2 * 900 + 5
    assert s["next_run"] == s["backoff_until"] or s["next_run"] < at(2026, 10, 19, 8, 0)
    assert len(env.sent) == 1
    t2 = s["next_run"] + 1
    runner.tick(t2)
    asyncio.run(runner.run_pending(t2))
    s = store.get(d["id"])
    assert s["failures"] == 2 and len(env.sent) == 1          # second failure of the streak: no new notice
    assert s["backoff_until"] - t2 >= 0.8 * 1800
    # success resets
    from assist import http
    fake.llm_reply("fine")
    http.reset(httpx.MockTransport(fake.handler))
    t3 = s["next_run"] + 1
    runner.tick(t3)
    asyncio.run(runner.run_pending(t3))
    s = store.get(d["id"])
    assert s["failures"] == 0 and s["backoff_until"] is None


def test_slot_inside_backoff_is_deferred(client, fake, env, monkeypatch):
    monkeypatch.setenv("AGENT_SCHEDULE_BACKOFF", "1")
    d = mk(client, HOURLY)
    store.update(d["id"], {"backoff_until": T0 + 1800})
    assert runner.tick(T0) == []
    s = store.get(d["id"])
    assert s["next_run"] == T0 + 1800 and not store.runs_for(d["id"], 5)


def test_no_overlap(client, fake, env, monkeypatch):
    monkeypatch.setenv("AGENT_CHECKS_ENABLED", "1")
    d = mk(client, HOURLY)
    assert len(runner.tick(T0)) == 1                           # queued, not run yet
    store.update(d["id"], {"next_run": T0 + 3600})
    assert runner.tick(T0 + 3600) == []                        # still open: skipped
    assert len(store.runs_for(d["id"], 10)) == 1
    assert store.get(d["id"])["next_run"] > T0 + 3600


def test_overlap_off_stacks_as_today(client, fake, env):
    d = mk(client, HOURLY)
    runner.tick(T0)
    store.update(d["id"], {"next_run": T0 + 3600})
    assert len(runner.tick(T0 + 3600)) == 1 and len(store.runs_for(d["id"], 10)) == 2


def test_catchup_merges_missed_slots_into_one_run(client, fake, env, monkeypatch):
    monkeypatch.setenv("SCHEDULES_MISFIRE_GRACE_S", "600")
    monkeypatch.setenv("AGENT_SCHEDULE_CATCHUP", "1")
    d = mk(client, HOURLY, T0)
    ids = runner.tick(T0 + 5 * 3600 + 10)                      # 5 slots missed (down for 5 h)
    assert len(ids) == 1
    run = store.get_run(ids[0])
    assert run["status"] == "queued" and run["checks_result"]["merged_slots"] == 6
    assert store.get(d["id"])["next_run"] > T0 + 5 * 3600 + 10
    assert runner.tick(T0 + 5 * 3600 + 20) == []


def test_catchup_window_limit_and_flag_off(client, fake, env, monkeypatch):
    monkeypatch.setenv("SCHEDULES_MISFIRE_GRACE_S", "600")
    d = mk(client, HOURLY, T0)
    assert runner.tick(T0 + 3600) == [] and store.runs_for(d["id"], 1)[0]["status"] == "missed"     # flag off: as today
    monkeypatch.setenv("AGENT_SCHEDULE_CATCHUP", "1")
    store.update(d["id"], {"next_run": T0})
    assert runner.tick(T0 + 30 * 3600) == []                   # beyond 24 h: missed
    assert store.runs_for(d["id"], 1)[0]["status"] == "missed"


def test_background_waits_for_interactive(monkeypatch):
    from assist import llm
    monkeypatch.setenv("AGENT_CHECKS_ENABLED", "1")
    state = {"busy": 3}

    def busy():
        state["busy"] -= 1
        return state["busy"] >= 0
    monkeypatch.setattr(llm, "interactive_busy", busy)
    waited = asyncio.run(reliability.wait_idle(max_wait=5, poll=0.01))
    assert state["busy"] < 0 and waited < 5
    monkeypatch.setattr(llm, "interactive_busy", lambda: True)
    assert asyncio.run(reliability.wait_idle(max_wait=0.05, poll=0.01)) >= 0.05      # bounded
    monkeypatch.setenv("AGENT_CHECKS_ENABLED", "0")
    assert asyncio.run(reliability.wait_idle(max_wait=5)) == 0.0                     # flag off: no wait


def test_run_uses_background_lane(client, fake, env, monkeypatch):
    from assist import llm
    seen = []
    orig = llm.chat

    async def spy(*a, **k):
        seen.append(llm.PRIORITY.get())
        return await orig(*a, **k)
    monkeypatch.setattr(llm, "chat", spy)
    mk(client)
    runner.tick(T0)
    fake.llm_reply("x")
    asyncio.run(runner.run_pending(T0))
    assert seen and set(seen) == {"background"}


def test_daily_cap_warns_once_not_a_throttle(client, fake, env, monkeypatch):
    monkeypatch.setenv("AGENT_CHECKS_ENABLED", "1")
    monkeypatch.setenv("AGENT_UNATTENDED_RUNS_PER_DAY", "2")
    d = mk(client, HOURLY, T0)
    for i in range(4):
        store.update(d["id"], {"next_run": T0 + i * 3600})
        store.write("UPDATE schedule_runs SET status='ok'")
        assert len(asyncio.run(runner.tick_gated(T0 + i * 3600 + 1))) == 1      # never throttled
    assert len(env.sent) == 1                                                     # warned once
