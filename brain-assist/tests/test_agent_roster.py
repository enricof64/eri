# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811
"""SPEC §425: the roster with live status and the home channel. The state is derived from rows that exist (never
written by a model), `GET /v1/agents/roster` is not shadowed by `/v1/agents/{id}`, a person sees only their own
agents, the home channel is the very conversation the next run posts into, opening it twice changes nothing, and
with the flags off nothing is pinned and the routes answer 404. Fictional people only (alice, carol)."""
import asyncio
import time

import pytest

from assist.agents import roster
from assist.agents import service as agents_svc
from assist.history import service as history
from assist.schedules import runner, store as sstore
from test_agent_autonomy import HA, HC, connect, env, new_agent, run_once  # noqa: F401
from test_agent_caps import T0, auto_agent, messages, new_schedule, unattended  # noqa: F401
from test_agent_caps import _clean_flags  # noqa: F401


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("AGENT_ROSTER_ENABLED", "1")
    monkeypatch.setenv("AGENT_HOME_CHANNEL", "1")


S = {"enabled": True}


# ── the pure derivation ─────────────────────────────────────────────────────

@pytest.mark.parametrize("level,scheds,running,appr,prop,state", [
    ("propose", [S], [], 0, 0, "idle"),
    ("propose", [], [], 0, 0, "idle"),                       # autonomous, no alarm clock yet
    ("off", [S], [], 0, 0, "paused"),
    ("read", [{"enabled": False}], [], 0, 0, "paused"),      # every alarm clock is off
    ("read", [{"enabled": False}, S], [], 0, 0, "idle"),
    ("propose", [S], ["Monday report"], 0, 0, "working"),
    ("propose", [S], [], 1, 0, "waiting_for_you"),
    ("propose", [S], [], 0, 2, "waiting_for_you"),
    ("off", [S], [], 0, 1, "waiting_for_you"),               # waiting beats paused: the person must hear of it
    ("off", [S], ["x"], 3, 3, "working"),                    # working beats everything
    ("read", [{"enabled": False}], ["x"], 0, 0, "working"),
    ("bogus", [S], [], 0, 0, "paused"),                      # an unknown level is `off`
])
def test_state_matrix(level, scheds, running, appr, prop, state):
    d = roster.derive(level, scheds, running, appr, prop)
    assert d["state"] == state
    assert d["detail"] == (running[0] if state == "working" else "")
    assert state in roster.STATES


# ── the route ───────────────────────────────────────────────────────────────

def test_the_route_is_not_shadowed_by_the_agent_id_route(client, env, on):
    r = client.get("/v1/agents/roster", headers=HA)
    assert r.status_code == 200 and r.json() == {"agents": []}      # not `get_agent("roster")` (404 agents.not_found)


def test_a_person_sees_only_their_own_agents(client, env, on):
    a = auto_agent(client, "propose")
    new_agent(client, h=HC, name="Carol's")
    rows = client.get("/v1/agents/roster", headers=HA).json()["agents"]
    assert [r["id"] for r in rows] == [a["id"]]
    assert [r["name"] for r in client.get("/v1/agents/roster", headers=HC).json()["agents"]] == ["Carol's"]


def test_roster_lifecycle_idle_working_waiting_paused(client, fake, env, on):
    connect(client, env)
    a = new_agent(client, tools=["mcp__notes__*"])
    client.patch(f"/v1/agents/{a['id']}", headers=HA, json={"autonomy": "propose"})
    row = lambda: client.get("/v1/agents/roster", headers=HA).json()["agents"][0]   # noqa: E731
    assert row()["state"] == "idle" and row()["next_run"] is None and row()["home_conversation"] is None
    s = new_schedule(client, a["id"])
    assert row()["state"] == "idle" and row()["next_run"] == sstore.get(s["id"])["next_run"]
    # a run in progress
    sstore.update(s["id"], {"next_run": T0})
    rid = runner.tick(T0)[0]
    sstore.start_run(rid, time.time())
    assert row()["state"] == "working" and row()["detail"] == s["name"]
    sstore.update_run(rid, {"status": "failed", "finished": time.time(), "error": "boom"})
    r = row()
    assert r["state"] == "idle" and r["last_run"]["status"] == "failed" and r["last_error"] == "boom"
    # a proposal waits
    sstore.update(s["id"], {"next_run": T0})
    runner.tick(T0)
    for rep in (("", [("mcp__notes__create_note", {"text": "n"})]), "ok"):
        fake.llm_reply(*rep) if isinstance(rep, tuple) else fake.llm_reply(rep)
    asyncio.run(runner.run_pending(T0))
    r = row()
    assert r["state"] == "waiting_for_you" and r["pending"]["proposals"] == 1 and r["home_conversation"]
    # nothing waiting, alarm clock paused
    pid = client.get(f"/v1/agents/{a['id']}/proposals", headers=HA).json()["results"][0]["id"]
    assert client.post(f"/v1/agents/proposals/{pid}/reject", headers=HA).status_code == 200
    assert row()["state"] == "idle"
    assert client.patch(f"/v1/schedules/{s['id']}", headers=HA, json={"enabled": False}).status_code == 200
    assert row()["state"] == "paused"


