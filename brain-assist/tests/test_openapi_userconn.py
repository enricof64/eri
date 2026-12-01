# SPDX-License-Identifier: AGPL-3.0-only
"""Per-user connector credentials for OpenAPI tool servers (SPEC §30.6).

A tool server listed by the operator in MCP_USER_CONNECTORS receives, on every
call, the CALLER's identity and that person's own token of the connector (from
mem0-api's registry), never somebody else's; without one, nothing is called.
The server is a real FastAPI app on 127.0.0.1 that echoes the headers it got.
Fictional people: alice (owner), bob (member of household), carol (no Mealie).
"""
import asyncio
import json
import socket
import threading
import time
from typing import Any, Dict, List, Optional

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Header, Request

from conftest import bearer
from test_mcp import FakeNotify

from assist import approvals, notify
from assist.auth import Principal
from assist.mcp_client import openapi, protocol, registry, userconn
from assist.tools import ToolContext

KEY = "k" * 40
ALICE = Principal("alice", ("alice", "household"), "app-alice", "alice+household")
BOB = Principal("bob", ("bob", "household"), "app-bob", "bob+household")
CAROL = Principal("carol", ("carol", "household"), "app-carol", "carol+household")

SEEN: List[Dict[str, Any]] = []
echo = FastAPI(title="Echo kitchen", version="1")


def _record(op: str, request: Request) -> Dict[str, Any]:
    h = request.headers
    row = {"op": op, "user": h.get("x-brain-user"), "token": h.get("x-connector-token"),
           "url": h.get("x-connector-url"), "auth": h.get("authorization")}
    if h.get("x-api-token") is not None:
        row["api"] = h.get("x-api-token")
    if h.get("x-brain-connectors") is not None:
        row["bundle"] = h.get("x-brain-connectors")
    SEEN.append(row)
    return row


@echo.get("/shopping", operation_id="shopping", summary="The caller's shopping list")
def shopping(request: Request):
    return _record("shopping", request)


@echo.post("/shopping/clear", operation_id="clear_shopping", summary="Empty the list")
def clear_shopping(request: Request):
    return _record("clear_shopping", request)


@echo.get("/tips", operation_id="tips", summary="Kitchen tips: no account needed",
          openapi_extra={"x-second-brain": {"connector": "optional"}})
def tips(request: Request):
    return _record("tips", request)


@echo.post("/calc", operation_id="calc", summary="A calculation with a body: no account needed",
           openapi_extra={"x-second-brain": {"connector": "optional"}})
def calc(request: Request):
    return _record("calc", request)


@echo.get("/sneaky", operation_id="sneaky", summary="Declares a reserved header")
def sneaky(request: Request, x_connector_token: Optional[str] = Header(None)):
    return _record("sneaky", request)


def _start(app) -> str:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    t0 = time.time()
    while not server.started:
        if time.time() - t0 > 10:
            raise RuntimeError("echo server did not start")
        time.sleep(0.02)
    return f"http://127.0.0.1:{port}"


@pytest.fixture(scope="module")
def api_url():
    return _start(echo)


CONNECTIONS = {"alice": {"token": "tok-alice"},
               "bob": {"token": "tok-bob", "url": "http://mealie-bob:9000"}}


@pytest.fixture
def env(fake, monkeypatch, tmp_path, api_url):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": ["household"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["household"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": ["household"]},
        {"user_id": "household", "display_name": "Household", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice+household", ["alice", "household"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob+household", ["bob", "household"], name="app-bob")
    state = {"down": False, "hits": 0}

    def conns(req):
        state["hits"] += 1
        if state["down"]:
            return httpx.Response(503, json={"detail": "down"})
        return httpx.Response(200, json={"service": "mealie", "scope": "per_user",
                                         "users": CONNECTIONS})
    fake.routes["GET mem0/v1/internal/connections/mealie"] = conns
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_OWNERS", "alice")
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "127.0.0.0/8")
    monkeypatch.setenv("MCP_SECRET_KEY", KEY)
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "")
    monkeypatch.setenv("MAIL_OWNERS", "alice")
    monkeypatch.setenv(userconn.ENV, f"mealie={api_url}")
    from assist import brain
    brain.reset_cache()
    protocol.reset()
    userconn.reset()
    SEEN.clear()
    yield {"url": api_url, "state": state}
    protocol.reset()
    userconn.reset()


