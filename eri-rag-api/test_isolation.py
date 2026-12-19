# SPDX-License-Identifier: MPL-2.0
"""Multi-user isolation of eri-rag-api (audit 2026-10-11, findings 2 and 16).

The dashboard proxies /rag/ with the SERVICE token for every signed-in person
plus their X-Forwarded-Email; before this suite rag-api looked only at the
token, so /rag/sources?user_id=alice answered anyone, and the job queue
(full document text of every user) accepted any valid token.

Same callers as eri-brain-api/tests: bob/alice scoped tokens, the service
token, a personal 'all' token, OIDC identities through the trusted header,
no token, an empty-scope token. Offline: Postgres, embeddings and the
registry are doubles; the middlewares and the resolver are the real ones.
"""
from __future__ import annotations

import hashlib
import time

import pytest

import test_search as ts          # loads server.py with its stubs, once
from brain_core.auth import deps as auth_deps
from brain_core.auth.actor import AuthConfig

srv = ts.srv
rest_auth = ts.rest_auth
REAL_VERIFY = srv._verify_mcp

T_SERVICE = "sbmcp_rag_internal_services"  # gitleaks:allow
T_ALL_PERSONAL = "sbmcp_rag_claude_code_all"  # gitleaks:allow
T_ALICE = "sbmcp_rag_alice"
T_BOB = "sbmcp_rag_bob"
T_EMPTY = "sbmcp_rag_empty"
TOKENS = {
    T_SERVICE: ("internal-services", "all", ["all"]),
    T_ALL_PERSONAL: ("claude-code-laptop", "all", ["all"]),
    T_ALICE: ("app-alice", "alice+family", ["alice", "family", "helper"]),
    T_BOB: ("app-bob", "bob+family", ["bob", "family"]),
}
ALICE_MAIL, BOB_MAIL = "alice@example.test", "bob@example.test"

REGISTRY = {
    "exp": float("inf"),
    "users": {
        "alice": {"user_id": "alice", "kind": "human", "emails": [ALICE_MAIL],
                   "is_primary": True, "active": True, "is_admin": True},
        "bob": {"user_id": "bob", "kind": "human", "emails": [BOB_MAIL],
                   "is_primary": False, "active": True, "is_admin": False},
        "family": {"user_id": "family", "kind": "shared", "emails": [],
                   "is_primary": False, "active": True, "is_admin": False},
        "helper": {"user_id": "helper", "kind": "agent", "emails": [],
                   "is_primary": False, "active": True, "is_admin": False},
    },
    "groups": {"alice": ["family"], "bob": ["family"]},
    "grants": [("alice", "family", "member", "t"), ("bob", "family", "member", "t"),
               ("alice", "helper", "reader", "t")],
    "primary": "alice",
}


def _verify(token):
    hit = TOKENS.get(token)
    if not hit:
        return None
    name, scope, allowed = hit
    return {"valid": True, "name": name, "user_scope": scope,
            "allowed_scopes": allowed, "primary": "alice"}


class Cur:
    def __init__(self, conn):
        self.conn, self._rows, self.rowcount = conn, [], 0

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        self._rows = []

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def close(self):
        pass


class Conn:
    def __init__(self):
        self.executed = []

    def cursor(self, cursor_factory=None):
        return Cur(self)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


CONN = Conn()


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


CALLERS = {
    "bob-token": bearer(T_BOB),
    "alice-token": bearer(T_ALICE),
    "service-all": bearer(T_SERVICE),
    "personal-all": bearer(T_ALL_PERSONAL),
    "oidc-bob": {**bearer(T_SERVICE), "X-Forwarded-Email": BOB_MAIL},
    "oidc-alice": {**bearer(T_SERVICE), "X-Forwarded-Email": ALICE_MAIL},
    "oidc-unknown": {**bearer(T_SERVICE), "X-Forwarded-Email": "stranger@example.test"},
    "no-token": {},
    "empty-scope": bearer(T_EMPTY),
}
SCOPES = {
    "service-all": None, "personal-all": None, "oidc-alice": None,
    "alice-token": {"alice", "family", "helper"},
    "bob-token": {"bob", "family"},
    "oidc-bob": {"bob", "family"},
}
DENY_STATUS = {"oidc-unknown": 403, "no-token": 401, "empty-scope": 401}


