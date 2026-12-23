# SPDX-License-Identifier: MPL-2.0
"""The strict fuzzy fallback of the quote check, and the one-line observability of an extraction. Invented data only."""
from __future__ import annotations

import json
import logging

import pytest

from conftest import srv  # noqa: F401  (wires the brain_api package)
from brain_api import memory_extract as mx, memory_sql
from brain_api.memory_verify import verify

OBS = "2026-12-06"


def ok(source, evidence, text="alice has a fact"):
    return verify(text, evidence, source, OBS) is None


@pytest.mark.parametrize("source,evidence", [
    # curly apostrophe / dropped comma / changed capital / double spaces / NBSP: already folded by norm, exact path
    ("L’appartement de mia sorella è a Torino, vicino al parco", "L'appartement de mia sorella e a Torino vicino al parco"),
    ("Ieri, dopo il lavoro,  ho comprato   un divano", "ieri dopo il lavoro ho comprato un divano"),
    ("Mon frère habite à Lyon depuis trois ans", "Mon frere habite a Lyon depuis trois ans"),
    # one word dropped by the model, or one word mistyped: the strict fuzzy path
    ("Domani mattina devo portare la macchina dal meccanico di Giulia", "domani mattina devo portare macchina dal meccanico di Giulia"),
    ("I really want to repaint the kitchen in light green next spring", "I want to repaint the kitchen in light green next spring"),
    ("Nous allons passer les vacances chez ma tante a Nantes en aout", "Nous allons passer les vacnaces chez ma tante a Nantes en aout"),
    ("My sister Maria moved to Leeds last autumn for a new job", "My sister Maria moved to Leeds last autumn for a really new job"),
])
def test_untidy_but_real_quotes_are_accepted(source, evidence):
    assert ok(source, evidence)


@pytest.mark.parametrize("source,evidence", [
    # an invented sentence
    ("I went to the market and bought apples with my neighbour", "I adopted a cat from the shelter with my neighbour"),
    # a paraphrase: many words changed
    ("I work as a nurse at the city hospital every weekend", "My job is being a nurse in the hospital of the town on weekends"),
    # two words dropped
    ("Il dentista di Marco e in via Roma al numero quindici", "dentista di Marco in via Roma numero quindici"),
    # a negation dropped or added: the meaning flips
    ("I do not want to move to Paris before the summer ends", "I do want to move to Paris before the summer ends"),
    ("Io non voglio cambiare lavoro prima della fine dell anno", "Io voglio cambiare lavoro prima della fine dell anno"),
    # a different word, not a typo
    ("I have a dog called Pixel who loves the garden a lot", "I have a cat called Pixel who loves the garden a lot"),
    # a changed number inside the quote
    ("The wifi code of the flat is 12 digits long and printed", "The wifi code of the flat is 14 digits long and printed"),
    # a short quote must stay exact
    ("I like green tea", "I like black tea"),
])
def test_invented_paraphrased_or_flipped_quotes_stay_rejected(source, evidence):
    assert not ok(source, evidence)


def test_the_assistants_words_never_make_a_quote():
    from brain_api.memory_verify import user_text
    msgs = [{"role": "user", "content": "Any ideas for dinner tonight?"},
            {"role": "assistant", "content": "You could try the lemon pasta with garlic and basil tonight"}]
    assert verify("alice likes lemon pasta", "You could try the lemon pasta with garlic and basil tonight", user_text(msgs), OBS)
    # one word off from the assistant's sentence is still not the person's
    assert verify("alice likes lemon pasta", "You could try lemon pasta with garlic and basil tonight", user_text(msgs), OBS)


def test_fuzzy_quote_still_faces_the_number_and_date_checks():
    src = "Il dentista di Marco costava circa 480 euro alla fine dell anno"
    assert verify("dentista 840 euro", "Il dentista di Marco costava circa 480 euro fine dell anno", src, OBS)   # fabricated number
    assert verify("dentista 480 euro", "Il dentista di Marco costava circa 480 euro fine dell anno", src, OBS) is None
    assert verify("dentista on 2031-03-04", "Il dentista di Marco costava circa 480 euro fine dell anno", src, OBS)


def _llm(*ops):
    return lambda s, u: json.dumps({"operations": list(ops)})


def test_one_info_line_per_extraction_with_counts_and_no_text(monkeypatch, caplog):
    monkeypatch.setattr(memory_sql, "search", lambda q, **k: {"results": []})
    monkeypatch.setattr(memory_sql, "add", lambda msgs, **k: {"results": [{"id": "n1", "memory": msgs[0]["content"], "event": "ADD"}]})
    secret = "my invented cousin Zelda lives in Atlantis since 2020"
    before = mx.stats_snapshot()
    with caplog.at_level(logging.INFO, logger="brain_api.extract"):
        mx.extract([{"role": "user", "content": secret}], user_id="alice", llm=_llm(
            {"op": "ADD", "text": "alice has a cousin Zelda in Atlantis", "evidence": secret},
            {"op": "ADD", "text": "alice owns a boat", "evidence": "I own a boat that is quite big"},
            {"op": "NONE"}))
    lines = [r.getMessage() for r in caplog.records if r.name == "brain_api.extract" and r.getMessage().startswith("extract: returned")]
    assert len(lines) == 1
    assert "Zelda" not in lines[0] and "Atlantis" not in lines[0] and "boat" not in lines[0]
    assert "'ADD': 2" in lines[0] and "'NONE': 1" in lines[0] and "dropped=1" in lines[0] and "failure=none" in lines[0]
    after = mx.stats_snapshot()
    assert after["runs"]["total"] == before["runs"].get("total", 0) + 1
    assert after["dropped"]["evidence is not a quote of the person's words"] == \
        before["dropped"].get("evidence is not a quote of the person's words", 0) + 1


def test_an_empty_answer_and_failures_are_logged_too(monkeypatch, caplog):
    monkeypatch.setattr(memory_sql, "search", lambda q, **k: {"results": []})
    with caplog.at_level(logging.INFO, logger="brain_api.extract"):
        mx.extract("I like tea in the morning", user_id="alice", llm=_llm())
        mx.extract("I like tea in the morning", user_id="alice", llm=lambda s, u: "not json at all")
        mx.extract("I like tea in the morning", user_id="alice", llm=lambda s, u: 1 / 0)
    msgs = [r.getMessage() for r in caplog.records if r.getMessage().startswith("extract: returned")]
    assert len(msgs) == 3
    assert "returned={}" in msgs[0] and "failure=none" in msgs[0]
    assert "failure=parse" in msgs[1] and "failure=model" in msgs[2]


def test_an_apostrophe_folded_differently_is_the_same_quote():
    assert ok("My flat’s rent is 640 a month and it is fine", "My flats rent is 640 a month", "alice pays 640 a month")


def test_the_messy_cases_of_the_evaluation_set_are_recalled_in_full():
    import importlib.util
    import sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("memory_eval_messy", Path(__file__).resolve().parents[1] / "eval" / "memory_eval.py")
    me = importlib.util.module_from_spec(spec)
    sys.modules["memory_eval_messy"] = me
    spec.loader.exec_module(me)
    res = me.evaluate(me.scripted, 1)
    ids = [c["id"] for c in me.CASES if c.get("messy")]
    assert len(ids) == 10
    got = sum(r["recall"] for i in ids for r in res["ours"][i])
    assert got == sum(r["gold"] for i in ids for r in res["ours"][i]) and not sum(r["hallucinated"] for i in ids for r in res["ours"][i])
