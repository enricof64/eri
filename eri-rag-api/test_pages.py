# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §156: PDF pages of chunks — stored at ingestion from `page_starts`,
returned by search and GET /v1/document, backfilled without re-embedding.
Offline (the fake connection of test_isolation)."""
from __future__ import annotations

import json

import pytest

import test_isolation as ti

srv = ti.srv
world = ti.world


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    return TestClient(srv.app, raise_server_exceptions=False)


def _pages_text(n=4, lines=14):
    return "\n\n".join("\n".join(f"Pagina {p} riga {i}: testo di prova del contratto numero {p}{i}."
                                 for i in range(lines)) for p in range(1, n + 1))


@pytest.mark.parametrize("text", [_pages_text(), "x" * 3000, "  spazi iniziali. " * 200,
                                  "frase. " * 400, "breve"])
def test_chunk_spans_point_at_the_chunks(text):
    spans = srv.chunk_spans(text)
    assert [c for c, _a, _b in spans] == srv.chunk_text(text)
    for c, a, b in spans:
        assert text[a:b] == c


def test_chunk_pages():
    starts = [[0, 1], [500, 2], [1200, 3]]
    assert srv.chunk_pages(starts, 0, 400) == (1, 1)
    assert srv.chunk_pages(starts, 450, 900) == (1, 2)
    assert srv.chunk_pages(starts, 1300, 1400) == (3, 3)
    assert srv.chunk_pages(starts, 400, 1300) == (1, 3)
    assert srv.chunk_pages([[100, 4]], 0, 50) is None
    assert srv.chunk_pages(None, 0, 50) is None


def test_page_starts_are_validated():
    assert srv.normalize_page_starts([[0, 1], [10, 2], [5, 3], [20, 0], [30, True], "x", [40, 4]]) == [
        [0, 1], [10, 2], [40, 4]]
    assert srv.normalize_page_starts([]) is None
    r = srv.IngestRequest(text="t", source="nextcloud", page_starts=[[0, 1], [3, 2]])
    assert r.page_starts == [[0, 1], [3, 2]]


def test_ingest_stores_page_start_and_end(client, monkeypatch):
    text = _pages_text()
    starts, pos = [], 0
    for p, block in enumerate(text.split("\n\n"), 1):
        starts.append([pos, p])
        pos += len(block) + 2
    monkeypatch.setattr(srv, "embed_batch", lambda texts: [[0.1] * 4 for _ in texts])
    r = client.post("/v1/ingest", headers=ti.CALLERS["service-all"], json={
        "text": text, "source": "nextcloud", "doc_id": "/d/c.pdf", "user_id": "alice",
        "content_hash": "h", "page_starts": starts})
    assert r.status_code == 200, r.text[:300]
    rows = [json.loads(p[2]) for s, p in ti.CONN.executed if s.startswith("INSERT INTO jarvis_rag")]
    assert rows and all("page_start" in x and "page_end" in x for x in rows)
    assert rows[0]["page_start"] == 1 and rows[-1]["page_end"] == 4
    for x in rows:
        first = int(x["text"].split("Pagina ")[1].split(" ")[0])
        assert x["page_start"] == first
        assert x["page_end"] >= x["page_start"]
    assert any(x["page_end"] > x["page_start"] for x in rows)      # a chunk across two pages


def test_ingest_without_pages_stores_none(client, monkeypatch):
    monkeypatch.setattr(srv, "embed_batch", lambda texts: [[0.1] * 4 for _ in texts])
    r = client.post("/v1/ingest", headers=ti.CALLERS["service-all"], json={
        "text": "nota di testo " * 20, "source": "nextcloud", "doc_id": "/d/n.md",
        "user_id": "alice", "content_hash": "h"})
    assert r.status_code == 200
    rows = [json.loads(p[2]) for s, p in ti.CONN.executed if s.startswith("INSERT INTO jarvis_rag")]
    assert rows and not any("page_start" in x for x in rows)


def test_page_starts_change_no_job_key(monkeypatch):
    monkeypatch.setattr(srv, "norm_user", lambda u, **k: u or "alice")
    a = srv.IngestRequest(text="t", source="s", doc_id="d", content_hash="h")
    b = srv.IngestRequest(text="t", source="s", doc_id="d", content_hash="h", page_starts=[[0, 1]])
    assert srv._job_key(a) == srv._job_key(b)
    assert srv._logical_job_key(a) == srv._logical_job_key(b)


def test_hit_and_chunk_carry_pages():
    assert srv._hit_position({"chunk_index": 3, "page_start": 12, "page_end": 13}) == {
        "chunk_index": 3, "page_start": 12, "page_end": 13, "page": 12}
    assert srv._hit_position({"chunk_index": 3}) == {"chunk_index": 3}
    assert srv._chunk_out({"chunk_index": 2, "text": "x", "page_start": 4, "page_end": 5}, 0) == {
        "index": 2, "text": "x", "page_start": 4, "page_end": 5}
    assert srv._chunk_out({"text": "x", "page_start": True}, 7) == {"index": 7, "text": "x"}


ITEM = {"user_id": "alice", "source": "paperless", "doc_id": "paperless:7", "content_hash": "h1",
        "chunks": [{"chunk_index": 0, "page_start": 1, "page_end": 1},
                   {"chunk_index": 1, "page_start": 1, "page_end": 2}]}


@pytest.mark.parametrize("caller", ["alice-token", "bob-token", "oidc-alice", "personal-all"])
def test_patch_pages_is_service_only(client, caller):
    r = client.patch("/v1/documents/pages", json={"items": [ITEM]}, headers=ti.CALLERS[caller])
    assert r.status_code == 403
    assert not [e for e in ti.CONN.executed if "jarvis_rag" in e[0]]


def test_patch_pages_updates_payload_only_of_that_version(client):
    r = client.patch("/v1/documents/pages", json={"items": [ITEM]}, headers=ti.CALLERS["service-all"])
    assert r.status_code == 200, r.text[:200]
    (sql, params), = [e for e in ti.CONN.executed if "UPDATE jarvis_rag" in e[0]]
    assert "embedding" not in sql and "content_hash' = %s" in sql and "IS DISTINCT FROM" in sql
    assert json.loads(params[0]) == [{"chunk_index": 0, "page_start": 1, "page_end": 1},
                                     {"chunk_index": 1, "page_start": 1, "page_end": 2}]
    assert params[1:] == ("alice", "paperless", "paperless:7", "h1")


def test_patch_pages_rejects_bad_pages(client):
    bad = {**ITEM, "chunks": [{"chunk_index": 0, "page_start": 0, "page_end": 1}]}
    r = client.patch("/v1/documents/pages", json={"items": [bad]}, headers=ti.CALLERS["service-all"])
    assert r.status_code == 422
