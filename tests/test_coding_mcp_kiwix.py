# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for Kiwix offline docs (search_offline_docs, read_offline_doc MCP tools)."""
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
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def kiwix_module():
    return _load("kiwix_module", "eri-coding-mcp/kiwix.py")


def _mock_catalog_response() -> bytes:
    """Return a valid Kiwix catalog XML response."""
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>Stack Overflow</title>
    <name>stackoverflow.com_en_all</name>
    <language>en</language>
    <link href="/content/stackoverflow.com_en_all_2025-01" type="text/html"/>
  </entry>
  <entry>
    <title>DevDocs Python</title>
    <name>devdocs_en_python</name>
    <language>en</language>
    <link href="/content/devdocs_en_python_2025-02" type="text/html"/>
  </entry>
  <entry>
    <title>Arch Wiki</title>
    <name>archlinux_en_all</name>
    <language>en</language>
    <link href="/content/archlinux_en_all_2025-03" type="text/html"/>
  </entry>
  <entry>
    <title>Wikipedia English</title>
    <name>wikipedia_en_all</name>
    <language>en</language>
    <link href="/content/wikipedia_en_all_maxi_2025-04" type="text/html"/>
  </entry>
  <entry>
    <title>Cooking Stack Exchange</title>
    <name>cooking.stackexchange.com_en_all</name>
    <language>en</language>
    <link href="/content/cooking.stackexchange.com_en_all_2025-05" type="text/html"/>
  </entry>
</feed>"""


def _mock_search_response(num_items: int = 2) -> bytes:
    """Return a valid Kiwix search RSS response."""
    items = []
    for i in range(num_items):
        items.append(f"""  <item>
    <title>Result {i+1}: Python Dict</title>
    <link>/content/devdocs_en_python_2025-02/s/docs/python/dict</link>
    <description>Python dictionary: <b>dict</b> mapping keys to values.</description>
  </item>""")

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    {chr(10).join(items)}
  </channel>
</rss>""".encode()


def _mock_html_response() -> bytes:
    """Return a valid HTML article response."""
    return b"""<!DOCTYPE html>
<html>
<head><title>Test Article</title></head>
<body>
  <h1>Python Dictionary</h1>
  <p>A dict is an unordered mapping.</p>
  <h2>Usage</h2>
  <p>Create with <code>d = {}</code>.</p>
  <pre>
for key, value in d.items():
    print(key, value)
  </pre>
  <p>Dicts are mutable and widely used.</p>
  <script>console.log("ignored");</script>
  <nav>Navigation ignored</nav>
</body>
</html>"""


class MockHandler:
    """Mock HTTP handler for Kiwix requests."""

    def __init__(self):
        self.requests = []
        self.catalog_down = False
        self.search_down = False
        self.search_error = None  # "400" or "404"
        self.article_down = False
        self.article_404 = False

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)

        if req.url.host == "kiwix.test" and req.url.path == "/catalog/v2/entries":
            if self.catalog_down:
                raise httpx.ConnectError("test error")
            return httpx.Response(200, content=_mock_catalog_response())

        if req.url.host == "kiwix.test" and req.url.path == "/search":
            if self.search_down:
                raise httpx.ConnectError("test error")
            if self.search_error == "400":
                return httpx.Response(400, content=b"""<?xml version="1.0"?>
<detail>No such book: bad_id</detail>""")
            if self.search_error == "404":
                return httpx.Response(404, content=b"Not found")
            return httpx.Response(200, content=_mock_search_response())

        if req.url.host == "kiwix.test" and "/content/" in req.url.path:
            if self.article_down:
                raise httpx.ConnectError("test error")
            if self.article_404:
                return httpx.Response(404)
            return httpx.Response(200, content=_mock_html_response())

        return httpx.Response(404, json={"detail": "not mocked"})


@pytest.fixture
def handler():
    """Provide a mock HTTP handler."""
    return MockHandler()


