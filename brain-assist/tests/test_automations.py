# SPDX-License-Identifier: MPL-2.0
"""The read-only list of every recurring job of a person (SPEC §876, phase 1): the flag, the shape, the
per-person isolation, the system jobs and the pointers to where they are edited. Fictional people: alice
(an administrator) and carol."""
import json

import pytest

from conftest import bearer

from assist import brain, jobs, mail_autoreply, notify
from assist.schedules import runner, store, system

TZ = "Europe/Paris"
HA, HC = bearer("sbmcp_alice"), bearer("sbmcp_carol")
WEEKLY = {"kind": "weekly", "days": ["mon"], "time": "08:00"}


@pytest.fixture
def env(fake, monkeypatch, tmp_path):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True, "memberships": []},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_carol", "carol", ["carol"], name="app-carol")
    monkeypatch.setenv("SCHEDULES_STORE", str(tmp_path / "schedules.sqlite"))
    monkeypatch.setenv("SCHEDULES_TZ", TZ)
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("JOBS_STATE", str(tmp_path / "jobs_state.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "notify.json"))
    monkeypatch.setenv("SELF_REVIEW_STORE", str(tmp_path / "self_review.sqlite"))
    monkeypatch.setenv("BRIEFING_USERS", "alice")
    monkeypatch.setenv("BIRTHDAY_USERS", "alice")
    monkeypatch.setenv("AUTOMATIONS_LIST_ENABLED", "1")
    runner.register_agent_resolver(None)
    brain.reset_cache()
    yield
    runner.register_agent_resolver(None)


def mk(client, h, **kw):
    r = client.post("/v1/schedules", json={"name": "Expenses review", "prompt": "Review.", "schedule": WEEKLY, **kw},
                    headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def by_id(body):
    return {i["id"]: i for i in body["automations"]}


def test_off_by_default(client, env, monkeypatch):
    monkeypatch.delenv("AUTOMATIONS_LIST_ENABLED")
    for path in ("/v1/automations", "/v1/schedules/system"):
        r = client.get(path, headers=HA)
        assert r.status_code == 404 and r.json()["error"]["code"] == "automations.off"


def test_requires_a_person(client, env):
    assert client.get("/v1/automations").status_code == 401


def test_lists_every_family_in_one_shape(client, env):
    s = mk(client, HA)
    body = client.get("/v1/automations", headers=HA).json()
    ids = by_id(body)
    assert f"schedule:{s['id']}" in ids
    for jid in ("system:briefing", "system:self-review", "system:compleanni"):
        assert jid in ids, jid
    sch = ids[f"schedule:{s['id']}"]
    assert sch["kind"] == "schedule" and not sch["read_only"] and sch["cadence"] == "0 8 * * 1"
    assert sch["next_run_precision"] == "exact" and sch["delivery"] == ["chat", "push"]
    assert sch["edit"]["api"] == f"/v1/schedules/{s['id']}"
    assert body["counts"]["schedule"] == 1 and body["counts"]["system"] >= 3
    keys = {"id", "kind", "scope", "name", "defined_in", "executor", "enabled", "cadence", "next_run", "last_status",
            "delivery", "state", "edit", "read_only"}
    for it in body["automations"]:
        assert keys <= set(it)


def test_system_jobs_are_read_only_and_point_to_their_settings(client, env):
    sysj = by_id(client.get("/v1/schedules/system", headers=HA).json())
    assert sysj and all(i["kind"] == "system" and i["read_only"] for i in sysj.values())
    b = sysj["system:briefing"]
    assert b["edit"]["api"] == "PUT /v1/agenda/prefs" and b["executor"]["tools"] is False
    assert b["defined_in"]["layer"] == "host_cron" and b["cadence_source"] == "documented"
    assert sysj["system:self-review"]["edit"]["api"] == "PUT /v1/self-review/settings"
    assert sysj["system:compleanni"]["edit"]["where"] == "operator"
    # `/v1/schedules/system` is not read as a schedule id
    assert client.get("/v1/schedules/system", headers=HA).status_code == 200


def test_briefing_time_days_and_next_run_come_from_the_person(client, env):
    import asyncio
    asyncio.run(notify.set_user_prefs("alice", briefing_time="07:30", briefing_enabled=True))
    b = by_id(client.get("/v1/automations", headers=HA).json())["system:briefing"]
    assert b["state"]["time"] == "07:30" and b["next_run"] and "T07:30:00" in b["next_run_local"]
    assert b["warnings"] == []
    asyncio.run(notify.set_user_prefs("alice", briefing_time="10:50"))
    b = by_id(client.get("/v1/automations", headers=HA).json())["system:briefing"]
    assert b["warnings"] == ["time_after_last_tick"]          # the documented ticks stop at 10:45
    asyncio.run(notify.set_user_prefs("alice", briefing_enabled=False))
    assert "system:briefing" not in by_id(client.get("/v1/automations", headers=HA).json())


def test_next_daily_skips_days_and_today_when_sent():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = datetime(2026, 10, 7, 9, 0, tzinfo=ZoneInfo(TZ))          # a Wednesday
    nxt = datetime.fromtimestamp(system.next_daily(now, "08:00", [0]), ZoneInfo(TZ))
    assert (nxt.month, nxt.day, nxt.hour) == (10, 12, 8)             # the next Monday
    assert system.next_daily(now, "10:00", None).__class__ is float   # later today
    d = datetime.fromtimestamp(system.next_daily(now, "10:00", None, skip_today=True), ZoneInfo(TZ))
    assert d.day == 8
    assert system.next_daily(now, "25:99", None) is None


def test_isolation_between_people(client, env):
    a = mk(client, HA, name="Alice only")
    c = mk(client, HC, name="Carol only")
    ids_a = by_id(client.get("/v1/automations", headers=HA).json())
    ids_c = by_id(client.get("/v1/automations", headers=HC).json())
    assert f"schedule:{a['id']}" in ids_a and f"schedule:{c['id']}" not in ids_a
    assert f"schedule:{c['id']}" in ids_c and f"schedule:{a['id']}" not in ids_c
    # carol is in neither recipient list: no briefing and no birthdays of alice's
    assert not ({"system:briefing", "system:compleanni"} & set(ids_c))
    assert "Alice" not in json.dumps(ids_c) and "alice" not in json.dumps(ids_c)


def test_operator_jobs_only_for_an_administrator(client, env):
    admin = by_id(client.get("/v1/automations", headers=HA).json())
    other = by_id(client.get("/v1/automations", headers=HC).json())
    for jid in ("system:mail-autoreply", "system:retention", "system:agents-backup", "system:matrix-monica"):
        assert admin[jid]["scope"] == "operator" and jid not in other
    assert admin["system:mail-autoreply"]["state"]["mode"] == "dry_run"      # the safe default


def test_host_job_detail_never_leaks(client, env, monkeypatch, tmp_path):
    st = {"last": {"briefing": {"at": 1.0, "status": "ok", "delivered": 1, "detail": "bob: inviato"}},
          "briefing_sent": {"bob": "2026-01-01"}, "briefing_pending": {"bob": {}}}
    (tmp_path / "jobs_state.json").write_text(json.dumps(st))
    r = client.get("/v1/automations", headers=HA)
    assert r.status_code == 200, r.text
    body = r.text
    assert "bob" not in body and "inviato" not in body
    b = by_id(json.loads(body))["system:briefing"]
    assert b["last_status"] == "ok" and b["last_run_at"] == 1.0 and b["state"]["pending_retry"] is False


def test_news_only_when_the_person_turned_it_on(client, env):
    import asyncio
    from assist.news import prefs as news_prefs
    ids = by_id(client.get("/v1/automations", headers=HA).json())
    assert "system:news-digest" not in ids and "system:news-poll" not in ids
    asyncio.run(news_prefs.put("alice", {"enabled": True}))
    ids = by_id(client.get("/v1/automations", headers=HA).json())
    assert [e["key"] for e in ids["system:news-digest"]["state"]["editions"]] == ["morning", "evening"]
    assert ids["system:news-poll"]["delivery"] == []
    assert "system:news-digest" not in by_id(client.get("/v1/automations", headers=HC).json())


def test_routines_of_a_work_space_belong_to_their_creator(client, env):
    store.insert({"owner": "ws-scope", "name": "Weekly triage", "prompt": "-", "spec": {"kind": "daily", "time": "08:00"},
                  "cron": "0 8 * * *", "principal": {}, "kind": "routine", "space_id": "sp1", "project_id": "pr1",
                  "run_as": "alice", "next_run": 1.0, "template": {"title": "T", "agent_id": None}})
    store.insert({"owner": "ws-scope", "name": "Bob's routine", "prompt": "-", "spec": {"kind": "daily", "time": "08:00"},
                  "cron": "0 8 * * *", "principal": {}, "kind": "routine", "space_id": "sp1", "project_id": "pr1",
                  "run_as": "carol", "next_run": 1.0, "template": {}})
    a = by_id(client.get("/v1/automations", headers=HA).json())
    c = by_id(client.get("/v1/automations", headers=HC).json())
    ra = [i for i in a.values() if i["kind"] == "routine"]
    rc = [i for i in c.values() if i["kind"] == "routine"]
    assert [i["name"] for i in ra] == ["Weekly triage"] and [i["name"] for i in rc] == ["Bob's routine"]
    assert ra[0]["edit"]["api"].startswith("/v1/app/spaces/sp1/projects/pr1/routines/")


def test_code_schedules_only_when_on(client, env, monkeypatch, tmp_path):
    import time as _t
    from assist.code import scheduled
    monkeypatch.setenv("CODE_SCHEDULES_STORE", str(tmp_path / "code.sqlite"))
    scheduled._write("INSERT INTO code_schedules (id, owner, name, task, path, spec, cron, status, next_run, "
                     "max_runtime_s, notify, principal, created_at, updated_at) VALUES "
                     "('c1','alice','Nightly plan','t','p','{}','0 3 * * *','active',?,60,'always','{}',1,1)",
                     (_t.time() + 60,))
    body = client.get("/v1/automations", headers=HA).json()
    assert body["sources"]["code_schedules"] == "off" and body["counts"].get("code_schedule") is None
    monkeypatch.setenv("CODE_SCHEDULES", "1")
    body = client.get("/v1/automations", headers=HA).json()
    assert body["counts"]["code_schedule"] == 1
    assert by_id(client.get("/v1/automations", headers=HC).json()).get("code:c1") is None


def test_the_list_runs_nothing(client, env, monkeypatch):
    called = []

    async def boom(*a, **k):
        called.append(1)
    monkeypatch.setattr(notify, "notify", boom)
    monkeypatch.setitem(jobs.JOBS, "briefing", boom)
    client.get("/v1/automations", headers=HA)
    assert called == []


def test_mail_autoreply_mode_shown_is_the_one_the_job_runs(client, env, monkeypatch):
    monkeypatch.delenv("MAIL_AUTOREPLY_MODE", raising=False)
    monkeypatch.setenv(mail_autoreply.LEGACY_PREFIX + "MODE", "live")  # the legacy name still drives the job
    assert by_id(client.get("/v1/automations", headers=HA).json())["system:mail-autoreply"]["state"]["mode"] == "live"
    monkeypatch.setenv(mail_autoreply.LEGACY_PREFIX + "MODE", "off")  # anything but live is a dry run
    assert by_id(client.get("/v1/automations", headers=HA).json())["system:mail-autoreply"]["state"]["mode"] == "dry_run"