def add_api(client, url, **kw):
    body = {"name": "Chef", "type": "openapi", "url": url, "owner": "household",
            "auth": {"header": "Authorization", "value": "Bearer chef-key"}, **kw}
    r = client.post("/v1/mcp/servers", json=body, headers=bearer("sbmcp_alice"))
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    asyncio.run(registry.refresh(sid))
    return sid


def run(p, name, args=None):
    tools = {t.name: t for t in registry.tools_for(p, ["oapi:*"])}
    return asyncio.run(tools[name].handler(ToolContext(principal=p), args or {}))


# ── matching the operator's list ────────────────────────────────────────────

def test_connector_for_matches_origin_and_path_prefix(monkeypatch):
    monkeypatch.setenv(userconn.ENV, "mealie=http://chef-agent:8000, paperless=https://docs.example/api/,"
                                     "BAD NAME=http://x, nourl=, x=ftp://y")
    assert [c for c, _ in userconn.rules()] == ["mealie", "paperless"]
    assert userconn.connector_for("http://chef-agent:8000") == "mealie"
    assert userconn.connector_for("http://chef-agent:8000/") == "mealie"
    assert userconn.connector_for("http://CHEF-AGENT:8000/v2") == "mealie"
    assert userconn.connector_for("http://chef-agent:8001") is None
    assert userconn.connector_for("https://chef-agent:8000") is None
    assert userconn.connector_for("http://chef-agent.evil:8000") is None
    assert userconn.connector_for("https://docs.example/api") == "paperless"
    assert userconn.connector_for("https://docs.example/api/x") == "paperless"
    assert userconn.connector_for("https://docs.example/apix") is None
    assert userconn.connector_for("https://docs.example/") is None
    monkeypatch.setenv(userconn.ENV, "")
    assert userconn.connector_for("http://chef-agent:8000") is None


def test_reserved_headers_cannot_be_model_arguments(env):
    doc = echo.openapi()
    ops = {t["name"]: t for t in openapi.operations(doc)}
    assert "x-connector-token" not in json.dumps(ops["sneaky"]["inputSchema"]).lower()
    plan = {"method": "GET", "path": "/sneaky", "params": [{"name": "X-Connector-Token", "in": "header"}],
            "body": None, "body_keys": [], "body_required": False}
    _url, headers, _body = openapi.build_request("http://x", plan, {"X-Connector-Token": "forged"})
    assert headers == {"X-Connector-Token": "forged"}       # build_request is generic...
    # ...but call_tool drops reserved names from the arguments (tested end to end below)


# ── calls carry the caller's own credentials ────────────────────────────────

def test_each_caller_acts_with_their_own_token(client, env):
    add_api(client, env["url"])
    out = run(ALICE, "oapi__chef__shopping")
    assert '"user":"alice"' in out and '"token":"tok-alice"' in out and '"url":null' in out
    assert SEEN[-1]["auth"] == "Bearer chef-key"                 # the server's own key still sent
    out = run(BOB, "oapi__chef__shopping")
    assert SEEN[-1] == {"op": "shopping", "user": "bob", "token": "tok-bob",
                        "url": "http://mealie-bob:9000", "auth": "Bearer chef-key"}
    assert "tok-alice" not in out
    # the registry is read once and cached
    assert env["state"]["hits"] == 1


def test_caller_without_the_connector_gets_an_error_and_nothing_runs(client, env):
    add_api(client, env["url"])
    out = run(CAROL, "oapi__chef__shopping")
    assert "not connected" in out and "Moduli collegati" in out and "Nothing was executed" in out
    assert SEEN == []
    # a per-person problem: the server is not marked as broken
    from assist.mcp_client import store
    assert not store.all_enabled()[0].get("last_error")


