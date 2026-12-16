# SPDX-License-Identifier: MPL-2.0
"""eri-brain-mcp: count_documents and the filtered list_documents.

Both go to eri-rag-api POST /v1/documents/query with the caller's own
user_id (effective_user clamps it to the token's scopes, like every other
document tool). list_documents(limit=0) keeps the legacy full listing.
Same harness as test_mcp_owner_gate.py: the server imported for real, a fake
access token, httpx through MockTransport.
"""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

import test_mcp_owner_gate as gate

brain_auth = gate.brain_auth
_REAL_CLIENT = httpx.AsyncClient


@pytest.fixture(scope="module")
def brain():
    return gate._load("brain_mcp_server_docs", "eri-brain-mcp/server.py")


@pytest.fixture
def as_alice(monkeypatch, brain):
    tok = SimpleNamespace(claims=dict(gate.CALLERS["alice"]))
    monkeypatch.setattr(brain_auth, "get_access_token", lambda: tok)
    monkeypatch.setattr(brain, "get_access_token", lambda: tok)


def _http(monkeypatch, answer):
    seen = []

    def handler(request):
        seen.append(request)
        return answer(request)

    def client(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return _REAL_CLIENT(*a, **kw)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return seen


def run(coro):
    return asyncio.run(coro)


def test_count_documents_sends_the_callers_user_and_filters(monkeypatch, brain, as_alice):
    seen = _http(monkeypatch, lambda r: httpx.Response(200, json={
        "mode": "count", "total": 7, "date_basis": "indexed_at",
        "groups": [{"key": "paperless", "count": 4}, {"key": "nextcloud", "count": 3}],
        "truncated": False}))
    out = run(brain.count_documents(user_id="bob", source="paperless", tag="invoice",
                                    title_contains="acme", indexed_from="2026-01-01",
                                    group_by="source"))
    body = json.loads(seen[0].content)
    assert seen[0].url.path == "/v1/documents/query"
    assert body["user_id"] == "alice"          # bob is outside alice's scopes: clamped
    assert body == {"user_id": "alice", "mode": "count", "source": "paperless",
                    "tags_any": ["invoice"], "title_contains": "acme",
                    "indexed_from": "2026-01-01", "group_by": "source"}
    assert "7 documents match" in out and "- paperless: 4" in out
    assert "indexing dates" in out


def test_count_documents_sends_doc_date_and_meta_filters(monkeypatch, brain, as_alice):
    seen = _http(monkeypatch, lambda r: httpx.Response(200, json={
        "mode": "count", "total": 2, "date_basis": "doc_date",
        "undated_excluded": 1, "truncated": False}))
    out = run(brain.count_documents(correspondent="Acme", document_type="invoice",
                                    date_from="2025-01-01", date_to="2026-01-01",
                                    group_by="doc_year"))
    body = json.loads(seen[0].content)
    assert body == {"user_id": "alice", "mode": "count", "correspondent": "Acme",
                    "document_type": "invoice", "date_from": "2025-01-01",
                    "date_to": "2026-01-01", "group_by": "doc_year"}
    assert "2 documents match" in out
    assert "documents' own dates" in out
    assert "1 matching documents have no date and are not counted" in out


def test_list_documents_sends_doc_date_order_and_shows_doc_date(monkeypatch, brain, as_alice):
    seen = _http(monkeypatch, lambda r: httpx.Response(200, json={
        "mode": "list", "total": 1, "date_basis": "doc_date", "truncated": False,
        "documents": [{"doc_id": "p3", "title": "Acme invoice", "source": "paperless",
                       "indexed_at": "2026-02-20T10:00:00+00:00", "doc_date": "2025-06-01",
                       "meta": {"correspondent": "Acme", "document_type": "invoice"}}]}))
    out = run(brain.list_documents(order="date", date_from="2025-01-01"))
    body = json.loads(seen[0].content)
    assert body["order"] == "date" and body["date_from"] == "2025-01-01"
    assert "dated 2025-06-01" in out
    assert "correspondent: Acme" in out and "type: invoice" in out
    assert "documents' own dates" in out


def test_list_documents_filtered_by_default(monkeypatch, brain, as_alice):
    seen = _http(monkeypatch, lambda r: httpx.Response(200, json={
        "mode": "list", "total": 3, "date_basis": "indexed_at", "truncated": True,
        "documents": [{"doc_id": "p3", "title": "Contract example.com", "source": "paperless",
                       "indexed_at": "2026-02-20T10:00:00+00:00"}]}))
    out = run(brain.list_documents(source="paperless", limit=500))
    body = json.loads(seen[0].content)
    assert body["limit"] == 50 and body["mode"] == "list" and body["order"] == "recent"
    assert "3 documents match (showing 1)" in out and "doc_id: p3" in out
    assert "2026-02-20" in out


def test_list_documents_limit_zero_is_the_legacy_listing(monkeypatch, brain, as_alice):
    seen = _http(monkeypatch, lambda r: httpx.Response(200, json={"sources": [
        {"source": "paperless", "title": "a", "chunks": 2}]}))
    out = run(brain.list_documents(limit=0))
    assert seen[0].url.path == "/v1/sources" and "PAPERLESS (1 docs)" in out


def test_bad_filter_is_explained_not_raised(monkeypatch, brain, as_alice):
    _http(monkeypatch, lambda r: httpx.Response(422, json={"detail": "group_by"}))
    assert "invalid filter" in run(brain.count_documents(group_by="title"))
    _http(monkeypatch, lambda r: httpx.Response(504, json={}))
    assert "too slow" in run(brain.count_documents())
