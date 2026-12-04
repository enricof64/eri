# SPDX-License-Identifier: AGPL-3.0-only
"""LLM-quality audit 2026-12-04, Q4-1: a thinking model that spends max_tokens on the thought leaves `content` empty.
The thought (`reasoning_content`) holds a perfectly parsable draft: no caller may read it as the answer, so nothing
is written. One case per direct caller of this service, plus the request carries `enable_thinking:false` itself."""
import asyncio

import httpx
import pytest

from mem0api import conflicts, graph, journal

DRAFT_JSON = '{"pairs": [{"i": 0, "verdict": "conflict", "document_value": "9"}], "summary": "s", "entities": [{"name": "A"}]}'


class _Resp:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"choices": [{"finish_reason": "length",
                             "message": {"content": "", "reasoning_content": DRAFT_JSON + " 1: SAME"}}]}


@pytest.fixture
def sent(monkeypatch):
    bodies = []

    def post(url, headers=None, json=None, timeout=None):
        bodies.append(json)
        return _Resp()
    monkeypatch.setattr(graph.httpx, "post", post)
    monkeypatch.setattr(journal.httpx, "post", post)
    return bodies


def test_journal_analysis_ignores_the_thought(monkeypatch, sent):
    monkeypatch.setattr(journal, "llm_conf", lambda *a: ("http://llm/v1", "k", "m"))
    assert journal._diary_analyze("today I met Bob") == {}
    assert sent[-1]["chat_template_kwargs"] == {"enable_thinking": False}


def test_graph_extraction_ignores_the_thought(monkeypatch, sent):
    monkeypatch.setattr(graph, "llm_conf", lambda *a: ("http://llm/v1", "k", "m"))
    monkeypatch.setattr(graph, "assert_private_ok", lambda *a, **k: None)
    out = graph._llm_extract_graph_or_none("Alice met Bob")
    assert not (out or {}).get("entities")
    assert sent[-1]["chat_template_kwargs"] == {"enable_thinking": False}


def test_alias_gate_ignores_the_thought(monkeypatch, sent):
    monkeypatch.setattr(graph, "llm_conf", lambda *a: ("http://llm/v1", "k", "m"))
    assert graph._confirm_aliases_llm([("Maria", "Maria Rossi")]) == []


def test_conflict_adjudication_ignores_the_thought_and_says_no_thinking(monkeypatch):
    bodies, written = [], []

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            bodies.append(json)
            return _Resp()
    monkeypatch.setattr(httpx, "AsyncClient", Client)
    import mem0api.llm as llm_mod
    monkeypatch.setattr(llm_mod, "llm_conf", lambda *a: ("http://llm/v1", "k", "m"))
    monkeypatch.setattr(conflicts, "LLM_DELAY_S", 0)
    monkeypatch.setattr(conflicts, "LLM_DAILY", 10)
    conflicts._QUEUE[:] = [{"memory_id": "m1", "memory_text": "rent is 7", "doc_id": "d", "title": "Lease",
                            "snippet": "rent is 9", "kind": "amount", "document_value": "9", "document_raw": "9"}]
    asyncio.run(conflicts._drain(lambda mid, rows: written.append((mid, rows))))
    assert written == []                                     # the draft's «conflict» never became a conflict
    assert bodies[-1]["chat_template_kwargs"] == {"enable_thinking": False}
