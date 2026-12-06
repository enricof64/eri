# SPDX-License-Identifier: AGPL-3.0-only
"""Cassettes (SPEC §843.4): record an eval turn, replay it with no model, catch a loop that changed.
Every text here is invented."""
import asyncio
import json
import pathlib

import pytest

from assist.auth import Principal
from assist.eval import cases, runner
from assist.trace import cassette as cs

P = Principal("erin", ("erin", "family"), "eval", "erin")
DIR = pathlib.Path(__file__).parent / "cassettes"
URL = "https://example.com/news/launch"
PAGE = "Example Corp launches the Orbit widget on 3 March. The price is 49 euros."

CASE = {"id": "read-url-summary", "category": "web", "question": f"Summarize this page for me: {URL}",
        "fixtures": {"read_url": PAGE},
        "expect": {"tools": ["read_url"], "contains": ["Orbit"], "numbers": [{"value": 49, "label": "price"}]}}


def _run_case(case):
    return asyncio.run(runner.run_case(P, case, client="app", allow=[], verify_mode="off", prefs={}))


def _record(fake, path):
    fake.llm_reply("", tool_calls=[("read_url", {"url": URL})])
    fake.llm_reply("The Orbit widget launches on 3 March and costs 49 euros.")
    rec = cs.Recorder(path, id=CASE["id"], question=CASE["question"], synthetic=True, category="web",
                      expect=CASE["expect"])
    return asyncio.run(rec.run(P, CASE, client="app", allow=[], verify_mode="off", prefs={}))


# ── redaction ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,gone", [
    ("write to alice.martin@example.com now", "alice.martin"),
    ("call +33 6 12 34 56 78 today", "12 34 56"),
    ("call 06 12 34 56 78 today", "12 34 56"),
    ("server at 192.168.1.50 is up", "192.168"),
    ("see https://intranet.corp.example.net:8443/a/b?token=abc#x", "token=abc"),
    ("see https://myhome.dyndns.org/files?id=3", "myhome"),
    ("iban IT60X0542811101000000123456", "0542811101"),
    ("card 4111111111111111 end", "4111111111111111"),
    ("home at 45.764043, 4.835659 ok", "45.764043"),
    ("token " + "ghp" + "_" + "a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6q7r8" + " x", "a1b2c3d4"),
])
def test_scrub_removes_personal_looking_text(raw, gone):
    out = cs.scrub(raw)
    assert gone not in out and out != raw
    assert cs.scrub(out) == out                           # idempotent


def test_scrub_keeps_ordinary_text_dates_and_example_urls():
    s = "On 2026-12-06 at 10:30 the Orbit costs 49 euros (see https://example.com/news/launch?x=1)."
    assert cs.scrub(s) == "On 2026-12-06 at 10:30 the Orbit costs 49 euros (see https://example.com/news/launch)."


# ── record then replay ─────────────────────────────────────────────────────

def test_record_writes_a_scrubbed_synthetic_cassette(fake, tmp_path):
    out = _record(fake, tmp_path / "c.jsonl")
    assert out["tools"] == ["read_url"] and "49" in out["text"]
    c = cs.Cassette.load(tmp_path / "c.jsonl")
    assert c.header["synthetic"] is True and [e["kind"] for e in c.entries] == ["llm", "tool", "llm"]
    assert c.tools()[0]["args"] == {"url": URL} and cs.lint(tmp_path / "c.jsonl") == []


def test_a_recorder_refuses_an_unattested_conversation(tmp_path):
    for flag in (False, None, 1, "yes"):
        with pytest.raises(ValueError):
            cs.Recorder(tmp_path / "x.jsonl", id="x", question="q", synthetic=flag)


def test_the_recorder_sees_only_the_turn_it_runs(fake, tmp_path):
    """A real (non-eval) tool call or another turn in the same process is never written."""
    from assist.orchestration import hooks, tooling
    from assist.tools import ToolContext
    rec = cs.Recorder(tmp_path / "c.jsonl", id="x", question="q", synthetic=True)
    hooks.add_after(rec._tool)
    try:
        ctx = ToolContext(principal=P, turn_id="t")          # no eval channel, recorder not armed
        asyncio.run(tooling._exec_tool(ctx, {"id": "c", "function": {"name": "nope", "arguments": "{}"}}))
    finally:
        hooks.clear()
    assert rec.entries == []