def resolver(trust=True):
    return srv._RagActorResolver(lambda: REGISTRY,
                                 AuthConfig(trust_identity_header=trust), _verify)


@pytest.fixture(autouse=True)
def world(monkeypatch):
    monkeypatch.setattr(rest_auth, "MODE", "enforce")
    rest_auth._cache.clear()
    now = time.time()
    for t, (_n, scope, _a) in TOKENS.items():
        rest_auth._cache[hashlib.sha256(t.encode()).hexdigest()] = (now + 3600, scope)
    rest_auth._cache[hashlib.sha256(T_EMPTY.encode()).hexdigest()] = (now + 3600, None)
    auth_deps.set_resolver(resolver())
    monkeypatch.setattr(srv, "_verify_mcp", _verify)
    monkeypatch.setattr(srv, "get_conn", lambda: CONN)
    monkeypatch.setattr(srv, "embed", lambda text: [0.1] * 4)
    monkeypatch.setattr(srv, "RERANK_URL", "")
    CONN.executed.clear()
    yield


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    # no `with`: the lifespan would create tables on the fake connection
    return TestClient(srv.app, raise_server_exceptions=False)


def expected(caller, target):
    if caller in DENY_STATUS:
        return "deny"
    allowed = SCOPES[caller]
    return "allow" if allowed is None or target in allowed else "deny"


DATA_ROUTES = [
    ("search", "POST", "/v1/search", {"query": "x", "user_id": "{u}"}),
    ("search.user_ids", "POST", "/v1/search", {"query": "x", "user_ids": ["{u}"]}),
    ("documents.query", "POST", "/v1/documents/query", {"user_id": "{u}"}),
    ("documents.query.user_ids", "POST", "/v1/documents/query",
     {"user_ids": ["{u}"], "mode": "count", "group_by": "source"}),
    ("sources", "GET", "/v1/sources?user_id={u}", None),
    ("document", "GET", "/v1/document?doc_id=d1&user_id={u}", None),
    ("document.path", "GET", "/v1/document/d1?user_id={u}", None),
    ("delete", "DELETE", "/v1/source/d1?source=nextcloud&user_id={u}", None),
    ("ingest", "POST", "/v1/ingest", {"text": "hi", "source": "test", "user_id": "{u}"}),
]


WRITE_ROUTES = {"delete", "ingest"}


def _fill(obj, u):
    if isinstance(obj, str):
        return obj.replace("{u}", u)
    if isinstance(obj, list):
        return [_fill(x, u) for x in obj]
    if isinstance(obj, dict):
        return {k: _fill(v, u) for k, v in obj.items()}
    return obj


@pytest.mark.parametrize("target", ["alice", "bob", "family"])
@pytest.mark.parametrize("caller", list(CALLERS))
@pytest.mark.parametrize("route", DATA_ROUTES, ids=[r[0] for r in DATA_ROUTES])
def test_data_route_matrix(client, route, caller, target):
    name, method, path, body = route
    r = client.request(method, _fill(path, target), json=_fill(body, target),
                       headers=CALLERS[caller])
    if expected(caller, target) == "deny":
        assert r.status_code == DENY_STATUS.get(caller, 403), (name, caller, target, r.text[:200])
        assert not [e for e in CONN.executed if "eri_rag" in e[0]], "query ran on a denied request"
    elif name in WRITE_ROUTES and caller != "service-all":
        # V5-M1: writing to the index is the queue worker's job, not a person's
        assert r.status_code == 403, (name, caller, target, r.status_code, r.text[:200])
        assert not [e for e in CONN.executed if "eri_rag" in e[0]], "query ran on a denied request"
    else:
        # 404 = document not found in the empty fake index: past authorisation
        assert r.status_code not in (401, 403, 500), (name, caller, target, r.status_code, r.text[:200])


@pytest.mark.parametrize("caller,who", [("bob-token", "bob"), ("oidc-bob", "bob"),
                                        ("alice-token", "alice"), ("oidc-alice", "alice")])
