# SPDX-License-Identifier: MPL-2.0
"""Web search fallback (SPEC §931): WEB_SEARCH_FALLBACK, the monthly cap, the
negative cache and the per-turn guard. HTTP is mocked: nothing talks to a real provider."""
import asyncio
import json
import logging

import httpx
import pytest

from assist import config, research, websearch
from assist.auth import Principal
from assist.tools import ToolContext, web

ALICE = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice",
                  display_name="Alice")
KEY = "unit-test-" + "k" * 16
QUERY = "very private query words"
SEARX_ROUTE = "GET searx/search"
TAV_ROUTE = "POST api.tavily.com/search"
BRAVE_ROUTE = "GET api.search.brave.com/res/v1/web/search"
EXA_ROUTE = "POST api.exa.ai/search"
EMPTY = {"results": []}
SEARX_OK = {"results": [{"title": "S", "url": "https://s.example/1", "content": "searx"}]}
TAV_OK = {"results": [{"title": "T", "url": "https://t.example/1", "content": "tavily"}]}
BRAVE_OK = {"web": {"results": [{"title": "B", "url": "https://b.example/1", "description": "brave"}]}}


def _env(monkeypatch, tmp_path, fallback="tavily", cap=None, **kw):
    for v in ("SEARXNG_URL", "BRAVE_API_KEY", "TAVILY_API_KEY", "EXA_API_KEY", "WEB_SEARCH_PROVIDER",
              "WEB_SEARCH_FALLBACK", "WEB_SEARCH_FALLBACK_MONTHLY_CAP", "WEB_SEARCH_FALLBACK_STORE",
              "FIRECRAWL_URL"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("SEARXNG_URL", "http://searx")
    monkeypatch.setenv("TAVILY_API_KEY", KEY)
    monkeypatch.setenv("WEB_SEARCH_FALLBACK_STORE", str(tmp_path / "fb.json"))
    if fallback is not None:
        monkeypatch.setenv("WEB_SEARCH_FALLBACK", fallback)
    if cap is not None:
        monkeypatch.setenv("WEB_SEARCH_FALLBACK_MONTHLY_CAP", str(cap))
    for k, v in kw.items():
        monkeypatch.setenv(k, v)
    config.reset()
    web.reset()
    websearch.reset_fallback()


def _run(coro):
    return asyncio.run(coro)


def _route(fake, route, body=None, status=200):
    hits = []

    def h(req):
        hits.append(req)
        return httpx.Response(status, json=body if body is not None else {})
    fake.routes[route] = h
    return hits


def test_default_is_unchanged(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, fallback=None)
    _route(fake, SEARX_ROUTE, EMPTY)
    tav = _route(fake, TAV_ROUTE, TAV_OK)
    r = _run(websearch.search(QUERY))
    assert r.results == [] and r.provider == "searxng" and not tav


def test_fallback_on_empty_primary(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, SEARX_ROUTE, EMPTY)
    _route(fake, TAV_ROUTE, TAV_OK)
    r = _run(websearch.search(QUERY))
    assert r.provider == "tavily" and r.results[0]["content"] == "tavily"


def test_primary_with_results_never_calls_fallback(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, SEARX_ROUTE, SEARX_OK)
    tav = _route(fake, TAV_ROUTE, TAV_OK)
    assert _run(websearch.search(QUERY)).provider == "searxng" and not tav


@pytest.mark.parametrize("status", [500, 429, 402])
def test_fallback_on_retryable_primary_errors(fake, monkeypatch, tmp_path, status):
    _env(monkeypatch, tmp_path)
    _route(fake, SEARX_ROUTE, {}, status)
    _route(fake, TAV_ROUTE, TAV_OK)
    assert _run(websearch.search(QUERY)).provider == "tavily"


def test_primary_auth_error_is_not_retryable(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, SEARX_ROUTE, {}, 403)
    tav = _route(fake, TAV_ROUTE, TAV_OK)
    with pytest.raises(websearch.SearchError) as e:
        _run(websearch.search(QUERY))
    assert e.value.kind == websearch.AUTH and not tav


def test_primary_error_reraised_when_fallback_fails(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, SEARX_ROUTE, {}, 500)
    _route(fake, TAV_ROUTE, {}, 500)
    with pytest.raises(websearch.SearchError) as e:
        _run(websearch.search(QUERY))
    assert e.value.provider == "searxng" and e.value.kind == websearch.UNAVAILABLE


def test_fallback_failure_returns_primary_empty(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, SEARX_ROUTE, EMPTY)
    _route(fake, TAV_ROUTE, {}, 429)
    r = _run(websearch.search(QUERY))
    assert r.results == [] and r.provider == "searxng"


def test_order_of_two_fallbacks(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, fallback="brave, tavily", BRAVE_API_KEY=KEY)
    _route(fake, SEARX_ROUTE, EMPTY)
    brave = _route(fake, BRAVE_ROUTE, EMPTY)
    tav = _route(fake, TAV_ROUTE, TAV_OK)
    assert _run(websearch.search(QUERY)).provider == "tavily"
    assert len(brave) == 1 and len(tav) == 1
    _route(fake, BRAVE_ROUTE, BRAVE_OK)
    websearch.reset_fallback()
    tav.clear()
    assert _run(websearch.search(QUERY)).provider == "brave" and not tav


def test_unknown_self_unconfigured_ignored_with_one_warning(fake, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    _env(monkeypatch, tmp_path, fallback="searxng,nope,exa,searxng,nope")
    _route(fake, SEARX_ROUTE, EMPTY)
    exa = _route(fake, EXA_ROUTE, EMPTY)
    for _ in range(3):
        assert _run(websearch.search(QUERY)).results == []
    assert not exa
    ignored = [r for r in caplog.records if "fallback entry ignored" in r.getMessage()]
    assert len(ignored) == 3   # searxng, nope, exa: once each, never per call
    assert websearch.fallback_chain(config.settings(), "searxng") == []


def test_fallback_alone_does_not_turn_search_on(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    monkeypatch.delenv("SEARXNG_URL")
    config.reset()
    assert websearch.configured() is False and websearch.provider_name() == ""
    with pytest.raises(websearch.SearchError):
        _run(websearch.search(QUERY))


def test_cap_counts_skips_and_rolls_over_month(fake, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    _env(monkeypatch, tmp_path, cap=2)
    _route(fake, SEARX_ROUTE, EMPTY)
    tav = _route(fake, TAV_ROUTE, TAV_OK)
    month = ["2026-12"]
    monkeypatch.setattr(websearch, "_month", lambda: month[0])
    assert _run(websearch.search("a")).provider == "tavily"
    assert _run(websearch.search("b")).provider == "tavily"
    assert _run(websearch.search("c")).results == [] and len(tav) == 2    # cap reached: skipped
    assert _run(websearch.search("d")).results == [] and len(tav) == 2
    assert len([r for r in caplog.records if "cap reached" in r.getMessage()]) == 1   # logged once
    assert json.load(open(tmp_path / "fb.json")) == {"month": "2026-12", "counts": {"tavily": 2}}
    month[0] = "2027-01"
    assert _run(websearch.search("e")).provider == "tavily" and len(tav) == 3
    assert json.load(open(tmp_path / "fb.json")) == {"month": "2027-01", "counts": {"tavily": 1}}


def test_tavily_then_exa_with_per_provider_cap(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, fallback="tavily,exa", cap=1, EXA_API_KEY=KEY)
    _route(fake, SEARX_ROUTE, EMPTY)
    tav = _route(fake, TAV_ROUTE, EMPTY)                 # Tavily first, finds nothing
    exa = _route(fake, EXA_ROUTE, {"results": [{"title": "E", "url": "https://e.example/1",
                                                "highlights": ["exa snippet"]}]})
    r = _run(websearch.search("a"))
    assert r.provider == "exa" and len(tav) == 1 and len(exa) == 1
    assert json.load(open(tmp_path / "fb.json"))["counts"] == {"tavily": 1, "exa": 1}
    assert _run(websearch.search("b")).results == []     # both at their own cap of 1
    assert len(tav) == 1 and len(exa) == 1
    # Tavily alone at its cap does not block Exa, which still has budget
    monkeypatch.setenv("WEB_SEARCH_FALLBACK_STORE", str(tmp_path / "fb2.json"))
    (tmp_path / "fb2.json").write_text(json.dumps({"month": websearch._month(), "counts": {"tavily": 1}}))
    config.reset()
    assert _run(websearch.search("c")).provider == "exa" and len(tav) == 1 and len(exa) == 2


def test_exa_request_shape(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, fallback="exa", EXA_API_KEY=KEY)
    _route(fake, SEARX_ROUTE, EMPTY)
    exa = _route(fake, EXA_ROUTE, EMPTY)
    _run(websearch.search(QUERY, n=4))
    body = json.loads(exa[0].content)
    assert exa[0].headers["x-api-key"] == KEY and body["numResults"] == 4 and body["query"] == QUERY
    assert set(body) == {"query", "numResults", "type", "contents"}


def test_no_cap_writes_no_counter(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, SEARX_ROUTE, EMPTY)
    _route(fake, TAV_ROUTE, TAV_OK)
    _run(websearch.search(QUERY))
    assert not (tmp_path / "fb.json").exists()


def test_negative_cache_after_fallback_failure(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, SEARX_ROUTE, EMPTY)
    tav = _route(fake, TAV_ROUTE, {}, 500)
    _run(websearch.search("a"))
    _run(websearch.search("b"))
    assert len(tav) == 1
    websearch._down_until["tavily"] = 0.0     # the minute is over
    _run(websearch.search("c"))
    assert len(tav) == 2


def test_per_turn_guard(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, SEARX_ROUTE, EMPTY)
    tav = _route(fake, TAV_ROUTE, TAV_OK)
    for i in range(websearch.FALLBACK_PER_TURN + 2):
        _run(websearch.search(f"q{i}", turn="t1"))
    assert len(tav) == websearch.FALLBACK_PER_TURN
    _run(websearch.search("other", turn="t2"))
    assert len(tav) == websearch.FALLBACK_PER_TURN + 1


def test_tool_benefits_and_names_provider(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, SEARX_ROUTE, EMPTY)
    _route(fake, TAV_ROUTE, TAV_OK)
    out = _run(web._web_search(ToolContext(principal=ALICE, turn_id="t1"), {"query": QUERY}))
    assert "tavily" in out and "t.example" in out


def test_tool_survives_primary_down(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, SEARX_ROUTE, {}, 500)
    _route(fake, TAV_ROUTE, TAV_OK)
    out = _run(web._web_search(ToolContext(principal=ALICE), {"query": QUERY}))
    assert "t.example" in out


def test_research_path_benefits_and_names_backend(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, SEARX_ROUTE, EMPTY)
    _route(fake, TAV_ROUTE, TAV_OK)
    rows, backend = _run(research._search_once(QUERY, {}, 8, "tid"))
    assert backend == "tavily" and rows[0]["url"] == "https://t.example/1"


def test_research_keeps_searxng_when_nothing_configured_as_fallback(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, fallback=None)
    _route(fake, SEARX_ROUTE, EMPTY)
    rows, backend = _run(research._search_once(QUERY, {}, 8))
    assert rows == [] and backend == "searxng"


def test_no_key_or_query_in_logs_or_errors(fake, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    _env(monkeypatch, tmp_path, cap=5)
    _route(fake, SEARX_ROUTE, {}, 500)
    fake.routes[TAV_ROUTE] = lambda req: httpx.Response(401, text=KEY + QUERY)
    with pytest.raises(websearch.SearchError) as e:
        _run(websearch.search(QUERY))
    for text in (caplog.text, str(e.value), repr(e.value)):
        assert KEY not in text and QUERY not in text
