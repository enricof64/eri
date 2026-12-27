# SPDX-License-Identifier: MPL-2.0
"""Tests for Kiwix offline knowledge tools (cerca_wiki, leggi_wiki)."""
import asyncio
from typing import Any

import httpx
import pytest

from assist import config, http
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext


ALICE = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice",
                  display_name="Alice")


@pytest.fixture
def kiwix_reset(monkeypatch):
    """Install the opt-in tools for the test, remove them afterwards."""
    from assist.tools import kiwix

    monkeypatch.setenv("KIWIX_URL", "http://kiwix.test:8080")
    config.reset()
    kiwix.install()
    yield
    monkeypatch.delenv("KIWIX_URL")
    kiwix.install()
    kiwix.reset_cache()
    config.reset()
    http.reset(None)


def _mock_catalog_response() -> str:
    """Return a valid Kiwix catalog XML response."""
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>Wikipedia English (all)</title>
    <name>wikipedia_en_all</name>
    <language>en</language>
    <author><name>Wikipedia</name></author>
    <link rel="http://opds-spec.org/image/thumbnail" href="/catalog/v2/illustration/x/?size=48" type="image/png"/>
    <link href="/content/wikipedia_en_all_2026-10" type="text/html"/>
    <author><name>Wikipedia Contributors</name></author>
  </entry>
  <entry>
    <title>Stack Overflow</title>
    <name>stackoverflow.com_en_all</name>
    <language>en</language>
    <link href="/content/stackoverflow.com_en_all_2026-10" type="text/html"/>
    <author><name>Stack Overflow</name></author>
  </entry>
  <entry>
    <title>DevDocs Docker</title>
    <name>devdocs_en_docker</name>
    <language>en</language>
    <link href="/content/devdocs_en_docker_2026-10" type="text/html"/>
    <author><name>DevDocs</name></author>
  </entry>
</feed>"""


def _mock_search_response(num_items: int = 2) -> bytes:
    """Return a valid Kiwix search RSS response."""
    items = []
    for i in range(num_items):
        items.append(f"""  <item>
    <title>Result {i+1}: Python Dict</title>
    <link>/content/devdocs_en_docker_2026-10/python/dict</link>
    <description>Python dictionary type: <b>dict</b> object mapping keys to values.</description>
    <wordCount>150</wordCount>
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
  <p>A Python dict is an unordered mapping.</p>
  <h2>Usage</h2>
  <p>Create with <code>d = {}</code>.</p>
  <pre>
for key, value in d.items():
    print(key, value)
  </pre>
  <p>This is a very long paragraph with lots of text to make the article longer.
  Python dictionaries are mutable, meaning you can add, remove, and modify key-value pairs
  after the dictionary has been created. They are unordered in Python 3.6 and earlier,
  but maintain insertion order in Python 3.7 and later. The dict type is one of the
  fundamental data structures in Python and is widely used for storing and retrieving data.</p>
  <h2>Methods</h2>
  <p>Dictionaries have several useful methods like keys(), values(), items(), get(), pop(),
  update(), and clear(). The keys() method returns all the keys in the dictionary, while
  values() returns all the values. The items() method returns both keys and values as tuples.</p>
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
        self.search_error = None  # "400", "404", "other"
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
<error>Invalid request</error>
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
def mock_http(handler, monkeypatch, kiwix_reset):
    """Setup mock HTTP for Kiwix requests."""
    monkeypatch.setenv("KIWIX_URL", "http://kiwix.test:8080")
    config.reset()
    http.reset(httpx.MockTransport(handler))
    yield handler
    http.reset(None)


def test_catalog_parsing(mock_http):
    """Catalog parsing picks direct <name>, not author name, and extracts book ID from link."""
    async def run():
        from assist.tools.kiwix import _fetch_catalog
        catalog = await _fetch_catalog()

        # Should have 3 books
        assert len(catalog) == 3
        assert "wikipedia_en_all_2026-10" in catalog
        assert "stackoverflow.com_en_all_2026-10" in catalog
        assert "devdocs_en_docker_2026-10" in catalog

        # Check structure
        wiki = catalog["wikipedia_en_all_2026-10"]
        assert wiki["name"] == "wikipedia_en_all"  # Direct <name>, not author
        assert wiki["title"] == "Wikipedia English (all)"
        assert wiki["lang"] == "en"

    asyncio.run(run())


