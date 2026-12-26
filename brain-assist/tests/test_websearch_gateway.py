# SPDX-License-Identifier: MPL-2.0
"""The ERI Search gateway as a web-search provider: off unless named, the SearXNG shape, the token in a header only,
errors mapped to the common kinds. HTTP is mocked; nothing here talks to a real service. Invented data."""
import asyncio

import httpx
import pytest

from assist import config, websearch
from assist.tools import web

TOKEN = "ers_" + "0" * 64
BODY = {"query": "x", "answers": ["An answer."], "results": [
    {"title": "One", "url": "https://one.example/a", "content": "first snippet", "engine": "brave"},
    {"title": "Two", "url": "https://two.example/b", "content": "second snippet", "engine": "brave"}]}


def _env(monkeypatch, provider, **kw):
    for v in ("SEARXNG_URL", "BRAVE_API_KEY", "TAVILY_API_KEY", "EXA_API_KEY", "WEB_SEARCH_PROVIDER",
              "WEB_SEARCH_FALLBACK", "ERI_SEARCH_URL", "ERI_SEARCH_TOKEN", "FIRECRAWL_URL"):
        monkeypatch.delenv(v, raising=False)
    if provider is not None:
        monkeypatch.setenv("WEB_SEARCH_PROVIDER", provider)
    for k, v in kw.items():
        monkeypatch.setenv(k, v)
    config.reset()
    web.reset()
    websearch.reset_fallback()


def _run(c):
    return asyncio.run(c)


def test_off_by_default_even_with_the_url_set(monkeypatch):
    _env(monkeypatch, None, ERI_SEARCH_URL="http://eri-search:8811")
    assert websearch.provider_name() == "" and not websearch.configured()


def test_named_without_a_url_it_says_why(monkeypatch):
    _env(monkeypatch, "eri-search")
    assert not websearch.configured()
    assert "ERI_SEARCH_URL" in websearch.problem()


def test_answer_maps_to_the_common_shape_and_the_token_is_a_header(fake, monkeypatch):
    _env(monkeypatch, "eri-search", ERI_SEARCH_URL="http://gw:8811", ERI_SEARCH_TOKEN=TOKEN)
    seen = []
    fake.routes["GET gw/search"] = lambda req: (seen.append(req), httpx.Response(200, json=BODY))[1]
    r = _run(websearch.search("meteo roma", language="it"))
    assert websearch.configured() and r.provider == "eri-search"
    assert [x["url"] for x in r.results] == ["https://one.example/a", "https://two.example/b"]
    assert set(r.results[0]) == {"title", "url", "content"} and r.answers == ["An answer."]
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in str(seen[0].url) and seen[0].url.params["language"] == "it"
    assert seen[0].url.params["format"] == "json"


def test_no_token_means_no_header(fake, monkeypatch):
    _env(monkeypatch, "eri-search", ERI_SEARCH_URL="http://gw:8811")
    seen = []
    fake.routes["GET gw/search"] = lambda req: (seen.append(req), httpx.Response(200, json=BODY))[1]
    _run(websearch.search("x"))
    assert "authorization" not in seen[0].headers


@pytest.mark.parametrize("status,kind", [(401, "auth"), (403, "auth"), (429, "rate_limited"),
                                         (503, "quota"), (500, "unavailable")])
def test_errors_map_to_the_common_kinds(fake, monkeypatch, status, kind):
    _env(monkeypatch, "eri-search", ERI_SEARCH_URL="http://gw:8811", ERI_SEARCH_TOKEN=TOKEN)
    fake.routes["GET gw/search"] = lambda req: httpx.Response(status, json={"error": "nope " + TOKEN})
    with pytest.raises(websearch.SearchError) as e:
        _run(websearch.search("x"))
    assert e.value.kind == kind and TOKEN not in str(e.value) and TOKEN not in repr(e.value)


def test_it_can_be_the_fallback_of_another_provider(fake, monkeypatch):
    _env(monkeypatch, "searxng", SEARXNG_URL="http://searx", WEB_SEARCH_FALLBACK="eri-search",
         ERI_SEARCH_URL="http://gw:8811")
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": []})
    fake.routes["GET gw/search"] = lambda req: httpx.Response(200, json=BODY)
    assert _run(websearch.search("x")).provider == "eri-search"
