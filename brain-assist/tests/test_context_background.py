# SPDX-License-Identifier: AGPL-3.0-only
"""Condensation off the first-token path (harness review 2026-10-13, #7).

Background scheduling after a turn, single-flight per conversation, failure
backoff (exponential, persisted), the in-turn fallback over the hard limit,
no double condensation, context windows cached at startup.

Fictional users only (`alice`).
"""
import asyncio
import time
from types import SimpleNamespace

import httpx
import pytest

from conftest import bearer

from assist import context, orchestrator, workers

A = bearer("sbmcp_alice")
W = 10000                       # window: precondense 65 % = 6500, hard 75 % = 7500
CONDENSE_MARK = "Messages to add to the summary"


@pytest.fixture(autouse=True)
def bg_env(monkeypatch):
    monkeypatch.setenv("CONTEXT_CONDENSE_AT", "0.75")
    monkeypatch.setenv("CONTEXT_PRECONDENSE_AT", "0.65")
    monkeypatch.setenv("CONTEXT_BG_CONDENSE", "1")
    monkeypatch.setenv("CONTEXT_KEEP_TURNS", "2")
    monkeypatch.setenv("CONTEXT_MAX_TURNS", "0")
    monkeypatch.setenv("CONTEXT_SUMMARY_TOKENS", "200")
    monkeypatch.setenv("CONTEXT_CONDENSE_BACKOFF_S", "60")
    monkeypatch.setenv("CONTEXT_CONDENSE_BACKOFF_MAX_S", "3600")
    context.reset()
    yield
    context.reset()
    workers.reset()


def turns(n, start=0):
    """`n` turns of ~610 estimated tokens each (user text + short answer)."""
    out = []
    for i in range(start, start + n):
        out += [{"role": "user", "content": f"q{i} " + "x" * 2100, "_mid": f"u{i}"},
                {"role": "assistant", "content": f"a{i}", "_mid": f"a{i}"}]
    return out


def sess_of(n, sid="sess-1"):
    return SimpleNamespace(id=sid, history=turns(n), summary="", condense_ready=None)


def counter(reply="S: summary"):
    seen = []

    async def call(prompt_text, model):
        seen.append(prompt_text)
        return reply
    return seen, call


async def boom(prompt_text, model):
    raise RuntimeError("condenser down")


# ── scheduling and applying ─────────────────────────────────────────────────

def test_background_condensation_prepares_the_next_turn():
    async def go():
        sess = sess_of(11)                       # ~6800 tokens: over 65 %, under 75 %
        seen, call = counter("S: bg summary")
        # a turn under the hard limit never condenses in the turn
        info = await context.fit(sess, "m", 100, W, call=call)
        assert not info["condensed"] and not seen and len(sess.history) == 22
        assert context.schedule(sess, "m", 100, W, call=call)
        key = context.key_of(sess, None)
        assert context.busy(key)
        # single-flight: a second schedule while in flight is a no-op
        assert not context.schedule(sess, "m", 100, W, call=call)
        await context.drain()
        assert not context.busy(key) and len(seen) == 1
        assert sess.condense_ready and len(sess.history) == 22   # nothing applied yet
        # a summary waiting on the session: no second job either
        assert not context.schedule(sess, "m", 100, W, call=call)
        # the next turn applies it with no LLM call
        info = await context.fit(sess, "m", 100, W, call=boom)
        assert info["condensed"] and info["background"] and info["reason"] == "background"
        assert info["dropped"] == 9 and info["upto_id"] == "a8"
        assert sess.summary == "S: bg summary" and sess.history[0]["_mid"] == "u9"
        assert len(seen) == 1 and sess.condense_ready is None
        # the job ran as a supervised worker
        assert context.WORKER in workers.status()
    asyncio.run(go())


def test_under_the_precondense_threshold_nothing_is_scheduled():
    async def go():
        sess = sess_of(10)                       # ~6200 tokens: under 65 %
        seen, call = counter()
        assert not context.schedule(sess, "m", 100, W, call=call)
        assert not context.busy(context.key_of(sess, None)) and not seen
    asyncio.run(go())


def test_max_turns_alone_goes_to_the_background(monkeypatch):
    monkeypatch.setenv("CONTEXT_MAX_TURNS", "5")
    async def go():
        sess = SimpleNamespace(id="s", history=[m for i in range(7) for m in (
            {"role": "user", "content": f"q{i}", "_mid": f"u{i}"},
            {"role": "assistant", "content": "ok", "_mid": f"a{i}"})], summary="",
            condense_ready=None)
        seen, call = counter()
        info = await context.fit(sess, "m", 100, W, call=call)
        assert info["reason"] == "max_turns" and not info["condensed"] and not seen
        assert context.schedule(sess, "m", 100, W, call=call)
        await context.drain()
        assert len(seen) == 1 and sess.condense_ready["reason"] == "max_turns"
    asyncio.run(go())


# ── fallback in the turn, no double condensation ────────────────────────────