def test_empty_user_id_is_the_caller(client, caller, who):
    r = client.get("/v1/sources", headers=CALLERS[caller])
    assert r.status_code == 200
    assert CONN.executed[-1][1][0] == who


def test_writes_need_an_explicit_owner(client):
    r = client.post("/v1/ingest", json={"text": "hi", "source": "t"}, headers=bearer(T_SERVICE))
    assert r.status_code == 422
    r = client.delete("/v1/source/d1?source=t&user_id=", headers=bearer(T_SERVICE))
    assert r.status_code == 422


def test_mixed_scope_list_is_refused_whole(client):
    r = client.post("/v1/search", json={"query": "x", "user_ids": ["bob", "alice"]},
                    headers=CALLERS["oidc-bob"])
    assert r.status_code == 403
    assert CONN.executed == []


SERVICE_ROUTES = [
    ("POST", "/v1/jobs/claim", {}),
    ("POST", "/v1/jobs/1/complete", {"success": True}),
    ("GET", "/v1/jobs/stats", None),
    ("POST", "/v1/jobs/prune", None),
    ("POST", "/v1/jobs/ingest", {"text": "hi", "source": "t", "user_id": "bob"}),
    ("POST", "/v1/distill/candidates", {"user_id": "bob", "source": "t", "doc_id": "d",
                                        "title": "x", "content_hash": "h"}),
    ("POST", "/v1/distill/candidates/claim", {}),
    ("POST", "/v1/distill/candidates/1/complete", {"success": True}),
    ("GET", "/v1/distill/candidates/stats", None),
    ("POST", "/v1/ingest-status/nextcloud?status=ok", None),
    ("GET", "/v1/ingest-status", None),
    ("POST", "/v1/ingest", {"text": "hi", "source": "t", "user_id": "bob"}),
    ("DELETE", "/v1/source/d1?source=t&user_id=bob", None),
]


@pytest.mark.parametrize("caller", list(CALLERS))
@pytest.mark.parametrize("route", SERVICE_ROUTES, ids=[f"{m} {p}" for m, p, _ in SERVICE_ROUTES])
def test_queue_routes_are_service_only(client, route, caller):
    method, path, body = route
    r = client.request(method, path, json=body, headers=CALLERS[caller])
    if caller in DENY_STATUS:
        assert r.status_code == DENY_STATUS[caller]
    elif caller == "service-all":
        assert r.status_code not in (401, 403), (path, r.text[:200])
    else:
        assert r.status_code == 403, (path, caller, r.status_code)


def test_untrusted_identity_header_is_refused(client):
    auth_deps.set_resolver(resolver(trust=False))
    r = client.get("/v1/sources?user_id=alice", headers=CALLERS["oidc-bob"])
    assert r.status_code == 403
    # without the header the service token keeps working
    r = client.get("/v1/sources?user_id=alice", headers=bearer(T_SERVICE))
    assert r.status_code == 200


def test_about_does_not_list_people(client):
    assert "users" not in client.get("/v1/about").json()


def test_a_person_cannot_reach_the_embedder_through_ingest(client, monkeypatch):
    """V5-M1: before, any token that could WRITE for its own user pushed 2 MB blocks to bge-m3 here."""
    calls = []
    monkeypatch.setattr(srv, "embed_batch", lambda batch: calls.append(len(batch)) or [[0.1] * 4] * len(batch))
    body = {"text": "paragrafo di prova. " * 200, "source": "nextcloud", "user_id": "bob", "ocr_metadata": {"x": 1}}
    for caller in ("bob-token", "oidc-bob", "personal-all"):
        r = client.post("/v1/ingest", json=body, headers=CALLERS[caller])
        assert r.status_code == 403, caller
    assert calls == [] and CONN.executed == []
    r = client.post("/v1/ingest", json=body, headers=CALLERS["service-all"])
    assert r.status_code == 200 and calls


def test_a_person_cannot_plant_a_tombstone(client):
    r = client.delete("/v1/source/d1?source=nextcloud&user_id=bob", headers=CALLERS["bob-token"])
    assert r.status_code == 403
    assert not [e for e in CONN.executed if "ingest_tombstones" in e[0]]


