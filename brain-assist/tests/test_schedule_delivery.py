# SPDX-License-Identifier: AGPL-3.0-only
"""Delivery per schedule (SPEC §876, phase 2): validation, storage, the runner honouring the list, and the
guarantee that with the switch off or no list the notification call is exactly what it was. Fictional people:
alice and carol."""
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from conftest import bearer

from assist import notify
from assist.schedules import delivery, runner, store

TZ = "Europe/Paris"
H = bearer("sbmcp_alice")
HC = bearer("sbmcp_carol")
WEEKLY = {"kind": "weekly", "days": ["mon"], "time": "08:00"}


def at(*a) -> float:
    return datetime(*a, tzinfo=ZoneInfo(TZ)).timestamp()


class Spy:
    """Records every notify() call with ALL its keyword arguments and answers per `channels`."""

    def __init__(self):
        self.calls = []
        self.channels = None

    async def __call__(self, user_id, payload, channel=None, **kw):
        self.calls.append({"user_id": user_id, "channel": channel, **kw})
        chans = self.channels or {"push": {"ok": True}}
        return notify.DeliveryResult(user_id=user_id, category=kw.get("category") or "job", requested="push",
                                     delivered=any(c.get("ok") for c in chans.values()), channels=chans)


@pytest.fixture
def env(fake, monkeypatch, tmp_path):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_carol", "carol", ["carol"], name="app-carol")
    monkeypatch.setenv("SCHEDULES_STORE", str(tmp_path / "schedules.sqlite"))
    monkeypatch.setenv("SCHEDULES_TZ", TZ)
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    spy = Spy()
    monkeypatch.setattr(notify, "notify", spy)
    runner.register_agent_resolver(None)
    from assist import brain
    brain.reset_cache()
    yield spy
    runner.register_agent_resolver(None)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("AUTOMATIONS_DELIVERY_ENABLED", "1")


def mk(client, **kw):
    r = client.post("/v1/schedules", json={"name": "Expenses review", "prompt": "Review.", "schedule": WEEKLY, **kw},
                    headers=H)
    return r


def run_once(client, fake, d, text="All good."):
    t = at(2026, 10, 12, 8, 0)
    store.update(d["id"], {"next_run": t})
    runner.tick(t)
    fake.llm_reply(text)
    asyncio.run(runner.run_pending(t + 1))
    return store.runs_for(d["id"], 1)[0]


def test_pure_mapping():
    assert delivery.normalize(["whatsapp", "push", "push", "chat"]) == ["push", "chat", "whatsapp"]
    assert delivery.normalize(None) is None
    assert delivery.check(["mail"], work_space=False)[0] == "schedule.delivery_mail"
    assert delivery.check(["whatsapp"], work_space=True)[0] == "schedule.delivery_work"
    assert delivery.check(["push", "chat"], work_space=True) == (None, None)


def test_off_by_default_the_field_is_refused_and_hidden(client, env):
    r = mk(client, delivery=["push"])
    assert r.status_code == 422 and r.json()["error"]["code"] == "schedule.delivery_off"
    d = mk(client).json()
    assert "delivery" not in d and "delivery_effective" not in d
    from assist.schedules import routes
    assert "delivery" not in routes.public_run({"id": "r1", "delivery": {"chat": "ok"}})


def test_create_patch_and_read_back(client, env, on):
    d = mk(client).json()
    assert d["delivery"] is None and d["delivery_effective"] == ["chat", "push"]
    d = mk(client, delivery=["whatsapp", "push"]).json()
    assert d["delivery"] == ["push", "whatsapp"] and d["delivery_effective"] == ["push", "whatsapp"]
    r = client.patch(f"/v1/schedules/{d['id']}", json={"delivery": ["chat"]}, headers=H)
    assert r.json()["delivery"] == ["chat"]
    assert client.get(f"/v1/schedules/{d['id']}", headers=H).json()["delivery"] == ["chat"]
    r = client.patch(f"/v1/schedules/{d['id']}", json={"name": "Renamed"}, headers=H)
    assert r.json()["delivery"] == ["chat"]                        # a patch without the field leaves it
    r = client.patch(f"/v1/schedules/{d['id']}", json={"delivery": None}, headers=H)
    assert r.json()["delivery"] is None and r.json()["delivery_effective"] == ["chat", "push"]
    assert client.patch(f"/v1/schedules/{d['id']}", json={"delivery": []}, headers=H).json()["delivery"] == []


def test_mail_is_refused_until_phase_6(client, env, on):
    r = mk(client, delivery=["push", "mail"])
    assert r.status_code == 422 and r.json()["error"]["code"] == "schedule.delivery_mail"
    d = mk(client).json()
    r = client.patch(f"/v1/schedules/{d['id']}", json={"delivery": ["mail"]}, headers=H)
    assert r.status_code == 422 and r.json()["error"]["code"] == "schedule.delivery_mail"
    assert mk(client, delivery=["sms"]).status_code == 422          # unknown channel


