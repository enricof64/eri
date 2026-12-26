# SPDX-License-Identifier: MPL-2.0
"""Web search result cache (SPEC §931): identical normalised searches reuse the answer; a hit costs
no provider call, no counted call, no per-turn spend. HTTP is mocked."""
import asyncio
import json

import httpx

from assist import config, searchcore, websearch

KEY = "unit-test-" + "k" * 16
BRAVE_ROUTE = "GET api.search.brave.com/res/v1/web/search"
BRAVE_OK = {"web": {"results": [{"title": "B", "url": "https://b.example/1", "description": "brave"}]}}


def _env(monkeypatch, tmp_path, ttl="1800", **kw):
    for v in ("SEARXNG_URL", "TAVILY_API_KEY", "EXA_API_KEY", "WEB_SEARCH_FALLBACK", "WEB_SEARCH_CAPS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("BRAVE_API_KEY", KEY)
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "brave")
    monkeypatch.setenv("WEB_SEARCH_CACHE_TTL_S", ttl)
    monkeypatch.setenv("WEB_SEARCH_FALLBACK_STORE", str(tmp_path / "fb.json"))
    monkeypatch.setenv("WEB_SEARCH_CACHE_STORE", str(tmp_path / "cache.json"))
    for k, v in kw.items():
        monkeypatch.setenv(k, v)
    config.reset()
    websearch.reset_fallback()


def _run(c):
    return asyncio.run(c)


def _route(fake, body, status=200):
    hits = []

    def h(req):
        hits.append(req)
        return httpx.Response(status, json=body)
    fake.routes[BRAVE_ROUTE] = h
    return hits


def test_key_normalises_case_and_spaces_and_separates_language_and_count():
    k = searchcore.cache_key
    assert k("it", "  Meteo   Roma ", 6) == k("IT", "meteo roma", 6)
    assert k("it", "meteo", 6) != k("fr", "meteo", 6) and k("it", "meteo", 6) != k("it", "meteo", 8)


def test_hit_costs_no_call_and_no_counter(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_CAPS="brave:5")
    hits = _route(fake, BRAVE_OK)
    a = _run(websearch.search("Hello  World", language="en"))
    b = _run(websearch.search("hello world", language="en"))
    assert len(hits) == 1 and a.results == b.results and b.provider == "brave"
    assert json.load(open(tmp_path / "fb.json"))["counts"] == {"brave": 1}
    st = websearch.status()["cache"]
    assert st["hits"] == 1 and st["misses"] == 1 and st["hit_rate"] == 0.5


def test_hit_does_not_spend_the_per_turn_guard(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, BRAVE_OK)
    _run(websearch.search("q", turn="t1"))
    _run(websearch.search("q", turn="t1"))
    assert websearch._turn_calls == {}


def test_hit_returns_a_copy(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _route(fake, BRAVE_OK)
    a = _run(websearch.search("q"))
    a.results[0]["title"] = "changed"
    b = _run(websearch.search("q"))
    c = _run(websearch.search("q"))
    b.results.clear()
    assert c.results[0]["title"] == "B"


def test_ttl_expiry_asks_again(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, ttl="60")
    hits = _route(fake, BRAVE_OK)
    now = [1000.0]
    monkeypatch.setattr(searchcore.time, "time", lambda: now[0])
    _run(websearch.search("q"))
    now[0] += 30
    _run(websearch.search("q"))
    assert len(hits) == 1
    now[0] += 40
    _run(websearch.search("q"))
    assert len(hits) == 2


def test_ttl_zero_is_off(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, ttl="0")
    hits = _route(fake, BRAVE_OK)
    _run(websearch.search("q"))
    _run(websearch.search("q"))
    assert len(hits) == 2 and not (tmp_path / "cache.json").exists() and "cache" not in websearch.status()


def test_errors_and_empty_answers_are_never_cached(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    hits = _route(fake, {}, 500)
    for _ in range(2):
        try:
            _run(websearch.search("q"))
        except websearch.SearchError:
            pass
    hits2 = _route(fake, {"web": {"results": []}})
    _run(websearch.search("q"))
    _run(websearch.search("q"))
    assert len(hits) == 2 and len(hits2) == 2 and not (tmp_path / "cache.json").exists()


def test_persisted_across_restart_and_holds_no_query_text(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    hits = _route(fake, BRAVE_OK)
    _run(websearch.search("my very private question"))
    raw = (tmp_path / "cache.json").read_text()
    assert "private" not in raw and KEY not in raw
    websearch.reset_fallback()          # a new process: memory gone, file stays
    _run(websearch.search("my very private question"))
    assert len(hits) == 1


def test_bounded_size_drops_the_oldest():
    c = searchcore.ResultCache(1800, None, max_entries=3)
    r = searchcore.SearchResponse(results=[{"title": "t", "url": "u", "content": "c"}], provider="x")
    for i in range(5):
        c.put(f"k{i}", r)
    assert c.get("k0") is None and c.get("k1") is None and c.get("k4") is not None and c.stats()["entries"] == 3


def test_explicit_provider_bypasses_the_cache(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    hits = _route(fake, BRAVE_OK)
    _run(websearch.search("q", provider="brave"))
    _run(websearch.search("q", provider="brave"))
    assert len(hits) == 2
