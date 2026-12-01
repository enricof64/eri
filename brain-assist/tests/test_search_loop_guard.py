# SPDX-License-Identifier: AGPL-3.0-only
"""Loop guard for the Brain's search tools (2026-12-01): a model that picked the wrong search
tool repeated it 21 times until the step limit. Same words = same search; the family has a cap."""
from assist import steps


def _g(**kw):
    return steps.LoopGuard(**kw)


def test_same_words_different_order_is_the_same_search():
    assert steps.search_key({"query": "Alice pizzeria order", "limit": 5}) == \
        steps.search_key({"query": "order, PIZZERIA alice", "limit": 20})
    assert steps.search_key({"query": "alice", "source": "mail"}) != steps.search_key({"query": "alice"})


def test_two_repeats_flag_with_note_naming_the_other_tool_then_blocked():
    g = _g()
    assert g.observe("search_documents", {"query": "alice pizza"}, "none") is None
    assert g.observe("search_documents", {"query": "Pizza Alice"}, "none") is None
    n = g.observe("search_documents", {"query": "alice pizza!"}, "none")
    assert n == 3
    note = steps.loop_note("search_documents")
    assert "search_memories" in note and "Do not search again" in note
    assert g.blocked("search_documents")          # the 4th call is not executed
    assert not g.blocked("search_memories")


def test_search_family_cap_blocks_every_search_tool():
    g = _g(search_cap=4)
    tools = ["search_memories", "search_documents"] * 2
    out = [g.observe(t, {"query": f"different query {i} {t}"}, f"r{i}") for i, t in enumerate(tools)]
    assert out[:3] == [None, None, None] and out[3]
    assert g.blocked("search_memories") and g.blocked("search_documents") and g.blocked("ask_brain")
    assert not g.blocked("web_search")


def test_distinct_searches_under_the_cap_are_progress():
    g = _g()
    for i in range(6):
        assert g.observe("ask_brain", {"query": f"topic number {i}"}, f"result {i}") is None
    assert not g.blocked("ask_brain")


def test_other_tools_keep_the_generic_note():
    assert "repeating" in steps.loop_note("create_task")
