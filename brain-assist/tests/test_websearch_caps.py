# SPDX-License-Identifier: MPL-2.0
"""Per-provider monthly caps (SPEC §931): WEB_SEARCH_CAPS, the primary counted too, the legacy
default cap, month rollover, the status block. HTTP is mocked."""
import asyncio
import json
import logging

import httpx
import pytest

from assist import config, searchcore, websearch
from assist.tools import ToolContext
from assist.tools import web

KEY = "unit-test-" + "k" * 16
BRAVE_ROUTE = "GET api.search.brave.com/res/v1/web/search"
TAV_ROUTE = "POST api.tavily.com/search"
SEARX_ROUTE = "GET searx/search"
BRAVE_OK = {"web": {"results": [{"title": "B", "url": "https://b.example/1", "description": "brave"}]}}
TAV_OK = {"results": [{"title": "T", "url": "https://t.example/1", "content": "tavily"}]}
SEARX_OK = {"results": [{"title": "S", "url": "https://s.example/1", "content": "searx"}]}


def _env(monkeypatch, tmp_path, **kw):
    for v in ("SEARXNG_URL", "BRAVE_API_KEY", "TAVILY_API_KEY", "EXA_API_KEY", "WEB_SEARCH_PROVIDER",
              "WEB_SEARCH_FALLBACK", "WEB_SEARCH_FALLBACK_MONTHLY_CAP", "WEB_SEARCH_CAPS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("WEB_SEARCH_FALLBACK_STORE", str(tmp_path / "fb.json"))
    monkeypatch.setenv("BRAVE_API_KEY", KEY)
    monkeypatch.setenv("TAVILY_API_KEY", KEY)
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "brave")
    for k, v in kw.items():
        monkeypatch.setenv(k, v)
    config.reset()
    web.reset()
    websearch.reset_fallback()


def _run(c):
    return asyncio.run(c)


def _route(fake, route, body, status=200):
    hits = []

    def h(req):
        hits.append(req)
        return httpx.Response(status, json=body)
    fake.routes[route] = h
    return hits


def _counts(tmp_path):
    return json.load(open(tmp_path / "fb.json"))["counts"]


def test_parse_caps_keeps_good_entries_and_reports_the_rest():
    ok, bad = searchcore.parse_caps("Brave:1000, tavily:900,exa:x,searxng:5,nope:3,brave", websearch.PROVIDERS)
    assert ok == {"brave": 1000, "tavily": 900} and sorted(bad) == ["brave", "exa", "nope", "searxng"]


def test_primary_is_counted_when_it_has_a_cap(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_CAPS="brave:2,tavily:5")
    _route(fake, BRAVE_ROUTE, BRAVE_OK)
    _run(websearch.search("a"))
    _run(websearch.search("b"))
    assert _counts(tmp_path) == {"brave": 2}


def test_primary_without_cap_writes_no_counter(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_FALLBACK_MONTHLY_CAP="1")
    _route(fake, BRAVE_ROUTE, BRAVE_OK)
    _run(websearch.search("a"))
    _run(websearch.search("b"))
    assert not (tmp_path / "fb.json").exists()      # the legacy cap never reaches the primary


def test_cap_reached_skips_primary_and_goes_to_fallback(fake, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    _env(monkeypatch, tmp_path, WEB_SEARCH_CAPS="brave:1", WEB_SEARCH_FALLBACK="tavily")
    brave = _route(fake, BRAVE_ROUTE, BRAVE_OK)
    _route(fake, TAV_ROUTE, TAV_OK)
    assert _run(websearch.search("a")).provider == "brave"
    assert _run(websearch.search("b")).provider == "tavily"
    assert _run(websearch.search("c")).provider == "tavily"
    assert len(brave) == 1
    assert caplog.text.count("brave: monthly cap reached") == 1     # once per provider and month


def test_cap_reached_without_fallback_raises_cap_with_message(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_CAPS="brave:1")
    brave = _route(fake, BRAVE_ROUTE, BRAVE_OK)
    _run(websearch.search("a"))
    with pytest.raises(websearch.SearchError) as e:
        _run(websearch.search("b"))
    assert e.value.kind == websearch.CAP and len(brave) == 1
    out = _run(web._web_search(ToolContext(principal=None), {"query": "c"}))
    assert out == websearch.MESSAGES[websearch.CAP] and len(brave) == 1
    assert web._down_until == 0.0           # a budget is not an outage


def test_explicit_cap_beats_the_legacy_default_and_default_covers_the_rest(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_PROVIDER="searxng", SEARXNG_URL="http://searx",
         WEB_SEARCH_FALLBACK="brave,tavily", WEB_SEARCH_CAPS="brave:3", WEB_SEARCH_FALLBACK_MONTHLY_CAP="1")
    _route(fake, SEARX_ROUTE, {"results": []})
    brave = _route(fake, BRAVE_ROUTE, {"web": {"results": []}})
    tav = _route(fake, TAV_ROUTE, TAV_OK)
    for i in range(4):
        _run(websearch.search(f"q{i}"))
    assert len(brave) == 3 and len(tav) == 1     # brave 3 (explicit), tavily 1 (default)... then both capped


def test_searxng_has_no_cap(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_PROVIDER="searxng", SEARXNG_URL="http://searx",
         WEB_SEARCH_CAPS="searxng:1", WEB_SEARCH_FALLBACK_MONTHLY_CAP="1")
    sx = _route(fake, SEARX_ROUTE, SEARX_OK)
    for i in range(3):
        _run(websearch.search(f"q{i}"))
    assert len(sx) == 3 and not (tmp_path / "fb.json").exists()


def test_month_rollover_resets_the_budget(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_CAPS="brave:1")
    month = ["2026-12"]
    monkeypatch.setattr(websearch, "_month", lambda: month[0])
    _route(fake, BRAVE_ROUTE, BRAVE_OK)
    _run(websearch.search("a"))
    with pytest.raises(websearch.SearchError):
        _run(websearch.search("b"))
    month[0] = "2027-01"
    assert _run(websearch.search("c")).provider == "brave"
    assert json.load(open(tmp_path / "fb.json")) == {"month": "2027-01", "counts": {"brave": 1}}


def test_no_cap_entries_means_nothing_changes(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_CAPS="garbage,exa:x")
    brave = _route(fake, BRAVE_ROUTE, BRAVE_OK)
    for i in range(3):
        _run(websearch.search(f"q{i}"))
    assert len(brave) == 3 and not (tmp_path / "fb.json").exists()


def test_status_shows_names_and_numbers_only(fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_CAPS="brave:5,tavily:9")
    _route(fake, BRAVE_ROUTE, BRAVE_OK)
    _run(websearch.search("secret words"))
    st = websearch.status()
    assert st["providers"]["brave"] == {"used": 1, "cap": 5} and st["providers"]["tavily"] == {"used": 0, "cap": 9}
    assert KEY not in json.dumps(st) and "secret" not in json.dumps(st)


def test_status_is_empty_when_web_search_is_off(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    monkeypatch.delenv("BRAVE_API_KEY")
    config.reset()
    assert websearch.status() == {}


def test_health_deep_carries_the_block(client, fake, monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, WEB_SEARCH_CAPS="brave:5")
    r = client.get("/health/deep")
    assert r.json()["web_search"]["providers"]["brave"] == {"used": 0, "cap": 5}
