# SPDX-License-Identifier: MPL-2.0
"""Who can read whose documents, decided by the REAL SQL and the REAL registry.

The offline matrix (eri-rag-api/test_isolation.py) proves the routes ask the resolver;
here the resolver reads `brain_users` / `brain_scope_grants` / `mcp_tokens` from a
migrated Postgres, and the filters `payload->>'user_id' = ANY(...)` run against rows.
A request that is allowed must return ONLY rows of an authorised scope; a request that is
denied must not even reach the table."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import rag_harness as h
from rag_harness import T_ALICE, T_BOB, T_PERSONAL_ALL, T_SERVICE, bearer


@pytest.fixture
def world(migrated_db, monkeypatch):
    srv = h.load_server()
    h.point_at(srv, monkeypatch, migrated_db)
    h.seed_world(migrated_db)
    with TestClient(srv.app, raise_server_exceptions=False) as client:   # the lifespan creates eri_rag
        h.add_doc(migrated_db, "alice", "a1", "alpha secret of alice", title="Alice contract")
        h.add_doc(migrated_db, "alice", "a2", "second alice note", source="paperless")
        h.add_doc(migrated_db, "bob", "b1", "bravo secret of bob", title="Bob invoice", hot=1)
        h.add_doc(migrated_db, "family", "f1", "mortgage shared by the family", hot=2)
        h.add_doc(migrated_db, "carol", "c1", "carol private diary", hot=3)
        h.forget_caches(srv)
        yield client, migrated_db, srv


def _owners(r):
    return {d["user_id"] for d in r.json()["documents"]}


def test_document_list_returns_only_the_callers_scope(world):
    client, *_ = world
    r = client.post("/v1/documents/query", json={"user_id": "alice"}, headers=bearer(T_ALICE))
    assert r.status_code == 200, r.text
    assert _owners(r) == {"alice"} and r.json()["total"] == 2
    r = client.post("/v1/documents/query", json={"user_id": "bob"}, headers=bearer(T_BOB))
    assert _owners(r) == {"bob"} and r.json()["total"] == 1


def test_empty_user_id_means_the_caller_not_somebody_else(world):
    client, *_ = world
    r = client.post("/v1/documents/query", json={}, headers=bearer(T_BOB))
    assert r.status_code == 200 and _owners(r) == {"bob"}


def test_shared_group_is_readable_by_its_members_only(world):
    client, *_ = world
    for tok in (T_ALICE, T_BOB):
        r = client.post("/v1/documents/query", json={"user_id": "family"}, headers=bearer(tok))
        assert r.status_code == 200 and _owners(r) == {"family"}


@pytest.mark.parametrize("target", ["alice", "carol"])
def test_other_peoples_scope_is_refused_and_leaks_nothing(world, target):
    client, _dsn, _ = world
    r = client.post("/v1/documents/query", json={"user_id": target}, headers=bearer(T_BOB))
    assert r.status_code == 403
    assert "secret" not in r.text and "diary" not in r.text
    r = client.post("/v1/documents/query", json={"user_ids": ["bob", target]}, headers=bearer(T_BOB))
    assert r.status_code == 403, "one forbidden scope in a list refuses the whole list"


def test_search_filters_rows_by_scope_in_both_legs(world):
    client, *_ = world
    # vector leg and keyword leg: "secret" is in alice's and bob's text only
    r = client.post("/v1/search", json={"query": "secret", "user_ids": ["bob", "family"], "limit": 20},
                    headers=bearer(T_BOB))
    assert r.status_code == 200, r.text
    users = {x["user_id"] for x in r.json()["results"]} if "results" in r.json() else set()
    assert users and users <= {"bob", "family"}
    assert "alice" not in users and "carol" not in users


def test_search_default_scope_never_includes_other_people(world):
    client, *_ = world
    r = client.post("/v1/search", json={"query": "secret", "limit": 50}, headers=bearer(T_ALICE))
    assert r.status_code == 200
    users = {x["user_id"] for x in r.json()["results"]}
    assert users == {"alice"}


def test_get_document_is_scoped_to_its_owner(world):
    client, *_ = world
    ok = client.get("/v1/document?doc_id=b1&user_id=bob", headers=bearer(T_BOB))
    assert ok.status_code == 200 and "bravo secret" in ok.text
    # same doc_id, asked as another person's scope: refused; and a doc that exists only for bob
    # is simply not found under alice's own scope
    assert client.get("/v1/document?doc_id=b1&user_id=bob", headers=bearer(T_ALICE)).status_code == 403
    nf = client.get("/v1/document?doc_id=b1&user_id=alice", headers=bearer(T_ALICE))
    assert nf.status_code == 404 and "bravo" not in nf.text


def test_same_doc_id_in_two_scopes_does_not_mix(world):
    client, dsn, _ = world
    h.add_doc(dsn, "alice", "shared-name", "ALICE VERSION", hot=5)
    h.add_doc(dsn, "bob", "shared-name", "BOB VERSION", hot=6)
    a = client.get("/v1/document?doc_id=shared-name&user_id=alice", headers=bearer(T_ALICE))
    b = client.get("/v1/document?doc_id=shared-name&user_id=bob", headers=bearer(T_BOB))
    assert "ALICE" in a.text and "BOB" not in a.text
    assert "BOB" in b.text and "ALICE" not in b.text


def test_project_filter_runs_in_the_query(world):
    """build_document_query with an active space's project list: documents outside it are invisible."""
    client, dsn, srv = world
    h.add_doc(dsn, "alice", "p1", "in project", project="atlas", hot=7)
    h.add_doc(dsn, "alice", "p2", "other project", project="zephyr", hot=8)
    req = srv.DocumentQuery(user_id="alice")
    where, params = srv.build_document_query(req, ["alice"], ["atlas"])
    rows = h.run(dsn, f"SELECT payload->>'doc_id' FROM eri_rag WHERE {where} ORDER BY 1", params, fetch=True)
    assert [r[0] for r in rows] == ["p1"], "documents with no project or another project stay hidden"


