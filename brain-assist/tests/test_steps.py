# SPDX-License-Identifier: AGPL-3.0-only
"""Step timeline and loop guard (SPEC §23). Fictional data only."""
import json

import pytest

from assist import config, steps
from conftest import bearer

H = bearer("sbmcp_alice")
TASKS = [{"id": 7, "title": "Water the plants", "priority": 1}]


@pytest.fixture
def alice(fake, monkeypatch, mem_tasks):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"}]
    fake.task_store = mem_tasks(TASKS)
    monkeypatch.setenv("MAX_STEPS", "8")
    config.reset()
    yield fake
    config.reset()


def _reply(fake, content="", calls=None, reasoning=None, call_ids=None):
    msg = {"role": "assistant", "content": content}
    if reasoning:
        msg["reasoning_content"] = reasoning
    if calls:
        msg["tool_calls"] = [{"id": (call_ids or [])[i] if call_ids else f"call_{i}",
                              "type": "function",
                              "function": {"name": n, "arguments": json.dumps(a)}}
                             for i, (n, a) in enumerate(calls)]
    fake.llm_queue.append({"choices": [{"message": msg}],
                           "usage": {"prompt_tokens": 10, "completion_tokens": 5}})


def _tasks_calls(fake):
    return fake.task_store.list_calls


# ── units ───────────────────────────────────────────────────────────────────

def test_guard_same_normalized_args_three_times():
    g = steps.LoopGuard()
    assert g.observe("update_task", {"id": 3, "title": "Buy milk"}, "ok 1") is None
    assert g.observe("update_task", {"title": " buy  MILK ", "id": 3}, "ok 2") is None
    assert g.observe("update_task", {"id": 3, "title": "Buy milk"}, "ok 3") == 3
    assert g.blocked("update_task") and not g.blocked("task_list")
    assert g.observe("update_task", {"id": 3, "title": "Buy milk"}, "ok") is None   # flagged once


def test_guard_same_tool_five_times_without_new_information():
    g = steps.LoopGuard()
    for i in range(4):
        assert g.observe("search", {"q": f"query {i}"}, "nothing found") is None
    assert g.observe("search", {"q": "query 4"}, "nothing found") == 5


def test_guard_same_tool_with_new_results_is_not_a_loop():
    g = steps.LoopGuard()
    for i in range(7):
        assert g.observe("read_url", {"url": f"https://example.org/{i}"}, f"page {i}") is None


def test_args_summary_is_the_tool_log_summary():
    s = steps.args_summary("web_search", {"api_key": "x1", "image": "data:...",
                                          "url": "https://ex.org/p?token=1", "query": "plumber"})
    assert "x1" not in s and "token" not in s
    assert "url=https://ex.org/p" in s and "query=plumber" in s


def test_sanitize_caps_and_drops_unknown_kinds():
    raw = [{"kind": "tool", "name": "t", "args": "a" * 999, "result": "x"}, {"kind": "weird"}, "x"]
    out = steps.sanitize(raw + [{"kind": "text", "text": "a"}] * 60)
    assert out[0] == {"kind": "tool", "name": "t", "args": "a" * steps.ARGS_CHARS}
    # interim texts have their own budget: they do not push tool steps out (and vice versa)
    assert len(out) == 1 + steps.MAX_TEXT_STEPS and all(s["kind"] in ("tool", "text") for s in out)
    assert all(s["phase"] == "interim" for s in out[1:])


def test_interim_text_keeps_its_lines_and_is_marked_by_position():
    import asyncio
    sent = []

    async def emit(m):
        sent.append(m)
    log = steps.StepLog("t1", emit)
    asyncio.run(log.text("t1", "Found 2 of 3:\n1. A  Book\n2. B Book\n\n\n\nRetrying the last one."))
    asyncio.run(log.text("t2", "Second"))
    s0, s1 = log.stored()
    assert s0["text"] == "Found 2 of 3:\n1. A Book\n2. B Book\n\nRetrying the last one."
    assert (s0["phase"], s0["seg"], s1["seg"]) == ("interim", 0, 1)
    assert sent[0]["step"]["phase"] == "interim"


