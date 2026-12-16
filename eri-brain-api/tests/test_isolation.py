# SPDX-License-Identifier: MPL-2.0
"""Multi-user isolation matrix for eri-brain-api (audit 2026-10-11, findings 1/16/19).

Every user-data route is called by every kind of caller for every target
user, and the verdict must match the actor's scope — not the bearer's. The
interesting rows are the OIDC ones: the dashboard sends the SERVICE token
(scope 'all') together with the signed-in person's e-mail, so before this
suite a signed-in member could read anyone's data by changing `user_id`.

Policy under test (product decision):
  * alice is an administrator: may read/help with any profile;
  * bob is a member: herself + the shared groups she belongs to (family);
  * personal MCP tokens are clamped to their scope, admin or not;
  * service credentials (scope 'all') keep working for container calls;
  * no token -> 401, unknown OIDC identity -> 403, empty scope -> 401;
  * /v1/internal/* only for a service credential (never a person).
"""
from __future__ import annotations

import pytest

from conftest import CALLERS, FAKE_DB, T_BOB, T_SERVICE, bearer, patch_server, srv

TARGETS = ("alice", "bob", "family")

SCOPES = {
    "service-all": None, "personal-all": None, "admin-token": None, "oidc-alice": None,
    "alice-token": {"alice", "family", "helper"},
    "bob-token": {"bob", "family"},
    "oidc-bob": {"bob", "family"},
}
DENY_STATUS = {"oidc-unknown": 403, "no-token": 401, "empty-scope": 401}


def expected(caller: str, target: str) -> str:
    if caller in DENY_STATUS:
        return "deny"
    allowed = SCOPES[caller]
    return "allow" if allowed is None or target in allowed else "deny"


def _seed(target):
    srv.memory.seed(f"mem-{target}", target, f"a fact of {target}")


# (name, method, path, json) — `{u}` is the target user
DATA_ROUTES = [
    ("memories.list", "GET", "/v1/memories/?user_id={u}", None),
    ("memories.search", "POST", "/v1/memories/search/", {"query": "x", "user_id": "{u}"}),
    ("memories.add", "POST", "/v1/memories/", {"messages": [{"role": "user", "content": "hi"}],
                                               "user_id": "{u}", "infer": False}),
    ("memories.get", "GET", "/v1/memories/mem-{u}", None),
    ("memories.patch", "PATCH", "/v1/memories/mem-{u}", {"memory": "changed"}),
    ("memories.delete", "DELETE", "/v1/memories/mem-{u}?skip_trail=true", None),
    ("memories.delete_all", "DELETE", "/v1/memories/?user_id={u}", None),
    ("journal.list", "GET", "/v1/journal/?user_id={u}", None),
    ("journal.add", "POST", "/v1/journal/", {"text": "today", "user_id": "{u}"}),
    ("sessions.list", "GET", "/v1/sessions/?user_id={u}", None),
    ("sessions.add", "POST", "/v1/sessions/", {"project": "p", "summary": "s", "user_id": "{u}"}),
    ("sessions.retag", "PATCH", "/v1/sessions/sess-{u}", {"project": "other"}),
    ("ask", "POST", "/v1/ask", {"query": "what", "user_id": "{u}", "include_shared": False}),
    ("graph", "GET", "/v1/graph/?user_id={u}", None),
    ("graph.snapshot", "GET", "/v1/graph/snapshot?user_id={u}", None),
    ("graph.rebuild", "POST", "/v1/graph/rebuild?user_id={u}", None),
    ("graph.memory-entities", "POST", "/v1/graph/memory-entities?user_id={u}", {"memory_ids": ["aaaaaaaa-1"]}),
    ("calendar.list", "GET", "/v1/calendar/events?user_id={u}", None),
    ("calendar.create", "POST", "/v1/calendar/events",
     {"summary": "x", "start": "2026-10-12T10:00", "user_id": "{u}"}),
    ("calendar.delete", "DELETE", "/v1/calendar/events/abc?user_id={u}", None),
    ("today", "GET", "/v1/today?user_id={u}", None),
    ("timeline", "GET", "/v1/timeline?user_id={u}", None),
    ("fact_keys", "GET", "/v1/memories/fact-keys?user_id={u}", None),
    # history of a fact / of a chain, the supersession report and the (dry-run) chain flattening (SPEC §256)
    ("memories.history", "GET", "/v1/memories/history?user_id={u}&fact_key=employer", None),
    ("memories.history_id", "GET", "/v1/memories/mem-{u}/history", None),
    ("memories.supersession_report", "GET", "/v1/memories/supersession-report?user_id={u}", None),
    ("memories.flatten_chains", "POST", "/v1/memories/flatten-chains?user_id={u}", None),
    ("memories.flatten_chains_apply", "POST", "/v1/memories/flatten-chains?user_id={u}&dry_run=false", None),
    ("memories.fact_key_restore", "POST", "/v1/memories/fact-key-restore?user_id={u}", None),
    ("memories.fact_key_restore_apply", "POST", "/v1/memories/fact-key-restore?user_id={u}&dry_run=false", None),
    ("memories.fact_key_policies", "GET", "/v1/memories/fact-key-policies?user_id={u}", None),
    ("memories.fact_key_retire", "POST", "/v1/memories/fact-key-retire?user_id={u}", {"fact_key": "employer"}),
    ("memories.fact_key_retire_apply", "POST", "/v1/memories/fact-key-retire?user_id={u}", {"fact_key": "employer", "dry_run": False}),
    # tasks: the person's own store via brain-assist (SPEC §36.11)
    ("tasks.lists", "GET", "/v1/tasks/lists?user_id={u}", None),
    ("tasks.list", "GET", "/v1/tasks/?user_id={u}", None),
    ("tasks.create", "POST", "/v1/tasks/", {"title": "t", "user_id": "{u}"}),
    ("tasks.update", "PATCH", "/v1/tasks/abc123", {"done": True, "user_id": "{u}"}),
    ("tasks.delete", "DELETE", "/v1/tasks/abc123?user_id={u}", None),
]


