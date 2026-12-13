# SPDX-License-Identifier: AGPL-3.0-only
"""Exact-time rows of the system jobs (SPEC §890): next-run maths (DST, weekdays, the 10:46-11:00 hole), claim-before-run,
misfire grace, reconcile on a preference change, the dispatch interface (the live handlers are never called in phase 4),
the off-by-default switch and the API. Fictional people: alice and carol."""
import asyncio
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from conftest import bearer

from assist import jobs, notify
from assist.news import prefs as news_prefs
from assist.schedules import system_rows as sr
from assist.schedules.cron import Cron

TZ = "Europe/Paris"


def at(*a) -> float:
    return datetime(*a, tzinfo=ZoneInfo(TZ)).timestamp()


def local(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, ZoneInfo(TZ))


@pytest.fixture
def env(fake, monkeypatch, tmp_path):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_carol", "carol", ["carol"], name="app-carol")
    monkeypatch.setenv("SCHEDULES_STORE", str(tmp_path / "schedules.sqlite"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("JOBS_STATE", str(tmp_path / "jobs.json"))
    monkeypatch.setenv("BRIEFING_USERS", "alice")
    monkeypatch.setenv("SYSTEM_JOBS_MODE", "exact")
    monkeypatch.setattr(sr, "default_tz", lambda: TZ)
    from assist import brain
    brain.reset_cache()
    calls = []

    async def rec(due):
        calls.append(due)
        return {"status": "recorded", "detail": "x"}
    sr.set_dispatcher(rec)
    yield calls
    sr.set_dispatcher(None)


def prefs(uid, time="08:00", enabled=True):
    asyncio.run(notify.set_user_prefs(uid, briefing_time=time, briefing_enabled=enabled))


def briefing_row(uid="alice"):
    return sr.ensure_row(uid, "briefing", "briefing", TZ)


# ── the hole (design G1b), proved against the real code ─────────────────────

def test_tick_hole_between_10_46_and_11_00(env, monkeypatch):
    tick = Cron.parse(sr.BUILTINS["briefing"].tick_cron)
    last = tick.next_after(at(2026, 12, 11, 10, 30), TZ)
    assert local(last).strftime("%H:%M") == "10:45"
    nxt = tick.next_after(last, TZ)                                   # nothing after 10:45 until tomorrow 06:00
    assert (local(nxt).day, local(nxt).strftime("%H:%M")) == (12, "06:00")
    # the Agenda page accepts 10:50 ...
    from assist.agenda import prefs as agenda_prefs
    asyncio.run(agenda_prefs.put("alice", enabled=True, time="10:50"))
    assert notify.user_prefs("alice")["briefing_time"] == "10:50"
    # ... and the handler, at the last tick, answers «not yet»; at 06:00 the next day it is still the old day's state
    monkeypatch.setattr(jobs, "_now", lambda: datetime.fromtimestamp(last, ZoneInfo(TZ)))
    out = asyncio.run(jobs.job_briefing({"users": ["alice"]}))
    assert out["users"]["alice"]["skipped"] == "not yet (10:50)" and out["delivered"] == 0
    monkeypatch.setattr(jobs, "_now", lambda: datetime.fromtimestamp(nxt, ZoneInfo(TZ)))
    assert asyncio.run(jobs.job_briefing({"users": ["alice"]}))["users"]["alice"]["skipped"] == "not yet (10:50)"


def test_notification_prefs_endpoint_has_no_window(env):
    asyncio.run(notify.set_user_prefs("alice", briefing_time="23:30"))      # PUT /v1/notify/prefs: only HH:MM is checked
    assert notify.user_prefs("alice")["briefing_time"] == "23:30"           # a time the 6-10 cron can never reach


def test_exact_row_fires_at_10_50(env):
    prefs("alice", "10:50")
    r = briefing_row()
    assert local(r["next_run"] - 0).replace(year=2026).strftime("%H:%M") == "10:50"
    when = r["next_run"]
    assert asyncio.run(sr.run_due(when - 1)) == []
    ids = asyncio.run(sr.run_due(when + 0.2))
    assert len(ids) == 1 and len(env) == 1 and env[0].scheduled_for == when
    assert sr.get_row(r["id"])["last_status"] == "recorded"
    assert local(sr.get_row(r["id"])["next_run"]).strftime("%H:%M") == "10:50"


# ── next-run maths ──────────────────────────────────────────────────────────

def test_dst_gap_and_fold_once():
    sl = sr.Slot(True, "02:30", sr.ALL_DAYS)
    spring = sr.next_run_for("briefing", sl, TZ, at(2026, 3, 28, 12, 0), "exact")
    assert (local(spring).day, local(spring).hour, local(spring).minute) == (29, 3, 30)   # shifted by the gap, once
    after = sr.next_run_for("briefing", sl, TZ, spring, "exact")
    assert (local(after).day, local(after).hour) == (30, 2)


def test_dst_fold_fires_once_on_the_long_day():
    sl = sr.Slot(True, "02:30", sr.ALL_DAYS)
    seen, cur = [], at(2026, 10, 24, 12, 0)
    for _ in range(3):
        cur = sr.next_run_for("briefing", sl, TZ, cur, "exact")
        seen.append(cur)
    assert [local(x).day for x in seen] == [25, 26, 27]       # exactly one slot on the 25th, never two
    assert seen[1] - seen[0] == 25 * 3600


@pytest.mark.parametrize("day", range(7))
def test_weekday_mapping_monday_is_zero(day):
    sl = sr.Slot(True, "07:15", (day,))
    nxt = sr.next_run_for("briefing", sl, TZ, at(2026, 12, 14, 0, 0), "exact")       # a Monday
    assert local(nxt).weekday() == day and local(nxt).strftime("%H:%M") == "07:15"


def test_no_days_or_off_never_runs():
    assert sr.next_run_for("briefing", sr.Slot(True, "07:00", ()), TZ, 0, "exact") is None
    assert sr.next_run_for("briefing", sr.Slot(False, "07:00", sr.ALL_DAYS), TZ, 0, "exact") is None


def test_tick_mode_follows_the_15_minute_grid(env, monkeypatch):
    monkeypatch.setenv("SYSTEM_JOBS_MODE", "tick")
    sl = sr.Slot(True, "10:50", sr.ALL_DAYS)
    n = sr.next_run_for("briefing", sl, TZ, at(2026, 12, 11, 10, 31))
    assert local(n).strftime("%H:%M") == "10:45"
    n = sr.next_run_for("news-digest", sl, TZ, at(2026, 12, 11, 22, 31))
    assert local(n).strftime("%H:%M") == "22:45"


# ── claim-before-run, no double fire, restart, grace ────────────────────────

def test_concurrent_claim_won_by_exactly_one(env):
    prefs("alice", "09:00")
    r = briefing_row()
    a = sr.claim(r["id"], r["next_run"], r["next_run"] + 86400, "running", r["next_run"], "exact")
    b = sr.claim(r["id"], r["next_run"], r["next_run"] + 86400, "running", r["next_run"], "exact")
    assert a and b is None


def test_two_passes_at_once_dispatch_once(env):
    prefs("alice", "09:00")
    r = briefing_row()

    async def both():
        return await asyncio.gather(sr.run_due(r["next_run"] + 1), sr.run_due(r["next_run"] + 1))
    x, y = asyncio.run(both())
    assert len(x) + len(y) == 1 and len(env) == 1


def test_restart_between_claim_and_run_does_not_rerun(env):
    prefs("alice", "09:00")
    r = briefing_row()
    rid = sr.claim(r["id"], r["next_run"], r["next_run"] + 86400, "running", r["next_run"], "exact")
    assert sr.recover(r["next_run"] + 5) == 1
    assert sr.runs_for(r["id"])[0]["status"] == "interrupted" and sr.runs_for(r["id"])[0]["id"] == rid
    assert asyncio.run(sr.run_due(r["next_run"] + 10)) == [] and env == []


def test_misfire_grace_runs_once_then_marks_missed(env, monkeypatch):
    monkeypatch.setenv("SYSTEM_JOBS_GRACE_S", "600")
    prefs("alice", "09:00")
    r = briefing_row()
    ids = asyncio.run(sr.run_due(r["next_run"] + 300))                 # 5 minutes late: still runs, once
    assert len(ids) == 1 and len(env) == 1
    r2 = sr.get_row(r["id"])
    ids = asyncio.run(sr.run_due(r2["next_run"] + 7200))               # 2 hours late: missed, nothing dispatched
    assert len(ids) == 1 and len(env) == 1
    assert sr.get_row(r["id"])["last_status"] == "missed"
    assert sr.get_row(r["id"])["next_run"] > r2["next_run"] + 7200


def test_a_failing_dispatch_does_not_stop_the_others(env):
    prefs("alice", "09:00")
    prefs("carol", "09:00")
    monkeypatch_calls = []

    async def boom(due):
        monkeypatch_calls.append(due.row["owner"])
        if due.row["owner"] == "alice":
            raise RuntimeError("x")
        return {"status": "ok", "detail": "fine"}
    sr.set_dispatcher(boom)
    a = sr.ensure_row("alice", "briefing", "briefing", TZ)
    # carol is not in BRIEFING_USERS: she gets a row only because she turned the briefing on
    c = sr.ensure_row("carol", "briefing", "briefing", TZ)
    asyncio.run(sr.run_due(max(a["next_run"], c["next_run"]) + 1))
    assert sorted(monkeypatch_calls) == ["alice", "carol"]
    assert sr.get_row(a["id"])["last_status"] == "failed" and sr.get_row(c["id"])["last_status"] == "ok"


# ── preferences changed after the row was planned ───────────────────────────

def test_pref_change_earlier_and_later_recomputes(env):
    prefs("alice", "09:00")
    r = briefing_row()
    now = r["next_run"] - 3600
    prefs("alice", "08:00")
    r2 = sr.reconcile_one(sr.get_row(r["id"]), sr._context(), now)
    assert local(r2["next_run"]).strftime("%H:%M") == "08:00"
    prefs("alice", "11:00")
    r3 = sr.reconcile_one(sr.get_row(r["id"]), sr._context(), now)
    assert local(r3["next_run"]).strftime("%H:%M") == "11:00"


def test_unchanged_prefs_never_push_a_due_slot_away(env):
    prefs("alice", "09:00")
    r = briefing_row()
    late = sr.reconcile_one(sr.get_row(r["id"]), sr._context(), r["next_run"] + 30)
    assert late["next_run"] == r["next_run"]


def test_pref_changed_between_plan_and_fire_is_not_fired(env):
    prefs("alice", "09:00")
    r = briefing_row()
    prefs("alice", "09:30")                                             # changed, not yet reconciled
    assert asyncio.run(sr.run_due(r["next_run"] + 1)) == [] and env == []
    assert local(sr.get_row(r["id"])["next_run"]).strftime("%H:%M") == "09:30"


def test_person_who_turned_it_off_has_a_disabled_row(env):
    prefs("alice", "09:00")
    r = briefing_row()
    prefs("alice", "09:00", enabled=False)
    r2 = sr.reconcile_one(sr.get_row(r["id"]), sr._context(), r["next_run"] - 10)
    assert r2["enabled"] is False and r2["next_run"] is None
    assert asyncio.run(sr.run_due(r["next_run"] + 10)) == [] and env == []


def test_news_editions_are_two_rows_and_only_for_who_enabled(env):
    asyncio.run(news_prefs.put("alice", {"enabled": True}))
    n = sr.sync_all(at(2026, 12, 11, 5, 0))
    rows = sr.list_for("alice")
    assert {(x["job"], x["slot"]) for x in rows} == {("briefing", "briefing"), ("news-digest", "news:morning"),
                                                     ("news-digest", "news:evening")}
    assert sr.list_for("carol") == [] and n == 3


# ── the interface to the handlers ───────────────────────────────────────────

def test_phase4_default_never_calls_the_live_handlers(env, monkeypatch):
    sr.set_dispatcher(None)                                              # the shipped default
    async def boom(params):
        raise AssertionError("a live handler was called")
    monkeypatch.setattr(jobs, "job_briefing", boom)
    from assist.news import digest
    monkeypatch.setattr(digest, "job_news_digest", boom)
    asyncio.run(news_prefs.put("alice", {"enabled": True}))
    prefs("alice", "09:00")
    sr.sync_all(at(2026, 12, 11, 5, 0))
    # rows are planned from the real clock, so the horizon must come from it too: a fixed date went stale on 2026-12-13
    ids = asyncio.run(sr.run_due(time.time() + 86400 * 3))
    assert ids
    assert {x["last_status"] for x in sr.list_for("alice") if x["last_status"]} <= {"recorded", "missed"}


def test_builtin_wrappers_use_scheduled_mode_for_one_person(env, monkeypatch):
    seen = []

    async def fake_b(params):
        seen.append(("b", params))
        return {"status": "ok", "detail": "d"}

    async def fake_n(params):
        seen.append(("n", params))
        return {"status": "ok", "detail": "d"}
    monkeypatch.setattr(jobs, "job_briefing", fake_b)
    from assist.news import digest
    monkeypatch.setattr(digest, "job_news_digest", fake_n)
    asyncio.run(news_prefs.put("alice", {"enabled": True}))
    asyncio.run(sr.call_builtin("briefing", "briefing", "alice", dry_run=True))
    asyncio.run(sr.call_builtin("news-digest", "news:morning", "alice", dry_run=False))
    asyncio.run(sr.call_builtin("briefing", "briefing", "carol", dry_run=False))     # not a recipient: not called
    assert seen == [("b", {"users": ["alice"], "mode": "scheduled", "dry_run": True}),
                    ("n", {"users": ["alice"], "mode": "scheduled", "dry_run": False})]
    assert all(p["mode"] != "now" for _, p in seen)


def test_builtin_dispatcher_maps_outcomes(env, monkeypatch):
    async def fake_b(params):
        return {"status": "error", "detail": "x"}
    monkeypatch.setattr(jobs, "job_briefing", fake_b)
    prefs("alice", "09:00")
    r = briefing_row()
    out = asyncio.run(sr.builtin_dispatcher(dry_run=True)(sr.Due("r", r, r["next_run"], "exact", 0.0)))
    assert out["status"] == "failed"


# ── switch and worker ───────────────────────────────────────────────────────

def test_off_by_default_no_worker_no_pass(env, monkeypatch):
    monkeypatch.delenv("SYSTEM_JOBS_MODE")
    assert sr.mode() == "off" and not sr.enabled()
    monkeypatch.setenv("SYSTEM_JOBS_MODE", "bogus")
    assert sr.mode() == "off"
    monkeypatch.setenv("SYSTEM_JOBS_MODE", "off")
    asyncio.run(sr.start())
    assert sr._TASK is None
    assert asyncio.run(sr.run_due(1e12)) == []


# ── API ─────────────────────────────────────────────────────────────────────

H = bearer("sbmcp_alice")


def test_api_create_list_isolation_and_not_captured_by_schedule_id_route(client, env):
    prefs("alice", "10:50")
    r = client.post("/v1/exact-schedules", json={"job": "briefing", "timezone": TZ}, headers=H)
    assert r.status_code == 200, r.text
    row = r.json()["schedules"][0]
    assert row["job"] == "briefing" and row["next_run_local"][11:16] == "10:50" and row["timezone"] == TZ
    again = client.post("/v1/exact-schedules", json={"job": "briefing", "timezone": TZ}, headers=H).json()
    assert again["schedules"][0]["id"] == row["id"]                       # idempotent
    lst = client.get("/v1/exact-schedules", headers=H)
    assert lst.status_code == 200 and [s["id"] for s in lst.json()["schedules"]] == [row["id"]]
    hc = bearer("sbmcp_carol")
    assert client.get("/v1/exact-schedules", headers=hc).json()["schedules"] == []
    assert client.get(f"/v1/exact-schedules/{row['id']}", headers=hc).status_code == 404
    assert client.get(f"/v1/exact-schedules/{row['id']}", headers=H).json()["runs"] == []
    assert client.delete(f"/v1/exact-schedules/{row['id']}", headers=H).status_code == 405


def test_api_validation_and_switch(client, env, monkeypatch):
    assert client.post("/v1/exact-schedules", json={"job": "nope"}, headers=H).status_code == 422
    assert client.post("/v1/exact-schedules", json={"job": "briefing", "slot": "x"}, headers=H).status_code == 422
    assert client.post("/v1/exact-schedules", json={"job": "briefing", "timezone": "Mars/Base"},
                       headers=H).status_code == 422
    monkeypatch.setenv("SYSTEM_JOBS_MODE", "off")
    r = client.get("/v1/exact-schedules", headers=H)
    assert r.status_code == 503 and r.json()["error"]["code"] == "system_jobs.disabled"
