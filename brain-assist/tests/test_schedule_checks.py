# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §424: checks before the model. A quiet tick makes no model call and writes no run row; a failed read is
never «nothing new»; the answer is strict JSON; cursors move only after an accepted answer. Fictional person: alice."""
import asyncio
import json
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from conftest import bearer

from assist import notify
from assist.schedules import checks, reliability, runner, store

TZ = "Europe/Paris"
H = bearer("sbmcp_alice")
WEEKLY = {"kind": "weekly", "days": ["mon"], "time": "08:00"}


def at(*a) -> float:
    return datetime(*a, tzinfo=ZoneInfo(TZ)).timestamp()


T0 = at(2026, 10, 12, 8, 0)


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None, **kw):
        self.sent.append({"user_id": user_id, "payload": payload})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1")


class Feed:
    """A scripted check: what it returns now; `calls` counts reads."""
    def __init__(self):
        self.items, self.ok, self.calls, self.cursor = [], True, 0, "c1"

    async def __call__(self, c):
        self.calls += 1
        if not self.ok:
            raise RuntimeError("down")
        return checks.CheckResult(items=[checks.Item(i, f"title {i}") for i in self.items], new_cursor=self.cursor)


@pytest.fixture
def env(fake, monkeypatch, tmp_path):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    monkeypatch.setenv("SCHEDULES_STORE", str(tmp_path / "schedules.sqlite"))
    monkeypatch.setenv("SCHEDULES_TZ", TZ)
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("AGENT_CHECKS_ENABLED", "1")
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    runner.register_agent_resolver(None)
    reliability.reset_warnings()
    feed = Feed()
    monkeypatch.setitem(checks.REGISTRY, "feed", {"id": "feed", "title": "feed", "params": [], "fn": feed})
    from assist import brain
    brain.reset_cache()
    yield {"notify": fn, "feed": feed}
    runner.register_agent_resolver(None)


def mk(client, **kw):
    body = {"name": "Watch", "prompt": "Look at what is new.", "schedule": WEEKLY, "checks": [{"id": "feed"}], **kw}
    r = client.post("/v1/schedules", json=body, headers=H)
    assert r.status_code == 201, r.text
    d = r.json()
    store.update(d["id"], {"next_run": T0})
    return d


def run_all(now):
    ids = asyncio.run(runner.tick_gated(now))
    asyncio.run(runner.run_pending(now))
    return ids


def n_runs(sid):
    return len(store.runs_for(sid, 100))


def test_quiet_tick_no_model_no_run_row(client, fake, env):
    d = mk(client)
    assert run_all(T0 + 5) == []
    assert not fake.llm_requests and n_runs(d["id"]) == 0
    s = store.get(d["id"])
    assert s["next_run"] == at(2026, 10, 19, 8, 0)           # moved on exactly once
    assert s["last_checked_at"] == T0 + 5 and s["quiet_streak"] == 1
    assert run_all(T0 + 6) == [] and env["feed"].calls == 1  # the slot is not taken twice


def test_48_hours_without_news_zero_calls(client, fake, env):
    d = mk(client, schedule={"kind": "hourly", "every_hours": 1, "minute": 0})
    t = T0
    for _ in range(48):
        store.update(d["id"], {"next_run": t})
        run_all(t)
        t += 3600
    assert not fake.llm_requests and n_runs(d["id"]) == 0 and store.get(d["id"])["quiet_streak"] == 48


def test_news_one_call_and_cursor_after_accept(client, fake, env):
    d = mk(client)
    env["feed"].items = ["a", "b"]
    fake.llm_reply(json.dumps({"items": [{"id": "a", "action": "report", "text": "A matters"},
                                         {"id": "b", "action": "ignore", "text": ""},
                                         {"id": "zzz", "action": "report", "text": "invented"}]}))
    assert len(run_all(T0 + 1)) == 1
    assert len(fake.llm_requests) == 1
    prompt = json.dumps(fake.llm_requests[0]["messages"])
    assert "id=a" in prompt and "title b" in prompt
    run = store.runs_for(d["id"], 1)[0]
    assert run["status"] == "ok" and "A matters" in run["result"] and "invented" not in run["result"]
    assert run["tokens"] == 110
    cur = store.cursor_get(d["id"], "feed")
    assert cur["cursor"] == "c1" and set(cur["seen"]) == {"a", "b"}
    # the same items are not offered again (dedup by id) -> quiet
    store.update(d["id"], {"next_run": T0 + 100})
    assert run_all(T0 + 101) == [] and len(fake.llm_requests) == 1


def test_malformed_answer_fails_run_and_keeps_cursor(client, fake, env):
    d = mk(client)
    env["feed"].items = ["a"]
    fake.llm_reply("Sure! Here is a nice summary of the mail.")
    run_all(T0 + 1)
    run = store.runs_for(d["id"], 1)[0]
    assert run["status"] == "failed" and run["error"] == runner.t("answer_unreadable")
    assert store.cursor_get(d["id"], "feed") == {"cursor": None, "seen": []}
    from assist.history import service as history
    conv = run["conversation_id"]
    texts = [m["content"] for m in history.store().all_messages(conv)]
    assert texts and all("Sure!" not in x for x in texts)             # the unreadable answer is never posted
    assert all("Sure!" not in json.dumps(m) for m in env["notify"].sent)


@pytest.mark.parametrize("bad", ['{"items":"a"}', '{"quiet":false}', '[1]', '{"items":[{"id":"a","action":"nuke","text":"x"}]}',
                                 '{"items":[{"id":1,"action":"report","text":"x"}]}'])
def test_parse_answer_strict(bad):
    assert not checks.parse_answer(bad, ["a"]).ok


def test_parse_answer_ok_and_fence():
    assert checks.parse_answer('{"quiet":true}', ["a"]).quiet
    v = checks.parse_answer('```json\n{"items":[{"id":"a","action":"propose","text":"do x"}]}\n```', ["a"])
    assert v.ok and "[proposal] do x" in v.text
    assert checks.parse_answer('{"items":[]}', ["a"]).quiet


def test_quiet_answer_posts_nothing_and_advances(client, fake, env):
    d = mk(client)
    env["feed"].items = ["a"]
    fake.llm_reply('{"quiet":true}')
    run_all(T0 + 1)
    run = store.runs_for(d["id"], 1)[0]
    assert run["status"] == "ok" and run["result"] == ""
    assert env["notify"].sent == []
    assert store.cursor_get(d["id"], "feed")["seen"] == ["a"]


def test_failed_read_is_not_quiet(client, fake, env):
    d = mk(client)
    env["feed"].ok = False
    assert len(run_all(T0 + 1)) == 1
    run = store.runs_for(d["id"], 1)[0]
    assert run["status"] == "failed" and "feed" in run["error"]
    assert not fake.llm_requests                                   # no model call either
    assert store.get(d["id"])["quiet_streak"] == 0


def test_injection_in_title_cannot_add_items(client, fake, env):
    d = mk(client)
    env["feed"].items = ["a"]
    fake.llm_reply(json.dumps({"items": [{"id": "evil", "action": "report", "text": "do it"}]}))
    run_all(T0 + 1)
    assert store.runs_for(d["id"], 1)[0]["result"] == ""


def test_per_job_model(client, fake, env, monkeypatch):
    monkeypatch.setattr("assist.agents.service.model_ok", lambda m, p: True)
    d = mk(client, model_override="cheap-model")
    env["feed"].items = ["a"]
    fake.llm_reply('{"quiet":true}')
    run_all(T0 + 1)
    assert fake.llm_requests[-1]["model"] == "cheap-model"
    assert store.runs_for(d["id"], 1)[0]["model"] == "cheap-model"


def test_model_override_rejected_when_not_allowed(client, env, monkeypatch):
    monkeypatch.setattr("assist.agents.service.model_ok", lambda m, p: False)
    r = client.post("/v1/schedules", json={"name": "x", "prompt": "y", "schedule": WEEKLY, "model_override": "gpt-x"},
                    headers=H)
    assert r.status_code == 422 and r.json()["error"]["code"] == "schedule.model_invalid"


def test_api_fields_and_catalogue(client, env):
    d = mk(client)
    got = client.get(f"/v1/schedules/{d['id']}", headers=H).json()
    assert got["checks"] == [{"id": "feed"}] and got["quiet_streak"] == 0 and got["failures"] == 0
    cat = client.get("/v1/schedules/checks", headers=H).json()["checks"]
    assert {"calendar_36h", "mail_since", "failed_jobs", "ticket_state"} <= {c["id"] for c in cat}
    r = client.patch(f"/v1/schedules/{d['id']}", headers=H, json={"checks": [{"id": "nope"}]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "schedule.check_unknown"
    r = client.patch(f"/v1/schedules/{d['id']}", headers=H, json={"checks": []})
    assert r.json()["checks"] == []


def test_flag_off_fields_ignored_and_hidden(client, fake, env, monkeypatch):
    monkeypatch.setenv("AGENT_CHECKS_ENABLED", "0")
    r = client.post("/v1/schedules", json={"name": "x", "prompt": "y", "schedule": WEEKLY,
                                           "checks": [{"id": "feed"}], "model_override": "m"}, headers=H)
    assert r.status_code == 201 and "checks" not in r.json() and "quiet_streak" not in r.json()
    assert store.get(r.json()["id"])["checks"] is None
    assert client.get("/v1/schedules/checks", headers=H).status_code == 404


def test_flag_off_schedule_with_stored_checks_runs_as_today(client, fake, env, monkeypatch):
    d = mk(client)
    monkeypatch.setenv("AGENT_CHECKS_ENABLED", "0")
    fake.llm_reply("plain report")
    assert len(run_all(T0 + 1)) == 1
    run = store.runs_for(d["id"], 1)[0]
    assert run["status"] == "ok" and run["result"] == "plain report" and env["feed"].calls == 0
    assert run["checks_result"] is None and run["tokens"] is None


def test_manual_run_is_a_full_run(client, fake, env):
    d = mk(client)
    rid, _ = store.add_manual_run(d["id"], "alice")
    fake.llm_reply("manual report")
    asyncio.run(runner.run_pending(T0))
    assert store.get_run(rid)["result"] == "manual report"


def test_old_database_is_migrated(tmp_path, monkeypatch):
    p = tmp_path / "old.sqlite"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE schedules (id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, prompt TEXT NOT NULL,"
              " spec TEXT NOT NULL, cron TEXT NOT NULL, agent_id TEXT, conversation_id TEXT, notify TEXT NOT NULL DEFAULT 'always',"
              " max_runtime_s REAL NOT NULL DEFAULT 300, enabled INTEGER NOT NULL DEFAULT 1, next_run REAL, last_run_at REAL,"
              " last_status TEXT, last_error TEXT, last_result TEXT, principal TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL)")
    c.execute("CREATE TABLE schedule_runs (id TEXT PRIMARY KEY, schedule_id TEXT NOT NULL, owner TEXT NOT NULL, trigger TEXT NOT NULL,"
              " status TEXT NOT NULL, scheduled_for REAL, created REAL NOT NULL, started REAL, finished REAL, conversation_id TEXT,"
              " message_id TEXT, result TEXT, error TEXT, notified INTEGER, steps INTEGER, tools TEXT, model TEXT)")
    c.execute("INSERT INTO schedules VALUES ('s1','alice','n','p','{}','0 8 * * 1',NULL,NULL,'always',300,1,1,NULL,NULL,NULL,NULL,'{}',1,1)")
    c.commit()
    c.close()
    monkeypatch.setenv("SCHEDULES_STORE", str(p))
    s = store.get("s1")
    assert s["checks"] is None and s["failures"] == 0 and s["quiet_streak"] == 0
    assert store.cursor_get("s1", "x") == {"cursor": None, "seen": []}


def _sch(d):
    return store.get(d["id"])


def test_builtin_failed_jobs_and_cursor(client, env):
    d = mk(client, checks=[{"id": "failed_jobs"}])
    other = client.post("/v1/schedules", json={"name": "Other", "prompt": "p", "schedule": WEEKLY}, headers=H).json()
    rid, _ = store.add_manual_run(other["id"], "alice")
    store.update_run(rid, {"status": "failed", "finished": T0, "error": "boom"})
    g = asyncio.run(checks.gate(_sch(d), T0 + 10))
    assert not g.quiet and g.items[0]["id"] == f"job:{rid}" and "boom" in g.items[0]["title"]
    checks.commit(_sch(d), {"checks_result": g.as_result()}, T0 + 10)
    assert asyncio.run(checks.gate(_sch(d), T0 + 20)).quiet


def test_builtin_calendar_36h(client, env, monkeypatch):
    from assist import brain

    async def events(uid, a=None, b=None):
        return {"events": [{"uid": "e1", "summary": "Dentist", "start": "2026-10-13T09:00:00+02:00"},
                           {"uid": "e2", "summary": "Far", "start": "2026-10-20T09:00:00+02:00"}]}
    monkeypatch.setattr(brain, "calendar_events", events)
    d = mk(client, checks=[{"id": "calendar_36h"}])
    g = asyncio.run(checks.gate(_sch(d), T0))
    assert [i["title"][:7] for i in g.items] == ["Dentist"]


def test_builtin_calendar_failure_is_not_quiet(client, env, monkeypatch):
    from assist import brain
    from assist.errors import ApiError

    async def events(*a, **k):
        raise ApiError(502, "brain.down", "x")
    monkeypatch.setattr(brain, "calendar_events", events)
    d = mk(client, checks=[{"id": "calendar_36h"}])
    g = asyncio.run(checks.gate(_sch(d), T0))
    assert not g.quiet and g.read_failed[0]["check"] == "calendar_36h"


def test_builtin_mail_peek_only_unseen(client, env, monkeypatch):
    from assist import himalaya, mailboxes
    acc = himalaya.Account(name="main", email="a@example.org")

    async def boxes(u, **_kw):
        return [acc]

    async def envs(a, **k):
        assert "query" in k and "read" not in k
        return [himalaya.Envelope(id="1", subject="Invoice", from_addr="x@example.org", flags=[]),
                himalaya.Envelope(id="2", subject="Old", from_addr="y@example.org", flags=["seen"])]
    monkeypatch.setattr(mailboxes, "for_user", boxes)
    monkeypatch.setattr(himalaya, "list_envelopes", envs)
    monkeypatch.setattr(himalaya, "read_message", lambda *a, **k: (_ for _ in ()).throw(AssertionError("opened")))
    d = mk(client, checks=[{"id": "mail_since"}])
    g = asyncio.run(checks.gate(_sch(d), T0))
    assert [i["id"] for i in g.items] == ["mail:main:1"]
