# SPDX-License-Identifier: AGPL-3.0-only
"""`AGENT_TOOLS_MODE` (SPEC §692): `legacy` declares the role's whole block to an agent's turn (SPEC §17.3,
byte for byte as before), `scoped` declares only the agent's list, ALWAYS and the general set; the allowlist is
enforced at execution in both.

Fictional users only: `alice` and `bob` are members of the shared account `family`.
"""
import json

import pytest

from conftest import bearer

from assist.agents import service as agents

A = bearer("sbmcp_alice")


@pytest.fixture(autouse=True)
def _no_baseline(monkeypatch):
    # SPEC §868 adds baseline tools to every agent; these tests are about the agent's OWN list
    monkeypatch.setenv("AGENT_BASELINE_TOOLS", "off")


@pytest.fixture
def fam(fake):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
         "memberships": ["family"]},
        {"user_id": "family", "display_name": "Family", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    agents.store()._rows("DELETE FROM agents")
    return fake


def mk(client, **kw):
    body = {"name": "Cook", "instructions": "Answer like a chef.", **kw}
    r = client.post("/v1/agents", json=body, headers=A)
    assert r.status_code == 201, r.text
    return r.json()


def names(req):
    return [t["function"]["name"] for t in req.get("tools") or []]


def chat(client, a):
    r = client.post("/v1/history/conversations", json={"agent_id": a["id"]}, headers=A)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def say(client, fam, cid, text="hello"):
    fam.llm_reply("ok")
    r = client.post("/v1/assist", json={"text": text, "conversation_id": cid}, headers=A)
    assert r.status_code == 200, r.text
    return fam.llm_requests[-1]


def plain(client, fam):
    fam.llm_reply("plain")
    client.post("/v1/assist", json={"text": "hello"}, headers=A)
    return fam.llm_requests[-1]


# ── the flag ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value,want", [(None, "legacy"), ("", "legacy"), ("legacy", "legacy"),
                                        ("scoped", "scoped"), (" Scoped ", "scoped"), ("on", "legacy"),
                                        ("1", "legacy"), ("garbage", "legacy")])
def test_the_flag_defaults_to_legacy_and_fails_safe(monkeypatch, value, want):
    if value is None:
        monkeypatch.delenv("AGENT_TOOLS_MODE", raising=False)
    else:
        monkeypatch.setenv("AGENT_TOOLS_MODE", value)
    assert agents.agent_tools_mode() == want


def test_general_set_default_and_override(monkeypatch):
    monkeypatch.delenv("AGENT_GENERAL_TOOLS", raising=False)
    assert agents.general_tools() == frozenset({"web_search", "cerca_wiki", "leggi_wiki"})
    monkeypatch.setenv("AGENT_GENERAL_TOOLS", "")
    assert agents.general_tools() == frozenset()
    # nothing that talks to the person (blocked for a consult) or consults can be made general
    monkeypatch.setenv("AGENT_GENERAL_TOOLS", "weather, artifact, consult_agent, ask_user, bad name!, remember, home_control")
    assert agents.general_tools() == frozenset({"weather"})


def test_allows_is_unchanged_in_legacy_and_adds_only_the_general_set_in_scoped(monkeypatch):
    ag = agents.AgentTurn("ag", "Chef", "", None, ["ask_brain"], [])
    monkeypatch.delenv("AGENT_GENERAL_TOOLS", raising=False)
    monkeypatch.setenv("AGENT_TOOLS_MODE", "legacy")
    assert not ag.scoped()
    assert [n for n in ("web_search", "python", "remember", "ask_brain") if ag.allows(n)] == ["python", "ask_brain"]
    monkeypatch.setenv("AGENT_TOOLS_MODE", "scoped")
    assert ag.scoped()
    assert [n for n in ("web_search", "python", "remember", "ask_brain", "cerca_wiki", "read_url") if ag.allows(n)] \
        == ["web_search", "python", "ask_brain", "cerca_wiki"]
    # a phone action of that name is not the server tool
    assert not ag.allows("web_search", device=True)
    # an agent without a list has every tool of the role either way
    anyone = agents.AgentTurn("ag", "Any", "", None, None, [])
    assert not anyone.scoped() and anyone.allows("remember")


