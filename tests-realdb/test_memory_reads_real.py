# SPDX-License-Identifier: MPL-2.0
"""eri-brain-api's memory reads without mem0 (brain_api/memory_sql.py) on a real Postgres.

The unit tests pin the formatting and the ranking against mem0's own answers (the golden file);
here the three statements run for real on `mem0_memories` (migration 0001's table): the vector
passed as a list cast to ::vector, the keyword leg on `text_lemmatized`, the user filter."""
from __future__ import annotations

import json
import uuid

import pytest

import rag_harness as h
from conftest import ROOT, dsn_env

DIM = 1024


def _vec(hot):
    v = [0.01] * DIM
    v[hot] = 1.0
    return v


@pytest.fixture
def ms(migrated_db, monkeypatch):
    for k, v in dsn_env(migrated_db).items():
        monkeypatch.setenv(k, v)
    # the module alone, not server.py: importing eri-brain-api's app would replace the actor
    # resolver the eri-rag-api suites of this process rely on
    import sys
    monkeypatch.setenv("BRAIN_WARMUP", "0")
    for p in (ROOT / "eri-brain-api", ROOT / "shared", ROOT / "packages"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    from brain_api import memory_sql
    monkeypatch.setattr(memory_sql, "_POOL", {"pool": None})
    rows = {}
    for key, user, text, hot, extra in (
            ("lyon", "alice", "Alice lives in Lyon", 0, {"tags": ["home"]}),
            ("tea", "alice", "Alice likes green tea", 1, {}),
            ("old", "alice", "An expired fact about Lyon", 0, {"expiration_date": "2001-01-01"}),
            ("bob", "bob", "Bob lives in Lyon too", 0, {})):
        mid = str(uuid.uuid4())
        rows[key] = mid
        payload = {"data": text, "hash": "h", "user_id": user, "created_at": "2026-11-01T10:00:00",
                   "text_lemmatized": text.lower(), **extra}
        h.run(migrated_db, "INSERT INTO mem0_memories(id, vector, payload) VALUES (%s, %s::vector, %s::jsonb)",
              (mid, "[" + ",".join(map(str, _vec(hot))) + "]", json.dumps(payload)))
    monkeypatch.setattr(memory_sql, "embed", lambda text: _vec(0))
    yield memory_sql, rows


def test_search_on_the_real_table(ms):
    m, rows = ms
    out = m.search("lyon", filters={"user_id": "alice"})["results"]
    assert [r["id"] for r in out] == [rows["lyon"], rows["tea"]]          # bob's row and the expired one are out
    top = out[0]
    assert top["memory"] == "Alice lives in Lyon" and top["metadata"] == {"tags": ["home"]}
    assert 0.5 < top["score"] <= 1.0 and out[1]["score"] < top["score"]
    assert top["user_id"] == "alice" and "text_lemmatized" not in json.dumps(out)


def test_get_and_get_all_on_the_real_table(ms):
    m, rows = ms
    got = m.get(rows["tea"])
    assert got["id"] == rows["tea"] and got["score"] is None and got["memory"] == "Alice likes green tea"
    assert m.get(str(uuid.uuid4())) is None
    listed = m.get_all(filters={"user_id": "alice"})["results"]
    assert {r["id"] for r in listed} == {rows["lyon"], rows["tea"]} and all("score" not in r for r in listed)
    assert len(m.get_all(filters={"user_id": "alice"}, show_expired=True)["results"]) == 3


def test_the_pool_reuses_one_connection(ms):
    m, _rows = ms
    for _ in range(5):
        m.get_all(filters={"user_id": "alice"})
    assert len(m._POOL["pool"].idle) == 1
