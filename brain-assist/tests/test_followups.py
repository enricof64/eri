# SPDX-License-Identifier: AGPL-3.0-only
"""Follow-ups (SPEC §48): «monitora e dimmi tra 5 minuti».

An agent schedules a check; later the server runs the SAME agent in the SAME
conversation with read-only tools, posts the answer in the chat and pushes it.
Every test that runs a turn runs it for two different agents on two different
tool servers: nothing here is specific to one agent. Fictional people only.
"""
import asyncio
import json
import time

import pytest

import fake_openapi
from conftest import bearer
from test_mcp import FakeNotify
from test_openapi import ALICE, add_api, api_url, env  # noqa: F401 - fixtures

from assist import followups, notify
from assist.agents import service as agents
from assist.tools import ToolContext

H = bearer("sbmcp_alice")
HB = bearer("sbmcp_bob")

AGENTS = [
    pytest.param(("Queue", "/twostep", "Media", "queue_status", "resume_download", {"item_id": "7"}),
                 id="media-agent"),
    pytest.param(("Pantry", "", "Pantry", "list_items", "remove_item", {"item_id": "2"}),
                 id="pantry-agent"),
]


@pytest.fixture(autouse=True)
def _clean():
    st = followups.store()
    with st._conn() as c:
        c.execute("DELETE FROM followups")
        c.execute("DELETE FROM followup_runs")
    yield


@pytest.fixture
def phone(monkeypatch):
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    return fn


def _setup(client, env, spec):  # noqa: F811
    server, base, agent, read, write, wargs = spec
    add_api(client, env["url"] + base, name=server, offer_to_eri=False)
    slug = server.lower()
    # the agent does NOT list `follow_up` nor `timer`: they come with every agent
    a = client.post("/v1/agents", headers=H, json={
        "name": agent, "tools": ["web_search", f"oapi__{slug}__*"]})
    assert a.status_code == 201, a.text
    return a.json()["id"], f"oapi__{slug}__{read}", f"oapi__{slug}__{write}", wargs


def _offered(req):
    return [t["function"]["name"] for t in req.get("tools") or []]


def _messages(client, cid):
    return client.get(f"/v1/history/conversations/{cid}/messages", headers=H).json()["messages"]


def _schedule(client, fake, aid, args, reply="Ok, ricontrollo io."):
    fake.llm_reply("", [("follow_up", {"action": "create", **args})])
    fake.llm_reply(reply)
    d = client.post("/v1/assist", headers=H, json={"text": "monitora e dimmi tra 5 minuti",
                                                   "agent_id": aid, "client": "chat"}).json()
    rows = followups.store().for_owner("alice", d["conversation_id"])
    return d, rows


def _tick(minutes):
    return asyncio.run(followups.tick(time.time() + minutes * 60))


# ── scheduling and one run ──────────────────────────────────────────────────