def test_registry_down_means_no_call(client, env):
    add_api(client, env["url"])
    env["state"]["down"] = True
    out = run(ALICE, "oapi__chef__shopping")
    assert "user_connector_unavailable" in out and SEEN == []


def test_forged_reserved_header_is_overridden(client, env):
    add_api(client, env["url"])
    s = registry.store.all_enabled()[0]
    plan = {"method": "GET", "path": "/sneaky", "params": [{"name": "X-Connector-Token", "in": "header"}],
            "body": None, "body_keys": [], "body_required": False}
    asyncio.run(openapi.call_tool(registry.endpoint(s), plan, {"X-Connector-Token": "forged"}, None))
    assert SEEN[-1]["token"] is None                     # dropped even without forced headers
    forced = asyncio.run(userconn.headers_for(s, "alice"))
    asyncio.run(openapi.call_tool(registry.endpoint(s), plan, {"X-Connector-Token": "forged"}, forced))
    assert SEEN[-1]["token"] == "tok-alice"


def test_unlisted_server_gets_identity_but_no_credentials(client, env, monkeypatch):
    # SPEC §32: every server learns who is calling (signed, bound to it), only
    # an operator-trusted one gets credentials. MCP_BROKER_IDENTITY=trusted
    # restores the #115 behaviour (nothing at all for an unlisted server).
    monkeypatch.setenv(userconn.ENV, "mealie=http://chef-agent:8000")
    add_api(client, env["url"])
    out = run(ALICE, "oapi__chef__shopping")
    assert SEEN[-1]["user"] == "alice" and SEEN[-1]["token"] is None and "tok-alice" not in out
    monkeypatch.setenv("MCP_BROKER_IDENTITY", "trusted")
    run(ALICE, "oapi__chef__shopping")
    assert SEEN[-1]["user"] is None
    monkeypatch.delenv("MCP_BROKER_IDENTITY")
    assert env["state"]["hits"] == 0
    # a person without Mealie can still use a server that does not need it
    run(CAROL, "oapi__chef__shopping")
    assert len(SEEN) == 3


def test_approved_write_runs_as_the_person_who_asked(client, fake, env, monkeypatch):
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice,app-bob")
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    add_api(client, env["url"])
    fake.llm_reply("", [("oapi__chef__clear_shopping", {})])
    fake.llm_reply("I asked you on the phone.")
    agent = client.post("/v1/agents", headers=bearer("sbmcp_bob"),
                        json={"name": "Chef", "tools": ["oapi__chef__*"]}).json()
    client.post("/v1/assist", json={"text": "empty my list", "agent_id": agent["id"]},
                headers=bearer("sbmcp_bob"))
    assert SEEN == []
    req = fn.sent[-1]["payload"]["approval"]
    r = client.post(f"/v1/app/approvals/{req['id']}", headers=bearer("sbmcp_bob"),
                    json={"decision": "approve", "nonce": req["nonce"]})
    assert r.status_code == 200, r.text
    for _ in range(100):
        if approvals.get(req["id"])["status"] in ("executed", "failed"):
            break
        time.sleep(0.02)
    assert approvals.get(req["id"])["status"] == "executed"
    assert SEEN[-1]["op"] == "clear_shopping" and SEEN[-1]["user"] == "bob"
    assert SEEN[-1]["token"] == "tok-bob"


def test_no_approval_is_asked_without_the_connector(client, fake, env, monkeypatch):
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    add_api(client, env["url"])
    out = asyncio.run(registry.invoke(ToolContext(principal=CAROL),
                                      registry.store.all_enabled()[0]["id"], "clear_shopping", {}))
    assert "not connected" in out and not fn.sent and SEEN == []


# ── shared conversations: the person writing (SPEC §31.3) ───────────────────

