# SPDX-License-Identifier: MPL-2.0
"""The mem0 replacement, step A (MEMORY_WRITES=sql) on a real Postgres: add(infer=False), update,
delete and delete_all on `mem0_memories`, read back by the SQL reads."""
from __future__ import annotations

import sys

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
    monkeypatch.setenv("BRAIN_WARMUP", "0")
    for p in (ROOT / "eri-brain-api", ROOT / "shared", ROOT / "packages"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    from brain_api import memory_sql
    monkeypatch.setattr(memory_sql, "_POOL", {"pool": None})
    monkeypatch.setattr(memory_sql, "embed", lambda text: _vec(len(text) % 7))
    yield memory_sql, migrated_db


def _vector_hot(dsn, mid):
    v = h.run(dsn, "SELECT vector::text FROM mem0_memories WHERE id = %s", (mid,), fetch=True)[0][0]
    xs = [float(x) for x in v.strip("[]").split(",")]
    return xs.index(max(xs))


def test_add_update_delete_round_trip(ms):
    m, dsn = ms
    out = m.add([{"role": "user", "content": "abc"}], user_id="alice", metadata={"tags": ["t"]}, infer=False)
    mid = out["results"][0]["id"]
    got = m.get(mid)
    assert got["memory"] == "abc" and got["user_id"] == "alice" and got["metadata"]["tags"] == ["t"]
    assert got["role"] == "user" and _vector_hot(dsn, mid) == 3
    m.update(mid, text="abcdef", metadata={"trust": "untrusted", "user_id": "bob"})
    got = m.get(mid)
    assert got["memory"] == "abcdef" and got["user_id"] == "alice" and got["metadata"]["trust"] == "untrusted"
    assert _vector_hot(dsn, mid) == 6                         # the new text's vector, in the same statement
    assert m.search("abcdef", filters={"user_id": "alice"})["results"][0]["id"] == mid
    m.delete(mid)
    assert m.get(mid) is None
    with pytest.raises(ValueError):
        m.delete(mid)


def test_delete_all_is_scoped(ms):
    m, _dsn = ms
    for user in ("alice", "alice", "bob"):
        m.add([{"role": "user", "content": f"fact of {user}"}], user_id=user, infer=False)
    m.delete_all(user_id="alice")
    assert m.get_all(filters={"user_id": "alice"})["results"] == []
    assert len(m.get_all(filters={"user_id": "bob"})["results"]) == 1