def test_catalog_caching(mock_http):
    """Catalog is cached for 600s."""
    async def run():
        from assist.tools.kiwix import _fetch_catalog, reset_cache

        reset_cache()
        initial_calls = len(mock_http.requests)

        # First fetch
        catalog1 = await _fetch_catalog()
        assert len(catalog1) == 3
        call_count = len(mock_http.requests)

        # Second fetch should use cache
        catalog2 = await _fetch_catalog()
        assert len(mock_http.requests) == call_count  # No new request
        assert catalog1 == catalog2

    asyncio.run(run())


def test_family_mapping_wikipedia(mock_http):
    """Family mapping: 'wikipedia' -> entries starting with 'wikipedia'."""
    async def run():
        from assist.tools.kiwix import _fetch_catalog, resolve

        catalog = await _fetch_catalog()
        books = resolve("wikipedia", catalog)
        assert len(books) == 1
        assert books[0] == "wikipedia_en_all_2026-10"

    asyncio.run(run())


def test_family_mapping_stackoverflow(mock_http):
    """Family mapping: 'stackoverflow' -> entries starting with 'stackoverflow.com'."""
    async def run():
        from assist.tools.kiwix import _fetch_catalog, resolve

        catalog = await _fetch_catalog()
        books = resolve("stackoverflow", catalog)
        assert len(books) == 1
        assert books[0] == "stackoverflow.com_en_all_2026-10"

    asyncio.run(run())


def test_family_mapping_stackexchange(mock_http):
    """Family mapping: 'stackexchange' includes SO and other Q&A sites."""
    async def run():
        from assist.tools.kiwix import _fetch_catalog, resolve

        catalog = await _fetch_catalog()
        books = resolve("stackexchange", catalog)
        # Should include stackoverflow
        assert "stackoverflow.com_en_all_2026-10" in books

    asyncio.run(run())


def test_family_mapping_devdocs(mock_http):
    """Family mapping: 'devdocs' -> entries starting with 'devdocs_'."""
    async def run():
        from assist.tools.kiwix import _fetch_catalog, resolve

        catalog = await _fetch_catalog()
        books = resolve("devdocs", catalog)
        assert len(books) == 1
        assert books[0] == "devdocs_en_docker_2026-10"

    asyncio.run(run())


def test_family_mapping_default_empty_fonte(mock_http):
    """Default (empty fonte): union of wikipedia + stackexchange + devdocs."""
    async def run():
        from assist.tools.kiwix import _fetch_catalog, resolve

        catalog = await _fetch_catalog()
        books = resolve(None, catalog)
        assert len(books) == 3  # All three families present

    asyncio.run(run())


def test_family_mapping_substring(mock_http):
    """Family mapping: substring match on name/id (e.g. 'docker' -> devdocs_en_docker)."""
    async def run():
        from assist.tools.kiwix import _fetch_catalog, resolve

        catalog = await _fetch_catalog()
        books = resolve("docker", catalog)
        assert "devdocs_en_docker_2026-10" in books

    asyncio.run(run())


def test_family_mapping_unknown_fonte(mock_http):
    """Family mapping: unknown fonte returns empty list."""
    async def run():
        from assist.tools.kiwix import _fetch_catalog, resolve

        catalog = await _fetch_catalog()
        books = resolve("nonexistent_book", catalog)
        assert books == []

    asyncio.run(run())


def test_cerca_wiki_empty_query(mock_http):
    """cerca_wiki: empty query returns error."""
    async def run():
        handler = REGISTRY["cerca_wiki"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {"query": ""})
        assert "Serve una query" in result

    asyncio.run(run())


def test_cerca_wiki_success(mock_http):
    """cerca_wiki: successful search returns results with paths."""
    async def run():
        handler = REGISTRY["cerca_wiki"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {"query": "python dict", "fonte": "devdocs"})

        assert "Result 1" in result
        assert "devdocs_en_docker_2026-10" in result
        assert "python/dict" in result
        assert "leggi_wiki(percorso)" in result

    asyncio.run(run())


def test_cerca_wiki_snippet_cleaning(mock_http):
    """cerca_wiki: HTML tags stripped from snippets."""
    async def run():
        handler = REGISTRY["cerca_wiki"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {"query": "python", "fonte": "devdocs", "limite": 1})

        # Should remove <b> tags and unescape
        assert "<b>" not in result
        # the text after a <b> highlight (an XML child) is kept, not cut at it
        assert "Python dictionary type: dict object mapping keys to values" in result

    asyncio.run(run())


def test_cerca_wiki_fonte_not_found(mock_http):
    """cerca_wiki: unknown fonte returns 'non trovata' message."""
    async def run():
        handler = REGISTRY["cerca_wiki"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {"query": "test", "fonte": "unknown_font"})

        assert "non trovata" in result
        assert "Fonti disponibili" in result

    asyncio.run(run())


