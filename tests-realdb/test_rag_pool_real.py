# SPDX-License-Identifier: MPL-2.0
"""eri-rag-api's connection pool on a real Postgres: connections are reused, go back idle (not
"idle in transaction"), and a pooled backend killed by the server is replaced, not served."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import rag_harness as h
from rag_harness import T_ALICE, bearer

pytestmark = h.py_only          # the pool is the Python module's


@pytest.fixture
def world(migrated_db, monkeypatch):
    srv = h.load_server()
    h.point_at(srv, monkeypatch, migrated_db)
    monkeypatch.setattr(srv, "PG_POOL_MAX", 4)
    h.seed_world(migrated_db)
    with TestClient(srv.app, raise_server_exceptions=False) as client:
        h.add_doc(migrated_db, "alice", "a1", "alpha secret of alice", title="Alice contract")
        h.forget_caches(srv)
        yield client, migrated_db, srv


def _backends(dsn):
    """(pid, state) of every other client backend on this test's database."""
    return h.run(dsn, "SELECT pid, state FROM pg_stat_activity WHERE datname = current_database() "
                      "AND pid <> pg_backend_pid() AND backend_type = 'client backend'", fetch=True)


def _search(client):
    r = client.post("/v1/search", json={"query": "alpha", "user_id": "alice"}, headers=bearer(T_ALICE))
    assert r.status_code == 200, r.text
    return r.json()["results"]


def test_requests_reuse_pooled_connections(world):
    client, dsn, srv = world
    for _ in range(10):
        assert [d["doc_id"] for d in _search(client)] == ["a1"]
    stats = srv._POOL["pool"].stats
    # at least one connection per search (plus the registry and the verdicts on a cache miss): 13 measured
    assert stats["opened"] <= 4 and stats["hits"] + stats["opened"] >= 10 and stats["hits"] >= 9, stats
    rows = _backends(dsn)
    assert 1 <= len(rows) <= 4
    assert {state for _, state in rows} == {"idle"}          # never left "idle in transaction"


def test_a_backend_killed_by_the_server_is_replaced(world, monkeypatch):
    client, dsn, srv = world
    _search(client)
    monkeypatch.setattr(srv, "PG_POOL_PING_S", 1e-9)          # ping on every checkout
    h.run(dsn, "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
               "WHERE datname = current_database() AND pid <> pg_backend_pid() "
               "AND backend_type = 'client backend'")
    h.forget_caches(srv)
    assert [d["doc_id"] for d in _search(client)] == ["a1"]
    assert srv._POOL["pool"].stats["discarded"] >= 1


def test_the_switch_gives_one_connection_per_request(world, monkeypatch):
    client, dsn, srv = world
    srv._reset_pool()
    monkeypatch.setattr(srv, "PG_POOL_MAX", 0)
    _search(client)
    assert srv._POOL["pool"] is None
    assert _backends(dsn) == []                               # every connection was closed
