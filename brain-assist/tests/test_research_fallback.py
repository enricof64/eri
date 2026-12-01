# SPDX-License-Identifier: AGPL-3.0-only
"""Fallback queries and deterministic research robustness (2026-10-25)."""
import asyncio
import json

import httpx
import pytest

from assist import research, research_brief
from assist.auth import Principal
from assist.tools import ToolContext
from assist.mcp_client import netguard
from assist.vision import TurnImage


P = Principal("alice", ("alice",), "test", "alice")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "tasks.sqlite"))
    monkeypatch.setenv("FIRECRAWL_URL", "http://firecrawl")
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: (
        ["93.184.216.34"] if host.endswith(".example") else ["127.0.0.1"]))


# Test 1: keywords() extraction
def test_keywords_extracts_meaningful_words():
    """keywords() drops fillers and stopwords, keeps order, deduplicates."""
    topic = "guarda un po' online che si dice delle piante da appartamento"
    kw = research.keywords(topic)
    assert "piante" in kw
    assert "appartamento" in kw
    assert "guarda" not in kw
    assert "online" not in kw
    assert "dice" not in kw
    assert "un" not in kw
    # Keep order and dedup
    assert kw.index("piante") < kw.index("appartamento")


def test_keywords_drops_short_words():
    """keywords() only keeps words >= 3 characters."""
    topic = "devo trovare il cibo per il gatto"
    kw = research.keywords(topic)
    assert "cibo" in kw
    assert "gatto" in kw
    # "il" has 2 chars, should be dropped
    assert "il" not in kw


def test_keywords_empty_topic():
    """keywords() on empty or filler-only topic returns empty list."""
    kw = research.keywords("guarda un po'")
    assert kw == []


# Test 2: fallback_queries()
def test_fallback_queries_deterministic():
    """fallback_queries() creates deterministic queries from keywords."""
    topic = "guarda un po' online che si dice delle piante da appartamento"
    queries = research.fallback_queries(topic, [])
    assert len(queries) <= 3
    # First query should be the core keywords
    assert any("piante" in q and "appartamento" in q for q in queries)
    # Should include variants
    assert any("recensioni" in q or "opinioni" in q for q in queries)


def test_fallback_queries_with_entities():
    """fallback_queries() uses entities when provided."""
    topic = "piante verdi"
    entities = ["Monstera deliciosa"]
    queries = research.fallback_queries(topic, entities)
    assert any("Monstera" in q for q in queries)
    assert len(queries) <= 3


# Test 3: mentions() with keywords
def test_mentions_without_entities_with_keywords_requires_keyword():
    """mentions() without entities but with keywords requires >= 1 keyword (len >= 4) to appear."""
    item = {"title": ".io games collection", "content": "Play web games"}
    keywords = ["piante", "verde"]
    # ".io games" doesn't contain "piante" or "verde"
    assert not research.mentions(item, [], keywords=keywords)


def test_mentions_without_entities_with_keywords_accepts_matching():
    """mentions() accepts item when keyword appears."""
    item = {"title": "Come coltivare piante verdi", "content": "Guide for green plants"}
    keywords = ["piante", "verde"]
    assert research.mentions(item, [], keywords=keywords)


def test_mentions_no_entities_no_keywords_returns_true():
    """mentions() with no entities and no keywords returns True."""
    item = {"title": "Random article", "content": "Random text"}
    assert research.mentions(item, [], keywords=[])


# Test 4: wider_queries with keywords
def test_wider_queries_uses_keywords_when_no_entities():
    """wider_queries() uses keywords as anchor when entities are empty."""
    topic = "come fare pasta fresca"
    queries = research.wider_queries(topic, [])
    # Should use keywords, not just the first 10 words
    assert any("pasta" in q for q in queries)
    assert any("reddit" in q or "forum" in q or "notizie" in q for q in queries)


def test_wider_queries_uses_entities_when_present():
    """wider_queries() prefers entities."""
    topic = "domanda generica"
    entities = ["Lasagna bolognese"]
    queries = research.wider_queries(topic, entities)
    assert any("Lasagna" in q for q in queries)


# Test 5: run() marks empty when no citations survived
def routes_for_empty(fake, page_text=None):
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"url": "https://one.example/article", "title": "Some Source", "content": "snippet"},
    ]})
    fake.routes["POST firecrawl/v1/scrape"] = lambda req: httpx.Response(200, json={
        "data": {"markdown": page_text or ("Irrelevant content. " * 50)}
    })