def test_cerca_wiki_kiwix_disabled(monkeypatch, kiwix_reset):
    """cerca_wiki: disabled when KIWIX_URL is empty."""
    async def run():
        monkeypatch.setenv("KIWIX_URL", "")
        config.reset()

        handler = REGISTRY["cerca_wiki"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {"query": "test"})

        assert "non è configurato" in result

    asyncio.run(run())


def test_cerca_wiki_error_xml_response(mock_http):
    """cerca_wiki: error response with XML detail."""
    async def run():
        mock_http.search_error = "400"

        handler = REGISTRY["cerca_wiki"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {"query": "test", "fonte": "devdocs"})

        assert "No such book" in result

    asyncio.run(run())


def test_cerca_wiki_unreachable(mock_http):
    """cerca_wiki: unreachable server returns 'non raggiungibile'."""
    async def run():
        mock_http.search_down = True

        handler = REGISTRY["cerca_wiki"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {"query": "test"})

        assert "non raggiungibile" in result

    asyncio.run(run())


def test_leggi_wiki_success(mock_http):
    """leggi_wiki: reads HTML and converts to text with headings/code."""
    async def run():
        handler = REGISTRY["leggi_wiki"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {"percorso": "devdocs_en_docker_2026-10/python/dict"})

        assert "Test Article" in result
        assert "# Python Dictionary" in result
        assert "`d = {}`" in result
        assert "```" in result  # Code block marker
        assert "ignored" not in result  # Script content removed
        assert "Navigation ignored" not in result  # Nav removed

    asyncio.run(run())


def test_leggi_wiki_percorso_normalization_with_url(mock_http):
    """leggi_wiki: normalizes full URL to path."""
    async def run():
        handler = REGISTRY["leggi_wiki"].handler
        ctx = ToolContext(principal=ALICE)

        # Pass a full URL
        result = await handler(ctx, {
            "percorso": "http://kiwix.test:8080/content/devdocs_en_docker_2026-10/python/dict"
        })

        assert "Test Article" in result

    asyncio.run(run())


def test_leggi_wiki_percorso_normalization_strip_leading_slash(mock_http):
    """leggi_wiki: strips leading '/' and '/content/'."""
    async def run():
        handler = REGISTRY["leggi_wiki"].handler
        ctx = ToolContext(principal=ALICE)

        result = await handler(ctx, {
            "percorso": "/content/devdocs_en_docker_2026-10/python/dict"
        })

        assert "Test Article" in result

    asyncio.run(run())


def test_leggi_wiki_invalid_percorso_empty(mock_http):
    """leggi_wiki: rejects empty percorso."""
    async def run():
        handler = REGISTRY["leggi_wiki"].handler
        ctx = ToolContext(principal=ALICE)

        result = await handler(ctx, {"percorso": ""})

        assert "non valido" in result

    asyncio.run(run())


def test_leggi_wiki_invalid_percorso_dotdot(mock_http):
    """leggi_wiki: rejects path with '..' (directory traversal)."""
    async def run():
        handler = REGISTRY["leggi_wiki"].handler
        ctx = ToolContext(principal=ALICE)

        result = await handler(ctx, {"percorso": "book/../../etc/passwd"})

        assert "non valido" in result

    asyncio.run(run())


def test_leggi_wiki_invalid_percorso_with_scheme(mock_http):
    """leggi_wiki: rejects percorso with '://' in it (after normalization)."""
    async def run():
        handler = REGISTRY["leggi_wiki"].handler
        ctx = ToolContext(principal=ALICE)

        result = await handler(ctx, {"percorso": "http://evil.com"})

        assert "non valido" in result

    asyncio.run(run())


def test_leggi_wiki_404(mock_http):
    """leggi_wiki: 404 returns 'Articolo non trovato'."""
    async def run():
        mock_http.article_404 = True

        handler = REGISTRY["leggi_wiki"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {"percorso": "devdocs_en_docker_2026-10/nothere"})

        assert "non trovato" in result

    asyncio.run(run())


def test_leggi_wiki_unreachable(mock_http):
    """leggi_wiki: unreachable server."""
    async def run():
        mock_http.article_down = True

        handler = REGISTRY["leggi_wiki"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {"percorso": "devdocs_en_docker_2026-10/python/dict"})

        assert "non raggiungibile" in result

    asyncio.run(run())


