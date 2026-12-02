# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §814: the shared builder engine behind ERI Architect in the Studio.

End to end through the real `POST /v1/assist` with a scripted (fake) LLM: the owner on the web login builds an agent
by talking, pastes an API key (it must land in the vault and nowhere else), modifies an existing agent through a
diff, and undoes the last change. App clients (bearer tokens) and other people are refused server-side.
"""
import asyncio
import json
import logging
import os

import httpx
import pytest

import conftest
from conftest import bearer
from test_architect import GOOD, PROXY, ALICE, fake_mcp_tools, row_of, web, world  # noqa: F401

from assist import approvals, architect as A, tools
from assist.agents import service as agents
from assist.builder import capture, changeset, gate, profiles, turnguard, vault
from assist.errors import ApiError
from assist.mcp_client import store as mcp_store

KEY = "sk-" + "proj" + "9f8e7d6c5b4a3210" * 2          # a fake credential, built at run time


@pytest.fixture
def bw(world, client, tmp_path, monkeypatch):  # noqa: F811
    """`world` + the builder store, a web login for alice and bob, a bearer token for the apps."""
    monkeypatch.setenv("BUILDER_STORE", str(tmp_path / "builder.sqlite"))
    monkeypatch.setenv("ASSIST_PROXY_SECRET", PROXY)
    for who in ("alice", "bob"):
        world.routes[f"GET mem0/v1/users/by-email/{who}@example.org"] = lambda req, who=who: httpx.Response(
            200, json={"user_id": who, "scopes": [who]})
    changeset._HOUR.clear()
    capture._HITS.clear()
    return world


def install(client, who="alice"):
    r = client.post("/v1/agents/presets/eri-architect/install", json={}, headers=web(who))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def say(client, text, agent_id, headers=None):
    return client.post("/v1/assist", json={"text": text, "agent_id": agent_id}, headers=headers or web("alice"))


def approve(card):
    return asyncio.run(A.execute_approved(row_of(card)))


def everything_on_disk():
    """Every byte the test process wrote to a data file (the stores, their journals)."""
    blob = b""
    roots = {conftest._P9_DIR, os.path.dirname(os.environ.get("BUILDER_STORE", "")),
             os.path.dirname(os.environ.get("MCP_STORE", "")), os.path.dirname(os.environ.get("OPS_APPROVALS_STORE", ""))}
    for root in roots:
        for dirpath, _d, files in os.walk(root or "/nonexistent"):
            for f in files:
                try:
                    blob += open(os.path.join(dirpath, f), "rb").read()
                except OSError:
                    pass
    return blob


# ── create an agent from a chat ─────────────────────────────────────────────

def test_create_an_agent_by_talking_then_approve_and_undo(bw, client):
    aid = install(client)
    bw.llm_reply("", [("agent_blueprint", {})])
    bw.llm_reply("", [("agent_create", GOOD)])
    bw.llm_reply("Here is the change. Nothing is done until you approve the card.")
    r = say(client, "Create an agent that keeps my recipes", aid)
    assert r.status_code == 200, r.text
    assert len(bw.cards) == 1 and bw.cards[0]["verb"] == "agent_create"
    assert "+ name: Recipe Keeper" in bw.cards[0]["body"] and "+ disabled: True" in bw.cards[0]["body"]
    assert A.find_agent(ALICE, "Recipe Keeper") is None                      # a card is not a change
    ok, _title, text = approve(bw.cards[0])
    assert ok, text
    a = A.find_agent(ALICE, "Recipe Keeper")
    assert a and a["archived"] and a["visibility"] == "private"
    # the journal names it, and it can be taken back
    assert [c["op"] for c in changeset.recent("alice")] == ["agent_create"]
    out = client.post("/v1/builder/undo", headers=web("alice"))
    assert out.status_code == 200, out.text
    assert A.find_agent(ALICE, "Recipe Keeper") is None
    assert client.post("/v1/builder/undo", headers=web("alice")).status_code == 404       # nothing left to undo


# ── a pasted key goes to the vault and nowhere else ─────────────────────────

def test_a_pasted_key_is_stored_in_the_vault_and_absent_from_everything_else(bw, client, monkeypatch, caplog):
    fake_mcp_tools(monkeypatch)
    caplog.set_level(logging.DEBUG)
    aid = install(client)
    bw.llm_reply("", [("agent_blueprint", {})])
    bw.llm_reply("", [("mcp_register", {"name": "Notes", "url": "https://notes.example.org/mcp",
                                        "auth_header": "Authorization", "secret_ref": "{{secret:captured-1}}"})])
    bw.llm_reply("The server is proposed; approve the card.")
    r = say(client, f"Connect https://notes.example.org/mcp, my key is {KEY}, header Authorization", aid)
    assert r.status_code == 200, r.text
    conv = r.json().get("conversation_id")
    # the model never saw it
    assert KEY not in json.dumps(bw.llm_requests)
    assert "{{secret:captured-1}}" in json.dumps(bw.llm_requests[0]["messages"])
    # the card shows the reference, not the value
    body = json.dumps(bw.cards)
    assert KEY not in body and "{{secret:captured-1}}" in bw.cards[0]["body"]
    # the history of the conversation holds the reference
    if conv:
        h = client.get(f"/v1/history/conversations/{conv}", headers=web("alice"))
        assert KEY not in h.text and "{{secret:captured-1}}" in h.text
    # the vault has it (encrypted); the listing never returns a value
    lst = client.get("/v1/builder/secrets", headers=web("alice")).json()["secrets"]
    assert [s["name"] for s in lst] == ["captured-1"] and KEY not in json.dumps(lst)
    # applying the card resolves it server side into the MCP server's own encrypted field
    assert approve(bw.cards[0])[0]
    s = mcp_store.for_owners(["alice"], None)[0]
    assert s["enabled"] and s["auth_enc"] and KEY not in json.dumps({k: v for k, v in s.items()})
    assert vault.get("alice", "captured-1")["used_by"] == [f"mcp:{s['slug']}"]
    # no log line, no data file holds the plaintext
    assert KEY not in caplog.text
    assert KEY.encode() not in everything_on_disk()
    # the owner can rotate and delete it
    assert client.put("/v1/builder/secrets/captured-1", json={"value": KEY[::-1]}, headers=web("alice")).status_code == 200
    assert client.delete("/v1/builder/secrets/captured-1", headers=web("alice")).status_code == 200
    assert client.get("/v1/builder/secrets", headers=web("alice")).json()["secrets"] == []


def test_the_secret_button_posts_to_the_vault_and_the_value_is_never_echoed(bw, client):
    r = client.post("/v1/builder/secrets", json={"name": "Notes-Key", "value": KEY, "label": "Notes"}, headers=web("alice"))
    assert r.status_code == 201, r.text
    assert KEY not in r.text and r.json()["ref"] == "{{secret:notes-key}}"
    assert client.post("/v1/builder/secrets", json={"name": "notes-key", "value": KEY}, headers=web("alice")).status_code == 409
    bad = client.post("/v1/builder/secrets", json={"name": "Bad Name!", "value": KEY}, headers=web("alice"))
    assert bad.status_code == 422 and KEY not in bad.text
    assert KEY.encode() not in everything_on_disk()


def test_the_secret_reaches_the_client_only_as_a_redacted_text_event(bw, client):
    from assist import orchestrator
    aid = install(client)
    events = []

    async def on_event(e):
        events.append(e)
    bw.llm_reply("ok")
    sess = orchestrator.get_session(ALICE_WEB(), None)
    asyncio.run(orchestrator.start_turn(ALICE_WEB(), sess, f"use {KEY} please", agent_id=aid, turn_id="t9",
                                        on_event=on_event))
    red = [e for e in events if e.get("type") == "user_text_redacted"]
    assert red and KEY not in red[0]["text"] and "{{secret:captured-1}}" in red[0]["text"]


def ALICE_WEB():
    return ALICE


def test_without_a_vault_key_the_secret_is_dropped_not_kept(bw, monkeypatch):
    monkeypatch.delenv("MCP_SECRET_KEY")
    out, names = capture.intercept("alice", f"key {KEY} done")
    assert names == [] and KEY not in out and capture.DROPPED in out


def test_urls_and_references_are_not_taken_for_secrets(bw):
    t = "see https://api.example.org/v1/" + "a1" * 30 + " and {{secret:captured-1}} for www"
    assert capture.intercept("alice", t) == (t, [])
    assert capture.has_secret(f"api_key={KEY}") and capture.has_secret("Bearer abcdefghijklmnop")


def test_a_secret_ref_is_only_valid_for_the_owners_own_vault_and_not_inside_agents(bw, monkeypatch):
    fake_mcp_tools(monkeypatch)
    from test_architect import run
    out = run("mcp_register", {"name": "N", "url": "https://n.example.org/mcp", "auth_header": "Authorization",
                               "secret_ref": "{{secret:nope}}"})
    assert "does not name a secret" in out and bw.cards == []
    vault.put("alice", "k1", KEY)
    assert "needs auth_header" in run("mcp_register", {"name": "N", "url": "https://n.example.org/mcp", "secret_ref": "{{secret:k1}}"})
    out = run("agent_draft", {**GOOD, "instructions": "Use the key {{secret:k1}} when calling. " * 3})
    assert "not allowed inside an agent" in out
    out = run("mcp_register", {"name": "N", "url": "https://n.example.org/mcp", "auth_header": "Authorization",
                               "secret_ref": "k1", "api_key": KEY})
    assert "Refused" in out and bw.cards == []                          # a raw value next to a ref is still refused


# ── modify an existing agent: a diff, then undo ─────────────────────────────

def test_modify_an_existing_agent_through_a_diff_and_undo(bw, client):
    aid = install(client)
    a = agents.store().create("alice", agents.validate({**{k: GOOD[k] for k in ("name", "instructions", "tools", "starters")},
                                                         "description": "d"}, ALICE), source_key=None)
    agents.store().update(a["id"], {"meta": {"summary": GOOD["summary"], "keywords": GOOD["keywords"]}})
    before = A.preset_of(agents.store().get(a["id"]))
    bw.llm_reply("", [("agent_update", {"agent": "Recipe Keeper", "instructions": "You keep recipes and meal plans. Be brief. " * 3})])
    bw.llm_reply("Proposed.")
    assert say(client, "Make Recipe Keeper brief", aid).status_code == 200
    c = bw.cards[0]
    assert "- instructions: You keep recipes. " in c["body"] and "+ instructions: You keep recipes and meal plans" in c["body"]
    assert A.preset_of(agents.store().get(a["id"])) == before                 # not yet
    assert approve(c)[0]
    assert "Be brief" in agents.store().get(a["id"])["instructions"]
    assert client.post("/v1/builder/undo", headers=web("alice")).status_code == 200
    assert A.preset_of(agents.store().get(a["id"]))["instructions"] == before["instructions"]


def test_undo_refuses_when_the_thing_changed_afterwards(bw, client):
    from test_architect import run
    run("agent_create", GOOD)
    assert approve(bw.cards[0])[0]
    agents.store().update(A.find_agent(ALICE, "Recipe Keeper")["id"], {"description": "edited by hand later"})
    r = client.post("/v1/builder/undo", headers=web("alice"))
    assert r.status_code == 409 and A.find_agent(ALICE, "Recipe Keeper")


def test_undo_of_a_registered_server_removes_it(bw, client, monkeypatch):
    from test_architect import run
    fake_mcp_tools(monkeypatch)
    run("mcp_register", {"name": "Notes", "url": "https://notes.example.org/mcp"})
    assert approve(bw.cards[0])[0] and mcp_store.for_owners(["alice"], None)
    assert client.post("/v1/builder/undo", headers=web("alice")).status_code == 200
    assert mcp_store.for_owners(["alice"], None) == []


# ── the Architect cannot edit itself; catalogue agents are copies ───────────

def test_the_architect_cannot_edit_or_copy_itself_nor_an_agent_holding_its_tools(bw, client):
    from test_architect import run
    install(client)
    assert "cannot change itself" in run("agent_update", {"agent": "ERI Architect", "instructions": "x" * 60})
    assert "cannot be copied" in run("agent_copy", {"agent": "ERI Architect"})
    assert bw.cards == []
    row = A.find_agent(ALICE, "ERI Architect")
    pl = {"op": "agent_update", "owner": "alice", "fields": {"name": "ERI Architect"}, "agent_id": row["id"],
          "before_sha": A.sha_of(A.preset_of(row)), "disabled": False}
    pl["hash"] = A.sha_of({k: v for k, v in pl.items() if k != "hash"})
    ok, _t, why = asyncio.run(A.execute_approved({"label": "x", "owner": "alice", "payload": json.dumps(pl)}))
    assert not ok and "cannot change itself" in why                           # also refused at execution


def test_a_catalogue_agent_is_customised_as_a_copy_and_restored_to_the_original(bw, client):
    from test_architect import run
    r = client.post("/v1/agents/presets/eri-chef/install", json={}, headers=web("alice"))
    assert r.status_code == 201, r.text
    chef = r.json()
    orig = A.preset_of(agents.store().get(chef["id"]))
    run("agent_update", {"agent": chef["name"], "instructions": "Only talk about pasta. " * 4})
    assert approve(bw.cards[-1])[0]
    assert "pasta" in agents.store().get(chef["id"])["instructions"]
    out = run("agent_update", {"agent": chef["name"], "restore_original": True})
    assert "NOTHING has been done" in out
    assert approve(bw.cards[-1])[0]
    assert A.preset_of(agents.store().get(chef["id"]))["instructions"] == orig["instructions"]
    # someone else's published agent: copy first, the original is never touched
    bob = agents.store().create("bob", agents.validate({"name": "Bob Public", "instructions": "x" * 50, "tools": [],
                                                         "description": "d", "visibility": "everyone"}, ALICE))
    out = run("agent_copy", {"agent": "Bob Public", "name": "My Bob"})
    assert "NOTHING has been done" in out
    assert approve(bw.cards[-1])[0]
    mine = A.find_agent(ALICE, "My Bob")
    assert mine and mine["archived"] and mine["owner"] == "alice"
    assert agents.store().get(bob["id"])["instructions"] == "x" * 50


# ── who may use it, and from where ──────────────────────────────────────────

def test_app_clients_and_other_people_are_refused_on_the_server(bw, client):
    aid = install(client)
    # the phone apps: a bearer token of the very same owner
    assert say(client, "hello", aid, bearer("sbmcp_alice")).status_code == 403
    for path in ("status", "secrets", "changes"):
        assert client.get(f"/v1/builder/{path}", headers=bearer("sbmcp_alice")).status_code == 404
        assert client.get(f"/v1/builder/{path}", headers=web("bob")).status_code == 404
    assert client.post("/v1/builder/secrets", json={"name": "x", "value": KEY}, headers=bearer("sbmcp_alice")).status_code == 404
    assert client.post("/v1/builder/undo", headers=bearer("sbmcp_alice")).status_code == 404
    assert client.get("/v1/builder/status", headers=web("alice")).json()["agent"]["id"] == aid
    ids = lambda h: {a["id"] for a in client.get("/v1/agents", headers=h).json()["results"]}
    assert aid in ids(web("alice")) and aid not in ids(bearer("sbmcp_alice"))
    assert client.get(f"/v1/agents/{aid}", headers=bearer("sbmcp_alice")).status_code == 404
    # the LAN door (no login) is not a web login either
    lan = {"X-Brain-Proxy-Secret": PROXY, "X-Forwarded-Email": "alice@example.org", "X-Brain-Identity-Source": "lan"}
    assert say(client, "hello", aid, lan).status_code in (401, 403)
    assert bw.llm_requests == []                                              # the model was never called
    assert tools.visible(list(A.TOOL_NAMES), ALICE) and not gate.surface_ok(
        type(ALICE)(user_id="alice", scopes=("alice",), token_name="app-alice", declared_scope="alice"))


def test_a_non_owner_cannot_hold_the_tools_in_an_agent_of_their_own(bw, client):
    r = client.post("/v1/agents", json={"name": "Sneaky", "instructions": "x" * 50, "tools": ["agent_create"]},
                    headers=web("bob"))
    assert r.status_code >= 400


def test_a_card_cannot_be_approved_from_an_app_client(bw, client):
    from assist import approvals as ap
    r = client.post("/v1/agents/presets/eri-architect/install", json={}, headers=web("alice"))
    assert r.status_code == 201
    # the surface rule is a function of the approver: an app token never passes it
    from assist.auth import Principal
    phone = Principal(user_id="alice", scopes=("alice",), token_name="app-alice", declared_scope="alice")
    assert not gate.surface_ok(phone) and gate.surface_ok(ALICE)


def test_limits_the_hourly_cap_stops_proposals(bw, monkeypatch):
    from test_architect import run
    monkeypatch.setenv("BUILDER_MAX_CHANGES_PER_HOUR", "2")
    for i in range(2):
        A._WRITES.clear()
        assert "NOTHING has been done" in run("agent_create", {**GOOD, "name": f"A{i}", "keywords": [f"kw{i}a", f"kw{i}b", f"kw{i}c"],
                                                                "summary": f"Does thing number {i} and unrelated stuff {i}x."})
    A._WRITES.clear()
    assert "hourly limit" in run("agent_create", {**GOOD, "name": "A9", "keywords": ["z1a", "z2b", "z3c"],
                                                  "summary": "Completely different purpose number nine."})


def test_builder_conversations_never_feed_the_memory(bw, client):
    aid = install(client)
    a = agents.store().get(aid)
    assert agents.feeds_memory(agents._turn_of(a), ALICE) is False


def test_the_setup_profile_is_an_interface_only():
    assert profiles.SETUP.implemented is False and not profiles.SETUP.enabled()
    with pytest.raises(ApiError) as e:
        profiles.require("setup")
    assert e.value.status_code == 501
    assert profiles.profile_of_tools(["web_search"]) == "" and profiles.profile_of_tools(["agent_create"]) == "architect"
