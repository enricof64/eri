# SPDX-License-Identifier: AGPL-3.0-only
"""Context window ring + compaction: the Pi adapter on RECORDED Pi RPC output
(fixtures/pi_rpc_*.jsonl, recorded from Pi 0.85.1 in the code-sandbox image
with fixtures/pi_record.py), the session events, «compact now»."""
import asyncio
import json
import os

import pytest

from code_runner import api
from code_runner.engine import (PiEngine, apply_policy, clean_policy, condense_reserve, context_margin,
                                context_tokens, effective_window)
from code_runner.sessions import DEFAULT_CONTEXT_WINDOW, PI_RESERVE_TOKENS, Manager, ModeError

from conftest import requires_git
from test_sessions import SETTLED, ScriptPipe, finished_run, text

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
MODELS = [{"id": "eri-nothink", "context_window": 32768}, {"id": "eri-high"}]


def recorded(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def normalized(name):
    eng = PiEngine(None)
    return [n for ev in recorded(name) for n in eng.normalize(ev)]


# ── the adapter on recorded Pi output ─────────────────────────────────────────
def test_recorded_llm_end_carries_pis_context_tokens():
    evs = recorded("pi_rpc_context.jsonl")
    ctx = [n["context_tokens"] for n in normalized("pi_rpc_context.jsonl") if n["kind"] == "llm_end"]
    assert ctx == [5120, 6120, 20120]
    # Pi's own figure (get_session_stats.contextUsage) is the same number: the
    # runner needs no extra RPC round trip to show the ring
    stats = [e["data"]["contextUsage"] for e in evs
             if e.get("type") == "response" and e.get("command") == "get_session_stats"]
    assert [s["tokens"] for s in stats[:2]] == [5120, 6120]
    assert all(s["contextWindow"] == 32768 for s in stats)
    # after a compaction Pi does not know the size until the next answer
    assert stats[2]["tokens"] is None and stats[2]["percent"] is None


def test_recorded_compactions_manual_and_threshold():
    comp = [n for n in normalized("pi_rpc_context.jsonl") if n["kind"].startswith("compaction")]
    assert [(c["kind"], c["reason"]) for c in comp] == [
        ("compaction_start", "manual"), ("compaction_end", "manual"),
        ("compaction_start", "threshold"), ("compaction_end", "threshold")]
    manual, auto = comp[1], comp[3]
    assert manual == {"kind": "compaction_end", "reason": "manual", "ok": True, "before": 6120, "after": 20,
                      "aborted": False, "will_retry": False, "error": None}
    assert auto["ok"] and auto["before"] == 20120 and auto["after"] == 21
    # Pi's threshold: context > window - reserveTokens (32768 - 16384)
    assert auto["before"] > 32768 - PI_RESERVE_TOKENS
    resp = [n for n in normalized("pi_rpc_context.jsonl") if n["kind"] == "response" and n["command"] == "compact"]
    assert resp and resp[0]["ok"] and resp[0]["data"]["tokensBefore"] == 6120


def test_recorded_failed_compaction():
    comp = normalized("pi_rpc_compact_failed.jsonl")
    end = comp[1]
    assert end["kind"] == "compaction_end" and not end["ok"] and "Already compacted" in end["error"]
    assert comp[2]["kind"] == "response" and comp[2]["command"] == "compact" and not comp[2]["ok"]


def test_context_tokens_formula():
    assert context_tokens({"totalTokens": 900, "input": 1}) == 900
    assert context_tokens({"input": 10, "output": 5, "cacheRead": 3, "cacheWrite": 2}) == 20
    assert context_tokens({}) == 0


def test_compact_command():
    class P:
        sent = []

        async def send(self, obj):
            self.sent.append(obj)

    p = P()
    asyncio.run(PiEngine(p).compact())
    assert p.sent == [{"id": "compact", "type": "compact"}]


# ── session events ────────────────────────────────────────────────────────────
def msg_end(total):
    return {"type": "message_end", "message": {"role": "assistant",
                                               "usage": {"input": total - 100, "output": 100, "cacheRead": 0,
                                                         "totalTokens": total}}}


AUTO = [{"type": "compaction_start", "reason": "threshold"},
        {"type": "compaction_end", "reason": "threshold", "aborted": False, "willRetry": False,
         "result": {"summary": "s", "firstKeptEntryId": "a", "tokensBefore": 20120, "estimatedTokensAfter": 2100}}]


def manager_with(pipes):
    m = Manager()

    async def factory(sess, run_no, model):
        return PiEngine(pipes.pop(0))

    m.engine_factory = factory
    return m


class CompactPipe(ScriptPipe):
    """Answers `compact` with recorded Pi output."""

    def __init__(self, reply):
        super().__init__([])
        self.reply = reply

    async def send(self, obj):
        self.sent.append(obj)
        if obj.get("type") == "compact":
            for ev in self.reply:
                self.q.put_nowait(json.dumps(ev).encode() + b"\n")


def compaction_steps(sess):
    return [e["step"] for e in sess.events if e["type"] == "step" and e["step"]["kind"] == "compaction"]


@requires_git
def test_run_emits_context_usage_and_auto_compaction(env):
    pipe = ScriptPipe([[msg_end(12000), text("a"), msg_end(20120)] + AUTO + [text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "t", "eri-nothink", MODELS, slug="ctx")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    cu = [e for e in sess.events if e["type"] == "context_usage"]
    assert [(c["used"], c["estimated"]) for c in cu] == [(12000, False), (20120, False), (2100, True)]
    # the window Pi was given: the backend's 32768 minus the margin (SPEC §141)
    win = effective_window(32768)
    assert cu[0]["window"] == win == 27852 and cu[0]["percent"] == round(12000 * 100 / win, 1)
    assert cu[0]["threshold"] == win - PI_RESERVE_TOKENS
    assert cu[-1]["compactions"] == 1 and cu[-1]["last_compaction"]["before"] == 20120
    steps = compaction_steps(sess)
    assert [s["status"] for s in steps] == ["running", "ok"] and steps[0]["id"] == steps[1]["id"]
    assert steps[1] == {"id": steps[0]["id"], "kind": "compaction", "reason": "threshold", "status": "ok",
                        "before": 20120, "after": 2100}
    # the old status line stays for older clients
    assert any(e["type"] == "engine_status" and e["text"] == "compaction_start" for e in sess.events)
    # persisted: reopening (or a runner restart) shows the last value
    assert sess.public()["context_usage"]["used"] == 2100
    m2 = Manager()
    m2.load_all()
    assert m2.sessions[sess.id].public()["context_usage"]["compactions"] == 1


@requires_git
def test_default_window_and_error_answers_do_not_count(env):
    bad = {"type": "message_end", "message": {"role": "assistant", "usage": {"totalTokens": 0},
                                              "errorMessage": "429"}}
    pipe = ScriptPipe([[bad, msg_end(6000), text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "t", "eri-high", MODELS, slug="ctx2")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    cu = [e for e in sess.events if e["type"] == "context_usage"]
    assert len(cu) == 1 and cu[0]["window"] == effective_window(DEFAULT_CONTEXT_WINDOW)


# ── SPEC §141: the window Pi believes, the context-exceeded answers ──────────
def test_effective_window_is_backend_ctx_minus_margin(monkeypatch):
    monkeypatch.delenv("CODE_CONTEXT_MARGIN", raising=False)
    assert context_margin() == 0.15
    assert effective_window(131072) == 111411
    assert effective_window(131072, 0) == 131072
    assert effective_window(131072, 0.9) == 65536          # capped at 50%
    for raw, want in (("20", 0.2), ("0.1", 0.1), ("bad", 0.15), ("-3", 0.0)):
        monkeypatch.setenv("CODE_CONTEXT_MARGIN", raw)
        assert context_margin() == want, raw
    monkeypatch.setenv("CODE_CONTEXT_MARGIN", "0.25")
    files = PiEngine.config_files([{"id": "m", "context_window": 131072}], "http://egress/v1", "tok", "m")
    pm = json.loads(files["models.json"])["providers"]["eri"]["models"][0]
    assert pm["contextWindow"] == 98304 <= 131072


def test_context_exceeded_errors_get_a_clear_code():
    from code_runner.sessions import compact_error_code, model_error
    for err in ('500: {"message":"litellm.APIConnectionError: OpenAIException - Context size has been exceeded."}',
                "400 request (198706 tokens) exceeds the available context size (131072 tokens), try increasing it"):
        text, code = model_error(err)
        assert code == "context.exceeded" and "compatta" in text and "new one" in text
        assert compact_error_code(f"Auto-compaction failed: {err}") == "compact.context"
    assert model_error("429 rate limit") == ("429 rate limit", "model.error")
    assert compact_error_code("nothing to compact") == "compact.empty"


@requires_git
def test_compact_now_runs_pis_compact_between_runs(env):
    reply = [e for e in recorded("pi_rpc_context.jsonl")
             if e.get("type") in ("compaction_start", "compaction_end") and e.get("reason") == "manual"
             or (e.get("type") == "response" and e.get("command") == "compact")]
    first = ScriptPipe([[msg_end(6120), text("ok"), SETTLED]])
    second = CompactPipe(reply)
    m = manager_with([first, second])

    async def go():
        sess = await m.create("alice", "new", "t", "eri-nothink", MODELS, slug="ctx3")
        await finished_run(sess)
        assert await m.compact(sess.id) == {"started": True}
        with pytest.raises(ModeError) as busy:
            await m.compact(sess.id)
        assert busy.value.code == "session.busy" and busy.value.status == 409
        await sess.task_handle
        return sess

    sess = asyncio.run(go())
    assert {"id": "compact", "type": "compact"} in second.sent and second.stopped
    steps = compaction_steps(sess)
    assert steps[-1]["status"] == "ok" and steps[-1]["reason"] == "manual"
    assert (steps[-1]["before"], steps[-1]["after"]) == (6120, 20)
    assert sess.context_usage["used"] == 20 and sess.context_usage["estimated"] is True
    assert sess.status == "idle" and [e["status"] for e in sess.events if e["type"] == "status"][-2:] == [
        "running", "idle"]
    # a compaction is not a run: no `done`, the last outcome stays
    assert [e["type"] for e in sess.events].count("done") == 1 and sess.last_outcome == "ok"
    assert sess.public()["context_usage"]["compactions"] == 1


@requires_git
def test_compact_failure_and_refusals(env):
    first = ScriptPipe([[msg_end(500), text("ok"), SETTLED]])
    second = CompactPipe(recorded("pi_rpc_compact_failed.jsonl"))
    m = manager_with([first, second])

    async def go():
        sess = await m.create("alice", "new", "t", "eri-nothink", MODELS, slug="ctx4", start=False)
        with pytest.raises(ModeError) as empty:
            await m.compact(sess.id)
        assert empty.value.code == "compact.empty"
        await m.submit(sess.id, "go")
        await finished_run(sess)
        await m.compact(sess.id)
        await sess.task_handle
        return sess

    sess = asyncio.run(go())
    step = compaction_steps(sess)[-1]
    assert step["status"] == "error" and step["error_code"] == "compact.already"
    assert sess.context_usage["used"] == 500 and sess.status == "idle"


@requires_git
def test_compact_api(env):
    from fastapi.testclient import TestClient
    from conftest import make_repo
    make_repo(env["root"] / "repo")
    m = Manager()
    api.MANAGER = m
    try:
        with TestClient(api.app) as c:
            assert c.post("/sessions/x/compact").status_code == 401
            H = {"Authorization": "Bearer runner-token"}
            sid = c.post("/sessions", headers=H, json={"owner": "alice", "mode": "worktree", "path": "repo",
                                                       "task": "t", "model": "eri-nothink",
                                                       "models": [{"id": "eri-nothink"}], "start": False}).json()["id"]
            r = c.post(f"/sessions/{sid}/compact", headers=H)
            assert r.status_code == 409 and r.json()["error"]["code"] == "compact.empty"
            assert c.get(f"/sessions/{sid}", headers=H).json()["context_usage"] is None
    finally:
        api.MANAGER = None


# ── SPEC §372: the owner's compaction threshold (the chat's `condense_at`) ────
POLICY = {"condense_at": 0.8, "margin_local": 0.15, "margin_cloud": 0.0}


def settings_of(models, default, policy):
    files = PiEngine.config_files(apply_policy(models, policy), "http://egress/v1", "tok", default)
    return json.loads(files["settings.json"]), json.loads(files["models.json"])["providers"]["eri"]["models"]


def test_policy_sets_pis_reserve_from_the_threshold_share(monkeypatch):
    monkeypatch.delenv("CODE_CONTEXT_MARGIN", raising=False)
    st, pm = settings_of([{"id": "m", "context_window": 131072}], "m", POLICY)
    win = effective_window(131072, 0.15)
    assert pm[0]["contextWindow"] == win == 111411
    # Pi compacts above window - reserveTokens: that is 80% of the window the provider gave
    assert win - st["compaction"]["reserveTokens"] == int(win * 0.8)
    st, _ = settings_of([{"id": "m", "context_window": 131072}], "m", {**POLICY, "condense_at": 0.6})
    assert win - st["compaction"]["reserveTokens"] == int(win * 0.6)


def test_policy_missing_keeps_the_previous_behaviour(monkeypatch):
    monkeypatch.delenv("CODE_CONTEXT_MARGIN", raising=False)
    models = [{"id": "m", "context_window": 131072}]
    for pol in (None, {}, {"condense_at": "x"}, "junk"):
        st, pm = settings_of(models, "m", pol)
        assert "compaction" not in st                      # Pi's own 16384 reserve
        assert pm[0]["contextWindow"] == effective_window(131072)
    assert apply_policy(models, None) == models
    assert condense_reserve(100000, None) == 16384


def test_policy_window_comes_from_the_model_and_cloud_has_no_margin(monkeypatch):
    monkeypatch.delenv("CODE_CONTEXT_MARGIN", raising=False)
    models = [{"id": "local", "context_window": 100000}, {"id": "paid", "context_window": 200000, "cloud": True}]
    _, pm = settings_of(models, "local", POLICY)
    assert [m["contextWindow"] for m in pm] == [85000, 200000]
    st, _ = settings_of(models, "paid", POLICY)
    assert 200000 - st["compaction"]["reserveTokens"] == 160000


def test_policy_is_clamped():
    assert clean_policy({"condense_at": 5, "margin_local": -1, "margin_cloud": 0.9, "x": 1}) == {
        "condense_at": 0.95, "margin_local": 0.0, "margin_cloud": 0.5}
    assert clean_policy({"condense_at": True, "margin_local": float("nan")}) == {}
    assert condense_reserve(100000, 0.8) == 20000


@requires_git
def test_ring_reports_the_threshold_of_the_setting(env):
    pipe = ScriptPipe([[msg_end(12000), text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "t", "eri-nothink", MODELS, slug="ctxp",
                              meta={"context_policy": POLICY})
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    cu = [e for e in sess.events if e["type"] == "context_usage"][0]
    win = effective_window(32768, 0.15)
    assert cu["window"] == win
    assert cu["threshold"] == win - condense_reserve(win, 0.8)
    assert abs(cu["threshold_percent"] - 80.0) < 0.1
    # a later message carries fresh settings
    m.set_context_policy(sess, {**POLICY, "condense_at": 0.5})
    assert m.context_threshold(sess, win) == win - condense_reserve(win, 0.5)
    m.set_context_policy(sess, None)                 # nothing sent: the last ones stay
    assert m.context_threshold(sess, win) == win - condense_reserve(win, 0.5)