def test_run_with_no_surviving_citations_marks_empty(fake):
    """run() marks out['empty']=True and appends retry message when sources are read but not cited."""
    PAGE = "Irrelevant content about other topics. " + "Some random text that doesn't help. " * 20
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"url": "https://one.example/article", "title": "Come coltivare piante verdi", "content": "Guida su piante verdi"},
    ]})
    fake.routes["POST firecrawl/v1/scrape"] = lambda req: httpx.Response(200, json={
        "data": {"markdown": PAGE}
    })
    fake.llm_reply('["query"]')  # plan stage
    fake.llm_reply('[]')  # replan stage - no more queries needed
    fake.llm_reply("This page does not contain relevant information.")  # report stage - no [n] citations
    out = {}
    report, _ = asyncio.run(research.run("come coltivare piante verdi", "eri-high", out))
    # With the source read but not cited, finalize() should return empty listed
    assert out.get("empty") is True
    # v2 (SPEC §76.6): what is missing and a retry offer, never a bare verdict
    assert "## Cosa manca" in report and "Posso riprovare" in report
    assert "Fonti insufficienti" not in report


def test_run_with_surviving_citations_not_empty(fake):
    """run() does not mark empty when [n] citations are present."""
    PAGE = "Evidence from page. " + "Testo della pagina con dati e fatti verificabili. " * 10
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"url": "https://one.example/article", "title": "Come coltivare piante verdi", "content": "Guida su piante verdi"},
    ]})
    fake.routes["POST firecrawl/v1/scrape"] = lambda req: httpx.Response(200, json={
        "data": {"markdown": PAGE}
    })
    fake.llm_reply('["query"]')  # plan stage
    fake.llm_reply('[]')  # replan stage
    fake.llm_reply("Based on the source [1], the answer is yes.")  # report stage
    out = {}
    report, _ = asyncio.run(research.run("come coltivare piante verdi", "eri-high", out))
    # empty should not be set or should be False
    assert not out.get("empty")
    assert "Fonti insufficienti" not in report


# Test 6: describe_images in research_brief
def test_describe_images_captures_image_content(monkeypatch):
    """describe_images() calls llm.chat with image part and extracts first line."""
    from assist import llm

    captured_messages = []

    async def fake_chat(messages, tools, model, max_tokens, timeout=None):
        captured_messages.append(messages)
        return {
            "message": {"content": "Monstera, pot, green leaf, 'Made in Italy'"},
            "usage": {},
            "finish_reason": "stop"
        }

    monkeypatch.setattr(llm, "chat", fake_chat)

    # Create a fake image
    img = TurnImage(
        mime="image/jpeg", b64="fake_base64_data", source="camera",
        width=1024, height=768, nbytes=100, ms=1.0
    )
    images = [("label", img)]

    desc = asyncio.run(research_brief.describe_images(images))
    assert desc == "Monstera, pot, green leaf, 'Made in Italy'"
    assert len(captured_messages) == 1
    # Check that image content was included
    content = captured_messages[0][0]["content"]
    assert any(part.get("type") == "image_url" for part in content)


def test_describe_images_returns_empty_on_error(monkeypatch):
    """describe_images() returns empty string on error."""
    from assist import llm

    async def fake_chat_error(messages, tools, model, max_tokens, timeout=None):
        raise Exception("LLM error")

    monkeypatch.setattr(llm, "chat", fake_chat_error)

    img = TurnImage(
        mime="image/jpeg", b64="fake", source="camera",
        width=100, height=100, nbytes=50, ms=1.0
    )
    images = [("label", img)]

    desc = asyncio.run(research_brief.describe_images(images))
    assert desc == ""


def test_describe_images_empty_when_no_images():
    """describe_images() returns empty when no images."""
    desc = asyncio.run(research_brief.describe_images([]))
    assert desc == ""


# Test 7: resolve() includes image description in request
def test_resolve_includes_image_description(monkeypatch):
    """resolve() calls describe_images and adds result to request."""
    from assist import llm

    # Mock both describe_images and _ask_model
    async def fake_describe(images):
        return "leather sofa, modern design"

    captured_request = []

    async def fake_ask_model(request, hist, memory, pending):
        captured_request.append(request)
        return {"brief": request, "entities": [], "question": "", "cancel": False}

    monkeypatch.setattr(research_brief, "describe_images", fake_describe)
    monkeypatch.setattr(research_brief, "_ask_model", fake_ask_model)

    # Create a context with images
    img = TurnImage(
        mime="image/jpeg", b64="fake", source="gallery",
        width=1024, height=768, nbytes=100, ms=1.0
    )
    ctx = ToolContext(principal=P)
    ctx.user_image = img                 # the photo the person sent

    brief = asyncio.run(research_brief.resolve(ctx, "what is this furniture", [], memory_ok=False))

    assert len(captured_request) > 0
    assert "(Dalla foto: leather sofa, modern design)" in captured_request[0]
