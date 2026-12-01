# SPDX-License-Identifier: AGPL-3.0-only
"""POST /v1/documents/query: list and count DOCUMENTS, not chunks.

Two layers:

  * offline (always, CI): the query builder and the route on the doubles of
    test_isolation.py — the whitelist (422 outside it), the scopes authorised
    before any SQL, the timeout → 504, every value a bound parameter (the
    work-space rules are in test_spaces.py);
  * against a real Postgres (opt-in, RAG_TEST_PG_DSN=postgresql://…): a
    synthetic index of a few dozen chunks, and the route's counts compared
    with what the dataset says. Needs `psycopg` (v3), a different module
    from the psycopg2 the other suites replace with a double. Throwaway
    database: the test creates and drops its own table.

        docker run -d --rm --name rag-test-pg --tmpfs /var/lib/postgresql/data \\
          -e POSTGRES_PASSWORD=test -e POSTGRES_USER=test -p 127.0.0.1:55432:5432 \\
          postgres:16-alpine
        RAG_TEST_PG_DSN=postgresql://test:test@127.0.0.1:55432/test \\
          python -m pytest test_documents_query.py -q
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import pytest

import test_isolation as ti

srv = ti.srv
# the doubles of test_isolation (fake Postgres, tokens, resolver) for every test
world = ti.world


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    return TestClient(srv.app, raise_server_exceptions=False)


def _rag_sql():
    return [(s, p) for s, p in ti.CONN.executed if "jarvis_rag" in s]


# ── The builder ──────────────────────────────────────────────────────────────

def test_builder_reads_document_heads_of_the_given_scopes_only():
    where, params = srv.build_document_query(srv.DocumentQuery(), ["alice", "family"])
    assert srv.DOC_HEAD in where
    assert params == [["alice", "family"]]


def test_builder_every_filter_is_a_bound_parameter():
    q = srv.DocumentQuery(source="paperless", category="Finance", tags_any=["Invoice", " tax "],
                          file_type="pdf", title_contains="100%_off\\",
                          doc_id_prefixes=["/dav/a_b/"], indexed_from="2026-01-01",
                          indexed_to="2026-02-01")
    where, params = srv.build_document_query(q, ["alice"], project_slugs=["acme"])
    # no value is ever spliced into the SQL text
    for v in ("paperless", "Finance", "invoice", "pdf", "100", "2026-01-01", "acme"):
        assert v not in where
    assert params[0] == ["alice"] and params[1] == ["acme"]
    assert "paperless" in params and "Finance" in params and "pdf" in params
    assert ["invoice", "tax"] in params                     # normalised, lower-case
    # LIKE metacharacters in the title are literal
    assert "%100\\%\\_off\\\\%" in params
    assert "/dav/a\\_b/%" in params
    assert "2026-01-01" in params and "2026-02-01" in params
    assert "lower(payload->>'category') = lower(%s)" in where
    assert "payload->'tags' ?| %s" in where


# ── The route, offline ───────────────────────────────────────────────────────

@pytest.mark.parametrize("body", [
    {"group_by": "title"}, {"group_by": "user_id"}, {"group_by": "1; DROP TABLE x"},
    {"mode": "sum"}, {"order": "random()"}, {"limit": 51}, {"limit": 0},
    {"indexed_from": "2026-1-1"}, {"indexed_to": "yesterday"},
    {"indexed_from": "2026-02-01", "indexed_to": "2026-01-01"},
    {"tags_any": ["x"] * 11}, {"title_contains": "x" * 201},
])
def test_outside_the_whitelist_is_422_and_no_query_runs(client, body):
    ti.CONN.executed.clear()
    r = client.post("/v1/documents/query", json={"user_id": "alice", **body},
                    headers=ti.CALLERS["service-all"])
    assert r.status_code == 422, (body, r.status_code, r.text[:200])
    assert not _rag_sql()


def test_list_and_count_shapes_and_date_basis(client):
    r = client.post("/v1/documents/query", json={"user_id": "alice"},
                    headers=ti.CALLERS["service-all"])
    assert r.status_code == 200, r.text[:200]
    d = r.json()
    assert d["mode"] == "list" and d["total"] == 0 and d["documents"] == []
    assert d["date_basis"] == "indexed_at"
    r = client.post("/v1/documents/query",
                    json={"user_id": "alice", "mode": "count", "group_by": "tag"},
                    headers=ti.CALLERS["service-all"])
    d = r.json()
    assert r.status_code == 200 and d["groups"] == [] and d["truncated"] is False
    sql = " ".join(s for s, _ in _rag_sql())
    assert "jsonb_array_elements_text" in sql and srv.DOC_HEAD in sql
    # the statement carries its timeout
    assert any("statement_timeout" in s for s, _ in ti.CONN.executed)


def test_bob_cannot_list_or_count_alice(client):
    for body in ({"user_id": "alice"}, {"user_ids": ["bob", "alice"]},
                 {"user_ids": ["bob", "alice"], "mode": "count", "group_by": "source"}):
        ti.CONN.executed.clear()
        r = client.post("/v1/documents/query", json=body, headers=ti.CALLERS["oidc-bob"])
        assert r.status_code == 403, body
        assert not _rag_sql()
    # his own: the scope list is exactly what he named
    ti.CONN.executed.clear()
    r = client.post("/v1/documents/query", json={"user_ids": ["bob", "family"]},
                    headers=ti.CALLERS["oidc-bob"])
    assert r.status_code == 200
    assert all(p[0] == ["bob", "family"] for _s, p in _rag_sql())


def test_timeout_is_a_clean_504(client, monkeypatch):
    class Canceled(Exception):
        pgcode = "57014"

    class Cur(ti.Cur):
        def execute(self, sql, params=None):
            super().execute(sql, params)
            if "COUNT(*)" in sql:
                raise Canceled("canceling statement due to statement timeout")

    class Conn(ti.Conn):
        def cursor(self, cursor_factory=None):
            return Cur(self)

    monkeypatch.setattr(srv, "get_conn", lambda: Conn())
    r = client.post("/v1/documents/query", json={"user_id": "alice"},
                    headers=ti.CALLERS["service-all"])
    assert r.status_code == 504 and r.headers["X-Error-Code"] == "documents.query_timeout"


# ── Against a real Postgres (opt-in) ─────────────────────────────────────────

PG_DSN = os.getenv("RAG_TEST_PG_DSN", "")
pg = pytest.mark.skipif(not PG_DSN, reason="RAG_TEST_PG_DSN not set (real Postgres, opt-in)")

#: (user, source, doc_id, title, chunks, parts, tags, category, file_type, indexed_at)
DOCS = [
    ("alice", "paperless", "p1", "Invoice acme 2026-01", 3, 1, ["invoice"], "finance", "pdf", "2026-01-05"),
    ("alice", "paperless", "p2", "Invoice acme 2026-02", 2, 1, ["invoice", "tax"], "finance", "pdf", "2026-02-03"),
    ("alice", "paperless", "p3", "Contract example.com", 5, 1, ["contract"], "legal", "pdf", "2026-02-20"),
    ("alice", "nextcloud", "/dav/a/notes.md", "notes", 1, 1, None, None, "md", "2026-03-01"),
    ("alice", "nextcloud", "/dav/a/book.pdf", "A long 100%_book", 4, 3, ["book"], "personal", "pdf", "2026-03-02"),
    ("alice", "calendar", "c1", "Dentist", 1, 1, [], "health", "ics", "2026-03-03"),
    ("family", "paperless", "f1", "Invoice acme household", 2, 1, ["invoice"], "finance", "pdf", "2026-01-10"),
    ("bob", "paperless", "b1", "Invoice acme for bob", 2, 1, ["invoice"], "finance", "pdf", "2026-01-11"),
    ("bob", "nextcloud", "/dav/b/x.txt", "x", 1, 1, None, None, "txt", "2026-01-12"),
]


@pytest.fixture
def real_db(monkeypatch):
    psycopg = pytest.importorskip("psycopg")
    conn = psycopg.connect(PG_DSN)
    cur = conn.cursor()
    cur.execute("DROP TABLE IF EXISTS jarvis_rag")
    cur.execute("""CREATE TABLE jarvis_rag (id SERIAL PRIMARY KEY, payload JSONB,
        created_at TIMESTAMPTZ DEFAULT NOW())""")
    cur.execute("""CREATE INDEX jarvis_rag_doc_head_idx
        ON jarvis_rag ((payload->>'user_id'), (payload->>'source'), created_at)
        WHERE (payload->>'chunk_index') = '0'""")
    for (u, src, did, title, chunks, parts, tags, cat, ft, at) in DOCS:
        ts = datetime.fromisoformat(at).replace(tzinfo=timezone.utc)
        for part in range(parts):
            for n in range(chunks):
                p = {"text": f"chunk {n} of {title}", "source": src, "title": title,
                     "doc_id": did, "user_id": u, "file_type": ft, "part_index": part,
                     "part_total": parts,
                     "chunk_index": part * srv.CHUNK_INDEX_STRIDE + n}
                if tags is not None:
                    p["tags"] = tags
                if cat:
                    p["category"] = cat
                cur.execute("INSERT INTO jarvis_rag (payload, created_at) VALUES (%s, %s)",
                            (json.dumps(p), ts))
    conn.commit()

    class Wrap:
        """A fresh connection per request, closed by the route like psycopg2's."""
        def __call__(self):
            return psycopg.connect(PG_DSN)

    monkeypatch.setattr(srv, "get_conn", Wrap())
    yield conn
    cur.execute("DROP TABLE IF EXISTS jarvis_rag")
    conn.commit()
    conn.close()