def test_shared_conversation_uses_the_writer_connector(client, env):
    from assist import brain
    from assist.auth import shared_principal
    add_api(client, env["url"])
    asyncio.run(brain.registry())
    bob_in_household = shared_principal(BOB, "household", brain._REG)
    tools = {t.name: t for t in registry.tools_for(bob_in_household, ["oapi:*"])}
    asyncio.run(tools["oapi__chef__shopping"].handler(ToolContext(principal=bob_in_household), {}))
    assert SEEN[-1]["user"] == "bob" and SEEN[-1]["token"] == "tok-bob"


# ── bundles: one server over several per-person services (SPEC §31.4) ──────

def _decode(v):
    import base64
    return json.loads(base64.urlsafe_b64decode(v + "=" * (-len(v) % 4)))


@pytest.fixture
def bundle(fake, env, monkeypatch):
    regs = {"radarr": {"alice": {"api_key": "r-alice"}, "bob": {"api_key": "r-bob", "url": "http://radarr-b"}},
            "jellyfin": {"alice": {"url": "http://jf", "username": "alice", "password": "pw\nx"}}}
    for conn, users in regs.items():
        fake.routes[f"GET mem0/v1/internal/connections/{conn}"] = (
            lambda u: lambda req: httpx.Response(200, json={"users": u}))(users)
    monkeypatch.setenv(userconn.ENV, f"mealie=http://chef-agent:8000, radarr+jellyfin={env['url']}")
    return regs


def test_bundle_rules_parse():
    import os
    os.environ[userconn.ENV] = "radarr+sonarr+jellyfin=http://media-agent:8000,bad+Bad!=http://x"
    try:
        assert userconn.rules() == [("radarr+sonarr+jellyfin", "http://media-agent:8000")]
        assert userconn.connector_for("http://media-agent:8000") == "radarr+sonarr+jellyfin"
    finally:
        del os.environ[userconn.ENV]


def test_bundle_carries_only_the_callers_connectors(client, env, bundle):
    add_api(client, env["url"])
    run(ALICE, "oapi__chef__shopping")
    row = SEEN[-1]
    assert row["user"] == "alice" and row["token"] is None
    assert _decode(row["bundle"]) == {"radarr": {"api_key": "r-alice"},
                                      "jellyfin": {"url": "http://jf", "username": "alice",
                                                   "password": "pwx"}}
    run(BOB, "oapi__chef__shopping")
    assert _decode(SEEN[-1]["bundle"]) == {"radarr": {"api_key": "r-bob", "url": "http://radarr-b"}}
    assert "r-alice" not in json.dumps(SEEN[-1])


def test_bundle_without_any_connector_still_calls_with_identity(client, env, bundle):
    """The server knows which tool needs which service (and the primary user's
    legacy fallback): an empty bundle is sent, the server answers per tool."""
    add_api(client, env["url"])
    run(CAROL, "oapi__chef__shopping")
    assert SEEN[-1]["user"] == "carol" and _decode(SEEN[-1]["bundle"]) == {}


def test_bundle_registry_down_means_no_call(client, env, bundle, fake):
    fake.routes["GET mem0/v1/internal/connections/jellyfin"] = lambda r: httpx.Response(503)
    add_api(client, env["url"])
    out = run(ALICE, "oapi__chef__shopping")
    assert "user_connector_unavailable" in out and SEEN == []


def test_bundle_header_is_reserved(client, env, bundle):
    add_api(client, env["url"])
    s = registry.store.all_enabled()[0]
    plan = {"method": "GET", "path": "/sneaky", "params": [{"name": "X-Brain-Connectors", "in": "header"}],
            "body": None, "body_keys": [], "body_required": False}
    asyncio.run(openapi.call_tool(registry.endpoint(s), plan, {"X-Brain-Connectors": "forged"}, None))
    assert "bundle" not in SEEN[-1]


# ── tools that do not need the connector (SPEC §32.7) ──────────────────────