def test_a_private_tool_result_is_never_written(tmp_path):
    from assist.tools import ToolContext
    rec = cs.Recorder(tmp_path / "c.jsonl", id="x", question="q", synthetic=True)
    tok = cs.RECORDING.set(rec)
    try:
        ctx = ToolContext(principal=P, turn_id="t", channel={"eval": True})
        rec._tool(ctx, "mail_read", {"id": "1"}, ("c", "mail_read", "From: someone private", True, 1, {}))
        rec._tool(ctx, "weather", {}, ("c", "weather", "20 C and sunny", True, 1, {}))
    finally:
        cs.RECORDING.reset(tok)
    assert rec.entries[0]["text"] == cs.PRIVATE_PLACEHOLDER and rec.entries[1]["text"] == "20 C and sunny"


def test_replay_runs_the_loop_with_no_model_and_scores(fake, tmp_path):
    _record(fake, tmp_path / "c.jsonl")
    fake.llm_queue.clear()
    n_llm = len(fake.llm_requests)
    c = cs.Cassette.load(tmp_path / "c.jsonl")
    case = c.as_case()
    with cs.Player(c) as pl:
        out = _run_case(case)
    pl.check_complete()
    assert len(fake.llm_requests) == n_llm               # not a single HTTP call to the model
    assert out["tools"] == ["read_url"] and "Orbit" in out["text"]
    assert cases.score(case, out)["ok"]


def test_a_loop_that_calls_another_tool_fails_with_a_readable_diff(fake, tmp_path):
    _record(fake, tmp_path / "c.jsonl")
    c = cs.Cassette.load(tmp_path / "c.jsonl")
    for e in c.llm():
        for tc in e["res"]["message"].get("tool_calls") or []:
            tc["function"]["arguments"] = json.dumps({"url": "https://example.com/other"})   # "the loop now asks another page"
    # the fingerprint of the 2nd call was recorded with the old arguments: the cassette no longer matches the loop
    with cs.Player(c) as pl:
        out = _run_case(c.as_case())
    with pytest.raises(cs.CassetteMismatch) as e:
        pl.check_complete()
    assert "tool calls differ" in str(e.value) or "model call" in str(e.value)
    assert out is not None


def test_an_unrecorded_model_call_is_a_mismatch(fake, tmp_path):
    _record(fake, tmp_path / "c.jsonl")
    c = cs.Cassette.load(tmp_path / "c.jsonl")
    c.entries = [e for e in c.entries if not (e["kind"] == "llm" and e["call"] == "chat_stream" and
                                              not (e["res"]["message"].get("tool_calls")))]
    with cs.Player(c) as pl:
        out = _run_case(c.as_case())
    assert out.get("error") or pl.misses                  # the turn failed on the missing answer
    with pytest.raises(cs.CassetteMismatch):
        pl.check_complete()


# ── the committed cassettes ────────────────────────────────────────────────

def _committed():
    return sorted(DIR.glob("*.jsonl"))


def test_there_is_a_sample_cassette():
    assert any(p.name == "read-url-summary.jsonl" for p in _committed())


@pytest.mark.parametrize("path", _committed(), ids=lambda p: p.name)
def test_every_committed_cassette_is_synthetic_and_clean(path):
    assert cs.lint(path) == [], path


@pytest.mark.parametrize("path", _committed(), ids=lambda p: p.name)
def test_every_committed_cassette_replays_without_a_model(fake, path):
    c = cs.Cassette.load(path)
    case = c.as_case()
    with cs.Player(c) as pl:
        out = _run_case(case)
    pl.check_complete()
    res = cases.score(case, out)
    assert res["ok"], res
    assert not [r for r in fake.llm_requests], "a cassette run must not reach the model"