def test_leggi_wiki_truncation(mock_http):
    """leggi_wiki: truncates to max_chars with suffix (clamped to 500 min)."""
    async def run():
        handler = REGISTRY["leggi_wiki"].handler
        ctx = ToolContext(principal=ALICE)

        result = await handler(ctx, {
            "percorso": "devdocs_en_docker_2026-10/python/dict",
            "max_chars": 50  # Clamped to 500
        })

        # With clamping to 500, the result should be ~500 chars + suffix
        assert "(troncato)" in result
        assert len(result) < 550

    asyncio.run(run())


def test_leggi_wiki_max_chars_clamping(mock_http):
    """leggi_wiki: clamps max_chars to 500-20000 range."""
    async def run():
        handler = REGISTRY["leggi_wiki"].handler
        ctx = ToolContext(principal=ALICE)

        # Very low value should be clamped to 500
        result_low = await handler(ctx, {
            "percorso": "devdocs_en_docker_2026-10/python/dict",
            "max_chars": 10
        })
        assert len(result_low) >= 500 - 50  # Allow some margin

        # Very high value should be clamped to 20000
        result_high = await handler(ctx, {
            "percorso": "devdocs_en_docker_2026-10/python/dict",
            "max_chars": 999999
        })
        assert len(result_high) < 20100  # Max 20000 + suffix

    asyncio.run(run())


def test_tools_absent_without_kiwix_url(monkeypatch):
    """Optional add-on: no KIWIX_URL = the tools are not registered at all."""
    from assist.tools import kiwix
    monkeypatch.delenv("KIWIX_URL", raising=False)
    assert kiwix.install() is False
    assert "cerca_wiki" not in REGISTRY and "leggi_wiki" not in REGISTRY
    monkeypatch.setenv("KIWIX_URL", "  ")
    assert kiwix.install() is False
    assert "cerca_wiki" not in REGISTRY


def test_tools_present_with_kiwix_url(kiwix_reset):
    """KIWIX_URL set = both tools registered and offered."""
    from assist.tools import CANONICAL, enabled
    assert "cerca_wiki" in REGISTRY and "leggi_wiki" in REGISTRY
    names = [n for n in CANONICAL if n in REGISTRY]
    tail = [n for n in asyncio.run(enabled(names, ALICE))
           if n not in ("piano_lavoro", "github_repo", "elenca_documenti", "conta_documenti",
                         "estrai_da_documenti", "save_skill",
                             "leggi_documento", "camera_privacy",
                             "hub_search", "hub_describe", "hub_propose_install", "server_files",
                             "send_whatsapp_to_contact")]
    assert tail[-2:] == ["cerca_wiki", "leggi_wiki"]


def test_html_to_text_keeps_pre_indentation():
    from assist.tools.kiwix import html_to_text
    out = html_to_text("<h2>Loop</h2><pre>for k in d:\n    print(k)</pre><p>a   b</p>")
    assert "## Loop" in out
    assert "```\nfor k in d:\n    print(k)\n```" in out
    assert "a b" in out


def test_cerca_wiki_catalog_unreachable(monkeypatch, kiwix_reset):
    def down(req):
        raise httpx.ConnectError("refused", request=req)
    monkeypatch.setenv("KIWIX_URL", "http://kiwix.test:8080")
    config.reset()
    http.reset(httpx.MockTransport(down))
    try:
        out = asyncio.run(REGISTRY["cerca_wiki"].handler(ToolContext(principal=ALICE), {"query": "x"}))
        assert out.startswith("Kiwix non raggiungibile (ConnectError)")
    finally:
        http.reset(None)


def test_timeout_is_configurable_and_the_tool_outlives_it(kiwix_reset, monkeypatch):
    """SPEC §160: a cold full-text search in a 100+ GB book takes tens of
    seconds; the tool's own timeout must not cut it at the global 8 s."""
    from assist.tools import kiwix
    monkeypatch.delenv("KIWIX_TIMEOUT_S", raising=False)
    assert kiwix.timeout_s() == 30.0
    assert REGISTRY["cerca_wiki"].timeout_s == 35.0
    monkeypatch.setenv("KIWIX_TIMEOUT_S", "60")
    kiwix.install()
    assert REGISTRY["cerca_wiki"].timeout_s == 65.0 and REGISTRY["leggi_wiki"].timeout_s == 65.0
    for bad, want in (("x", 30.0), ("1", 5.0), ("999", 120.0)):
        monkeypatch.setenv("KIWIX_TIMEOUT_S", bad)
        assert kiwix.timeout_s() == want
