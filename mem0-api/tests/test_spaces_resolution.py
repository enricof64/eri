# SPDX-License-Identifier: AGPL-3.0-only
"""Active space in mem0-api (SPEC §50, design spaces-and-work §2.7, PR 3).

Canary leak tests in both directions: a fact in a person's Personal space
never reaches a request in a work space, and a fact in a work space never
reaches a request outside it — whoever asks (the person, an administrator,
a legacy 'all' token, the service token), through every memory route,
the journal, sessions and /v1/ask. Plus space-bound tokens, the
agentmemory policy, and the fail-closed paths (non-member, flag off,
project-scoped members, owner-only integrations).
"""
from __future__ import annotations

import hashlib
import time

import pytest

import conftest
import rest_auth
from brain_core.auth import deps as auth_deps
from brain_core.auth.actor import ActorResolver, AuthConfig
from conftest import ADMIN_TOKEN, CALLERS, FAKE_DB, patch_server, srv

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"     # bob owns it
WS2 = "ws_01JZZZZZZZZZZZZZZZZZZZZZZ0"    # alice owns it; bob only in project acme
SC, SC2 = "w-7k2m9q4z", "w-aaaaaaaa"
AG, AG2 = SC + "-agents", SC2 + "-agents"
PA = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
T_BOUND = "sbmcp_test_bound_bob_ws"

P_ALICE, P_BOB, P_FAM, P_WORK, P_WORK2 = ("CANARY-alice-personal", "CANARY-bob-personal",
                                         "CANARY-family", "CANARY-work", "CANARY-work2")


def _row(uid, kind, owner=None):
    return {"user_id": uid, "display_name": uid, "kind": kind, "emails": [], "is_primary": False,
            "persona_prompt": None, "active": True, "is_admin": False, "owner_id": owner}


@pytest.fixture(autouse=True)
def spaces_world(monkeypatch):
    reg = srv._REG_CACHE
    reg["users"].update({SC: _row(SC, "work"), AG: _row(AG, "agent", SC),
                         SC2: _row(SC2, "work"), AG2: _row(AG2, "agent", SC2)})
    reg["spaces"] = {WS: {"id": WS, "kind": "work", "scope_id": SC, "status": "active"},
                     WS2: {"id": WS2, "kind": "work", "scope_id": SC2, "status": "active"}}
    reg["space_members"] = {
        WS: {"bob": {"role": "owner", "project_scope": "all", "projects": {}}},
        WS2: {"alice": {"role": "owner", "project_scope": "all", "projects": {}},
              "bob": {"role": "member", "project_scope": "selected",
                      "projects": {PA: "member"}}}}
    reg["projects"] = {PA: {"space_id": WS2, "slug": "acme"}}
    patch_server(monkeypatch, "registry", lambda force=False: srv._REG_CACHE)
    monkeypatch.setenv("SPACES_ENABLED", "1")
    _resolver(True)
    srv._scope_resolver.invalidate()
    m = srv.memory
    for mid, user, text in (("m-a", "alice", P_ALICE), ("m-b", "bob", P_BOB),
                            ("m-f", "family", P_FAM), ("m-w", SC, P_WORK),
                            ("m-w2", SC2, P_WORK2)):
        m.seed(mid, user, text)
    yield


def _resolver(enabled: bool):
    auth_deps.set_resolver(ActorResolver(
        srv.registry,
        AuthConfig(admin_token=ADMIN_TOKEN, rest_token="", trust_identity_header=True,
                   allow_anonymous=False, spaces_enabled=enabled),
        mcp_verifier=conftest._verify))


def H(who, space=None, **extra):
    h = dict(CALLERS[who])
    if space:
        h["X-Brain-Space"] = space
    h.update(extra)
    return h


def texts(r):
    return {m.get("memory") for m in (r.json().get("results") or [])}


ALL_CANARIES = {P_ALICE, P_BOB, P_FAM, P_WORK, P_WORK2}


# ── inside a work space: nothing personal ────────────────────────────────────

def test_work_space_reads_only_the_space(client):
    h = H("oidc-bob", WS)
    r = client.get("/v1/memories/", headers=h)
    assert r.status_code == 200 and texts(r) == {P_WORK}
    r = client.post("/v1/memories/search/", headers=h, json={"query": "canary"})
    assert r.status_code == 200 and texts(r) == {P_WORK}
    for target in ("bob", "family", "alice", SC2, AG2):
        assert client.get(f"/v1/memories/?user_id={target}", headers=h).status_code == 403, target
        assert client.post("/v1/memories/search/", headers=h,
                           json={"query": "x", "user_id": target}).status_code == 403
    for mid in ("m-a", "m-b", "m-f", "m-w2"):
        assert client.get(f"/v1/memories/{mid}", headers=h).status_code == 403, mid
    assert client.get("/v1/memories/m-w", headers=h).status_code == 200
    for url in ("/v1/journal/", "/v1/sessions/", "/v1/memories/fact-keys"):
        assert client.get(url + "?user_id=bob", headers=h).status_code == 403, url
        assert client.get(url, headers=h).status_code == 200, url


