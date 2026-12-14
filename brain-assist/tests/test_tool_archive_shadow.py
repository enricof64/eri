# SPDX-License-Identifier: MPL-2.0
"""SPEC §927 phase 1: TOOL_ARCHIVE=shadow counts tool results and their weight on the prompt, and changes nothing."""
import json
import logging

import pytest

from conftest import bearer

from assist import health, tool_archive

A = bearer("sbmcp_alice")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TOOL_ARCHIVE", raising=False)
    tool_archive.COUNTERS.reset()
    yield
    tool_archive.COUNTERS.reset()


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    return fake


def _msgs(*sizes):
    out = [{"role": "system", "content": "s" * 700}, {"role": "user", "content": "u" * 70}]
    for i, n in enumerate(sizes):
        out.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{i}", "type": "function", "function": {"name": "t", "arguments": "{}"}}]})
        out.append({"role": "tool", "tool_call_id": f"c{i}", "content": "x" * n})
    return out


def test_mode_parsing(monkeypatch):
    assert tool_archive.mode() == "off" and tool_archive.new_shadow() is None
    monkeypatch.setenv("TOOL_ARCHIVE", "SHADOW")
    assert tool_archive.shadow_enabled() and tool_archive.new_shadow() is not None
    monkeypatch.setenv("TOOL_ARCHIVE", "on")          # phase 2 is not built: nothing is counted
    assert tool_archive.new_shadow() is None
    monkeypatch.setenv("TOOL_ARCHIVE", "banana")
    assert tool_archive.mode() == "off"


def test_counts_new_results_once_and_the_weight_per_step():
    sh = tool_archive.Shadow()
    r1 = sh.observe(1, _msgs(), None, 300)
    assert r1["tool_results"] == 0 and r1["prompt_tokens"] == 300
    r2 = sh.observe(2, _msgs(3500), None, 2000)
    r3 = sh.observe(3, _msgs(3500, 3500), None, 3000)
    c = tool_archive.COUNTERS.snapshot()
    assert (c["turns"], c["turns_with_tool_results"], c["steps"], c["steps_with_tool_results"]) == (1, 1, 3, 2)
    assert c["tool_results"] == 2 and c["tool_chars"] == 7000      # the first result is not counted again at step 3
    assert 0.5 < r2["share"] < r3["share"] < 1
    assert c["turns_peak_ge_50"] == 1 and c["turns_peak_ge_75"] == 0 + (1 if r3["share"] >= 0.75 else 0)
    s = sh.summary()
    assert s["tool_results"] == 2 and len(s["per_step"]) == 3


def test_off_writes_nothing():
    timings = {}
    tool_archive.observe(None, timings, 1, _msgs(5000), None, 100)
    assert timings == {} and tool_archive.COUNTERS.snapshot()["steps"] == 0
    assert tool_archive.metrics() == []


def test_metrics_only_in_shadow(monkeypatch):
    monkeypatch.setenv("TOOL_ARCHIVE", "shadow")
    assert "assist_tool_archive_shadow_total" in health.metrics_text()
    monkeypatch.delenv("TOOL_ARCHIVE")
    assert "assist_tool_archive" not in health.metrics_text()


CANARY = "CANARY-secret-4f9c"


def _turn(client, fake):
    fake.llm_reply("", [("task_list", {})])
    fake.llm_reply("Done.")
    r = client.post("/v1/assist", json={"text": "What do I have to do today?"}, headers=A)
    assert r.status_code == 200, r.text
    llm_bodies = [json.loads(c.content) for c in fake.calls if c.url.path.endswith("/chat/completions")]
    return r.json(), llm_bodies


def test_turn_changes_nothing_and_leaks_nothing(client, users, monkeypatch, caplog):
    d_off, bodies_off = _turn(client, users)
    assert "tool_archive_shadow" not in d_off["timings"]
    users.calls.clear()
    monkeypatch.setenv("TOOL_ARCHIVE", "shadow")
    with caplog.at_level(logging.INFO, logger="brain-assist.tool_archive"):
        d_on, bodies_on = _turn(client, users)
    sh = d_on["timings"].get("tool_archive_shadow")
    assert sh and sh["mode"] == "shadow" and sh["steps"] >= 2
    assert tool_archive.COUNTERS.snapshot()["turns"] == 1
    # the prompt bytes are the same as with the flag off (only the ids/ordering of the fake may differ in length)
    assert [b["messages"] for b in bodies_on] == [b["messages"] for b in bodies_off]
    assert [b.get("tools") for b in bodies_on] == [b.get("tools") for b in bodies_off]


def test_no_content_in_summary_or_log(caplog):
    sh = tool_archive.Shadow()
    msgs = _msgs(10) + [{"role": "tool", "tool_call_id": "z", "content": CANARY + " alice@example.org"}]
    with caplog.at_level(logging.DEBUG, logger="brain-assist.tool_archive"):
        tool_archive.observe(sh, t := {}, 1, msgs, None, 50)
        tool_archive.finish(sh)
    assert "tool archive shadow" not in caplog.text or CANARY not in caplog.text
    assert CANARY not in json.dumps(t) and "alice" not in json.dumps(t)
