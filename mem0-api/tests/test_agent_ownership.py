# SPDX-License-Identifier: AGPL-3.0-only
"""Agent memories belong to the person who runs the agents.

Registry used here (on top of conftest's): `alice-agents` and `helper` are
agent scopes owned by alice, `bob-agents` is owned by bob. Policy:

  * the owner reads AND writes their agent scopes, no grant needed;
  * anybody else is denied, unless an administrator grants `reader` — which
    reads, never writes; revoking takes it away;
  * a token minted for an agent is bound to ONE agent scope of its owner and
    cannot reach anything else (not even the owner's personal memories);
  * the agentmemory gateway asks /v1/memory-access/agent-namespaces and gets
    the same answer.
"""
from __future__ import annotations

import hashlib
import time

import pytest

import conftest
from conftest import CALLERS, FAKE_DB, bearer, patch_server, srv

import rest_auth

T_AGENT_ALICE = "sbmcp_test_agent_alice"      # minted by «Collega un agente»
T_AGENT_BOB = "sbmcp_test_agent_bob"
EXTRA_TOKENS = {
    T_AGENT_ALICE: ("alice-claude-code", "alice-agents"),
    T_AGENT_BOB: ("bob-claude-code", "bob-agents"),
}

OIDC_BOB = CALLERS["oidc-bob"]
OIDC_ALICE = CALLERS["oidc-alice"]
BOB_TOKEN = CALLERS["bob-token"]


def _agent(uid, owner):
    return {"user_id": uid, "display_name": uid, "kind": "agent", "emails": [],
            "is_primary": False, "persona_prompt": None, "active": True,
            "is_admin": False, "owner_id": owner}


@pytest.fixture(autouse=True)
def _owned_world(_world, monkeypatch):
    reg = srv._REG_CACHE
    # Snapshot, restored at teardown: the registry cache is shared by the whole session and
    # this module rewrites ownership and grants in it (other modules must not inherit that).
    snapshot_helper_owner = reg["users"]["helper"].get("owner_id")
    snapshot_users = set(reg["users"])
    snapshot_grants = list(reg["grants"])
    reg["users"]["helper"]["owner_id"] = "alice"
    reg["users"]["alice-agents"] = _agent("alice-agents", "alice")
    reg["users"]["bob-agents"] = _agent("bob-agents", "bob")
    # tokens of this module, known to the verifier and to rest_auth's cache
    for tok, v in EXTRA_TOKENS.items():
        conftest.TOKENS[tok] = v
        h = hashlib.sha256(tok.encode()).hexdigest()
        conftest.HASHES[h] = v
        rest_auth._cache[h] = (time.time() + 3600, v[1])

    def handler(sql, params):
        """A tiny registry behind the fake DB: grant/revoke/create really land."""
        s = " ".join(sql.split())
        if s.startswith("INSERT INTO brain_scope_grants"):
            row = (params[0], params[1], params[2], params[3])
            if not any(g[:3] == row[:3] for g in reg["grants"]):
                reg["grants"].append(row)
        elif s.startswith("DELETE FROM brain_scope_grants"):
            reg["grants"] = [g for g in reg["grants"] if tuple(g[:3]) != tuple(params[:3])]
        elif s.startswith("INSERT INTO brain_users"):
            reg["users"].setdefault(params[0], _agent(params[0], params[2]))
        return None

    FAKE_DB.handler = handler
    patch_server(monkeypatch, "_refresh_registry", lambda: srv._scope_resolver.invalidate())
    srv._scope_resolver.invalidate()
    yield
    for tok in EXTRA_TOKENS:
        conftest.TOKENS.pop(tok, None)
        conftest.HASHES.pop(hashlib.sha256(tok.encode()).hexdigest(), None)
    reg["users"]["helper"]["owner_id"] = snapshot_helper_owner
    for added in set(reg["users"]) - snapshot_users:
        del reg["users"][added]
    reg["grants"] = snapshot_grants
    srv._scope_resolver.invalidate()


def _add(client, headers, user):
    return client.post("/v1/memories/", headers=headers, json={
        "messages": [{"role": "user", "content": "a fact"}], "user_id": user, "infer": False})


def _list(client, headers, user):
    return client.get(f"/v1/memories/?user_id={user}", headers=headers)


# ── owner reads and writes own agent scope ────────────────────────────────────
@pytest.mark.parametrize("headers", [OIDC_BOB, BOB_TOKEN, bearer(T_AGENT_BOB)],
                         ids=["oidc", "phone-token", "agent-token"])