class _SourcesCur(Cur):
    def fetchall(self):
        return [("paperless",), ("nextcloud",)]


class _SourcesConn(Conn):
    def cursor(self, cursor_factory=None):
        return _SourcesCur(self)


def test_about_scans_only_for_credentialed_callers_and_caches(client, monkeypatch):
    conn = _SourcesConn()
    monkeypatch.setattr(srv, "get_conn", lambda: conn)
    monkeypatch.setattr(rest_auth, "MODE", "log")                    # the anonymous LAN fallback
    srv._sources_cache.update(at=0.0, rows=None)
    anon = client.get("/v1/about").json()
    assert anon["sources"] == [] and conn.executed == [], "an anonymous caller must not trigger the table scan"
    for _ in range(3):
        assert client.get("/v1/about", headers=CALLERS["bob-token"]).json()["sources"] == ["paperless", "nextcloud"]
    assert len([e for e in conn.executed if "DISTINCT" in e[0]]) == 1, "the scan must be cached"


def test_norm_user_outside_request_is_denied():
    with pytest.raises(srv.HTTPException) as e:
        srv.norm_user("alice")
    assert e.value.status_code == 403


def test_local_mcp_verifier_expands_like_mem0_api(monkeypatch):
    """The rag-api verifier reads mcp_tokens itself and expands the scope with
    the grants, exactly like eri-brain-api's /v1/mcp-tokens/verify."""
    monkeypatch.setattr(srv, "_REG", dict(REGISTRY))
    srv._scope_resolver.invalidate()
    rows = {"good": ("app-alice", "alice+family"), "empty": ("broken", ""), "none": None}
    state = {}

    class C(Cur):
        def fetchone(self):
            return rows[state["k"]]

    class K(Conn):
        def cursor(self, cursor_factory=None):
            return C(self)

    monkeypatch.setattr(srv, "get_conn", lambda: K())
    for k, want in (("good", ["alice", "family", "helper"]), ("empty", None), ("none", None)):
        srv._MCP_VERDICTS.clear()
        state["k"] = k
        out = REAL_VERIFY("sbmcp_" + k)
        assert (out or {}).get("allowed_scopes") == want, k


# ── Codex review 2026-10-23 #2: a `reader` grant let its holder write. The
# write routes checked only the read scope (ensure_scope), never ensure_write,
# and the local verifier did not return writable_scopes.

@pytest.mark.parametrize("method,path,body", [
    ("POST", "/v1/ingest", {"text": "hi", "source": "t", "user_id": "helper"}),
    ("DELETE", "/v1/source/d1?source=t&user_id=helper", None),
])
def test_reader_grant_cannot_write(client, method, path, body):
    """bob signed in at the dashboard (service token + identity header) with
    a `reader` grant on helper: he reads helper's documents, never writes."""
    import copy
    reg = copy.deepcopy(REGISTRY)
    reg["grants"].append(("bob", "helper", "reader", "t"))
    auth_deps.set_resolver(srv._RagActorResolver(
        lambda: reg, AuthConfig(trust_identity_header=True), _verify))
    r = client.request(method, path, json=body, headers=CALLERS["oidc-bob"])
    print("DBG", r.request.headers.raw, list(rest_auth._cache)[-2:], hashlib.sha256(tok.encode()).hexdigest()); assert r.status_code == 403, r.text[:200]
    assert not [e for e in CONN.executed if "eri_rag" in e[0]]
    # V5-M1: since these two routes became service-only, the person is stopped at the door (no personal identity writes
    # to the index at all, own documents included); the `reader` rule stays in `_explicit_user` as the second lock.
    assert "service credential required" in r.text, r.text[:200]
    r = client.post("/v1/ingest", json={"text": "hi", "source": "t", "user_id": "bob"}, headers=CALLERS["oidc-bob"])
    assert r.status_code == 403
    # reading what the grant shares still works
    assert client.get("/v1/sources?user_id=helper", headers=CALLERS["oidc-bob"]).status_code == 200


