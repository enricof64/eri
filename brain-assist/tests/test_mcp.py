# SPDX-License-Identifier: MPL-2.0
"""Connectable MCP servers (SPEC §19): SSRF guard, protocol (streamable HTTP,
SSE responses, legacy SSE fallback), encrypted secrets, API, tools in a turn,
phone approval of write tools. The MCP server is a real one on 127.0.0.1
(tests/fake_mcp.py). Fictional people: alice (owner), bob (member), carol."""
import asyncio
import json
import os
import sqlite3
import time

import pytest

import fake_mcp
from conftest import bearer

from assist import approvals, notify
from assist.mcp_client import crypto, netguard, protocol, registry, store
from assist.tools import ToolContext
from assist.auth import Principal

KEY = "k" * 40


@pytest.fixture(scope="module")
def mcp_url():
    return fake_mcp.start()


@pytest.fixture
def env(fake, monkeypatch, tmp_path, mcp_url):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": ["household"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["household"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
        {"user_id": "household", "display_name": "Household", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice+household", ["alice", "household"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob+household", ["bob", "household"], name="app-bob")
    fake.add_token("sbmcp_carol", "carol", ["carol"], name="app-carol")
    fake.add_token("sbmcp_all", "all", ["all"], name="app-alice")
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_OWNERS", "alice")
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "127.0.0.0/8")
    monkeypatch.setenv("MCP_SECRET_KEY", KEY)
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "")
    monkeypatch.setenv("MAIL_OWNERS", "alice")
    from assist import brain
    brain.reset_cache()
    protocol.reset()
    fake_mcp.STATE.reset()
    yield {"url": mcp_url}
    protocol.reset()


def H(who="alice"):
    return bearer(f"sbmcp_{who}")


def add_server(client, url, **kw):
    body = {"name": "Notes", "url": url, **kw}
    r = client.post("/v1/mcp/servers", json=body, headers=H())
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    asyncio.run(registry.refresh(sid))
    return sid


# ── SSRF guard ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url,frag", [
    ("ftp://example.org/mcp", "http"), ("http://user:pw@example.org/mcp", "credentials"),
    ("http://10.0.0.5/mcp", "private"), ("http://169.254.169.254/latest", "metadata"),
    ("http://[::1]/mcp", "private"), ("http://0.0.0.0/mcp", "unicast"),
])
def test_netguard_blocks(url, frag, monkeypatch):
    monkeypatch.delenv("MCP_ALLOWED_NETWORKS", raising=False)
    with pytest.raises(netguard.BlockedURL) as e:
        asyncio.run(netguard.vet(url))
    assert frag in str(e.value)


def test_netguard_allowlist_and_pinning(monkeypatch):
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "10.0.0.0/24")
    monkeypatch.setattr(netguard, "RESOLVER", lambda h, p: ["10.0.0.7"])
    t = asyncio.run(netguard.vet("https://mcp.home.example:8443/mcp?x=1"))
    url, headers, ext = t.pinned()
    assert url == "https://10.0.0.7:8443/mcp?x=1"
    assert headers["Host"] == "mcp.home.example:8443" and ext["sni_hostname"] == "mcp.home.example"
    # metadata is refused even inside an allowlisted network
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "169.254.0.0/16")
    with pytest.raises(netguard.BlockedURL):
        asyncio.run(netguard.vet("http://169.254.169.254/"))


def test_netguard_every_address_must_pass(monkeypatch):
    monkeypatch.delenv("MCP_ALLOWED_NETWORKS", raising=False)
    monkeypatch.setattr(netguard, "RESOLVER", lambda h, p: ["93.184.216.34", "192.168.0.20"])
    with pytest.raises(netguard.BlockedURL):
        asyncio.run(netguard.vet("http://rebind.example/mcp"))
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "rebind.example")
    assert asyncio.run(netguard.vet("http://rebind.example/mcp")).ip == "93.184.216.34"


# ── sanitising ──────────────────────────────────────────────────────────────

