# SPDX-License-Identifier: AGPL-3.0-only
"""Document date and metadata (SPEC §119): doc_date/meta at ingest, the
PATCH /v1/documents/meta backfill (no re-embedding), and the document-date
filters of POST /v1/documents/query.

Offline part always runs (validation, authorisation, the SQL shape); the
real-Postgres part is opt-in like test_documents_query.py (RAG_TEST_PG_DSN).
"""
from __future__ import annotations

import json

import pytest

import test_documents_query as tdq
import test_isolation as ti

srv = ti.srv
world = ti.world
real_db = tdq.real_db
pg = tdq.pg


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    return TestClient(srv.app, raise_server_exceptions=False)


# ── Normalisation ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,want", [
    ("2026-01-31", "2026-01-31"), ("2026-01-31T23:30:00+01:00", "2026-01-31"),
    ("2026-01-31 08:00", "2026-01-31"), ("", None), (None, None)])
def test_doc_date_normalised(raw, want):
    assert srv.normalize_doc_date(raw) == want


@pytest.mark.parametrize("raw", ["31/01/2026", "yesterday", "1850-01-01", "2200-01-01", "2026-13-01"])
def test_doc_date_garbage_rejected(raw):
    with pytest.raises(ValueError):
        srv.normalize_doc_date(raw)


def test_meta_whitelist():
    assert srv.normalize_meta({"correspondent": " Acme ", "document_type": "Invoice",
                               "secret": "x", "owner": 3}) == {
        "correspondent": "Acme", "document_type": "Invoice"}
    assert srv.normalize_meta({"correspondent": ""}) is None
    assert srv.normalize_meta(None) is None
    assert len(srv.normalize_meta({"correspondent": "x" * 999})["correspondent"]) == srv.DOC_META_MAX


def test_ingest_request_carries_date_and_meta():
    r = srv.IngestRequest(text="hello", source="paperless", user_id="alice",
                          doc_date="2026-02-03T10:00:00Z", meta={"correspondent": "Acme", "x": 1})
    assert r.doc_date == "2026-02-03" and r.meta == {"correspondent": "Acme"}
    # the queue stores model_dump(): the worker re-posts it with both fields
    assert r.model_dump()["doc_date"] == "2026-02-03"


# ── PATCH /v1/documents/meta, offline ───────────────────────────────────────

ITEM = {"user_id": "alice", "source": "paperless", "doc_id": "p1", "doc_date": "2026-01-05",
        "meta": {"correspondent": "Acme"}}


@pytest.mark.parametrize("caller", ["alice-token", "bob-token", "oidc-alice", "personal-all"])
def test_patch_meta_is_service_only(client, caller):
    r = client.patch("/v1/documents/meta", json={"items": [ITEM]}, headers=ti.CALLERS[caller])
    assert r.status_code == 403
    assert not [e for e in ti.CONN.executed if "jarvis_rag" in e[0]]


def test_patch_meta_sql_touches_only_rows_that_differ(client):
    r = client.patch("/v1/documents/meta", json={"items": [ITEM]}, headers=ti.CALLERS["service-all"])
    assert r.status_code == 200, r.text[:200]
    (sql, params), = [e for e in ti.CONN.executed if "UPDATE jarvis_rag" in e[0]]
    assert "payload || %s::jsonb" in sql and "NOT (payload @> %s::jsonb)" in sql
    assert "embedding" not in sql
    assert json.loads(params[0]) == {"doc_date": "2026-01-05", "meta": {"correspondent": "Acme"}}
    assert params[1:4] == ("alice", "paperless", "p1")


@pytest.mark.parametrize("bad", [
    {"items": []}, {"items": [dict(ITEM, doc_date="nope")]}, {"items": [ITEM] * 201},
    {"items": [dict(ITEM, user_id="")]}])
def test_patch_meta_validation(client, bad):
    r = client.patch("/v1/documents/meta", json=bad, headers=ti.CALLERS["service-all"])
    assert r.status_code == 422