def test_owner_reads_and_writes_own_agent_scope(client, headers):
    srv.memory.seed("m-ca", "bob-agents", "bob's agent fact")
    r = _list(client, headers, "bob-agents")
    assert r.status_code == 200, r.text
    assert [m["id"] for m in r.json()["results"]] == ["m-ca"]
    assert _add(client, headers, "bob-agents").status_code == 200


def test_owner_needs_no_grant_for_helper_after_migration(client):
    # helper is an agent scope owned by alice: his phone token reads/writes it
    assert _list(client, CALLERS["alice-token"], "helper").status_code == 200
    assert _add(client, CALLERS["alice-token"], "helper").status_code == 200


# ── another user is denied ────────────────────────────────────────────────────
@pytest.mark.parametrize("headers", [OIDC_BOB, BOB_TOKEN, bearer(T_AGENT_BOB)],
                         ids=["oidc", "phone-token", "agent-token"])
def test_other_users_agent_scope_is_denied(client, headers):
    srv.memory.seed("m-ea", "alice-agents")
    assert _list(client, headers, "alice-agents").status_code == 403
    assert _add(client, headers, "alice-agents").status_code == 403
    assert client.get("/v1/memories/m-ea", headers=headers).status_code == 403
    assert client.delete("/v1/memories/m-ea?skip_trail=true", headers=headers).status_code == 403
    assert "m-ea" in srv.memory.store


# ── admin grant → reader reads, never writes; revoke removes ──────────────────
def test_admin_grant_gives_read_not_write_and_revoke_removes(client):
    srv.memory.seed("m-ea", "alice-agents", "alice's agent fact")
    r = client.post("/v1/memory-access/grants", headers=OIDC_ALICE,
                    json={"subject": "bob", "object": "alice-agents", "mode": "reader"})
    assert r.status_code == 200, r.text

    for headers in (OIDC_BOB, BOB_TOKEN):
        r = _list(client, headers, "alice-agents")
        assert r.status_code == 200, r.text
        assert [m["id"] for m in r.json()["results"]] == ["m-ea"]
        w = _add(client, headers, "alice-agents")
        assert w.status_code == 403
        assert w.headers.get("X-Error-Code") == "scope.read_only"
        assert client.patch("/v1/memories/m-ea", headers=headers,
                            json={"memory": "rewritten"}).status_code == 403
        assert client.delete("/v1/memories/m-ea?skip_trail=true",
                             headers=headers).status_code == 403
        assert client.delete("/v1/memories/?user_id=alice-agents",
                             headers=headers).status_code == 403
    assert "m-ea" in srv.memory.store
    assert ("update", "m-ea") not in srv.memory.calls

    # her own agent token does not inherit her reader grant
    assert _list(client, bearer(T_AGENT_BOB), "alice-agents").status_code == 403

    r = client.delete("/v1/memory-access/grants?subject=bob&object=alice-agents&mode=reader",
                      headers=OIDC_ALICE)
    assert r.status_code == 200, r.text
    assert _list(client, OIDC_BOB, "alice-agents").status_code == 403
    assert _list(client, BOB_TOKEN, "alice-agents").status_code == 403


def test_existing_reader_grant_on_helper_is_read_only(client):
    srv._REG_CACHE["grants"].append(("bob", "helper", "reader", "test"))
    srv._scope_resolver.invalidate()
    assert _list(client, OIDC_BOB, "helper").status_code == 200
    assert _add(client, OIDC_BOB, "helper").status_code == 403
    v = srv.verify_mcp_token(srv.TokenVerifyRequest(
        token_hash=hashlib.sha256(conftest.T_BOB.encode()).hexdigest()))
    assert "helper" in v["allowed_scopes"] and "helper" not in v["writable_scopes"]
    assert "bob-agents" in v["writable_scopes"]
    # and the admin can remove it from the new page
    r = client.delete("/v1/memory-access/grants?subject=bob&object=helper&mode=reader",
                      headers=OIDC_ALICE)
    assert r.status_code == 200
    assert _list(client, OIDC_BOB, "helper").status_code == 403


def test_only_admin_manages_grants(client):
    body = {"subject": "bob", "object": "alice-agents", "mode": "reader"}
    for who in ("oidc-bob", "bob-token", "alice-token", "personal-all"):
        assert client.post("/v1/memory-access/grants", headers=CALLERS[who],
                           json=body).status_code == 403, who
    assert client.delete("/v1/memory-access/grants?subject=alice&object=helper",
                         headers=OIDC_BOB).status_code == 403