def test_schema_sanitized_and_capped(monkeypatch):
    s = registry.sanitize_schema(fake_mcp.TOOLS[0]["inputSchema"])
    assert "$defs" not in s and "x-vendor" not in s and s["type"] == "object"
    assert s["properties"]["query"] == {"type": "string", "description": "words"}
    assert registry.sanitize_schema("nope") == {"type": "object", "properties": {}}
    huge = {"type": "object", "properties": {f"p{i}": {"type": "string", "description": "d" * 300}
                                             for i in range(60)}}
    monkeypatch.setenv("MCP_SCHEMA_MAX_CHARS", "1500")
    out = registry.sanitize_schema(huge)
    assert len(json.dumps(out)) <= 1500 or out.get("additionalProperties") is True


def test_exposed_name_is_valid_and_bounded():
    n = registry.exposed_name("notes", "a.very/odd tool name" + "x" * 80)
    assert n.startswith("mcp__notes__") and len(n) <= 64
    assert all(c.isalnum() or c in "_-" for c in n)


def test_allowlist_selectors():
    m = registry.matches
    assert m(["mcp:notes:search_notes"], "notes", "search_notes", "mcp__notes__search_notes")
    assert m(["mcp:notes:*"], "notes", "create_note", "x") and m(["mcp:*"], "a", "b", "x")
    assert m(["mcp__notes__*"], "notes", "big", "mcp__notes__big")
    assert not m(["mcp:other:*", "ask_brain"], "notes", "big", "mcp__notes__big")


# ── protocol against the fake server ────────────────────────────────────────

def test_streamable_json_paginated_and_session_reused(env):
    ep = protocol.Endpoint(url=env["url"] + "/mcp", key="s1")
    tools, meta = asyncio.run(protocol.list_tools(ep))
    assert [t["name"] for t in tools] == ["search_notes", "create_note", "big", "broken"]
    assert meta["transport"] == "streamable_http" and meta["server_info"]["name"] == "fake-notes"
    res = asyncio.run(protocol.call_tool(ep, "search_notes", {"query": "milk"}))
    assert "milk" in res["content"][0]["text"]
    assert fake_mcp.STATE.inits == 1                 # the session was reused
    asyncio.run(asyncio.sleep(0))
    import httpx
    httpx.post(env["url"] + "/expire")
    asyncio.run(protocol.call_tool(ep, "search_notes", {"query": "x"}))
    assert fake_mcp.STATE.inits == 2                 # 404 -> re-initialised once


def test_session_expired_with_400_is_reopened(env):
    """B7: the Python SDK answers an unknown session with 400, not 404."""
    ep = protocol.Endpoint(url=env["url"] + "/mcp", key="s400")
    asyncio.run(protocol.call_tool(ep, "search_notes", {"query": "milk"}))
    assert fake_mcp.STATE.inits == 1
    import httpx
    httpx.post(env["url"] + "/expire?status=400")
    res = asyncio.run(protocol.call_tool(ep, "search_notes", {"query": "x"}))
    assert res["content"] and fake_mcp.STATE.inits == 2


def test_forget_session_drops_per_user_sessions():
    protocol._SESSIONS.update({"srv": {}, "srv|alice": {}, "srv|bob": {}, "srv2|alice": {}})
    protocol.forget_session("srv")
    assert set(protocol._SESSIONS) >= {"srv2|alice"}
    assert not {"srv", "srv|alice", "srv|bob"} & set(protocol._SESSIONS)
    protocol._SESSIONS.clear()


def test_streamable_sse_responses(env):
    ep = protocol.Endpoint(url=env["url"] + "/mcp?sse=1")
    res = asyncio.run(protocol.call_tool(ep, "search_notes", {"query": "tea"}))
    assert "tea" in res["content"][0]["text"]


def test_legacy_sse_fallback(env):
    ep = protocol.Endpoint(url=env["url"] + "/legacy", transport="auto")
    tools, meta = asyncio.run(protocol.list_tools(ep))
    assert meta["transport"] == "sse" and len(tools) == 4
    res = asyncio.run(protocol.call_tool(ep, "search_notes", {"query": "bread"}))
    assert "bread" in res["content"][0]["text"]
    with pytest.raises(protocol.McpError) as e:
        asyncio.run(protocol.list_tools(protocol.Endpoint(url=env["url"] + "/legacy",
                                                          transport="streamable_http")))
    assert e.value.code == "mcp.http_405"


