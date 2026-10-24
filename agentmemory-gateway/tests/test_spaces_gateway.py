"""agentmemory gateway and work spaces (SPEC §50, PR 3).

mem0-api's policy lists `blocked`: the agent namespaces of work spaces the
caller is not in. The gateway refuses them by name, filters them out of
unfiltered lists, and closes the unfilterable wildcard endpoints while any
exist. X-Brain-Space travels to mem0-api only. Without work spaces nothing
changes (the rest of tests/ pins that).
"""
import pytest
from fastapi.testclient import TestClient

import gateway
import test_gateway as tg
from test_gateway import B

WAG = "w-7k2m9q4z-agents"
SPACE = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"

POL = {
    # an administrator / 'all' credential on an install that has a work space
    "sbmcp_all_ws": {"wildcard": True, "read": ["bob-agents", "alice-agents"],
                     "write": ["bob-agents", "alice-agents"], "default": None, "blocked": [WAG]},
    # a token bound to the space (or a member with X-Brain-Space)
    "sbmcp_ws_bob": {"wildcard": False, "read": [WAG], "write": [WAG], "default": WAG,
                     "space": SPACE},
    # bob's own token, outside the space
    "sbmcp_bob_out": {"wildcard": False, "read": ["bob-agents"], "write": ["bob-agents"],
                      "default": "bob-agents", "blocked": [WAG]},
}


@pytest.fixture
def world(monkeypatch):
    w = tg.World()
    w.sessions.append({"id": "s-w", "agentId": WAG, "project": "acme"})
    w.memories["m-w"] = {"id": "m-w", "agentId": WAG, "title": "W"}
    for k, v in POL.items():
        monkeypatch.setitem(tg.POLICIES, k, v)
    gateway.set_client(tg.httpx.AsyncClient(transport=tg.httpx.MockTransport(w.handler)))
    yield w
    gateway.set_client(None)


@pytest.fixture
def c(world):
    with TestClient(gateway.app) as cl:
        yield cl


def test_wildcard_never_reaches_a_work_namespace(c, world):
    h = B("sbmcp_all_ws")
    r = c.get("/agentmemory/sessions", headers=h)
    assert r.status_code == 200 and "s-w" not in [s["id"] for s in r.json()["sessions"]]
    assert {"s-e", "s-c"} <= {s["id"] for s in r.json()["sessions"]}
    r = c.get("/agentmemory/memories", headers=h)
    assert "m-w" not in [m["id"] for m in r.json()["memories"]] and r.json()["total"] == 2
    assert c.get("/agentmemory/memories/m-w", headers=h).status_code == 404
    assert c.get("/agentmemory/memories/m-e", headers=h).status_code == 200
    for bad in ({"X-Brain-Agent-Scope": WAG},):
        assert c.get("/agentmemory/sessions", headers={**h, **bad}).status_code == 403
    assert c.get(f"/agentmemory/sessions?agentId={WAG}", headers=h).status_code == 403
    r = c.post("/agentmemory/remember", headers=h, json={"content": "x", "agentId": WAG})
    assert r.status_code == 403
    r = c.post("/agentmemory/remember", headers=h, json={"content": "x", "agentId": "bob-agents"})
    assert r.status_code == 200 and r.json()["echo"]["agentId"] == "bob-agents"
    # unfilterable answers are closed while work spaces exist
    for path, body in (("/agentmemory/smart-search", {"query": "q"}),
                       ("/agentmemory/graph/query", {"q": "x"})):
        r = c.post(path, headers=h, json=body)
        assert r.status_code == 403 and r.headers["X-Error-Code"] == "agent.space_isolation"
    assert not [u for u in world.upstream if dict(u.url.params).get("agentId") == WAG]


def test_space_member_works_only_in_the_space_namespace(c, world):
    h = B("sbmcp_ws_bob")
    r = c.get("/agentmemory/sessions", headers=h)
    assert [s["id"] for s in r.json()["sessions"]] == ["s-w"]
    r = c.post("/agentmemory/remember", headers=h, json={"content": "x", "agentId": "bob-agents"})
    assert r.json()["echo"]["agentId"] == WAG
    assert c.get("/agentmemory/sessions", headers={**h, "X-Brain-Agent-Scope": "bob-agents"}
                 ).status_code == 403


def test_outside_the_space_the_namespace_is_refused(c, world):
    h = B("sbmcp_bob_out", **{"X-Brain-Agent-Scope": WAG})
    assert c.get("/agentmemory/sessions", headers=h).status_code == 403
    assert c.get("/agentmemory/memories/m-w", headers=B("sbmcp_bob_out")).status_code == 404


def test_x_brain_space_goes_to_mem0_api_only(c, world):
    c.get("/agentmemory/sessions", headers=B("sbmcp_ws_bob", **{"X-Brain-Space": SPACE}))
    assert world.policy_calls[-1].get("x-brain-space") == SPACE
    assert "x-brain-space" not in world.upstream[-1].headers
    # a different space is a different policy answer (not served from cache)
    n = len(world.policy_calls)
    c.get("/agentmemory/sessions", headers=B("sbmcp_ws_bob", **{"X-Brain-Space": "personal:bob"}))
    assert len(world.policy_calls) == n + 1


def test_healthz_untouched(c, world):
    assert c.get("/healthz").json() == {"status": "ok", "agentmemory": "ok"}