@pytest.mark.parametrize("body,code", [
    ({"subject": "bob", "object": "family", "mode": "reader"}, None),
    ({"subject": "alice", "object": "alice-agents", "mode": "reader"}, "grant.owner"),
    ({"subject": "alice-agents", "object": "bob", "mode": "reader"}, "grant.subject_not_person"),
    ({"subject": "bob", "object": "helper", "mode": "member"}, "grant.not_shared"),
    ({"subject": "bob", "object": "ghost", "mode": "reader"}, "grant.unknown_user"),
])
def test_grant_validation(client, body, code):
    r = client.post("/v1/memory-access/grants", headers=OIDC_ALICE, json=body)
    if code is None:
        assert r.status_code == 200, r.text
    else:
        assert r.status_code in (403, 404, 422) and r.headers.get("X-Error-Code") == code, r.text


# ── an agent token cannot escape its scope ────────────────────────────────────
def test_agent_token_is_confined_to_its_agent_scope(client):
    h = bearer(T_AGENT_ALICE)
    assert _list(client, h, "alice-agents").status_code == 200
    assert _add(client, h, "alice-agents").status_code == 200
    for other in ("alice", "family", "helper", "bob", "bob-agents"):
        assert _list(client, h, other).status_code == 403, other
        assert _add(client, h, other).status_code == 403, other
    # no user_id = the agent scope itself, never the owner
    srv.memory.seed("m-e", "alice")
    r = client.get("/v1/memories/", headers=h)
    assert r.status_code == 200
    assert {m["user_id"] for m in r.json()["results"]} == {"alice-agents"}
    # nor the registry / admin surface
    assert client.post("/v1/memory-access/grants", headers=h, json={
        "subject": "bob", "object": "alice-agents"}).status_code == 403
    assert client.get("/v1/memory-access/admin-check", headers=h).status_code == 403


# ── minting agent tokens («Collega un agente») ────────────────────────────────
def _minted():
    return [p for sql, p in FAKE_DB.executed if "INSERT INTO mcp_tokens" in sql]


def test_agent_token_created_on_first_use_for_new_owner(client):
    srv._REG_CACHE["users"].pop("bob-agents")
    srv._scope_resolver.invalidate()
    r = client.post("/v1/mcp-tokens/", headers=OIDC_BOB,
                    json={"name": "bob-laptop-claude", "agent": "claude-code",
                          "user_scope": "all"})
    assert r.status_code == 200, r.text
    assert r.json()["user_scope"] == "bob-agents"
    created = [p for sql, p in FAKE_DB.executed if sql.startswith("INSERT INTO brain_users")]
    assert created and created[0][0] == "bob-agents" and created[0][2] == "bob"
    (params,) = _minted()
    assert params[3] == "bob-agents" and params[4] == "bob"     # scope, created_by
    assert srv._REG_CACHE["users"]["bob-agents"]["owner_id"] == "bob"


def test_agent_token_named_scope_and_ownership(client):
    r = client.post("/v1/mcp-tokens/", headers=OIDC_BOB,
                    json={"name": "bob-pi", "agent": "pi", "agent_scope": "alice-agents"})
    assert r.status_code == 403 and r.headers.get("X-Error-Code") == "agent.not_owner"
    r = client.post("/v1/mcp-tokens/", headers=OIDC_BOB,
                    json={"name": "bob-pi", "agent": "pi", "agent_scope": "family"})
    assert r.status_code == 409 and r.headers.get("X-Error-Code") == "agent.not_agent_scope"
    r = client.post("/v1/mcp-tokens/", headers=OIDC_BOB,
                    json={"name": "bob-pi", "agent": "pi", "owner": "alice"})
    assert r.status_code == 403 and r.headers.get("X-Error-Code") == "agent.owner_admin_only"
    r = client.post("/v1/mcp-tokens/", headers=OIDC_BOB,
                    json={"name": "bob-hermes", "agent": "hermes", "agent_scope": "bob-home"})
    assert r.status_code == 200 and r.json()["user_scope"] == "bob-home"
    assert srv._REG_CACHE["users"]["bob-home"]["owner_id"] == "bob"


def test_admin_connects_agent_for_someone_else(client):
    r = client.post("/v1/mcp-tokens/", headers=OIDC_ALICE,
                    json={"name": "bob-am", "agent": "agentmemory", "owner": "bob"})
    assert r.status_code == 200 and r.json()["user_scope"] == "bob-agents"
    assert _minted()[0][4] == "bob"


