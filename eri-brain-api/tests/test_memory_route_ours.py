# SPDX-License-Identifier: MPL-2.0
"""POST /v1/memories (infer=true) through the DEFAULTS of step C: our extractor and the SQL writes. The conftest pins the
suite to mem0's double, so these tests switch the two env values and replace `memory_sql` by an in-memory store and the
model by a stub. Synthetic data only."""
from __future__ import annotations

import json

import pytest

from conftest import CALLERS, srv  # noqa: F401
from brain_api import memory_extract as mx, memory_queue as mq, memory_sql, store

H = CALLERS["oidc-alice"]


class Rows:
    def __init__(self):
        self.rows = {}

    def put(self, text, user="alice", **meta):
        mid = f"mem-{len(self.rows) + 1:04d}"
        self.rows[mid] = {"memory": text, "user_id": user, "metadata": dict(meta)}
        return mid

    # memory_sql's surface (what the extractor, memory_supersede and the journal write use)
    def search(self, q, *, top_k=20, filters=None, **_k):
        return {"results": [{"id": i, "memory": r["memory"], "metadata": r["metadata"]} for i, r in self.rows.items()
                            if r["user_id"] == (filters or {}).get("user_id")][:top_k]}

    def get(self, mid):
        r = self.rows.get(mid)
        return {"id": mid, "memory": r["memory"], "created_at": "2026-12-01", "metadata": r["metadata"] or None} if r else None

    def add(self, messages, *, user_id=None, metadata=None, infer=False, **_k):
        mid = self.put(messages[0]["content"], user_id, **(metadata or {}))
        return {"results": [{"id": mid, "memory": messages[0]["content"], "event": "ADD"}]}

    def update(self, mid, text=None, metadata=None, **_k):
        r = self.rows[mid]
        r["memory"] = text if text is not None else r["memory"]
        r["metadata"].update(metadata or {})
        return {}


@pytest.fixture
def ours(monkeypatch, client):
    rows = Rows()
    monkeypatch.setenv("MEMORY_WRITES", "sql"); monkeypatch.setenv("MEMORY_EXTRACT", "ours")
    for name in ("search", "get", "add", "update"):
        monkeypatch.setattr(memory_sql, name, getattr(rows, name))
    monkeypatch.setattr(store, "_build_mem0", lambda: (_ for _ in ()).throw(AssertionError("mem0 was built")))
    parked = []
    monkeypatch.setattr(mq, "enqueue", lambda *a, **k: parked.append(a) or True)
    return rows, parked


def _post(client, text, **extra):
    return client.post("/v1/memories/", headers=H, json={"messages": [{"role": "user", "content": text}], "user_id": "alice", **extra})


def test_a_contradiction_keeps_the_old_row_and_the_trail_carries_no_text(client, ours, monkeypatch):
    rows, _ = ours
    old = rows.put("alice lives in Paris")
    monkeypatch.setattr(mx, "_call_llm", lambda s, u: json.dumps({"operations": [
        {"op": "SUPERSEDE", "id": 0, "text": "alice lives in Lyon", "evidence": "I live in Lyon now"}]}))
    r = _post(client, "I live in Lyon now")
    assert r.status_code == 200, r.text
    res = r.json()["results"]
    assert res[0]["event"] == "ADD" and res[0]["supersedes"] == old and res[0]["superseded"] is True
    assert "superseded" in rows.rows[old]["metadata"]["tags"] and rows.rows[old]["memory"] == "alice lives in Paris"   # kept
    assert rows.rows[old]["metadata"]["superseded_by"] == res[0]["id"] and rows.rows[old]["metadata"]["superseded_rule"] == "extract"
    trail = [x["memory"] for x in rows.rows.values() if "supersession" in (x["metadata"].get("tags") or [])]
    assert trail and old[:8] in trail[0] and "Paris" not in trail[0] and "Lyon" not in trail[0]          # ids only (audit P-2)


def test_a_failed_extraction_is_reported_and_parked(client, ours, monkeypatch):
    _, parked = ours

    def boom(s, u):
        raise TimeoutError("slow")
    monkeypatch.setattr(mx, "_call_llm", boom)
    r = _post(client, "I moved to Lyon")
    assert r.status_code == 200 and r.json()["results"] == [] and "TimeoutError" in r.json()["extraction_error"]
    assert len(parked) == 1 and parked[0][0] == "alice"


def test_the_fact_key_rule_still_runs_after_an_extraction(client, ours, monkeypatch):
    import brain_api.memories as M
    seen = []
    monkeypatch.setattr(M, "_supersede_by_fact_key", lambda u, k, *a, **kw: seen.append((u, k)) or [])
    monkeypatch.setattr(mx, "_call_llm", lambda s, u: json.dumps({"operations": [
        {"op": "ADD", "text": "alice lives in Lyon", "evidence": "I live in Lyon"}]}))
    r = _post(client, "I live in Lyon", metadata={"fact_key": "Home_City"})
    assert r.status_code == 200 and r.json()["results"][0]["memory"] == "alice lives in Lyon"
    assert seen and seen[0][1] == "home_city"
