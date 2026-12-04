# SPDX-License-Identifier: AGPL-3.0-only
"""LLM-quality audit 2026-12-04: Q4-1/2/3 (thinking is explicit, per model, with a floor that never shrinks),
N6 (the cloud reasoning list survives an interleaved stream), N11 (the non-stream step carries the budget)."""
import asyncio
import json

import httpx
import pytest
from brain_core import model_roles

from assist import config, http, job_models, llm, model_registry

HIGH = {"reasoning_effort": "high"}


@pytest.fixture(autouse=True)
def _clean():
    config.reset()
    model_registry.reset()
    yield
    config.reset()
    model_registry.reset()
    http.reset()
    llm.reset_admission()


# ── Q4-2: the thinking kwargs follow the model's own levels ────────────────────────────────────────────────
def test_clamp_never_sends_a_level_the_model_lacks():
    q4 = ("low", "high", "xhigh")
    assert model_roles.clamp_level("medium", q4) == "high"          # nearest NOT below: never an HTTP 500
    assert model_roles.clamp_level("low", q4) == "low"
    assert model_roles.clamp_level("xhigh", ("low", "high")) == "high"   # nothing above: the highest it has
    assert model_roles.clamp_level("nonsense", q4) == "high"
    assert model_roles.clamp_level("medium", ()) == "medium"


def test_thinking_kwargs_with_levels_send_the_effort_alone():
    q4 = ("low", "high", "xhigh")
    assert model_roles.thinking_kwargs("medium", q4) == {"reasoning_effort": "high"}
    assert model_roles.thinking_kwargs("xhigh", q4) == {"reasoning_effort": "xhigh"}
    assert model_roles.thinking_kwargs("off", q4) == {"enable_thinking": False}
    # without levels the Qwen3.x shape is untouched
    assert model_roles.thinking_kwargs("medium") == {"enable_thinking": True, "reasoning_effort": "medium"}
    assert model_roles.thinking_kwargs("xhigh") == {"enable_thinking": True, "reasoning_effort": "xhigh"}


def _qwen4_registry(monkeypatch, tmp_path):
    th = model_registry.parse_thinking({"preset": "qwen4"}, "t", "q4-batch")
    monkeypatch.setattr(llm, "model_registry_thinking", lambda m: th if m == "q4-batch" else {})
    monkeypatch.setenv("BATCH_MODEL", "q4-batch")
    config.reset()


def test_batch_role_on_qwen4_never_sends_medium(monkeypatch, tmp_path):
    _qwen4_registry(monkeypatch, tmp_path)
    assert llm.batch_thinking_kwargs("q4-batch", "medium") == {"reasoning_effort": "high"}
    assert llm.batch_thinking_kwargs("q4-batch", "xhigh") == {"reasoning_effort": "xhigh"}
    assert llm.batch_thinking_kwargs("q4-batch", "off") == {"enable_thinking": False}
    p = llm._payload([{"role": "user", "content": "x"}], None, "q4-batch", 800)
    assert p["chat_template_kwargs"] == {"enable_thinking": False}   # BATCH_THINKING default off, said explicitly


def test_unregistered_batch_model_uses_the_installers_levels(monkeypatch):
    monkeypatch.setenv("BATCH_THINKING_LEVELS", "low,high,xhigh")
    assert llm.batch_thinking_kwargs("some-alias", "medium") == {"reasoning_effort": "high"}
    monkeypatch.delenv("BATCH_THINKING_LEVELS")
    assert llm.batch_thinking_kwargs("some-alias", "medium") == {"enable_thinking": True, "reasoning_effort": "medium"}


# ── Q4-3: the floor of a level never shrinks as the level grows ────────────────────────────────────────────
def test_xhigh_floor_is_not_below_high():
    assert job_models.floor_for("xhigh") >= job_models.floor_for("high") > job_models.floor_for("medium")
    assert job_models.floor_for("low") < job_models.floor_for("medium")
    assert job_models.floor_for("unheard-of") >= job_models.floor_for("high")
    assert llm._THINK_FLOOR["xhigh"] >= llm._THINK_FLOOR["high"]


def test_an_api_model_keeps_its_xhigh_effort(monkeypatch):
    monkeypatch.setattr(llm, "_is_cloud", lambda m: True)
    monkeypatch.setattr(model_registry, "thinking_of", lambda m, reg=None: {"levels": {"xhigh": "m"}})
    p = {"temperature": 0.4}
    llm._cloud_reasoning("m", {"reasoning_effort": "xhigh"}, 100, p)
    assert p["reasoning_effort"] == "xhigh" and p["max_tokens"] >= 16384


# ── Q4-1: a structured job says «no thinking» itself ───────────────────────────────────────────────────────
def test_a_job_without_an_owner_choice_sends_thinking_off(monkeypatch):
    seen = {}

    async def fake_chat(messages, tools, model, max_tokens=None, timeout=None, **kw):
        seen.update(kw)
        return {"message": {"content": "ok"}}
    monkeypatch.setattr(llm, "chat", fake_chat)
    asyncio.run(job_models.chat("briefing", "plain-model", [], 600))
    assert seen["template_kwargs"] == {"enable_thinking": False}


# ── N6: reasoning, content, reasoning, tool call ───────────────────────────────────────────────────────────
def _sse(events):
    body = "".join("data: " + json.dumps(e) + "\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def test_interleaved_reasoning_does_not_crash_and_is_echoed(monkeypatch):
    monkeypatch.setattr(llm, "_is_cloud", lambda m: True)
    monkeypatch.setattr(llm, "_payload", lambda *a, **k: {"model": "m", "messages": []})
    evs = [{"choices": [{"delta": {"reasoning_content": "first thought "}}]},
           {"choices": [{"delta": {"content": "Let me check. "}}]},
           {"choices": [{"delta": {"reasoning_content": "second thought"}}]},
           {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "t", "arguments": "{}"}}]}}]},
           {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}]
    http.reset(httpx.MockTransport(lambda req: _sse(evs)))

    async def go():
        out = []
        async for ev in llm.chat_stream([{"role": "user", "content": "x"}], None, "m", 100):
            out.append(ev)
        return out
    out = asyncio.run(go())
    final = out[-1]["final"]
    assert final["content"] == "Let me check. "
    assert final["reasoning_content"] == "first thought second thought"      # what DeepSeek wants back
    assert final["tool_calls"][0]["function"]["name"] == "t"


# ── N11: the non-stream step carries the thinking budget ───────────────────────────────────────────────────
def test_non_stream_chat_sends_the_budget(monkeypatch):
    sent = {}

    def handler(req):
        sent.update(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"},
                                                      "finish_reason": "stop"}], "usage": {}})
    http.reset(httpx.MockTransport(handler))
    asyncio.run(llm.chat([{"role": "user", "content": "x"}], None, "m", 4000, template_kwargs=HIGH, think_budget=2000))
    assert sent["thinking_budget_tokens"] == 2000
    sent.clear()
    asyncio.run(llm.chat([{"role": "user", "content": "x"}], None, "m", 4000, template_kwargs=HIGH))
    assert "thinking_budget_tokens" not in sent                       # unchanged for every other caller