def _post(client, body, who="service-all"):
    r = client.post("/v1/documents/query", json=body, headers=ti.CALLERS[who])
    assert r.status_code == 200, r.text[:300]
    return r.json()


def _expected(users, pred=lambda d: True):
    return [d for d in DOCS if d[0] in users and pred(d)]


@pg
def test_pg_count_per_source_matches_the_dataset(client, real_db):
    d = _post(client, {"user_ids": ["alice", "family"], "mode": "count", "group_by": "source"})
    want: dict = {}
    for doc in _expected({"alice", "family"}):
        want[doc[1]] = want.get(doc[1], 0) + 1
    assert {g["key"]: g["count"] for g in d["groups"]} == want
    assert d["total"] == sum(want.values()) == 7      # documents, not the 25 chunks


@pg
def test_pg_count_with_filters(client, real_db):
    d = _post(client, {"user_ids": ["alice", "family"], "mode": "count", "source": "paperless",
                       "title_contains": "acme"})
    assert d["total"] == 3
    d = _post(client, {"user_id": "alice", "mode": "count", "tags_any": ["invoice", "contract"]})
    assert d["total"] == 3
    d = _post(client, {"user_id": "alice", "mode": "count", "category": "FINANCE"})
    assert d["total"] == 2
    d = _post(client, {"user_id": "alice", "mode": "count",
                       "indexed_from": "2026-02-01", "indexed_to": "2026-03-01"})
    assert d["total"] == 2
    # a literal % and _ in the title, not wildcards
    d = _post(client, {"user_id": "alice", "mode": "count", "title_contains": "100%_"})
    assert d["total"] == 1
    d = _post(client, {"user_id": "alice", "mode": "count", "title_contains": "_"})
    assert d["total"] == 1