def test_ask_in_a_work_space_reads_only_the_space(client, monkeypatch):
    seen = []
    real = srv._clamp_users
    patch_server(monkeypatch, "_clamp_users", lambda users: seen.append(list(users)) or real(users))
    r = client.post("/v1/ask", headers=H("oidc-bob", WS), json={"query": "canary"})
    assert r.status_code == 200, r.text[:300]
    for c in ALL_CANARIES - {P_WORK}:
        assert c not in r.text
    assert seen and all(set(u) <= {SC} for u in seen)
    searched = {u for op, u in srv.memory.calls if op == "search"}
    assert searched <= {SC}


def test_writes_land_in_the_space(client):
    h = H("oidc-bob", WS)
    r = client.post("/v1/memories/", headers=h,
                    json={"messages": [{"role": "user", "content": "work fact"}], "infer": False})
    assert r.status_code == 200, r.text[:300]
    assert ("add", SC) in srv.memory.calls
    r = client.post("/v1/memories/", headers=h, json={
        "messages": [{"role": "user", "content": "x"}], "user_id": "bob", "infer": False})
    assert r.status_code == 403
    assert ("add", "bob") not in srv.memory.calls


def test_owner_integrations_closed_in_a_work_space(client):
    r = client.get("/v1/projects/", headers=H("oidc-alice", WS2))
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "space.personal_only"
    assert client.get("/v1/projects/", headers=H("oidc-alice")).status_code != 403


def test_admin_is_a_member_in_her_space_not_an_admin(client):
    h = H("oidc-alice", WS2)
    me = client.get("/v1/me", headers=h).json()
    assert me["is_admin"] is False and me["space"]["id"] == WS2
    assert client.get("/v1/admin/audit", headers=h).status_code == 403
    assert client.get("/v1/memories/?user_id=alice", headers=h).status_code == 403
    assert texts(client.get("/v1/memories/", headers=h)) == {P_WORK2}


# ── outside: no work data, whoever asks ─────────────────────────────────────

@pytest.mark.parametrize("who", ["oidc-alice", "oidc-bob", "bob-token", "alice-token",
                                 "personal-all", "service-all", "admin-token"])
def test_work_scopes_unreachable_without_the_space(client, who):
    h = H(who)
    for target in (SC, AG, SC2, AG2):
        assert client.get(f"/v1/memories/?user_id={target}", headers=h).status_code == 403
        r = client.post("/v1/memories/search/", headers=h, json={"query": "x", "user_id": target})
        assert r.status_code == 403
    for mid in ("m-w", "m-w2"):
        assert client.get(f"/v1/memories/{mid}", headers=h).status_code == 403
    r = client.get("/v1/memories/", headers=h)
    assert not ({P_WORK, P_WORK2} & texts(r))
    r = client.post("/v1/ask", headers=h, json={"query": "canary"})
    assert P_WORK not in r.text and P_WORK2 not in r.text


def test_non_member_and_unknown_space_are_404(client):
    for who, space in (("oidc-alice", WS), ("oidc-bob", "ws_01JNOPENOPENOPENOPENOPENOP"),
                       ("bob-token", WS2 + "X"), ("oidc-bob", "personal:alice")):
        r = client.get("/v1/memories/", headers=H(who, space))
        assert r.status_code == 404 and r.headers["X-Error-Code"] == "space.not_found", (who, space)


def test_project_scoped_member_sees_no_untagged_memory(client):
    # SPEC §51: filtered by project instead of refused; the canary is untagged.
    r = client.get("/v1/memories/", headers=H("oidc-bob", WS2))
    assert r.status_code == 200 and P_WORK2 not in r.text
    r = client.post("/v1/ask", headers=H("oidc-bob", WS2), json={"query": "x"})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "space.project_scoped"


def test_flag_off_ignores_the_header(client, monkeypatch):
    monkeypatch.setenv("SPACES_ENABLED", "0")
    _resolver(False)
    r = client.get("/v1/memories/", headers=H("oidc-bob", WS))
    assert r.status_code == 200 and texts(r) == {P_BOB}
    assert client.get(f"/v1/memories/?user_id={SC}", headers=H("oidc-bob", WS)).status_code == 403


# ── tokens bound to one space ────────────────────────────────────────────────

@pytest.fixture
def bound_token(monkeypatch):
    h = hashlib.sha256(T_BOUND.encode()).hexdigest()
    conftest.TOKENS[T_BOUND] = ("bob-work", f"{SC}+{AG}")
    rest_auth._cache[h] = (time.time() + 3600, f"{SC}+{AG}")
    prev = FAKE_DB.handler

    def handler(sql, params):
        s = " ".join(sql.split())
        if "UPDATE mcp_tokens SET last_used_at" in s and params and params[0] == h:
            return [("bob-work", f"{SC}+{AG}", WS, "bob")]
        return prev(sql, params) if prev else None
    FAKE_DB.handler = handler
    yield {"Authorization": f"Bearer {T_BOUND}"}
    conftest.TOKENS.pop(T_BOUND, None)
    rest_auth._cache.pop(h, None)


