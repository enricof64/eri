# SPDX-License-Identifier: MPL-2.0
"""The point of the merge: one process, several listeners, each with ITS OWN tools and ITS OWN auth.

Servers are built exactly as `python -m eri_mcp` builds them (`build_all`) and driven through Starlette's
TestClient over the real MCP streamable-HTTP app; every outgoing call goes through httpx.MockTransport.
"""
import hashlib
import json
import os
import sys

import httpx
import pytest
from starlette.testclient import TestClient

from eri_mcp import __main__ as run, config, gating

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ACCEPT = {"Accept": "application/json, text/event-stream"}
_Real = httpx.AsyncClient

FULL, NARROWED, OTHER = "tok-alice-full", "tok-alice-narrowed", "tok-nobody"


def _backend(request: httpx.Request) -> httpx.Response:
    if request.url.path != "/v1/mcp-tokens/verify":
        return httpx.Response(404, json={"detail": "unexpected"})
    h = json.loads(request.content)["token_hash"]
    base = {"valid": True, "name": "t", "user_scope": "alice", "allowed_scopes": ["alice"], "primary": "alice"}
    if h == hashlib.sha256(FULL.encode()).hexdigest():
        return httpx.Response(200, json=base)
    if h == hashlib.sha256(NARROWED.encode()).hexdigest():          # SPEC §65: bound to one project
        return httpx.Response(200, json=dict(base, space_id="s1", project_id="p1"))
    return httpx.Response(200, json={"valid": False})


def _snapshot(name):
    with open(os.path.join(ROOT, name, "tests", "tool_names.snapshot.txt"), encoding="utf-8") as f:
        return {ln.strip() for ln in f if ln.strip()}


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setenv("ERI_BRAIN_API_URL", "http://eri-brain-api.test")
    monkeypatch.setenv("BRAIN_DEFAULT_USER", "alice")
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: _Real(*a, **{**kw, "transport": httpx.MockTransport(_backend)}))
    for n in ("brain_auth", "brain_oauth", "mcp_factory", "eri_mcp_brain_server", "eri_mcp_coding_server"):
        sys.modules.pop(n, None)
    for k in ("ERI_MODULES", "AUTH_MODE", "MCP_ENDPOINTS", "MCP_SERVER_NAME", "MCP_OAUTH"):
        monkeypatch.delenv(k, raising=False)
    yield monkeypatch
    for n in ("brain_auth", "brain_oauth", "mcp_factory", "eri_mcp_brain_server", "eri_mcp_coding_server"):
        sys.modules.pop(n, None)


def _clients(env_map=None):
    ls, _ = config.listeners(env_map)
    servers = run.build_all(ls, gating.enabled_fn(env_map))
    return ls, {i: TestClient(s.http_app(path="/mcp", json_response=True, stateless_http=True), base_url="http://localhost")
                for i, s in servers.items()}


def _rpc(c, method, params=None, token=FULL, rid=1):
    h = dict(ACCEPT)
    if token:
        h["Authorization"] = f"Bearer {token}"
    return c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})


def _tools(c, token=FULL):
    r = _rpc(c, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}, token)
    assert r.status_code == 200, r.text
    r = _rpc(c, "tools/list", token=token, rid=2)
    assert r.status_code == 200, r.text
    return {t["name"] for t in r.json()["result"]["tools"]}


def test_two_listeners_two_toolsets_in_one_process(env):
    ls, cl = _clients()
    with cl["brain"] as brain, cl["coding"] as coding:
        b, c = _tools(brain), _tools(coding)
    assert b >= _snapshot("eri-brain-mcp") and c >= _snapshot("eri-coding-mcp")      # nothing disappeared
    assert not (b & c)                                                               # no collision, no leakage
    assert "how_this_brain_works" in b and "how_this_works" in c


def test_a_narrowed_token_is_refused_by_the_brain_listener_and_accepted_by_the_coding_one(env):
    ls, cl = _clients()
    with cl["brain"] as brain, cl["coding"] as coding:
        assert _rpc(brain, "tools/list", token=NARROWED).status_code == 401
        assert _rpc(coding, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                           "clientInfo": {"name": "t", "version": "0"}}, token=NARROWED).status_code == 200
        for c in (brain, coding):
            assert _rpc(c, "tools/list", token=None).status_code == 401
            assert _rpc(c, "tools/list", token=OTHER).status_code == 401


def test_the_servers_keep_their_own_names(env):
    ls, _ = config.listeners({})
    servers = run.build_all(ls, None)
    assert {i: s.name for i, s in servers.items()} == {"brain": "second-brain", "coding": "eri-coding"}


def test_one_endpoint_never_imports_the_other_server(env):
    env.setenv("MCP_ENDPOINTS", "brain")
    ls, cl = _clients()
    assert "eri_mcp_coding_server" not in sys.modules and set(cl) == {"brain"}
    with cl["brain"] as brain:
        assert "how_this_works" not in _tools(brain)


