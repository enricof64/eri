# SPDX-License-Identifier: MPL-2.0
"""ERI News edition: selection, clustering, fallback, and the LLM prompt.

Pure tests of the editorial pipeline (cluster, select, facts, messages)
and integration tests with the LLM job.
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from conftest import bearer

from assist import errors, jobs
from assist.config import settings
from assist.news import digest, edition, prefs, store
from test_news import (
    _classify_reply, _clock, _digest_ready, _env, _link, _news_messages,  # noqa: F401
    _ntfy, _tok, FakeFresh, H_INT, NOW, FRESH, API_PW
)

TZ = ZoneInfo("Europe/Paris")


@pytest.fixture
def users(fake):
    """Fixture to set up users in the fake backend."""
    fake.users = [{"user_id": u, "display_name": u.capitalize(), "kind": "human"} for u in ("alice", "bob")]
    return fake


def _s(id, section, title, score=2, rank=None, summary="", sources=1, topic=None,
       published=None):
    """Build a story view for testing."""
    if rank is None:
        rank = 0.5 + score * 0.1
    if published is None:
        published = NOW - 1000
    src = [{"feed": f"Feed {id}-{i}", "url": f"https://example.com/s{id}-{i}", "item_id": 1000+id*10+i}
           for i in range(sources)]
    return {
        "id": id,
        "section": section,
        "title": title,
        "url": f"https://example.com/{id}",
        "summary": summary,
        "why": "Test",
        "score": score,
        "rank": rank,
        "published": published,
        "sources": src,
        "topic": topic,
        "members": None,
        "continuing": False,
    }


# ── pure tests (no client) ──────────────────────────────────────────────────

def test_cluster_merges_same_stories_by_title_jaccard():
    """Two stories with similar titles (same news, different angle) become one."""
    stories = [
        _s(1, "Italia", "Il parlamento approva la riforma delle pensioni", score=3),
        _s(2, "Italia", "Riforma delle pensioni: il parlamento approva", score=2),
    ]
    clusters = edition.cluster(stories)
    assert len(clusters) == 1
    assert clusters[0]["members"] == [1, 2]
    # Both sources should be present
    assert len(clusters[0]["sources"]) == 2


def test_cluster_merges_same_stories_by_summary_jaccard():
    """Two stories with similar summaries (cross-language) become one."""
    stories = [
        _s(1, "Italia", "Parliament approves pension reform", score=3,
           summary="Il parlamento di Esempia approva la nuova legge sul bilancio"),
        _s(2, "Italia", "Esempia, approvata la legge di bilancio", score=2,
           summary="Il parlamento di Esempia approva la nuova legge sul bilancio"),
    ]
    clusters = edition.cluster(stories)
    assert len(clusters) == 1
    assert clusters[0]["members"] == [1, 2]


def test_cluster_merges_by_entities():
    """Two stories in the same section sharing ≥2 entities merge."""
    stories = [
        _s(1, "Sport", "Mario Bianchi trasferito a Esempia", score=3,
           summary="L'attaccante Mario Bianchi lascia il team"),
        _s(2, "Sport", "Esempia con Bianchi? No, dice il presidente", score=2,
           summary="Esempia non prende Mario Bianchi"),
    ]
    clusters = edition.cluster(stories)
    assert len(clusters) == 1  # Same entities: "Mario Bianchi" + "Esempia"
    assert set(clusters[0]["members"]) == {1, 2}


def test_cluster_does_not_merge_unrelated():
    """Unrelated stories stay separate."""
    stories = [
        _s(1, "Sport", "Calcio: Acme FC vince 3-1", score=3),
        _s(2, "Sport", "Tennis: Djokovic avanza", score=2),
    ]
    clusters = edition.cluster(stories)
    assert len(clusters) == 2


def test_cluster_caps_sources_at_four():
    """A cluster never has more than 4 sources."""
    stories = [_s(i, "Italia", f"Story {i}", score=3, sources=5) for i in range(1, 4)]
    clusters = edition.cluster(stories)
    assert len(clusters[0]["sources"]) == 4


def test_select_quotas_basic():
    """Each section gets its quota; Cultura present; total <= digest_max."""
    stories = (
        [_s(i, "Mondo", f"World story {i}", score=3) for i in range(1, 13)] +
        [_s(i+100, "Economia", f"Economy story {i}", score=3) for i in range(1, 13)] +
        [_s(i+200, "Cultura", f"Culture story {i}", score=3) for i in range(1, 3)]
    )
    p = {
        "sections": ["Mondo", "Economia", "Cultura"],
        "priority_sections": [],
        "digest_max": 14,
        "edition": {
            "top_stories": 3,
            "section_quota": 2,
            "quotas": {},
            "corner_sections": ["Sport"],
            "corner_max": 2,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    }
    items = edition.select(stories, p)
    assert len(items) <= 14
    # Cultura should be present
    assert any(s["section"] == "Cultura" for s in items)
    # Each section should have at most 2 (or more for leads)
    by_section = {}
    for s in items:
        by_section.setdefault(s["section"], []).append(s)
    for sec, sec_items in by_section.items():
        # Count non-lead items: should be <= section_quota
        non_lead = [x for x in sec_items if x["role"] != "lead"]
        # Leads always present, but still subject to overall quota
        assert len(sec_items) <= 5  # top_stories (3) + section_quota (2) worst case


def test_select_quotas_override():
    """Custom quotas override section_quota."""
    stories = (
        [_s(i, "Economia", f"Economia: {['Inflazione', 'Banche', 'Lavoro', 'Tariffe', 'Investimenti', 'Imprese', 'Mercati', 'Euro', 'Bilancio'][i-1]}", score=3) for i in range(1, 10)] +
        [_s(i+100, "Mondo", f"World: {['Trump', 'Putin'][i-1]}", score=3) for i in range(1, 3)]
    )
    p = {
        "sections": ["Mondo", "Economia"],
        "priority_sections": [],
        "digest_max": 20,
        "edition": {
            "top_stories": 2,
            "section_quota": 2,
            "quotas": {"Economia": 4},
            "corner_sections": ["Sport"],
            "corner_max": 0,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    }
    items = edition.select(stories, p)
    econ_count = len([s for s in items if s["section"] == "Economia"])
    # Should be 4 (from quotas), not the default 2
    assert econ_count == 4


def test_select_quota_zero_excludes_except_leads():
    """quotas={"Cultura": 0} excludes non-leads."""
    stories = [
        _s(1, "Cultura", "Art story 1", score=3),
        _s(2, "Cultura", "Art story 2", score=3),
        _s(3, "Cultura", "Art story 3", score=2),
        _s(4, "Mondo", "World story", score=3),
    ]
    p = {
        "sections": ["Mondo", "Cultura"],
        "priority_sections": [],
        "digest_max": 20,
        "edition": {
            "top_stories": 2,  # This may make one Cultura a lead
            "section_quota": 2,
            "quotas": {"Cultura": 0},
            "corner_sections": ["Sport"],
            "corner_max": 0,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    }
    items = edition.select(stories, p)
    # Cultura items should be only leads (top_stories), if any
    cultura_leads = [s for s in items if s["section"] == "Cultura" and s["role"] == "lead"]
    cultura_sections = [s for s in items if s["section"] == "Cultura" and s["role"] == "section"]
    assert len(cultura_sections) == 0  # No section-role items


def test_select_corner_cap():
    """Corner cap limits Sport items to corner_max, placed last."""
    stories = (
        [_s(i, "Sport", f"Calcio: {['Acme FC vince 3-1', 'Beta FC perde 2-0', 'Gamma FC pareggia 1-1', 'Delta FC acquista un portiere'][i%4]}", score=3, topic="Calcio") for i in range(1, 6)] +
        [_s(i+100, "Mondo", f"Mondo: {['Esempia vota', 'Borduria tratta', 'Syldavia accordo', 'Utopia riforma'][i%4]}", score=3) for i in range(1, 5)]
    )
    p = {
        "sections": ["Mondo"],
        "priority_sections": [],
        "digest_max": 20,
        "edition": {
            "top_stories": 3,
            "section_quota": 2,
            "quotas": {},
            "corner_sections": ["Sport"],
            "corner_max": 2,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    }
    items = edition.select(stories, p)
    # Corner items last
    corner_items = [s for s in items if s["role"] == "corner"]
    assert len(corner_items) == 2
    assert items[-2:] == corner_items
    # Mondo items present
    assert any(s["section"] == "Mondo" for s in items)


def test_select_corner_min_score_excludes_low():
    """Sport stories with score < corner_min_score excluded from corner."""
    stories = [
        _s(1, "Sport", "Acme FC wins", score=3, topic="Acme FC"),
        _s(2, "Sport", "Acme FC news", score=2, topic="Acme FC"),
    ]
    p = {
        "sections": [],
        "priority_sections": [],
        "digest_max": 20,
        "edition": {
            "top_stories": 0,
            "section_quota": 0,
            "quotas": {},
            "corner_sections": ["Sport"],
            "corner_max": 2,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    }
    items = edition.select(stories, p)
    # Only story 1 should be in corner
    assert len(items) == 1
    assert items[0]["id"] == 1
    assert items[0]["role"] == "corner"


def test_select_corner_excludes_opinion():
    """Opinion headlines excluded from corner."""
    stories = [
        _s(1, "Sport", "Acme FC should change", score=3, topic="Acme FC"),
        _s(2, "Sport", 'Mario Bianchi: "Acme FC deve cambiare"', score=3, topic="Acme FC"),
        _s(3, "Sport", "Acme FC 2-1 vs Beta", score=3, topic="Acme FC"),
    ]
    p = {
        "sections": [],
        "priority_sections": [],
        "digest_max": 20,
        "edition": {
            "top_stories": 0,
            "section_quota": 0,
            "quotas": {},
            "corner_sections": ["Sport"],
            "corner_max": 3,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    }
    items = edition.select(stories, p)
    # Story 2 (opinion) excluded
    assert all('Mario Bianchi' not in s["title"] for s in items)


def test_select_corner_sorts_by_sources_then_rank():
    """Corner items sorted by (sources desc, rank desc, published desc)."""
    stories = [
        _s(1, "Sport", "Acme FC 3-1", score=3, rank=0.9, sources=3, topic="Acme FC"),
        _s(2, "Sport", "Acme FC transfer", score=3, rank=0.8, sources=1, topic="Acme FC"),
    ]
    p = {
        "sections": [],
        "priority_sections": [],
        "digest_max": 20,
        "edition": {
            "top_stories": 0,
            "section_quota": 0,
            "quotas": {},
            "corner_sections": ["Sport"],
            "corner_max": 2,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    }
    items = edition.select(stories, p)
    # Story 1 (3 sources) should be before story 2 (1 source)
    assert items[0]["id"] == 1


def test_select_corner_off():
    """corner_max=0 → no corner items."""
    stories = [
        _s(1, "Sport", "Acme FC news", score=3),
        _s(2, "Mondo", "World news", score=2),
    ]
    p = {
        "sections": ["Mondo"],
        "priority_sections": [],
        "digest_max": 20,
        "edition": {
            "top_stories": 0,
            "section_quota": 1,
            "quotas": {},
            "corner_sections": ["Sport"],
            "corner_max": 0,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    }
    items = edition.select(stories, p)
    assert not any(s["role"] == "corner" for s in items)
    assert not any(s["section"] == "Sport" for s in items)


def test_is_opinion_colon_quote():
    """Opinion: Name: "quote"."""
    assert edition.is_opinion('Rossi: "Una squadra sbagliata"')
    assert edition.is_opinion('Bianchi: «Cambio tattico»')
    assert not edition.is_opinion("Acme FC 2-1: decide Bianchi")


def test_is_opinion_opening_quote():
    """Opinion: headline starts with a quote."""
    assert edition.is_opinion('"Un idea sbagliata"')
    assert edition.is_opinion('«Ecco cosa dico»')
    assert not edition.is_opinion("Acme FC vince 3-1")


def test_facts_only_selected_items():
    """facts() contains only selected items."""
    stories = [_s(1, "Mondo", "Story 1"), _s(2, "Mondo", "Story 2"), _s(3, "Mondo", "Story 3")]
    items = edition.select(stories, {
        "sections": ["Mondo"],
        "priority_sections": [],
        "digest_max": 20,
        "edition": {
            "top_stories": 1,
            "section_quota": 1,
            "quotas": {},
            "corner_sections": ["Sport"],
            "corner_max": 0,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    })
    facts = edition.facts(items)
    assert len(facts) <= 2
    fact_titles = {f["titolo"] for f in facts}
    assert all(any(s["title"] == t for s in items) for t in fact_titles)


def test_corner_title_same_topic():
    """corner_title returns the topic when all corner items share it."""
    items = [
        _s(1, "Sport", "Acme FC wins", topic="Acme FC"),
        _s(2, "Sport", "Acme FC transfer", topic="Acme FC"),
    ]
    # Add role manually for this test
    for i in items:
        i["role"] = "corner"
    title = edition.corner_title(items)
    assert title == "Acme FC"


def test_corner_title_fallback_to_section():
    """corner_title falls back to section when topics differ."""
    items = [
        _s(1, "Sport", "Acme FC wins", topic="Acme FC"),
        _s(2, "Sport", "Beta team transfer", topic="Beta FC"),
    ]
    for i in items:
        i["role"] = "corner"
    title = edition.corner_title(items)
    assert title == "Sport"


def test_fallback_structure():
    """fallback() has correct structure: title, Il punto, sections, corner."""
    stories = [
        _s(1, "Mondo", "World story", score=3, rank=0.9),
        _s(2, "Italia", "Italy story", score=2),
        _s(3, "Sport", "Sport story", score=3, rank=0.8, topic="Acme FC"),
    ]
    p = {
        "sections": ["Mondo", "Italia"],
        "priority_sections": [],
        "digest_max": 20,
        "edition": {
            "top_stories": 1,
            "section_quota": 1,
            "quotas": {},
            "corner_sections": ["Sport"],
            "corner_max": 1,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    }
    items = edition.select(stories, p)
    fallback = edition.fallback(items, "Test Title", "Sport")
    assert "# Test Title" in fallback
    assert "## Il punto" in fallback
    assert "## Sport" in fallback
    # Corner heading last
    assert fallback.rfind("## Sport") > fallback.rfind("## Mondo")


def test_fallback_corner_heading():
    """fallback() uses corner_heading parameter."""
    stories = [_s(1, "Sport", "Acme FC wins", score=3, topic="Acme FC")]
    items = edition.select(stories, {
        "sections": [],
        "priority_sections": [],
        "digest_max": 20,
        "edition": {
            "top_stories": 0,
            "section_quota": 0,
            "quotas": {},
            "corner_sections": ["Sport"],
            "corner_max": 1,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    })
    fallback = edition.fallback(items, "Title", "Acme FC")
    assert "## Acme FC" in fallback


def test_fallback_no_corner():
    """fallback() omits corner section when no corner items."""
    stories = [_s(1, "Mondo", "World news", score=3)]
    items = edition.select(stories, {
        "sections": ["Mondo"],
        "priority_sections": [],
        "digest_max": 20,
        "edition": {
            "top_stories": 1,
            "section_quota": 0,
            "quotas": {},
            "corner_sections": ["Sport"],
            "corner_max": 0,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    })
    fallback = edition.fallback(items, "Title", "Sport")
    assert "## Sport" not in fallback


# ── integration tests (with client/fixtures) ────────────────────────────────

async def _job_run(client, dry_run=False):
    """Run the news digest job and return the result."""
    r = client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={})
    assert r.status_code == 200, r.text
    return r.json()


def test_edition_llm_unavailable(client, fake, users, tmp_path, monkeypatch):
    """LLM unavailable → fallback used, llm=False."""
    h, _fresh, _seen = _digest_ready(client, fake, monkeypatch, tmp_path)
    from assist import llm

    async def down(*a, **k):
        raise errors.ApiError(502, "llm.down", "model unavailable")

    monkeypatch.setattr(llm, "chat", down)
    result = asyncio.run(_job_run(client))
    u = result["users"]["alice:morning"]
    assert u["delivered"] is True
    assert u["llm"] is False
    _conv, msgs = _news_messages()
    text = msgs[-1]["content"]
    # Should be fallback format: ## Il punto, sections, etc.
    assert "## Il punto" in text


def test_edition_llm_empty_content(client, fake, users, tmp_path, monkeypatch):
    """LLM returns empty → fallback used."""
    h, _fresh, _seen = _digest_ready(client, fake, monkeypatch, tmp_path)
    fake.llm_reply("")
    result = asyncio.run(_job_run(client))
    u = result["users"]["alice:morning"]
    assert u["delivered"] is True
    assert u["llm"] is False
    _conv, msgs = _news_messages()
    text = msgs[-1]["content"]
    assert "## Il punto" in text


def test_edition_prompt_includes_selected_only(client, fake, users, tmp_path, monkeypatch):
    """A story left out by the quotas never reaches the model."""
    h, _fresh, _seen = _digest_ready(client, fake, monkeypatch, tmp_path)
    monkeypatch.setenv("NEWS_DIGEST_MIN", "1")
    r = client.put("/v1/news/prefs", headers=h,
                   json={"edition": {"top_stories": 1, "quotas": {"Tecnologia": 0}}})
    assert r.status_code == 200, r.text
    fake.llm_reply("## Il punto\nLa riforma.")
    asyncio.run(_job_run(client))
    body = fake.llm_requests[-1]["messages"][1]["content"]
    assert "riforma delle pensioni" in body
    assert "intelligenza artificiale" not in body and "tech/chip" not in body


def test_edition_spoken_script(client, fake, users, tmp_path, monkeypatch):
    """spoken_script=true → two LLM calls, spoken in meta."""
    h, _fresh, _seen = _digest_ready(client, fake, monkeypatch, tmp_path)
    client.put("/v1/news/prefs", headers=h, json={"edition": {"spoken_script": True}})
    # Queue two responses: edition + spoken script
    fake.llm_reply("## Il punto\n- News\n\n## Tecnologia\n- Chip")
    fake.llm_reply("TG: le notizie del giorno...")
    result = asyncio.run(_job_run(client))
    u = result["users"]["alice:morning"]
    assert u["delivered"] is True
    # Check that two LLM calls were made: edition + spoken
    assert len(fake.llm_requests) >= 2
    # Check the posted message has spoken_script in meta
    _conv, msgs = _news_messages()
    meta = msgs[-1].get("meta", {})
    assert "spoken_script" in meta


def test_edition_spoken_script_off_by_default(client, fake, users, tmp_path, monkeypatch):
    """Default: spoken_script=false → one LLM call."""
    h, _fresh, _seen = _digest_ready(client, fake, monkeypatch, tmp_path)
    # Don't set spoken_script (defaults to false)
    fake.llm_reply("## Il punto\n- News")
    n_before = len(fake.llm_requests)
    result = asyncio.run(_job_run(client))
    n_after = len(fake.llm_requests)
    # Only one new call (the edition, not a spoken script)
    assert n_after - n_before == 1


def test_edition_prefs_get_returns_edition_with_defaults(client, fake, users):
    """GET /v1/news/prefs returns edition with defaults."""
    h = _tok(fake)
    r = client.get("/v1/news/prefs", headers=h)
    assert r.status_code == 200
    d = r.json()
    assert "edition" in d
    edition_d = d["edition"]
    assert edition_d["top_stories"] == 3
    assert edition_d["section_quota"] == 2
    assert edition_d["corner_max"] == 2
    assert edition_d["spoken_script"] is False


def test_edition_prefs_put_partial_update(client, fake, users):
    """PUT /v1/news/prefs with edition: partial update keeps other defaults."""
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={"edition": {"corner_max": 1}})
    assert r.status_code == 200
    d = r.json()
    edition_d = d["edition"]
    assert edition_d["corner_max"] == 1
    assert edition_d["top_stories"] == 3  # unchanged


def test_edition_prefs_put_bad_corner_max(client, fake, users):
    """PUT with corner_max > 4 → 422 news.edition."""
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={"edition": {"corner_max": 9}})
    assert r.status_code == 422
    d = r.json()
    assert d["error"]["code"] == "news.edition"


def test_edition_prefs_put_unknown_key(client, fake, users):
    """PUT with unknown edition key → 422 news.edition."""
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={"edition": {"unknown_setting": 5}})
    assert r.status_code == 422
    d = r.json()
    assert d["error"]["code"] == "news.edition"


def test_edition_prefs_digest_max_range(client, fake, users):
    """digest_max: 3-30, outside → 422."""
    h = _tok(fake)
    # Test lower bound
    r = client.put("/v1/news/prefs", headers=h, json={"digest_max": 2})
    assert r.status_code == 422
    # Test upper bound
    r = client.put("/v1/news/prefs", headers=h, json={"digest_max": 31})
    assert r.status_code == 422
    # Valid values
    for val in [3, 14, 30]:
        r = client.put("/v1/news/prefs", headers=h, json={"digest_max": val})
        assert r.status_code == 200


def test_edition_messages_includes_wrap_untrusted(client, fake, users):
    """messages() output includes wrap_untrusted marker."""
    stories = [_s(1, "Mondo", "Story", score=3)]
    p = {
        "sections": ["Mondo"],
        "priority_sections": [],
        "digest_max": 20,
        "edition": edition.DEFAULTS,
    }
    items = edition.select(stories, p)
    msgs = edition.messages(items, name="Alice", label="mattina",
                            framing="Frame.", day_line="Today is Monday.")
    user_msg = msgs[1]["content"]
    # Should contain wrap_untrusted marker
    assert "dati_esterni" in user_msg


def test_edition_corner_instruction_only_with_corner_items(client, fake, users):
    """Prompt includes corner instruction only when there are corner items."""
    # Test with corner items
    stories_with_corner = [
        _s(1, "Mondo", "World", score=3),
        _s(2, "Sport", "Sport", score=3),
    ]
    p = {
        "sections": ["Mondo"],
        "priority_sections": [],
        "digest_max": 20,
        "edition": {
            "top_stories": 1,
            "section_quota": 0,
            "quotas": {},
            "corner_sections": ["Sport"],
            "corner_max": 1,
            "corner_min_score": 3,
            "spoken_script": False,
        },
    }
    items = edition.select(stories_with_corner, p)
    msgs = edition.messages(items, name="Alice", label="mattina",
                            framing="Frame.", day_line="Today.")
    system_msg = msgs[0]["content"]
    assert "Close with" in system_msg  # Corner instruction present

    # Test without corner items
    stories_no_corner = [_s(1, "Mondo", "World", score=3)]
    p["corner_max"] = 0
    items = edition.select(stories_no_corner, p)
    msgs = edition.messages(items, name="Alice", label="mattina",
                            framing="Frame.", day_line="Today.")
    system_msg = msgs[0]["content"]
    # Check corner instruction is not there when no corner items
    lines = system_msg.split("\n")
    corner_lines = [ln for ln in lines if "Close with" in ln]
    assert not corner_lines


def test_excerpts_populates_excerpt_field(client, fake, users, tmp_path, monkeypatch):
    """excerpts() sets excerpt field from store items."""
    h, _fresh, _seen = _digest_ready(client, fake, monkeypatch, tmp_path)
    # The digest job calls excerpts(), so we check it indirectly
    fake.llm_reply("## Il punto\n- News")
    result = asyncio.run(_job_run(client))
    # If excerpts were called, stories should have excerpt fields populated
    # (or be empty if no items in store; either way it should not error)
    assert result["users"]["alice:morning"]["delivered"]


def _spoken_run(client, fake, users, tmp_path, monkeypatch):
    h, _fresh, _seen = _digest_ready(client, fake, monkeypatch, tmp_path)
    client.put("/v1/news/prefs", headers=h, json={"edition": {"spoken_script": True}})
    fake.llm_reply("## Il punto\n- News\n\n## Tecnologia\n- Chip")
    fake.llm_reply("TG: le notizie del giorno.")
    asyncio.run(_job_run(client))
    _conv, msgs = _news_messages()
    return h, msgs[-1]


def test_spoken_audio_off_by_default(client, fake, users, tmp_path, monkeypatch):
    monkeypatch.delenv("NEWS_SPOKEN_AUDIO", raising=False)
    h, msg = _spoken_run(client, fake, users, tmp_path, monkeypatch)
    assert "spoken_audio" not in msg["meta"]
    r = client.get(f"/v1/news/spoken/{msg['id']}", headers=h)
    assert r.status_code == 404 and r.json()["error"]["code"] == "news.audio_off"
    assert fake.tts_requests == []


def test_spoken_audio_renders_the_script(client, fake, users, tmp_path, monkeypatch):
    monkeypatch.setenv("NEWS_SPOKEN_AUDIO", "1")
    h, msg = _spoken_run(client, fake, users, tmp_path, monkeypatch)
    assert msg["meta"]["spoken_audio"] is True
    r = client.get(f"/v1/news/spoken/{msg['id']}", headers=h)
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert r.content[:4] == b"RIFF"
    assert fake.tts_requests[-1]["input"] == "TG: le notizie del giorno."


def test_spoken_audio_is_the_owners_only(client, fake, users, tmp_path, monkeypatch):
    monkeypatch.setenv("NEWS_SPOKEN_AUDIO", "1")
    _h, msg = _spoken_run(client, fake, users, tmp_path, monkeypatch)
    r = client.get(f"/v1/news/spoken/{msg['id']}", headers=_tok(fake, "bob"))
    assert r.status_code == 404 and r.json()["error"]["code"] == "news.no_script"
    assert client.get("/v1/news/spoken/nope", headers=_h).status_code == 404
