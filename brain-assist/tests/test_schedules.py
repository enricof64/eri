# SPDX-License-Identifier: AGPL-3.0-only
"""Scheduled tasks (SPEC §20): cron and presets, API, the scheduler with a
mocked clock (claim-before-run, no double run, restart recovery, misfires),
the run itself (conversation, notification, failure) and MCP tools in a run.
Fictional people: alice and carol."""
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from conftest import bearer

from assist import notify
from assist.history import service as history
from assist.schedules import runner, store
from assist.schedules.cron import Cron, CronError, to_cron

TZ = "Europe/Paris"


def at(*a) -> float:
    return datetime(*a, tzinfo=ZoneInfo(TZ)).timestamp()


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None):
        self.sent.append({"user_id": user_id, "payload": payload, "category": category, "source": source})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1")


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
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    runner.register_agent_resolver(None)
    from assist import brain
    brain.reset_cache()
    yield {"notify": fn}
    runner.register_agent_resolver(None)


H = bearer("sbmcp_alice")
WEEKLY = {"kind": "weekly", "days": ["mon"], "time": "08:00"}


def create(client, **kw):
    body = {"name": "Expenses review", "prompt": "Review this week's expenses.", "schedule": WEEKLY, **kw}
    r = client.post("/v1/schedules", json=body, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


# ── cron ────────────────────────────────────────────────────────────────────

def test_presets_to_cron():
    assert to_cron({"kind": "daily", "time": "07:05"}) == "5 7 * * *"
    assert to_cron(WEEKLY) == "0 8 * * 1"
    assert to_cron({"kind": "weekly", "days": ["fri", "mon"], "time": "18:30"}) == "30 18 * * 1,5"
    assert to_cron({"kind": "hourly", "every_hours": 6}) == "0 */6 * * *"
    assert to_cron({"kind": "cron", "cron": "0  9 1 * *"}) == "0 9 1 * *"
    for bad in ({"kind": "daily", "time": "25:00"}, {"kind": "weekly", "days": ["xyz"], "time": "08:00"},
                {"kind": "cron", "cron": "* * *"}, {"kind": "cron", "cron": "61 * * * *"}, {"kind": "?"}):
        with pytest.raises(CronError):
            to_cron(bad)


def test_next_run_weekly_and_dom_dow_or():
    c = Cron.parse("0 8 * * 1")
    nxt = c.next_after(at(2026, 10, 7, 12, 0), TZ)          # Wednesday
    assert datetime.fromtimestamp(nxt, ZoneInfo(TZ)) == datetime(2026, 10, 12, 8, 0, tzinfo=ZoneInfo(TZ))
    c = Cron.parse("0 9 1 * 1")                              # the 1st OR any Monday
    runs = [datetime.fromtimestamp(x, ZoneInfo(TZ)).day for x in c.upcoming(at(2026, 10, 25, 0, 0), TZ, 3)]
    assert runs == [26, 1, 2]


def test_dst_gap_and_fold_run_once():
    c = Cron.parse("30 2 * * *")
    spring = [datetime.fromtimestamp(x, ZoneInfo(TZ)) for x in c.upcoming(at(2026, 3, 28, 12, 0), TZ, 2)]
    assert (spring[0].day, spring[0].hour, spring[0].minute) == (29, 3, 30)     # shifted by the gap
    autumn = c.upcoming(at(2026, 10, 24, 12, 0), TZ, 2)
    assert autumn[1] - autumn[0] == 25 * 3600                                    # once on the long day


# ── API ─────────────────────────────────────────────────────────────────────

def test_create_list_preview_and_scope(client, env):
    d = create(client)
    assert d["cron"] == "0 8 * * 1" and d["timezone"] == TZ and d["agent_id"] == "eri"
    assert d["next_run_local"].endswith("08:00:00+02:00") or d["next_run_local"].endswith("08:00:00+01:00")
    lst = client.get("/v1/schedules", headers=H).json()
    assert [s["id"] for s in lst["schedules"]] == [d["id"]] and lst["presets"]
    pv = client.post("/v1/schedules/preview", headers=H, json={"schedule": {"kind": "daily", "time": "06:00"},
                                                               "count": 3}).json()
    assert pv["cron"] == "0 6 * * *" and len(pv["next_runs"]) == 3
    hc = bearer("sbmcp_carol")
    assert client.get("/v1/schedules", headers=hc).json()["schedules"] == []
    assert client.get(f"/v1/schedules/{d['id']}", headers=hc).status_code == 404
    assert client.post(f"/v1/schedules/{d['id']}/run", headers=hc).status_code == 404
    assert client.delete(f"/v1/schedules/{d['id']}", headers=hc).status_code == 404


def test_validation(client, env):
    r = client.post("/v1/schedules", headers=H, json={
        "name": "x", "prompt": "y", "schedule": {"kind": "cron", "cron": "*/5 * * * *"}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "schedule.too_frequent"
    r = client.post("/v1/schedules", headers=H, json={
        "name": "x", "prompt": "y", "schedule": {"kind": "cron", "cron": "0 0 31 2 *"}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "schedule.never"
    r = client.post("/v1/schedules", headers=H, json={"name": "x", "prompt": "y", "schedule": WEEKLY,
                                                      "agent_id": "bad id!"})
    assert r.status_code == 422
    # the agent must exist (custom agents, SPEC §17)
    r = client.post("/v1/schedules", headers=H, json={"name": "x", "prompt": "y", "schedule": WEEKLY,
                                                      "agent_id": "unknown"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "schedule.agent_unknown"
    a = client.post("/v1/agents", headers=H, json={"name": "Finance helper", "instructions": "Be brief.",
                                                   "tools": ["weather"]})
    assert a.status_code == 201, a.text
    assert create(client, agent_id=a.json()["id"])["agent_id"] == a.json()["id"]


def test_patch_disable_enable_recomputes_from_now(client, env):
    d = create(client)
    r = client.patch(f"/v1/schedules/{d['id']}", headers=H, json={"enabled": False}).json()
    assert r["enabled"] is False and r["next_run"] is None
    r = client.patch(f"/v1/schedules/{d['id']}", headers=H,
                     json={"enabled": True, "schedule": {"kind": "daily", "time": "21:15"}}).json()
    assert r["cron"] == "15 21 * * *" and r["next_run"] is not None


# ── scheduler with a mocked clock ───────────────────────────────────────────

def _due(client, when):
    d = create(client)
    store.update(d["id"], {"next_run": when})
    return d


def test_tick_claims_once_and_runs(client, fake, env):
    t = at(2026, 10, 12, 8, 0)
    d = _due(client, t)
    assert len(runner.tick(t + 5)) == 1
    assert runner.tick(t + 5) == []                     # same slot: never twice
    assert store.get(d["id"])["next_run"] == at(2026, 10, 19, 8, 0)
    fake.llm_reply("This week: 3 expenses, 142 EUR in total.")
    done = asyncio.run(runner.run_pending(t + 6))
    assert len(done) == 1
    run = store.runs_for(d["id"], 5)[0]
    assert run["status"] == "ok" and run["trigger"] == "cron" and run["notified"] is True
    # the conversation: system project, category chat, prompt + answer
    conv = history.store().get_conversation(run["conversation_id"])
    assert conv["category"] == "chat" and conv["title"] == "Expenses review"
    pr = history.store().get_project(conv["project_id"])
    assert pr["kind"] == "schedules" and pr["owner"] == "alice"
    msgs = history.store().execute("SELECT role, content FROM messages WHERE conversation_id=? ORDER BY seq",
                                   (conv["id"],))
    assert [m["role"] for m in msgs] == ["user", "assistant"] and "142 EUR" in msgs[1]["content"]
    sent = env["notify"].sent[-1]
    assert sent["category"] == "job" and sent["payload"]["deep_link"] == f"brain://chat/{conv['id']}"
    # read-only tools only, no device/write tools offered
    names = {x["function"]["name"] for x in fake.llm_requests[-1].get("tools") or []}
    assert "task_add" not in names and "remember" not in names and "delegate_task" not in names
    # the next run reuses the same conversation and sees the previous result
    store.update(d["id"], {"next_run": t + 100})
    runner.tick(t + 101)
    fake.llm_reply("Second week.")
    asyncio.run(runner.run_pending(t + 102))
    assert store.runs_for(d["id"], 5)[0]["conversation_id"] == conv["id"]
    assert "142 EUR" in fake.llm_requests[-1]["messages"][1]["content"]


def test_no_double_run_after_restart(client, fake, env):
    t = at(2026, 10, 12, 8, 0)
    d = _due(client, t)
    rid = runner.tick(t)[0]
    assert store.start_run(rid, t + 1)                  # the process dies during the run
    n = asyncio.run(runner.recover(t + 60))
    assert n == 1 and store.get_run(rid)["status"] == "interrupted"
    assert env["notify"].sent[-1]["payload"]["title"].startswith(("Non riuscito", "Failed", "Échec"))
    assert runner.tick(t + 61) == [] and asyncio.run(runner.run_pending(t + 62)) == []
    assert not fake.llm_requests                        # nothing ran twice (nor once)
    assert store.get(d["id"])["next_run"] > t + 62


def test_misfire_grace(client, fake, env, monkeypatch):
    monkeypatch.setenv("SCHEDULES_MISFIRE_GRACE_S", "600")
    t = at(2026, 10, 12, 8, 0)
    d = _due(client, t)
    assert runner.tick(t + 3600) == []                  # 1 h late, grace 10 min: missed
    assert store.runs_for(d["id"], 1)[0]["status"] == "missed"
    assert store.get(d["id"])["next_run"] == at(2026, 10, 19, 8, 0)
    store.update(d["id"], {"next_run": t})
    assert len(runner.tick(t + 300)) == 1               # within grace: runs (once)


def test_failure_is_notified(client, fake, env):
    t = at(2026, 10, 12, 8, 0)
    d = _due(client, t)
    runner.tick(t)
    orig = fake.handler

    def broken(req):
        if req.url.path == "/v1/chat/completions":
            fake.calls.append(req)
            return httpx.Response(500, text="model down")
        return orig(req)
    from assist import http
    http.reset(httpx.MockTransport(broken))
    asyncio.run(runner.run_pending(t + 1))
    run = store.runs_for(d["id"], 1)[0]
    assert run["status"] == "failed" and "llm.error" in run["error"]
    sent = env["notify"].sent[-1]["payload"]
    assert sent["title"].startswith(("Non riuscito", "Failed", "Échec")) and "brain://chat/" in sent["deep_link"]
    assert store.get(d["id"])["last_status"] == "failed"


def test_unknown_agent_fails_the_run(client, fake, env):
    t = at(2026, 10, 12, 8, 0)
    runner.register_agent_resolver(lambda p, aid: {"id": aid})
    d = create(client, agent_id="ghost")
    runner.register_agent_resolver(lambda p, aid: None)       # deleted since
    store.update(d["id"], {"next_run": t})
    runner.tick(t)
    asyncio.run(runner.run_pending(t))
    assert "schedule.agent_unknown" in store.runs_for(d["id"], 1)[0]["error"]


def test_agent_spec_is_used(client, fake, env):
    t = at(2026, 10, 12, 8, 0)
    runner.register_agent_resolver(lambda p, aid: runner.AgentSpec(
        id=aid, system_prompt="You are the finance helper.", model="eri-tastiera", tools=["weather"]))
    d = create(client, agent_id="finance")
    store.update(d["id"], {"next_run": t})
    runner.tick(t)
    fake.llm_reply("ok")
    asyncio.run(runner.run_pending(t))
    req = fake.llm_requests[-1]
    assert req["messages"][0]["content"] == "You are the finance helper." and req["model"] == "eri-tastiera"
    assert [x["function"]["name"] for x in req["tools"]] == ["weather"]


def test_custom_agent_of_section_17(client, fake, env):
    """A real custom agent: its instructions and allowlist drive the run."""
    t = at(2026, 10, 12, 8, 0)
    a = client.post("/v1/agents", headers=H, json={"name": "Weather bot", "instructions": "Answer in one line.",
                                                   "tools": ["weath*"]}).json()
    d = create(client, agent_id=a["id"])
    store.update(d["id"], {"next_run": t})
    runner.tick(t)
    fake.llm_reply("ok")
    asyncio.run(runner.run_pending(t))
    req = fake.llm_requests[-1]
    assert [x["function"]["name"] for x in req["tools"]] == ["weather"]
    assert "Answer in one line." in req["messages"][1]["content"]


def test_run_now_and_history(client, fake, env):
    d = create(client)
    r = client.post(f"/v1/schedules/{d['id']}/run", headers=H)
    assert r.status_code == 202 and r.json()["run"]["trigger"] == "manual"
    assert client.post(f"/v1/schedules/{d['id']}/run", headers=H).status_code == 409
    fake.llm_reply("Done now.")
    asyncio.run(runner.run_pending())
    runs = client.get(f"/v1/schedules/{d['id']}/runs", headers=H).json()["runs"]
    assert runs[0]["status"] == "ok" and runs[0]["deep_link"].startswith("brain://chat/")
    s = client.get(f"/v1/schedules/{d['id']}", headers=H).json()
    assert s["last_status"] == "ok" and s["deep_link"] == runs[0]["deep_link"]
    assert client.delete(f"/v1/schedules/{d['id']}", headers=H).json()["deleted"] is True


def test_mcp_read_tool_in_a_run(client, fake, env, monkeypatch):
    import fake_mcp
    from assist.mcp_client import protocol, registry
    url = fake_mcp.start()
    monkeypatch.setenv("MCP_OWNERS", "alice")
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "127.0.0.0/8")
    protocol.reset()
    sid = client.post("/v1/mcp/servers", headers=H, json={"name": "Notes", "url": url + "/mcp"}).json()["id"]
    asyncio.run(registry.refresh(sid))
    t = at(2026, 10, 12, 8, 0)
    d = _due(client, t)
    runner.tick(t)
    fake.llm_reply("", [("mcp__notes__search_notes", {"query": "invoices"})])
    fake.llm_reply("Two notes about invoices.")
    asyncio.run(runner.run_pending(t))
    run = store.runs_for(d["id"], 1)[0]
    assert run["status"] == "ok" and run["tools"] == ["mcp__notes__search_notes"]
    assert "invoices" in [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"][0]["content"]
    protocol.reset()


# ── harness review 2026-10-13 §4.1: no web egress next to private data ─────

def _run_with_agent_tools(client, fake, tools):
    t = at(2026, 10, 12, 8, 0)
    runner.register_agent_resolver(lambda p, aid: runner.AgentSpec(id=aid, tools=tools))
    d = create(client, agent_id="digest")
    store.update(d["id"], {"next_run": t})
    runner.tick(t)
    fake.llm_reply("ok")
    asyncio.run(runner.run_pending(t))
    return [x["function"]["name"] for x in fake.llm_requests[-1].get("tools") or []]


def test_public_only_run_keeps_read_url(client, fake, env):
    assert _run_with_agent_tools(client, fake, ["web_search", "read_url"]) == ["web_search", "read_url"]


def test_read_url_dropped_next_to_a_private_reader(client, fake, env):
    assert _run_with_agent_tools(client, fake, ["ask_brain", "web_search", "read_url"]) == [
        "ask_brain", "web_search"]


def test_default_run_never_offers_read_url(client, fake, env):
    t = at(2026, 10, 12, 8, 0)
    _due(client, t)
    runner.tick(t)
    fake.llm_reply("ok")
    asyncio.run(runner.run_pending(t))
    names = [x["function"]["name"] for x in fake.llm_requests[-1].get("tools") or []]
    assert "ask_brain" in names and "read_url" not in names
