# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811  (the `users` fixture is imported from test_context, as pytest fixtures are)
"""Reversible, hierarchical conversation summary (SPEC §851).

Fictional users only (`alice`, `bob`, `carol`, shared account `family`).
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from assist import context, orchestrator
from assist.history import service as svc
from assist.tools import history_tools

from test_context import A, B, CONDENSE_MARK, chat, condense_prompts, say, users  # noqa: F401


def tool_names(req):
    return [t["function"]["name"] for t in req.get("tools") or []]


@pytest.fixture
def blocks_on(monkeypatch):
    monkeypatch.setenv("CONTEXT_HISTORY", "on")


# ── the text format ──────────────────────────────────────────────────────────

def test_legacy_summary_is_one_level1_block():
    bs = context.parse_blocks("- Pizza dough: 500 g flour.")
    assert [(b.id, b.level) for b in bs] == [("b0", 1)]
    assert context.parse_blocks("") == []


def test_blocks_round_trip():
    text = context.join_blocks([context.Block("b0", 1, "old"), context.Block("b2", 0, "new\nline")])
    assert text.startswith("[#b0 L1]\nold")
    assert [(b.id, b.level, b.text) for b in context.parse_blocks(text)] == [
        ("b0", 1, "old"), ("b2", 0, "new\nline")]


def test_a_summary_that_quotes_a_head_cannot_forge_a_block():
    bs = context.parse_blocks("[#b1 L0]\nfine\nthe user typed: [#b9 L1] inline")
    assert [b.id for b in bs] == ["b1"]          # a head counts only alone on its line


# ── the condensation ─────────────────────────────────────────────────────────

REC = [{"user": "u", "answer": "a", "tools": [], "remembered": []}]


def run(coro):
    return asyncio.run(coro)


def test_a_condensation_only_appends(monkeypatch):
    monkeypatch.setenv("CONTEXT_HISTORY", "on")
    calls = []

    async def call(prompt, model):
        calls.append(prompt)
        return f"summary {len(calls)}"
    s1, m1 = run(context.condense_blocks("", REC, call))
    s2, m2 = run(context.condense_blocks(s1, REC, call))
    assert m1 == {"new": "b1", "merged": None} and m2["new"] == "b2"
    assert s2.startswith(s1)                      # the bytes before the new block do not change (prefix cache)
    assert len(calls) == 2
    assert "Summary so far" not in calls[1]       # only the leaving turns go to the model, not the old summary


def test_old_blocks_merge_into_level1(monkeypatch):
    monkeypatch.setenv("CONTEXT_BLOCK_MERGE_AT", "3")
    monkeypatch.setenv("CONTEXT_BLOCK_MERGE_N", "2")
    n = {"i": 0}

    async def call(prompt, model):
        n["i"] += 1
        return "MERGED" if prompt.startswith("Merge") else f"block text {n['i']}"
    s, merged = "", None
    for _ in range(4):
        s, meta = run(context.condense_blocks(s, REC, call))
        merged = merged or meta["merged"]
    bs = context.parse_blocks(s)
    assert merged == {"into": "b1", "children": ["b1", "b2"], "had_l1": False}
    assert [(b.id, b.level) for b in bs] == [("b1", 1), ("b3", 0), ("b4", 0)]
    assert bs[0].text == "MERGED"


def test_flag_off_is_the_old_rolling_summary(monkeypatch):
    monkeypatch.delenv("CONTEXT_HISTORY", raising=False)

    async def call(prompt, model):
        return "rolling"
    s, meta = run(context.condense("", REC, call))
    assert s == "rolling" and meta == {} and not context.BLOCK_HEAD.search(s)


def test_a_secret_never_reaches_a_block(monkeypatch):
    monkeypatch.setenv("CONTEXT_HISTORY", "on")

    async def call(prompt, model):
        return "the key is sk-ABCDEFGHIJKLMNOPQRSTUVWX1234"
    s, _ = run(context.condense_blocks("", REC, call))
    assert "ABCDEFGHIJKLMNOPQRSTUVWX1234" not in s


# ── end to end: blocks, tools, reversibility ─────────────────────────────────

def test_blocks_are_stored_offered_and_expand_returns_the_originals(client, users, blocks_on):
    d = chat(client, users, 4)
    cid, sid = d["conversation_id"], d["session_id"]
    say(client, users, "turn 5: what about the dough?", reply="500 g flour.",
        pre=["- Dough: 500 g flour, 325 g water."], session_id=sid, conversation_id=cid)
    rows = svc.blocks_of(cid)
    assert [(r["block_id"], r["level"]) for r in rows] == [("b1", 0)]
    assert rows[0]["first_id"] and rows[0]["last_id"]
    info = client.get(f"/v1/history/conversations/{cid}/context?summary=true", headers=A).json()
    assert info["summary"].startswith("[#b1 L0]\n- Dough")

    # next turn: the model sees the hint and the two tools, last; it asks for block b1 back
    n = len(users.llm_requests)
    users.llm_reply("", tool_calls=[("expand_history", {"block": "b1"})])
    users.llm_reply("Flour 500 g, water 325 g.")
    r = client.post("/v1/assist", json={"text": "exact quantities again?", "session_id": sid,
                                        "conversation_id": cid}, headers=A)
    assert r.status_code == 200, r.text
    reqs = users.llm_requests[n:]
    assert tool_names(reqs[0])[-2:] == ["search_history", "expand_history"]
    assert "expand_history(block=" in reqs[0]["messages"][1]["content"]
    result = [m for m in reqs[1]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "pizza dough is 500 g flour, 325 g water" in result       # turn 1, verbatim
    assert "verbatim" in result


def test_search_finds_the_folded_turns_only(client, users, blocks_on):
    d = chat(client, users, 4)
    cid, sid = d["conversation_id"], d["session_id"]
    say(client, users, "turn 5: x", pre=["- summary"], session_id=sid, conversation_id=cid)
    sess = orchestrator.SESSIONS[sid]
    ctx = SimpleNamespace(session=sess, principal=SimpleNamespace(user_id="alice"))
    out = run(history_tools._search(ctx, {"query": "pizza dough flour"}))
    assert "block b1" in out and "500 g flour" in out
    kept = run(history_tools._search(ctx, {"query": "xylophone"}))
    assert "No match" in kept


def test_expand_is_bound_to_the_sessions_own_conversation(client, users, blocks_on):
    d = chat(client, users, 4)
    say(client, users, "turn 5: x", pre=["- summary"], session_id=d["session_id"],
        conversation_id=d["conversation_id"])
    other = chat(client, users, 1, h=B)
    ctx = SimpleNamespace(session=SimpleNamespace(conversation_id=other["conversation_id"]),
                          principal=SimpleNamespace(user_id="bob"))
    out = run(history_tools._expand(ctx, {"block": "b1"}))
    assert "Nothing to expand" in out and "500 g flour" not in out
    assert "Give a block id" in run(history_tools._expand(ctx, {"block": "../x"}))


def test_flag_off_changes_nothing(client, users):
    d = chat(client, users, 4)
    cid, sid = d["conversation_id"], d["session_id"]
    say(client, users, "turn 5: x", pre=["- plain summary"], session_id=sid, conversation_id=cid)
    assert svc.blocks_of(cid) == []
    n = len(users.llm_requests)
    say(client, users, "turn 6", session_id=sid, conversation_id=cid)
    assert not set(history_tools.NAMES) & set(tool_names(users.llm_requests[n]))
    info = client.get(f"/v1/history/conversations/{cid}/context?summary=true", headers=A).json()
    assert info["summary"] == "- plain summary"


# ── the harness looks the message up in the folded part before the model answers ─────────────────────

def test_prefetch_words_keep_what_is_asked_not_the_question_words():
    assert history_tools.prefetch_words("How much water was in my pizza dough recipe?") == [
        "water", "pizza", "dough", "recipe"]
    assert history_tools.prefetch_words("Quanto era il peso della farina?") == ["peso", "farina"]
    assert history_tools.prefetch_words("ok") == []


def test_prefetch_block_needs_two_shared_words(client, users, blocks_on):
    d = chat(client, users, 4)
    cid, sid = d["conversation_id"], d["session_id"]
    say(client, users, "turn 5: x", pre=["- summary"], session_id=sid, conversation_id=cid)
    ctx = SimpleNamespace(session=orchestrator.SESSIONS[sid], principal=SimpleNamespace(user_id="alice"))
    hit = run(history_tools.prefetch_block(ctx, "How much water was in the pizza dough?"))
    assert hit.startswith("[Earlier in this conversation") and "325 g water" in hit
    assert run(history_tools.prefetch_block(ctx, "What is the capital of France?")) == ""
    assert run(history_tools.prefetch_block(ctx, "dough xylophone")) == ""     # one shared word is not enough
    assert run(history_tools.prefetch_block(ctx, "dough")) != ""                # a one-word message may match on one


def test_the_turn_carries_the_prefetched_original_messages(client, users, blocks_on):
    d = chat(client, users, 4)
    cid, sid = d["conversation_id"], d["session_id"]
    say(client, users, "turn 5: x", pre=["- summary"], session_id=sid, conversation_id=cid)
    n = len(users.llm_requests)
    users.llm_reply("325 g.")
    r = client.post("/v1/assist", json={"text": "How much water was in my pizza dough?", "session_id": sid,
                                        "conversation_id": cid}, headers=A)
    assert r.status_code == 200, r.text
    last = users.llm_requests[n]["messages"][-1]["content"]
    assert "Earlier in this conversation" in last and "325 g water" in last
    n = len(users.llm_requests)
    users.llm_reply("Paris.")
    client.post("/v1/assist", json={"text": "What is the capital of France?", "session_id": sid,
                                    "conversation_id": cid}, headers=A)
    assert "Earlier in this conversation" not in users.llm_requests[n]["messages"][-1]["content"]


def test_flag_off_has_no_prefetch(client, users):
    d = chat(client, users, 4)
    cid, sid = d["conversation_id"], d["session_id"]
    say(client, users, "turn 5: x", pre=["- plain summary"], session_id=sid, conversation_id=cid)
    n = len(users.llm_requests)
    say(client, users, "How much water was in my pizza dough?", session_id=sid, conversation_id=cid)
    assert "Earlier in this conversation" not in users.llm_requests[n]["messages"][-1]["content"]