def test_pending_approval_of_the_home_conversation_counts(client, env, on):
    a = auto_agent(client, "propose")
    cid = client.post(f"/v1/agents/{a['id']}/home", headers=HA).json()["conversation_id"]
    from assist import approvals
    approvals._rows("INSERT INTO approvals (id, owner, requested_by, verb, arg, requester, channel, nonce, created, "
                    "expires, status, kind, conversation_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("ap1", "alice", "alice", "v", "a", "r", "schedule", "n", time.time(), time.time() + 99,
                     "pending", "mcp", cid))
    r = client.get("/v1/agents/roster", headers=HA).json()["agents"][0]
    assert r["pending"]["approvals"] == 1 and r["state"] == "waiting_for_you"


def test_usage_block_shape(client, env, on):
    a = auto_agent(client, "read", daily_runs=24, monthly_tokens=500000)
    u = client.get("/v1/agents/roster", headers=HA).json()["agents"][0]["usage"]
    assert u == {"runs_today": 0, "cap_runs": 24, "month_tokens": 0, "cap_tokens": 500000, "cap_amount": None,
                 "warn": False, "blocked": False}
    assert a["autonomy"] == "read"


# ── the home channel ────────────────────────────────────────────────────────

def test_home_is_idempotent_pinned_and_the_conversation_the_run_posts_into(client, fake, env, on):
    a = auto_agent(client, "read")
    r1 = client.post(f"/v1/agents/{a['id']}/home", headers=HA).json()
    r2 = client.post(f"/v1/agents/{a['id']}/home", headers=HA).json()
    assert r1 == r2 and r1["pinned"] is True
    conv = history.store().get_conversation(r1["conversation_id"])
    assert conv["meta"]["home"] is True and conv["meta"]["pinned"] is True and conv["meta"]["agent_id"] == a["id"]
    assert conv["pinned"] == 1
    assert agents_svc.store().get(a["id"])["meta"]["home"] == {"conversation_id": r1["conversation_id"], "pinned": True}
    s = new_schedule(client, a["id"])
    run = unattended(s["id"], fake)
    assert run["conversation_id"] == r1["conversation_id"]                 # the next run posts right there
    assert [m for m in messages(a["id"]) if m["role"] == "assistant"]


def test_a_run_pins_the_home_by_itself_when_the_flag_is_on(client, fake, env, on):
    a = auto_agent(client, "read")
    unattended(new_schedule(client, a["id"])["id"], fake)
    conv = history.store().latest_by_key("alice", f"agent:{a['id']}:auto")
    assert conv["pinned"] == 1 and conv["meta"]["home"] is True
    msgs = messages(a["id"])
    assert [(m.get("meta") or {}).get("kind") for m in msgs] == ["scheduled_prompt", "scheduled_result"]   # no status post


def test_home_of_someone_elses_or_unknown_agent_is_404(client, env, on):
    a = new_agent(client, h=HC, name="Carol's")
    assert client.post(f"/v1/agents/{a['id']}/home", headers=HA).status_code == 404
    assert client.post("/v1/agents/nope/home", headers=HA).status_code == 404


def test_space_members_get_their_own_home(client, env, on):
    """One home per member in a work space, never another member's private conversation."""
    from assist.agents import home
    assert home.key_of("ag1") == "agent:ag1:auto"
    assert home.key_of("ag1", "ws1", "alice") == "agent:ag1:auto:alice"
    spec = runner.AgentSpec(id="ag1", name="Reporter")
    base = {"owner": "ws-scope", "space_id": "ws1"}
    ca = runner.ensure_agent_conversation({**base, "run_as": "alice"}, spec)
    cb = runner.ensure_agent_conversation({**base, "run_as": "carol"}, spec)
    assert home.find("ws-scope", "ag1", "ws1", "alice")["id"] == ca
    assert home.find("ws-scope", "ag1", "ws1", "carol")["id"] == cb and ca != cb
    assert home.find("alice", "ag1") is None                                # the personal home is another key
    # pins are the member's own: alice's pin is not carol's
    home.mark(ca, "alice", True)
    st = history.store()
    assert st.get_user_state(ca, "alice")["pinned"] == 1 and st.get_user_state(ca, "carol")["pinned"] == 0
    assert st.get_user_state(cb, "carol")["pinned"] == 0


def test_flags_off_no_pin_no_status_no_extra_meta(client, fake, env):
    a = auto_agent(client, "read")
    unattended(new_schedule(client, a["id"])["id"], fake)
    conv = history.store().latest_by_key("alice", f"agent:{a['id']}:auto")
    assert conv["meta"] == {"agent_id": a["id"]} and not conv["pinned"]
    assert client.get("/v1/agents/roster", headers=HA).status_code == 404


def test_a_public_agent_of_someone_else_is_never_written_to(client, fake, env, on):
    """Opening the home of (or running) an agent the caller does not own must not touch the owner's agent row."""
    a = new_agent(client, name="Shared helper", visibility="everyone")
    before = agents_svc.store().get(a["id"])
    r = client.post(f"/v1/agents/{a['id']}/home", headers=HC)
    assert r.status_code == 200 and r.json()["pinned"] is True
    after = agents_svc.store().get(a["id"])
    assert after["meta"] == before["meta"] and after["updated_at"] == before["updated_at"]
    # carol's own home conversation exists (hers, not alice's)
    assert history.store().get_conversation(r.json()["conversation_id"])["owner"] == "carol"
    # and the owner's own call does remember it
    mine = client.post(f"/v1/agents/{a['id']}/home", headers=HA).json()
    assert agents_svc.store().get(a["id"])["meta"]["home"]["conversation_id"] == mine["conversation_id"] != r.json()["conversation_id"]
