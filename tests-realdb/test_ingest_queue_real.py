# SPDX-License-Identifier: MPL-2.0
"""The ingest queue (`ingest_jobs`) on a real Postgres: enqueue / dedupe / supersede, claim with
`FOR UPDATE SKIP LOCKED`, lease expiry, backoff, dead-lettering, prune.

Every statement here is the one the service runs; the worker's contract (eri-brain-ingest)
leans on exactly these state transitions."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import rag_harness as h
from rag_harness import T_ALICE, T_SERVICE, bearer


@pytest.fixture
def q(migrated_db, monkeypatch):
    srv = h.load_server()
    h.point_at(srv, monkeypatch, migrated_db)
    h.seed_world(migrated_db)
    with TestClient(srv.app, raise_server_exceptions=False) as client:
        h.forget_caches(srv)
        yield client, migrated_db, srv


def enqueue(client, doc="d1", text="hello", user="alice", **kw):
    body = {"text": text, "source": "nextcloud", "doc_id": doc, "user_id": user,
            "content_hash": kw.pop("content_hash", "h-" + text), **kw}
    r = client.post("/v1/jobs/ingest", json=body, headers=bearer(T_SERVICE))
    assert r.status_code == 200, r.text
    return r.json()


def claim(client, lease=60):
    r = client.post("/v1/jobs/claim", json={"worker_id": "w1", "lease_seconds": lease}, headers=bearer(T_SERVICE))
    assert r.status_code == 200, r.text
    return r.json()["job"]


def complete(client, job_id, ok=True, error=""):
    return client.post(f"/v1/jobs/{job_id}/complete", json={"success": ok, "error": error},
                       headers=bearer(T_SERVICE))


def status_of(dsn, job_id):
    return h.run(dsn, "SELECT status, attempts FROM ingest_jobs WHERE id=%s", (job_id,), fetch=True)[0]


def test_enqueue_is_idempotent_for_the_same_version(q):
    client, dsn, _ = q
    a, b = enqueue(client), enqueue(client)
    assert a["job_id"] == b["job_id"] and a["status"] == "queued"
    assert h.run(dsn, "SELECT count(*) FROM ingest_jobs", fetch=True) == [(1,)]


def test_enqueue_needs_the_service_credential_and_an_owner(q):
    client, dsn, _ = q
    body = {"text": "x", "source": "nextcloud", "doc_id": "d", "user_id": "alice"}
    assert client.post("/v1/jobs/ingest", json=body, headers=bearer(T_ALICE)).status_code == 403
    assert client.post("/v1/jobs/ingest", json={**body, "user_id": ""}, headers=bearer(T_SERVICE)).status_code == 422
    assert h.run(dsn, "SELECT count(*) FROM ingest_jobs", fetch=True) == [(0,)]


def test_claim_leases_one_job_and_nobody_else_gets_it(q):
    client, dsn, _ = q
    j = enqueue(client)
    job = claim(client)
    assert job and job["id"] == j["job_id"] and job["attempts"] == 1 and job["kind"] == "rag_ingest"
    assert job["payload"]["doc_id"] == "d1"
    assert claim(client) is None, "a leased job is not handed out twice"
    assert status_of(dsn, j["job_id"]) == ("running", 1)


def test_two_workers_never_get_the_same_job_even_mid_claim(q):
    """FOR UPDATE SKIP LOCKED: while another transaction holds job 1's row, a claim takes job 2."""
    client, dsn, _ = q
    a = enqueue(client, "d1", "one")
    b = enqueue(client, "d2", "two")
    first = h.run(dsn, "SELECT id FROM ingest_jobs ORDER BY created_at LIMIT 1", fetch=True)[0][0]
    holder = h.connect(dsn)
    try:
        cur = holder.cursor()
        cur.execute("SELECT id FROM ingest_jobs WHERE id=%s FOR UPDATE", (first,))
        got = claim(client)
        assert got and got["id"] != str(first) and got["id"] in (a["job_id"], b["job_id"])
        assert claim(client) is None, "the locked row is skipped, not waited for"
    finally:
        holder.rollback()
        holder.close()