@pytest.mark.parametrize("spec", AGENTS)
def test_agent_schedules_and_the_run_reports_in_the_same_chat(client, fake, env, phone, spec):  # noqa: F811
    aid, read, write, wargs = _setup(client, env, spec)
    d, rows = _schedule(client, fake, aid, {"check": "lo stato del download 7", "minutes": 5})
    first = fake.llm_requests[0]
    assert [n for n in _offered(first) if not n.startswith("oapi__")][-2:] == ["timer", "follow_up"]
    tool_msg = [m for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert tool_msg.startswith("Follow-up fu_") and "scheduled" in tool_msg, tool_msg
    assert len(rows) == 1 and rows[0]["agent_id"] == aid and rows[0]["agent_name"] == spec[2]
    cid = d["conversation_id"]
    # not due yet
    assert asyncio.run(followups.tick(time.time() + 60)) == []
    n = len(fake.llm_requests)
    fake.llm_reply("", [(read, {})])
    fake.llm_reply("Natale in India è al 42%.")
    assert _tick(6) == [rows[0]["id"]]
    job = fake.llm_requests[n:]
    offered = set(_offered(job[0]))
    # read-only: the agent's server (every non-read call there asks the phone),
    # the read built-ins, the tool itself (to stop a repeat); no egress, no
    # built-in writes, no device actions, no timer
    assert read in offered and write in offered and "follow_up" in offered
    assert not offered & {"read_url", "remember", "task_add", "journal_note", "timer", "artifact"}
    user = [m for m in job[0]["messages"] if m["role"] == "user"][-1]["content"]
    assert f'[Agent "{spec[2]}"' in user and "Ricontrollo programmato" in user
    assert fake_openapi.STATE.calls[-1]["op"] == spec[3]
    # the chat: the entry, then the answer to it
    msgs = _messages(client, cid)
    assert msgs[-1]["role"] == "assistant" and msgs[-1]["content"] == "Natale in India è al 42%."
    note = msgs[-2]
    assert note["kind"] == "follow_up" and msgs[-1]["parent_id"] == note["id"]
    # one push, from the agent, that opens the chat
    pushes = [s for s in phone.sent if s["category"] == "message"]
    assert len(pushes) == 1, phone.sent
    p = pushes[0]["payload"]
    assert p["title"] == spec[2] and p["body"].startswith("Natale in India è al 42%")
    assert p["deep_link"] == f"brain://chat/{cid}"
    # done, and audited
    f = followups.store().get(rows[0]["id"])
    assert f["state"] == "done" and f["end_reason"] == "once" and f["runs"] == 1
    r = client.get(f"/v1/followups/{f['id']}", headers=H).json()
    assert r["runs_log"][0]["status"] == "ok" and r["runs_log"][0]["notified"] == 1
    assert _tick(30) == []                               # never twice


@pytest.mark.parametrize("spec", AGENTS)
def test_a_write_in_the_run_asks_the_phone(client, fake, env, phone, spec):  # noqa: F811
    """Even a `trusted` write: the run is driven by nobody (SPEC §45.2)."""
    aid, read, write, wargs = _setup(client, env, spec)
    sid = next(s["id"] for s in client.get("/v1/mcp/servers", headers=H).json()["servers"]
               if s["name"] == spec[0])
    client.patch(f"/v1/mcp/servers/{sid}/tools/{write.rsplit('__', 1)[-1]}", headers=H,
                 json={"trusted": True})
    _schedule(client, fake, aid, {"check": "se è bloccato, riprendilo", "minutes": 5})
    fake.llm_reply("", [(write, wargs)])
    fake.llm_reply("Era bloccato: ti ho chiesto conferma sul telefono.")
    _tick(6)
    assert spec[4] not in [c["op"] for c in fake_openapi.STATE.calls]
    asks = [s for s in phone.sent if (s["payload"] or {}).get("approval", {}).get("nonce")]
    assert len(asks) == 1
    tool_msg = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "NOTHING has been executed" in tool_msg


def test_built_in_write_in_the_run_is_refused(client, fake, env, phone):  # noqa: F811
    aid, *_ = _setup(client, env, AGENTS[1].values[0])
    _schedule(client, fake, aid, {"check": "la dispensa", "minutes": 5})
    fake.llm_reply("", [("remember", {"text": "x"})])
    fake.llm_reply("Fatto.")
    _tick(6)
    tool_msg = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "tool not available in this conversation" in tool_msg or "unknown" in tool_msg.lower()


# ── repeat ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("spec", AGENTS)
def test_repeat_stops_when_the_condition_is_met(client, fake, env, phone, spec):  # noqa: F811
    aid, read, *_ = _setup(client, env, spec)
    d, [f] = _schedule(client, fake, aid, {"check": "il download", "minutes": 5, "every_minutes": 10,
                                           "until": "il download è finito", "max_runs": 10})
    assert f["every_s"] == 600 and f["max_runs"] == 10
    fake.llm_reply("Al 42%.")
    _tick(6)
    assert followups.store().get(f["id"])["state"] == "active"
    fake.llm_reply("", [("follow_up", {"action": "stop"})])
    fake.llm_reply("Finito!")
    _tick(16)
    g = followups.store().get(f["id"])
    assert g["state"] == "done" and g["end_reason"] == "condition" and g["runs"] == 2
    assert _tick(60) == []
    bodies = [s["payload"]["body"] for s in phone.sent if s["category"] == "message"]
    assert bodies == ["Al 42%.", "Finito!"]
    # the run itself may not schedule more
    assert "follow_up" in _offered(fake.llm_requests[-1]) or fake.llm_requests[-1].get("tools") is None


def test_repeat_stops_at_max_runs(client, fake, env, phone):  # noqa: F811
    aid, *_ = _setup(client, env, AGENTS[0].values[0])
    d, [f] = _schedule(client, fake, aid, {"check": "la coda", "minutes": 5, "every_minutes": 5,
                                           "max_runs": 2})
    fake.llm_reply("Uno.")
    _tick(6)
    fake.llm_reply("Due.")
    _tick(12)
    g = followups.store().get(f["id"])
    assert g["state"] == "done" and g["end_reason"] == "max_runs"
    bodies = [s["payload"]["body"] for s in phone.sent if s["category"] == "message"]
    assert bodies == ["Uno.", "Due. (ultimo controllo)"]
    assert _tick(30) == []


def test_repeat_ends_after_the_span(client, fake, env, phone, monkeypatch):  # noqa: F811
    monkeypatch.setenv("FOLLOWUPS_MAX_SPAN_S", "600")
    aid, *_ = _setup(client, env, AGENTS[0].values[0])
    d, [f] = _schedule(client, fake, aid, {"check": "la coda", "minutes": 5, "every_minutes": 10})
    fake.llm_reply("Uno.")
    _tick(6)
    fake.llm_reply("Due.")
    _tick(16)
    assert followups.store().get(f["id"])["end_reason"] == "expired"


def test_nested_create_is_refused_in_the_run(client, fake, env, phone):  # noqa: F811
    aid, *_ = _setup(client, env, AGENTS[0].values[0])
    _schedule(client, fake, aid, {"check": "la coda", "minutes": 5})
    fake.llm_reply("", [("follow_up", {"action": "create", "check": "ancora", "minutes": 5})])
    fake.llm_reply("Fatto.")
    _tick(6)
    tool_msg = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]["content"]
    assert tool_msg.startswith("NOT created")
    assert len(followups.store().for_owner("alice", active_only=False)) == 1


