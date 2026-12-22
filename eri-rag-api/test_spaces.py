# SPDX-License-Identifier: MPL-2.0
"""Document search and the active space (SPEC §50, PR 3).

Same harness as test_isolation.py (resolver and middlewares real, Postgres
and embeddings doubles). In a work space the documents searched are the
space's only; outside it a work scope is unreachable, whoever asks.
"""
from __future__ import annotations

import copy

import pytest

import test_isolation as ti
from brain_core.auth import deps as auth_deps
from brain_core.auth.actor import AuthConfig

srv = ti.srv
WS, WS2 = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0", "ws_01JZZZZZZZZZZZZZZZZZZZZZZ0"
SC, SC2 = "w-7k2m9q4z", "w-aaaaaaaa"
PA = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
T_BOUND = "sbmcp_rag_bound_bob"


def _u(kind, owner=None):
    return {"kind": kind, "emails": [], "is_primary": False, "active": True, "is_admin": False,
            "owner_id": owner}


REG = copy.deepcopy(ti.REGISTRY)
REG["users"].update({SC: _u("work"), SC + "-agents": _u("agent", SC),
                     SC2: _u("work"), SC2 + "-agents": _u("agent", SC2)})
REG["spaces"] = {WS: {"id": WS, "kind": "work", "scope_id": SC, "status": "active"},
                 WS2: {"id": WS2, "kind": "work", "scope_id": SC2, "status": "active"}}
REG["space_members"] = {
    WS: {"bob": {"role": "owner", "project_scope": "all", "projects": {}}},
    WS2: {"bob": {"role": "member", "project_scope": "selected", "projects": {PA: "member"}}}}
REG["projects"] = {PA: {"space_id": WS2, "slug": "acme"}}


T_READER = "sbmcp_rag_reader_bob"     # bob's token, with a `reader` grant on alice added AFTER it was minted


def _verify(token):
    if token == T_READER:
        return {"valid": True, "name": "bob-app", "user_scope": "bob+family",
                "allowed_scopes": ["bob", "family", "alice"], "writable_scopes": ["bob", "family"],
                "primary": "alice"}
    if token == T_BOUND:
        return {"valid": True, "name": "bob-work", "user_scope": f"{SC}+{SC}-agents",
                "space_id": WS, "created_by": "bob", "allowed_scopes": [SC, SC + "-agents"],
                "writable_scopes": [SC, SC + "-agents"], "primary": "alice"}
    return ti._verify(token)


@pytest.fixture(autouse=True)
def spaces_on(monkeypatch):
    # test_isolation.world, plus the spaces: same doubles, same tokens.
    import hashlib as _h
    import time as _t
    monkeypatch.setattr(ti.rest_auth, "MODE", "enforce")
    ti.rest_auth._cache.clear()
    for tok, (_n, scope, _a) in ti.TOKENS.items():
        ti.rest_auth._cache[_h.sha256(tok.encode()).hexdigest()] = (_t.time() + 3600, scope)
    monkeypatch.setattr(srv, "_verify_token", _verify)
    monkeypatch.setattr(srv, "get_conn", lambda: ti.CONN)
    monkeypatch.setattr(srv, "embed", lambda text: [0.1] * 4)
    monkeypatch.setattr(srv, "RERANK_URL", "")
    monkeypatch.setenv("SPACES_ENABLED", "1")
    auth_deps.set_resolver(srv._RagActorResolver(
        lambda: REG, AuthConfig(trust_identity_header=True, spaces_enabled=True), _verify))
    import hashlib
    import time
    ti.rest_auth._cache[hashlib.sha256(T_BOUND.encode()).hexdigest()] = (
        time.time() + 3600, f"{SC}+{SC}-agents")
    yield


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    return TestClient(srv.app, raise_server_exceptions=False)


def _q(client, headers, body):
    ti.CONN.executed.clear()
    r = client.post("/v1/search", headers=headers, json=body)
    users = [p for sql, p in ti.CONN.executed if "eri_rag" in sql]
    return r, users


def test_work_space_searches_only_its_documents(client):
    h = {**ti.CALLERS["oidc-bob"], "X-Brain-Space": WS}
    r, ran = _q(client, h, {"query": "x"})
    assert r.status_code not in (401, 403, 500), r.text[:200]
    flat = repr(ran)
    assert SC in flat and "'bob'" not in flat and "'family'" not in flat
    for target in ("bob", "family", "alice", SC2):
        r, ran = _q(client, h, {"query": "x", "user_id": target})
        assert r.status_code == 403 and not ran, target
        r, ran = _q(client, h, {"query": "x", "user_ids": [SC, target]})
        assert r.status_code == 403 and not ran, target