def test_default_notify_call_is_unchanged(client, fake, env, on):
    d = mk(client).json()
    run = run_once(client, fake, d)
    assert run["status"] == "ok" and run["notified"] is True
    call = env.calls[-1]
    assert call["channel"] is None and "fallback" not in call and call["category"] == "job"
    assert call["source"] == "schedule"
    assert run["delivery"] == {"chat": "ok", "push": "ok"}


def test_flag_off_means_exactly_today(client, fake, env, monkeypatch):
    d = mk(client).json()
    store.update(d["id"], {"delivery": ["whatsapp"]})              # even a stored value is ignored while off
    run = run_once(client, fake, d)
    call = env.calls[-1]
    assert call["channel"] is None and "fallback" not in call and run["delivery"] is None


@pytest.mark.parametrize("lst,channel", [(["push"], "push"), (["whatsapp"], "whatsapp"),
                                         (["push", "whatsapp", "chat"], "both"), (["chat", "push"], "push")])
def test_explicit_list_picks_channels_without_fallback(client, fake, env, on, lst, channel):
    d = mk(client, delivery=lst).json()
    run_once(client, fake, d)
    call = env.calls[-1]
    assert call["channel"] == channel and call["fallback"] is False and call["category"] == "job"
    assert call["user_id"] == "alice"                              # only the owner's own channels


def test_chat_only_sends_no_notification_but_posts(client, fake, env, on):
    d = mk(client, delivery=["chat"]).json()
    run = run_once(client, fake, d, "Posted.")
    assert env.calls == [] and run["notified"] is None
    assert run["message_id"] and run["delivery"] == {"chat": "ok"}


def test_notify_never_still_wins(client, fake, env, on):
    d = mk(client, delivery=["push", "whatsapp"], notify="never").json()
    run = run_once(client, fake, d)
    assert env.calls == [] and run["message_id"]


def test_per_sink_outcome_and_one_failing_sink(client, fake, env, on):
    env.channels = {"push": {"ok": True}, "whatsapp": {"ok": False, "error": "no identity"}}
    d = mk(client, delivery=["push", "whatsapp"]).json()
    run = run_once(client, fake, d)
    assert run["delivery"] == {"chat": "ok", "push": "ok", "whatsapp": "error"} and run["notified"] is True
    shown = client.get(f"/v1/schedules/{d['id']}/runs", headers=H).json()["runs"][0]
    assert shown["delivery"] == run["delivery"] and "no identity" not in str(shown["delivery"])


def test_a_raising_notify_does_not_lose_the_chat_post(client, fake, env, on, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(notify, "notify", boom)
    d = mk(client, delivery=["push"]).json()
    run = run_once(client, fake, d)
    assert run["status"] == "ok" and run["message_id"] and run["notified"] is False


def test_failure_notice_policy_failure_only(client, fake, env, on):
    d = mk(client, delivery=["whatsapp"], notify="failure").json()
    run_once(client, fake, d)                                      # ok run: nothing sent
    assert env.calls == []


def test_work_space_task_never_whatsapp(client, env, on, monkeypatch):
    p = type("P", (), {"space": object()})()
    from assist.schedules import routes
    with pytest.raises(Exception) as e:
        routes._delivery_ok(p, ["whatsapp"])
    assert "schedule.delivery_work" in str(getattr(e.value, "code", e.value))
    assert routes._delivery_ok(p, ["push", "chat"]) == ["push", "chat"]


def test_delivery_is_per_schedule_and_per_person(client, env, on):
    a = mk(client, delivery=["whatsapp"]).json()
    r = client.patch(f"/v1/schedules/{a['id']}", json={"delivery": ["push"]}, headers=HC)
    assert r.status_code == 404                                    # carol cannot touch alice's
    assert client.get(f"/v1/schedules/{a['id']}", headers=H).json()["delivery"] == ["whatsapp"]


def test_old_database_without_the_columns_migrates(tmp_path, monkeypatch):
    import sqlite3
    p = tmp_path / "old.sqlite"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE schedules (id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, prompt TEXT NOT NULL,"
              " spec TEXT NOT NULL, cron TEXT NOT NULL, agent_id TEXT, conversation_id TEXT, notify TEXT NOT NULL DEFAULT"
              " 'always', max_runtime_s REAL NOT NULL DEFAULT 300, enabled INTEGER NOT NULL DEFAULT 1, next_run REAL,"
              " last_run_at REAL, last_status TEXT, last_error TEXT, last_result TEXT, principal TEXT NOT NULL,"
              " created_at REAL NOT NULL, updated_at REAL NOT NULL)")
    c.commit()
    c.close()
    monkeypatch.setenv("SCHEDULES_STORE", str(p))
    store._MIGRATED.discard(str(p))
    s = store.insert({"owner": "alice", "name": "x", "prompt": "y", "spec": {}, "cron": "0 8 * * *", "principal": {}})
    assert s["delivery"] is None
    store.update(s["id"], {"delivery": ["push"]})
    assert store.get(s["id"])["delivery"] == ["push"]