def test_patch_meta_nothing_to_write_runs_no_update(client):
    r = client.patch("/v1/documents/meta", json={"items": [dict(ITEM, doc_date=None, meta=None)]},
                     headers=ti.CALLERS["service-all"])
    assert r.status_code == 200 and r.json()["updated_documents"] == 0
    assert not [e for e in ti.CONN.executed if "UPDATE jarvis_rag" in e[0]]


def test_query_date_filters_are_parameters_and_basis_is_doc_date(client):
    r = client.post("/v1/documents/query", headers=ti.CALLERS["service-all"],
                    json={"user_id": "alice", "mode": "count", "date_from": "2026-01-01",
                          "date_to": "2027-01-01", "correspondent": "Acme",
                          "group_by": "document_type"})
    assert r.status_code == 200, r.text[:200]
    d = r.json()
    assert d["date_basis"] == "doc_date" and "undated_excluded" in d
    sql = " ".join(s for s, _ in ti.CONN.executed if "jarvis_rag" in s)
    assert "2026-01-01" not in sql and "Acme" not in sql
    assert "payload->>'doc_date' IS NULL" in sql


@pytest.mark.parametrize("body", [
    {"date_from": "2026-02-01", "date_to": "2026-01-01"}, {"date_from": "2026"},
    {"group_by": "meta"}, {"order": "doc_date"}, {"correspondent": "x" * 201}])
def test_query_new_fields_whitelisted(client, body):
    r = client.post("/v1/documents/query", json={"user_id": "alice", **body},
                    headers=ti.CALLERS["service-all"])
    assert r.status_code == 422, body


# ── Against a real Postgres (opt-in) ─────────────────────────────────────────

DATES = {  # doc_id → (doc_date, meta); the rest stays undated
    "p1": ("2025-12-28", {"correspondent": "Acme", "document_type": "Invoice"}),
    "p2": ("2026-01-30", {"correspondent": "Acme", "document_type": "Invoice"}),
    "p3": ("2026-02-15", {"correspondent": "Example Ltd", "document_type": "Contract"}),
    "/dav/a/notes.md": ("2026-03-01", None),
    "c1": ("2026-03-10", None),
}


def _patch(client, items):
    r = client.patch("/v1/documents/meta", json={"items": items}, headers=ti.CALLERS["service-all"])
    assert r.status_code == 200, r.text[:300]
    return r.json()


def _alice_items():
    out = []
    for (u, src, did, *_rest) in tdq.DOCS:
        if u == "alice" and did in DATES:
            dd, meta = DATES[did]
            out.append({"user_id": u, "source": src, "doc_id": did, "doc_date": dd, "meta": meta})
    return out


@pg
def test_pg_backfill_writes_every_chunk_once_and_is_idempotent(client, real_db):
    cur = real_db.cursor()
    cur.execute("SELECT md5(string_agg(payload->>'text', '' ORDER BY id)) FROM jarvis_rag")
    before_text = cur.fetchone()[0]
    first = _patch(client, _alice_items())
    assert first["updated_documents"] == 5
    assert first["updated_chunks"] == 3 + 2 + 5 + 1 + 1      # every chunk of p1, p2, p3, notes, c1
    again = _patch(client, _alice_items())
    assert again["updated_documents"] == 0 and again["updated_chunks"] == 0
    real_db.rollback()
    cur.execute("SELECT md5(string_agg(payload->>'text', '' ORDER BY id)) FROM jarvis_rag")
    assert cur.fetchone()[0] == before_text                   # text untouched
    cur.execute("SELECT count(*) FROM jarvis_rag WHERE payload->>'doc_id'='p3' "
                "AND payload->>'doc_date'='2026-02-15'")
    assert cur.fetchone()[0] == 5
    real_db.rollback()


