# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §142: ERI Chat and the model's real context — the window minus a
safety margin, a context-exceeded answer recognized (also mid-stream), one
shrink-and-retry per turn, never the same request again, a clear message."""
import asyncio
import json

import httpx
import pytest

from assist import context, http, llm
from assist.errors import ApiError
from test_context import A, say, users  # noqa: F401 - fixture

TOO_BIG = ('{"error":{"message":"litellm.ContextWindowExceededError: OpenAIException - request (150000 tokens) '
           'exceeds the available context size (131072 tokens), try increasing it","code":"400"}}')
KV_FULL = "litellm.APIConnectionError: APIConnectionError: OpenAIException - Context size has been exceeded."


def test_window_is_the_backend_ctx_minus_the_margin(monkeypatch):
    monkeypatch.setenv("CONTEXT_WINDOWS", "eri-nothink=131072")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS", "0")
    monkeypatch.setenv("CONTEXT_MARGIN", "0.15")
    assert asyncio.run(context.window_for("eri-nothink")) == (111411, "env+margin")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS", "100000")
    assert asyncio.run(context.window_for("eri-nothink")) == (85000, "env+cap+margin")
    monkeypatch.setenv("CONTEXT_MARGIN", "0")
    assert asyncio.run(context.window_for("eri-nothink")) == (100000, "env+cap")


def test_margin_values(monkeypatch):
    for raw, want in (("", 0.15), ("20", 0.2), ("0.1", 0.1), ("x", 0.15), ("0.9", 0.5), ("-1", 0.0)):
        monkeypatch.setenv("CONTEXT_MARGIN", raw)
        assert context.margin() == want, raw


def test_context_exceeded_answers_are_recognized():
    assert context.is_context_exceeded(TOO_BIG) and context.is_context_exceeded(KV_FULL)
    assert context.is_kv_full(KV_FULL) and not context.is_kv_full(TOO_BIG)
    assert context.exceeded_tokens(TOO_BIG) == 150000 and context.exceeded_tokens(KV_FULL) == 0
    assert not context.is_context_exceeded("LiteLLM HTTP 429: rate limit")


def test_shrink_turn_cuts_this_turns_tool_results_and_images():
    old_tool = {"role": "tool", "tool_call_id": "a", "content": "o" * 9000}
    msgs = [{"role": "system", "content": "s"}, old_tool,
            {"role": "user", "content": [{"type": "text", "text": "guarda"},
                                         {"type": "image_url", "image_url": {"url": "data:,x"}}]},
            {"role": "assistant", "content": "", "tool_calls": []},
            {"role": "tool", "tool_call_id": "b", "content": "n" * 9000}]
    assert context.shrink_turn(msgs, 2)
    assert msgs[1] is old_tool                      # before this turn: untouched
    assert msgs[2]["content"].startswith("guarda") and "immagine tolta" in msgs[2]["content"]
    assert len(msgs[4]["content"]) <= context.SHRUNK_TOOL_CHARS and "caratteri tolti" in msgs[4]["content"]
    assert not context.shrink_turn(msgs, 2)          # nothing left to cut


def _error_transport(status: int, body: str):
    return httpx.MockTransport(lambda req: httpx.Response(status, content=body.encode()))


def test_http_errors_get_the_context_code(fake):
    http.reset(_error_transport(400, TOO_BIG))
    with pytest.raises(ApiError) as e:
        asyncio.run(llm.chat([{"role": "user", "content": "x"}], None, "eri-nothink"))
    assert e.value.code == "llm.context"
    http.reset(_error_transport(500, "boom"))
    with pytest.raises(ApiError) as e:
        asyncio.run(llm.chat([{"role": "user", "content": "x"}], None, "eri-nothink"))
    assert e.value.code == "llm.error"


def test_a_mid_stream_error_is_an_error_not_an_empty_answer(fake):
    sse = ('data: {"choices":[{"delta":{"content":""}}]}\n\n'
           f'data: {json.dumps({"error": {"message": KV_FULL, "code": "500"}})}\n\n').encode()
    http.reset(httpx.MockTransport(lambda req: httpx.Response(
        200, content=sse, headers={"content-type": "text/event-stream"})))

    async def go():
        async for _ in llm.chat_stream([{"role": "user", "content": "x"}], None, "eri-nothink"):
            pass

    with pytest.raises(ApiError) as e:
        asyncio.run(go())
    assert e.value.code == "llm.context" and "Context size" in e.value.message


def _refuse(fake, times: int):
    """The first `times` chat completions answer «too big», then the fake LiteLLM."""
    n = {"refused": 0, "chat": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "llm" and req.url.path == "/v1/chat/completions":
            n["chat"] += 1
            if n["refused"] < times:
                n["refused"] += 1
                return httpx.Response(400, content=TOO_BIG.encode())
        return fake.handler(req)

    http.reset(httpx.MockTransport(handler))
    return n


def test_tool_results_of_the_turn_are_cut_and_the_step_may_run_again(monkeypatch):
    from types import SimpleNamespace
    from assist import orchestrator
    big = "r" * 50000
    st = SimpleNamespace(context_retried=False, model="eri-nothink", tools=[], user_index=1, timings={},
                         step=2, ctx_window=111411, binding=None, ctx=SimpleNamespace(session=None),
                         messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
                                   {"role": "assistant", "content": "", "tool_calls": []},
                                   {"role": "tool", "tool_call_id": "a", "content": big}])
    e = ApiError(502, "llm.context", "LiteLLM HTTP 400: " + TOO_BIG)
    assert asyncio.run(orchestrator._context_retry(st, e)) is True
    assert len(st.messages[3]["content"]) <= context.SHRUNK_TOOL_CHARS
    assert st.timings["context_retry"] == {"real_tokens": 150000, "shrunk": True, "condensed": False}
    # once per turn
    assert asyncio.run(orchestrator._context_retry(st, e)) is False

    # a full shared KV cache with nothing to cut: one retry after a pause
    monkeypatch.setattr(orchestrator, "CONTEXT_KV_WAIT_S", 0)
    st2 = SimpleNamespace(**{**st.__dict__, "context_retried": False, "timings": {},
                             "messages": st.messages[:2]})
    assert asyncio.run(orchestrator._context_retry(st2, ApiError(502, "llm.context", KV_FULL))) is True


def test_earlier_turns_condensed_then_the_step_retried(client, users):  # noqa: F811
    d = say(client, users, "primo: la pasta è da 500 g")
    d = say(client, users, "secondo", session_id=d["session_id"], conversation_id=d["conversation_id"])
    n = _refuse(users, 1)
    # queued: the condensation, then the answer of the retried step
    d = say(client, users, "terzo", pre=["- pasta da 500 g"], reply="Eccomi.",
            session_id=d["session_id"], conversation_id=d["conversation_id"])
    assert d["text"] == "Eccomi."
    assert n["chat"] == 3                           # refused step, condensation, the step again
    assert d["timings"]["context_retry"] == {"real_tokens": 150000, "shrunk": False, "condensed": True}


def test_nothing_to_cut_ends_the_turn_with_a_clear_message(client, users):  # noqa: F811
    n = _refuse(users, 99)
    r = client.post("/v1/assist", json={"text": "ciao"}, headers=A)
    assert r.status_code == 502
    assert "/compatta" in json.dumps(r.json(), ensure_ascii=False)
    assert n["chat"] == 1                           # the same request is never sent again


def test_refused_again_after_shrinking_no_loop(client, users):  # noqa: F811
    d = say(client, users, "primo")
    n = _refuse(users, 99)
    r = client.post("/v1/assist", json={"text": "secondo", "session_id": d["session_id"],
                                        "conversation_id": d["conversation_id"]}, headers=A)
    assert r.status_code == 502
    assert "/compatta" in json.dumps(r.json(), ensure_ascii=False)
    assert n["chat"] == 2                           # the step and the condensation attempt, once each
