"""agentmemory gateway: auth per user and per-owner namespacing (finding 10).

mem0-api and agentmemory are fakes behind httpx.MockTransport: no network.
The fake mem0-api answers /v1/memory-access/agent-namespaces like the real
one (tests in mem0-api/tests/test_agent_ownership.py pin that side); the fake
agentmemory implements just enough of the engine's agentId filtering.
"""
import json
import os
import sys

import httpx
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.update({"AGENTMEMORY_UPSTREAM": "http://am", "BRAIN_API_URL": "http://brain",
                   "AGENTMEMORY_SECRET": "upstream-secret", "GATEWAY_TRUST_SECRET": "nginx-secret"})

import gateway  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

POLICIES = {
    # «Collega un agente» tokens: one agent scope each
    "sbmcp_agent_alice": {"wildcard": False, "read": ["alice-agents"], "write": ["alice-agents"],
                           "default": "alice-agents"},
    "sbmcp_agent_bob": {"wildcard": False, "read": ["bob-agents"], "write": ["bob-agents"],
                           "default": "bob-agents"},
    # bob's phone token, with a reader grant on alice-agents
    "sbmcp_bob": {"wildcard": False, "read": ["bob-agents", "alice-agents"],
                     "write": ["bob-agents"], "default": "bob-agents"},
    "sbmcp_all": {"wildcard": True, "read": ["bob-agents", "alice-agents"],
                  "write": ["bob-agents", "alice-agents"], "default": None},
}
IDENTITIES = {  # what nginx forwards for a signed-in person (service bearer + e-mail)
    "bob@x.test": POLICIES["sbmcp_bob"],
    "admin@x.test": POLICIES["sbmcp_all"],
}


