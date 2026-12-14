# SPDX-License-Identifier: MPL-2.0
"""Crawl4AI as a second, selectable page reader next to Firecrawl (SPEC §929)."""
import asyncio
import json

import httpx
import pytest

from assist import config, research_read
from assist.mcp_client import netguard

LONG_TEXT = "Monstera care: water when the topsoil is dry. " * 20
URL = "https://one.example/a"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "tasks.sqlite"))
    monkeypatch.delenv("FIRECRAWL_URL", raising=False)
    monkeypatch.delenv("CRAWL4AI_URL", raising=False)
    monkeypatch.delenv("CRAWL4AI_API_TOKEN", raising=False)
    monkeypatch.delenv("WEB_READER", raising=False)
    monkeypatch.delenv("CRAWL4AI_FILTER", raising=False)
    monkeypatch.delenv("RESEARCH_READER_URL", raising=False)
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: (
        ["93.184.216.34"] if host.endswith(".example") else ["127.0.0.1"]))


@pytest.fixture
def env(monkeypatch):
    def _set(**kw):
        for k, v in kw.items():
            monkeypatch.setenv(k, v)
        config.reset()
    yield _set
    monkeypatch.undo()
    config.reset()


@pytest.fixture
def nosleep(monkeypatch):
    slept = []

    async def _s(d):
        slept.append(d)
    monkeypatch.setattr(research_read, "_sleep", _s)
    return slept


def _read(url=URL, limit=4000, terms=()):
    return asyncio.run(research_read.read_chain(url, limit, terms))


def _direct_403(fake):
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(403)


def _md_ok(req):
    return httpx.Response(200, json={"url": URL, "filter": "fit", "markdown": LONG_TEXT,
                                     "success": True})


def test_crawl4ai_success_sends_md_payload(fake, env):
    env(CRAWL4AI_URL="http://c4/")
    _direct_403(fake)
    seen = []

    def h(req):
        seen.append(req)
        return _md_ok(req)
    fake.routes["POST c4/md"] = h
    text, why, reader = _read()
    assert (text, why, reader) == (LONG_TEXT, "", "crawl4ai")
    body = json.loads(seen[0].content)
    assert body == {"url": URL, "f": "raw"}
    assert "authorization" not in seen[0].headers


@pytest.mark.parametrize("value,expected", [("fit", "fit"), ("FIT", "fit"), ("raw", "raw"), ("bm25", "raw")])
def test_crawl4ai_filter_setting(fake, env, value, expected):
    env(CRAWL4AI_URL="http://c4", CRAWL4AI_FILTER=value)
    _direct_403(fake)
    seen = []

    def h(req):
        seen.append(req)
        return _md_ok(req)
    fake.routes["POST c4/md"] = h
    assert _read()[2] == "crawl4ai"
    assert json.loads(seen[0].content)["f"] == expected


def test_crawl4ai_bearer_token_header(fake, env):
    env(CRAWL4AI_URL="http://c4", CRAWL4AI_API_TOKEN="s3cret")
    _direct_403(fake)
    seen = []
    fake.routes["POST c4/md"] = lambda req: (seen.append(req), _md_ok(req))[1]
    assert _read()[2] == "crawl4ai"
    assert seen[0].headers["authorization"] == "Bearer s3cret"


def test_crawl4ai_thin_content(fake, env):
    env(CRAWL4AI_URL="http://c4")
    _direct_403(fake)
    fake.routes["POST c4/md"] = lambda req: httpx.Response(200, json={"markdown": "short", "success": True})
    text, why, reader = _read()
    assert text == "" and reader == ""
    assert "crawl4ai_thin" in why


def test_crawl4ai_success_false_is_thin(fake, env):
    env(CRAWL4AI_URL="http://c4")
    _direct_403(fake)
    fake.routes["POST c4/md"] = lambda req: httpx.Response(200, json={"markdown": LONG_TEXT, "success": False})
    assert "crawl4ai_thin" in _read()[1]