@pytest.fixture
def mock_http(handler, monkeypatch, kiwix_module):
    """Setup mock HTTP for Kiwix requests."""
    kiwix_module.reset_cache()
    real = httpx.AsyncClient

    def client(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real(*a, **kw)
    monkeypatch.setattr(httpx, "AsyncClient", client)
    yield handler
    kiwix_module.reset_cache()


# ── Unit tests for kiwix module ────────────────────────────────────────────


def test_kiwix_catalog_parsing(mock_http, kiwix_module):
    """Catalog parsing extracts book ID from /content/ link."""
    async def coro():
        catalog = await kiwix_module.fetch_catalog("http://kiwix.test")
        assert len(catalog) == 5
        assert "stackoverflow.com_en_all_2025-01" in catalog
        assert "devdocs_en_python_2025-02" in catalog
        wiki = catalog["wikipedia_en_all_maxi_2025-04"]
        assert wiki["name"] == "wikipedia_en_all"
        assert wiki["title"] == "Wikipedia English"
    asyncio.run(coro())


def test_kiwix_catalog_caching(mock_http, kiwix_module):
    """Catalog is cached for 600s per base URL."""
    async def coro():
        kiwix_module.reset_cache()
        initial_calls = len(mock_http.requests)
        catalog1 = await kiwix_module.fetch_catalog("http://kiwix.test")
        first_calls = len(mock_http.requests)
        catalog2 = await kiwix_module.fetch_catalog("http://kiwix.test")
        assert len(mock_http.requests) == first_calls  # No new request
        assert catalog1 == catalog2
    asyncio.run(coro())


def test_kiwix_resolve_default_no_wikipedia(mock_http, kiwix_module):
    """Default (None source): returns programming books only, not wikipedia/cooking."""
    async def coro():
        catalog = await kiwix_module.fetch_catalog("http://kiwix.test")
        books = kiwix_module.resolve(None, catalog)
        ids = [b for b in books if b in catalog]
        names = {catalog[b]["name"] for b in ids}
        assert "wikipedia_en_all" not in names
        assert "cooking.stackexchange.com_en_all" not in names
        assert "stackoverflow.com_en_all" in names
        assert "devdocs_en_python" in names
        assert "archlinux_en_all" in names
    asyncio.run(coro())


def test_kiwix_resolve_stackoverflow(mock_http, kiwix_module):
    """resolve('stackoverflow') -> Stack Overflow books only."""
    async def coro():
        catalog = await kiwix_module.fetch_catalog("http://kiwix.test")
        books = kiwix_module.resolve("stackoverflow", catalog)
        assert "stackoverflow.com_en_all_2025-01" in books
        assert len(books) == 1
    asyncio.run(coro())


def test_kiwix_resolve_stackexchange(mock_http, kiwix_module):
    """resolve('stackexchange') -> all Stack Exchange sites."""
    async def coro():
        catalog = await kiwix_module.fetch_catalog("http://kiwix.test")
        books = kiwix_module.resolve("stackexchange", catalog)
        assert "stackoverflow.com_en_all_2025-01" in books
        assert "cooking.stackexchange.com_en_all_2025-05" in books
    asyncio.run(coro())


def test_kiwix_resolve_devdocs(mock_http, kiwix_module):
    """resolve('devdocs') -> DevDocs books."""
    async def coro():
        catalog = await kiwix_module.fetch_catalog("http://kiwix.test")
        books = kiwix_module.resolve("devdocs", catalog)
        assert "devdocs_en_python_2025-02" in books
    asyncio.run(coro())


def test_kiwix_resolve_linux(mock_http, kiwix_module):
    """resolve('linux') -> Linux-related books."""
    async def coro():
        catalog = await kiwix_module.fetch_catalog("http://kiwix.test")
        books = kiwix_module.resolve("linux", catalog)
        assert "archlinux_en_all_2025-03" in books
    asyncio.run(coro())


def test_kiwix_resolve_archlinux(mock_http, kiwix_module):
    """resolve('archlinux') or resolve('arch')."""
    async def coro():
        catalog = await kiwix_module.fetch_catalog("http://kiwix.test")
        books1 = kiwix_module.resolve("archlinux", catalog)
        books2 = kiwix_module.resolve("arch", catalog)
        assert "archlinux_en_all_2025-03" in books1
        assert "archlinux_en_all_2025-03" in books2
    asyncio.run(coro())


def test_kiwix_resolve_wikipedia_explicit(mock_http, kiwix_module):
    """resolve('wikipedia') -> allowed when explicitly named."""
    async def coro():
        catalog = await kiwix_module.fetch_catalog("http://kiwix.test")
        books = kiwix_module.resolve("wikipedia", catalog)
        assert "wikipedia_en_all_maxi_2025-04" in books
    asyncio.run(coro())


def test_kiwix_resolve_substring_match(mock_http, kiwix_module):
    """resolve('python') -> substring match in name."""
    async def coro():
        catalog = await kiwix_module.fetch_catalog("http://kiwix.test")
        books = kiwix_module.resolve("python", catalog)
        assert "devdocs_en_python_2025-02" in books
    asyncio.run(coro())


def test_kiwix_search_empty_query(mock_http, kiwix_module):
    """search: empty query returns error."""
    async def coro():
        ok, text = await kiwix_module.search("http://kiwix.test", "")
        assert ok is False
        assert "needed" in text.lower()
    asyncio.run(coro())


def test_kiwix_search_success(mock_http, kiwix_module):
    """search: successful search returns results with titles, book, path, snippet."""
    async def coro():
        ok, text = await kiwix_module.search("http://kiwix.test", "python dict", "devdocs")
        assert ok is True
        assert "Result 1" in text
        assert "devdocs_en_python_2025-02" in text
        assert "/s/docs/python/dict" in text
        assert "read_offline_doc(path)" in text
    asyncio.run(coro())


def test_kiwix_search_snippet_cleaning(mock_http, kiwix_module):
    """search: HTML tags stripped from descriptions."""
    async def coro():
        ok, text = await kiwix_module.search("http://kiwix.test", "dict", "devdocs", 1)
        assert ok is True
        assert "<b>" not in text
        # <b> is an XML child of <description>: the text after it is kept too
        assert "Python dictionary: dict mapping keys to values" in text
    asyncio.run(coro())


def test_kiwix_search_source_not_found(mock_http, kiwix_module):
    """search: unknown source returns 'not found' error."""
    async def coro():
        ok, text = await kiwix_module.search("http://kiwix.test", "test", "unknown_src")
        assert ok is False
        assert "not found" in text.lower()
        assert "Available:" in text
    asyncio.run(coro())


def test_kiwix_search_unreachable(mock_http, kiwix_module):
    """search: unreachable server."""
    async def coro():
        mock_http.search_down = True
        ok, text = await kiwix_module.search("http://kiwix.test", "test")
        assert ok is False
        assert "unreachable" in text.lower()
        assert "ConnectError" in text
    asyncio.run(coro())


def test_kiwix_search_error_400_with_detail(mock_http, kiwix_module):
    """search: 400 error with <detail> tag."""
    async def coro():
        mock_http.search_error = "400"
        ok, text = await kiwix_module.search("http://kiwix.test", "test")
        assert ok is False
        assert "No such book" in text
    asyncio.run(coro())


def test_kiwix_html_to_text_headings_and_code(kiwix_module):
    """html_to_text preserves headings and code blocks."""
    html = "<h2>Loop</h2><pre>for k in d:\n    print(k)</pre><p>a   b</p>"
    text = kiwix_module.html_to_text(html)
    assert "## Loop" in text
    assert "```\nfor k in d:\n    print(k)\n```" in text
    assert "a b" in text  # Whitespace collapsed


def test_kiwix_read_success(mock_http, kiwix_module):
    """read: reads HTML and converts to text."""
    async def coro():
        ok, text = await kiwix_module.read("http://kiwix.test",
                                           "devdocs_en_python_2025-02/s/docs/python/dict")
        assert ok is True
        assert "Test Article" in text
        assert "# Python Dictionary" in text
        assert "`d = {}`" in text
        assert "```" in text
        assert "ignored" not in text  # Script removed
        assert "Navigation ignored" not in text
    asyncio.run(coro())


def test_kiwix_read_path_normalization_full_url(mock_http, kiwix_module):
    """read: extracts path from full URL."""
    async def coro():
        ok, text = await kiwix_module.read("http://kiwix.test",
                                           "http://kiwix.test/content/devdocs_en_python_2025-02/path")
        assert ok is True
        assert "Python Dictionary" in text
    asyncio.run(coro())


def test_kiwix_read_path_normalization_slash(mock_http, kiwix_module):
    """read: strips leading '/' and '/content/'."""
    async def coro():
        ok, text = await kiwix_module.read("http://kiwix.test",
                                           "/content/devdocs_en_python_2025-02/path")
        assert ok is True
        assert "Python Dictionary" in text
    asyncio.run(coro())


def test_kiwix_read_empty_path(mock_http, kiwix_module):
    """read: rejects empty path."""
    async def coro():
        ok, text = await kiwix_module.read("http://kiwix.test", "")
        assert ok is False
        assert "Invalid path" in text
    asyncio.run(coro())


def test_kiwix_read_path_traversal(mock_http, kiwix_module):
    """read: rejects '..' in path."""
    async def coro():
        ok, text = await kiwix_module.read("http://kiwix.test", "book/../../etc/passwd")
        assert ok is False
        assert "Invalid path" in text
    asyncio.run(coro())


def test_kiwix_read_path_with_embedded_scheme(mock_http, kiwix_module):
    """read: rejects paths with '://' after normalization."""
    async def coro():
        # A path like "x://evil.com" contains "://" after normalization
        ok, text = await kiwix_module.read("http://kiwix.test", "x://evil.com")
        assert ok is False
        assert "Invalid path" in text
    asyncio.run(coro())


def test_kiwix_read_404(mock_http, kiwix_module):
    """read: 404 returns 'not found'."""
    async def coro():
        mock_http.article_404 = True
        ok, text = await kiwix_module.read("http://kiwix.test", "devdocs_en_python_2025-02/x")
        assert ok is False
        assert "not found" in text.lower()
    asyncio.run(coro())


def test_kiwix_read_unreachable(mock_http, kiwix_module):
    """read: unreachable server."""
    async def coro():
        mock_http.article_down = True
        ok, text = await kiwix_module.read("http://kiwix.test", "devdocs_en_python_2025-02/path")
        assert ok is False
        assert "unreachable" in text.lower()
    asyncio.run(coro())


def test_kiwix_read_max_chars_clamping(mock_http, kiwix_module):
    """read: clamps max_chars to 500-20000."""
    async def coro():
        ok_low, text_low = await kiwix_module.read("http://kiwix.test", "devdocs_en_python_2025-02/path",
                                                    max_chars=10)
        assert ok_low is True
        assert len(text_low) > 0  # Clamped to 500, but actual content is smaller

        ok_high, text_high = await kiwix_module.read("http://kiwix.test", "devdocs_en_python_2025-02/path",
                                                      max_chars=999999)
        assert ok_high is True
        assert len(text_high) < 20100  # Clamped to 20000
    asyncio.run(coro())


# ── MCP integration tests ──────────────────────────────────────────────────────


@pytest.fixture
def coding_with_kiwix(monkeypatch):
    """Load server.py with KIWIX_URL set."""
    monkeypatch.setenv("KIWIX_URL", "http://kiwix.test")
    monkeypatch.setenv("CODING_OWNERS", "alice")
    return _load("coding_mcp_with_kiwix", "eri-coding-mcp/server.py")


@pytest.fixture
def coding_without_kiwix(monkeypatch):
    """Load server.py without KIWIX_URL."""
    monkeypatch.delenv("KIWIX_URL", raising=False)
    return _load("coding_mcp_no_kiwix", "eri-coding-mcp/server.py")


def test_tools_absent_without_kiwix_url(coding_without_kiwix):
    """Tools absent when KIWIX_URL is not set."""
    tools = asyncio.run(coding_without_kiwix.mcp.list_tools())
    names = {t.name for t in tools}
    assert "search_offline_docs" not in names
    assert "read_offline_doc" not in names


def test_tools_present_with_kiwix_url(coding_with_kiwix):
    """Tools present when KIWIX_URL is set."""
    tools = asyncio.run(coding_with_kiwix.mcp.list_tools())
    names = {t.name for t in tools}
    assert "search_offline_docs" in names
    assert "read_offline_doc" in names


def test_kiwix_tool_search_wraps_result(monkeypatch, coding_with_kiwix, mock_http):
    """search_offline_docs tool wraps success in external-content."""
    def as_alice():
        tok = SimpleNamespace(claims={"user_scope": "alice", "allowed_scopes": ["alice"],
                                      "primary": "alice"})
        monkeypatch.setattr(brain_auth, "get_access_token", lambda: tok)
        monkeypatch.setattr(coding_with_kiwix, "get_access_token", lambda: tok)

    as_alice()
    result = asyncio.run(coding_with_kiwix.search_offline_docs(query="python dict", source="devdocs"))
    assert "<external-content source=\"kiwix\"" in result
    assert "Result 1" in result
    assert "</external-content>" in result


def test_kiwix_tool_search_error_not_wrapped(monkeypatch, coding_with_kiwix, mock_http):
    """search_offline_docs error is not wrapped."""
    def as_alice():
        tok = SimpleNamespace(claims={"user_scope": "alice", "allowed_scopes": ["alice"],
                                      "primary": "alice"})
        monkeypatch.setattr(brain_auth, "get_access_token", lambda: tok)
        monkeypatch.setattr(coding_with_kiwix, "get_access_token", lambda: tok)

    as_alice()
    result = asyncio.run(coding_with_kiwix.search_offline_docs(query="test", source="unknown"))
    assert "<external-content" not in result
    assert "not found" in result.lower()


def test_kiwix_tool_read_wraps_result(monkeypatch, coding_with_kiwix, mock_http):
    """read_offline_doc tool wraps success in external-content."""
    def as_alice():
        tok = SimpleNamespace(claims={"user_scope": "alice", "allowed_scopes": ["alice"],
                                      "primary": "alice"})
        monkeypatch.setattr(brain_auth, "get_access_token", lambda: tok)
        monkeypatch.setattr(coding_with_kiwix, "get_access_token", lambda: tok)

    as_alice()
    result = asyncio.run(coding_with_kiwix.read_offline_doc(path="devdocs_en_python_2025-02/path"))
    assert "<external-content source=\"kiwix\"" in result
    assert "Python Dictionary" in result
    assert "</external-content>" in result


def test_kiwix_tool_read_error_not_wrapped(monkeypatch, coding_with_kiwix, mock_http):
    """read_offline_doc error is not wrapped."""
    def as_alice():
        tok = SimpleNamespace(claims={"user_scope": "alice", "allowed_scopes": ["alice"],
                                      "primary": "alice"})
        monkeypatch.setattr(brain_auth, "get_access_token", lambda: tok)
        monkeypatch.setattr(coding_with_kiwix, "get_access_token", lambda: tok)

    as_alice()
    result = asyncio.run(coding_with_kiwix.read_offline_doc(path=""))
    assert "<external-content" not in result
    assert "Invalid path" in result


@pytest.mark.parametrize("bad", ["%2e%2e/%2e%2e/x", "A/%2E%2E/x", "a/..%2fb", "%252e%252e/x", "a%5cb", "a%00b", "a/./b"])
def test_read_refuses_encoded_traversal(kiwix_module, bad):
    hits = []

    def handler(request):
        hits.append(request)
        return httpx.Response(200, text="<p>x</p>")
    real = httpx.AsyncClient
    httpx.AsyncClient = lambda *a, **kw: real(*a, **{**kw, "transport": httpx.MockTransport(handler)})
    try:
        ok, _ = asyncio.run(kiwix_module.read("http://kiwix:8080", bad))
    finally:
        httpx.AsyncClient = real
    assert ok is False and hits == []


def test_read_does_not_follow_redirects(kiwix_module):
    hits = []

    def handler(request):
        hits.append(str(request.url))
        if request.url.path.endswith("start"):
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/x"})
        return httpx.Response(200, text="<p>internal</p>")
    real = httpx.AsyncClient
    httpx.AsyncClient = lambda *a, **kw: real(*a, **{**kw, "transport": httpx.MockTransport(handler)})
    try:
        ok, _ = asyncio.run(kiwix_module.read("http://kiwix:8080", "A/start"))
    finally:
        httpx.AsyncClient = real
    assert ok is False and len(hits) == 1