def test_bearer_and_oauth_listeners_of_one_server_side_by_side(env):
    for k, v in {"OIDC_ISSUER": "https://id.example", "OIDC_CLIENT_ID": "cid", "OIDC_CLIENT_SECRET": "s",
                 "OIDC_AUTHORIZATION_ENDPOINT": "https://id.example/authorize",
                 "OIDC_TOKEN_ENDPOINT": "https://id.example/token", "OIDC_JWKS_URI": "https://id.example/jwks",
                 "BRAIN_MCP_PUBLIC_URL": "https://brain.example", "MCP_ENDPOINTS": "brain",
                 "MCP_OAUTH_MODE": "oidc-direct"}.items():
        env.setenv(k, v)
    ls, cl = _clients()
    assert [x.id for x in ls] == ["brain", "brain-oauth"]
    with cl["brain"] as bearer, cl["brain-oauth"] as oauth:
        assert _tools(bearer) >= _snapshot("eri-brain-mcp")                      # a dashboard token works here
        assert _rpc(oauth, "tools/list", token=FULL).status_code == 401         # but is not an OIDC JWT there
        meta = oauth.get("/.well-known/oauth-authorization-server")
        assert meta.status_code == 200 and meta.json()["issuer"] == "https://brain.example"
        assert bearer.get("/.well-known/oauth-authorization-server").status_code == 404


def test_without_eri_modules_every_tool_is_advertised_and_with_memory_the_optional_ones_are_not(env):
    _, cl = _clients()
    with cl["brain"] as brain, cl["coding"] as coding:
        full_b, full_c = _tools(brain), _tools(coding)
    for k in ("brain_auth", "brain_oauth", "mcp_factory", "eri_mcp_brain_server", "eri_mcp_coding_server"):
        sys.modules.pop(k, None)
    e = {"ERI_MODULES": "memory"}
    _, cl = _clients(e)
    with cl["brain"] as brain, cl["coding"] as coding:
        mem_b, mem_c = _tools(brain), _tools(coding)
    gone_b, gone_c = full_b - mem_b, full_c - mem_c
    assert {"list_tasks", "create_task", "list_contacts", "create_reminder", "search_knowledge", "save_note",
            "list_projects", "where_am_i"} <= gone_b
    assert {"list_tickets", "create_ticket", "claim_ticket", "wait_approval", "work_context"} <= gone_c
    # what the memory profile is for stays
    assert {"add_memory", "search_memories", "ask_brain", "search_documents", "get_document", "add_journal_entry",
            "how_this_brain_works"} <= mem_b
    assert {"log_coding_session", "recall_coding_sessions", "query_graph", "how_this_works"} <= mem_c
    # naming a module brings its tools back
    for k in ("brain_auth", "brain_oauth", "mcp_factory", "eri_mcp_brain_server", "eri_mcp_coding_server"):
        sys.modules.pop(k, None)
    _, cl = _clients({"ERI_MODULES": "memory,tasks"})
    with cl["brain"] as brain:
        assert {"list_tasks", "create_task"} <= _tools(brain)


def test_two_oidc_fronts_in_one_process_each_serve_their_own_issuer(env):
    """The default OAuth mode is `oidc` (OAuthProxy). Two of them in one process must not share state: each announces
    its own public URL and has its own client registry."""
    try:                                            # fastmcp 3.4.x (the CI lock) cannot even import it here; the image's 4.x can
        from fastmcp.server.auth import OAuthProxy  # noqa: F401
    except TypeError:
        pytest.skip("OAuthProxy is not importable with the installed fastmcp")
    for k, v in {"OIDC_ISSUER": "https://id.example", "OIDC_CLIENT_ID": "cid", "OIDC_CLIENT_SECRET": "s",
                 "OIDC_AUTHORIZATION_ENDPOINT": "https://id.example/authorize",
                 "OIDC_TOKEN_ENDPOINT": "https://id.example/token", "OIDC_JWKS_URI": "https://id.example/jwks",
                 "BRAIN_MCP_PUBLIC_URL": "https://brain.example", "CODING_MCP_PUBLIC_URL": "https://code.example"}.items():
        env.setenv(k, v)
    ls, cl = _clients()
    assert [x.id for x in ls] == ["brain", "coding", "brain-oauth", "coding-oauth"]
    metas = {}
    with cl["brain-oauth"] as b, cl["coding-oauth"] as c:
        for name, client in (("brain", b), ("coding", c)):
            r = client.get("/.well-known/oauth-authorization-server")
            assert r.status_code == 200, r.text
            metas[name] = r.json()
        assert metas["brain"]["issuer"].rstrip("/") == "https://brain.example"
        assert metas["coding"]["issuer"].rstrip("/") == "https://code.example"
        assert b.post("/mcp", json={}).status_code == 401 and c.post("/mcp", json={}).status_code == 401