def test_minting_a_space_token(client):
    seen = []
    FAKE_DB.handler = lambda sql, params: seen.append((" ".join(sql.split()), params)) or None
    r = client.post("/v1/mcp-tokens/", headers=H("oidc-bob"),
                    json={"name": "bob-work", "space_id": WS})
    assert r.status_code == 200, r.text
    assert r.json()["space_id"] == WS and r.json()["user_scope"] == f"{SC}+{AG}"
    ins = [p for s, p in seen if s.startswith("INSERT INTO mcp_tokens")][-1]
    assert ins[3] == f"{SC}+{AG}" and ins[4] == "bob" and ins[-1] == WS
    # the active space is the default
    r = client.post("/v1/mcp-tokens/", headers=H("oidc-bob", WS), json={"name": "bob-work-2"})
    assert r.json().get("space_id") == WS
    # refusals
    for who, body, code in (
            ("oidc-alice", {"name": "a-w", "space_id": WS}, "space.not_found"),
            ("oidc-bob", {"name": "b-w2", "space_id": WS2}, "space.project_scoped"),
            ("oidc-bob", {"name": "b-x", "space_id": WS, "agent": "claude-code"},
             "token.space_exclusive"),
            ("oidc-bob", {"name": "b-y", "space_id": "personal:bob"}, "token.space_personal")):
        rr = client.post("/v1/mcp-tokens/", headers=H(who), json=body)
        assert rr.status_code in (403, 404, 422) and rr.headers["X-Error-Code"] == code, (body, rr.text)


def test_bound_token_reads_and_writes_only_its_space(client, bound_token):
    r = client.get("/v1/memories/", headers=bound_token)
    assert r.status_code == 200 and texts(r) == {P_WORK}
    assert client.get("/v1/memories/?user_id=bob", headers=bound_token).status_code == 403
    assert client.get("/v1/memories/m-b", headers=bound_token).status_code == 403
    r = client.get("/v1/memories/", headers={**bound_token, "X-Brain-Space": WS2})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "space.token_bound"
    r = client.post("/v1/mcp-tokens/", headers=bound_token, json={"name": "child"})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "token.bound_cannot_mint"
    ns = client.get("/v1/memory-access/agent-namespaces", headers=bound_token).json()
    assert ns["read"] == [AG] and ns["default"] == AG and ns["wildcard"] is False


def test_bound_token_dies_with_the_membership_or_the_flag(client, bound_token, monkeypatch):
    del srv._REG_CACHE["space_members"][WS]["bob"]
    assert client.get("/v1/memories/", headers=bound_token).status_code == 403
    srv._REG_CACHE["space_members"][WS]["bob"] = {"role": "owner", "project_scope": "all",
                                                  "projects": {}}
    monkeypatch.setenv("SPACES_ENABLED", "0")
    _resolver(False)
    assert client.get("/v1/memories/", headers=bound_token).status_code == 403


# ── agentmemory policy ───────────────────────────────────────────────────────

def test_agent_namespaces_in_and_out_of_spaces(client):
    ns = client.get("/v1/memory-access/agent-namespaces", headers=H("oidc-bob", WS)).json()
    assert ns["read"] == [AG] and ns["write"] == [AG] and ns["wildcard"] is False
    assert ns["blocked"] == [AG2]
    for who in ("oidc-alice", "service-all", "personal-all", "oidc-bob"):
        ns = client.get("/v1/memory-access/agent-namespaces", headers=H(who)).json()
        assert ns["blocked"] == [AG, AG2]
        assert AG not in ns["read"] and AG2 not in ns["read"]


def test_service_token_narrowed_to_a_space(client):
    """brain-assist's path (SPEC §53): the service token reaches a work scope
    only WITH the space's header, and then nothing outside that space."""
    h = H("service-all", WS)
    r = client.post("/v1/memories/search/", headers=h, json={"query": "canary", "user_id": SC})
    assert r.status_code == 200 and texts(r) == {P_WORK}
    assert client.get(f"/v1/memories/?user_id={SC}", headers=h).status_code == 200
    r = client.post("/v1/memories/", headers=h, json={
        "messages": [{"role": "user", "content": "work fact"}], "user_id": SC, "infer": False})
    assert r.status_code == 200, r.text[:300]
    assert ("add", SC) in srv.memory.calls
    for target in ("alice", "bob", "family", SC2, AG2):
        assert client.post("/v1/memories/search/", headers=h,
                           json={"query": "x", "user_id": target}).status_code == 403, target
    # the same call without the header is refused (SPEC §50.3)
    assert client.post("/v1/memories/search/", headers=H("service-all"),
                       json={"query": "x", "user_id": SC}).status_code == 403
