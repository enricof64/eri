# SPDX-License-Identifier: AGPL-3.0-only
"""docs_search / docs_open registered in eri-coding-mcp when DOCS_INDEX_URL is set (SPEC 781)."""
import asyncio
import importlib.util
import os
import sys
from types import SimpleNamespace

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "shared"))

import brain_auth  # noqa: E402


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


HIT = {"id": "so:1", "source": "so", "source_label": "Stack Overflow", "kind": "qa", "accepted": True, "score": 12, "year": 2021,
       "licence": "CC BY-SA 4.0", "author": "Ann", "url": "https://stackoverflow.com/questions/1", "copy": "ask",
       "excerpt": "Call ensureActive().", "attribution": "x"}
CALLS = []


def handler(req):
    CALLS.append(req.url.path)
    if req.url.path == "/v1/search":
        return httpx.Response(200, json={"mode": "hybrid", "results": [HIT]})
    if req.url.path == "/v1/open":
        return httpx.Response(200, json=dict(HIT, text="the answer"))
    return httpx.Response(404)


@pytest.fixture
def srv(monkeypatch):
    monkeypatch.setenv("DOCS_INDEX_URL", "http://docs.test")
    monkeypatch.setenv("KIWIX_URL", "")
    monkeypatch.setenv("CODING_OWNERS", "alice")
    CALLS.clear()
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real(*a, **{**kw, "transport": httpx.MockTransport(handler)}))
    mod = _load("coding_mcp_docs_index", "eri-coding-mcp/server.py")
    tok = SimpleNamespace(claims={"user_scope": "alice", "allowed_scopes": ["alice"], "primary": "alice"})
    monkeypatch.setattr(brain_auth, "get_access_token", lambda: tok)
    monkeypatch.setattr(mod, "get_access_token", lambda: tok)
    return mod


def test_tools_registered_with_aliases(srv):
    names = {t.name for t in asyncio.run(srv.mcp.list_tools())}
    assert {"docs_search", "docs_open", "docs_sources", "search_offline_docs", "read_offline_doc"} <= names


def test_search_open_footer_and_wrapper(srv, monkeypatch):
    monkeypatch.setattr(srv, "_docs_keys", lambda: ("alice:s1", "t1"))
    out = asyncio.run(srv.docs_search(query="cancel coroutine", lang="kotlin"))
    assert out.startswith('<external-content source="docs"') and "id=so:1" in out and "copy: ask" in out
    opened = asyncio.run(srv.docs_open(id="so:1"))
    assert "docs_open id=so:1" in opened and "the answer" in opened
    footer = asyncio.run(srv.docs_sources())
    assert footer.startswith("Sources:\n- Stack Overflow post 1 by Ann") or footer.startswith("Sources:\n- x")


def test_budget_is_per_eri_session_even_on_one_mcp_session(srv, monkeypatch):
    """ERI Code's runner shares ONE MCP session between all sandboxes; the budget must follow X-Eri-Session."""
    seen = {}
    import fastmcp.server.dependencies as dep
    hdrs = {"mcp-session-id": "shared", "x-eri-session": "A", "x-eri-turn": "t1"}
    monkeypatch.setattr(dep, "get_http_headers", lambda include_all=False: hdrs)
    assert srv._docs_keys() == ("alice:A", "t1")
    for _ in range(4):
        assert "budget" not in asyncio.run(srv.docs_search(query="q")).split("\n")[-1]
    assert srv.docs_tools.REFUSED in asyncio.run(srv.docs_search(query="q"))     # session A: 5th search refused
    hdrs["x-eri-session"] = "B"                                                      # same MCP session, another sandbox
    assert "id=so:1" in asyncio.run(srv.docs_search(query="q"))
    hdrs["x-eri-session"] = "A"; hdrs["x-eri-turn"] = "t2"                           # a new turn of A
    assert "id=so:1" in asyncio.run(srv.docs_search(query="q"))


def test_index_down_gives_short_message_and_does_not_burn_budget(srv, monkeypatch):
    monkeypatch.setattr(srv, "_docs_keys", lambda: ("alice:s9", "t"))
    monkeypatch.setattr(srv.docs_tools, "call_index", lambda *a, **k: _fail())
    r = asyncio.run(srv.docs_search(query="q"))
    assert "unavailable" in r and "<external-content" not in r
    for _ in range(4):
        asyncio.run(srv.docs_search(query="q"))
    t = srv._DOCS_BUDGET.turn("alice:s9", "t")
    assert t.searches == 0


async def _fail():
    return False, "docs index unavailable (ConnectError)"
