# SPDX-License-Identifier: MPL-2.0
"""Custom agents (SPEC §17): CRUD and scoping, allowlist enforcement, turn
assembly (prefix cache), knowledge.

Fictional users only: `alice` and `bob` are members of the shared account
`family`; `carol` is not.
"""
import asyncio
import json

import httpx
import pytest

from conftest import bearer

from assist import orchestrator
from assist.agents import service as agents

A, B, C = bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_carol")


@pytest.fixture
def fam(fake):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
         "memberships": ["family"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["family"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
        {"user_id": "family", "display_name": "Family", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob", "family"], name="app-bob")
    fake.add_token("sbmcp_carol", "carol", ["carol", "family"], name="app-carol")
    agents.store()._rows("DELETE FROM agents")
    return fake


def mk(client, h=A, **kw):
    body = {"name": "Cook", "instructions": "Answer like a chef.", **kw}
    r = client.post("/v1/agents", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def names(r):
    assert r.status_code == 200, r.text
    return sorted(x["name"] for x in r.json()["results"])


def tool_names(req):
    return [t["function"]["name"] for t in req.get("tools") or []]


# ── CRUD and scoping ────────────────────────────────────────────────────────

def test_create_list_get_patch_delete(client, fam):
    a = mk(client, emoji="🍳", color="#aa5500", model="eri-high", tools=["web_search", "read_url"],
           starters=["What can I cook with eggs?", "  "],
           knowledge=[{"type": "document", "id": "doc-1"}, "/Recipes"])
    assert a["owner"] == "alice" and a["editable"] is True and a["shared"] is False
    assert a["starters"] == ["What can I cook with eggs?"]
    assert a["knowledge"] == [{"type": "document", "id": "doc-1"},
                              {"type": "nextcloud", "path": "/Recipes"}]
    assert names(client.get("/v1/agents", headers=A)) == ["Cook"]
    r = client.patch(f"/v1/agents/{a['id']}", json={"name": "Chef", "tools": None}, headers=A)
    assert r.status_code == 200 and r.json()["name"] == "Chef" and r.json()["tools"] is None
    assert r.json()["model"] == "eri-high"          # untouched by the patch
    assert client.delete(f"/v1/agents/{a['id']}", headers=A).status_code == 200
    assert client.get(f"/v1/agents/{a['id']}", headers=A).status_code == 404


def test_private_agents_are_invisible_to_others(client, fam):
    a = mk(client)
    assert names(client.get("/v1/agents", headers=B)) == []
    for method, body in (("GET", None), ("PATCH", {"name": "x"}), ("DELETE", None)):
        assert client.request(method, f"/v1/agents/{a['id']}", json=body, headers=B).status_code == 404


def test_shared_account_agents_are_editable_by_members_only(client, fam):
    a = mk(client, owner="family", name="Groceries")
    assert names(client.get("/v1/agents", headers=B)) == ["Groceries"]
    r = client.patch(f"/v1/agents/{a['id']}", json={"description": "weekly list"}, headers=B)
    assert r.status_code == 200 and r.json()["shared"] is True
    assert client.get(f"/v1/agents/{a['id']}", headers=C).status_code == 404
    assert client.post("/v1/agents", json={"name": "x", "owner": "family"}, headers=C).status_code == 403
    assert names(client.get("/v1/agents?scope=mine", headers=B)) == []
    assert names(client.get("/v1/agents?scope=shared", headers=B)) == ["Groceries"]


def test_public_agents_are_usable_but_not_editable(client, fam):
    a = mk(client, visibility="everyone", name="Translator")
    got = client.get("/v1/agents", headers=C).json()["results"]
    assert [x["name"] for x in got] == ["Translator"] and got[0]["editable"] is False
    assert client.patch(f"/v1/agents/{a['id']}", json={"name": "x"}, headers=C).status_code == 403
    assert client.delete(f"/v1/agents/{a['id']}", headers=C).status_code == 403


@pytest.mark.parametrize("body,code", [
    ({"name": ""}, "agents.name_required"),
    ({"name": "x", "tools": ["no_such_tool"]}, "agents.tool_unknown"),
    ({"name": "x", "tools": ["bad name!"]}, "agents.tools_invalid"),
    ({"name": "x", "model": "some-other-model"}, "agents.model_invalid"),
    ({"name": "x", "color": "red"}, "agents.color_invalid"),
    ({"name": "x", "visibility": "world"}, "agents.visibility_invalid"),
    ({"name": "x", "knowledge": [{"type": "document"}]}, "agents.knowledge_invalid"),
])
def test_validation(client, fam, body, code):
    r = client.post("/v1/agents", json=body, headers=A)
    assert r.status_code == 422 and r.json()["error"]["code"] == code


def test_tools_cap_200_accepted_201_refused(client, fam, monkeypatch):
    monkeypatch.delenv("AGENT_MAX_TOOLS", raising=False)
    assert agents.MAX_TOOLS == 200
    ok = client.post("/v1/agents", json={"name": "big", "tools": [f"srv__t{i}_*" for i in range(200)]}, headers=A)
    assert ok.status_code == 201 or ok.status_code == 200, ok.text
    bad = client.post("/v1/agents", json={"name": "big2", "tools": [f"srv__t{i}_*" for i in range(201)]}, headers=A)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "agents.tools_invalid"
    assert "200" in bad.json()["error"]["message"]
    monkeypatch.setenv("AGENT_MAX_TOOLS", "5")
    assert agents.max_tools() == 5
    r = client.post("/v1/agents", json={"name": "s", "tools": [f"a{i}_*" for i in range(6)]}, headers=A)
    assert r.status_code == 422 and r.json()["error"]["code"] == "agents.tools_invalid"


def test_patterns_may_name_future_tools(client, fam):
    a = mk(client, tools=["mcp_media_*", "device:set_timer", "web_*"])
    assert a["tools"] == ["mcp_media_*", "device:set_timer", "web_*"]


def test_tools_catalogue_and_models(client, fam):
    d = client.get("/v1/agents/tools", headers=A).json()
    got = [t["name"] for t in d["tools"]]
    assert got[:3] == ["ask_brain", "remember", "journal_note"] and got[-1] == "device:*"
    assert "leave_message" not in got                          # channel-only tool
    # B7: the composer's models: the default first (fast), hidden aliases left out
    from assist.config import settings
    assert d["models"][0]["id"] == settings().model_default and d["models"][0]["kind"] == "fast"
    assert settings().model_deep not in [m["id"] for m in d["models"]]


def test_owner_only_tools_are_not_offered_to_other_profiles(client, fam, monkeypatch):
    from assist.tools import REGISTRY, ServerTool

    async def h(ctx, args):
        return "ok"
    monkeypatch.setitem(REGISTRY, "zz_owner_tool", ServerTool("zz_owner_tool", "Owner thing.", {
        "type": "object", "properties": {}}, h, owner_only=True))
    monkeypatch.setenv("MAIL_OWNERS", "alice")
    assert "zz_owner_tool" in [t["name"] for t in client.get("/v1/agents/tools", headers=A).json()["tools"]]
    assert "zz_owner_tool" not in [t["name"] for t in client.get("/v1/agents/tools", headers=B).json()["tools"]]
    r = client.post("/v1/agents", json={"name": "x", "tools": ["zz_owner_tool"]}, headers=B)
    assert r.status_code == 422 and r.json()["error"]["code"] == "agents.tool_unknown"


# ── turns ───────────────────────────────────────────────────────────────────

def new_chat(client, h=A, **kw):
    r = client.post("/v1/history/conversations", json=kw, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_conversation_binding_create_patch_and_unknown(client, fam):
    a = mk(client)
    c = new_chat(client, agent_id=a["id"])
    assert c["agent_id"] == a["id"]
    r = client.patch(f"/v1/history/conversations/{c['id']}", json={"agent_id": None}, headers=A)
    assert r.json()["agent_id"] is None
    assert client.post("/v1/history/conversations", json={"agent_id": "nope"},
                       headers=A).status_code == 404
    # bob cannot bind alice's private agent
    assert client.post("/v1/history/conversations", json={"agent_id": a["id"]},
                       headers=B).status_code == 404


def test_turn_offers_the_same_tool_block_and_puts_instructions_in_user_message(client, fam):
    """The prefix-cache decision (SPEC §17.3): tool block and system prompt are
    byte-identical with and without the agent."""
    a = mk(client, tools=["web_search"], model="eri-high", instructions="Speak like a chef.")
    fam.llm_reply("plain")
    client.post("/v1/assist", json={"text": "hello"}, headers=A)
    plain = fam.llm_requests[-1]
    c = new_chat(client, agent_id=a["id"])
    fam.llm_reply("chef")
    r = client.post("/v1/assist", json={"text": "hello", "conversation_id": c["id"]}, headers=A)
    assert r.status_code == 200, r.text
    agent_req = fam.llm_requests[-1]
    assert json.dumps(agent_req["tools"]) == json.dumps(plain["tools"])
    assert agent_req["messages"][0] == plain["messages"][0]
    user = agent_req["messages"][-1]["content"]
    assert "Speak like a chef." in user and "web_search" in next(x for x in user.splitlines() if x.startswith("[Tools enabled for this agent"))
    assert "chef" not in agent_req["messages"][0]["content"]
    assert agent_req["model"] == "eri-high"
    assert r.json()["timings"]["agent"] == a["id"]


def test_a_follow_up_in_an_agent_chat_is_read_as_a_continuation(client, fam):
    """ERI Chef, 2026-10-14: «voglio mangiare in fretta» right after the
    instructions was taken as a new request. From the second turn on, the
    agent block says the message continues the conversation; never on the
    first turn, never for plain ERI."""
    a = mk(client, tools=["web_search"], instructions="Speak like a chef.")
    c = new_chat(client, agent_id=a["id"])
    fam.llm_reply("T-bone: 50 °C at the core.")
    client.post("/v1/assist", json={"text": "core temperature of a T-bone?", "conversation_id": c["id"]},
                headers=A)
    first = fam.llm_requests[-1]["messages"][-1]["content"]
    assert agents.CONTINUES not in first
    fam.llm_reply("Then turn the oven up.")
    client.post("/v1/assist", json={"text": "I'm in a hurry", "conversation_id": c["id"]}, headers=A)
    req = fam.llm_requests[-1]
    user = req["messages"][-1]["content"]
    assert agents.CONTINUES in user
    # the earlier turn is in the history the model reads, before the new message
    assert any("T-bone" in str(m.get("content")) for m in req["messages"][1:-1])
    assert user.index("Speak like a chef.") < user.index(agents.CONTINUES) < user.index("I'm in a hurry")
    fam.llm_reply("plain")
    client.post("/v1/assist", json={"text": "hello"}, headers=A)
    client.post("/v1/assist", json={"text": "again"}, headers=A)
    assert agents.CONTINUES not in fam.llm_requests[-1]["messages"][-1]["content"]


def test_turn_block_continuation_line():
    ag = agents.AgentTurn("ag", "Chef", "Cook.", None, ["web_search"], [])
    assert agents.CONTINUES not in agents.turn_block(ag, ["web_search"])
    block = agents.turn_block(ag, ["web_search"], continues=True)
    assert block.endswith(agents.CONTINUES) and "Cook." in block


def test_tool_outside_the_allowlist_is_refused_not_executed(client, fam):
    a = mk(client, tools=["web_search"])
    c = new_chat(client, agent_id=a["id"])
    fam.llm_reply("", [("remember", {"fact": "alice likes tea"})])
    fam.llm_reply("I can't.")
    r = client.post("/v1/assist", json={"text": "remember I like tea", "conversation_id": c["id"]},
                    headers=A)
    assert r.status_code == 200, r.text
    assert not [x for x in fam.calls if x.url.host == "mem0" and x.url.path.startswith("/v1/memories")
                and x.method == "POST" and not x.url.path.endswith("/search/")]
    tool_out = [m["content"] for m in fam.llm_requests[-1]["messages"] if m["role"] == "tool"]
    assert tool_out and all("tool not available in this conversation" in t for t in tool_out)


def test_agent_without_tools_and_no_brain_prefetch(client, fam):
    a = mk(client, tools=[])
    c = new_chat(client, agent_id=a["id"])
    fam.llm_reply("ok")
    client.post("/v1/assist", json={"text": "dove sono i miei documenti?", "conversation_id": c["id"]},
                headers=A)
    assert "This agent has no tools" in fam.llm_requests[-1]["messages"][-1]["content"]
    # only the persona lookup of the (unchanged) system prompt reaches mem0
    assert not [x for x in fam.calls if x.url.path in ("/v1/memories/search/", "/v1/ask")
                and b"l3-persona" not in x.content]


def test_device_tool_outside_allowlist_is_refused(client, fam):
    a = mk(client, tools=["web_search"])
    b = mk(client, name="Timer", tools=["device:set_timer"])
    timer = {"name": "set_timer", "description": "Timer", "parameters": {"type": "object", "properties": {}}}
    for agent, expect_action in ((a, False), (b, True)):
        c = new_chat(client, agent_id=agent["id"])
        fam.llm_reply("", [("set_timer", {"seconds": 60})])
        fam.llm_reply("done")
        r = client.post("/v1/assist", json={"text": "timer di 1 minuto", "conversation_id": c["id"],
                                            "device_tools": [timer]}, headers=A).json()
        assert bool(r["device_actions"]) is expect_action


def test_agent_cannot_exceed_the_channel_role(fam, client):
    """An agent allowing a tool the role does not offer still gets a refusal."""
    from assist.auth import Principal
    a = mk(client, tools=["remember", "web_search"])
    p = Principal("alice", ("alice", "family"), "app-alice", "alice")
    sess = orchestrator.get_session(p, None)
    fam.llm_reply("", [("remember", {"fact": "x"})])
    fam.llm_reply("no")
    asyncio.run(orchestrator.start_turn(p, sess, "ricorda x", allowed_tools=["web_search"],
                                        agent_id=a["id"]))
    tool_out = [m["content"] for m in fam.llm_requests[-1]["messages"] if m["role"] == "tool"]
    assert tool_out and "tool not available in this conversation" in tool_out[0]


def test_turn_override_and_none(client, fam):
    a = mk(client, instructions="Speak like a chef.")
    c = new_chat(client, agent_id=a["id"])
    fam.llm_reply("x")
    client.post("/v1/assist", json={"text": "hi", "conversation_id": c["id"], "agent_id": "none"},
                headers=A)
    assert "chef" not in fam.llm_requests[-1]["messages"][-1]["content"]
    # a turn naming an agent on a NEW conversation binds it
    fam.llm_reply("y")
    r = client.post("/v1/assist", json={"text": "hi", "agent_id": a["id"]}, headers=A).json()
    conv = client.get(f"/v1/history/conversations/{r['conversation_id']}", headers=A).json()
    assert conv["conversation"]["agent_id"] == a["id"]
    assert client.post("/v1/assist", json={"text": "hi", "agent_id": "nope"},
                       headers=A).status_code == 404


def test_deleted_agent_conversation_continues_as_plain_eri(client, fam):
    a = mk(client, instructions="Speak like a chef.")
    c = new_chat(client, agent_id=a["id"])
    client.delete(f"/v1/agents/{a['id']}", headers=A)
    fam.llm_reply("ok")
    r = client.post("/v1/assist", json={"text": "hi", "conversation_id": c["id"]}, headers=A)
    assert r.status_code == 200 and "chef" not in fam.llm_requests[-1]["messages"][-1]["content"]


def test_a_new_chat_never_inherits_the_last_used_agent(client, fam):
    """«Nuova chat» starts with plain ERI: the server keeps no per-user
    "current agent" (only `last_used_at` for the gallery). Reopening the
    agent's conversation keeps its agent."""
    a = mk(client, instructions="Speak like a chef.")
    c = new_chat(client, agent_id=a["id"])
    client.post(f"/v1/agents/{a['id']}/used", headers=A)
    fam.llm_reply("chef")
    client.post("/v1/assist", json={"text": "hi", "conversation_id": c["id"]}, headers=A)
    assert "chef" in fam.llm_requests[-1]["messages"][-1]["content"]
    plain = new_chat(client)
    assert plain["agent_id"] is None
    fam.llm_reply("plain")
    r = client.post("/v1/assist", json={"text": "hi", "conversation_id": plain["id"]}, headers=A)
    assert r.status_code == 200 and "chef" not in fam.llm_requests[-1]["messages"][-1]["content"]
    assert "agent" not in r.json()["timings"]
    # back to the agent's chat: still the agent
    fam.llm_reply("chef again")
    client.post("/v1/assist", json={"text": "hi", "conversation_id": c["id"]}, headers=A)
    assert "chef" in fam.llm_requests[-1]["messages"][-1]["content"]


def test_knowledge_excerpts_are_filtered_to_the_agent_documents(client, fam):
    def search(req):
        return httpx.Response(200, json={"results": [
            {"text": "Pasta needs salt.", "title": "Recipes/pasta.md", "source": "nextcloud",
             "doc_id": "/files/alice/Recipes/pasta.md"},
            {"text": "Tax return deadline.", "title": "taxes.pdf", "source": "paperless",
             "doc_id": "pl-7"},
            {"text": "Bread rises.", "title": "bread", "source": "paperless", "doc_id": "pl-9"}]})
    fam.routes["POST rag/v1/search"] = search
    a = mk(client, knowledge=["/Recipes", {"type": "document", "id": "pl-9"}])
    c = new_chat(client, agent_id=a["id"])
    fam.llm_reply("ok")
    client.post("/v1/assist", json={"text": "how do I cook pasta", "conversation_id": c["id"]},
                headers=A)
    user = fam.llm_requests[-1]["messages"][-1]["content"]
    assert "Pasta needs salt." in user and "Bread rises." in user and "Tax return" not in user


def test_allows_matching():
    t = agents.AgentTurn("x", "X", tools=["web_*", "device:set_timer"])
    assert t.allows("web_search") and not t.allows("remember")
    assert t.allows("set_timer", device=True) and not t.allows("set_timer")
    assert agents.AgentTurn("x", "X", tools=None).allows("anything")


def test_agent_only_builtin_tools_are_offered(client, fam):
    """Built-ins outside CANONICAL named by the agent (ERI Health's therapy
    tools) reach the model; plain ERI still does not get them."""
    from assist.tools import CANONICAL, REGISTRY
    from assist.tools import terapia  # noqa: F401 - registers terapia_*
    extra = ["terapia_pianifica", "aderenza_terapia", "terapia_annulla"]
    assert all(n in REGISTRY and n not in CANONICAL for n in extra)
    a = mk(client, tools=["ask_brain", *extra])
    fam.llm_reply("plain")
    client.post("/v1/assist", json={"text": "hello"}, headers=A)
    plain = tool_names(fam.llm_requests[-1])
    assert not set(extra) & set(plain)
    c = new_chat(client, agent_id=a["id"])
    fam.llm_reply("ok")
    r = client.post("/v1/assist", json={"text": "hello", "conversation_id": c["id"]}, headers=A)
    assert r.status_code == 200, r.text
    offered = tool_names(fam.llm_requests[-1])
    assert set(extra) <= set(offered)
    assert offered[:len(plain)] != [] and offered.index("terapia_pianifica") > offered.index("ask_brain")
