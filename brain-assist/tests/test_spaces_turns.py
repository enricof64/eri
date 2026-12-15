# SPDX-License-Identifier: MPL-2.0
"""Work spaces in a turn (SPEC §53, design spaces-and-work §3.5–§3.6, Phase 1 PR 6).

* golden: the PERSONAL prompts and tool blocks are byte-identical to main's
  (`golden_personal_prompts.json`, produced on main from `spaces_golden.py`),
  with the flag off AND on;
* canary leak tests both ways: nothing of the person's life reaches a work
  turn (prefetch, memory calls, prompt), nothing of the space reaches a
  personal one;
* the space profile at execution, the work prompt, skills by scope, the
  conversation and the end-of-conversation memory owned by the space,
  the broker claims, the refusals (non-member, flag off, project-scoped,
  service credential).
Fictional people only (alice, bob)."""
import asyncio
import json
import os
from pathlib import Path

import httpx
import pytest

import spaces_golden as g
from assist import memory_end, prompt, skills, spaces
from assist.auth import Principal
from assist.history import service as history
from assist.mcp_client import broker

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"
P_CANARY, W_CANARY = "CANARY-alice-personal-fact", "CANARY-work-fact"
H_ALICE = {"Authorization": "Bearer sbmcp_alice"}
H_ALICE_WS = {**H_ALICE, "X-Brain-Space": WS}


def _ctx(user):
    if user != "alice":
        return httpx.Response(404, json={"detail": "space not found"})
    return httpx.Response(200, json={
        "personal": False, "role": "owner", "project_scope": "all", "projects": [],
        "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                  "instructions": "Rispondi in modo formale.", "status": "active"},
        "readable": [SC, AG], "writable": [SC, AG]})


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    g.setup_world(fake, monkeypatch, tmp_path)
    spaces.reset_cache()
    seen = {"ctx": [], "mem": []}

    def ctx(req):
        seen["ctx"].append(req.url.params.get("as_user"))
        return _ctx(req.url.params.get("as_user"))

    def search(req):
        body = json.loads(req.content)
        seen["mem"].append(body.get("user_id"))
        text = {"alice": P_CANARY, SC: W_CANARY}.get(body.get("user_id"))
        return httpx.Response(200, json={"results": [
            {"id": "m1", "memory": text, "user_id": body.get("user_id"), "score": 0.9}] if text else []})

    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = ctx
    fake.routes["POST mem0/v1/memories/search/"] = search
    return seen


@pytest.fixture
def flag(monkeypatch):
    monkeypatch.setenv("SPACES_ENABLED", "1")


# ── golden: Personal is byte-identical to main ────────────────────────────────

