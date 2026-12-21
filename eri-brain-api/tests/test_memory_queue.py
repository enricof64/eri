# SPDX-License-Identifier: MPL-2.0
"""The retry queue of our own extraction: parking, draining, the caps. The database is a recording double; the real SQL
runs in tests-realdb/test_memory_queue_real.py."""
from __future__ import annotations

import pytest

from conftest import srv  # noqa: F401  (wires the brain_api package)
from brain_api import memory_queue as mq, store


class Cur:
    def __init__(self, log, rows):
        self.log, self.rows, self.rowcount = log, rows, 1

    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql, params=()): self.log.append((" ".join(sql.split()), params))
    def fetchone(self): return self.rows.pop(0) if self.rows else None


class Conn:
    def __init__(self, log, rows): self.log, self.rows = log, rows
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def cursor(self): return Cur(self.log, self.rows)
    def close(self): pass


@pytest.fixture
def db(monkeypatch):
    log, rows = [], []
    monkeypatch.setattr(mq, "get_pg_conn", lambda *a, **k: Conn(log, rows))
    monkeypatch.setenv("MEMORY_EXTRACT", "ours")
    return log, rows


def test_nothing_is_parked_unless_ours_is_on(db, monkeypatch):
    log, _ = db
    monkeypatch.setenv("MEMORY_EXTRACT", "mem0")
    assert mq.enqueue("alice", [{"role": "user", "content": "x"}], {}, "LLM extraction failed (TimeoutError): content not logged") is False
    assert not log
    monkeypatch.setenv("MEMORY_EXTRACT", "ours"); monkeypatch.setenv("MEMORY_EXTRACT_QUEUE", "off")
    assert mq.enqueue("alice", [{"role": "user", "content": "x"}], {}, "e") is False


def test_a_failed_request_is_parked_once_and_capped_per_person(db):
    log, rows = db
    rows.append((0,))
    msgs = [{"role": "user", "content": "I moved"}]
    assert mq.enqueue("alice", msgs, {"tags": ["a"]}, "LLM extraction failed (TimeoutError): content not logged") is True
    ins = [c for c in log if c[0].startswith("INSERT INTO memory_extract_queue")][0]
    assert "ON CONFLICT (user_id, messages_hash) DO NOTHING" in ins[0] and ins[1][0] == "alice"
    assert ins[1][4] == "LLM extraction failed (TimeoutError): content not logged"        # a type, never a text
    rows.append((mq.MAX_PER_USER,))
    assert mq.enqueue("alice", msgs, {}, "e") is False


def test_the_same_messages_hash_the_same(db):
    assert mq._hash([{"role": "user", "content": "a"}]) == mq._hash([{"content": "a", "role": "user"}])


def test_drain_retries_deletes_on_success_and_backs_off_on_failure(db, monkeypatch):
    log, rows = db
    parked = [{"id": 1, "user_id": "alice", "messages": [{"role": "user", "content": "a"}], "metadata": {}, "attempts": 1},
              {"id": 2, "user_id": "bob", "messages": [{"role": "user", "content": "b"}], "metadata": {}, "attempts": 2}]
    monkeypatch.setattr(mq, "_claim", lambda: parked.pop(0) if parked else None)
    outcomes = {1: None, 2: "LLM extraction failed (TimeoutError): content not logged"}
    monkeypatch.setattr(mq, "_run_one", lambda row: outcomes[row["id"]])
    done = []
    monkeypatch.setattr(mq, "_finish", lambda i, e, a: done.append((i, e, a)))
    assert mq.drain() == {"purged": 1, "done": 1, "failed": 1}
    assert done == [(1, None, 1), (2, "LLM extraction failed (TimeoutError): content not logged", 2)]
    assert any("DELETE FROM memory_extract_queue" in c[0] and c[1] == (mq.TTL_DAYS, mq.MAX_ATTEMPTS) for c in log)


def test_run_one_goes_through_the_route_stand_in_and_reports_the_error(monkeypatch):
    calls = []
    row = {"messages": [{"role": "user", "content": "a"}], "user_id": "alice", "metadata": {"fact_key": "Address"}}

    def add(msgs, **k):
        calls.append(k)
        store._extract_state.error = "empty LLM extraction"
        return {"results": []}
    monkeypatch.setattr(store.memory, "add", add)
    assert mq._run_one(row) == "empty LLM extraction" and calls[0]["infer"] is True
    seen = []
    import brain_api.memories as M
    monkeypatch.setattr(M, "_supersede_by_fact_key", lambda u, k, *a, **kw: seen.append((u, k)) or [])
    monkeypatch.setattr(store.memory, "add", lambda msgs, **k: store._extract_reset() or {"results": [{"id": "n", "event": "ADD"}]})
    assert mq._run_one(row) is None and seen == [("alice", "address")]


def test_a_retry_keeps_the_original_time_as_the_observation_date(monkeypatch):
    from datetime import datetime, timezone
    seen = []
    monkeypatch.setattr(store.memory, "add", lambda msgs, **k: seen.append(k["metadata"]) or store._extract_reset() or {"results": [{"id": "n"}]})
    row = {"messages": [{"role": "user", "content": "yesterday I moved"}], "user_id": "alice", "metadata": {"tags": ["a"]},
           "created_at": datetime(2026, 12, 10, 9, 30, tzinfo=timezone.utc)}
    assert mq._run_one(row) is None
    assert seen[0]["created_at"].startswith("2026-12-10") and seen[0]["tags"] == ["a"] and "created_at" not in row["metadata"]


def test_the_route_is_service_only_and_skips_while_off(monkeypatch):
    monkeypatch.setenv("MEMORY_EXTRACT", "mem0")
    assert mq.drain_route(max_items=5, act=None) == {"skipped": "MEMORY_EXTRACT is not ours"}
