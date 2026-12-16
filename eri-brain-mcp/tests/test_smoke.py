# SPDX-License-Identifier: MPL-2.0
"""Smoke test of the brain MCP server over its real HTTP app.

The server is built as in production (AUTH_MODE=bearer, BrainTokenVerifier)
and driven through Starlette's TestClient with the MCP streamable-HTTP
protocol: no token → 401; a valid token → the tool list, and one read-only
tool (`search_memories`) answered by a mocked eri-brain-api. Every outgoing HTTP
call (token verification, eri-brain-api) goes through httpx.MockTransport: no
network, fictional people only.
"""
import importlib.util
import json
import os
import sys

import httpx
import pytest
from starlette.testclient import TestClient

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "shared"))

GOOD = "tok-alice-test"
ACCEPT = {"Accept": "application/json, text/event-stream"}
_RealAsyncClient = httpx.AsyncClient


def _backend(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/v1/mcp-tokens/verify":
        import hashlib
        ok = json.loads(request.content)["token_hash"] == hashlib.sha256(GOOD.encode()).hexdigest()
        return httpx.Response(200, json={"valid": ok, "name": "test-client", "user_scope": "alice",
                                         "allowed_scopes": ["alice"], "primary": "alice"} if ok
                              else {"valid": False})
    if path == "/v1/users/":
        return httpx.Response(200, json={"results": [{"user_id": "alice", "memberships": []}]})
    if path == "/v1/memories/search/":
        body = json.loads(request.content)
        assert body["user_id"] == "alice"
        return httpx.Response(200, json={"results": [
            {"id": "m1", "memory": "Alice prefers green tea", "score": 0.91,
             "created_at": "2026-01-02T10:00:00", "metadata": {"tags": ["drinks"]}}]})
    if path == "/v1/document":
        # synthetic long document: 100 chunks of 800 chars = 80,000+ chars
        return httpx.Response(200, json={"title": "Synthetic terms", "source": "paperless",
            "chunks": [{"text": f"{i:03d}" + "x" * 797} for i in range(100)]})
    if path == "/v1/search":
        return httpx.Response(200, json={"results": [
            {"source": "paperless", "title": "Synthetic terms", "score": 0.9, "doc_id": "d1",
             "text": "y" * 800}]})
    return httpx.Response(404, json={"detail": f"unexpected {path}"})


@pytest.fixture(scope="module")
def client():
    mp = pytest.MonkeyPatch()
    mp.setenv("AUTH_MODE", "bearer")
    mp.setenv("ERI_BRAIN_API_URL", "http://eri-brain-api.test")
    mp.setenv("BRAIN_DEFAULT_USER", "alice")
    mp.setattr(httpx, "AsyncClient",
               lambda *a, **kw: _RealAsyncClient(*a, **{**kw, "transport": httpx.MockTransport(_backend)}))
    for name in ("brain_auth", "brain_oauth"):
        sys.modules.pop(name, None)
    spec = importlib.util.spec_from_file_location("mem0_mcp_smoke", os.path.join(ROOT, "eri-brain-mcp", "server.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    app = mod.mcp.http_app(path="/mcp", json_response=True, stateless_http=True)
    with TestClient(app, base_url="http://localhost") as c:
        yield c
    mp.undo()
    for name in ("brain_auth", "brain_oauth"):
        sys.modules.pop(name, None)


def _rpc(client, method, params=None, token=GOOD, rid=1):
    headers = dict(ACCEPT)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return client.post("/mcp", headers=headers,
                       json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})


def _init(client):
    r = _rpc(client, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "smoke", "version": "0"}})
    assert r.status_code == 200, r.text
    return r


def test_no_token_is_refused(client):
    assert _rpc(client, "tools/list", token=None).status_code == 401
    assert _rpc(client, "tools/list", token="wrong").status_code == 401


def test_tool_list_is_served(client):
    _init(client)
    r = _rpc(client, "tools/list", rid=2)
    assert r.status_code == 200, r.text
    names = {t["name"] for t in r.json()["result"]["tools"]}
    assert {"search_memories", "add_memory", "search_documents", "how_this_brain_works"} <= names


