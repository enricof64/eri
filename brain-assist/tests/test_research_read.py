# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for research_read module: page reading chain (direct → firecrawl → reader)."""
import asyncio
import json
import os
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from assist import research_read
from assist.mcp_client import netguard


# Long placeholder text for testing
LONG_TEXT = "Monstera care: water when the topsoil is dry. " * 20

# HTML with navigation and article content
HTML_WITH_ARTICLE = """
<html>
<head><title>Main Article</title></head>
<body>
<nav><p>Navigation menu</p></nav>
<article><p>""" + LONG_TEXT + """</p></article>
</body>
</html>
"""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Isolated test environment with mocked netguard resolver."""
    monkeypatch.setenv("BG_STORE", str(tmp_path / "tasks.sqlite"))
    monkeypatch.setenv("FIRECRAWL_URL", "http://firecrawl")
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: (
        ["93.184.216.34"] if host.endswith(".example") else ["127.0.0.1"]))


def test_direct_403_firecrawl_200_uses_firecrawl(fake):
    """Direct gets 403, firecrawl returns markdown: should use firecrawl."""
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(403)
    fake.routes["POST firecrawl/v1/scrape"] = lambda req: httpx.Response(
        200, json={"data": {"markdown": LONG_TEXT}})

    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))

    assert text == LONG_TEXT
    assert reader == "firecrawl"
    assert why == ""


def test_firecrawl_408_retries_once_then_succeeds(fake):
    """Firecrawl returns 408 first, then 200: should retry."""
    call_count = [0]

    async def mock_sleep(duration):
        pass

    sleep_calls = []

    async def track_sleep(duration):
        sleep_calls.append(duration)

    # Simulate 408 then 200
    responses = [
        httpx.Response(408),
        httpx.Response(200, json={"data": {"markdown": LONG_TEXT}})
    ]
    response_iter = iter(responses)

    fake.routes["POST firecrawl/v1/scrape"] = lambda req: next(response_iter)

    # Patch _sleep to track calls
    original_sleep = research_read._sleep
    research_read._sleep = track_sleep

    try:
        text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))

        assert text == LONG_TEXT
        assert reader == "firecrawl"
        # Check that sleep was called
        assert len(sleep_calls) > 0
    finally:
        research_read._sleep = original_sleep


def test_all_fail_direct_403_firecrawl_408_uses_reader(fake, monkeypatch):
    """All direct/firecrawl fail, reader configured and works."""
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(403)

    # Firecrawl 408 twice
    fc_calls = [0]
    def fc_handler(req):
        fc_calls[0] += 1
        if fc_calls[0] == 2:
            return httpx.Response(408)
        return httpx.Response(408)

    fake.routes["POST firecrawl/v1/scrape"] = fc_handler

    # Configure reader
    monkeypatch.setenv("RESEARCH_READER_URL", "http://reader/read?u={url}")
    fake.routes["GET reader/read"] = lambda req: httpx.Response(200, text=LONG_TEXT)

    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))

    assert text == LONG_TEXT
    assert reader == "reader"
    assert why == ""


def test_all_fail_without_reader_returns_empty_why_contains_both_errors(fake):
    """All readers fail, no fallback reader configured."""
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(403)

    # Firecrawl fails twice with 408
    fc_calls = [0]
    def fc_handler(req):
        fc_calls[0] += 1
        return httpx.Response(408)

    fake.routes["POST firecrawl/v1/scrape"] = fc_handler

    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))

    assert text == ""
    assert reader == ""
    assert "http_403" in why
    assert "firecrawl_408" in why


def test_direct_sends_browser_user_agent(fake):
    """Direct request includes browser User-Agent header."""
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(
        200, text=LONG_TEXT, headers={"content-type": "text/html"})

    asyncio.run(research_read.read_chain("https://one.example/a", 4000))

    # Find requests (netguard pins them to IP but uses Host header)
    direct_calls = [r for r in fake.calls if r.headers.get("host") == "one.example"
                   and r.url.path == "/a"]
    assert len(direct_calls) > 0
    req = direct_calls[0]
    ua = req.headers.get("user-agent", "")
    assert "Chrome" in ua and "Mozilla" in ua


def test_html_with_article_extracts_article_only(fake):
    """HTML with <nav> + <article>: should extract only article text."""
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(
        200, text=HTML_WITH_ARTICLE, headers={"content-type": "text/html"})

    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))

    assert "Navigation menu" not in text
    assert "Monstera care" in text
    assert reader == "direct"


def test_pdf_extraction_via_monkeypatch(fake, monkeypatch):
    """PDF served with application/pdf ctype: should extract text."""
    # Monkeypatch pdf_text to return our test text
    monkeypatch.setattr(research_read, "pdf_text",
                       lambda body, max_pages=40: LONG_TEXT)

    pdf_body = b"%PDF-1.4 fake pdf content"
    fake.routes["GET one.example/a.pdf"] = lambda req: httpx.Response(
        200, content=pdf_body, headers={"content-type": "application/pdf"})

    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a.pdf", 4000))

    assert text == LONG_TEXT
    assert reader == "direct"


def test_pdf_text_unit_invalid_pdf(fake):
    """pdf_text on invalid input returns empty string."""
    result = research_read.pdf_text(b"not a pdf")
    assert result == ""


def test_relevant_sections_long_text_with_filler_and_one_match(fake):
    """relevant_sections keeps leading text, finds late paragraph with term, uses […]."""
    text = (
        "Start of document with some intro text. " * 5 +
        "\n" +
        "Filler paragraph about other topics. " * 15 +
        "\n" +
        "Important: this paragraph contains repotting information. " +
        "\n" +
        "End paragraph."
    )

    result = research_read.relevant_sections(text, ["repotting"], 500)

    # Should contain the matched paragraph
    assert "repotting" in result
    # Should have gap marker
    assert "[…]" in result
    # Should be under limit
    assert len(result) <= 500


def test_relevant_sections_short_text_returned_unchanged(fake):
    """relevant_sections: short text returned as-is."""
    short_text = "Short text about plants."
    result = research_read.relevant_sections(short_text, ["plants"], 1000)
    assert result == short_text


def test_old_reddit_rewrites_url(fake):
    """old_reddit converts www.reddit.com to old.reddit.com."""
    url = "https://www.reddit.com/r/gardening/comments/xyz"
    result = research_read.old_reddit(url)
    assert "old.reddit.com" in result
    assert result.startswith("https://")


def test_old_reddit_non_reddit_url_unchanged(fake):
    """old_reddit leaves non-Reddit URLs unchanged."""
    url = "https://example.com/article"
    result = research_read.old_reddit(url)
    assert result == url


def test_main_text_extracts_title_and_content(fake):
    """main_text extracts title from <title> and content from HTML."""
    title, text = research_read.main_text(HTML_WITH_ARTICLE)
    assert title == "Main Article"
    assert "Monstera" in text


def test_html_without_article_uses_full_text(fake):
    """HTML without <article> uses full page text."""
    html = f"<html><head><title>Page</title></head><body><p>{LONG_TEXT}</p></body></html>"
    title, text = research_read.main_text(html)
    assert title == "Page"
    assert "Monstera" in text


def test_thin_content_returns_empty_direct(fake):
    """Content < MIN_TEXT returns ("", "thin")."""
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(
        200, text="<html><body>Too short.</body></html>",
        headers={"content-type": "text/html"})

    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))

    # Direct should return empty due to thin content
    assert text == ""
    assert why != ""  # Contains the failure reasons


def test_pdf_empty_less_than_min_text(fake, monkeypatch):
    """PDF with < MIN_TEXT extracted returns error."""
    monkeypatch.setattr(research_read, "pdf_text", lambda body, max_pages=40: "Too short")

    pdf_body = b"%PDF-1.4 fake"
    fake.routes["GET one.example/a.pdf"] = lambda req: httpx.Response(
        200, content=pdf_body, headers={"content-type": "application/pdf"})

    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a.pdf", 4000))

    assert text == ""
    assert "pdf_empty" in why


def test_fallback_reader_with_html_content_parsed(fake, monkeypatch):
    """Fallback reader returns HTML: should parse it."""
    monkeypatch.setenv("RESEARCH_READER_URL", "http://reader/read?u={url}")

    fake.routes["GET one.example/a"] = lambda req: httpx.Response(403)
    fake.routes["POST firecrawl/v1/scrape"] = lambda req: httpx.Response(408)
    fake.routes["GET reader/read"] = lambda req: httpx.Response(
        200, text=HTML_WITH_ARTICLE, headers={"content-type": "text/html"})

    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))

    assert "Monstera" in text
    assert reader == "reader"


def test_http_error_responses_mapped_correctly(fake):
    """HTTP errors map to error codes."""
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(500)

    text, why = asyncio.run(research_read.direct("https://one.example/a", 4000))

    assert text == ""
    assert why == "http_500"


def test_blocked_url_returns_blocked_url(fake):
    """Invalid/blocked URL returns blocked_url."""
    # Try a private address that will be blocked by netguard
    text, why = asyncio.run(
        research_read.direct("http://192.168.0.1/admin", 4000))

    assert text == ""
    assert why == "blocked_url"


def test_firecrawl_timeout_handled(fake):
    """Firecrawl timeout returns firecrawl_timeout."""
    def timeout_handler(req):
        raise httpx.TimeoutException("timeout")

    fake.routes["POST firecrawl/v1/scrape"] = timeout_handler
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(403)

    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))

    assert text == ""
    assert "firecrawl_timeout" in why


def test_relevant_sections_respects_hard_limit(fake):
    """relevant_sections hard-cuts at limit even if mid-paragraph."""
    long_para = "x" * 10000
    text = long_para

    result = research_read.relevant_sections(text, [], 500)

    assert len(result) <= 500


def test_firecrawl_respects_limit(fake):
    """Firecrawl result is passed through relevant_sections with limit."""
    very_long_markdown = "Text about content. " * 500
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(403)
    fake.routes["POST firecrawl/v1/scrape"] = lambda req: httpx.Response(
        200, json={"data": {"markdown": very_long_markdown}})

    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 500))

    assert len(text) <= 500


def test_direct_timeout_returns_timeout(fake):
    """Direct reader timeout returns timeout."""
    def timeout_handler(req):
        raise httpx.TimeoutException("timeout")

    fake.routes["GET one.example/a"] = timeout_handler

    text, why = asyncio.run(research_read.direct("https://one.example/a", 4000))

    assert text == ""
    assert why == "timeout"


def test_terms_parameter_used_in_relevant_sections(fake):
    """relevant_sections uses terms to score paragraphs."""
    text = (
        "Generic intro text. " * 3 +
        "\n" +
        "This paragraph is about gardening and watering." +
        "\n" +
        "Another generic paragraph."
    )

    result = research_read.relevant_sections(text, ["watering"], 200)

    # Should prioritize paragraph with "watering"
    assert "watering" in result


def test_fallback_reader_no_reader_url_configured(fake, monkeypatch):
    """Fallback reader with no RESEARCH_READER_URL returns no_reader."""
    monkeypatch.delenv("RESEARCH_READER_URL", raising=False)

    text, why = asyncio.run(research_read.fallback_reader("https://one.example/a", 4000))

    assert text == ""
    assert why == "no_reader"


def test_fallback_reader_invalid_template(fake, monkeypatch):
    """Fallback reader with template missing {url} returns no_reader."""
    monkeypatch.setenv("RESEARCH_READER_URL", "http://reader/read")

    text, why = asyncio.run(research_read.fallback_reader("https://one.example/a", 4000))

    assert text == ""
    assert why == "no_reader"


def test_firecrawl_not_configured_skipped(fake, monkeypatch):
    """When firecrawl_url not set, firecrawl reader is skipped."""
    monkeypatch.setenv("FIRECRAWL_URL", "")
    from assist import config
    config.reset()

    fake.routes["GET one.example/a"] = lambda req: httpx.Response(403)
    monkeypatch.setenv("RESEARCH_READER_URL", "http://reader/read?u={url}")
    fake.routes["GET reader/read"] = lambda req: httpx.Response(200, text=LONG_TEXT)

    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))

    # Should skip firecrawl and go straight to reader
    assert reader == "reader"
    assert text == LONG_TEXT