@pytest.mark.parametrize("status", [400, 401, 404])
def test_crawl4ai_4xx_no_retry(fake, env, nosleep, status):
    env(CRAWL4AI_URL="http://c4")
    _direct_403(fake)
    n = []
    fake.routes["POST c4/md"] = lambda req: (n.append(1), httpx.Response(status))[1]
    text, why, _ = _read()
    assert text == "" and f"crawl4ai_{status}" in why
    assert len(n) == 1 and not nosleep


def test_crawl4ai_5xx_retries_then_fails(fake, env, nosleep):
    env(CRAWL4AI_URL="http://c4")
    _direct_403(fake)
    n = []
    fake.routes["POST c4/md"] = lambda req: (n.append(1), httpx.Response(503))[1]
    text, why, _ = _read()
    assert text == "" and "crawl4ai_503" in why
    assert len(n) == 2 and len(nosleep) == 1


def test_crawl4ai_5xx_then_ok(fake, env, nosleep):
    env(CRAWL4AI_URL="http://c4")
    _direct_403(fake)
    it = iter([httpx.Response(502), httpx.Response(200, json={"markdown": LONG_TEXT})])
    fake.routes["POST c4/md"] = lambda req: next(it)
    assert _read()[2] == "crawl4ai"


def test_crawl4ai_timeout(fake, env, nosleep):
    env(CRAWL4AI_URL="http://c4")
    _direct_403(fake)

    def boom(req):
        raise httpx.TimeoutException("t")
    fake.routes["POST c4/md"] = boom
    text, why, _ = _read()
    assert text == "" and "crawl4ai_timeout" in why


def test_crawl4ai_respects_limit(fake, env):
    env(CRAWL4AI_URL="http://c4")
    _direct_403(fake)
    fake.routes["POST c4/md"] = _md_ok
    text, _, _ = _read(limit=500)
    assert 0 < len(text) <= 500


def test_auto_both_configured_firecrawl_first(fake, env):
    env(FIRECRAWL_URL="http://fc", CRAWL4AI_URL="http://c4")
    _direct_403(fake)
    order = []
    fake.routes["POST fc/v1/scrape"] = lambda req: (order.append("fc"), httpx.Response(
        200, json={"data": {"markdown": LONG_TEXT}}))[1]
    fake.routes["POST c4/md"] = lambda req: (order.append("c4"), _md_ok(req))[1]
    assert _read()[2] == "firecrawl"
    assert order == ["fc"]


def test_auto_firecrawl_fails_falls_through_to_crawl4ai(fake, env, nosleep):
    env(FIRECRAWL_URL="http://fc", CRAWL4AI_URL="http://c4")
    _direct_403(fake)
    fake.routes["POST fc/v1/scrape"] = lambda req: httpx.Response(500)
    fake.routes["POST c4/md"] = _md_ok
    assert _read()[2] == "crawl4ai"


def test_auto_both_fail_reports_both_reasons(fake, env, nosleep):
    env(FIRECRAWL_URL="http://fc", CRAWL4AI_URL="http://c4")
    _direct_403(fake)
    fake.routes["POST fc/v1/scrape"] = lambda req: httpx.Response(404)
    fake.routes["POST c4/md"] = lambda req: httpx.Response(401)
    text, why, reader = _read()
    assert (text, reader) == ("", "")
    assert "firecrawl_404" in why and "crawl4ai_401" in why
    assert why.index("firecrawl") < why.index("crawl4ai")


def test_selector_forces_crawl4ai(fake, env):
    env(FIRECRAWL_URL="http://fc", CRAWL4AI_URL="http://c4", WEB_READER="crawl4ai")
    _direct_403(fake)
    fake.routes["POST fc/v1/scrape"] = lambda req: pytest.fail("firecrawl must not be called")
    fake.routes["POST c4/md"] = _md_ok
    assert _read()[2] == "crawl4ai"


def test_selector_forces_firecrawl(fake, env):
    env(FIRECRAWL_URL="http://fc", CRAWL4AI_URL="http://c4", WEB_READER="Firecrawl")
    _direct_403(fake)
    fake.routes["POST c4/md"] = lambda req: pytest.fail("crawl4ai must not be called")
    fake.routes["POST fc/v1/scrape"] = lambda req: httpx.Response(200, json={"data": {"markdown": LONG_TEXT}})
    assert _read()[2] == "firecrawl"


