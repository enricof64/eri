# SPDX-License-Identifier: MPL-2.0
"""Phase 0.4: the memory reads without mem0 (brain_api/memory_sql.py) and the lazy mem0.

* the formatting and the ranking replay shared/memory-golden/mem0-2.2.1.jsonl, which mem0's own
  methods produced on the same synthetic rows;
* the three SQL statements are mem0's (same columns, same LIMITs, no ORDER BY in the listing);
* store.memory sends the reads to SQL and everything else to mem0, loaded on first use;
* in a fresh process WITHOUT mem0, eri-brain-api imports and reads, and only a write needs mem0.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from datetime import date
from pathlib import Path

import pytest

from conftest import API, ROOT

from brain_api import memory_sql as ms
from brain_api import store

GOLDEN = ROOT / "shared" / "memory-golden" / "mem0-2.2.1.jsonl"
CASES = [json.loads(x) for x in GOLDEN.read_text(encoding="utf-8").split("\n") if x]
ROWS = next(c for c in CASES if c["fn"] == "rows")["rows"]
TODAY = date(2026, 12, 19)


def _norm(x):
    return json.loads(json.dumps(x, sort_keys=True))


@pytest.mark.parametrize("case", [c for c in CASES if c["fn"] == "search" and "out" in c], ids=lambda c: c["name"])
def test_search_ranking_is_mem0s(case):
    kw = case["kwargs"]
    sem = [(i, s, ROWS[i]) for i, s in case["semantic"]][:max(kw.get("top_k", 20) * 4, 60)]
    key = None if case["keyword"] is None else [(i, s, ROWS[i]) for i, s in case["keyword"]]
    got = ms.rank(case["query"].strip(), sem, key, top_k=kw.get("top_k", 20),
                  threshold=kw.get("threshold", 0.1), today=TODAY)
    assert _norm({"results": got}) == case["out"]


@pytest.mark.parametrize("case", [c for c in CASES if c["fn"] == "get_all"], ids=lambda c: c["name"])
def test_get_all_is_mem0s(case, monkeypatch):
    seen = []

    def query(sql, params):
        seen.append((sql, params))
        return [(i, ROWS[i]) for i in case["listing"]][:params[-1]]
    monkeypatch.setattr(ms, "_query", query)
    assert _norm(ms.get_all(filters={"user_id": "alice"}, **case["kwargs"])) == case["out"]
    k = case["kwargs"].get("top_k", 20)
    assert seen[0][1][-1] == (k if case["kwargs"].get("show_expired") else max(k * 4, 60))
    assert "ORDER BY" not in seen[0][0]                 # mem0 lists in heap order


@pytest.mark.parametrize("case", [c for c in CASES if c["fn"] == "get"], ids=lambda c: c["id"])
def test_get_is_mem0s(case, monkeypatch):
    monkeypatch.setattr(ms, "_query", lambda sql, p: [(p[0], ROWS[p[0]])] if p[0] in ROWS else [])
    assert _norm(ms.get(case["id"])) == case["out"]


@pytest.mark.parametrize("name,call", [
    ("no_entity", lambda: ms.search("q", filters={"category": "x"})),
    ("blank_query", lambda: ms.search("   ", filters={"user_id": "alice"})),
    ("top_level_user_id", lambda: ms.search("q", user_id="alice")),
    ("user_id_with_space", lambda: ms.get_all(filters={"user_id": "al ice"})),
])
def test_invalid_reads_fail_like_mem0(name, call, monkeypatch):
    want = next(c for c in CASES if c["fn"] == "error" and c["name"] == name)["error"]
    monkeypatch.setattr(ms, "embed", lambda t: [0.0] * 4)
    monkeypatch.setattr(ms, "_query", lambda sql, p: [])
    with pytest.raises(Exception) as e:
        call()
    assert type(e.value).__name__ == want


def test_search_runs_mem0s_two_statements(monkeypatch):
    seen = []

    def query(sql, params):
        seen.append((" ".join(sql.split()), params))
        if "vector <=>" in sql:
            return [("m1", 0.18, ROWS["m1"]), ("m2", 0.45, ROWS["m2"])]
        return [("m1", 0.6, ROWS["m1"])]
    monkeypatch.setattr(ms, "_query", query)
    monkeypatch.setattr(ms, "embed", lambda t: [0.5] * 4)
    out = ms.search(" lyon ", filters={"user_id": " alice "}, limit=3)     # limit: ignored, as mem0 ignores it
    (sem_sql, sem_p), (kw_sql, kw_p) = seen
    assert sem_sql == ("SELECT id, vector <=> %s::vector AS distance, payload FROM mem0_memories "
                       "WHERE payload->>%s = %s ORDER BY distance LIMIT %s")
    assert sem_p == ([0.5] * 4, "user_id", "alice", 80)        # max(top_k * 4, 60) with mem0's top_k 20
    assert "ts_rank_cd(to_tsvector('simple', payload->>'text_lemmatized'), plainto_tsquery('simple', %s))" in kw_sql
    assert kw_p == ("lyon", "lyon", "user_id", "alice", 80)
    assert [r["id"] for r in out["results"]] == ["m1", "m2"]


def test_a_failed_keyword_leg_is_no_keyword_leg(monkeypatch):
    def query(sql, params):
        if "vector <=>" in sql:
            return [("m1", 0.18, ROWS["m1"])]
        raise RuntimeError("text search configuration missing")
    monkeypatch.setattr(ms, "_query", query)
    monkeypatch.setattr(ms, "embed", lambda t: [0.5] * 4)
    assert ms.search("lyon", filters={"user_id": "alice"})["results"][0]["score"] == pytest.approx(0.82)


# ── store.memory ────────────────────────────────────────────────────────────────────────────

def test_reads_go_to_sql_and_writes_load_mem0(monkeypatch):
    lazy = store._LazyMemory()
    built = []
    fake = type("M", (), {"add": lambda self, *a, **k: "added", "get": lambda self, *a, **k: "from mem0"})()
    monkeypatch.setattr(store, "_build_mem0", lambda: built.append(1) or fake)
    monkeypatch.setenv("MEMORY_READS", "sql")
    monkeypatch.setattr(ms, "get", lambda mid: {"id": mid, "via": "sql"})
    assert lazy.get("x") == {"id": "x", "via": "sql"} and not lazy.loaded() and built == []
    assert lazy.add([{"role": "user", "content": "hi"}]) == "added" and lazy.loaded() and built == [1]
    monkeypatch.setenv("MEMORY_READS", "mem0")
    assert lazy.get("x") == "from mem0" and built == [1]


def test_a_filter_only_mem0_knows_falls_back_to_mem0(monkeypatch):
    lazy = store._LazyMemory()
    fake = type("M", (), {"search": lambda self, *a, **k: {"results": ["mem0"]}})()
    monkeypatch.setattr(store, "_build_mem0", lambda: fake)
    monkeypatch.setenv("MEMORY_READS", "sql")
    monkeypatch.setattr(ms, "embed", lambda t: [0.0] * 4)
    assert lazy.search("q", filters={"user_id": "alice", "tags": {"in": ["x"]}}) == {"results": ["mem0"]}


def test_an_empty_switch_means_sql(monkeypatch):
    monkeypatch.setenv("MEMORY_READS", "")
    assert ms.enabled()
    monkeypatch.setenv("MEMORY_READS", "mem0")
    assert not ms.enabled()


def test_without_mem0_the_service_imports_and_reads_and_only_a_write_needs_it(tmp_path):
    """Fresh process, `import mem0` impossible: before 0.4, `import server` failed right here."""
    script = textwrap.dedent(f"""
        import os, sys, types
        os.environ.update({{"BRAIN_WARMUP": "0", "INSIGHTS_ENABLED": "0", "GOOGLE_SYNC": "0",
                           "DAV_DISCOVERY": "off", "OUTBOUND_GUARD_MODE": "off", "MEMORY_READS": "sql",
                           "BRAIN_DEFAULT_USER": "alice"}})
        os.environ.pop("PYTEST_CURRENT_TEST", None)
        sys.modules["mem0"] = None                       # any `import mem0` raises ImportError
        pg = types.ModuleType("psycopg2"); ex = types.ModuleType("psycopg2.extras")
        pg.connect = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no database here"))
        ex.RealDictCursor = object; ex.Json = lambda x: x; pg.extras = ex; pg.Error = Exception
        sys.modules.update({{"psycopg2": pg, "psycopg2.extras": ex}})
        for p in ({str(API)!r}, {str(ROOT / "shared")!r}, {str(ROOT / "packages")!r}):
            sys.path.insert(0, p)
        import importlib.util
        spec = importlib.util.spec_from_file_location("srv", {str(API / "server.py")!r})
        srv = importlib.util.module_from_spec(spec); sys.modules["srv"] = srv; spec.loader.exec_module(srv)
        from brain_api import store, memory_sql
        assert not store.memory.loaded()
        memory_sql._query = lambda sql, p: [("m1", {{"data": "x", "user_id": "alice"}})]
        assert store.memory.get("m1")["memory"] == "x"
        assert store.memory.get_all(filters={{"user_id": "alice"}})["results"][0]["id"] == "m1"
        assert not store.memory.loaded()
        try:
            store.memory.add([{{"role": "user", "content": "x"}}], user_id="alice")
        except ImportError:
            print("WRITE-NEEDS-MEM0")
        print("MEM0-IMPORTED" if isinstance(sys.modules.get("mem0"), types.ModuleType) else "MEM0-ABSENT")
    """)
    r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert r.returncode == 0, r.stderr[-3000:]
    assert "WRITE-NEEDS-MEM0" in r.stdout and "MEM0-ABSENT" in r.stdout
