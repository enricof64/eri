# SPDX-License-Identifier: AGPL-3.0-only
"""Tool-call robustness (harness review 2026-10-13, B1): unusable arguments
are answered with an error, never run with `{}`; a step cut by max_tokens
gets more room on the next one. Fictional data only."""
import asyncio
import json

import pytest

from assist import config, llm, orchestrator
from conftest import bearer

H = bearer("sbmcp_alice")
TASKS = [{"id": 7, "title": "Water the plants", "priority": 1}]


@pytest.fixture
def alice(fake, monkeypatch, mem_tasks):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"}]
    fake.task_store = mem_tasks(TASKS)
    monkeypatch.setenv("MAX_STEPS", "8")
    # the artifact tool (offered by default) has its own, larger floor
    monkeypatch.setenv("ARTIFACT_MAX_TOKENS", "600")
    config.reset()
    yield fake
    config.reset()


def _raw(fake, calls, content="", finish=None):
    """Queue an LLM reply whose tool calls carry RAW argument strings."""
    msg = {"role": "assistant", "content": content,
           "tool_calls": [{"id": f"call_{i}", "type": "function",
                           "function": {"name": n, "arguments": a}}
                          for i, (n, a) in enumerate(calls)]}
    ch = {"message": msg}
    if finish:
        ch["finish_reason"] = finish
    fake.llm_queue.append({"choices": [ch], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})


def _text(fake, content, finish=None):
    ch = {"message": {"role": "assistant", "content": content}}
    if finish:
        ch["finish_reason"] = finish
    fake.llm_queue.append({"choices": [ch], "usage": {}})


def _tasks_calls(fake):
    return fake.task_store.list_calls


def _tool_msgs(body):
    return [m for m in body["messages"] if m["role"] == "tool"]


# ── units ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,args,why", [
    ('{"a": 1}', {"a": 1}, None),
    ("", {}, None),
    (None, {}, None),
    ("null", {}, None),
    ({"a": 2}, {"a": 2}, None),
    ('{"title": "Water the pl', {}, "not_json"),
    ("[1, 2]", {}, "not_object"),
    ('"text"', {}, "not_object"),
])
def test_parse_args(raw, args, why):
    assert orchestrator._parse_args({"function": {"name": "x", "arguments": raw}}) == (args, why)


def test_args_error_is_structured():
    d = json.loads(orchestrator._args_error_text("task_add", "not_json", True))
    assert d["ok"] is False and d["error"] == "invalid_arguments"
    assert d["executed"] is False and d["truncated"] is True and d["tool"] == "task_add"


def test_max_tokens_floor_with_tools(fake, monkeypatch):
    tools = [{"type": "function", "function": {"name": "task_list"}}]
    s = config.settings()
    assert orchestrator._max_tokens(s.model_default, None) == 1024       # N3: was 350, cut a 400-word mail
    assert orchestrator._max_tokens(s.model_default, tools) == 2048
    assert orchestrator._max_tokens(s.model_default, tools, floor=3000) == 3000
    monkeypatch.setenv("LLM_MAX_TOKENS_TOOLS", "1500")
    monkeypatch.setenv("LLM_MAX_TOKENS", "200")
    config.reset()
    s = config.settings()
    assert orchestrator._max_tokens(s.model_default, tools) == 1500
    assert orchestrator._max_tokens(s.model_default, None) == 200
    config.reset()


def test_stream_reports_finish_reason(fake):
    _text(fake, "Una risposta tagl", finish="length")

    async def go():
        evs = [ev async for ev in llm.chat_stream([{"role": "user", "content": "x"}], None, "m")]
        return evs[-1]
    final = asyncio.run(go())
    assert final["finish_reason"] == "length"
    assert final["final"]["content"] == "Una risposta tagl"


def test_chat_reports_finish_reason(fake):
    _text(fake, "ok", finish="stop")
    res = asyncio.run(llm.chat([{"role": "user", "content": "x"}], None, "m"))
    assert res["finish_reason"] == "stop"


# ── turns ───────────────────────────────────────────────────────────────────