def test_selector_without_its_url_uses_no_browser_reader(fake, env):
    env(FIRECRAWL_URL="http://fc", WEB_READER="crawl4ai")
    _direct_403(fake)
    fake.routes["POST fc/v1/scrape"] = lambda req: pytest.fail("firecrawl must not be called")
    text, why, reader = _read()
    assert text == "" and reader == "" and "crawl4ai" not in why


def test_unknown_selector_behaves_as_auto(env):
    env(FIRECRAWL_URL="http://fc", CRAWL4AI_URL="http://c4", WEB_READER="nonsense")
    assert config.settings().page_readers() == ("firecrawl", "crawl4ai")


def test_neither_configured_unchanged(fake, env):
    env()
    _direct_403(fake)
    text, why, reader = _read()
    assert (text, reader) == ("", "")
    assert config.settings().page_readers() == ()
    assert "firecrawl" not in why and "crawl4ai" not in why


def test_only_firecrawl_unchanged(fake, env):
    env(FIRECRAWL_URL="http://fc")
    _direct_403(fake)
    fake.routes["POST fc/v1/scrape"] = lambda req: httpx.Response(200, json={"data": {"markdown": LONG_TEXT}})
    assert _read()[2] == "firecrawl"
    assert config.settings().page_readers() == ("firecrawl",)


def test_token_not_in_settings_repr(env):
    env(CRAWL4AI_URL="http://c4", CRAWL4AI_API_TOKEN="s3cret")
    assert "s3cret" not in repr(config.settings())


def test_blocked_private_url_never_reaches_crawl4ai(fake, env):
    """The SSRF check in research._read runs before any reader of the chain."""
    from assist import research
    env(CRAWL4AI_URL="http://c4")
    fake.routes["POST c4/md"] = lambda req: pytest.fail("must not be called")
    assert asyncio.run(research._read({"url": "http://internal.local/x"})) is None


def test_firecrawl_active_follows_web_reader(env):
    """WEB_READER=crawl4ai keeps FIRECRAWL_URL configured but switches Firecrawl off."""
    env(FIRECRAWL_URL="http://fc", CRAWL4AI_URL="http://c4")
    assert config.settings().firecrawl_active()                      # auto
    env(WEB_READER="firecrawl")
    assert config.settings().firecrawl_active()
    env(WEB_READER="crawl4ai")
    assert not config.settings().firecrawl_active()
    assert config.settings().firecrawl_url == "http://fc"           # still configured
    assert config.settings().page_readers() == ("crawl4ai",)


def test_search_fallback_skips_firecrawl_when_switched_off(fake, env):
    """The /v1/search fallback must not call Firecrawl when WEB_READER=crawl4ai."""
    from assist import research
    env(FIRECRAWL_URL="http://fc", CRAWL4AI_URL="http://c4", WEB_READER="crawl4ai")
    called = []
    fake.routes["POST fc/v1/search"] = lambda req: (called.append(1), httpx.Response(200, json={"data": []}))[1]
    asyncio.run(research._search("anything", {}))
    assert called == []


BLOCK_PAGE = ("[ ![](https://example.test/x) ](https://example.test) # Prove your humanity "
              "We’re committed to safety and security. But not for bots. Complete the "
              "challenge below and let us know you’re a real person. " * 2)


def test_blocked_page_detector():
    assert research_read.blocked_page(BLOCK_PAGE)
    assert research_read.blocked_page("You've been blocked by network security. " * 10)
    assert not research_read.blocked_page(LONG_TEXT)
    assert not research_read.blocked_page("")
    # a long article that merely mentions a captcha is not a block page
    assert not research_read.blocked_page(("A guide to CAPTCHA design. " * 400) + " just a moment")


def test_crawl4ai_block_page_falls_through_as_blocked(fake, env):
    env(CRAWL4AI_URL="http://c4")
    _direct_403(fake)
    fake.routes["POST c4/md"] = lambda req: httpx.Response(200, json={"success": True, "markdown": BLOCK_PAGE})
    text, why, reader = _read()
    assert text == "" and reader == ""
    assert "crawl4ai_blocked" in why