# ── legacy: byte for byte as before ─────────────────────────────────────────

@pytest.mark.parametrize("mode", [None, "legacy"])
def test_legacy_declares_the_roles_whole_block(client, fam, monkeypatch, mode):
    if mode is None:
        monkeypatch.delenv("AGENT_TOOLS_MODE", raising=False)
    else:
        monkeypatch.setenv("AGENT_TOOLS_MODE", mode)
    a = mk(client, tools=["web_search"])
    base = plain(client, fam)
    req = say(client, fam, chat(client, a))
    assert json.dumps(req["tools"]) == json.dumps(base["tools"])
    assert req["messages"][0] == base["messages"][0]
    assert "remember" in names(req) and len(names(req)) > 10
    assert "web_search" in next(x for x in req["messages"][-1]["content"].splitlines() if x.startswith("[Tools enabled for this agent"))


def test_legacy_is_the_default_without_the_variable(client, fam, monkeypatch):
    monkeypatch.delenv("AGENT_TOOLS_MODE", raising=False)
    a = mk(client, tools=["web_search"])
    default = say(client, fam, chat(client, a))
    monkeypatch.setenv("AGENT_TOOLS_MODE", "legacy")
    explicit = say(client, fam, chat(client, a))
    assert json.dumps(default["tools"]) == json.dumps(explicit["tools"])
    assert default["messages"][0] == explicit["messages"][0]


# ── scoped: only list + ALWAYS + general ────────────────────────────────────

def test_scoped_declares_only_the_list_always_and_general(client, fam, monkeypatch):
    monkeypatch.setenv("AGENT_TOOLS_MODE", "scoped")
    monkeypatch.delenv("AGENT_GENERAL_TOOLS", raising=False)
    a = mk(client, tools=["ask_brain"])
    base = plain(client, fam)
    req = say(client, fam, chat(client, a))
    got = names(req)
    allowed = {"ask_brain"} | agents.ALWAYS | agents.general_tools()
    assert got and set(got) <= allowed
    assert "ask_brain" in got and "web_search" in got and "read_url" not in got and "remember" not in got
    assert len(got) < len(names(base)) // 2
    # the role's order is kept: the scoped list is a subsequence of the plain one
    plain_pos = [names(base).index(n) for n in got if n in names(base)]
    assert plain_pos == sorted(plain_pos)
    assert req["model"] == base["model"]


def test_scoped_bytes_are_stable_for_one_agent_and_differ_between_agents(client, fam, monkeypatch):
    monkeypatch.setenv("AGENT_TOOLS_MODE", "scoped")
    a = mk(client, tools=["ask_brain", "remember"])
    b = mk(client, name="Other", tools=["weather"])
    first = say(client, fam, chat(client, a), "one")
    again = say(client, fam, chat(client, a), "two")          # another conversation, same agent
    other = say(client, fam, chat(client, b))
    assert json.dumps(first["tools"]) == json.dumps(again["tools"])
    assert first["messages"][0] == again["messages"][0]
    assert json.dumps(first["tools"]) != json.dumps(other["tools"])
    # no timestamp or id in the declared schemas
    for t in first["tools"]:
        assert set(t) == {"type", "function"} and set(t["function"]) <= {"name", "description", "parameters"}


def test_scoped_without_a_list_keeps_the_whole_block(client, fam, monkeypatch):
    monkeypatch.setenv("AGENT_TOOLS_MODE", "scoped")
    a = mk(client)                                            # tools null: every tool of the role
    base = plain(client, fam)
    req = say(client, fam, chat(client, a))
    assert json.dumps(req["tools"]) == json.dumps(base["tools"])


def test_scoped_agent_without_tools_still_has_always_and_general(client, fam, monkeypatch):
    monkeypatch.setenv("AGENT_TOOLS_MODE", "scoped")
    a = mk(client, tools=[])
    got = names(say(client, fam, chat(client, a)))
    assert set(got) <= agents.ALWAYS | agents.general_tools() and got