def test_long_run_keeps_the_findings_past_the_tool_cap():
    import asyncio
    log = steps.StepLog("t1", None)

    async def run():
        for i in range(steps.MAX_STEPS + 5):
            await log.tool_start(f"c{i}", "search", {"q": str(i)})
        await log.text("late", "Found 14 of 15 books.")
    asyncio.run(run())
    st = log.stored()
    assert sum(1 for x in st if x["kind"] == "tool") == steps.MAX_STEPS
    assert st[-1]["kind"] == "text" and st[-1]["text"].startswith("Found 14")


# ── orchestrator ────────────────────────────────────────────────────────────

def test_looping_model_is_warned_then_stopped(client, alice):
    for _ in range(4):
        _reply(alice, "", [("task_list", {})])
    _reply(alice, "")               # SPEC §155: the wrap-up step says nothing → the guard's text
    r = client.post("/v1/assist", json={"text": "hello there"}, headers=H)
    assert r.status_code == 200, r.text
    d = r.json()
    assert len(_tasks_calls(alice)) == 3                # the 4th call was not executed
    note = [m for m in alice.llm_requests[3]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "repeating task_list" in note
    # SPEC §81: what happened and the last result, not «riformula la richiesta»
    assert d["text"].startswith("I stopped: I called «task_list» 4 times")
    assert "riformula" not in d["text"]
    kinds = [s["kind"] for s in d["steps"]]
    assert kinds.count("tool") == 3 and kinds[-1] == "loop_detected"
    assert d["steps"][-1] == {"id": "loop-task_list", "kind": "loop_detected",
                              "tool": "task_list", "count": 3}
    assert d["timings"]["loop_stopped"] == "task_list"
    # the session history stays valid: every tool call has its answer
    _reply(alice, "Ok.")
    client.post("/v1/assist", json={"text": "and now?", "session_id": d["session_id"]}, headers=H)
    msgs = alice.llm_requests[-1]["messages"]
    ids = {c["id"] for m in msgs if m["role"] == "assistant" for c in m.get("tool_calls") or []}
    answered = {m["tool_call_id"] for m in msgs if m["role"] == "tool"}
    assert ids <= answered


def test_model_that_listens_to_the_note_answers_normally(client, alice):
    for _ in range(3):
        _reply(alice, "", [("task_list", {})])
    _reply(alice, "You have one task: water the plants.")
    d = client.post("/v1/assist", json={"text": "tasks?"}, headers=H).json()
    assert d["text"].startswith("You have one task")
    assert [s["kind"] for s in d["steps"]] == ["tool", "tool", "tool", "loop_detected"]


def test_no_loop_no_warning(client, alice):
    _reply(alice, "Let me check.", [("task_list", {})])
    _reply(alice, "One task.")
    d = client.post("/v1/assist", json={"text": "tasks?"}, headers=H).json()
    assert [s["kind"] for s in d["steps"]] == ["text", "tool"]
    tool = d["steps"][1]
    assert tool["name"] == "task_list" and tool["status"] == "ok" and tool["results"] == 1
    assert "Water the plants" not in json.dumps(d["steps"])     # results are never exposed
    assert d["steps"][0]["text"] == "Let me check."


def test_steps_are_stored_on_the_answer(client, alice):
    _reply(alice, "", [("task_list", {})], reasoning="The user wants the open tasks.")
    _reply(alice, "One task: water the plants.")
    d = client.post("/v1/assist", json={"text": "tasks?", "client": "chat"}, headers=H).json()
    c = client.get(f"/v1/history/conversations/{d['conversation_id']}", headers=H).json()
    ans = c["messages"][-1]
    assert ans["role"] == "assistant"
    kinds = [s["kind"] for s in ans["steps"]]
    assert kinds == ["reasoning", "tool"]
    assert ans["steps"][0]["text"] == "The user wants the open tasks."
    assert ans["steps"][1]["status"] == "ok" and isinstance(ans["steps"][1]["ms"], int)


def test_failed_tool_step_is_an_error(client, alice):
    alice.task_store.fail = True
    _reply(alice, "", [("task_list", {})])
    _reply(alice, "The task store is down.")
    d = client.post("/v1/assist", json={"text": "tasks?"}, headers=H).json()
    tool = [s for s in d["steps"] if s["kind"] == "tool"][0]
    assert tool["status"] == "error"


# ── WebSocket: live steps ───────────────────────────────────────────────────

def test_ws_streams_steps_live(client, alice):
    with client.websocket_connect("/v1/assist/ws", headers=H) as ws:
        ws.send_text(json.dumps({"type": "hello", "device_id": "t", "tts": False,
                                 "client": "chat"}))
        assert json.loads(ws.receive_text())["type"] == "ready"
        _reply(alice, "Checking.", [("task_list", {})], reasoning="Need the task list first.")
        _reply(alice, "One task.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "tasks?"}))
        msgs = []
        while True:
            m = json.loads(ws.receive_text())
            msgs.append(m)
            if m["type"] in ("done", "error"):
                break
    assert msgs[-1]["type"] == "done", msgs
    st = [(m["step"]["kind"], m["step"].get("status")) for m in msgs if m["type"] == "step"]
    assert st == [("reasoning", "running"), ("reasoning", "ok"), ("text", None),
                  ("tool", "running"), ("tool", "ok")]
    assert all(m["turn_id"] == "t1" for m in msgs if m["type"] == "step")
    types = [m["type"] for m in msgs]
    # the interim text step comes after its deltas and before the tool
    assert types.index("text_delta") < types.index("step", types.index("text_delta"))
    assert msgs[-1]["type"] == "done"


def test_turn_run_keeps_latest_step_and_moves_interim_text():
    import asyncio

    from assist import turns
    run = turns.TurnRun("t9", "alice", "chat")

    async def go():
        await run.emit({"type": "text_delta", "turn_id": "t9", "delta": "Checking."})
        await run.emit({"type": "step", "turn_id": "t9", "step": {"id": "t1", "kind": "text",
                                                                   "text": "Checking."}})
        await run.emit({"type": "step", "turn_id": "t9", "step": {"id": "s1", "kind": "tool",
                                                                   "status": "running"}})
        await run.emit({"type": "step", "turn_id": "t9", "step": {"id": "s1", "kind": "tool",
                                                                   "status": "ok"}})
    asyncio.run(go())
    assert run.text == ""                    # the attach snapshot does not repeat it
    got = [(e["step"]["id"], e["step"].get("status")) for e in run.events if e["type"] == "step"]
    assert got == [("t1", None), ("s1", "ok")]


def test_reading_many_files_with_some_404_is_not_a_loop():
    """2026-10-28: ten read_url on different files of a repo, a few 404, stopped
    the turn as a loop because the 404 text repeats. Distinct URLs are progress."""
    from assist.steps import LoopGuard
    g = LoopGuard()
    for i in range(12):
        failed = i % 4 == 3
        res = "L'URL ha risposto HTTP 404" if failed else f"file {i} content"
        assert g.observe("read_url", {"url": f"https://example.org/f{i}"}, res, failed=failed) is None
    assert not g.blocked("read_url")


def test_five_failures_in_a_row_still_stop():
    from assist.steps import LoopGuard
    g = LoopGuard()
    hit = [g.observe("fetch_thing", {"url": f"https://example.org/x{i}"}, "HTTP 404", failed=True) for i in range(5)]
    assert hit[-1] == 5 and g.blocked("fetch_thing")


def test_same_result_twice_after_five_calls_stops():
    from assist.steps import LoopGuard
    g = LoopGuard()
    out = [g.observe("web_search", {"q": f"q{i}"}, "same page") for i in range(5)]
    assert out[-1] == 5


def test_reading_an_artifact_twice_does_not_block_its_update():
    """2026-10-28: two identical artifact reads flagged the whole tool and the
    update right after was refused («artifact 3 volte di seguito»)."""
    from assist.steps import LoopGuard
    g = LoopGuard()
    a = {"action": "read", "id": "art_x"}
    assert g.observe("artifact", a, "v4 content") is None
    assert g.observe("artifact", a, "v4 content") is None
    assert not g.blocked("artifact")
    assert g.observe("artifact", {"action": "update", "id": "art_x", "content": "v5"}, "ok v5") is None
    assert not g.blocked("artifact")


def test_identical_artifact_create_still_stops_at_two():
    from assist.steps import LoopGuard
    g = LoopGuard()
    c = {"action": "create", "title": "t", "content": "x"}
    g.observe("artifact", c, "created a1")
    assert g.observe("artifact", c, "created a2") == 2


def test_rereading_a_changed_artifact_is_progress():
    """SPEC §113: read, read, full update, three edits, read, edit, read — every
    edit made a new version, so the later reads return new content: no loop."""
    from assist.steps import LoopGuard
    g = LoopGuard()
    r = {"action": "read", "id": "art_x"}
    seq = [(r, "v8 content"), (r, "v8 content"),
           ({"action": "update", "id": "art_x", "content": "whole"}, "updated to v9"),
           ({"action": "update", "id": "art_x", "old_text": "a", "new_text": "b"}, "updated to v10"),
           ({"action": "update", "id": "art_x", "old_text": "c", "new_text": "d"}, "updated to v11"),
           ({"action": "update", "id": "art_x", "old_text": "e", "new_text": "f"}, "updated to v12"),
           (r, "v12 content"),
           ({"action": "update", "id": "art_x", "old_text": "g", "new_text": "h"}, "updated to v13"),
           (r, "v13 content")]
    for args, res in seq:
        assert g.observe("artifact", args, res) is None
    assert not g.blocked("artifact")


def test_same_read_same_result_three_times_is_a_loop():
    from assist.steps import LoopGuard
    g = LoopGuard()
    r = {"action": "read", "id": "art_x"}
    assert [g.observe("artifact", r, "v8 content") for _ in range(3)] == [None, None, 3]
    assert g.blocked("artifact")


def test_resubmitted_update_after_a_rejection_is_not_a_duplicate():
    """SPEC §113: the regression guard rejects the first lossy rewrite; the same
    call again is saved (a different result), it must not be stopped at two."""
    from assist.steps import LoopGuard
    g = LoopGuard()
    u = {"action": "update", "id": "art_x", "content": "shorter"}
    assert g.observe("artifact", u, "Artifact NOT saved: drops 3 item(s)") is None
    assert g.observe("artifact", u, "Artifact art_x updated to v2") is None
    assert not g.blocked("artifact")


def test_identical_update_with_identical_result_still_stops_at_two():
    from assist.steps import LoopGuard
    g = LoopGuard()
    u = {"action": "update", "id": "art_x", "old_text": "a", "new_text": "b"}
    g.observe("artifact", u, "old_text was not found")
    assert g.observe("artifact", u, "old_text was not found") == 2


# ── SPEC §155: progress is new arguments with new data ──────────────────────

def test_exploring_with_different_arguments_is_not_a_loop():
    """2026-11-04: an agent listed 13 different folders with the same tool and
    was stopped, because two outputs anywhere in the turn were alike."""
    g = steps.LoopGuard()
    for i in range(13):
        res = "total 0" if i in (3, 7, 11) else f"listing of /data/dir{i}"
        assert g.observe("srv__run_readonly", {"command": f"ls -lt /data/dir{i}"}, res) is None
    # the same command twice in a row is not yet a loop either
    assert g.observe("srv__run_readonly", {"command": "ls /data/dir5"}, "x5") is None
    assert g.observe("srv__run_readonly", {"command": "ls /data/dir5"}, "x5") is None
    assert not g.blocked("srv__run_readonly")


def test_identical_repeats_still_stop():
    g = steps.LoopGuard()
    out = [g.observe("srv__run_readonly", {"command": "ls /data"}, "a b c") for _ in range(3)]
    assert out == [None, None, 3] and g.blocked("srv__run_readonly")


def test_alternating_identical_calls_stop():
    g = steps.LoopGuard()
    a, b = {"command": "cat /data/a"}, {"command": "cat /data/b"}
    out = [g.observe("srv__read", x, "content of " + x["command"]) for x in (a, b, a, b, a)]
    assert out == [None, None, None, None, 3]


def test_new_arguments_with_only_old_results_stop():
    g = steps.LoopGuard()
    out = [g.observe("web_search", {"q": f"q{i}"}, "new" if i == 0 else "page 1") for i in range(6)]
    assert out[:4] == [None] * 4 and out[4] == 5


def test_stopped_loop_gets_a_wrap_up_answer(client, alice):
    for _ in range(4):
        _reply(alice, "", [("task_list", {})])
    _reply(alice, "So far: one open task, water the plants.")
    d = client.post("/v1/assist", json={"text": "tasks?"}, headers=H).json()
    assert d["text"] == "So far: one open task, water the plants."
    assert d["timings"]["loop_stopped"] == "task_list" and d["timings"]["loop_wrapup"] == "ok"
    assert [s["kind"] for s in d["steps"]].count("tool") == 3     # the 4th call was not run
    wrap = alice.llm_requests[-1]
    assert not wrap.get("tools")
    assert "task_list was stopped" in wrap["messages"][-1]["content"]


def test_step_budget_warns_then_wraps_up(client, alice, monkeypatch):
    monkeypatch.setenv("MAX_STEPS", "3")
    config.reset()
    for i in range(3):
        _reply(alice, "", [("task_list", {"keywords": f"k{i}"})])
    _reply(alice, "Here is what I found: one task.")
    d = client.post("/v1/assist", json={"text": "tasks?"}, headers=H).json()
    assert d["text"] == "Here is what I found: one task."
    reqs = alice.llm_requests[-4:]
    last_line = [r["messages"][-1]["content"] for r in reqs]
    assert "One step with tools is left" in last_line[2] and reqs[2].get("tools")
    assert "Step limit of this turn reached" in last_line[3] and not reqs[3].get("tools")
    assert "loop_stopped" not in d["timings"]


def test_progress_list_live_and_final_state_is_stored():
    import asyncio
    sent = []

    async def emit(m):
        sent.append(m)
    log = steps.StepLog("t1", emit)
    pl = lambda st: {"type": "progress_list", "title": "Books", "items": [
        {"id": "a", "label": "A", "status": st, "progress": 7}, {"id": "a", "label": "dup", "status": "x"},
        {"id": "b", "label": "B", "status": "bogus"}]}

    async def run():
        await log.tool_start("c1", "search", {})
        await log.tool_progress("c1", pl("searching"))
        await log.tool_progress("c1", pl("found"))              # throttled: not sent, but kept
        await log.tool_end("c1", "search", {}, True, 5, display=pl("done"))
    asyncio.run(run())
    sent_steps = [m["step"] for m in sent if m["type"] == "step"]
    assert [s.get("display", {}).get("items", [{}])[0].get("status") for s in sent_steps] == [None, "searching", "done"]
    d = log.stored()[0]["display"]
    assert [(i["id"], i["status"], i.get("progress")) for i in d["items"]] == [("a", "done", 1.0), ("b", "queued", None)]
    assert steps.sanitize(log.stored())[0]["display"] == d


def test_a_running_tool_streams_its_progress_list_through_the_dispatcher():
    """SPEC §312.5b: `tools.progress()` inside a tool reaches the step log (coalesced) and the final
    display is what `report(display=...)` set; the call's timings entry never carries the labels."""
    import asyncio
    from assist import orchestrator
    from assist.auth import Principal
    from assist.tools import REGISTRY, ServerTool, ToolContext, progress, report
    sent = []

    async def emit(m):
        sent.append(m)
    log = steps.StepLog("t1", emit)

    def pl(st):
        return {"type": "progress_list", "title": "Films", "items": [{"id": "a", "label": "Secret Title", "status": st}]}

    async def handler(ctx, args):
        await progress(pl("searching"))
        report(display=pl("done"))
        return "ok"
    REGISTRY["pl_demo"] = ServerTool("pl_demo", "demo", {"type": "object", "properties": {}}, handler, idempotency="natural")
    try:
        p = Principal(user_id="alice", scopes=("alice",), token_name="app", declared_scope="alice")
        ctx = ToolContext(principal=p, turn_id="t1")
        ctx.progress_cb = lambda cid, d: log.tool_progress(f"s0-{cid}", d)

        async def run():
            await log.tool_start("s0-c1", "pl_demo", {})
            cid, name, out, ok, ms, entry = await orchestrator._exec_tool(
                ctx, {"id": "c1", "function": {"name": "pl_demo", "arguments": "{}"}})
            disp = entry.pop("display", None)
            await log.tool_end(f"s0-{cid}", name, {}, ok, ms, display=disp)
            return entry
        entry = asyncio.run(run())
    finally:
        REGISTRY.pop("pl_demo", None)
    st = log.stored()[0]
    assert st["display"]["items"][0]["status"] == "done"
    assert any(m["step"].get("display", {}).get("items", [{}])[0].get("status") == "searching" for m in sent)
    assert "Secret Title" not in json.dumps(entry)
