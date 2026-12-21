# SPDX-License-Identifier: MPL-2.0
"""The mem0 replacement, step A: writes without mem0 behind MEMORY_WRITES=sql (default: mem0).

The payloads are replayed against shared/memory-golden/mem0-2.2.1.jsonl (`write_add` and
`write_update`: what mem0's own add(infer=False) and update stored, clock frozen at
2026-12-19T12:00:00Z). docs/dev/mem0-replacement.md is the plan."""
from __future__ import annotations

import json

import pytest

from conftest import ROOT

from brain_api import memory_sql as ms
from brain_api import store

GOLDEN = ROOT / "shared" / "memory-golden" / "mem0-2.2.1.jsonl"
CASES = [json.loads(x) for x in GOLDEN.read_text(encoding="utf-8").split("\n") if x]
NOW = "2026-12-19T12:00:00+00:00"


@pytest.fixture
def db(monkeypatch):
    rows, executed = {}, []

    def execute(sql, params):
        executed.append((" ".join(sql.split()), params))
        if sql.startswith("INSERT"):
            rows[params[0]] = json.loads(params[2])
            return 1
        if sql.startswith("UPDATE"):
            rows[params[-1]] = json.loads(params[-2])
            return 1
        if sql.startswith("DELETE") and "WHERE id" in sql:
            return 1 if rows.pop(params[0], None) is not None else 0
        return len(rows)

    monkeypatch.setattr(ms, "_execute", execute)
    monkeypatch.setattr(ms, "_query", lambda sql, p: [(p[0], rows[p[0]])] if p[0] in rows else [])
    monkeypatch.setattr(ms, "_now", lambda: NOW)
    monkeypatch.setattr(ms, "embed", lambda text: [0.25] * 4)
    return rows, executed


@pytest.mark.parametrize("case", [c for c in CASES if c["fn"] == "write_add"], ids=lambda c: c["name"])
def test_add_stores_mem0s_payload(case, db):
    rows, executed = db
    ids = dict(case["ids"])
    exp = ids.pop("expiration_date", None)
    out = ms.add(case["messages"], metadata=case["metadata"], infer=False, expiration_date=exp, **ids)
    assert {"results": [dict(r, id="<id>") for r in out["results"]]} == case["out"]
    assert list(rows.values()) == case["payloads"]
    assert all(s.startswith("INSERT INTO mem0_memories (id, vector, payload) VALUES (%s, %s::vector, %s)")
               for s, _p in executed)


@pytest.mark.parametrize("case", [c for c in CASES if c["fn"] == "write_update"], ids=lambda c: c["name"])
def test_update_stores_mem0s_payload(case, db):
    rows, executed = db
    rows["u1"] = json.loads(json.dumps(case["old"]))
    assert ms.update("u1", **case["kwargs"]) == case["out"]
    assert rows["u1"] == case["payload"]
    text_given = "text" in case["kwargs"] or "data" in case["kwargs"]
    (sql, _p), = executed
    # a new text is re-embedded in the same statement; mem0 also re-embedded an unchanged text (same vector)
    assert ("vector = %s::vector" in sql) == text_given


def test_update_and_delete_of_a_missing_memory_fail_like_mem0(db):
    with pytest.raises(ValueError, match="not found"):
        ms.update("nope", text="x")
    with pytest.raises(ValueError, match="not found"):
        ms.delete("nope")
    with pytest.raises(ValueError, match="At least one"):
        ms.update("nope")


def test_delete_all_needs_a_scope(db):
    rows, executed = db
    with pytest.raises(ValueError):
        ms.delete_all()
    assert ms.delete_all(user_id="alice") == {"message": "Memories deleted successfully!"}
    assert executed[-1] == ("DELETE FROM mem0_memories WHERE payload->>%s = %s", ["user_id", "alice"])


def test_infer_true_and_rich_messages_stay_on_mem0(db):
    with pytest.raises(ms.NeedsMem0):
        ms.add([{"role": "user", "content": "x"}], user_id="alice", infer=True)
    with pytest.raises(ms.NeedsMem0):
        ms.add([{"role": "user", "content": [{"type": "text", "text": "x"}]}], user_id="alice", infer=False)


