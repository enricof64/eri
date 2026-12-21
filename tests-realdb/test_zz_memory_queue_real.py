# SPDX-License-Identifier: MPL-2.0
"""The extraction retry queue on a real Postgres: parking, the unique key, claiming under a lease, backoff, the purge."""
from __future__ import annotations

import sys

import pytest

import rag_harness as h
from conftest import ROOT, dsn_env


@pytest.fixture
def mq(migrated_db, monkeypatch):
    for k, v in dsn_env(migrated_db).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("BRAIN_WARMUP", "0"); monkeypatch.setenv("MEMORY_EXTRACT", "ours")
    for p in (ROOT / "eri-brain-api", ROOT / "shared", ROOT / "packages"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    before = {k for k in sys.modules if k == "brain_api" or k.startswith("brain_api.")}
    from brain_api import memory_queue, store
    monkeypatch.setattr(store, "PG_POOL_MAX", 0)               # a fresh connection per call: no pooled connection outlives its database
    monkeypatch.setattr(store, "_pool", None)
    yield memory_queue, migrated_db
    # `brain_api.store` binds its database at import: leave no module behind that points at this module's database
    for k in [k for k in sys.modules if (k == "brain_api" or k.startswith("brain_api.")) and k not in before]:
        del sys.modules[k]


def _count(dsn):
    return h.run(dsn, "SELECT count(*) FROM memory_extract_queue", (), fetch=True)[0][0]


def test_park_claim_back_off_and_finish(mq):
    m, dsn = mq
    msgs = [{"role": "user", "content": "I moved to Lyon"}]
    assert m.enqueue("alice", msgs, {"tags": ["x"]}, "LLM extraction failed (TimeoutError): content not logged")
    assert m.enqueue("alice", msgs, {}, "again")                      # same messages: still one row
    assert _count(dsn) == 1
    assert m._claim() is None                                          # parked 2 minutes ahead: not due yet
    h.run(dsn, "UPDATE memory_extract_queue SET next_attempt_at = now() - interval '1 minute'", (), fetch=False)
    row = m._claim()
    assert row["user_id"] == "alice" and row["attempts"] == 1 and row["messages"] == msgs and row["metadata"] == {"tags": ["x"]}
    assert m._claim() is None                                          # leased: another drain does not take it
    m._finish(row["id"], "empty LLM extraction", row["attempts"])
    assert h.run(dsn, "SELECT last_error FROM memory_extract_queue", (), fetch=True)[0][0] == "empty LLM extraction"
    m._finish(row["id"], None, 1)
    assert _count(dsn) == 0


def test_purge_removes_old_and_exhausted_rows_only(mq):
    m, dsn = mq
    for i, (age, attempts) in enumerate([(8, 0), (1, m.MAX_ATTEMPTS), (1, 1)]):
        h.run(dsn, "INSERT INTO memory_extract_queue (user_id, messages_hash, messages, attempts, created_at, next_attempt_at) "
                   "VALUES ('alice', %s, '[]'::jsonb, %s, now() - make_interval(days => %s), now() - interval '1 minute')",
              (str(i), attempts, age), fetch=False)
    out = m.drain(max_items=0)
    assert out["purged"] == 2 and _count(dsn) == 1
