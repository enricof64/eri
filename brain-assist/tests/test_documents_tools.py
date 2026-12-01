# SPDX-License-Identifier: AGPL-3.0-only
"""elenca_documenti / conta_documenti: exact listing/count of indexed Brain
documents (eri-rag-api `POST /v1/documents/query`), no semantic search."""
import asyncio
import json

import httpx
import pytest

from assist import bgtasks, prompt, sources, tools
from assist.auth import Principal
from assist.errors import ApiError
from assist.tools import REGISTRY, ToolContext

P = Principal("erin", ("erin", "family"), "t", "erin+family")


def run(name, args, ctx=None):
    return asyncio.run(REGISTRY[name].handler(ctx or ToolContext(principal=P), args))


def _last_body(fake):
    req = [c for c in fake.calls if c.url.path == "/v1/documents/query"][-1]
    return json.loads(req.content)


# ── body sent / filter mapping ───────────────────────────────────────────────

def test_list_sends_personal_scopes_and_maps_filters(fake):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(
        200, json={"mode": "list", "total": 0, "date_basis": "indexed_at",
                   "documents": [], "truncated": False})
    run("elenca_documenti", {"source": "paperless", "category": "finance", "tag": "Acme",
                             "title_contains": "invoice", "indexed_from": "2026-01-01",
                             "indexed_to": "2026-02-01", "order": "title", "limit": 5})
    body = _last_body(fake)
    assert set(body["user_ids"]) == {"erin", "family"}
    assert body["user_id"] == "erin"
    assert body["source"] == "paperless"
    assert body["category"] == "finance"
    assert body["tags_any"] == ["acme"]
    assert body["title_contains"] == "invoice"
    assert body["indexed_from"] == "2026-01-01"
    assert body["indexed_to"] == "2026-02-01"
    assert body["order"] == "title"
    assert body["limit"] == 5
    assert body["mode"] == "list"


def test_list_maps_doc_date_and_meta_filters(fake):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(
        200, json={"mode": "list", "total": 0, "date_basis": "doc_date",
                   "documents": [], "truncated": False})
    run("elenca_documenti", {"date_from": "2025-01-01", "date_to": "2026-01-01",
                             "correspondent": "Acme", "document_type": "invoice",
                             "order": "date"})
    body = _last_body(fake)
    assert body["date_from"] == "2025-01-01"
    assert body["date_to"] == "2026-01-01"
    assert body["correspondent"] == "Acme"
    assert body["document_type"] == "invoice"
    assert body["order"] == "date"


def test_limit_is_clipped_to_1_50(fake):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(
        200, json={"mode": "list", "total": 0, "date_basis": "indexed_at",
                   "documents": [], "truncated": False})
    run("elenca_documenti", {"limit": 500})
    assert _last_body(fake)["limit"] == 50
    run("elenca_documenti", {"limit": 0})
    assert _last_body(fake)["limit"] == 1


def test_count_sends_group_by(fake):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(
        200, json={"mode": "count", "total": 3, "date_basis": "indexed_at",
                   "groups": [{"key": "paperless", "count": 3}], "truncated": False})
    run("conta_documenti", {"group_by": "source"})
    body = _last_body(fake)
    assert body["mode"] == "count"
    assert body["group_by"] == "source"
    assert set(body["user_ids"]) == {"erin", "family"}


@pytest.mark.parametrize("group_by", ["doc_month", "doc_year", "correspondent", "document_type"])
def test_count_accepts_new_group_by_values(fake, group_by):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(
        200, json={"mode": "count", "total": 1, "date_basis": "doc_date",
                   "groups": [{"key": "x", "count": 1}], "truncated": False})
    run("conta_documenti", {"group_by": group_by})
    assert _last_body(fake)["group_by"] == group_by


def test_explicit_user_id_overrides_personal_scopes(fake):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(
        200, json={"mode": "list", "total": 0, "date_basis": "indexed_at",
                   "documents": [], "truncated": False})
    run("elenca_documenti", {"user_id": "family"})
    body = _last_body(fake)
    assert body["user_ids"] == ["family"]
    assert body["user_id"] == "family"


# ── bad args: no HTTP call ───────────────────────────────────────────────────

def test_bad_date_rejected_without_a_call(fake):
    out = run("elenca_documenti", {"indexed_from": "not-a-date"})
    assert "YYYY-MM-DD" in out
    assert not fake.calls


def test_indexed_to_before_from_rejected_without_a_call(fake):
    out = run("elenca_documenti", {"indexed_from": "2026-02-01", "indexed_to": "2026-01-01"})
    assert "indexed_to" in out
    assert not fake.calls


def test_bad_doc_date_rejected_without_a_call(fake):
    out = run("elenca_documenti", {"date_from": "not-a-date"})
    assert "YYYY-MM-DD" in out
    assert not fake.calls


def test_date_to_before_from_rejected_without_a_call(fake):
    out = run("elenca_documenti", {"date_from": "2026-02-01", "date_to": "2026-01-01"})
    assert "date_to" in out
    assert not fake.calls


def test_bad_order_rejected_without_a_call(fake):
    out = run("elenca_documenti", {"order": "newest"})
    assert "order" in out
    assert not fake.calls


def test_bad_group_by_rejected_without_a_call(fake):
    out = run("conta_documenti", {"group_by": "author"})
    assert "group_by" in out
    assert not fake.calls


def test_user_id_outside_scope_is_denied_without_a_call(fake):
    with pytest.raises(ApiError) as exc:
        run("elenca_documenti", {"user_id": "stranger"})
    assert exc.value.code == "scope.denied"
    assert not fake.calls