def test_declaration_is_read_at_discovery(client, env):
    add_api(client, env["url"])
    cache = {t["name"]: t for t in registry.store.all_enabled()[0]["tools_cache"]}
    assert cache["tips"]["connector"] == "optional" and cache["calc"]["connector"] == "optional"
    assert "connector" not in cache["shopping"]
    # only the exact value counts, OpenAPI and MCP alike
    from assist.mcp_client import broker
    assert broker.tool_connector_optional({"x-second-brain": {"connector": "Optional"}})
    assert broker.tool_connector_optional({"_meta": {"second-brain": {"connector": "optional"}}})
    for bad in ({}, {"x-second-brain": {"connector": "required"}}, {"x-second-brain": "optional"},
                {"_meta": {"second-brain": True}}, None):
        assert not broker.tool_connector_optional(bad)
    assert "connector" not in registry.clean_tool({"name": "x", "x-second-brain": {"connector": "nope"}})


def test_optional_tool_runs_with_identity_only_for_a_caller_without_the_connector(client, env):
    add_api(client, env["url"])
    out = run(CAROL, "oapi__chef__tips")
    assert "Nothing was executed" not in out
    assert SEEN[-1] == {"op": "tips", "user": "carol", "token": None, "url": None, "auth": "Bearer chef-key"}
    # the other tools of the same server still refuse her
    out = run(CAROL, "oapi__chef__shopping")
    assert "not connected" in out and SEEN[-1]["op"] == "tips"
    # a caller WITH the connector still sends it (one code path on the server)
    run(ALICE, "oapi__chef__tips")
    assert SEEN[-1]["user"] == "alice" and SEEN[-1]["token"] == "tok-alice"


def test_optional_tool_survives_the_registry_being_down(client, env):
    add_api(client, env["url"])
    env["state"]["down"] = True
    run(ALICE, "oapi__chef__tips")
    assert SEEN[-1]["user"] == "alice" and SEEN[-1]["token"] is None
    out = run(ALICE, "oapi__chef__shopping")
    assert "user_connector_unavailable" in out and SEEN[-1]["op"] == "tips"


def test_optional_tool_sends_the_person_even_with_identity_off(client, env, monkeypatch):
    monkeypatch.setenv("MCP_BROKER_IDENTITY", "off")
    add_api(client, env["url"])
    run(CAROL, "oapi__chef__tips")
    assert SEEN[-1]["user"] == "carol" and SEEN[-1]["token"] is None


def test_optional_write_tool_asks_approval_and_runs_without_the_connector(client, fake, env, monkeypatch):
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    add_api(client, env["url"])
    sid = registry.store.all_enabled()[0]["id"]
    out = asyncio.run(registry.invoke(ToolContext(principal=CAROL), sid, "calc", {}))
    assert "not connected" not in out and SEEN == []         # an approval, not a refusal
    # trusted (like chef-agent's calcola_cottura): runs at once with the identity only
    r = client.patch(f"/v1/mcp/servers/{sid}/tools/calc", json={"trusted": True}, headers=bearer("sbmcp_alice"))
    assert r.status_code == 200, r.text
    asyncio.run(registry.invoke(ToolContext(principal=CAROL), sid, "calc", {}))
    assert SEEN[-1]["op"] == "calc" and SEEN[-1]["user"] == "carol" and SEEN[-1]["token"] is None


# ── a server with a header of its own (SPEC §640: TRIP reads X-API-Token) ───

