# SPDX-License-Identifier: AGPL-3.0-only
"""Scheduled ERI Code sessions (SPEC §803): fake clock, fake session hooks, no runner, no model.
Fictional people: erin (owner) and cleo."""
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from conftest import bearer

from assist import model_registry, notify
from assist.code import scheduled as sch
from test_code import FakeNotify, FakeRunner, code_env  # noqa: F401  (fixture)

TZ = "Europe/Paris"
APP = bearer("sbmcp_app")
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=ZoneInfo(TZ)).timestamp()


class Hooks:
    def __init__(self):
        self.started, self.aborted, self.state, self.fail = [], [], {}, None

    async def start(self, p, s):
        if self.fail:
            raise RuntimeError(self.fail)
        sid = f"s{len(self.started) + 1}"
        self.started.append((p.user_id, s["name"], sid))
        self.state[sid] = "running"
        return sid

    async def status(self, sid):
        return self.state.get(sid)

    async def abort(self, sid):
        self.aborted.append(sid)


@pytest.fixture
def env(client, code_env, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("CODE_SCHEDULES", "1")
    monkeypatch.setenv("CODE_SCHEDULES_STORE", str(tmp_path / "cs.sqlite"))
    monkeypatch.setenv("CODE_SCHEDULES_TZ", TZ)
    h = Hooks()
    monkeypatch.setitem(sch.HOOKS, "start", h.start)
    monkeypatch.setitem(sch.HOOKS, "status", h.status)
    monkeypatch.setitem(sch.HOOKS, "abort", h.abort)
    return {"h": h, "notify": code_env["notify"], "client": client}


def mk(client, **kw):
    body = {"name": "PR babysit", "task": "Check open PRs", "path": "second-brain",
            "schedule": {"kind": "once", "in_minutes": 30}, **kw}
    return client.post("/v1/code/schedules", json=body, headers=APP)


def run(coro):
    return asyncio.run(coro)


def test_off_by_default(client, code_env, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.delenv("CODE_SCHEDULES", raising=False)
    assert mk(client).status_code == 503
    assert client.get("/v1/code/schedules", headers=APP).status_code == 503


def test_access_follows_code_owner(env):
    c = env["client"]
    assert mk(c).status_code == 201
    assert c.get("/v1/code/schedules", headers=bearer("sbmcp_cleo")).status_code == 403
    assert c.get("/v1/code/schedules", headers=bearer("sbmcp_all")).status_code == 403


def test_once_runs_at_time_and_notifies(env):
    c, h = env["client"], env["h"]
    s = mk(c).json()
    assert s["code_mode"] == "plan"
    nxt = s["next_run"]
    assert run(sch.tick(nxt - 60)) == []                    # not yet
    assert len(run(sch.tick(nxt + 1))) == 1
    assert h.started == [("erin", "PR babysit", "s1")]
    assert run(sch.tick(nxt + 90)) == []                    # one-shot: never again
    assert c.get(f"/v1/code/schedules/{s['id']}", headers=APP).json()["status"] == "done"
    h.state["s1"] = "idle"                                  # the session finished its turn
    run(sch.tick(nxt + 120))
    r = c.get(f"/v1/code/schedules/{s['id']}/runs", headers=APP).json()["results"]
    assert [x["status"] for x in r] == ["ok"] and r[0]["session_id"] == "s1" and r[0]["notified"] == 1
    sent = env["notify"].sent
    assert sent[-1]["source"] == "code_task" and "PR babysit" in sent[-1]["payload"]["title"]
    assert sent[-1]["payload"]["deep_link"] == "brain://code/s1"


def test_daily_and_weekly_recur(env):
    c = env["client"]
    d = mk(c, schedule={"kind": "daily", "time": "08:00"}).json()
    w = mk(c, name="wk", schedule={"kind": "weekly", "days": ["mon"], "time": "09:00"}).json()
    assert d["cron"] == "0 8 * * *" and w["cron"] == "0 9 * * 1"
    nxt = d["next_run"]
    run(sch.tick(nxt + 5))
    assert sch.get(d["id"])["next_run"] > nxt and sch.get(d["id"])["status"] == "active"


def test_validation_and_min_interval(env, monkeypatch):
    c = env["client"]
    assert mk(c, schedule={"kind": "hourly"}).status_code == 422
    assert mk(c, schedule={"kind": "weekly", "days": ["xx"], "time": "08:00"}).status_code == 422
    assert mk(c, schedule={"kind": "daily", "time": "25:00"}).status_code == 422
    assert mk(c, schedule={"kind": "once", "at": __import__("time").time() - 5}).status_code == 422
    # the floor is 15 minutes even when the env asks for less
    monkeypatch.setenv("CODE_SCHEDULES_MIN_INTERVAL_S", "60")
    assert sch.cfg()["min_interval"] == 900


def test_per_user_cap_counts_active_only(env, monkeypatch):
    c = env["client"]
    monkeypatch.setenv("CODE_SCHEDULES_MAX", "2")
    a, b = mk(c).json(), mk(c).json()
    assert mk(c).status_code == 409
    assert c.delete(f"/v1/code/schedules/{a['id']}", headers=APP).status_code == 200
    assert mk(c).status_code == 201
    assert b["id"]


def test_overlap_is_skipped_and_cap_defers(env, monkeypatch):
    c, h = env["client"], env["h"]
    monkeypatch.setenv("CODE_SCHEDULES_MAX_RUNTIME_S", "200000")      # the first session outlives the day
    s = mk(c, schedule={"kind": "daily", "time": "08:00"}).json()
    t1 = s["next_run"]
    run(sch.tick(t1 + 1))
    run(sch.tick(t1 + 86400 + 1))                           # next day, previous session still running
    st = [x["status"] for x in c.get(f"/v1/code/schedules/{s['id']}/runs", headers=APP).json()["results"]]
    assert sorted(st) == ["skipped", "started"] and len(h.started) == 1


def test_concurrency_cap_waits(env, monkeypatch):
    c, h = env["client"], env["h"]
    monkeypatch.setenv("CODE_SCHEDULES_CONCURRENCY", "1")
    a, b = mk(c, name="a").json(), mk(c, name="b").json()
    t = max(a["next_run"], b["next_run"]) + 1
    assert len(run(sch.tick(t))) == 1
    h.state["s1"] = "idle"
    assert len(run(sch.tick(t + 5))) == 1                   # the second one starts once a slot frees
    assert [x[1] for x in h.started] == ["a", "b"]


def test_timeout_aborts_session(env):
    c, h = env["client"], env["h"]
    s = mk(c, max_runtime_s=60).json()
    t = s["next_run"] + 1
    run(sch.tick(t))
    run(sch.tick(t + 30))
    assert h.aborted == []
    run(sch.tick(t + 70))
    assert h.aborted == ["s1"]
    assert sch.runs_of(s["id"])[0]["status"] == "timeout"
    assert "60" in env["notify"].sent[-1]["payload"]["body"]


def test_start_failure_recorded_and_scheduler_survives(env):
    c, h = env["client"], env["h"]
    h.fail = "runner down"
    s = mk(c).json()
    run(sch.tick(s["next_run"] + 1))
    r = sch.runs_of(s["id"])[0]
    assert r["status"] == "failed" and "runner down" in r["error"]
    assert env["notify"].sent[-1]["payload"]["body"] == "runner down"


def test_freeze_window_blocks_starts_then_runs_after(env, monkeypatch):
    c, h = env["client"], env["h"]
    monkeypatch.setenv("CODE_SCHEDULES_FREEZE", "02:00-04:30")
    s = mk(c, schedule={"kind": "daily", "time": "03:00"}).json()
    due = s["next_run"]
    assert datetime.fromtimestamp(due, ZoneInfo(TZ)).hour == 3
    assert run(sch.tick(due + 1)) == [] and h.started == []          # inside the window
    end = sch.freeze_end(due + 1)
    assert datetime.fromtimestamp(end, ZoneInfo(TZ)).strftime("%H:%M") == "04:30"
    assert len(run(sch.tick(end + 1))) == 1                          # waited for its end
    assert sch.freeze_end(end + 1) is None


def test_freeze_across_midnight():
    c = {"freeze": "23:00-01:00", "tz": TZ}
    at = lambda *a: datetime(*a, tzinfo=ZoneInfo(TZ)).timestamp()    # noqa: E731
    e = sch.freeze_end(at(2026, 12, 1, 23, 30), c)
    assert datetime.fromtimestamp(e, ZoneInfo(TZ)) == datetime(2026, 12, 2, 1, 0, tzinfo=ZoneInfo(TZ))
    assert datetime.fromtimestamp(sch.freeze_end(at(2026, 12, 1, 0, 30), c), ZoneInfo(TZ)).hour == 1
    assert sch.freeze_end(at(2026, 12, 1, 12, 0), c) is None
    assert sch.freeze_end(at(2026, 12, 1, 12, 0), {"freeze": "", "tz": TZ}) is None


def test_stale_slot_is_missed_not_late(env):
    c, h = env["client"], env["h"]
    s = mk(c).json()
    run(sch.tick(s["next_run"] + 8 * 3600))
    assert h.started == [] and sch.runs_of(s["id"])[0]["status"] == "missed"


def test_cancel_aborts_running_and_keeps_audit(env):
    c, h = env["client"], env["h"]
    s = mk(c).json()
    run(sch.tick(s["next_run"] + 1))
    r = c.delete(f"/v1/code/schedules/{s['id']}", headers=APP).json()
    assert r == {"cancelled": True, "aborted_runs": 1} and h.aborted == ["s1"]
    assert sch.get(s["id"])["status"] == "cancelled" and sch.runs_of(s["id"])[0]["status"] == "cancelled"
    assert run(sch.tick(s["next_run"] + 5000)) == []


def test_another_person_cannot_see_or_cancel(env, monkeypatch):
    c = env["client"]
    s = mk(c).json()
    monkeypatch.setenv("CODE_OWNERS", "erin,cleo")
    other = bearer("sbmcp_cleo")
    for call in (c.get, c.delete):
        assert call(f"/v1/code/schedules/{s['id']}", headers=other).status_code in (403, 404)


def test_cloud_model_refused_at_create_and_at_run(env, monkeypatch):
    class M:
        def __init__(self, paid):
            self.paid = paid
    monkeypatch.setattr(model_registry, "resolve_code", lambda *a, **k: (M(True), None))
    assert mk(env["client"]).status_code == 422
    with pytest.raises(Exception) as e:
        run(sch._local_executor(sch._principal({"owner": "erin", "id": "x"}), {"model": None}))
    assert "local models only" in str(getattr(e.value, "message", e.value))


def test_real_start_uses_plan_mode_and_local_model(env, monkeypatch):
    """The real `_start` path through service.create against the fake runner: Plan, never an auto mode."""
    monkeypatch.setitem(sch.HOOKS, "start", sch._start)
    c = env["client"]
    s = mk(c).json()
    run(sch.tick(s["next_run"] + 1))
    r = sch.runs_of(s["id"])[0]
    assert r["status"] == "started" and r["session_id"]
    from assist.code import service as svc
    row = svc.row(r["session_id"])
    assert row["code_mode"] == "plan" and row["owner"] == "erin"