def test_invalid_args_are_not_run_and_the_model_retries(client, alice):
    _raw(alice, [("task_list", '{"project": "ho')])
    _raw(alice, [("task_list", "{}")])
    _text(alice, "One task: water the plants.")
    r = client.post("/v1/assist", json={"text": "hello there"}, headers=H)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["text"].startswith("One task")
    assert len(_tasks_calls(alice)) == 1          # only the retry ran
    second = alice.llm_requests[1]
    err = json.loads(_tool_msgs(second)[-1]["content"])
    assert err["error"] == "invalid_arguments" and err["executed"] is False
    assert err["truncated"] is False
    # the broken string is never sent back to the provider
    sent = [c["function"]["arguments"] for m in second["messages"] if m["role"] == "assistant"
            for c in m.get("tool_calls") or []]
    assert sent == ["{}"]
    tool = [s for s in d["steps"] if s["kind"] == "tool"][0]
    assert tool["status"] == "error"
    assert d["timings"]["tools"][0]["err"] == "args.invalid"


def test_truncated_step_raises_max_tokens_and_tells_the_model(client, alice):
    _raw(alice, [("task_list", '{"project": "ho')], finish="length")
    _text(alice, "Fatto.")
    d = client.post("/v1/assist", json={"text": "hello there"}, headers=H).json()
    assert d["text"] == "Fatto."
    assert not _tasks_calls(alice)
    first, second = alice.llm_requests[0], alice.llm_requests[1]
    assert first["max_tokens"] == 2048 and first.get("tools")
    assert second["max_tokens"] == 4096
    err = json.loads(_tool_msgs(second)[-1]["content"])
    assert err["truncated"] is True and "cut by the token limit" in err["message"]
    assert d["timings"]["truncated"] == 1
    assert d["timings"]["llm"][0]["finish_reason"] == "length"
    assert d["timings"]["tools"][0]["err"] == "args.truncated"


def test_valid_calls_in_the_same_step_still_run(client, alice):
    _raw(alice, [("task_list", "{}"), ("task_list", '{"x":')], finish="length")
    _text(alice, "Ok.")
    client.post("/v1/assist", json={"text": "hello there"}, headers=H)
    assert len(_tasks_calls(alice)) == 1
    outs = _tool_msgs(alice.llm_requests[1])
    assert "Water the plants" in outs[0]["content"]
    assert json.loads(outs[1]["content"])["error"] == "invalid_arguments"


def test_retry_budget_is_capped(client, alice, monkeypatch):
    monkeypatch.setenv("LLM_MAX_TOKENS_RETRY_CAP", "3000")
    config.reset()
    _raw(alice, [("task_list", '{"a')], finish="length")
    _raw(alice, [("task_list", '{"a')], finish="length")
    _text(alice, "Ok.")
    client.post("/v1/assist", json={"text": "hello there"}, headers=H)
    assert [b["max_tokens"] for b in alice.llm_requests] == [2048, 3000, 3000]


def test_truncated_text_answer_is_flagged(client, alice, monkeypatch):
    monkeypatch.setenv("LLM_CONTINUE_MAX", "0")           # no continuation: the person is told it was cut (N3)
    _text(alice, "Una risposta lunga che si interromp", finish="length")
    d = client.post("/v1/assist", json={"text": "racconta"}, headers=H).json()
    assert d["text"].startswith("Una risposta")
    assert "cut off" in d["text"] and d["timings"]["cut_notice"] == 1
    assert d["timings"]["truncated"] == 1


def test_truncated_text_answer_is_continued(client, alice):
    _text(alice, "A long answer that stops mid-sen", finish="length")
    _text(alice, "tence and ends here.")
    d = client.post("/v1/assist", json={"text": "tell me"}, headers=H).json()
    assert d["text"] == "A long answer that stops mid-sentence and ends here."      # no hole, no duplicate
    assert d["timings"]["continued"] == 1 and "cut_notice" not in d["timings"]
    second = alice.llm_requests[1]["messages"]
    assert second[-2] == {"role": "assistant", "content": "A long answer that stops mid-sen"}
    assert "cut off by the length limit" in second[-1]["content"]