class World:
    def __init__(self):
        self.sessions = [
            {"id": "s-e", "agentId": "alice-agents", "project": "p"},
            {"id": "s-c", "agentId": "bob-agents", "project": "p"},
            {"id": "s-old", "project": "p"},                      # pre-gateway orphan
        ]
        self.memories = {"m-e": {"id": "m-e", "agentId": "alice-agents", "title": "E"},
                         "m-c": {"id": "m-c", "agentId": "bob-agents", "title": "C"}}
        self.upstream: list = []
        self.policy_calls: list = []
        self.worker_down = False

    def brain(self, req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/v1/memory-access/agent-namespaces"
        self.policy_calls.append(dict(req.headers))
        auth = req.headers.get("authorization", "")[7:]
        email = req.headers.get("x-forwarded-email")
        if auth == "sbmcp_service" and email:
            pol = IDENTITIES.get(email)
            return httpx.Response(200, json=pol) if pol else httpx.Response(403, json={})
        if auth == "sbmcp_service":
            return httpx.Response(200, json=POLICIES["sbmcp_all"])
        pol = POLICIES.get(auth)
        return httpx.Response(200, json=pol) if pol else httpx.Response(403, json={})

    def am(self, req: httpx.Request) -> httpx.Response:
        if req.url.path == "/agentmemory/livez":      # public, served by the worker
            if self.worker_down:
                return httpx.Response(404, json={})
            return httpx.Response(200, json={"status": "ok"})
        self.upstream.append(req)
        assert req.headers.get("authorization") == "Bearer upstream-secret"
        q = dict(req.url.params)
        aid = q.get("agentId")
        path = req.url.path
        body = json.loads(req.content) if req.content else {}

        def keep(x):
            return aid in (None, "*") or x.get("agentId") == aid
        if path == "/agentmemory/sessions":
            return httpx.Response(200, json={"sessions": [s for s in self.sessions if keep(s)]})
        if path == "/agentmemory/memories":
            ms = [m for m in self.memories.values() if keep(m)]
            return httpx.Response(200, json={"memories": ms, "total": len(ms)})
        if path.startswith("/agentmemory/memories/"):
            m = self.memories.get(path.rsplit("/", 1)[1])
            return httpx.Response(200, json={"memory": m}) if m else httpx.Response(404, json={})
        if path == "/agentmemory/session/start":
            self.sessions.append({"id": body["sessionId"], "agentId": body.get("agentId"),
                                  "project": body.get("project")})
            return httpx.Response(200, json={"ok": True})
        if path in ("/agentmemory/observe", "/agentmemory/session/end", "/agentmemory/forget",
                    "/agentmemory/remember", "/agentmemory/smart-search", "/agentmemory/search",
                    "/agentmemory/context", "/agentmemory/graph/query", "/agentmemory/health"):
            return httpx.Response(200, json={"ok": True, "echo": body, "agentId": aid})
        return httpx.Response(404, json={})

    def handler(self, req: httpx.Request) -> httpx.Response:
        return self.brain(req) if req.url.host == "brain" else self.am(req)


@pytest.fixture
def world():
    w = World()
    gateway.set_client(httpx.AsyncClient(transport=httpx.MockTransport(w.handler)))
    yield w
    gateway.set_client(None)


@pytest.fixture
def c(world):
    with TestClient(gateway.app) as cl:
        yield cl


def B(tok, **extra):
    return {"Authorization": f"Bearer {tok}", **extra}


def test_token_required(c, world):
    assert c.get("/agentmemory/sessions").status_code == 401
    assert c.get("/agentmemory/sessions", headers=B("sbmcp_unknown")).status_code == 403
    assert not [r for r in world.upstream if r.url.path == "/agentmemory/sessions"]
    assert c.get("/agentmemory/health").status_code == 200       # liveness stays public


def test_owner_sees_only_own_namespace(c, world):
    r = c.get("/agentmemory/sessions", headers=B("sbmcp_agent_bob"))
    assert [s["id"] for s in r.json()["sessions"]] == ["s-c"]
    r = c.get("/agentmemory/memories", headers=B("sbmcp_agent_bob"))
    assert [m["id"] for m in r.json()["memories"]] == ["m-c"]
    # a client-supplied agentId (or the wildcard) is overridden
    r = c.get("/agentmemory/sessions?agentId=*", headers=B("sbmcp_agent_bob"))
    assert [s["id"] for s in r.json()["sessions"]] == ["s-c"]
    assert dict(world.upstream[-1].url.params)["agentId"] == "bob-agents"


def test_upstream_never_sees_client_credentials_or_identity(c, world):
    c.get("/agentmemory/sessions", headers=B("sbmcp_service", **{
        "X-Forwarded-Email": "bob@x.test", "X-Gateway-Secret": "nginx-secret"}))
    up = world.upstream[-1].headers
    assert up["authorization"] == "Bearer upstream-secret"
    assert "x-forwarded-email" not in up and "x-admin-token" not in up and "x-gateway-secret" not in up


def test_identity_headers_need_the_nginx_secret(c, world):
    # an identity without nginx's secret is refused outright — never judged
    # on the bearer alone (behind the dashboard that is the service token)
    for extra in ({"X-Forwarded-Email": "admin@x.test"},
                  {"X-Forwarded-Email": "bob@x.test", "X-Gateway-Secret": "wrong"},
                  {"X-Admin-Token": "whatever"}):
        for tok in ("sbmcp_agent_bob", "sbmcp_service"):
            r = c.get("/agentmemory/sessions", headers=B(tok, **extra))
            assert r.status_code == 403, (tok, extra)
    assert world.policy_calls == []
    r = c.get("/agentmemory/sessions", headers=B("sbmcp_service", **{
        "X-Forwarded-Email": "bob@x.test", "X-Gateway-Secret": "nginx-secret"}))
    assert world.policy_calls[-1].get("x-forwarded-email") == "bob@x.test"
    assert [s["id"] for s in r.json()["sessions"]] == ["s-c"]


def test_writes_land_in_own_namespace(c, world):
    r = c.post("/agentmemory/session/start", headers=B("sbmcp_agent_bob"),
               json={"sessionId": "s-new", "project": "p", "cwd": "/w", "agentId": "alice-agents"})
    assert r.status_code == 200
    assert world.sessions[-1] == {"id": "s-new", "agentId": "bob-agents", "project": "p"}
    r = c.post("/agentmemory/observe", headers=B("sbmcp_agent_bob"),
               json={"sessionId": "s-new", "hookType": "x", "project": "p", "cwd": "/w",
                     "timestamp": "t"})
    assert r.status_code == 200
    r = c.post("/agentmemory/remember", headers=B("sbmcp_agent_bob"), json={"content": "x"})
    assert r.json()["echo"]["agentId"] == "bob-agents"


def test_cannot_touch_another_namespace(c, world):
    h = B("sbmcp_agent_bob")
    assert c.post("/agentmemory/observe", headers=h, json={"sessionId": "s-e"}).status_code == 404
    assert c.post("/agentmemory/session/end", headers=h, json={"sessionId": "s-e"}).status_code == 404
    assert c.post("/agentmemory/session/start", headers=h,
                  json={"sessionId": "s-e", "project": "p"}).status_code == 409
    assert c.post("/agentmemory/forget", headers=h, json={"memoryId": "m-e"}).status_code == 404
    assert c.get("/agentmemory/memories/m-e", headers=h).status_code == 404
    assert c.get("/agentmemory/memories/m-c", headers=h).status_code == 200
    assert c.get("/agentmemory/sessions", headers=B("sbmcp_agent_bob",
                 **{"X-Brain-Agent-Scope": "alice-agents"})).status_code == 403
    assert c.post("/agentmemory/observe", headers=h, json={"sessionId": "s-old"}).status_code == 404


def test_reader_grant_reads_but_does_not_write(c, world):
    h = B("sbmcp_bob", **{"X-Brain-Agent-Scope": "alice-agents"})
    r = c.get("/agentmemory/sessions", headers=h)
    assert [s["id"] for s in r.json()["sessions"]] == ["s-e"]
    r = c.post("/agentmemory/smart-search", headers=h, json={"query": "q"})
    assert r.json()["echo"]["agentId"] == "alice-agents"
    w = c.post("/agentmemory/remember", headers=h, json={"content": "x"})
    assert w.status_code == 403 and w.headers["X-Error-Code"] == "scope.read_only"
    # default namespace of the same token is her own
    r = c.get("/agentmemory/sessions", headers=B("sbmcp_bob"))
    assert [s["id"] for s in r.json()["sessions"]] == ["s-c"]


def test_unnamespaced_endpoints_are_admin_only(c, world):
    r = c.post("/agentmemory/graph/query", headers=B("sbmcp_agent_bob"), json={})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "agent.admin_only"
    assert c.post("/agentmemory/graph/query", headers=B("sbmcp_all"), json={}).status_code == 200


def test_admin_sees_everything_unless_it_picks_a_namespace(c, world):
    r = c.get("/agentmemory/sessions", headers=B("sbmcp_all"))
    assert {s["id"] for s in r.json()["sessions"]} == {"s-e", "s-c", "s-old"}
    assert "agentId" not in dict(world.upstream[-1].url.params)
    r = c.get("/agentmemory/sessions?brain_scope=bob-agents", headers=B("sbmcp_all"))
    assert [s["id"] for s in r.json()["sessions"]] == ["s-c"]
    assert "brain_scope" not in dict(world.upstream[-1].url.params)


def test_policy_outage_fails_closed(c, world):
    def down(req):
        if req.url.host == "brain":
            raise httpx.ConnectError("down")
        return world.am(req)
    gateway.set_client(httpx.AsyncClient(transport=httpx.MockTransport(down)))
    assert c.get("/agentmemory/sessions", headers=B("sbmcp_agent_bob")).status_code == 503


def test_healthz_reflects_the_agentmemory_worker(c, world):
    r = c.get("/healthz")
    assert r.status_code == 200 and r.json()["agentmemory"] == "ok"
    world.worker_down = True          # engine up, worker missing: every route 404
    r = c.get("/healthz")
    assert r.status_code == 503 and r.json() == {"status": "degraded", "agentmemory": "livez 404"}


def test_healthz_upstream_unreachable(c, world):
    def boom(req):
        raise httpx.ConnectError("refused", request=req)
    gateway.set_client(httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    r = c.get("/healthz")
    assert r.status_code == 503 and r.json()["agentmemory"] == "ConnectError"


# Code review 2026-10-23 #13: the body was read whole into memory before the
# token was checked, so anyone reaching the port could exhaust the memory.
def test_body_is_not_read_before_authentication(c, world, monkeypatch):
    seen = []
    orig = gateway.policy

    async def spy(request):
        seen.append(hasattr(request, "_body"))
        return await orig(request)
    monkeypatch.setattr(gateway, "policy", spy)
    r = c.post("/agentmemory/remember", content=b'{"content": "x"}',
               headers={"Content-Type": "application/json"})
    assert r.status_code == 401
    assert seen == [False], "body read before the token was checked"


def test_oversized_body_is_refused(c, world, monkeypatch):
    monkeypatch.setattr(gateway, "MAX_BODY", 1024)
    big = json.dumps({"content": "x" * 4096}).encode()
    r = c.post("/agentmemory/remember", content=big,
               headers=B("sbmcp_agent_alice", **{"Content-Type": "application/json"}))
    assert r.status_code == 413
    assert not [u for u in world.upstream if u.url.path == "/agentmemory/remember"]
    # also without a Content-Length (chunked): the cap holds while streaming
    def gen():
        yield big[:600]
        yield big[600:]
    r = c.post("/agentmemory/remember", content=gen(),
               headers=B("sbmcp_agent_alice", **{"Content-Type": "application/json"}))
    assert r.status_code == 413
    ok = c.post("/agentmemory/remember", json={"content": "small"}, headers=B("sbmcp_agent_alice"))
    assert ok.status_code == 200


def test_session_owner_cached_only_when_found(monkeypatch):
    """A found session's owner is cached; a missing one is NOT (it may be created a moment later)."""
    import asyncio
    import gateway as g
    g._session_cache.clear()
    calls = []
    sessions = []

    async def fake_get(path, params):
        calls.append(path)
        return {"sessions": list(sessions)}
    monkeypatch.setattr(g, "_get_json", fake_get)

    assert asyncio.run(g._session_agent("s1")) == (False, None)
    assert asyncio.run(g._session_agent("s1")) == (False, None)
    assert len(calls) == 2                       # the miss was not cached
    sessions.append({"id": "s1", "agentId": "ns-a"})
    assert asyncio.run(g._session_agent("s1")) == (True, "ns-a")
    assert asyncio.run(g._session_agent("s1")) == (True, "ns-a")
    assert len(calls) == 3                       # the hit was
