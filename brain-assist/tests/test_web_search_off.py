# SPDX-License-Identifier: AGPL-3.0-only
"""Web search is OFF unless a SearXNG URL is configured, and an unreachable
one answers with a clear message instead of a traceback (SPEC §245)."""
import asyncio

import httpx
import pytest

from assist import config, tools
from assist.auth import Principal
from assist.tools import ToolContext, web

ALICE = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice",
                  display_name="Alice")


def _canonical():
    return [n for n in tools.CANONICAL if n in tools.REGISTRY]


def test_unset_means_off(monkeypatch):
    monkeypatch.delenv("SEARXNG_URL", raising=False)
    monkeypatch.delenv("FIRECRAWL_URL", raising=False)
    config.reset()
    try:
        assert config.settings().searxng_url == ""
        assert config.settings().firecrawl_url == ""
    finally:
        config.reset()


def test_unset_offers_no_web_tools(fake, monkeypatch):
    monkeypatch.delenv("SEARXNG_URL", raising=False)
    monkeypatch.delenv("FIRECRAWL_URL", raising=False)
    config.reset()
    names = asyncio.run(tools.enabled(_canonical(), ALICE))
    for n in ("web_search", "deep_research", "research_status"):
        assert n not in names
    assert "read_url" in names


def test_explicit_url_turns_it_on_and_set_is_stable(fake, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080/")
    config.reset()
    first = asyncio.run(tools.enabled(_canonical(), ALICE))
    assert config.settings().searxng_url == "http://searxng:8080"
    assert "web_search" in first
    # a dead service does not change what is offered (prompt prefix stays put)
    fake.routes["GET searxng/search"] = lambda req: httpx.Response(502)
    asyncio.run(web._web_search(ToolContext(principal=ALICE), {"query": "x"}))
    assert asyncio.run(tools.enabled(_canonical(), ALICE)) == first


@pytest.mark.parametrize("answer", [
    lambda req: httpx.Response(502),
    lambda req: httpx.Response(200, text="<html>not json</html>"),
    lambda req: httpx.Response(200, json=["not", "an", "object"]),
])
def test_unreachable_gives_clear_message_not_a_traceback(fake, monkeypatch, answer):
    monkeypatch.setenv("SEARXNG_URL", "http://searx")
    config.reset()
    fake.routes["GET searx/search"] = answer
    out = asyncio.run(web._web_search(ToolContext(principal=ALICE), {"query": "meteo"}))
    assert out == web.SEARCH_UNAVAILABLE
    assert "Do not retry" in out


def test_connection_error_and_negative_cache(fake, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searx")
    config.reset()
    n = {"calls": 0}

    def boom(req):
        n["calls"] += 1
        raise httpx.ConnectError("refused")
    fake.routes["GET searx/search"] = boom
    ctx = ToolContext(principal=ALICE)
    assert asyncio.run(web._web_search(ctx, {"query": "a"})) == web.SEARCH_UNAVAILABLE
    assert asyncio.run(web._web_search(ctx, {"query": "b"})) == web.SEARCH_UNAVAILABLE
    assert n["calls"] == 1          # the second call did not wait for another timeout
    web.reset()
    asyncio.run(web._web_search(ctx, {"query": "c"}))
    assert n["calls"] == 2


def test_empty_url_never_sends_a_request(fake, monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "")
    config.reset()
    ctx = ToolContext(principal=ALICE)
    assert asyncio.run(web._web_search(ctx, {"query": "a"})) == web.SEARCH_UNAVAILABLE
    from assist import call_lookup, research
    assert asyncio.run(call_lookup._search("+390123")) == []
    rows, backend = asyncio.run(research._search("x"))
    assert (rows, backend) == ([], "")
    assert not [c for c in fake.calls if "/search" in str(c.url)]