def test_local_mcp_verifier_returns_writable_scopes(monkeypatch):
    monkeypatch.setattr(srv, "_REG", dict(REGISTRY))
    srv._scope_resolver.invalidate()

    class C(Cur):
        def fetchone(self):
            return ("app-alice", "alice+family")

    class K(Conn):
        def cursor(self, cursor_factory=None):
            return C(self)

    monkeypatch.setattr(srv, "get_conn", lambda: K())
    srv._MCP_VERDICTS.clear()
    out = REAL_VERIFY("sbmcp_rw")
    assert "helper" in out["allowed_scopes"]
    assert set(out["writable_scopes"]) == {"alice", "family"}


def test_delete_reaches_doc_ids_with_slashes(client):
    """Codex review 2026-10-23 #3: Nextcloud's doc_id is the WebDAV href
    (`/remote.php/dav/files/<acct>/…`). The route was `{doc_id}`, so the
    delete 404ed and the ingest counted it as «0 deleted»."""
    href = "/remote.php/dav/files/acct/Docs/a b.pdf"
    from urllib.parse import quote
    r = client.delete(f"/v1/source/{quote(href, safe='')}?source=nextcloud&user_id=bob",
                      headers=bearer(T_SERVICE))
    assert r.status_code == 200, r.status_code
    sql = [p for s, p in CONN.executed if "DELETE FROM eri_rag" in s]
    assert sql and sql[0][0] == href


# ── SPEC 321: the LAN port and «configura come» ───────────────────────────────
def test_lan_port_service_credential_cannot_read_another_person(client):
    lan = {**CALLERS["service-all"], "X-Brain-Origin": "lan"}
    assert client.post("/v1/search", headers=lan, json={"query": "x", "user_id": "bob"}).status_code == 403
    assert client.post("/v1/search", headers=lan, json={"query": "x", "user_id": "alice"}).status_code == 200
    # without the marker (container-to-container) the service token keeps its scope
    assert client.post("/v1/search", headers=CALLERS["service-all"],
                       json={"query": "x", "user_id": "bob"}).status_code == 200


def test_forged_impersonation_header_is_refused(client):
    h = {**CALLERS["oidc-alice"], "X-Brain-Impersonation": "imp_forged"}
    r = client.post("/v1/search", headers=h, json={"query": "x", "user_id": "bob"})
    assert r.status_code == 403
    assert "eri_imp=;" in r.headers.get("set-cookie", "")


def test_local_mcp_verifier_refuses_a_deactivated_person_and_says_who_the_token_is(monkeypatch):
    """H1 + C1 (audit 2026-12): `bob+family` of a person deactivated after the token was issued answered
    valid:true with the group; and `primary` was the installation owner on every token."""
    import copy
    reg = copy.deepcopy(REGISTRY)
    monkeypatch.setattr(srv, "_REG", reg)
    srv._scope_resolver.invalidate()

    class C(Cur):
        def fetchone(self):
            return ("app-bob", "bob+family")

    class K(Conn):
        def cursor(self, cursor_factory=None):
            return C(self)

    monkeypatch.setattr(srv, "get_conn", lambda: K())
    srv._MCP_VERDICTS.clear()
    out = REAL_VERIFY("sbmcp_b1")
    assert out["valid"] and out["primary"] == "bob" and out["person"] == "bob"
    reg["users"]["bob"]["active"] = False
    srv._scope_resolver.invalidate()
    srv._MCP_VERDICTS.clear()
    assert REAL_VERIFY("sbmcp_b2") is None


def test_non_ascii_all_scope_token_on_service_route_is_403_not_500(client, monkeypatch):
    """compare_digest on str raises TypeError for non-ASCII: must be a refusal."""
    sent = "sbmcp_rag_\u00e9"
    seen = sent.encode().decode("latin-1")      # Starlette decodes header bytes as latin-1
    monkeypatch.setitem(TOKENS, seen, ("claude-code-laptop", "all", ["all"]))
    rest_auth._cache[hashlib.sha256(seen.encode()).hexdigest()] = (time.time() + 3600, "all")
    monkeypatch.setenv("BRAIN_REST_TOKEN", "x" * 24)
    r = client.get("/v1/ingest-status", headers={"Authorization": f"Bearer {sent}".encode("latin-1")})
    assert r.status_code == 403, r.text[:200]