# ── cancel ──────────────────────────────────────────────────────────────────

def test_cancel_from_the_chat(client, fake, env, phone):  # noqa: F811
    aid, *_ = _setup(client, env, AGENTS[0].values[0])
    d, [f] = _schedule(client, fake, aid, {"check": "la coda", "minutes": 5, "every_minutes": 10})
    fake.llm_reply("", [("follow_up", {"action": "cancel"})])
    fake.llm_reply("Ok, smetto.")
    client.post("/v1/assist", headers=H, json={"text": "lascia stare", "agent_id": aid, "client": "chat",
                                               "conversation_id": d["conversation_id"]})
    assert followups.store().get(f["id"])["state"] == "cancelled"
    assert _tick(60) == []
    assert not [s for s in phone.sent if s["category"] == "message"]


def test_cancel_over_rest_is_the_owners_only(client, fake, env, phone):  # noqa: F811
    aid, *_ = _setup(client, env, AGENTS[0].values[0])
    d, [f] = _schedule(client, fake, aid, {"check": "la coda", "minutes": 5})
    # a second person neither sees nor cancels it
    assert client.get(f"/v1/followups/{f['id']}", headers=HB).status_code == 404
    assert client.post(f"/v1/followups/{f['id']}/cancel", headers=HB).status_code == 404
    assert client.get("/v1/followups", headers=HB).json()["followups"] == []
    mine = client.get(f"/v1/followups?conversation_id={d['conversation_id']}", headers=H).json()
    assert [x["id"] for x in mine["followups"]] == [f["id"]] and mine["limits"]["max_active"] == 5
    r = client.post(f"/v1/followups/{f['id']}/cancel", headers=H)
    assert r.status_code == 200 and r.json()["state"] == "cancelled"
    assert client.post(f"/v1/followups/{f['id']}/cancel", headers=H).status_code == 409
    assert _messages(client, d["conversation_id"])[-1]["kind"] == "follow_up_cancelled"
    assert _tick(60) == []


def test_deleting_the_chat_deletes_its_follow_ups(client, fake, env, phone):  # noqa: F811
    aid, *_ = _setup(client, env, AGENTS[0].values[0])
    d, [f] = _schedule(client, fake, aid, {"check": "la coda", "minutes": 5})
    assert client.delete(f"/v1/history/conversations/{d['conversation_id']}", headers=H).status_code == 200
    assert followups.store().get(f["id"]) is None


# ── who gets the tools ──────────────────────────────────────────────────────