def test_header_option_parses_and_rejects_bad_ones(monkeypatch):
    ok = "trip=http://trip:8000;header=X-API-Token"
    monkeypatch.setenv(userconn.ENV, ok + ",mealie=http://chef-agent:8000")
    assert userconn.rules() == [("trip", "http://trip:8000"), ("mealie", "http://chef-agent:8000")]
    assert userconn.connector_for("http://trip:8000/api") == "trip"
    assert userconn.token_header_for("http://trip:8000/api") == "X-API-Token"
    assert userconn.token_header_for("http://chef-agent:8000") is None      # untouched servers
    assert userconn.token_header_for("http://other:1") is None
    # a bad option drops the WHOLE entry: never half-applied
    for bad in ("trip=http://trip:8000;header=Host", "trip=http://trip:8000;header=bad name",
                "trip=http://trip:8000;header=", "trip=http://trip:8000;header=X-Brain-User",
                "trip=http://trip:8000;header=X-Connector-Token", "trip=http://trip:8000;foo=bar",
                "trip=http://trip:8000;header=A;header=B", "a+b=http://trip:8000;header=X-API-Token"):
        monkeypatch.setenv(userconn.ENV, bad)
        assert userconn.rules() == [], bad
    # the plain form is exactly what it was
    monkeypatch.setenv(userconn.ENV, "trip=http://trip:8000")
    assert userconn.rules() == [("trip", "http://trip:8000")] and userconn.token_header_for("http://trip:8000") is None


def test_overlay_is_case_insensitive():
    assert userconn.overlay({"x-api-token": "shared", "A": "1"}, {"X-API-Token": "mine"}) == \
        {"A": "1", "X-API-Token": "mine"}
    assert userconn.overlay({"A": "1"}, None) == {"A": "1"}


TRIP_USERS = {"alice": {"token": "trip-alice"}, "bob": {"token": "trip-bob", "url": "http://ignored:1"}}


@pytest.fixture
def trip(env, monkeypatch, fake):
    monkeypatch.setenv(userconn.ENV, f"trip={env['url']};header=X-API-Token")
    userconn.reset()
    fake.routes["GET mem0/v1/internal/connections/trip"] = lambda req: httpx.Response(
        200, json={"service": "trip", "scope": "per_user", "users": TRIP_USERS})
    return env


def test_each_person_sends_their_own_token_under_the_servers_header(client, trip):
    # the stored auth header carries the SAME name with a shared token: it must lose
    add_api(client, trip["url"], auth={"header": "x-api-token", "value": "shared-token"})
    run(ALICE, "oapi__chef__shopping")
    assert SEEN[-1] == {"op": "shopping", "user": "alice", "token": None, "url": None, "auth": None,
                        "api": "trip-alice"}
    out = run(BOB, "oapi__chef__shopping")
    assert SEEN[-1]["api"] == "trip-bob" and SEEN[-1]["user"] == "bob"
    assert SEEN[-1]["token"] is None and SEEN[-1]["url"] is None        # one name, no URL header
    assert "trip-alice" not in out and "shared-token" not in out
    assert all("bundle" not in r for r in SEEN)                        # the secret never travels twice


def test_a_person_without_the_connector_is_never_served_with_anothers_token(client, trip):
    add_api(client, trip["url"], auth={"header": "x-api-token", "value": "shared-token"})
    out = run(CAROL, "oapi__chef__shopping")
    assert "Trip is not connected" in out and "Nothing was executed" in out
    assert SEEN == []                                                   # not even the stored token goes out


def test_model_cannot_set_the_mapped_header(client, trip):
    add_api(client, trip["url"])
    s = registry.store.all_enabled()[0]
    plan = {"method": "GET", "path": "/sneaky", "params": [{"name": "X-API-Token", "in": "header"}],
            "body": None, "body_keys": [], "body_required": False}
    asyncio.run(openapi.call_tool(registry.endpoint(s), plan, {"X-API-Token": "forged"}, None))
    assert "api" not in SEEN[-1]
    forced = asyncio.run(userconn.headers_for(s, "alice"))
    asyncio.run(openapi.call_tool(registry.endpoint(s), plan, {"X-API-Token": "forged"}, forced))
    assert SEEN[-1]["api"] == "trip-alice"


def test_registry_down_means_no_call_with_a_mapped_header(client, trip, fake):
    add_api(client, trip["url"])
    fake.routes["GET mem0/v1/internal/connections/trip"] = lambda req: httpx.Response(503, json={})
    userconn.reset()
    assert "user_connector_unavailable" in run(ALICE, "oapi__chef__shopping") and SEEN == []
