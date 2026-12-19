# SPDX-License-Identifier: MPL-2.0
"""PATCH /v1/documents/tags (Phase 0.5): tags and category on a document version already indexed,
without re-embedding. The contract is the one eri-brain-ingest's later tagging pass calls
(ingest_core/autotag_queue): items {user_id, source, doc_id, content_hash, tags, category} -> one
{matched, updated} per item, in order. Offline here; on a real Postgres in
tests-realdb/test_rag_tags_real.py."""
from __future__ import annotations

import json

import pytest

import test_isolation as ti

srv = ti.srv
world = ti.world

ITEM = {"user_id": "alice", "source": "nextcloud", "doc_id": "/files/a.pdf", "content_hash": "h1",
        "tags": ["invoice", "acme"], "category": "finance"}


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    return TestClient(srv.app, raise_server_exceptions=False)


class _Cur:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        self.conn.executed.append((" ".join(sql.split()), params))

    def fetchone(self):
        return self.conn.answers.pop(0)

    def close(self):
        pass


class _Conn:
    def __init__(self, answers):
        self.executed, self.answers, self.committed = [], list(answers), False

    def cursor(self, cursor_factory=None):
        return _Cur(self)

    def commit(self):
        self.committed = True

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.mark.parametrize("caller", ["alice-token", "bob-token", "oidc-alice", "personal-all"])
def test_tags_route_is_service_only(client, caller):
    r = client.patch("/v1/documents/tags", json={"items": [ITEM]}, headers=ti.CALLERS[caller])
    assert r.status_code == 403
    assert not [e for e in ti.CONN.executed if "eri_rag" in e[0]]


def test_one_result_per_item_in_order(client, monkeypatch):
    conn = _Conn([(4, 4), (0, 0), (3, 0)])
    monkeypatch.setattr(srv, "get_conn", lambda: conn)
    items = [ITEM, dict(ITEM, doc_id="/files/b.pdf"), dict(ITEM, doc_id="/files/c.pdf", content_hash="h3")]
    r = client.patch("/v1/documents/tags", json={"items": items}, headers=ti.CALLERS["service-all"])
    assert r.status_code == 200, r.text[:300]
    assert r.json() == {"results": [{"matched": 4, "updated": 4}, {"matched": 0, "updated": 0},
                                    {"matched": 3, "updated": 0}]}
    assert conn.committed and len(conn.executed) == 3


def test_the_sql_guards_the_version_and_compares_each_key(client, monkeypatch):
    conn = _Conn([(2, 1)])
    monkeypatch.setattr(srv, "get_conn", lambda: conn)
    client.patch("/v1/documents/tags", json={"items": [ITEM]}, headers=ti.CALLERS["service-all"])
    (sql, params), = conn.executed
    assert "payload->>'content_hash' = %s" in sql and "payload || %s::jsonb" in sql
    assert "t.payload->'tags' IS DISTINCT FROM %s::jsonb OR t.payload->'category' IS DISTINCT FROM %s::jsonb" in sql
    assert "@>" not in sql and "embedding" not in sql          # containment would call ["a"] inside ["a","b"] "done"
    assert params[:4] == ["alice", "nextcloud", "/files/a.pdf", "h1"]
    assert json.loads(params[4]) == {"tags": ["invoice", "acme"], "category": "finance"}
    assert [json.loads(p) for p in params[5:]] == [["invoice", "acme"], "finance"]


def test_an_empty_value_leaves_the_key_alone(client, monkeypatch):
    conn = _Conn([(2, 0), (5, 0)])
    monkeypatch.setattr(srv, "get_conn", lambda: conn)
    r = client.patch("/v1/documents/tags", headers=ti.CALLERS["service-all"],
                     json={"items": [dict(ITEM, tags=[], category="finance"), dict(ITEM, tags=None, category="")]})
    assert r.json()["results"] == [{"matched": 2, "updated": 0}, {"matched": 5, "updated": 0}]
    (s1, p1), (s2, p2) = conn.executed
    assert json.loads(p1[4]) == {"category": "finance"} and "'tags'" not in s1
    assert s2.startswith("SELECT count(*) FROM eri_rag") and "UPDATE" not in s2      # nothing to write: only matched


@pytest.mark.parametrize("bad", [
    {"items": []}, {"items": [ITEM] * 201}, {"items": [dict(ITEM, content_hash="")]},
    {"items": [dict(ITEM, tags=["x" * 101])]}, {"items": [dict(ITEM, tags=["t"] * 51)]},
    {"items": [dict(ITEM, category="c" * 101)]}, {"items": [dict(ITEM, user_id="")]}])
def test_validation(client, bad):
    r = client.patch("/v1/documents/tags", json=bad, headers=ti.CALLERS["service-all"])
    assert r.status_code == 422


def test_tags_and_category_never_reach_the_job_keys_or_the_embedded_text():
    """No re-embedding is possible through them: the same document with other tags is the same job."""
    a = srv.IngestRequest(text="t", source="s", doc_id="d", user_id="alice", content_hash="h")
    b = srv.IngestRequest(text="t", source="s", doc_id="d", user_id="alice", content_hash="h",
                          tags=["x"], category="y")
    assert srv.job_key("alice", a.source, a.doc_id, a.pipeline_version, a.content_hash, a.text, a.part_index) == \
        srv.job_key("alice", b.source, b.doc_id, b.pipeline_version, b.content_hash, b.text, b.part_index)
    import inspect
    assert "tags" not in inspect.signature(srv.embed_header).parameters