def test_auth_error_and_size_cap(env, monkeypatch):
    with pytest.raises(protocol.McpError) as e:
        asyncio.run(protocol.list_tools(protocol.Endpoint(url=env["url"] + "/secure/mcp")))
    assert e.value.code == "mcp.http_401"
    ok = protocol.Endpoint(url=env["url"] + "/secure/mcp", headers={"Authorization": "Bearer test-secret"})
    assert len(asyncio.run(protocol.list_tools(ok))[0]) == 4
    monkeypatch.setenv("MCP_MAX_RESPONSE_BYTES", "16384")
    with pytest.raises(protocol.McpError) as e:
        asyncio.run(protocol.call_tool(protocol.Endpoint(url=env["url"] + "/mcp"), "big", {}))
    assert e.value.code == "mcp.too_large"


def test_blocked_without_allowlist(env, monkeypatch):
    monkeypatch.delenv("MCP_ALLOWED_NETWORKS")
    with pytest.raises(protocol.McpError) as e:
        asyncio.run(protocol.list_tools(protocol.Endpoint(url=env["url"] + "/mcp")))
    assert e.value.code == "mcp.blocked"


# ── API ─────────────────────────────────────────────────────────────────────

def test_secret_is_encrypted_and_never_returned(client, env):
    r = client.post("/v1/mcp/servers", headers=H(), json={
        "name": "Secure notes", "url": env["url"] + "/secure/mcp",
        "auth": {"header": "Authorization", "value": "Bearer test-secret"}})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["auth"] == {"header": "Authorization", "configured": True}
    assert "test-secret" not in r.text
    assert "test-secret" not in json.dumps(client.get("/v1/mcp/servers", headers=H()).json())
    raw = sqlite3.connect(os.environ["MCP_STORE"]).execute("SELECT auth_enc FROM mcp_servers").fetchone()[0]
    assert "test-secret" not in raw and crypto.decrypt(raw, f"mcp-server|{d['id']}|auth") == "Bearer test-secret"
    with pytest.raises(crypto.SecretError):                      # sealed for this row only (audit 2026-12-04, N6)
        crypto.decrypt(raw, "mcp-server|another|auth")
    t = client.post(f"/v1/mcp/servers/{d['id']}/test", headers=H()).json()
    assert t["ok"] and t["tools_count"] == 4 and t["transport"] == "streamable_http"
    # the secret never follows the server to another origin by itself
    r = client.patch(f"/v1/mcp/servers/{d['id']}", headers=H(), json={"url": "http://127.0.0.2:9/mcp"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "mcp.auth_required"


def test_no_key_no_secret(client, env, monkeypatch):
    monkeypatch.delenv("MCP_SECRET_KEY")
    r = client.post("/v1/mcp/servers", headers=H(), json={
        "name": "x", "url": env["url"] + "/mcp", "auth": {"value": "Bearer s"}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "mcp.no_key"


def test_management_is_owner_only_and_scoped(client, env):
    r = client.post("/v1/mcp/servers", headers=H("bob"), json={"name": "x", "url": env["url"] + "/mcp"})
    assert r.status_code == 403
    assert client.post("/v1/mcp/servers", headers=H("all"),
                       json={"name": "x", "url": env["url"] + "/mcp"}).status_code == 403
    r = client.post("/v1/mcp/servers", headers=H(), json={"name": "x", "url": "http://10.1.2.3/mcp"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "mcp.url_blocked"
    mine = add_server(client, env["url"] + "/mcp")
    shared = client.post("/v1/mcp/servers", headers=H(), json={
        "name": "Family notes", "url": env["url"] + "/mcp", "owner": "household"}).json()
    assert shared["slug"] == "family-notes"
    # bob (member of household) sees only the shared one, read-only; carol nothing
    bob = client.get("/v1/mcp/servers", headers=H("bob")).json()
    assert [s["id"] for s in bob["servers"]] == [shared["id"]] and not bob["can_manage"]
    assert client.get(f"/v1/mcp/servers/{mine}", headers=H("carol")).status_code == 404
    assert client.delete(f"/v1/mcp/servers/{shared['id']}", headers=H("bob")).status_code == 403
    assert client.post("/v1/mcp/servers", headers=H(), json={
        "name": "x", "url": env["url"] + "/mcp", "owner": "carol"}).status_code == 403


def test_tools_listing_policy_and_catalog(client, env):
    sid = add_server(client, env["url"] + "/mcp", tool_deny=["big"])
    tools = {t["name"]: t for t in client.get(f"/v1/mcp/servers/{sid}/tools", headers=H()).json()["tools"]}
    assert tools["search_notes"]["risk"] == "read" and tools["search_notes"]["available"]
    assert tools["create_note"]["risk"] == "write"
    assert tools["create_note"]["reason"] == "approvals_unavailable"      # no approver token
    assert tools["big"]["reason"] == "denied"
    r = client.patch(f"/v1/mcp/servers/{sid}/tools/create_note", headers=H(), json={"trusted": True})
    assert r.json()["available"] and not r.json()["needs_approval"]
    cat = client.get("/v1/mcp/catalog", headers=H()).json()["tools"]
    assert {"mcp:notes:search_notes", "mcp:notes:create_note"} <= {c["selector"] for c in cat}


def test_unsaved_probe(client, env):
    r = client.post("/v1/mcp/test", headers=H(), json={"url": env["url"] + "/legacy"}).json()
    assert r["ok"] and r["transport"] == "sse" and r["tools_count"] == 4
    r = client.post("/v1/mcp/test", headers=H(), json={"url": env["url"] + "/secure/mcp"}).json()
    assert not r["ok"] and r["error"]["code"] == "mcp.http_401"


# ── tools in a turn ─────────────────────────────────────────────────────────

def test_turn_offers_mcp_tools_last_and_runs_them(client, fake, env):
    add_server(client, env["url"] + "/mcp")
    fake.llm_reply("", [("mcp__notes__search_notes", {"query": "plumber"})])
    fake.llm_reply("You have a note about the plumber.")
    d = client.post("/v1/assist", json={"text": "notes about the plumber?"}, headers=H()).json()
    assert d["text"].startswith("You have a note")
    names = [t["function"]["name"] for t in fake.llm_requests[0]["tools"]]
    mcp = [n for n in names if n.startswith("mcp__")]
    assert mcp == ["mcp__notes__big", "mcp__notes__broken", "mcp__notes__search_notes"]  # sorted
    assert names[-len(mcp):] == mcp                                  # and LAST
    assert "mcp__notes__create_note" not in names                   # write tool, no approvals
    tool_msg = [m for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert "plumber" in tool_msg and fake_mcp.STATE.calls[-1]["name"] == "search_notes"
    # the same tools, same bytes, on the next turn (prompt cache)
    fake.llm_reply("ok")
    client.post("/v1/assist", json={"text": "again", "session_id": d["session_id"]}, headers=H())
    assert fake.llm_requests[-1]["tools"] == fake.llm_requests[0]["tools"]


def test_offer_to_eri_off_and_channel_allowlists(client, fake, env):
    sid = add_server(client, env["url"] + "/mcp", offer_to_eri=False)
    p = Principal("alice", ("alice", "household"), "app-alice", "alice+household")
    assert registry.tools_for(p) == []
    names = [t.name for t in registry.tools_for(p, ["mcp:notes:search_notes", "ask_brain"])]
    assert names == ["mcp__notes__search_notes"]
    assert registry.tools_for(p, ["ask_brain"]) == []
    # a custom agent naming an agent-only server adds its tools (ERI's stay)
    assert [t.name for t in registry.tools_for(p, None, ["mcp__notes__big"])] == ["mcp__notes__big"]
    client.patch(f"/v1/mcp/servers/{sid}", headers=H(), json={"enabled": False})
    assert registry.tools_for(p, ["mcp:*"]) == []


def test_custom_agents_see_mcp_tools(client, fake, env):
    """§17 integration: the agent editor lists MCP tools; an agent naming an
    agent-only server gets its tools in the turn, plain ERI does not."""
    add_server(client, env["url"] + "/mcp", offer_to_eri=False)
    cat = client.get("/v1/agents/tools", headers=H()).json()["tools"]
    assert "mcp__notes__search_notes" in [t["name"] for t in cat if t.get("kind") == "mcp"]
    a = client.post("/v1/agents", headers=H(), json={"name": "Notes", "tools": ["mcp__notes__search_*"]})
    assert a.status_code == 201, a.text
    fake.llm_reply("plain")
    client.post("/v1/assist", json={"text": "hi"}, headers=H())
    assert not [t for t in fake.llm_requests[-1]["tools"] if t["function"]["name"].startswith("mcp__")]
    fake.llm_reply("", [("mcp__notes__search_notes", {"query": "tax"})])
    fake.llm_reply("Found.")
    d = client.post("/v1/assist", json={"text": "notes on tax", "agent_id": a.json()["id"]}, headers=H()).json()
    names = [t["function"]["name"] for t in fake.llm_requests[-2]["tools"]]
    assert names[-1] == "mcp__notes__search_notes" and d["text"] == "Found."
    assert fake_mcp.STATE.calls[-1] == {"name": "search_notes", "args": {"query": "tax"}}


def test_scoped_agent_turn_declares_only_the_mcp_tools_it_lists(client, fake, env, monkeypatch):
    """SPEC §692: legacy declares every MCP tool ERI is offered plus the agent's; scoped only the listed ones."""
    add_server(client, env["url"] + "/mcp")                              # offered to ERI too
    a = client.post("/v1/agents", headers=H(), json={"name": "Notes", "tools": ["mcp__notes__search_*"]}).json()
    seen = {}
    for mode in ("legacy", "scoped"):
        monkeypatch.setenv("AGENT_TOOLS_MODE", mode)
        fake.llm_reply("ok")
        client.post("/v1/assist", json={"text": "hi", "agent_id": a["id"]}, headers=H())
        seen[mode] = [t["function"]["name"] for t in fake.llm_requests[-1]["tools"]
                      if t["function"]["name"].startswith("mcp__")]
    assert "mcp__notes__search_notes" in seen["legacy"] and len(seen["legacy"]) > 1
    assert seen["scoped"] == ["mcp__notes__search_notes"]


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None):
        self.sent.append({"user_id": user_id, "payload": payload, "category": category})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1")


def test_write_tool_needs_phone_approval(client, fake, env, monkeypatch):
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    add_server(client, env["url"] + "/mcp")
    fake.llm_reply("", [("mcp__notes__create_note", {"text": "call the plumber"})])
    fake.llm_reply("I asked you to approve it on the phone.")
    d = client.post("/v1/assist", json={"text": "note: call the plumber"}, headers=H()).json()
    tool_msg = [m for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert "NOTHING has been executed" in tool_msg
    assert not [c for c in fake_mcp.STATE.calls if c["name"] == "create_note"]
    req = fn.sent[-1]["payload"]["approval"]
    assert fn.sent[-1]["category"] == "approval" and "call the plumber" in fn.sent[-1]["payload"]["body"]
    assert req["nonce"] not in tool_msg and req["id"] not in tool_msg
    # another token of alice cannot approve; the app token can, once
    fake.add_token("sbmcp_agent", "alice", ["alice"], name="other-agent")
    r = client.post(f"/v1/app/approvals/{req['id']}", headers=bearer("sbmcp_agent"),
                    json={"decision": "approve", "nonce": req["nonce"]})
    assert r.status_code == 403
    listed = client.get("/v1/app/approvals?status=pending", headers=H()).json()["results"]
    assert listed[0]["kind"] == "mcp" and listed[0]["verb"] == "mcp"
    r = client.post(f"/v1/app/approvals/{req['id']}", headers=H(),
                    json={"decision": "approve", "nonce": req["nonce"]})
    assert r.status_code == 200, r.text
    # Execution runs in a background task (approvals.decide -> execute), which
    # writes status "executed" to the DB and only THEN sends the outcome push
    # (approvals._outcome). Polling the status alone races with that push:
    # wait for the outcome notification itself, which comes last.
    def outcome_push():
        return [s for s in fn.sent if s["payload"].get("type") == "approval_result"]
    deadline = time.time() + 5.0
    while not outcome_push() and time.time() < deadline:
        time.sleep(0.02)
    assert approvals.get(req["id"])["status"] == "executed"
    assert fake_mcp.STATE.calls[-1] == {"name": "create_note", "args": {"text": "call the plumber"}}
    pushed = outcome_push()
    assert len(pushed) == 1, fn.sent
    assert pushed[0]["payload"]["title"].startswith(("Fatto", "Done", "Fait"))
    assert pushed[0]["payload"]["approval"] == {"id": req["id"], "status": "executed"}
    assert d["text"]


def test_trusted_write_tool_runs_directly(client, fake, env):
    sid = add_server(client, env["url"] + "/mcp")
    client.patch(f"/v1/mcp/servers/{sid}/tools/create_note", headers=H(), json={"trusted": True})
    p = Principal("alice", ("alice",), "app-alice", "alice")
    tools = {t.name: t for t in registry.tools_for(p)}
    out = asyncio.run(tools["mcp__notes__create_note"].handler(ToolContext(principal=p), {"text": "hi"}))
    assert "Note created: hi" in out


def test_results_truncated_and_errors_reported(client, fake, env, monkeypatch):
    monkeypatch.setenv("MCP_RESULT_MAX_CHARS", "500")
    add_server(client, env["url"] + "/mcp")
    p = Principal("alice", ("alice",), "app-alice", "alice")
    tools = {t.name: t for t in registry.tools_for(p)}
    out = asyncio.run(tools["mcp__notes__big"].handler(ToolContext(principal=p), {}))
    assert "truncated" in out and len(out) < 700
    out = asyncio.run(tools["mcp__notes__broken"].handler(ToolContext(principal=p), {}))
    assert "reported an error" in out and "backend down" in out


def test_a_per_tool_output_override_lifts_the_mcp_cap_for_that_tool_only(client, fake, env, monkeypatch):
    """A file-reading MCP tool raised by the operator (TOOL_OUTPUT_MAX_CHARS_OVERRIDES) used to be cut at
    MCP_RESULT_MAX_CHARS anyway, before the override was ever looked at."""
    monkeypatch.setenv("MCP_RESULT_MAX_CHARS", "500")
    monkeypatch.setenv("TOOL_OUTPUT_MAX_CHARS_OVERRIDES", "mcp__notes__big=3000")
    add_server(client, env["url"] + "/mcp")
    p = Principal("alice", ("alice",), "app-alice", "alice")
    tools = {t.name: t for t in registry.tools_for(p)}
    out = asyncio.run(tools["mcp__notes__big"].handler(ToolContext(principal=p), {}))
    assert len(out) > 2000
    assert registry.result_max_chars("mcp__notes__other") == 500       # every other tool keeps the cap
    monkeypatch.setenv("TOOL_OUTPUT_MAX_CHARS_OVERRIDES", "mcp__notes__big=100")
    assert registry.result_max_chars("mcp__notes__big") == 500         # never lower than the default


def test_disabled_after_turn_start_refuses(client, fake, env):
    sid = add_server(client, env["url"] + "/mcp")
    p = Principal("alice", ("alice",), "app-alice", "alice")
    tool = {t.name: t for t in registry.tools_for(p)}["mcp__notes__search_notes"]
    store.update(sid, {"enabled": False})
    out = asyncio.run(tool.handler(ToolContext(principal=p), {"query": "x"}))
    assert "no longer available" in out and not fake_mcp.STATE.calls
