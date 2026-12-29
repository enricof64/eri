# SPDX-License-Identifier: MPL-2.0
"""LLM_CONTEXT_TELEMETRY: one row of sizes per call, never any text; off by default; never breaks a call."""
import json
import sqlite3
import time

import pytest

from assist import health, llm_telemetry as T

MARK = "ZQXMARKERzqx"


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.delenv("LLM_CONTEXT_TELEMETRY", raising=False)
    monkeypatch.setenv("LLM_CONTEXT_TELEMETRY_DB", str(tmp_path / "t.sqlite"))
    monkeypatch.setattr(T, "FLUSH_S", 0.2)
    T.reset()
    yield
    T.reset()


def _call():
    msgs = [{"role": "system", "content": MARK * 10},
            {"role": "user", "content": [{"type": "text", "text": MARK * 3}, {"type": "image_url", "image_url": {"url": MARK}}]},
            {"role": "assistant", "content": "", "tool_calls": [{"id": MARK, "function": {"name": MARK, "arguments": MARK}}]},
            {"role": "tool", "tool_call_id": MARK, "content": MARK * 20}]
    tools = [{"type": "function", "function": {"name": "t", "description": MARK}}]
    return msgs, tools


def test_measure_counts_sizes_only():
    msgs, tools = _call()
    m = T.measure(msgs, tools)
    assert m["system_chars"] == len(MARK) * 10 and m["messages_n"] == 3 and m["tool_result_n"] == 1
    assert m["tool_result_chars"] == len(MARK) * 20 and m["tools_n"] == 1 and m["tools_chars"] > 0
    assert all(isinstance(v, int) for v in m.values())


def test_off_by_default_records_nothing():
    msgs, tools = _call()
    T.record(msgs, tools, model="m", lane="chat")
    assert T.AGG.snapshot() == {} and T.metrics() == []


def test_row_metrics_and_db_hold_no_text(monkeypatch):
    monkeypatch.setenv("LLM_CONTEXT_TELEMETRY", "1")
    msgs, tools = _call()
    T.record(msgs, tools, model="Local-X", lane="crew", agent="Nova Agent", project="luna", step=2,
             usage={"prompt_tokens": 100, "completion_tokens": 7, "prompt_tokens_details": {"cached_tokens": 60}}, ms=123)
    text = health.metrics_text()
    assert MARK not in text and "assist_llm_ctx_tokens_cached_total" in text and 'lane="crew"' in text
    assert 'agent="nova-agent"' in text
    path = T._path()
    for _ in range(40):
        time.sleep(0.1)
        try:
            rows = sqlite3.connect(path).execute("SELECT * FROM llm_context_calls").fetchall()
        except sqlite3.Error:
            rows = []
        if rows:
            break
    assert len(rows) == 1
    assert MARK not in json.dumps(rows) and MARK.encode() not in open(path, "rb").read()
    cols = [r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(llm_context_calls)")]
    assert cols == list(T._COLS) and 0.59 < rows[0][cols.index("cache_ratio")] < 0.61


def test_slug_cardinality_is_bounded(monkeypatch):
    monkeypatch.setenv("LLM_CONTEXT_TELEMETRY", "1")
    monkeypatch.setenv("LLM_CONTEXT_TELEMETRY_DB", "/nonexistent-dir/x.sqlite")     # the writer fails: must not matter
    for i in range(T.MAX_SLUGS + 5):
        T.record([{"role": "user", "content": "x"}], None, model="m", lane="chat", project=f"p{i}")
    labels = {k[3] for k in T.AGG.snapshot()}
    assert len(labels) == T.MAX_SLUGS + 1 and "other" in labels


def test_record_never_raises(monkeypatch):
    monkeypatch.setenv("LLM_CONTEXT_TELEMETRY", "1")
    T.record(object(), object(), model=None, lane="x", usage={"prompt_tokens": "bad"})   # type: ignore[arg-type]
    monkeypatch.setattr(T, "measure", lambda *a: 1 / 0)
    T.record([], None, model="m", lane="chat")


def test_lane_of():
    assert T.lane_of("crew-direct-1", {}) == "crew" and T.lane_of("t", {"consult": True}) == "consult" and T.lane_of("t", None) == "chat"


def test_dashboard_file_is_valid_json():
    import pathlib
    d = json.loads((pathlib.Path(__file__).resolve().parents[2] / "deploy/grafana/llm-context-dashboard.json").read_text())
    assert d["panels"] and all("assist_llm_ctx_" in t["expr"] for p in d["panels"] for t in p["targets"])


def test_real_turn_records_sizes_and_leaks_nothing(client, fake, monkeypatch):
    from conftest import bearer
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    monkeypatch.setenv("LLM_CONTEXT_TELEMETRY", "1")
    fake.llm_reply("", [("task_list", {})])
    fake.llm_reply("Done.")
    r = client.post("/v1/assist", json={"text": f"What is up? {MARK}"}, headers=bearer("sbmcp_alice"))
    assert r.status_code == 200, r.text
    snap = T.AGG.snapshot()
    assert sum(v["calls"] for v in snap.values()) == 2 and all(k[0] == "chat" for k in snap)
    assert MARK not in health.metrics_text()
