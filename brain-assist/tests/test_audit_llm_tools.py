# SPDX-License-Identifier: AGPL-3.0-only
"""LLM-quality audit 2026-12-04: N1 (ask_brain shows the whole chunk), N4 (remember needs the person's own words),
N7 (a missing required parameter is named), N12 (short messages are prefetched with context), N14 (search results
keep more in the history), N17 (a registry hiccup does not drop tools)."""
import asyncio
from types import SimpleNamespace

import pytest

from assist import orchestrator, untrusted
from assist.auth import Principal
from assist.orchestration import tooling, turn as turn_mod
from assist.tools import REGISTRY, ToolContext, brain_tools, enabled


# ── N1 ───────────────────────────────────────────────────────────────────────────────────────────────
def test_ask_brain_keeps_the_second_half_of_a_chunk():
    chunk = "Clause 4. " + "x" * 580 + " The monthly rent is 1.250 euros. " + "y" * 150          # 800 characters
    out = brain_tools._fmt_ask([{"layer": "document", "text": chunk, "meta": {"title": "Lease"}}])
    assert "1.250 euros" in out and len(chunk) == len(chunk[:brain_tools.hit_chars(1)])


def test_hit_chars_shrinks_only_to_keep_the_whole_answer_in_budget():
    assert brain_tools.hit_chars(1) == brain_tools.ASK_HIT_CHARS == 900
    assert brain_tools.hit_chars(6) >= 800
    assert 400 <= brain_tools.hit_chars(8) <= 900 and 400 <= brain_tools.hit_chars(30) <= 900
    out = brain_tools._fmt_ask([{"layer": "document", "text": "w" * 800, "meta": {}} for _ in range(8)])
    assert len(out) <= brain_tools.ASK_RESULT_CHARS


def test_the_whole_ask_result_survives_the_central_cap():
    from assist.orchestration import tooling
    hits = [{"layer": "document", "text": "w" * 800, "meta": {"title": "Doc %d" % i}} for i in range(6)]
    out = tooling._tool_output(REGISTRY["ask_brain"], "ask_brain", brain_tools._as_data(
        brain_tools.clip(brain_tools._fmt_ask(hits), brain_tools.ASK_RESULT_CHARS)), True)
    assert out.count("w" * 800) == 6 and "truncated" not in out


# ── N4 ───────────────────────────────────────────────────────────────────────────────────────────────
def _ctx(user_text, history=()):
    p = Principal("alice", ("alice", "family"), "t", "alice+family")
    sess = SimpleNamespace(history=[{"role": m[0], "content": m[1]} for m in history])
    return ToolContext(principal=p, session=sess, user_text=user_text)


def _remember(ctx, args, monkeypatch):
    saved = []

    async def add_memory(text, uid, **kw):
        saved.append((text, uid, kw))
    monkeypatch.setattr(brain_tools.brain, "add_memory", add_memory)

    async def go():
        out = await REGISTRY["remember"].handler(ctx, args)
        await asyncio.gather(*ctx.background)
        return out
    return asyncio.run(go()), saved


def test_remember_saves_what_the_person_said_with_their_words(monkeypatch):
    ctx = _ctx("Please remember that my dentist is Dr Smith")
    out, saved = _remember(ctx, {"fact": "Alice's dentist is Dr Smith", "evidence": "my dentist is Dr Smith"}, monkeypatch)
    assert out.startswith("Memory being saved") and saved[0][2]["provenance"]["said_by"] == "person"


def test_remember_refuses_an_inference(monkeypatch):
    # «tonight I'm having tea» is not «Alice prefers tea»: the quoted words do not state the fact
    ctx = _ctx("tonight I'm having tea")
    out, saved = _remember(ctx, {"fact": "Alice prefers tea", "evidence": "Alice prefers tea"}, monkeypatch)
    assert out.startswith("Not saved") and saved == []
    out, saved = _remember(ctx, {"fact": "Alice prefers tea"}, monkeypatch)       # no evidence at all
    assert out.startswith("Not saved") and saved == []


def test_remember_refuses_a_sentence_only_the_assistant_wrote(monkeypatch):
    ctx = _ctx("ok", history=[("assistant", "Your premium is 840 euros"), ("user", "ok")])
    out, saved = _remember(ctx, {"fact": "Alice's premium is 840 euros", "evidence": "Your premium is 840 euros"}, monkeypatch)
    assert out.startswith("Not saved") and saved == []


def test_remember_accepts_words_from_an_earlier_message_of_the_person(monkeypatch):
    ctx = _ctx("yes please", history=[("user", "I am allergic to penicillin"), ("assistant", "Want me to save it?")])
    out, saved = _remember(ctx, {"fact": "Alice is allergic to penicillin", "evidence": "I am allergic to penicillin"}, monkeypatch)
    assert out.startswith("Memory being saved") and len(saved) == 1


def test_a_question_is_not_evidence(monkeypatch):
    ctx = _ctx("Do I prefer tea or coffee?")
    out, saved = _remember(ctx, {"fact": "Alice prefers tea", "evidence": "Do I prefer tea or coffee?"}, monkeypatch)
    assert out.startswith("Not saved") and saved == []