@pytest.mark.parametrize("who", ["oidc-alice", "oidc-bob", "alice-token", "bob-token",
                                 "personal-all", "service-all"])
def test_work_scope_unreachable_outside(client, who):
    for target in (SC, SC + "-agents", SC2):
        r, ran = _q(client, ti.CALLERS[who], {"query": "x", "user_id": target})
        assert r.status_code == 403 and not ran, (who, target)
        r = client.get(f"/v1/sources?user_id={target}", headers=ti.CALLERS[who])
        assert r.status_code == 403


def test_non_member_project_scoped_and_bound(client):
    r, ran = _q(client, {**ti.CALLERS["oidc-alice"], "X-Brain-Space": WS}, {"query": "x"})
    assert r.status_code == 404 and not ran
    # project-scoped member (SPEC §51): search filtered by project in the query,
    # every other route still closed
    sel = {**ti.CALLERS["oidc-bob"], "X-Brain-Space": WS2}
    r, ran = _q(client, sel, {"query": "x"})
    assert r.status_code not in (401, 403, 500), r.text[:200]
    assert ran and all("acme" in repr(p) and SC2 in repr(p) for p in ran)
    assert all("payload->>'project' = ANY" in sql for sql, _p in ti.CONN.executed
               if "eri_rag" in sql)
    r = client.get("/v1/sources", headers=sel)
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "space.project_scoped"
    b = {"Authorization": f"Bearer {T_BOUND}"}
    r, ran = _q(client, b, {"query": "x"})
    assert r.status_code not in (401, 403, 500) and SC in repr(ran)
    r, ran = _q(client, b, {"query": "x", "user_id": "bob"})
    assert r.status_code == 403 and not ran
    r, ran = _q(client, {**b, "X-Brain-Space": WS2}, {"query": "x"})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "space.token_bound"


def test_flag_off_header_ignored(client, monkeypatch):
    auth_deps.set_resolver(srv._RagActorResolver(
        lambda: REG, AuthConfig(trust_identity_header=True, spaces_enabled=False), _verify))
    r, ran = _q(client, {**ti.CALLERS["oidc-bob"], "X-Brain-Space": WS}, {"query": "x"})
    assert r.status_code not in (401, 403, 500) and "'bob'" in repr(ran) and SC not in repr(ran)


class _Cur:
    def __init__(self, row):
        self.row = row

    def execute(self, sql, params=None):
        pass

    def fetchone(self):
        return self.row

    def close(self):
        pass


class _Conn:
    def __init__(self, row):
        self.row = row

    def cursor(self, *a, **k):
        return _Cur(self.row)

    def rollback(self):
        pass

    def close(self):
        pass


def test_real_verifier_derives_bound_scopes_from_membership(monkeypatch):
    srv._TOKEN_VERDICTS.clear()
    monkeypatch.setattr(srv, "registry", lambda force=False: REG)
    monkeypatch.setattr(srv, "get_conn", lambda: _Conn(("bob-work", f"{SC}+{SC}-agents", WS, "bob")))
    v = ti.REAL_VERIFY("sbmcp_x1")
    assert v["space_id"] == WS and v["allowed_scopes"] == [SC, SC + "-agents"]
    srv._TOKEN_VERDICTS.clear()
    monkeypatch.setattr(srv, "get_conn", lambda: _Conn(("alice-work", f"{SC}", WS, "alice")))
    assert ti.REAL_VERIFY("sbmcp_x2")["valid"] is False         # alice is not a member: dead token
    srv._TOKEN_VERDICTS.clear()
    monkeypatch.setattr(srv, "get_conn", lambda: _Conn(("app-bob", "bob+family")))
    v = ti.REAL_VERIFY("sbmcp_x3")                      # schema without 0006: as before
    assert v["valid"] and v["user_scope"] == "bob+family" and "space_id" not in v


def test_service_token_narrowed_to_a_space(client):
    """brain-assist's path (SPEC §53): the service token reaches a work scope
    only with the space's header, and then nothing outside that space."""
    h = {**ti.CALLERS["service-all"], "X-Brain-Space": WS}
    r, ran = _q(client, h, {"query": "x", "user_id": SC})
    assert r.status_code not in (401, 403, 404, 500), r.text[:200]
    assert SC in repr(ran) and "'bob'" not in repr(ran)
    for target in ("bob", "family", "alice", SC2):
        r, ran = _q(client, h, {"query": "x", "user_id": target})
        assert r.status_code == 403 and not ran, target


# ── Codex review 2026-10-23 #1: the rag-api verifier dropped a token's
# project_id and capabilities, so a token narrowed to one project read the
# whole space here (eri-brain-api honoured both).
PB = "pr_01JBBBBBBBBBBBBBBBBBBBBBBB"
REG["projects"][PB] = {"space_id": WS, "slug": "beta"}