def _fill(obj, u):
    if obj is None:
        return None
    if isinstance(obj, str):
        return obj.replace("{u}", u)
    if isinstance(obj, list):
        return [_fill(x, u) for x in obj]
    if isinstance(obj, dict):
        return {k: _fill(v, u) for k, v in obj.items()}
    return obj


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Calendar and ask layers would go to CalDAV / the RAG over the network:
    replace the per-user source lookups with 'nothing configured'."""
    patch_server(monkeypatch, "_caldav_sources", lambda u: [], raising=False)
    TASK_CALLS.clear()

    async def fake_assist_tasks(method, path, user, **kw):
        TASK_CALLS.append((method, path, user))
        if method == "GET":
            return {"configured": True, "backend": "caldav", "tasks": [], "lists": []}
        return None if method == "DELETE" else {"id": "abc123", "title": "t"}
    patch_server(monkeypatch, "_assist_tasks", fake_assist_tasks)
    patch_server(monkeypatch, "_assist_internal_token", lambda: "int-tok")


TASK_CALLS: list = []


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("caller", list(CALLERS))
@pytest.mark.parametrize("route", DATA_ROUTES, ids=[r[0] for r in DATA_ROUTES])
def test_data_route_matrix(client, route, caller, target):
    name, method, path, body = route
    _seed(target)
    r = client.request(method, _fill(path, target), json=_fill(body, target),
                       headers=CALLERS[caller])
    want = expected(caller, target)
    if want == "deny":
        assert r.status_code == DENY_STATUS.get(caller, 403), (name, caller, target, r.status_code, r.text[:300])
        # nothing was written or deleted on a denied request
        assert not [c for c in srv.memory.calls if c[0] in ("add", "update", "delete", "delete_all")], srv.memory.calls
        # nor was anybody's task store touched
        assert not TASK_CALLS, TASK_CALLS
    else:
        # 503 = connector not configured in the offline harness, 404 = no such
        # event: both mean the request got past authorisation.
        assert r.status_code not in (401, 403, 500), (name, caller, target, r.status_code, r.text[:300])
        # a task store, when read, is always the TARGET's own
        assert all(c[2] == target for c in TASK_CALLS), TASK_CALLS


# ── empty user_id resolves to the caller, never to the primary user ─────────
@pytest.mark.parametrize("caller,who", [("bob-token", "bob"), ("oidc-bob", "bob"),
                                        ("alice-token", "alice"), ("oidc-alice", "alice")])
def test_empty_user_id_is_the_caller(client, caller, who):
    r = client.get("/v1/memories/", headers=CALLERS[caller])
    assert r.status_code == 200
    assert ("get_all", who) in srv.memory.calls
    r = client.post("/v1/memories/", headers=CALLERS[caller],
                    json={"messages": [{"role": "user", "content": "x"}], "infer": False})
    assert r.status_code == 200
    assert ("add", who) in srv.memory.calls


def test_member_ask_fanout_is_clamped(client, monkeypatch):
    """include_shared expands to merge_scopes(); a member's fan-out must not
    reach scopes outside her actor (e.g. a reader grant she does not hold)."""
    seen = {}
    real = srv._clamp_users

    def spy(users):
        out = real(users)
        seen["users"] = out
        return out
    patch_server(monkeypatch, "_clamp_users", spy)
    patch_server(monkeypatch, "merge_scopes", lambda u: [u, "family", "helper"])
    r = client.post("/v1/ask", headers=CALLERS["oidc-bob"],
                    json={"query": "x", "user_id": "bob", "include_shared": True})
    assert r.status_code == 200, r.text[:300]
    assert seen["users"] == ["bob", "family"]


def test_fact_keys_without_user_are_scoped_for_members(client):
    client.get("/v1/memories/fact-keys", headers=CALLERS["bob-token"])
    sql, params = [e for e in FAKE_DB.executed if "fact_key" in e[0]][-1]
    assert "payload->>'user_id' = %s" in sql and params[0] == "bob"


# ── owner-only integrations (SiYuan, projects, transformations) ─────────────
OWNER_ROUTES = [
    ("GET", "/v1/projects/", None),
    ("POST", "/v1/projects/", {"slug": "x", "name": "x"}),
    ("DELETE", "/v1/projects/x", None),
    ("GET", "/v1/transformations/", None),
    ("PUT", "/v1/transformations/x", {"slug": "x", "name": "x", "prompt": "{text}"}),
    ("POST", "/v1/transformations/x/apply?doc_id=d", None),
    ("GET", "/v1/ingest/overview", None),
    ("GET", "/v1/siyuan/notebooks", None),
    ("GET", "/v1/siyuan/status", None),
    ("POST", "/v1/knowledge/search", {"query": "x"}),
    ("GET", "/v1/knowledge/notebooks", None),
    ("GET", "/v1/knowledge/tree", None),
    ("POST", "/v1/knowledge/note", {"path": "/x", "markdown": "y"}),
]
OWNER_OK = {"service-all", "personal-all", "admin-token", "oidc-alice", "alice-token"}


@pytest.mark.parametrize("caller", list(CALLERS))
@pytest.mark.parametrize("route", OWNER_ROUTES, ids=[f"{m} {p}" for m, p, _ in OWNER_ROUTES])
def test_owner_only_routes(client, route, caller):
    method, path, body = route
    r = client.request(method, path, json=body, headers=CALLERS[caller])
    if caller in DENY_STATUS:
        assert r.status_code == DENY_STATUS[caller]
    elif caller in OWNER_OK:
        # past the gate: whatever the (absent) upstream answers, not an auth error
        assert r.status_code not in (401, 403), (path, caller, r.text[:200])
    else:
        assert r.status_code == 403, (path, caller, r.status_code, r.text[:200])
        assert r.headers.get("x-error-code") == "auth.owner_only"


def test_today_shows_each_person_their_own_tasks(client):
    """No more one account for everybody: bob's Oggi/Today reads bob's store."""
    r = client.get("/v1/today?user_id=bob", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200
    assert TASK_CALLS == [("GET", "", "bob")]
    assert r.json()["tasks"]["open_count"] == 0


def test_empty_task_user_is_the_caller(client):
    r = client.get("/v1/tasks/", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200 and TASK_CALLS == [("GET", "", "bob")]


def test_task_ids_are_refs(client):
    r = client.patch("/v1/tasks/1;drop", headers=CALLERS["oidc-bob"], json={"done": True})
    assert r.status_code == 422 and not TASK_CALLS


# ── /v1/internal/*: service credential only ─────────────────────────────────
INTERNAL_OK = {"service-all"}


@pytest.mark.parametrize("caller", list(CALLERS))
@pytest.mark.parametrize("path", ["/v1/internal/connections/paperless", "/v1/internal/settings/ingest",
                                  "/v1/internal/notes?user_id=alice", "/v1/internal/notes/choice?user_id=bob",
                                  "/v1/internal/notes/feed?user_id=alice"])
def test_internal_routes_service_only(client, caller, path):
    r = client.get(path, headers=CALLERS[caller])
    if caller in DENY_STATUS:
        assert r.status_code == DENY_STATUS[caller]
    elif caller in INTERNAL_OK:
        assert r.status_code not in (401, 403), r.text[:200]
    else:
        assert r.status_code == 403, (caller, r.status_code)


def test_internal_routes_accept_named_service_token(client, monkeypatch):
    """A container may hold a different token than eri-brain-api's own
    BRAIN_REST_TOKEN, as long as its name is allow-listed."""
    monkeypatch.setenv("BRAIN_REST_TOKEN", "something-else")
    r = client.get("/v1/internal/settings/ingest", headers=bearer(T_SERVICE))
    assert r.status_code == 200
    patch_server(monkeypatch, "_SERVICE_TOKEN_NAMES", {"another-name"})
    r = client.get("/v1/internal/settings/ingest", headers=bearer(T_SERVICE))
    assert r.status_code == 403


# ── tokens (finding 19) ─────────────────────────────────────────────────────
def _issued_scope():
    ins = [e for e in FAKE_DB.executed if "INSERT INTO mcp_tokens" in e[0]]
    return ins[-1][1][3]


def test_token_default_scope_is_me(client):
    r = client.post("/v1/mcp-tokens/", json={"name": "bob-laptop"}, headers=CALLERS["oidc-bob"])
    assert r.status_code == 200, r.text
    assert r.json()["user_scope"] == "bob+family" == _issued_scope()


def test_admin_default_token_is_not_all(client):
    r = client.post("/v1/mcp-tokens/", json={"name": "alice-laptop"}, headers=CALLERS["oidc-alice"])
    assert r.status_code == 200, r.text
    assert r.json()["user_scope"] == "alice+family"


def test_member_cannot_issue_all_or_foreign_tokens(client):
    for scope in ("all", "alice", "bob+alice"):
        r = client.post("/v1/mcp-tokens/", json={"name": "x-" + scope.replace("+", "-"),
                                                  "user_scope": scope},
                        headers=CALLERS["oidc-bob"])
        assert r.status_code == 403, scope


def test_all_token_needs_admin_and_explicit_request(client):
    r = client.post("/v1/mcp-tokens/", json={"name": "svc", "user_scope": "all"},
                    headers=CALLERS["oidc-alice"])
    assert r.status_code == 200 and r.json()["user_scope"] == "all"
    # a personal 'all' MCP token is not an administrator
    r = client.post("/v1/mcp-tokens/", json={"name": "svc2", "user_scope": "all"},
                    headers=CALLERS["personal-all"])
    assert r.status_code == 403


def test_verify_rejects_empty_scope(client):
    import hashlib
    h = hashlib.sha256(b"sbmcp_test_empty_scope").hexdigest()
    r = client.post("/v1/mcp-tokens/verify", json={"token_hash": h})
    assert r.json()["valid"] is False
    h = hashlib.sha256(T_BOB.encode()).hexdigest()
    d = client.post("/v1/mcp-tokens/verify", json={"token_hash": h}).json()
    assert d["valid"] is True and d["allowed_scopes"] == ["bob", "family"]


# ── fail-closed outside a request ───────────────────────────────────────────
def test_norm_user_outside_request_is_denied():
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        srv.norm_user("alice")
    assert e.value.status_code == 403


def test_rest_auth_default_scope_is_closed(monkeypatch):
    import rest_auth
    monkeypatch.setattr(rest_auth, "MODE", "enforce")
    assert rest_auth.current_scope() == ""
    assert rest_auth.allowed_user("alice") is False


def test_registry_routes_still_admin_only(client):
    r = client.post("/v1/users/", json={"user_id": "mallory", "display_name": "M"},
                    headers=CALLERS["oidc-bob"])
    assert r.status_code == 403
    r = client.get(f"/v1/users/by-email/{'alice@example.test'}", headers=bearer(T_BOB))
    assert r.status_code == 403
    r = client.get("/v1/users/", headers=bearer(T_SERVICE))
    assert r.status_code == 200


# ── Live Brain View resolver (SPEC §221): memory id -> entity names, own scope only ──
def test_memory_entities_reads_only_the_callers_scope_and_returns_names_only(client, monkeypatch):
    seen = {}

    def handler(sql, params):
        if "FROM mem_graph_cache" in sql:
            seen["sql"], seen["params"] = sql, params
            return [("aaaaaaaa-1", [{"name": "Alex", "type": "Person", "secret": "x"}, {"type": "Place"}]),
                    ("bbbbbbbb-2", '[{"name": "Acme"}]')]
        return None
    FAKE_DB.handler = handler
    patch_server(monkeypatch, "merge_scopes", lambda u: [u, "family"])
    r = client.post("/v1/graph/memory-entities?user_id=bob", headers=CALLERS["bob-token"],
                    json={"memory_ids": ["aaaaaaaa-1", "bbbbbbbb-2", "not a uuid"]})
    assert r.status_code == 200, r.text
    assert r.json() == {"memories": {"aaaaaaaa-1": ["Alex"], "bbbbbbbb-2": ["Acme"]}}
    # the query is bound to the scopes of the caller and to the valid ids only
    assert "user_id = ANY(%s)" in seen["sql"]
    assert seen["params"] == (["aaaaaaaa-1", "bbbbbbbb-2"], ["bob", "family"])


def test_memory_entities_refuses_a_foreign_user(client):
    r = client.post("/v1/graph/memory-entities?user_id=alice", headers=CALLERS["bob-token"],
                    json={"memory_ids": ["aaaaaaaa-1"]})
    assert r.status_code == 403


def test_memory_entities_follow_the_snapshots_alias_merge(client, monkeypatch):
    """The snapshot's node ids are canonical (alias merge in `_build_graph`): a cached raw name
    resolves to its canonical id, and two names merging into one are listed once."""
    FAKE_DB.handler = lambda sql, params: (
        [("aaaaaaaa-1", [{"name": "Al"}, {"name": "Alex Doe"}, {"name": "Acme"}])] if "FROM mem_graph_cache" in sql else None)
    patch_server(monkeypatch, "merge_scopes", lambda u: [u])
    patch_server(monkeypatch, "_load_aliases", lambda: {"Al": "Alex Doe"})
    r = client.post("/v1/graph/memory-entities?user_id=bob", headers=CALLERS["bob-token"],
                    json={"memory_ids": ["aaaaaaaa-1"]})
    assert r.status_code == 200, r.text
    assert r.json() == {"memories": {"aaaaaaaa-1": ["Alex Doe", "Acme"]}}


# ── group members for brain-assist (SPEC 447): service token / admin only ──
def test_group_members_route(client):
    r = client.get("/v1/internal/groups/family/members", headers=bearer(T_SERVICE))
    assert r.status_code == 200, r.text
    assert r.json() == {"group": "family", "members": ["alice", "bob"]}
    assert client.get("/v1/internal/groups/alice/members", headers=bearer(T_SERVICE)).status_code == 404
    assert client.get("/v1/internal/groups/family/members", headers=CALLERS["oidc-bob"]).status_code == 403
    assert client.get("/v1/internal/groups/family/members", headers=bearer(T_BOB)).status_code == 403
    assert client.get("/v1/internal/groups/family/members", headers=CALLERS["admin-token"]).status_code == 403
    assert client.get("/v1/internal/groups/family/members", headers=CALLERS["no-token"]).status_code == 401
