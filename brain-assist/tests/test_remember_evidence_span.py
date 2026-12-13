# SPDX-License-Identifier: AGPL-3.0-only
"""`remember` accepts a quote that spans consecutive statements of one message, never a question."""
from assist.memory_end import user_evidence


def _turns(text):
    return [{"user": text}]


def test_quote_across_two_sentences_is_accepted():
    msg = "Next year I will probably move back to Italy. That is why I asked about the mortgage."
    ev = "I will probably move back to Italy. That is why I asked"
    assert user_evidence({"evidence": ev}, _turns(msg))


def test_single_sentence_still_accepted():
    assert user_evidence({"evidence": "move back to Italy"}, _turns("I will move back to Italy. Ok."))


def test_quote_touching_a_question_is_rejected():
    msg = "I live in Lyon. Should I sell the flat?"
    assert not user_evidence({"evidence": "I live in Lyon. Should I sell the flat"}, _turns(msg))
    assert not user_evidence({"evidence": "Should I sell the flat"}, _turns(msg))


def test_invented_quote_is_rejected():
    assert not user_evidence({"evidence": "I own a boat. I love it"}, _turns("I own a bike. I love it."))
