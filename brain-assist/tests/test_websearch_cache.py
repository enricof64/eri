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


# ── freshness-aware, shared, single-flight cache ────────────────────────────
def test_key_equivalence_and_difference():
    k = searchcore.cache_key
    same = [("it", "Qual è il Caffè migliore, a Torino?", "caffe torino migliore qual"),
            ("en", "what is the best laptop", "best laptop"),
            ("en", "laptop best", "best laptop"),
            ("en", "see https://example.org/a?utm_source=x&id=7", "see https://example.org/a?id=7&utm_medium=y")]
    for lang, a, b in same:
        assert k(lang, a, 6) == k(lang, b, 6), (a, b)
    different = [("laptop with ssd", "laptop without ssd"),
                 ("train from paris to lyon", "train from lyon to paris"),
                 ("c++ vector", "c vector"),
                 ("best laptop 2026", "best laptop 2027")]
    for a, b in different:
        assert k("en", a, 6) != k("en", b, 6), (a, b)


def test_time_classes():
    c = searchcore.time_class
    assert c("previsioni meteo Nova domani") == "news"
    assert c("weather in Luna today") == "news"
    assert c("bitcoin price") == "volatile"
    assert c("Luna FC live score") == "volatile"
    assert c("how does a heat pump work tutorial") == "evergreen"
    assert c("ricetta torta di mele") == "evergreen"
    assert c("best hiking boots") == "default"


def test_ttl_selection_and_configuration():
    p = searchcore.TtlPolicy()
    assert [p.for_query(q)[1] for q in ("weather Nova", "bitcoin price", "heat pump tutorial", "best boots")] == \
        [1200.0, 1800.0, 172800.0, 86400.0]
    assert searchcore.TtlPolicy(default=0).for_query("weather")[1] == 0.0


def test_volatile_expires_early_evergreen_lives_long(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, ttl="86400")
    hits = _route(fake, BRAVE_OK)
    now = [1000.0]
    monkeypatch.setattr(searchcore.time, "time", lambda: now[0])
    for q in ("weather Nova today", "heat pump tutorial"):
        _run(websearch.search(q))
    now[0] += 3600
    _run(websearch.search("weather Nova today"))
    _run(websearch.search("heat pump tutorial"))
    assert len(hits) == 3           # the weather asked again, the tutorial served from the cache
    now[0] += 3 * 86400
    _run(websearch.search("heat pump tutorial"))
    assert len(hits) == 4


def test_hit_says_cached_and_how_old(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, ttl="86400")
    _route(fake, BRAVE_OK)
    now = [5000.0]
    monkeypatch.setattr(searchcore.time, "time", lambda: now[0])
    a = _run(websearch.search("best boots"))
    assert a.cached is False and a.age_s(now[0]) == 0
    now[0] += 7200
    b = _run(websearch.search("Best  boots?"))
    assert b.cached is True and b.age_s(now[0]) == 7200


def test_fresh_bypasses_the_read_but_stores(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    hits = _route(fake, BRAVE_OK)
    _run(websearch.search("best boots"))
    r = _run(websearch.search("best boots", fresh=True))
    assert len(hits) == 2 and r.cached is False
    _run(websearch.search("best boots"))
    assert len(hits) == 2
    assert websearch.status()["cache"]["bypassed"] == 1


def test_personal_neither_reads_nor_stores(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    hits = _route(fake, BRAVE_OK)
    _run(websearch.search("best boots", personal=True))
    _run(websearch.search("best boots", personal=True))
    assert len(hits) == 2 and not (tmp_path / "cache.json").exists()
    _run(websearch.search("best boots"))
    _run(websearch.search("best boots", personal=True))     # an existing public entry is not read either
    assert len(hits) == 4


def test_equivalent_queries_share_one_entry_across_callers(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    hits = _route(fake, BRAVE_OK)
    _run(websearch.search("Migliore caffè a Torino", language="it"))
    _run(websearch.search("migliore caffe Torino?", language="it", turn="another-user-turn"))
    assert len(hits) == 1
    raw = (tmp_path / "cache.json").read_text()
    assert "caff" not in raw and "turn" not in raw


def test_single_flight_shares_one_provider_call(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    hits = _route(fake, BRAVE_OK)

    async def go():
        return await asyncio.gather(*(websearch.search("best boots") for _ in range(4)))
    out = _run(go())
    assert len(hits) == 1 and all(r.results for r in out)
    assert websearch._flights == {}
    out[0].results.clear()
    assert out[1].results


def test_a_follower_gets_the_leaders_error_without_a_call(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    hits = _route(fake, BRAVE_OK)

    async def go():
        key = searchcore.cache_key("", "best boots", 6)
        lead = asyncio.get_running_loop().create_future()
        websearch._flights[key] = lead
        follower = asyncio.ensure_future(websearch.search("best boots"))
        await asyncio.sleep(0)
        lead.set_result(("err", websearch.SearchError(websearch.UNAVAILABLE, "brave")))
        return await asyncio.gather(follower, return_exceptions=True)
    out = _run(go())
    assert not hits and isinstance(out[0], websearch.SearchError)


def test_persistence_round_trip_keeps_per_entry_ttl(tmp_path):
    f = searchcore.JsonCacheFile(str(tmp_path / "c.json"))
    now = [100.0]
    r = searchcore.SearchResponse(results=[{"title": "t", "url": "u", "content": "c"}], provider="x")
    c = searchcore.ResultCache(86400, f, now_fn=lambda: now[0])
    c.put("short", r, 60)
    c.put("long", r, 172800)
    c2 = searchcore.ResultCache(86400, f, now_fn=lambda: now[0] + 3600)
    assert c2.get("short") is None and c2.get("long").cached is True
    assert not (tmp_path / "c.json.tmp").exists()


def test_gateway_gets_fresh_and_reports_age(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, ERI_SEARCH_URL="http://gw:8811", WEB_SEARCH_PROVIDER="eri-search")
    seen = []

    def h(req):
        seen.append(dict(req.url.params))
        return httpx.Response(200, json={"results": [{"title": "G", "url": "https://g.example/1", "content": "c"}]},
                              headers={"x-eri-cached": "1", "x-eri-age-s": "600"})
    fake.routes["GET gw/search"] = h
    r = _run(websearch.search("best boots", fresh=True))
    assert seen[0].get("fresh") == "1" and r.cached is True and 590 <= r.age_s() <= 700
    _run(websearch.search("best other boots"))
    assert "fresh" not in seen[1]


def test_tool_passes_fresh_and_personal_and_reports_age(monkeypatch):
    from assist.tools import ToolContext, web
    seen = {}

    async def fake_search(q, **kw):
        seen.update(kw)
        return searchcore.SearchResponse(results=[{"title": "t", "url": "https://x.example", "content": "c"}],
                                         provider="brave", cached=True, fetched_at=searchcore.time.time() - 3 * 3600)
    monkeypatch.setattr(websearch, "search", fake_search)
    monkeypatch.setattr(websearch, "configured", lambda *a, **k: True)
    web.reset()
    ctx = ToolContext.__new__(ToolContext)
    ctx.__dict__.update(tainted=True, private_read=False, turn_id="t")
    out = _run(web._web_search(ctx, {"query": "best boots", "fresh": True}))
    assert seen["fresh"] is True and seen["personal"] is True
    assert "fetched 3 h ago" in out and "fresh=true" in out
    assert web.age_line(searchcore.SearchResponse(fetched_at=searchcore.time.time())) == "(Results fetched just now.)"