@pg
def test_pg_group_by_tag_and_month(client, real_db):
    d = _post(client, {"user_id": "alice", "mode": "count", "group_by": "tag"})
    assert {g["key"]: g["count"] for g in d["groups"]} == {
        "invoice": 2, "tax": 1, "contract": 1, "book": 1}
    d = _post(client, {"user_id": "alice", "mode": "count", "group_by": "month"})
    assert [(g["key"], g["count"]) for g in d["groups"]] == [
        ("2026-01", 1), ("2026-02", 2), ("2026-03", 3)]
    d = _post(client, {"user_id": "alice", "mode": "count", "group_by": "category"})
    assert {g["key"]: g["count"] for g in d["groups"]}["(none)"] == 1


@pg
def test_pg_list_recent_and_by_title(client, real_db):
    d = _post(client, {"user_id": "alice", "source": "paperless", "limit": 2})
    assert [x["doc_id"] for x in d["documents"]] == ["p3", "p2"]
    assert d["total"] == 3 and d["truncated"] is True
    assert d["documents"][0]["indexed_at"].startswith("2026-02-20")
    assert "text" not in d["documents"][0]
    d = _post(client, {"user_id": "alice", "order": "title", "limit": 50})
    titles = [x["title"] for x in d["documents"]]
    assert titles == sorted(titles, key=str.lower) and len(titles) == 6
    # the multi-part book is ONE document
    assert sum(1 for x in d["documents"] if x["doc_id"] == "/dav/a/book.pdf") == 1


@pg
def test_pg_isolation_bob_sees_only_his(client, real_db):
    d = _post(client, {"user_ids": ["bob", "family"], "mode": "count", "group_by": "source"},
              who="oidc-bob")
    assert {g["key"]: g["count"] for g in d["groups"]} == {"paperless": 2, "nextcloud": 1}
    r = client.post("/v1/documents/query", json={"user_id": "alice"},
                    headers=ti.CALLERS["oidc-bob"])
    assert r.status_code == 403


@pg
def test_pg_uses_the_partial_index(real_db):
    """With the predicate DOC_HEAD the planner can use the partial index (not
    a guarantee of the plan on a toy table, so only the predicate is checked
    to be implied: EXPLAIN with seqscan off must name the index)."""
    cur = real_db.cursor()
    where, params = srv.build_document_query(srv.DocumentQuery(source="paperless"), ["alice"])
    cur.execute("SET enable_seqscan = off")
    cur.execute(f"EXPLAIN SELECT COUNT(*) FROM jarvis_rag WHERE {where}", params)
    plan = "\n".join(r[0] for r in cur.fetchall())
    assert "jarvis_rag_doc_head_idx" in plan, plan
    real_db.rollback()


@pg
def test_pg_list_pages_with_offset(client, real_db):
    a = _post(client, {"user_id": "alice", "order": "title", "limit": 4})
    b = _post(client, {"user_id": "alice", "order": "title", "limit": 4, "offset": 4})
    ids = [x["doc_id"] for x in a["documents"] + b["documents"]]
    assert len(ids) == len(set(ids)) == 6
    assert a["truncated"] is True and b["truncated"] is False


def test_offset_is_bounded(client):
    r = client.post("/v1/documents/query", json={"user_id": "alice", "offset": 10_001},
                    headers=ti.CALLERS["service-all"])
    assert r.status_code == 422
