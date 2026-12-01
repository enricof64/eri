# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §696: a thinking budget for the LOCAL model, sent as `thinking_budget_tokens` on a streamed step.
Off by default (THINKING_BUDGET_TOKENS=0): the request is the one it always was."""
import asyncio
import json

import pytest

from assist import config, llm, model_registry
from conftest import bearer

HIGH = {"reasoning_effort": "high"}
PARAMS = {"model": "one-model", "off": {"enable_thinking": False},
          "levels": {"low": {"reasoning_effort": "low"}, "high": {"reasoning_effort": "xhigh"}},
          "default_level": "high"}


@pytest.fixture(autouse=True)
def _clean():
    config.reset()
    model_registry.reset()
    yield
    config.reset()
    model_registry.reset()
    llm.reset_admission()


def _stream(fake, budget, max_tokens=4000, kwargs=HIGH, model="m"):
    async def go():
        evs = []
        async for ev in llm.chat_stream([{"role": "user", "content": "hi"}], None, model, max_tokens,
                                        template_kwargs=kwargs, think_budget=budget):
            evs.append(ev)
        return evs
    return asyncio.run(go())


def _thought(fake, chunks, answer="Done."):
    fake.llm_queue.append({"choices": [{"message": {"role": "assistant", "content": answer,
                                                    "reasoning_content": "x" * (9 * chunks)},
                                        "finish_reason": "stop"}], "usage": {}})


def test_budget_never_exceeds_the_room_left_for_the_answer():
    assert llm.think_budget_for("m", HIGH, 4000, 8000) == 4000 - llm.THINK_ANSWER_RESERVE
    assert llm.think_budget_for("m", HIGH, 4000, 2000) == 2000


def test_no_budget_when_off_or_too_small_or_thinking_is_off():
    assert llm.think_budget_for("m", HIGH, 4000, 0) == 0
    assert llm.think_budget_for("m", HIGH, 1200, 2000) == 0          # nothing left worth a budget
    assert llm.think_budget_for("m", {"enable_thinking": False}, 4000, 2000) == 0
    assert llm.think_budget_for("m", None, 4000, 2000) == 0          # plain model, not a thinking alias


def test_a_paid_model_is_never_given_a_budget(monkeypatch):
    monkeypatch.setattr(llm, "_is_cloud", lambda m: True)
    assert llm.think_budget_for("claude", HIGH, 16000, 2000) == 0


def test_request_carries_the_budget_only_when_asked(fake):
    _thought(fake, 3)
    _stream(fake, 0)
    assert "thinking_budget_tokens" not in fake.llm_requests[-1]
    _thought(fake, 3)
    _stream(fake, 2000)
    assert fake.llm_requests[-1]["thinking_budget_tokens"] == 2000
    assert fake.llm_requests[-1]["chat_template_kwargs"] == HIGH   # the reasoning level is untouched


def test_non_streamed_payload_never_has_it():
    p = llm._payload([{"role": "user", "content": "hi"}], None, "m", 4000, stream=False, template_kwargs=HIGH)
    assert "thinking_budget_tokens" not in p


def test_final_event_says_the_budget_was_reached(fake):
    _thought(fake, 300)
    evs = _stream(fake, 300, max_tokens=2000)
    assert evs[-1]["thinking_budget"] >= 298
    assert evs[-1]["final"]["content"] == "Done."


def test_final_event_is_silent_when_the_model_finished_in_time(fake):
    _thought(fake, 20)
    evs = _stream(fake, 300, max_tokens=2000)
    assert "thinking_budget" not in evs[-1]


# --- through the turn loop ----------------------------------------------------

@pytest.fixture
def turn(client, fake, monkeypatch, tmp_path):
    from test_code import code_env  # noqa: F401
    monkeypatch.setenv("ASSIST_MODEL", "base-nothink")
    monkeypatch.setenv("MODEL_REGISTRY_FILE", "")
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
    monkeypatch.setenv("ASSIST_REASONING_PARAMS", json.dumps(PARAMS))
    fake.add_token("sbmcp_tb", "erin", ["erin"])

    def run(**env):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        config.reset()
        model_registry.reset()
        body = {"model": "eri", "stream": True, "thinking": True,
                "messages": [{"role": "user", "content": "ciao"}]}
        _thought(fake, 300)
        with client.stream("POST", "/v1/chat/completions", headers=bearer("sbmcp_tb"), json=body) as r:
            r.read()
        assert r.status_code == 200
        return fake.llm_requests[-1]
    return run


def test_default_turn_is_unchanged(turn):
    assert "thinking_budget_tokens" not in turn()


def test_turn_with_the_flag_sends_the_budget(turn):
    req = turn(THINKING_BUDGET_TOKENS="2500")
    assert req["thinking_budget_tokens"] == 2500
    assert req["chat_template_kwargs"] == {"reasoning_effort": "xhigh"}


def test_turn_without_thinking_gets_no_budget(client, fake, monkeypatch, tmp_path):
    monkeypatch.setenv("THINKING_BUDGET_TOKENS", "2500")
    monkeypatch.setenv("MODEL_REGISTRY_FILE", "")
    config.reset()
    fake.add_token("sbmcp_tb", "erin", ["erin"])
    with client.stream("POST", "/v1/chat/completions", headers=bearer("sbmcp_tb"), json={
            "model": "eri", "stream": True, "messages": [{"role": "user", "content": "ciao"}]}) as r:
        r.read()
    assert "thinking_budget_tokens" not in fake.llm_requests[-1]


def test_a_cut_is_traced_in_the_turn_timings(turn):
    from assist import orchestrator
    turn(THINKING_BUDGET_TOKENS="256")                  # 300 reasoning chunks reach a 256 budget
    sess = next(iter(orchestrator.SESSIONS.values()))
    t = sess.last_timings
    assert t["thinking_budget"] >= 254
    assert t["llm"][0]["thinking_budget"] == t["thinking_budget"]