def test_the_switch_routes_writes(monkeypatch, db):
    lazy = store._LazyMemory()
    calls = []
    fake = type("M", (), {"add": lambda self, *a, **k: calls.append("mem0.add") or {"results": []},
                          "delete": lambda self, *a, **k: calls.append("mem0.delete")})()
    monkeypatch.setattr(store, "_build_mem0", lambda: fake)
    monkeypatch.setenv("MEMORY_WRITES", "mem0")
    lazy.add([{"role": "user", "content": "x"}], user_id="alice", infer=False)
    assert calls == ["mem0.add"]                                    # the rollback switch
    monkeypatch.setenv("MEMORY_WRITES", "sql")
    out = lazy.add([{"role": "user", "content": "x"}], user_id="alice", infer=False)
    assert out["results"][0]["event"] == "ADD" and calls == ["mem0.add"]
    monkeypatch.setenv("MEMORY_EXTRACT", "mem0")
    lazy.add([{"role": "user", "content": "x"}], user_id="alice", infer=True)   # extraction with MEMORY_EXTRACT=mem0: still mem0
    assert calls == ["mem0.add", "mem0.add"]


def test_the_default_is_sql_and_mem0_is_the_rollback(monkeypatch):
    monkeypatch.setenv("MEMORY_WRITES", "")
    assert ms.writes_enabled()                      # step C: unset or empty = sql
    monkeypatch.delenv("MEMORY_WRITES", raising=False)
    assert ms.writes_enabled()
    monkeypatch.setenv("MEMORY_WRITES", "mem0")
    assert not ms.writes_enabled()


def test_with_sql_writes_a_verbatim_add_never_builds_mem0(monkeypatch, db):
    lazy = store._LazyMemory()
    monkeypatch.setattr(store, "_build_mem0", lambda: (_ for _ in ()).throw(ImportError("no mem0 here")))
    monkeypatch.setenv("MEMORY_WRITES", "sql")
    lazy.add([{"role": "user", "content": "x"}], user_id="alice", infer=False)
    rows, _ = db
    mid = next(iter(rows))
    lazy.update(mid, text="y")
    lazy.delete(mid)
    lazy.delete_all(user_id="alice")
    assert not lazy.loaded()
    with pytest.raises(ImportError):
        lazy.add([{"role": "user", "content": "x"}], user_id="alice", infer=True)     # extraction: mem0 until step B


def test_the_delete_route_with_sql_writes_never_builds_mem0(monkeypatch, db, tmp_path):
    """Route level: DELETE /v1/memories/{id} also purges mem0's change log. That purge used to reach it through
    `memory.db`, which builds mem0; now an unloaded mem0's log is opened as the file it is (or skipped)."""
    from conftest import T_SERVICE, patch_server
    from fastapi.testclient import TestClient
    import conftest
    lazy = store._LazyMemory()
    monkeypatch.setattr(store, "_build_mem0", lambda: (_ for _ in ()).throw(AssertionError("mem0 was built")))
    patch_server(monkeypatch, "memory", lazy)
    monkeypatch.setenv("MEMORY_READS", "sql")
    monkeypatch.setenv("MEMORY_WRITES", "sql")
    monkeypatch.setenv("MEM0_DIR", str(tmp_path))        # no log file: the purge reports "not reachable"
    rows, _ = db
    rows["11111111-1111-1111-1111-111111111111"] = {"data": "x", "user_id": "alice", "hash": "h"}
    client = TestClient(conftest.srv.app, raise_server_exceptions=False)
    r = client.delete("/v1/memories/11111111-1111-1111-1111-111111111111",
                      headers={"Authorization": f"Bearer {T_SERVICE}"})
    assert r.status_code == 200, r.text[:300]
    assert "11111111-1111-1111-1111-111111111111" not in rows and not lazy.loaded()
    # the route's own trail (a verbatim journal add) went through SQL too
    assert [p.get("type") for p in rows.values()] == ["journal"]


def test_an_unloaded_mem0_log_is_purged_as_a_file(monkeypatch, tmp_path):
    import sqlite3
    from brain_api import memories
    monkeypatch.setenv("MEM0_DIR", str(tmp_path))
    c = sqlite3.connect(tmp_path / "history.db")
    c.execute("CREATE TABLE history (id TEXT, memory_id TEXT)")
    c.executemany("INSERT INTO history VALUES (?, ?)", [("1", "m1"), ("2", "m1"), ("3", "m2")])
    c.commit(); c.close()
    lazy = store._LazyMemory()
    monkeypatch.setattr(memories, "memory", lazy)
    assert memories._purge_mem0_history(["m1"]) == 2 and not lazy.loaded()
    assert sqlite3.connect(tmp_path / "history.db").execute("SELECT count(*) FROM history").fetchone() == (1,)
    monkeypatch.setenv("MEM0_DIR", str(tmp_path / "none"))
    assert memories._mem0_history_handle() is None          # nothing to reach: said, never skipped silently