def test_real_verifier_keeps_project_and_capabilities(monkeypatch):
    srv._TOKEN_VERDICTS.clear()
    monkeypatch.setattr(srv, "registry", lambda force=False: REG)
    monkeypatch.setattr(srv, "get_conn", lambda: _Conn(
        ("bob-proj", SC, WS, "bob", PB, ["memory.read"])))
    v = ti.REAL_VERIFY("sbmcp_x4")
    assert v["project_id"] == PB and v["capabilities"] == ["memory.read"]


def _rest_knows(token, scope):
    import hashlib
    import time
    ti.rest_auth._cache[hashlib.sha256(token.encode()).hexdigest()] = (time.time() + 3600, scope)


def test_project_bound_token_is_project_scoped_here(client, monkeypatch):
    _rest_knows("sbmcp_proj", SC)
    srv._TOKEN_VERDICTS.clear()
    monkeypatch.setattr(srv, "registry", lambda force=False: REG)
    monkeypatch.setattr(srv, "get_conn", lambda: _Conn(("bob-proj", SC, WS, "bob", PB, None)))
    verdict = ti.REAL_VERIFY("sbmcp_proj")
    monkeypatch.setattr(srv, "get_conn", lambda: ti.CONN)
    auth_deps.set_resolver(srv._RagActorResolver(
        lambda: REG, AuthConfig(trust_identity_header=True, spaces_enabled=True),
        lambda t: verdict))
    h = ti.bearer("sbmcp_proj")
    r = client.get(f"/v1/sources?user_id={SC}", headers=h)
    assert r.status_code == 403 and r.headers.get("X-Error-Code") == "space.project_scoped"
    r, ran = _q(client, h, {"query": "x", "user_id": SC})
    assert r.status_code not in (401, 403, 500), r.text[:200]
    assert all("payload->>'project' = ANY" in sql for sql, _p in ti.CONN.executed
               if "eri_rag" in sql and "embedding" in sql)


def test_capability_narrowed_token_is_enforced_here(client, monkeypatch):
    _rest_knows("sbmcp_caps", SC)
    srv._TOKEN_VERDICTS.clear()
    monkeypatch.setattr(srv, "registry", lambda force=False: REG)
    monkeypatch.setattr(srv, "get_conn", lambda: _Conn(("bob-ro", SC, WS, "bob", None, ["docs.read"])))
    verdict = ti.REAL_VERIFY("sbmcp_caps")
    monkeypatch.setattr(srv, "get_conn", lambda: ti.CONN)
    auth_deps.set_resolver(srv._RagActorResolver(
        lambda: REG, AuthConfig(trust_identity_header=True, spaces_enabled=True),
        lambda t: verdict))
    r = client.post("/v1/ingest", headers=ti.bearer("sbmcp_caps"),
                    json={"text": "hi", "source": "t", "user_id": SC})
    assert r.status_code == 403 and r.headers.get("X-Error-Code") == "token.capability"


# ── POST /v1/documents/query in a space: same rules as /v1/search ───────────

def test_documents_query_project_scoped_member_is_filtered_by_project(client):
    ti.CONN.executed.clear()
    sel = {**ti.CALLERS["oidc-bob"], "X-Brain-Space": WS2}
    r = client.post("/v1/documents/query", json={"mode": "count", "group_by": "source"},
                    headers=sel)
    assert r.status_code == 200, r.text[:200]
    ran = [(s, p) for s, p in ti.CONN.executed if "eri_rag" in s]
    assert ran and all("payload->>'project' = ANY" in s for s, _ in ran)
    assert all(p[0] == [SC2] and p[1] == ["acme"] for _s, p in ran)


def test_documents_query_work_scope_unreachable_outside_its_space(client):
    for who in ("oidc-bob", "service-all", "personal-all"):
        ti.CONN.executed.clear()
        r = client.post("/v1/documents/query", json={"user_id": SC}, headers=ti.CALLERS[who])
        assert r.status_code == 403, who
        assert not [e for e in ti.CONN.executed if "eri_rag" in e[0]], who
    h = {**ti.CALLERS["oidc-bob"], "X-Brain-Space": WS}
    ti.CONN.executed.clear()
    r = client.post("/v1/documents/query", json={"mode": "count"}, headers=h)
    assert r.status_code == 200 and SC in repr(ti.CONN.executed)
    r = client.post("/v1/documents/query", json={"user_id": "bob"}, headers=h)
    assert r.status_code == 403