def test_priority_then_age_decides_the_order(q):
    client, *_ = q
    low = enqueue(client, "slow", "low", priority=500)
    high = enqueue(client, "fast", "high", priority=10)
    assert claim(client)["id"] == high["job_id"]
    assert claim(client)["id"] == low["job_id"]


def test_complete_success_then_second_complete_is_a_conflict(q):
    client, dsn, _ = q
    j = enqueue(client)
    job = claim(client)
    assert complete(client, job["id"]).status_code == 200
    assert status_of(dsn, j["job_id"])[0] == "succeeded"
    assert complete(client, job["id"]).status_code == 409, "only a running job can be completed"
    assert claim(client) is None


def test_failure_requeues_with_backoff_then_dead_letters(q):
    client, dsn, srv = q
    j = enqueue(client)
    job = claim(client)
    assert complete(client, job["id"], ok=False, error="boom").status_code == 200
    assert status_of(dsn, j["job_id"]) == ("queued", 1)
    wait = h.run(dsn, "SELECT run_after > now() + interval '1 minute' FROM ingest_jobs", fetch=True)
    assert wait == [(True,)], "a retry waits (exponential backoff), it is not hot-looped"
    assert claim(client) is None
    # at the attempt cap the same failure is terminal
    h.run(dsn, "UPDATE ingest_jobs SET run_after=now(), attempts=%s, status='running', lease_until=now()+interval '1 min'",
          (srv.INGEST_JOB_MAX_ATTEMPTS,))
    assert complete(client, j["job_id"], ok=False, error="again").status_code == 200
    assert status_of(dsn, j["job_id"])[0] == "failed"
    err = h.run(dsn, "SELECT last_error FROM ingest_jobs", fetch=True)
    assert err == [("again",)]


def test_expired_lease_is_reclaimed_after_backoff_and_dead_lettered_at_the_cap(q):
    client, dsn, srv = q
    j = enqueue(client)
    claim(client)
    # worker died: lease expired long ago, attempts below the cap -> claimable again, attempts keep counting
    h.run(dsn, "UPDATE ingest_jobs SET lease_until = now() - interval '7 hours'")
    again = claim(client)
    assert again and again["id"] == j["job_id"] and again["attempts"] == 2
    # a lease that expired only just is still inside the backoff window
    h.run(dsn, "UPDATE ingest_jobs SET lease_until = now() - interval '1 second'")
    assert claim(client) is None
    # at the cap, an expired lease is a poison pill: failed, never handed out again
    h.run(dsn, "UPDATE ingest_jobs SET lease_until = now() - interval '7 hours', attempts=%s",
          (srv.INGEST_JOB_MAX_ATTEMPTS,))
    assert claim(client) is None
    assert status_of(dsn, j["job_id"])[0] == "failed"
    assert "lease expired" in h.run(dsn, "SELECT last_error FROM ingest_jobs", fetch=True)[0][0]


def test_a_newer_version_supersedes_the_queued_older_one_only(q):
    client, dsn, _ = q
    v1 = enqueue(client, "doc", "version one")
    v2 = enqueue(client, "doc", "version two")
    other = enqueue(client, "other-doc", "unrelated")
    assert v1["job_id"] != v2["job_id"]
    st = dict(h.run(dsn, "SELECT id::text, status FROM ingest_jobs", fetch=True))
    assert st[v1["job_id"]] == "superseded"
    assert st[v2["job_id"]] == "queued" and st[other["job_id"]] == "queued"
    got = {claim(client)["id"], claim(client)["id"]}
    assert got == {v2["job_id"], other["job_id"]}


def test_parts_of_one_document_do_not_supersede_each_other(q):
    client, dsn, _ = q
    p1 = enqueue(client, "book", "part one", part_index=0)
    p2 = enqueue(client, "book", "part two", part_index=1)
    assert {s for (s,) in h.run(dsn, "SELECT status FROM ingest_jobs", fetch=True)} == {"queued"}
    assert p1["job_id"] != p2["job_id"]


