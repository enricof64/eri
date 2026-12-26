# SPDX-License-Identifier: MPL-2.0
"""WEB_SEARCH_CHAIN (SPEC §931): ordered providers with budgets, SearXNG as the last resort,
and the error that names who was skipped and why. HTTP is mocked."""
import asyncio
import json
import logging

import httpx
import pytest

from assist import config, research, searchcore, websearch
from assist.tools import ToolContext, web

KEY = "unit-test-" + "k" * 16
ROUTES = {"brave": "GET api.search.brave.com/res/v1/web/search", "tavily": "POST api.tavily.com/search",
          "exa": "POST api.exa.ai/search", "searxng": "GET searx/search"}
OK = {"brave": {"web": {"results": [{"title": "B", "url": "https://b.example/1", "description": "brave"}]}},
      "tavily": {"results": [{"title": "T", "url": "https://t.example/1", "content": "tavily"}]},
      "exa": {"results": [{"title": "E", "url": "https://e.example/1", "highlights": ["exa"]}]},
      "searxng": {"results": [{"title": "S", "url": "https://s.example/1", "content": "searx"}]}}
EMPTY = {"brave": {"web": {"results": []}}, "tavily": {"results": []}, "exa": {"results": []},
         "searxng": {"results": []}}


def _env(monkeypatch, tmp_path, chain="brave,tavily,exa,searxng", keys=("brave", "tavily", "exa"), **kw):
    for v in ("SEARXNG_URL", "BRAVE_API_KEY", "TAVILY_API_KEY", "EXA_API_KEY", "WEB_SEARCH_PROVIDER",
              "WEB_SEARCH_FALLBACK", "WEB_SEARCH_FALLBACK_MONTHLY_CAP", "WEB_SEARCH_CAPS", "WEB_SEARCH_CHAIN"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("SEARXNG_URL", "http://searx")
    for k in keys:
        monkeypatch.setenv(f"{k.upper()}_API_KEY", KEY)
    monkeypatch.setenv("WEB_SEARCH_FALLBACK_STORE", str(tmp_path / "fb.json"))
    if chain is not None:
        monkeypatch.setenv("WEB_SEARCH_CHAIN", chain)
    for k, v in kw.items():
        monkeypatch.setenv(k, v)
    config.reset()
    web.reset()
    websearch.reset_fallback()


def _run(c):
    return asyncio.run(c)


def _routes(fake, bodies, order=None):
    hits = []
    for name, route in ROUTES.items():
        body = bodies.get(name, EMPTY[name])
        status = 200

        def h(req, name=name, body=body):
            hits.append(name)
            return httpx.Response(500 if body is None else 200, json=body or {})
        fake.routes[route] = h
    return hits


def _counts(tmp_path):
    return json.load(open(tmp_path / "fb.json"))["counts"]


def test_chain_first_answer_wins_and_later_ones_are_not_called(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    hits = _routes(fake, OK)
    r = _run(websearch.search("q"))
    assert r.provider == "brave" and hits == ["brave"]


def test_chain_walks_in_order_until_results(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    hits = _routes(fake, {"brave": None, "tavily": EMPTY["tavily"], "exa": OK["exa"]})
    r = _run(websearch.search("q"))
    assert hits == ["brave", "tavily", "exa"] and r.provider == "exa"


def test_searxng_is_the_unlimited_last_resort_and_never_counted(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_CAPS="brave:1,tavily:1,exa:1")
    hits = _routes(fake, {"brave": None, "tavily": None, "exa": None, "searxng": OK["searxng"]})
    for i in range(3):
        assert _run(websearch.search(f"q{i}")).provider == "searxng"
    assert _counts(tmp_path) == {"brave": 1, "tavily": 1, "exa": 1}    # capped after one call each
    assert hits.count("searxng") == 3 and hits.count("brave") == 1


def test_cap_reached_skips_and_logs_once(fake, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    _env(monkeypatch, tmp_path, WEB_SEARCH_CAPS="brave:1")
    hits = _routes(fake, OK)
    assert _run(websearch.search("a")).provider == "brave"
    assert _run(websearch.search("b")).provider == "tavily"
    assert _run(websearch.search("c")).provider == "tavily"
    assert hits.count("brave") == 1 and caplog.text.count("brave: monthly cap reached") == 1


def test_default_cap_applies_to_every_hosted_provider_in_a_chain(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_FALLBACK_MONTHLY_CAP="1", WEB_SEARCH_CAPS="exa:5")
    hits = _routes(fake, OK)
    _run(websearch.search("a"))
    _run(websearch.search("b"))
    assert hits == ["brave", "tavily"]


def test_provider_without_key_is_skipped(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, keys=("tavily",))
    hits = _routes(fake, OK)
    r = _run(websearch.search("q"))
    assert r.provider == "tavily" and hits == ["tavily"]


def test_recent_failure_is_not_asked_again_for_a_minute(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    hits = _routes(fake, {"brave": None, "tavily": OK["tavily"]})
    _run(websearch.search("a"))
    _run(websearch.search("b"))
    assert hits == ["brave", "tavily", "tavily"]
    websearch._chain_state.down_until["brave"] = 0.0
    _run(websearch.search("c"))
    assert hits[-2:] == ["brave", "tavily"]


def test_auth_error_moves_on_in_a_chain(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    fake.routes[ROUTES["brave"]] = lambda req: httpx.Response(401, json={})
    fake.routes[ROUTES["tavily"]] = lambda req: httpx.Response(200, json=OK["tavily"])
    assert _run(websearch.search("q")).provider == "tavily"


def test_month_rollover_gives_the_budget_back(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_CAPS="brave:1")
    month = ["2026-12"]
    monkeypatch.setattr(websearch, "_month", lambda: month[0])
    hits = _routes(fake, OK)
    _run(websearch.search("a"))
    assert _run(websearch.search("b")).provider == "tavily"
    month[0] = "2027-01"
    assert _run(websearch.search("c")).provider == "brave"
    assert hits == ["brave", "tavily", "brave"]


def test_cache_hit_does_not_touch_chain_or_counters(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_CACHE_TTL_S="1800", WEB_SEARCH_CAPS="brave:5")
    hits = _routes(fake, OK)
    _run(websearch.search("same"))
    _run(websearch.search("same"))
    assert hits == ["brave"] and _counts(tmp_path) == {"brave": 1}


def test_all_empty_returns_an_honest_empty_answer(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _routes(fake, {})
    r = _run(websearch.search("q"))
    assert r.results == [] and r.provider == "brave"


def test_all_fail_names_who_was_skipped_and_why(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, keys=("brave", "tavily"), WEB_SEARCH_CAPS="brave:1")
    (tmp_path / "fb.json").write_text(json.dumps({"month": websearch._month(), "counts": {"brave": 1}}))
    _routes(fake, {"tavily": None, "searxng": None})
    with pytest.raises(websearch.SearchError) as e:
        _run(websearch.search("secret words"))
    assert dict(e.value.skipped) == {"brave": "cap", "tavily": "failed", "exa": "no_key", "searxng": "failed"}
    out = _run(web._web_search(ToolContext(principal=None), {"query": "secret words"}))
    assert "tavily (failed a moment ago)" in out          # the minute of the first failure still runs
    web.reset()
    websearch._chain_state.clear()
    out = _run(web._web_search(ToolContext(principal=None), {"query": "secret words"}))
    for frag in ("brave (monthly budget reached)", "exa (no API key)", "tavily (did not answer)"):
        assert frag in out
    assert KEY not in out and "secret" not in out


def test_tool_message_when_every_provider_is_capped(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, chain="brave,tavily", WEB_SEARCH_CAPS="brave:1,tavily:1")
    (tmp_path / "fb.json").write_text(json.dumps({"month": websearch._month(),
                                                  "counts": {"brave": 1, "tavily": 1}}))
    hits = _routes(fake, OK)
    out = _run(web._web_search(ToolContext(principal=None), {"query": "q"}))
    assert hits == [] and websearch.MESSAGES[websearch.CAP] in out and "tavily (monthly budget reached)" in out
    assert web._down_until == 0.0


def test_chain_without_any_usable_provider_is_off(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, chain="brave,exa", keys=())
    monkeypatch.delenv("SEARXNG_URL")
    config.reset()
    assert not websearch.configured() and websearch.problem()


def test_unknown_names_dropped_and_duplicates_collapsed(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, chain="Brave, nope,brave,searxng")
    assert websearch.chain_names(config.settings()) == ["brave", "searxng"]


def test_chain_ignores_provider_and_fallback_with_one_warning(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    _env(monkeypatch, tmp_path, WEB_SEARCH_PROVIDER="exa", WEB_SEARCH_FALLBACK="tavily")
    s = config.settings()
    assert websearch.provider_name(s) == "brave"
    websearch.provider_name(s)
    assert caplog.text.count("WEB_SEARCH_PROVIDER and WEB_SEARCH_FALLBACK are ignored") == 1


def test_status_lists_the_chain(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_CAPS="brave:5")
    assert websearch.status()["chain"] == ["brave", "tavily", "exa", "searxng"]


def test_research_uses_the_chain(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    _routes(fake, {"brave": None, "tavily": OK["tavily"]})
    rows, backend = _run(research._search_once("q", {}, 8, "tid"))
    assert backend == "tavily" and rows[0]["url"] == "https://t.example/1"


def test_chain_unset_keeps_the_legacy_request_sequence(fake, monkeypatch, tmp_path):
    """Primary empty, then the fallbacks in their order: exactly the pre-chain behaviour."""
    _env(monkeypatch, tmp_path, chain=None, WEB_SEARCH_PROVIDER="searxng", WEB_SEARCH_FALLBACK="exa,tavily",
         WEB_SEARCH_CACHE_TTL_S="0")
    hits = _routes(fake, {"exa": None, "tavily": OK["tavily"]})
    r = _run(websearch.search("q"))
    order = [h for i, h in enumerate(hits) if i == 0 or h != hits[i - 1]]   # SearXNG asks twice when empty
    assert order == ["searxng", "exa", "tavily"] and r.provider == "tavily"
    assert not (tmp_path / "fb.json").exists()
    assert websearch.status()["providers"] == {} and "chain" not in websearch.status()


def test_core_is_pure():
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(searchcore))
    mods = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert not [m for m in mods if m.startswith(".") or m == "assist" or m.startswith("assist.")]