def test_scoped_general_set_can_be_emptied_without_a_deploy_of_code(client, fam, monkeypatch):
    monkeypatch.setenv("AGENT_TOOLS_MODE", "scoped")
    monkeypatch.setenv("AGENT_GENERAL_TOOLS", "")
    a = mk(client, tools=["ask_brain"])
    got = names(say(client, fam, chat(client, a)))
    assert not set(got) & {"cerca_wiki", "leggi_wiki", "web_search"} and set(got) <= {"ask_brain"} | agents.ALWAYS


# ── enforcement at execution stays, in both modes ───────────────────────────

@pytest.mark.parametrize("mode", ["legacy", "scoped"])
def test_a_tool_outside_the_list_is_refused_in_both_modes(client, fam, monkeypatch, mode):
    monkeypatch.setenv("AGENT_TOOLS_MODE", mode)
    a = mk(client, tools=["ask_brain"])
    cid = chat(client, a)
    fam.llm_reply("", [("remember", {"fact": "alice likes tea"})])
    fam.llm_reply("I can't.")
    r = client.post("/v1/assist", json={"text": "remember I like tea", "conversation_id": cid}, headers=A)
    assert r.status_code == 200, r.text
    out = [m["content"] for m in fam.llm_requests[-1]["messages"] if m["role"] == "tool"]
    assert out and all("tool not available in this conversation" in t for t in out)


def test_the_general_tool_runs_in_scoped_and_is_refused_in_legacy(client, fam, monkeypatch):
    results = {}
    for mode in ("legacy", "scoped"):
        monkeypatch.setenv("AGENT_TOOLS_MODE", mode)
        a = mk(client, name=f"A-{mode}", tools=["ask_brain"])
        cid = chat(client, a)
        fam.llm_reply("", [("web_search", {"query": "boiling point of water"})])
        fam.llm_reply("done")
        client.post("/v1/assist", json={"text": "search it", "conversation_id": cid}, headers=A)
        results[mode] = [m["content"] for m in fam.llm_requests[-1]["messages"] if m["role"] == "tool"]
    assert all("tool not available" in t for t in results["legacy"])
    assert results["scoped"] and not any("tool not available" in t for t in results["scoped"])


def test_scoped_drops_the_phones_actions_the_agent_does_not_list(client, fam, monkeypatch):
    opn = {"name": "open_app", "description": "Open", "parameters": {"type": "object", "properties": {}}}
    flash = {"name": "flashlight", "description": "Torch", "parameters": {"type": "object", "properties": {}}}
    a = mk(client, tools=["device:flashlight"])
    cid = chat(client, a)
    for mode, want in (("legacy", {"open_app", "flashlight"}), ("scoped", {"flashlight"})):
        monkeypatch.setenv("AGENT_TOOLS_MODE", mode)
        fam.llm_reply("ok")
        client.post("/v1/assist", json={"text": "hi", "conversation_id": cid, "device_tools": [opn, flash]},
                    headers=A)
        got = set(names(fam.llm_requests[-1]))
        assert want <= got
        assert ("open_app" in got) is (mode == "legacy")


def test_scoped_consult_sub_turn_has_its_own_small_block(client, fam, monkeypatch):
    """A consulted agent talks to ERI: what is blocked for a consult (cards, panel, timers…) is not even declared."""
    monkeypatch.setenv("AGENT_TOOLS_MODE", "scoped")
    mk(client, name="Finance", description="Personal finances.", tools=["ask_brain"])
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "question": "balance?", "relay": False})])
    fam.llm_reply("1234 EUR.")                                # the agent's answer
    fam.llm_reply("Finance says 1234 EUR.")                   # ERI
    r = client.post("/v1/assist", json={"text": "quanto ho?"}, headers=A)
    assert r.status_code == 200, r.text
    main1, sub, _main2 = fam.llm_requests[-3:]
    got = names(sub)
    assert set(got) <= {"ask_brain", "ask_caller"} | agents.general_tools() | (agents.ALWAYS - agents.CONSULT_BLOCKED)
    assert "ask_user" not in got and "artifact" not in got and "consult_agent" not in got
    assert "consult_agent" in names(main1) and len(names(main1)) > len(got)