# ── list formatting ──────────────────────────────────────────────────────────

def test_list_formats_total_titles_and_truncation(fake):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(200, json={
        "mode": "list", "total": 5, "date_basis": "indexed_at", "truncated": True,
        "documents": [
            {"doc_id": "paperless:1", "title": "Acme invoice", "source": "paperless",
             "file_type": "pdf", "category": "finance", "tags": ["acme"], "user_id": "erin",
             "indexed_at": "2026-10-20T10:00:00Z"},
        ]})
    out = run("elenca_documenti", {"source": "paperless"})
    assert "5 documents match (source=paperless)." in out
    assert "«Acme invoice»" in out
    assert "paperless" in out and "2026-10-20" in out
    assert "doc_id: paperless:1" in out
    assert "and 4 more (showing 1)" in out
    assert "Note: dates are indexing dates" in out
    assert "exact counts from the index, not search hits" in out
    # SPEC §39: titles are written by others, the listing is wrapped as data
    assert "<dati_esterni " in out and "</dati_esterni>" in out


def test_list_shows_doc_date_and_meta_when_present(fake):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(200, json={
        "mode": "list", "total": 1, "date_basis": "doc_date", "truncated": False,
        "undated_excluded": 2,
        "documents": [
            {"doc_id": "paperless:1", "title": "Acme invoice", "source": "paperless",
             "file_type": "pdf", "category": "finance", "tags": ["acme"], "user_id": "erin",
             "indexed_at": "2026-10-20T10:00:00Z", "doc_date": "2025-06-01",
             "meta": {"correspondent": "Acme", "document_type": "invoice"}},
        ]})
    out = run("elenca_documenti", {"date_from": "2025-01-01"})
    assert "dated 2025-06-01" in out
    assert "correspondent: Acme" in out and "type: invoice" in out
    assert "dates are the documents' own dates" in out
    assert "2 matching documents have no date and are not counted" in out


def test_list_no_match(fake):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(200, json={
        "mode": "list", "total": 0, "date_basis": "indexed_at", "documents": [], "truncated": False})
    out = run("elenca_documenti", {"title_contains": "nothing"})
    assert out.startswith("0 documents match")
    assert "<dati_esterni " not in out


def test_list_citations_added_when_sources_present(fake):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(200, json={
        "mode": "list", "total": 1, "date_basis": "indexed_at", "truncated": False,
        "documents": [{"doc_id": "paperless:1", "title": "Acme invoice", "source": "paperless",
                      "file_type": "pdf", "category": "finance", "tags": [], "user_id": "erin",
                      "indexed_at": "2026-10-20"}]})
    ts = sources.TurnSources()
    out = run("elenca_documenti", {}, ctx=ToolContext(principal=P, sources=ts))
    assert "[1]" in out
    assert ts.get(1)["doc_id"] == "paperless:1"
    assert sources.TOOL_HINT in out


# ── count formatting ─────────────────────────────────────────────────────────

def test_count_with_groups_and_tag_note(fake):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(200, json={
        "mode": "count", "total": 7, "date_basis": "indexed_at", "truncated": False,
        "groups": [{"key": "acme", "count": 4}, {"key": "bob", "count": 3}]})
    out = run("conta_documenti", {"group_by": "tag"})
    assert out.startswith("7 documents match")
    assert "- acme: 4" in out and "- bob: 3" in out
    assert "counted in each" in out
    assert "exact counts from the index, not search hits" in out


def test_count_without_group_by(fake):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(200, json={
        "mode": "count", "total": 42, "date_basis": "indexed_at"})
    out = run("conta_documenti", {"category": "finance"})
    assert out.startswith("42 documents match (category=finance).")


# ── timeout / upstream error ─────────────────────────────────────────────────

def test_timeout_maps_to_a_friendly_narrower_filter_message(fake):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(
        504, json={"detail": "document query too slow"},
        headers={"X-Error-Code": "documents.query_timeout"})
    out = run("conta_documenti", {})
    assert "too long" in out.lower() or "narrow" in out.lower()


# ── registration / allowlists ────────────────────────────────────────────────

def test_both_tools_registered_read_only_ability():
    for name in ("elenca_documenti", "conta_documenti"):
        assert name in REGISTRY
        assert REGISTRY[name].ability == "listing and counting documents"


def test_both_tools_in_bgtasks_allowlist():
    for name in ("elenca_documenti", "conta_documenti"):
        assert name in bgtasks.BG_TOOLS


def test_hint_present_in_prompt_only_when_tool_offered():
    names = [n for n in tools.CANONICAL if n in tools.REGISTRY and n != "elenca_documenti"
             and n != "conta_documenti"]
    text_without = asyncio.run(prompt.abilities_text(P, names=names))
    assert "conta_documenti / elenca_documenti" not in text_without

    names_with = names + ["elenca_documenti"]
    text_with = asyncio.run(prompt.abilities_text(P, names=names_with))
    assert "conta_documenti / elenca_documenti" in text_with
    # the hint is not duplicated even if both tools are offered
    names_both = names + ["elenca_documenti", "conta_documenti"]
    text_both = asyncio.run(prompt.abilities_text(P, names=names_both))
    assert text_both.count("conta_documenti / elenca_documenti") == 1


@pytest.mark.parametrize("name", ["elenca_documenti", "conta_documenti"])
def test_never_renamed_existing_tools_still_present(name):
    # Sanity: adding the new tools must not have dropped any existing one.
    for existing in ("ask_brain", "calendar_list", "task_list", "contact_info"):
        assert existing in REGISTRY
