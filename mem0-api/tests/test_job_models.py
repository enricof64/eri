# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC 840: the owner's model and thinking for a background job reach mem0-api's LLM calls; none chosen = unchanged."""

import pytest

from brain_core import job_models as jm
from mem0api import graph, journal


class _Resp:
    status_code = 200

    def __init__(self, content):
        self._c = content

    def raise_for_status(self):
        pass

    def json(self):
        return {"choices": [{"message": {"content": self._c, "reasoning_content": "SAME the thought says SAME"}}]}


@pytest.fixture
def posted(monkeypatch):
    sent = []

    def post(url, headers=None, json=None, timeout=None):
        sent.append({"body": json, "timeout": timeout})
        return _Resp('{"summary": "s", "mood": "ok"}')

    monkeypatch.setattr(journal.httpx, "post", post)
    monkeypatch.setattr(graph.httpx, "post", post)
    monkeypatch.setattr(journal, "llm_conf", lambda *a: ("http://llm/v1", "k", "own-model"))
    monkeypatch.setattr(graph, "llm_conf", lambda *a: ("http://llm/v1", "k", "own-model"))
    return sent


def test_without_a_choice_the_call_is_what_it_was(posted, monkeypatch):
    monkeypatch.setattr(journal, "job_choice", lambda job: jm.Choice())
    journal._diary_analyze("today I walked")
    b = posted[0]["body"]
    assert b["model"] == "own-model" and b["chat_template_kwargs"] == {"enable_thinking": False} and b["max_tokens"] == 700
    assert posted[0]["timeout"] == 90


def test_a_choice_replaces_model_and_thinking_and_the_thought_is_never_the_answer(posted, monkeypatch):
    asked = []
    choice = jm.Choice("chosen", {"chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "high"}}, 16384, True, "stored")
    monkeypatch.setattr(journal, "job_choice", lambda job: asked.append(job) or choice)
    journal._diary_analyze("today I walked")
    b = posted[0]["body"]
    assert asked == ["journal_analysis"] and b["model"] == "chosen" and b["max_tokens"] == 16384
    assert b["chat_template_kwargs"] == {"enable_thinking": True, "reasoning_effort": "high"} and posted[0]["timeout"] == 300


def test_alias_gate_ignores_reasoning_content(monkeypatch):
    def post(url, headers=None, json=None, timeout=None):
        return type("R", (), {"raise_for_status": lambda s: None,
                              "json": lambda s: {"choices": [{"message": {"content": "", "reasoning_content": "1: SAME"}}]}})()
    monkeypatch.setattr(graph.httpx, "post", post)
    monkeypatch.setattr(graph, "llm_conf", lambda *a: ("http://llm/v1", "k", "own-model"))
    monkeypatch.setattr(graph, "job_choice", lambda job: jm.Choice("c", {}, 8192, True, "stored"))
    assert graph._confirm_aliases_llm([("Maria", "Maria Rossi")]) == []          # thinking on: content only
    monkeypatch.setattr(graph, "job_choice", lambda job: jm.Choice())
    # the thought is never the answer, with or without a stored choice (brain_core.llm_text.completion_text)
    assert graph._confirm_aliases_llm([("Maria", "Maria Rossi")]) == []