def test_offered_by_client_and_identical_for_every_agent(client, fake, env):  # noqa: F811
    a1, *_ = _setup(client, env, AGENTS[0].values[0])
    a2, *_ = _setup(client, env, AGENTS[1].values[0])
    lists = []
    for aid in (a1, a2, None):
        fake.llm_reply("hi")
        body = {"text": "hello", "client": "chat"}
        if aid:
            body["agent_id"] = aid
        client.post("/v1/assist", headers=H, json=body)
        lists.append(_offered(fake.llm_requests[-1]))
    builtin = [[n for n in x if not n.startswith("oapi__")] for x in lists]
    assert builtin[0] == builtin[1] == builtin[2] and builtin[0][-2:] == ["timer", "follow_up"]
    # a client without a chat to post into (voice, quick)
    for c in ("assist", "quick"):
        fake.llm_reply("hi")
        client.post("/v1/assist", headers=H, json={"text": "hello", "client": c})
        assert "follow_up" not in _offered(fake.llm_requests[-1])


def test_every_agent_may_use_them():
    for tools in (["web_search"], [], ["oapi__x__*"]):
        a = agents.AgentTurn("ag", "X", tools=tools)
        assert a.allows("follow_up") and a.allows("timer")
    block = agents.turn_block(agents.AgentTurn("ag", "Quiet", tools=[]), ["timer", "follow_up"])
    assert "checking back later" in block and "countdown timers" in block


# ── limits ──────────────────────────────────────────────────────────────────

def _ctx(cid="c-1", user=ALICE):
    return ToolContext(principal=user, conversation={"id": cid, "owner": user.user_id})


def _create(args, ctx=None):
    return asyncio.run(followups.handle(ctx or _ctx(), {"action": "create", "check": "x", **args}))


def test_limits(monkeypatch):
    assert _create({"minutes": 0.5}).startswith("NOT created")             # < 60 s
    assert _create({"minutes": 60 * 24 * 8}).startswith("NOT created")     # > 7 days
    assert "at least 5 min" in _create({"minutes": 5, "every_minutes": 1})
    assert _create({}).startswith("NOT created")
    assert _create({"minutes": 5}, ToolContext(principal=ALICE)).startswith("NOT created")  # no chat
    monkeypatch.setenv("FOLLOWUPS_MAX_ACTIVE", "2")
    assert "scheduled" in _create({"minutes": 5}) and "scheduled" in _create({"minutes": 5})
    assert "already 2 active" in _create({"minutes": 5})
    # per-person override
    monkeypatch.setenv("FOLLOWUPS_USER_LIMITS", json.dumps({"alice": {"max_active": 3,
                                                                      "min_interval_s": 60}}))
    assert "scheduled" in _create({"minutes": 5, "every_minutes": 1})
    assert followups.limits("bob")["max_active"] == 2
    monkeypatch.setenv("FOLLOWUPS_USER_LIMITS", "{broken")
    assert followups.limits("alice")["max_active"] == 2
    # max_runs is capped
    monkeypatch.setenv("FOLLOWUPS_MAX_ACTIVE", "10")
    monkeypatch.setenv("FOLLOWUPS_MAX_RUNS", "4")
    _create({"minutes": 5, "every_minutes": 10, "max_runs": 99})
    assert followups.store().for_owner("alice")[-1]["max_runs"] == 4


def test_at_time_and_list(monkeypatch):
    # a wall-clock time a few hours ahead in the instance timezone: a fixed "23:59" is under the
    # 60 s minimum delay in the last minute of the day, and the test then found no row to cancel
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from assist.config import settings
    soon = (datetime.now(ZoneInfo(settings().timezone)) + timedelta(hours=3)).strftime("%H:%M")
    out = _create({"at": soon})
    assert "scheduled" in out, out
    assert _create({"at": "25:00"}).startswith("NOT created")
    listing = asyncio.run(followups.handle(_ctx(), {"action": "list"}))
    assert listing.startswith("Active follow-ups") or listing.startswith("No active")
    # another chat's list does not show them; another person cannot cancel them
    assert asyncio.run(followups.handle(_ctx("c-2"), {"action": "list"})).startswith("No active")
    from assist.auth import Principal
    bob = Principal("bob", ("bob",), "app-bob", "bob")
    fid = followups.store().for_owner("alice")[0]["id"]
    out = asyncio.run(followups.handle(_ctx("c-1", bob), {"action": "cancel", "id": fid}))
    assert out.startswith("No such") and followups.store().get(fid)["state"] == "active"


def test_restart_releases_a_cut_run():
    _create({"minutes": 5})
    f = followups.store().for_owner("alice")[0]
    assert followups.store().claim(f["id"], f["next_run"])
    assert followups.store().due(time.time() + 600) == []
    assert followups.store().recover() == 1
    assert [x["id"] for x in followups.store().due(time.time() + 600)] == [f["id"]]
