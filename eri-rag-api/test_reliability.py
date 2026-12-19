# SPDX-License-Identifier: MPL-2.0
"""Reliability audit 2026-12-04: the ingest queue honours its attempts cap on an expired lease
(R6), the embedder never fans out one-by-one for 240 s each when it is DOWN (R13), and the
Postgres clients carry a connect/statement timeout (R12). Offline: the doubles of test_search."""
from __future__ import annotations

import pytest

import test_search as ts

srv, REQUESTS, FakeConn = ts.srv, ts.REQUESTS, ts.FakeConn


def test_claim_dead_letters_exhausted_leases_and_backs_off(monkeypatch):
    conn = FakeConn()
    monkeypatch.setattr(srv, "get_conn", lambda: conn)
    r = srv.claim_ingest_job(srv.JobClaimRequest(worker_id="w1", lease_seconds=60), act=None)
    assert r == {"job": None}
    (dead_sql, dead_p), (claim_sql, claim_p) = conn.executed
    # 1. an expired lease whose attempts are used up becomes `failed`, it is never claimed again
    assert "SET status='failed'" in dead_sql and "attempts >= %s" in dead_sql and dead_p == (8,)
    # 2. only an expired lease with attempts LEFT is re-claimed, after an exponential backoff
    assert "status='running' AND attempts < %s" in claim_sql
    assert "lease_until + (LEAST(360, 2 ^ LEAST(attempts, 8))" in claim_sql
    assert claim_p == (8, "60")


def test_complete_failure_uses_the_same_cap(monkeypatch):
    class C(FakeConn):
        def cursor(self, cursor_factory=None):
            cur = super().cursor()
            cur.rowcount = 1
            return cur
    conn = C()
    monkeypatch.setattr(srv, "get_conn", lambda: conn)
    srv.complete_ingest_job("j1", srv.JobCompleteRequest(success=False, error="boom"), act=None)
    sql, p = conn.executed[0]
    assert "attempts >= %s THEN 'failed'" in sql and p == (8, "boom", "j1")


def test_embed_batch_does_not_fan_out_when_the_embedder_is_down(monkeypatch):
    import requests as rq
    REQUESTS.calls.clear()

    class ConnErr(Exception):
        pass
    monkeypatch.setattr(rq, "ConnectionError", ConnErr, raising=False)
    monkeypatch.setattr(rq, "Timeout", type("Timeout", (Exception,), {}), raising=False)

    def down(url, **kw):
        raise ConnErr("refused")
    REQUESTS.handler = down
    with pytest.raises(ConnErr):
        srv.embed_batch([f"text {i}" for i in range(64)])
    assert len(REQUESTS.calls) == 1          # the batch only: NOT 64 x 240 s


def test_embed_batch_sequential_fallback_is_bounded_by_a_total_deadline(monkeypatch):
    import requests as rq
    REQUESTS.calls.clear()
    monkeypatch.setattr(rq, "ConnectionError", type("CE", (Exception,), {}), raising=False)
    monkeypatch.setattr(rq, "Timeout", type("TO", (Exception,), {}), raising=False)
    monkeypatch.setattr(srv, "EMBED_TOTAL_DEADLINE_S", 100.0)
    clock = {"t": 0.0}
    monkeypatch.setattr(srv.time, "monotonic", lambda: clock["t"])

    class Resp:
        def __init__(self, ok):
            self.ok = ok

        def raise_for_status(self):
            if not self.ok:
                raise ValueError("400 content")

        def json(self):
            return {"data": [{"index": 0, "embedding": [0.0] * 1024}]}

    n = {"i": 0}

    def handler(url, **kw):
        n["i"] += 1
        clock["t"] += 40.0
        return Resp(n["i"] > 1)              # batch call fails on content, then each text costs 40 s
    REQUESTS.handler = handler
    with pytest.raises(RuntimeError, match="deadline"):
        srv.embed_batch([f"t{i}" for i in range(50)])
    assert len(REQUESTS.calls) <= 4          # 1 batch + a few singles until 100 s are gone


def test_pg_clients_get_connect_and_statement_timeouts(monkeypatch):
    seen = {}
    monkeypatch.setattr(srv.psycopg2, "connect", lambda **k: seen.update(k) or FakeConn())
    srv.get_conn()
    assert seen["connect_timeout"] == 5
    assert "statement_timeout=" in seen["options"]


def test_enqueue_requeues_a_stale_succeeded_or_superseded_job_on_revert(monkeypatch):
    """A -> B -> A: the job of version A is `succeeded`/`superseded` but its chunks are gone (no RAG row),
    so the same-key insert must put it back in the queue instead of leaving it as it is."""
    conn = FakeConn()
    monkeypatch.setattr(srv, "get_conn", lambda: conn)
    monkeypatch.setattr(srv, "_explicit_user", lambda u: u)
    monkeypatch.setattr(srv, "norm_user", lambda u, **k: u)
    req = srv.IngestRequest(text="a", source="t", doc_id="d", user_id="enrico", content_hash="h")
    with pytest.raises(TypeError):      # the double returns no RETURNING row; the SQL is what we assert
        srv.enqueue_ingest(req, act=None)
    sql = " ".join(q for q, _ in conn.executed if "INSERT INTO ingest_jobs" in q)
    assert sql, conn.executed
    assert "IN ('failed','succeeded','superseded') THEN 'queued'" in sql
    assert "THEN 0 ELSE ingest_jobs.attempts" in sql