@pg
def test_pg_backfill_never_crosses_owners(client, real_db):
    _patch(client, [{"user_id": "alice", "source": "paperless", "doc_id": "b1", "doc_date": "2026-01-01"}])
    cur = real_db.cursor()
    cur.execute("SELECT count(*) FROM jarvis_rag WHERE payload ? 'doc_date'")
    assert cur.fetchone()[0] == 0          # b1 is bob's: alice's item matched nothing
    real_db.rollback()


@pg
def test_pg_count_by_correspondent_and_year(client, real_db):
    _patch(client, _alice_items())
    d = tdq._post(client, {"user_id": "alice", "mode": "count", "correspondent": "acme",
                           "date_from": "2026-01-01", "date_to": "2027-01-01"})
    assert d["total"] == 1 and d["date_basis"] == "doc_date"
    # acme documents without a date: none (both dated); undated among the rest
    d = tdq._post(client, {"user_id": "alice", "mode": "count", "source": "paperless",
                           "date_from": "2020-01-01"})
    assert d["total"] == 3 and d["undated_excluded"] == 0
    d = tdq._post(client, {"user_id": "alice", "mode": "count", "date_from": "2020-01-01"})
    assert d["total"] == 5 and d["undated_excluded"] == 1     # the book has no date
    d = tdq._post(client, {"user_id": "alice", "mode": "count", "group_by": "doc_year"})
    assert {g["key"]: g["count"] for g in d["groups"]} == {"2025": 1, "2026": 4, "(none)": 1}
    d = tdq._post(client, {"user_id": "alice", "mode": "count", "group_by": "correspondent",
                           "source": "paperless"})
    assert {g["key"]: g["count"] for g in d["groups"]} == {"Acme": 2, "Example Ltd": 1}


@pg
def test_pg_list_by_document_date(client, real_db):
    _patch(client, _alice_items())
    d = tdq._post(client, {"user_id": "alice", "order": "date", "limit": 3})
    assert [x["doc_id"] for x in d["documents"]] == ["c1", "/dav/a/notes.md", "p3"]
    assert d["documents"][2]["doc_date"] == "2026-02-15"
    assert d["documents"][2]["meta"] == {"correspondent": "Example Ltd", "document_type": "Contract"}
    d = tdq._post(client, {"user_id": "alice", "order": "date", "limit": 50})
    assert d["documents"][-1]["doc_date"] is None            # undated last


@pg
def test_pg_unchanged_ingest_refreshes_the_date_without_embedding(client, real_db, monkeypatch):
    """The ingest route's «unchanged» branch writes a new doc_date/meta on the
    existing chunks and never calls the embedder."""
    cur = real_db.cursor()
    cur.execute("ALTER TABLE jarvis_rag ADD COLUMN IF NOT EXISTS embedding TEXT")
    cur.execute("UPDATE jarvis_rag SET payload = payload || "
                "'{\"content_hash\":\"h1\",\"pipeline_version\":\"v1\"}'::jsonb "
                "WHERE payload->>'doc_id'='p1'")
    real_db.commit()
    monkeypatch.setattr(srv, "embed_batch", lambda texts: (_ for _ in ()).throw(
        AssertionError("re-embedding on an unchanged document")))
    r = client.post("/v1/ingest", headers=ti.CALLERS["service-all"], json={
        "text": "chunk 0 of Invoice acme 2026-01 " * 3, "source": "paperless", "doc_id": "p1",
        "user_id": "alice", "content_hash": "h1", "doc_date": "2025-12-28",
        "meta": {"correspondent": "Acme"}})
    assert r.status_code == 200 and r.json()["status"] == "unchanged", r.text[:300]
    cur.execute("SELECT count(*) FROM jarvis_rag WHERE payload->>'doc_id'='p1' "
                "AND payload->>'doc_date'='2025-12-28' AND payload->'meta'->>'correspondent'='Acme'")
    assert cur.fetchone()[0] == 3
    real_db.rollback()
