# SPDX-License-Identifier: AGPL-3.0-only
"""LLM-quality audit 2026-12-04, Q4-1 / case 25-26: a thinking model that spends max_tokens on the thought leaves
`content` empty and `reasoning_content` holding a parsable draft. brain-assist's own callers never read it as the answer
and ask for «no thinking» themselves."""
import asyncio
import json

import pytest

from assist import llm, memory_end, messaging_digest, job_models
from assist.errors import ApiError
from assist.feedback import diagnose
from assist.history import service as history_service
from assist.matrix import monica_sync
from assist.orchestration import loop
from assist.proactive import engine as proactive

DRAFT = json.dumps({"facts": [{"text": "Alice earns 5000 euros", "about": "contact", "category": "ok"}],
                    "what_went_wrong": "x", "cause": "y", "summary": "z", "title": "A title from the thought"})
THOUGHT_ONLY = {"message": {"content": "", "reasoning_content": DRAFT}, "usage": {}, "finish_reason": "length", "ms": 1}


@pytest.fixture
def chat(monkeypatch):
    sent = []

    async def fake(messages, tools, model, max_tokens=None, timeout=None, **kw):
        sent.append(kw)
        return THOUGHT_ONLY
    monkeypatch.setattr(llm, "chat", fake)
    return sent


def test_matrix_fact_classifier_gets_no_facts(chat):
    assert asyncio.run(monica_sync.classify_batch("Bob", "Bob: hello")) == []
    assert chat[-1]["template_kwargs"] == {"enable_thinking": False}


def test_message_digest_gets_nothing(chat):
    out = asyncio.run(messaging_digest._extract("Bob", "Bob: see you friday", "m", 1_700_000_000_000))
    assert not out
    assert chat[-1]["template_kwargs"] == {"enable_thinking": False}


def test_feedback_diagnosis_finds_no_verdict(chat):
    with pytest.raises(ApiError):
        asyncio.run(diagnose.run({"turn_id": "t", "question": "q", "answer": "a"}))
    assert "template_kwargs" not in chat[-1]          # the deep alias keeps its own thinking


def test_title_is_not_the_first_line_of_the_thought():
    assert history_service._llm_text(THOUGHT_ONLY) == ""


def test_end_of_conversation_memory_extracts_nothing_from_the_thought():
    assert memory_end._pick_content(THOUGHT_ONLY["message"]) == ""
    assert memory_end.parse(memory_end._pick_content(THOUGHT_ONLY["message"]))["facts"] == []


def test_proactive_card_is_empty(monkeypatch):
    async def fake_job_chat(job, model, messages, max_tokens, timeout=None, **kw):
        return THOUGHT_ONLY
    monkeypatch.setattr(job_models, "chat", fake_job_chat)
    text, _usage = asyncio.run(proactive._llm([{"role": "user", "content": "x"}], 100, None))
    assert text == ""


# ── case 26: the summary step after a cut ────────────────────────────────────────────────────────────────
def test_summary_step_never_shows_the_draft_of_the_thought(monkeypatch):
    seen = {}

    async def fake(messages, tools, model, max_tokens=None, timeout=None, **kw):
        seen.update(kw)
        return THOUGHT_ONLY
    monkeypatch.setattr(llm, "chat", fake)
    st = type("St", (), {})()
    st.messages = [{"role": "user", "content": "q"}]
    st.timings = {"tools": [{"name": "ask_brain", "ok": True}]}
    shown = []

    async def on_delta(d):
        shown.append(d)
    text = asyncio.run(loop._summary_step(st, on_delta))
    assert "A title from the thought" not in text and "5000" not in text
    assert text.startswith(("I could not put an answer together", "Non sono riuscito"))
    assert "ask_brain: ok" in text and shown == []
    assert st.timings["summary_step"] == "failed" and seen["template_kwargs"] == {"enable_thinking": False}