def test_read_only_tool_with_mocked_backend(client):
    _init(client)
    r = _rpc(client, "tools/call", {"name": "search_memories",
                                    "arguments": {"query": "tea", "include_shared": False}}, rid=3)
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert not res.get("isError"), res
    text = res["content"][0]["text"]
    assert "Alice prefers green tea" in text and "#drinks" in text


def _call(client, name, args, rid):
    _init(client)
    r = _rpc(client, "tools/call", {"name": name, "arguments": args}, rid=rid)
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert not res.get("isError"), res
    return res["content"][0]["text"]


def test_get_document_paginates_until_complete(client):
    first = _call(client, "get_document", {"doc_id": "d1"}, 10)
    assert "[document length: 80" in first          # total always in the header
    assert "[TRUNCATED: showing chars 0-20000 of 80" in first
    assert 'offset=20000' in first
    got = first
    off = 20000
    for k in range(6):
        page = _call(client, "get_document", {"doc_id": "d1", "offset": off}, 11 + k)
        got += page
        if "[TRUNCATED" not in page:
            assert "[END OF DOCUMENT" in page
            break
        off += 20000
    else:
        raise AssertionError("never finished")
    assert "099" in got                              # the last chunk is reachable


def test_get_document_max_chars_is_capped_and_offset_past_end(client):
    big = _call(client, "get_document", {"doc_id": "d1", "max_chars": 10**9}, 20)
    assert "[TRUNCATED: showing chars 0-60000 of" in big
    end = _call(client, "get_document", {"doc_id": "d1", "offset": 10**7}, 21)
    assert "[END: offset" in end


def test_search_preview_says_so(client):
    out = _call(client, "search_documents", {"query": "terms"}, 30)
    assert "[preview" in out and "get_document" in out


# ── contract of the tool list: what every external client depends on ────────────────────────────

SNAPSHOT = os.path.join(HERE, "tool_names.snapshot.txt")


def _tools(client):
    _init(client)
    r = _rpc(client, "tools/list", rid=20)
    assert r.status_code == 200, r.text
    return r.json()["result"]["tools"]


def test_every_tool_is_described_and_has_an_object_schema(client):
    for t in _tools(client):
        assert len((t.get("description") or "").strip()) >= 20, f"{t['name']}: the model sees no description"
        schema = t.get("inputSchema") or {}
        assert schema.get("type") == "object", t["name"]
        assert set(schema.get("required", [])) <= set(schema.get("properties", {})), t["name"]


def test_no_tool_disappeared(client):
    """Clients pin tool names in their prompts and allow-lists. A removal or rename must be deliberate:
    regenerate with UPDATE_TOOL_SNAPSHOT=1 after updating the clients and docs."""
    names = sorted(t["name"] for t in _tools(client))
    if os.environ.get("UPDATE_TOOL_SNAPSHOT") == "1":
        with open(SNAPSHOT, "w", encoding="utf-8") as f:
            f.write("\n".join(names) + "\n")
    with open(SNAPSHOT, encoding="utf-8") as f:
        want = {ln.strip() for ln in f if ln.strip()}
    assert want and not (want - set(names)), f"tools removed or renamed: {sorted(want - set(names))}"


def test_unknown_tool_and_missing_arguments_are_errors_not_crashes(client):
    _init(client)
    r = _rpc(client, "tools/call", {"name": "no_such_tool", "arguments": {}}, rid=21)
    body = r.json()
    assert r.status_code == 200 and (body.get("error") or body["result"].get("isError")), r.text
    required = next((t for t in _tools(client) if t["inputSchema"].get("required")), None)
    assert required is not None
    r = _rpc(client, "tools/call", {"name": required["name"], "arguments": {}}, rid=22)
    body = r.json()
    assert r.status_code == 200 and (body.get("error") or body["result"].get("isError")), r.text