# ── N7 ───────────────────────────────────────────────────────────────────────────────────────────────
def test_missing_required_parameter_is_named_when_the_handler_cannot_run(monkeypatch):
    from assist.tools import ServerTool

    async def needs_x(ctx, args):
        return args["x"]                                  # KeyError without it
    tool = ServerTool("probe_x", "d", {"type": "object", "properties": {"x": {"type": "string"}}, "required": ["x"]},
                      needs_x)
    ctx = _ctx("hi")
    ctx.extra_tools = {"probe_x": tool}
    call = {"id": "c1", "function": {"name": "probe_x", "arguments": "{}"}}
    _cid, name, out, ok, _ms, entry = asyncio.run(tooling._exec_tool(ctx, call))
    assert ok is False and "missing required parameter(s): x." in out and "Parameters: x (string, required)" in out


def test_a_handler_with_its_own_fallback_is_not_pre_rejected(monkeypatch):
    ctx = _ctx("what is the rent?")

    async def ask(_ctx, args):
        return "ran with " + (args.get("query") or _ctx.user_text)
    monkeypatch.setitem(REGISTRY, "ask_brain", REGISTRY["ask_brain"].__class__(
        "ask_brain", "d", REGISTRY["ask_brain"].parameters, ask))
    call = {"id": "c1", "function": {"name": "ask_brain", "arguments": "{}"}}
    out = asyncio.run(tooling._exec_tool(ctx, call))[2]
    assert "ran with what is the rent?" in out


def test_unknown_keys_and_loose_types_are_still_tolerated():
    tool = REGISTRY["remember"]
    assert tooling._missing_required(tool, {"fact": "x", "evidence": "y z", "extra": 1}) == []
    assert tooling._missing_required(None, {}) == []


# ── N12 ──────────────────────────────────────────────────────────────────────────────────────────────
def test_a_short_message_is_prefetched_with_the_previous_one():
    sess = SimpleNamespace(history=[{"role": "user", "content": "How much is the rent?"},
                                    {"role": "assistant", "content": "1.250 euros"}])
    assert turn_mod.prefetch_query("and the deposit?", sess) == "How much is the rent? and the deposit?"
    assert turn_mod.prefetch_query("how much is the monthly rent of the flat", sess) == "how much is the monthly rent of the flat"
    assert turn_mod.prefetch_query("and tomorrow?", SimpleNamespace(history=[])) == "and tomorrow?"


# ── N14 ──────────────────────────────────────────────────────────────────────────────────────────────
def _state(tool_name, body):
    st = orchestrator.TurnState.__new__(orchestrator.TurnState)
    st.user_compact, st.user_image, st.user_index = "q", None, 0
    st.messages = [{"role": "user", "content": "q"},
                   {"role": "assistant", "content": "", "tool_calls": [
                       {"id": "c1", "function": {"name": tool_name, "arguments": "{}"}}]},
                   {"role": "tool", "tool_call_id": "c1", "content": body}]
    return st


def test_search_results_keep_more_of_the_history_than_other_tools():
    body = "result line. " * 200
    kept = lambda name: next(m for m in orchestrator._compact_turn(_state(name, body), "ok") if m["role"] == "tool")["content"]
    assert len(kept("ask_brain")) > len(kept("timer")) >= 200
    assert len(kept("ask_brain")) <= orchestrator.HISTORY_SEARCH_CHARS + 20
    assert len(kept("timer")) <= orchestrator.HISTORY_TOOL_CHARS + 20


# ── N17 ──────────────────────────────────────────────────────────────────────────────────────────────
def test_a_registry_hiccup_does_not_drop_the_home_tools(monkeypatch):
    from assist.tools import home
    p = Principal("alice", ("alice",), "t", "alice")
    answers = iter([True, None, None])

    async def checked(_p):
        return next(answers)
    monkeypatch.setattr(home, "available_checked", checked)
    names = ["home_state", "weather"]
    first = asyncio.run(enabled(names, p))
    assert "home_state" in first
    assert "home_state" in asyncio.run(enabled(names, p))               # None = «did not answer»: the last good one
    monkeypatch.setattr("assist.tools.LAST_GOOD_TTL_S", 0.0)
    assert "home_state" not in asyncio.run(enabled(names, p))           # but not forever


def test_a_quoted_sentence_or_the_pack_block_is_not_the_persons_words(monkeypatch):
    from assist.tools import packs as pk
    quoted = "(in reply to: «Your premium is 840 euros»)\nok"
    assert brain_tools.person_words(quoted) == "ok"
    pinned = pk.place("I am allergic to penicillin", "[Tool packs loaded: agenda]\nagenda: task_list, timer.]", "head")
    assert brain_tools.person_words(pinned).endswith("I am allergic to penicillin") and "Tool packs" not in brain_tools.person_words(pinned)
    ctx = _ctx("yes", history=[("user", quoted)])
    out, saved = _remember(ctx, {"fact": "Alice's premium is 840 euros", "evidence": "Your premium is 840 euros"}, monkeypatch)
    assert out.startswith("Not saved") and saved == []          # the quote was the assistant's sentence
    assert turn_mod.prefetch_query("and tomorrow?", SimpleNamespace(history=[{"role": "user", "content": pinned}])) \
        .startswith("I am allergic")