def test_a_capture_token_is_one_person_and_keeps_its_capabilities_here(monkeypatch):
    """SPEC §810 defence in depth: the verdict never expands a capture token and never drops its narrowing."""
    srv._TOKEN_VERDICTS.clear()
    monkeypatch.setattr(srv, "registry", lambda force=False: REG)
    monkeypatch.setattr(srv, "get_conn", lambda: _Conn(("capture-x", "bob+family", "", "bob", "", ["code.capture"])))
    v = ti.REAL_VERIFY("sbmcp_cap1")
    assert v["allowed_scopes"] == ["bob"] and v["writable_scopes"] == ["bob"] and v["capabilities"] == ["code.capture"]
    srv._TOKEN_VERDICTS.clear()
    monkeypatch.setattr(srv, "get_conn", lambda: _Conn(("plain", "bob", "", "bob", "", ["memory.read"])))
    assert ti.REAL_VERIFY("sbmcp_cap2")["capabilities"] == ["memory.read"]


# ── audit «Vertical 1», medium (ii) ──────────────────────────────────────────────────────

def test_mcp_token_with_a_later_grant_works_here_as_on_mem0_api(client):
    """The verifier already expands the token's scopes (groups, agents, `reader` grants); the raw
    check on the token's `user_scope` parts denied precisely that expansion (eri-brain-api skips it
    for an MCP token, this service did not)."""
    _rest_knows(T_READER, "bob+family")
    r, ran = _q(client, ti.bearer(T_READER), {"query": "x", "user_id": "alice"})
    assert r.status_code not in (401, 403, 500), r.text[:200]
    assert "'alice'" in repr(ran)
    # a person who is NOT granted stays out, and the dashboard's service token + identity path
    # still goes through the bearer check
    r, ran = _q(client, ti.bearer(T_READER), {"query": "x", "user_id": "helper"})
    assert r.status_code == 403 and not ran
    r, ran = _q(client, ti.CALLERS["oidc-bob"], {"query": "x", "user_id": "alice"})
    assert r.status_code == 403 and not ran


def test_document_of_a_project_scoped_member_matches_their_search(client):
    """A selected-projects member got 403 `space.project_scoped` on /v1/document for the very
    documents their own /v1/search returned. Now the project filter is in the query."""
    sel = {**ti.CALLERS["oidc-bob"], "X-Brain-Space": WS2}
    for path in ("/v1/document?doc_id=d1", "/v1/document/d1"):
        ti.CONN.executed.clear()
        r = client.get(path + ("&" if "?" in path else "?") + f"user_id={SC2}", headers=sel)
        assert r.status_code == 404, (path, r.status_code, r.text[:200])          # the double has no rows
        ran = [(s, p) for s, p in ti.CONN.executed if "eri_rag" in s]
        assert ran and all("payload->>'project' = ANY" in s and "acme" in repr(p) for s, p in ran)
    # another scope is still closed to them
    r = client.get("/v1/document?doc_id=d1&user_id=bob", headers=sel)
    assert r.status_code == 403
    # a full member of the space reads without the project filter
    ti.CONN.executed.clear()
    full = {**ti.CALLERS["oidc-bob"], "X-Brain-Space": WS}
    assert client.get(f"/v1/document?doc_id=d1&user_id={SC}", headers=full).status_code == 404
    assert not any("payload->>'project'" in s for s, _p in ti.CONN.executed if "eri_rag" in s)


def test_a_space_token_whose_issuer_left_the_space_passes_the_front_door_and_is_refused_by_the_resolver(client):
    """DIVERGENCE (flagged, left to D1 with the front door's registry check): the front door admits the token (its grant
    carries the raw work scope), the resolver, which re-derives the actor from the membership at every request,
    refuses it. Anything that only asks rest_auth.allowed_user would still see the work scope until D1."""
    from brain_core.auth import tokens as tk

    def with_membership(members):
        reg = copy.deepcopy(REG)
        reg["space_members"][WS] = members

        def verifier(_token):
            return tk.verdict(("bob-work", f"{SC}+{SC}-agents", WS, "bob"), reg, spaces_enabled=True,
                              default_primary="alice")
        auth_deps.set_resolver(srv._RagActorResolver(
            lambda: reg, AuthConfig(trust_identity_header=True, spaces_enabled=True), verifier))
    b = {"Authorization": f"Bearer {T_BOUND}"}
    with_membership({"bob": {"role": "owner", "project_scope": "all", "projects": {}}})
    r, _ = _q(client, b, {"query": "x"})
    assert r.status_code not in (401, 403, 500), r.text[:200]          # control: a member is served
    with_membership({})
    r, _ = _q(client, b, {"query": "x"})
    assert r.status_code == 403, r.text[:200]                          # 403 (resolver), not 401 (front door)