@pytest.mark.parametrize("on", [False, True])
def test_personal_prompts_byte_identical_to_main(client, fake, monkeypatch, tmp_path, on):
    g.setup_world(fake, monkeypatch, tmp_path)
    spaces.reset_cache()
    if on:
        monkeypatch.setenv("SPACES_ENABLED", "1")
    path = Path(__file__).with_name("golden_personal_prompts.json")
    snap = g.snapshot(client, fake)
    if os.getenv("REGEN_GOLDEN") == "1" and not on:
        # an intended change of the personal prompt (e.g. SPEC §114): rewrite the golden
        path.write_text(json.dumps(snap, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    assert snap == json.loads(path.read_text())


# ── a work turn ───────────────────────────────────────────────────────────────

def _turn(client, fake, h, text="cosa sai?", tool_calls=None):
    if tool_calls:
        fake.llm_reply("", tool_calls=tool_calls)
    fake.llm_reply("ok")
    r = client.post("/v1/assist", headers=h, json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def _sent_to_llm(fake):
    return json.dumps(fake.llm_requests, ensure_ascii=False)


def test_work_turn_never_reaches_personal_data(client, fake, world, flag):
    _turn(client, fake, H_ALICE_WS, tool_calls=[("ask_brain", {"question": "canary?"})])
    blob = _sent_to_llm(fake)
    assert P_CANARY not in blob
    assert set(world["mem"]) <= {SC, AG}, world["mem"]
    for r in fake.calls:            # no call to the data services for the person
        if r.url.host in ("mem0", "rag") and "internal/spaces" not in r.url.path:
            assert "alice" not in (r.content or b"").decode(errors="ignore"), r.url
            assert r.url.params.get("user_id") in (None, SC, AG), r.url
    system = fake.llm_requests[0]["messages"][0]["content"]
    assert "work space «Lavoro»" in system and "user_id w-7k2m9q4z" in system
    assert "Rispondi in modo formale." not in system          # instructions: user message only
    user = fake.llm_requests[0]["messages"][-1]["content"]
    user = user if isinstance(user, str) else json.dumps(user, ensure_ascii=False)
    assert "Rispondi in modo formale." in user and "[Work space: Lavoro]" in user


def test_personal_turn_never_reaches_work_data(client, fake, world, flag):
    _turn(client, fake, H_ALICE, tool_calls=[("ask_brain", {"question": "canary?"})])
    assert W_CANARY not in _sent_to_llm(fake)
    assert SC not in world["mem"] and AG not in world["mem"]
    assert world["ctx"] == []                       # no space asked: eri-brain-api not even consulted


def test_space_profile_at_execution(client, fake, world, flag):
    before = len(fake.calls)
    _turn(client, fake, H_ALICE_WS, tool_calls=[("home_state", {}), ("mail_search", {"query": "x"}),
                                                ("location", {}), ("contact_info", {"name": "x"}),
                                                ("task_list", {}), ("calendar_list", {})])
    tool_msgs = [m for m in fake.llm_requests[-1]["messages"] if m.get("role") == "tool"]
    assert tool_msgs and all("not available" in m["content"] for m in tool_msgs)
    hosts = {r.url.host for r in fake.calls[before:]}
    assert not hosts & {"ha", "homeassistant", "dawarich", "monica", "caldav"}


def test_tool_block_is_the_same_in_both_spaces(client, fake, world, flag):
    """Prompt cache (§3.6): the built-in block offered does not change with the
    space (for a person without owner-only tools); a work space only APPENDS
    the ticket tools after it (SPEC §59, design work-phase2 §13 decision 9)."""
    fake.add_token("sbmcp_bob_ws", "bob", ["bob"], name="app-bob")
    _turn(client, fake, {"Authorization": "Bearer sbmcp_bob"})
    personal = json.dumps(fake.llm_requests[-1]["tools"], sort_keys=True)
    spaces.reset_cache()
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda req: _ctx("alice")
    _turn(client, fake, {"Authorization": "Bearer sbmcp_bob", "X-Brain-Space": WS})
    work_tools = fake.llm_requests[-1]["tools"]
    names = [t["function"]["name"] for t in work_tools]
    n = len(json.loads(personal))
    assert json.dumps(work_tools[:n], sort_keys=True) == personal          # the same prefix
    assert names[n:] == ["ticket_list", "ticket_get", "ticket_create", "ticket_update",
                         "ticket_comment"]


def test_skills_by_scope(client, fake, world, flag):
    skills.set_default("adhd-focus", "test", default_on=True)       # opt-in since §831: this install made it the default
    mine = {s.skill.name: s.skill.id for s in skills.entries("alice")}
    skills.set_state("alice", mine["Note di lavoro"], scope="work")
    skills.set_state("alice", mine["Riunioni brevi"], scope="personal")
    _turn(client, fake, H_ALICE_WS)
    work = fake.llm_requests[-1]["messages"][0]["content"]
    _turn(client, fake, H_ALICE)
    personal = fake.llm_requests[-1]["messages"][0]["content"]
    assert "Note di lavoro" in work and "Riunioni brevi" not in work
    assert "Riunioni brevi" in personal and "Note di lavoro" not in personal
    adhd = next(s for s in skills.builtins() if s.id == "adhd-focus").name
    assert adhd in work and adhd in personal           # built-ins: everywhere


def test_skill_scope_api_and_default(client, fake, world):
    r = client.get("/v1/skills", headers=H_ALICE).json()
    assert r["default_scope"] == "personal" and set(r["scopes"]) == {"personal", "work", "everywhere"}
    own = {s["name"]: s for s in r["skills"]}
    assert own["Riunioni brevi"]["scope"] == "personal"
    assert next(s for s in r["skills"] if s["origin"] == "builtin")["scope"] == "everywhere"
    sid = own["Note di lavoro"]["id"]
    assert client.put(f"/v1/skills/{sid}/state", headers=H_ALICE,
                      json={"scope": "nowhere"}).status_code == 422
    v = client.put(f"/v1/skills/{sid}/state", headers=H_ALICE, json={"scope": "work"}).json()
    assert v["scope"] == "work" and v["custom_scope"] is True
    assert client.put("/v1/skills/settings", headers=H_ALICE,
                      json={"default_scope": "everywhere"}).json()["default_scope"] == "everywhere"
    new = client.post("/v1/skills", headers=H_ALICE,
                      json={"name": "Nuova", "body": "x", "mode": "on_request"}).json()
    assert new["scope"] == "everywhere"
    # bob's choices are his own
    assert client.get("/v1/skills", headers={"Authorization": "Bearer sbmcp_bob"}).json()[
        "default_scope"] == "personal"


def test_conversation_and_memory_belong_to_the_space(client, fake, world, flag):
    _turn(client, fake, H_ALICE_WS)
    convs = history.store().execute("SELECT id, owner FROM conversations")
    assert [dict(c)["owner"] for c in convs] == [SC]
    mine = client.get("/v1/history/conversations", headers=H_ALICE).json()
    assert not [c for c in mine["results"] if c.get("owner") == SC]
    in_ws = client.get("/v1/history/conversations", headers=H_ALICE_WS).json()
    rows = in_ws["results"]
    assert rows and all(c.get("owner") == SC for c in rows)
    # SPEC §54.4: a chat started by a turn is its author's (private): its
    # facts never become the space's memory
    assert memory_end._exec("SELECT user_id FROM memory_episodes") == []
    # a project chat (shared with the project) feeds the SPACE's memory
    folder = history.store().create_project(SC, "Acme", space_id=WS, brain_project_id="pr_1")
    conv = history.store().create_conversation(SC, "app", project_id=folder["id"], space_id=WS,
                                               author="alice", visibility="project")
    fake.llm_reply("ok")
    r = client.post("/v1/assist", headers=H_ALICE_WS, json={"text": "nel progetto",
                                                            "conversation_id": conv["id"]})
    assert r.status_code == 200, r.text
    eps = memory_end._exec("SELECT user_id FROM memory_episodes")
    assert eps and all(e["user_id"] == SC for e in eps)


def test_refusals(client, fake, world, flag, monkeypatch):
    bob = {"Authorization": "Bearer sbmcp_bob", "X-Brain-Space": WS}
    r = client.post("/v1/assist", headers=bob, json={"text": "x"})
    assert r.status_code == 404 and "space.not_found" in r.text
    r = client.post("/v1/assist", headers={**H_ALICE, "X-Brain-Space": "personal:bob"}, json={"text": "x"})
    assert r.status_code == 404
    fake.add_token("sbmcp_svc", "all", ["all"], name="svc")
    r = client.post("/v1/assist", headers={"Authorization": "Bearer sbmcp_svc", "X-Brain-Space": WS},
                    json={"text": "x"})
    assert r.status_code == 403 and "space.service" in r.text
    spaces.reset_cache()
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda req: httpx.Response(200, json={
        **json.loads(_ctx("alice").content), "project_scope": "selected", "projects": ["acme"]})
    # SPEC §54: a project-scoped member chats only inside a project
    r = client.post("/v1/assist", headers=H_ALICE_WS, json={"text": "x"})
    assert r.status_code == 403 and "space.project_required" in r.text


def test_flag_off_ignores_the_header(client, fake, world):
    _turn(client, fake, H_ALICE_WS, tool_calls=[("ask_brain", {"question": "x"})])
    assert world["ctx"] == [] and SC not in world["mem"]
    assert "spazio di lavoro" not in fake.llm_requests[0]["messages"][0]["content"]


def test_personal_agent_not_used_in_a_work_space(client, fake, world, flag):
    from assist.agents import service as agents_svc
    turn = agents_svc.AgentTurn("a1", "Chef", "Cucina sempre.", owner="alice")
    assert turn.owner == "alice"
    ws_p = spaces.space_principal(Principal(user_id="alice", scopes=("alice",), token_name="t",
                                            declared_scope="alice"),
                                  json.loads(_ctx("alice").content))
    assert ws_p.user_id == SC and ws_p.speaker == "alice" and ws_p.space.role == "owner"
    assert ws_p.scopes == (SC, AG) and ws_p.writable == (SC, AG)
    assert spaces.tool_allowed(ws_p, "ask_brain") and not spaces.tool_allowed(ws_p, "mail_send")
    assert spaces.tool_allowed(ws_p, "set_timer", device=True)
    assert not spaces.tool_allowed(ws_p, "send_sms", device=True)
    assert spaces.tool_allowed(ws_p, "mcp__ws__x", extra=True)


def test_work_prompt_has_no_persona(fake, world, monkeypatch):
    async def persona(u):
        return "[Persona] ama la montagna" if u == "alice" else ""
    monkeypatch.setattr(prompt.brain, "persona", persona)
    p = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice",
                  display_name="Alice")
    assert "montagna" in asyncio.run(prompt.system_prompt(p))
    ws_p = spaces.space_principal(p, json.loads(_ctx("alice").content))
    assert "montagna" not in asyncio.run(prompt.system_prompt(ws_p))


def test_broker_claims_carry_the_space(monkeypatch):
    seen = {}
    monkeypatch.setattr(broker, "sign", lambda claims: seen.update(claims) or "jws")
    monkeypatch.setattr(broker, "identity_policy", lambda: "all")
    server = {"url": "https://tools.example"}
    broker._identity(server, {"trusted": True}, "w-7k2m9q4z", "", [])
    assert "spc" not in seen
    tok = broker.SPACE.set({"id": WS, "role": "member"})
    try:
        broker._identity(server, {"trusted": True}, "w-7k2m9q4z", "", [])
    finally:
        broker.SPACE.reset(tok)
    assert seen["spc"] == WS and seen["srl"] == "member"


# ── the space reaches eri-brain-api / rag-api (SPEC §53, §50.3) ────────────────────

def _data_calls(fake, since=0):
    data = ("/v1/memories", "/v1/journal", "/v1/ask", "/v1/search", "/v1/sources", "/v1/document")
    return [r for r in fake.calls[since:] if r.url.host in ("mem0", "rag")
            and r.url.path.startswith(data)]


def test_work_data_calls_carry_the_space(client, fake, world, flag):
    """Outside its space eri-brain-api refuses a work scope to EVERY caller, the
    service token included (Actor.deny): each data call of a work turn names
    the space, which narrows the service token to it."""
    _turn(client, fake, H_ALICE_WS, tool_calls=[("ask_brain", {"question": "canary?"})])
    calls = _data_calls(fake)
    assert any(r.url.path.endswith("/memories/search/") for r in calls), calls
    for r in calls:
        assert r.headers.get("x-brain-space") == WS, r.url


def test_personal_data_calls_never_carry_a_space(client, fake, world, flag):
    _turn(client, fake, H_ALICE_WS)                 # this process now knows the space
    before = len(fake.calls)
    _turn(client, fake, H_ALICE, tool_calls=[("ask_brain", {"question": "canary?"})])
    calls = _data_calls(fake, before)
    assert calls
    assert all("x-brain-space" not in r.headers for r in calls)


def test_header_for(monkeypatch):
    monkeypatch.setenv("SPACES_ENABLED", "1")
    spaces.reset_cache()
    assert spaces.header_for(SC) == {}              # unknown scope: unchanged call
    p = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice",
                  display_name="Alice")
    spaces.space_principal(p, json.loads(_ctx("alice").content))
    assert spaces.header_for(SC) == {"X-Brain-Space": WS}
    assert spaces.header_for([AG]) == {"X-Brain-Space": WS}
    assert spaces.header_for(["alice"]) == spaces.header_for([]) == {}
    spaces._scope_space["w-aaaaaaaa"] = "ws_01JZZZZZZZZZZZZZZZZZZZZZZ0"
    assert spaces.header_for([SC, "w-aaaaaaaa"]) == {}   # two spaces: refused upstream
    spaces.reset_cache()                            # a stored principal teaches it too
    spaces.stub(Principal(user_id=SC, scopes=(SC,), token_name="t", declared_scope=SC,
                          display_name=SC), {"space_id": WS, "speaker": "alice"})
    assert spaces.header_for(SC) == {"X-Brain-Space": WS}
    monkeypatch.setenv("SPACES_ENABLED", "0")
    assert spaces.header_for(SC) == {}
    spaces.reset_cache()