def test_over_the_hard_limit_with_nothing_ready_condenses_in_the_turn():
    async def go():
        sess = sess_of(13)                       # ~8000 tokens: over 75 %
        seen, call = counter("S: in turn")
        info = await context.fit(sess, "m", 100, W, call=call)
        assert info["condensed"] and info["reason"] == "threshold" and "background" not in info
        assert len(seen) == 1 and sess.summary == "S: in turn"
    asyncio.run(go())


def test_the_turn_waits_for_the_job_in_flight_instead_of_condensing_twice():
    async def go():
        gate = asyncio.Event()
        seen = []

        async def slow(prompt_text, model):
            seen.append(prompt_text)
            await gate.wait()
            return "S: bg"
        sess = sess_of(11)
        assert context.schedule(sess, "m", 100, W, call=slow)
        await asyncio.sleep(0)
        sess.history += turns(2, start=11)       # the next message pushes it over 75 %
        other, other_call = counter("S: in turn")
        task = asyncio.get_running_loop().create_task(
            context.fit(sess, "m", 100, W, call=other_call))
        await asyncio.sleep(0.05)
        assert not task.done()                   # waiting for the background job
        gate.set()
        info = await task
        assert info["condensed"] and info["background"] and info["dropped"] == 9
        assert len(seen) == 1 and not other      # ONE condensation, not two
        assert sess.summary == "S: bg" and sess.history[0]["_mid"] == "u9"
    asyncio.run(go())


def test_a_background_result_made_stale_by_a_newer_condensation_is_dropped():
    async def go():
        gate = asyncio.Event()

        async def slow(prompt_text, model):
            await gate.wait()
            return "S: stale"
        sess = sess_of(11)
        assert context.schedule(sess, "m", 100, W, call=slow)
        await asyncio.sleep(0)
        _, call = counter("S: manual")
        info = await context.fit(sess, "m", 100, W, force=True, call=call)   # «/compatta»
        assert info["condensed"] and sess.summary == "S: manual"
        gate.set()
        await context.drain()
        assert sess.condense_ready is None and sess.summary == "S: manual"
    asyncio.run(go())


# ── backoff ─────────────────────────────────────────────────────────────────

def test_failure_backoff_is_exponential_and_stops_the_retry_storm():
    async def go():
        sess = sess_of(11)
        key = context.key_of(sess, None)
        assert context.schedule(sess, "m", 100, W, call=boom)
        await context.drain()
        until = context.backoff_until(key)
        assert 55 < until - time.time() <= 60 and sess.condense_ready is None
        # no new attempt while in backoff, after the turn or in it
        seen, call = counter()
        assert not context.schedule(sess, "m", 100, W, call=call)
        sess.history += turns(2, start=11)       # over 75 %
        info = await context.fit(sess, "m", 100, W, call=call)
        assert info["error"] == "backoff" and not info["condensed"] and not seen
        assert len(sess.history) == 26           # history kept: it still fits the window
        # over the window itself: oldest turns dropped without summary (last resort)
        info = await context.fit(sess, "m", 100, W, reserve=3000, call=call)
        assert info["reason"] == "overflow" and info["dropped"] and not seen
        # a second failure doubles the wait
        assert 115 < context.note_failure(key) - time.time() <= 120
        # backoff over: scheduled again, and a success clears it
        context._FAIL[key] = (2, time.time() - 1)
        sess2 = sess_of(11, sid="sess-1")
        assert context.schedule(sess2, "m", 100, W, call=call)
        await context.drain()
        assert len(seen) == 1 and not context.backoff_until(key)
        assert context._FAIL[key] == (0, 0.0)
    asyncio.run(go())


def test_backoff_cap(monkeypatch):
    monkeypatch.setenv("CONTEXT_CONDENSE_BACKOFF_MAX_S", "100")
    now = time.time()
    for _ in range(5):
        until = context.note_failure("s:x")
    assert until - now <= 101


def test_manual_command_ignores_the_backoff():
    async def go():
        sess = sess_of(4)
        context.note_failure(context.key_of(sess, None))
        seen, call = counter("S: manual")
        info = await context.fit(sess, "m", 100, W, force=True, call=call)
        assert info["condensed"] and len(seen) == 1
        assert not context.backoff_until(context.key_of(sess, None))
    asyncio.run(go())


# ── in real turns ───────────────────────────────────────────────────────────

@pytest.fixture
def users(fake, monkeypatch):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human",
                   "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    monkeypatch.setenv("CONTEXT_MAX_TURNS", "3")
    monkeypatch.setenv("CONTEXT_KEEP_TURNS", "1")
    return fake


def say(client, fake, text, replies=("Ok.",), **body):
    for x in replies:
        fake.llm_reply(x)
    r = client.post("/v1/assist", json={"text": text, **body}, headers=A)
    assert r.status_code == 200, r.text
    return r.json()


def wait_idle():
    for _ in range(500):
        if not context._INFLIGHT:
            return
        time.sleep(0.01)
    raise AssertionError("background condensation still running")