def test_doc_id_prefix_filter_escapes_like_wildcards(world):
    client, dsn, srv = world
    h.add_doc(dsn, "alice", "folder_a/x", "x", hot=9)
    h.add_doc(dsn, "alice", "folderXa/x", "y", hot=10)
    req = srv.DocumentQuery(user_id="alice", doc_id_prefixes=["folder_a/"])
    where, params = srv.build_document_query(req, ["alice"])
    rows = h.run(dsn, f"SELECT payload->>'doc_id' FROM eri_rag WHERE {where}", params, fetch=True)
    assert [r[0] for r in rows] == ["folder_a/x"], "`_` in a prefix is a literal, not a wildcard"


def test_delete_is_service_only_and_never_crosses_users(world):
    client, dsn, _ = world
    h.add_doc(dsn, "bob", "a1", "bob's own a1", hot=11)          # same doc_id as alice's a1
    n = lambda: h.run(dsn, "SELECT count(*) FROM eri_rag WHERE payload->>'doc_id'='a1'", fetch=True)[0][0]
    assert n() == 2
    # a person, even deleting her own document: refused (the tombstone is the service's job)
    assert client.delete("/v1/source/a1?source=nextcloud&user_id=alice", headers=bearer(T_ALICE)).status_code == 403
    assert client.delete("/v1/source/a1?source=nextcloud&user_id=alice", headers=bearer(T_PERSONAL_ALL)).status_code == 403
    assert n() == 2
    r = client.delete("/v1/source/a1?source=nextcloud&user_id=alice", headers=bearer(T_SERVICE))
    assert r.status_code == 200 and r.json()["deleted"] == 1
    left = h.run(dsn, "SELECT payload->>'user_id' FROM eri_rag WHERE payload->>'doc_id'='a1'", fetch=True)
    assert left == [("bob",)]
    tomb = h.run(dsn, "SELECT user_id, source, doc_id FROM ingest_tombstones", fetch=True)
    assert tomb == [("alice", "nextcloud", "a1")]


def test_deactivated_person_loses_the_token_and_the_data(world):
    client, dsn, srv = world
    assert client.post("/v1/documents/query", json={}, headers=bearer(T_BOB)).status_code == 200
    h.run(dsn, "UPDATE brain_users SET active=false WHERE user_id='bob'")
    h.forget_caches(srv)
    r = client.post("/v1/documents/query", json={}, headers=bearer(T_BOB))
    assert r.status_code in (401, 403), r.text
    assert "bravo" not in r.text