def test_two_users_same_doc_id_are_two_jobs(q):
    client, dsn, _ = q
    a = enqueue(client, "same", "text", user="alice")
    b = enqueue(client, "same", "text", user="bob")
    assert a["job_id"] != b["job_id"]
    assert sorted(r[0] for r in h.run(dsn, "SELECT payload->>'user_id' FROM ingest_jobs", fetch=True)) == ["alice", "bob"]


def test_already_indexed_version_is_not_queued_again(q):
    client, dsn, _ = q
    h.add_doc(dsn, "alice", "d1", "indexed", extra={"content_hash": "h-same", "pipeline_version": "v1"})
    r = enqueue(client, "d1", "indexed", content_hash="h-same")
    assert r["status"] == "already_indexed" and r["job_id"] is None
    assert h.run(dsn, "SELECT count(*) FROM ingest_jobs", fetch=True) == [(0,)]


def test_failed_job_is_revived_by_the_same_version_being_enqueued_again(q):
    client, dsn, _ = q
    j = enqueue(client)
    claim(client)
    h.run(dsn, "UPDATE ingest_jobs SET status='failed', attempts=8")
    again = enqueue(client)
    assert again["job_id"] == j["job_id"] and again["status"] == "queued" and again["attempts"] == 0


def test_stats_count_by_status(q):
    client, *_ = q
    enqueue(client, "a", "1")
    enqueue(client, "b", "2")
    claim(client)
    s = client.get("/v1/jobs/stats", headers=bearer(T_SERVICE)).json()
    assert (s["queued"], s["running"], s["succeeded"], s["failed"]) == (1, 1, 0, 0)


def test_prune_drops_old_finished_jobs_but_keeps_the_last_guard(q):
    client, dsn, _ = q
    done = enqueue(client, "kept-in-rag", "x", content_hash="hx")
    orphan = enqueue(client, "gone-from-rag", "y", content_hash="hy")
    fresh = enqueue(client, "fresh", "z", content_hash="hz")
    h.add_doc(dsn, "alice", "kept-in-rag", "x", extra={"content_hash": "hx"})
    h.run(dsn, "UPDATE ingest_jobs SET status='succeeded', completed_at=now() - interval '30 days' "
               "WHERE id IN (%s,%s)", (done["job_id"], orphan["job_id"]))
    h.run(dsn, "UPDATE ingest_jobs SET status='succeeded', completed_at=now() WHERE id=%s", (fresh["job_id"],))
    r = client.post("/v1/jobs/prune?days=14", headers=bearer(T_SERVICE))
    assert r.status_code == 200 and r.json()["pruned"] == 1
    left = {r[0] for r in h.run(dsn, "SELECT id::text FROM ingest_jobs", fetch=True)}
    assert left == {orphan["job_id"], fresh["job_id"]}


@pytest.mark.xfail(reason="audit 2026-12-19 server-core H1: a succeeded job whose document went back to an "
                          "earlier version is never queued again, so the index keeps the newer text. "
                          "Remove the marker when enqueue_ingest revives it.", strict=False)
def test_revert_to_an_earlier_version_is_reindexed(q):
    client, dsn, _ = q
    a = enqueue(client, "doc", "text A", content_hash="hA")
    assert complete(client, claim(client)["id"]).status_code == 200
    b = enqueue(client, "doc", "text B", content_hash="hB")
    assert complete(client, claim(client)["id"]).status_code == 200
    # RAG now holds B only (what /v1/ingest leaves behind); the source goes back to A
    h.add_doc(dsn, "alice", "doc", "text B", extra={"content_hash": "hB"})
    again = enqueue(client, "doc", "text A", content_hash="hA")
    assert again["job_id"] == a["job_id"]
    assert claim(client) is not None, "version A must be picked up again"