def test_owner_may_scope_a_plain_token_to_own_agent_scope(client):
    r = client.post("/v1/mcp-tokens/", headers=OIDC_BOB,
                    json={"name": "bob-plain", "user_scope": "bob-agents"})
    assert r.status_code == 200, r.text
    r = client.post("/v1/mcp-tokens/", headers=OIDC_BOB,
                    json={"name": "bob-steal", "user_scope": "alice-agents"})
    assert r.status_code == 403


# ── the agentmemory gateway's question ────────────────────────────────────────
def test_agent_namespaces(client):
    srv._REG_CACHE["grants"].append(("bob", "helper", "reader", "test"))
    srv._scope_resolver.invalidate()
    ns = client.get("/v1/memory-access/agent-namespaces", headers=OIDC_BOB).json()
    assert ns["wildcard"] is False
    assert set(ns["read"]) == {"bob-agents", "helper"}
    assert ns["write"] == ["bob-agents"] and ns["default"] == "bob-agents"

    ns = client.get("/v1/memory-access/agent-namespaces", headers=bearer(T_AGENT_ALICE)).json()
    assert ns == {**ns, "read": ["alice-agents"], "write": ["alice-agents"],
                  "default": "alice-agents", "wildcard": False}

    for who in ("oidc-alice", "admin-token", "service-all"):
        ns = client.get("/v1/memory-access/agent-namespaces", headers=CALLERS[who]).json()
        assert ns["wildcard"] is True and "bob-agents" in ns["write"], who

    assert client.get("/v1/memory-access/agent-namespaces").status_code == 401


def test_admin_check(client):
    assert client.get("/v1/memory-access/admin-check", headers=OIDC_ALICE).status_code == 204
    assert client.get("/v1/memory-access/admin-check",
                      headers=CALLERS["admin-token"]).status_code == 204
    for who in ("oidc-bob", "bob-token", "service-all", "personal-all"):
        assert client.get("/v1/memory-access/admin-check",
                          headers=CALLERS[who]).status_code == 403, who


# ── the page ──────────────────────────────────────────────────────────────────
def test_overview_admin_sees_everything(client):
    d = client.get("/v1/memory-access", headers=OIDC_ALICE).json()
    assert d["is_admin"] is True
    scopes = {s["id"]: s for s in d["scopes"]}
    assert scopes["helper"]["owner"] == "alice" and scopes["helper"]["kind"] == "agent"
    assert scopes["bob-agents"]["owner"] == "bob"
    assert scopes["family"]["kind"] == "shared"
    assert {"subject": "alice", "object": "helper", "mode": "reader"}.items() <= \
        next(g for g in d["grants"] if g["object"] == "helper").items()


def test_overview_member_is_read_only_and_about_her(client):
    srv._REG_CACHE["grants"].append(("alice", "bob-agents", "reader", "test"))
    srv._scope_resolver.invalidate()
    d = client.get("/v1/memory-access", headers=OIDC_BOB).json()
    assert d["is_admin"] is False
    ids = [s["id"] for s in d["scopes"]]
    assert ids == ["bob", "bob-agents"]
    readers = next(s for s in d["scopes"] if s["id"] == "bob-agents")["readers"]
    assert {"user_id": "bob", "via": "owner"} in readers
    assert {"user_id": "alice", "via": "reader"} in readers
    assert "grants" not in d and "users" not in d
    assert {c["id"]: c["writable"] for c in d["can_read"]} == {
        "bob": True, "family": True, "bob-agents": True}


def test_member_creates_own_agent_scope_only(client):
    r = client.post("/v1/memory-access/agent-scopes", headers=OIDC_BOB,
                    json={"scope_id": "bob-pi"})
    assert r.status_code == 200 and srv._REG_CACHE["users"]["bob-pi"]["owner_id"] == "bob"
    r = client.post("/v1/memory-access/agent-scopes", headers=OIDC_BOB,
                    json={"scope_id": "x-pi", "owner": "alice"})
    assert r.status_code == 403
    r = client.patch("/v1/memory-access/agent-scopes/helper", headers=OIDC_BOB,
                     json={"owner_id": "bob"})
    assert r.status_code == 403
    r = client.patch("/v1/memory-access/agent-scopes/helper", headers=OIDC_ALICE,
                     json={"owner_id": "family"})
    assert r.status_code == 422