def condense_prompts(fake):
    return [r["messages"][0]["content"] for r in fake.llm_requests
            if CONDENSE_MARK in (r["messages"][0].get("content") or "")]


def test_turn_schedules_and_the_next_turn_starts_condensed(client, users):
    d = say(client, users, "turn 1: the pizza dough is 500 g flour, 325 g water")
    cid, sid = d["conversation_id"], d["session_id"]
    for i in (2, 3):
        d = say(client, users, f"turn {i}", session_id=sid, conversation_id=cid)
        assert not d["context"].get("condensing")
    wait_idle()
    assert not condense_prompts(users)
    # turn 4: 4 turns > CONTEXT_MAX_TURNS -> condensed AFTER the answer
    d4 = say(client, users, "turn 4", replies=("Ok 4.", "- Impasto: 500 g farina, 325 g acqua."),
             session_id=sid, conversation_id=cid)
    assert d4["text"] == "Ok 4." and d4["context"]["condensing"] is True
    assert d4["context"]["condensed"] is False
    wait_idle()
    prompts = condense_prompts(users)
    assert len(prompts) == 1 and "pizza dough" in prompts[0]
    info = client.get(f"/v1/history/conversations/{cid}/context?summary=true", headers=A).json()
    assert info["condensations"] == 1 and "325 g acqua" in info["summary"]
    assert info["condensing"] is False
    # turn 5: no condensation call in the turn, the summary is already there
    n = len(users.llm_requests)
    d5 = say(client, users, "turn 5: the dough?", replies=("500 g.",), session_id=sid,
             conversation_id=cid)
    reqs = users.llm_requests[n:]
    assert len(reqs) == 1 and CONDENSE_MARK not in reqs[0]["messages"][0]["content"]
    main = reqs[0]["messages"]
    assert "325 g acqua" in main[1]["content"] and main[2]["role"] == "assistant"
    assert "turn 4" in main[3]["content"]
    assert not any("turn 1" in str(m.get("content")) for m in main[2:])
    assert d5["context"]["condensed"] is True
    assert d5["timings"]["context"]["reason"] == "background"
    wait_idle()
    assert len(condense_prompts(users)) == 1          # no second condensation
    sess = orchestrator.SESSIONS[sid]
    assert sess.condense_ready is None


def test_backoff_is_persisted_with_the_conversation(client, users):
    d = say(client, users, "hello")
    cid = d["conversation_id"]
    until = context.note_failure(cid, cid)
    context.reset()                                   # restart: the cache is gone
    assert abs(context.backoff_until(cid, cid) - until) < 1
    context.note_success(cid, cid)
    context.reset()
    assert context.backoff_until(cid, cid) == 0.0


def test_failed_background_condensation_backs_off_across_turns(client, users):
    d = say(client, users, "turn 1")
    cid, sid = d["conversation_id"], d["session_id"]
    for i in (2, 3):
        say(client, users, f"turn {i}", session_id=sid, conversation_id=cid)
    say(client, users, "turn 4", replies=("Ok.", ""), session_id=sid, conversation_id=cid)
    wait_idle()
    assert len(condense_prompts(users)) == 1 and context.backoff_until(cid, cid)
    for i in (5, 6):
        say(client, users, f"turn {i}", session_id=sid, conversation_id=cid)
        wait_idle()
    assert len(condense_prompts(users)) == 1          # no retry on every turn


# ── context windows: read at startup, cached ────────────────────────────────

def test_window_lookup_at_startup_and_never_in_a_turn(fake, monkeypatch):
    monkeypatch.setenv("CONTEXT_WINDOW_LOOKUP", "1")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS", "0")
    hits = []

    def info(req):
        hits.append(1)
        return httpx.Response(200, json={"data": [
            {"model_name": "eri-x", "model_info": {"max_input_tokens": 98304}}]})
    fake.routes["GET llm/v1/model/info"] = info

    async def go():
        await context.start()
        assert len(hits) == 1 and "context_windows" in workers.status()
        for _ in range(5):
            assert await context.window_for("eri-x") == (98304, "litellm")
        assert len(hits) == 1
        await context.stop()
    asyncio.run(go())


def test_window_lookup_without_startup_never_blocks_the_turn(fake, monkeypatch):
    monkeypatch.setenv("CONTEXT_WINDOW_LOOKUP", "1")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS", "0")
    hits = []

    def info(req):
        hits.append(1)
        return httpx.Response(200, json={"data": [
            {"model_name": "eri-x", "model_info": {"max_input_tokens": 98304}}]})
    fake.routes["GET llm/v1/model/info"] = info

    async def go():
        # first use: the cached figures (none yet) and ONE refresh in the background
        assert (await context.window_for("eri-x"))[1] != "litellm"
        assert (await context.window_for("eri-x"))[1] != "litellm"
        await context._LOOKUP["task"]
        assert await context.window_for("eri-x") == (98304, "litellm")
        assert len(hits) == 1
    asyncio.run(go())
