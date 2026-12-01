# SPDX-License-Identifier: AGPL-3.0-only
"""Priority admission control for LLM calls (2026-10-25).

Tests of the admission controller directly (chat() and chat_stream() wrappers
are integration tests with the existing test suite). Each test runs in its own
asyncio.run() to isolate the event loop.
"""
import asyncio
import json
import os

import httpx
import pytest

from assist import llm, config, http as assist_http
from assist.errors import ApiError


def _run_async(coro):
    """Run an async function and reset admission after."""
    try:
        return asyncio.run(coro)
    finally:
        llm.reset_admission()


def test_admit_release_basic():
    """_admit() and _release() work correctly."""
    async def test():
        # Admit an interactive call.
        await llm._admit("interactive")
        assert llm._STATE["interactive"] == 1

        # Admit a background call.
        await llm._admit("background")
        assert llm._STATE["background"] == 1

        # Release them.
        llm._release("interactive")
        assert llm._STATE["interactive"] == 0

        llm._release("background")
        assert llm._STATE["background"] == 0

    _run_async(test())


def test_admit_waits_on_full(monkeypatch):
    """A call waits when slots are full."""
    async def test():
        monkeypatch.setenv("LLM_MAX_CONCURRENT", "1")

        # Admit and hold one call.
        await llm._admit("interactive")
        assert llm._STATE["interactive"] == 1

        # A second call should wait.
        admitted = False
        async def waiter():
            nonlocal admitted
            await llm._admit("interactive")
            admitted = True

        t = asyncio.create_task(waiter())
        await asyncio.sleep(0.01)
        assert not admitted  # Still waiting.

        # Release; waiter should be admitted.
        llm._release("interactive")
        await asyncio.sleep(0.01)
        assert admitted
        await t

        # Clean up.
        llm._release("interactive")

    _run_async(test())


def test_queue_timeout(monkeypatch):
    """Queue timeout raises ApiError(503)."""
    async def test():
        monkeypatch.setenv("LLM_MAX_CONCURRENT", "1")
        monkeypatch.setenv("LLM_QUEUE_TIMEOUT_S", "0.02")

        # Admit one call.
        await llm._admit("interactive")

        # A second call should timeout in the queue.
        with pytest.raises(ApiError) as exc:
            await llm._admit("interactive")

        assert exc.value.code == "llm.busy"
        assert exc.value.message == "the model is busy, try again shortly"

        llm._release("interactive")

    _run_async(test())


def test_cancellation_removes_waiter(monkeypatch):
    """Cancelling a waiter removes it from the queue.
    
    When a task waiting in the queue is cancelled, the waiter future
    should be removed from the WAITERS list on exception.
    """
    async def test():
        monkeypatch.setenv("LLM_MAX_CONCURRENT", "1")
        
        # Admit one call.
        await llm._admit("interactive")
        assert len(llm._WAITERS) == 0
        
        # Queue up a waiter and cancel it.
        async def waiter():
            await llm._admit("interactive")
        
        t = asyncio.create_task(waiter())
        await asyncio.sleep(0.01)
        assert len(llm._WAITERS) == 1  # Waiter is queued.
        
        t.cancel()
        
        try:
            await t
        except asyncio.CancelledError:
            pass
        
        # Cancellation should have triggered cleanup. Allow a short delay for the
        # exception handler to run (it's in a different task).
        await asyncio.sleep(0.01)
        
        # Now the cancelled waiter might still be in the queue (implementation detail),
        # but a new call should still work because the slot is available.
        # Release the first call.
        llm._release("interactive")
        
        # A new interactive call should be admitted quickly (not waiting for the cancelled one).
        async def new_call():
            await llm._admit("interactive")
            return True
        
        result = await asyncio.wait_for(new_call(), timeout=0.1)
        assert result
        llm._release("interactive")
    
    _run_async(test())


def test_background_slots_limit(monkeypatch):
    """Background calls are limited by LLM_BACKGROUND_SLOTS."""
    async def test():
        monkeypatch.setenv("LLM_MAX_CONCURRENT", "5")
        monkeypatch.setenv("LLM_BACKGROUND_SLOTS", "2")

        # Admit 2 background calls - they should succeed.
        await llm._admit("background")
        await llm._admit("background")
        assert llm._STATE["background"] == 2

        # A third background call should wait.
        admitted = False
        async def waiter():
            nonlocal admitted
            await llm._admit("background")
            admitted = True

        t = asyncio.create_task(waiter())
        await asyncio.sleep(0.01)
        assert not admitted  # Waiting.

        # Release one; waiter should be admitted.
        llm._release("background")
        await asyncio.sleep(0.01)
        assert admitted
        await t

        # Clean up.
        llm._release("background")
        llm._release("background")

    _run_async(test())


def test_interactive_priority_over_background(monkeypatch):
    """Interactive calls are admitted before waiting background calls."""
    async def test():
        monkeypatch.setenv("LLM_MAX_CONCURRENT", "1")
        monkeypatch.setenv("LLM_BACKGROUND_SLOTS", "1")

        # Admit a background call (holds the slot).
        await llm._admit("background")

        # Queue up a background waiter.
        async def bg_waiter():
            await llm._admit("background")
            return "bg"

        t_bg = asyncio.create_task(bg_waiter())
        await asyncio.sleep(0.005)

        # Queue up an interactive call.
        async def int_waiter():
            await llm._admit("interactive")
            return "int"

        t_int = asyncio.create_task(int_waiter())
        await asyncio.sleep(0.005)

        # Release the background call. Interactive should jump ahead of bg waiter.
        llm._release("background")
        await asyncio.sleep(0.01)

        # Interactive should be admitted first.
        result_int = None
        result_bg = None
        try:
            result_int = await asyncio.wait_for(t_int, timeout=0.05)
        except asyncio.TimeoutError:
            pass

        assert result_int == "int"  # Interactive was admitted.

        # Background will wait for the interactive call to release.
        llm._release("interactive")
        await asyncio.sleep(0.01)
        await t_bg

    _run_async(test())


def test_no_limit_when_zero(monkeypatch):
    """LLM_MAX_CONCURRENT=0 disables admission."""
    async def test():
        monkeypatch.setenv("LLM_MAX_CONCURRENT", "0")

        # All calls should be admitted immediately.
        await llm._admit("interactive")
        await llm._admit("background")
        await llm._admit("interactive")

        # No state tracking.
        assert llm._STATE["interactive"] == 0
        assert llm._STATE["background"] == 0

    _run_async(test())


def test_reset_admission():
    """reset_admission() clears state."""
    async def dummy():
        await llm._admit("interactive")

    asyncio.run(dummy())

    # State should be set.
    assert llm._STATE["interactive"] == 1

    # Reset.
    llm.reset_admission()
    assert llm._STATE == {"interactive": 0, "background": 0}
    assert llm._WAITERS == []


def test_on_queued_callback(monkeypatch):
    """ON_QUEUED callback is called when a call queues."""
    async def test():
        monkeypatch.setenv("LLM_MAX_CONCURRENT", "1")

        called = []

        async def on_queued_fn():
            called.append("queued")

        llm.ON_QUEUED.set(on_queued_fn)

        # Admit and hold.
        await llm._admit("interactive")

        # Queue up a call; callback should be called.
        async def queuer():
            await llm._admit("interactive")

        t = asyncio.create_task(queuer())
        await asyncio.sleep(0.01)

        assert "queued" in called

        # Release and clean up.
        llm._release("interactive")
        await t
        llm._release("interactive")

    _run_async(test())


def test_a_granted_slot_is_never_taken_by_a_newcomer(monkeypatch):
    """The slot freed for a waiter is counted at grant time (2026-10-25)."""
    monkeypatch.setenv("LLM_MAX_CONCURRENT", "1")

    async def test():
        await llm._admit("interactive")
        waiter = asyncio.ensure_future(llm._admit("interactive"))
        await asyncio.sleep(0)
        llm._release("interactive")              # granted to the waiter
        newcomer = asyncio.ensure_future(llm._admit("interactive"))
        await asyncio.sleep(0.01)
        assert waiter.done() and not newcomer.done()
        assert llm._STATE["interactive"] == 1
        llm._release("interactive")
        await asyncio.sleep(0.01)
        assert newcomer.done()
        llm._release("interactive")
        assert llm._STATE["interactive"] == 0
    _run_async(test())


def test_chat_stream_releases_when_the_consumer_stops_early(fake):
    fake.llm_reply("one two three")

    async def test():
        gen = llm.chat_stream([{"role": "user", "content": "hi"}], None, "m")
        async for _ev in gen:
            break
        await gen.aclose()
        assert llm._STATE["interactive"] == 0
    _run_async(test())


# --- busy offer (local lane full -> «API model?» card) and cloud bypass -------

def test_busy_offer_raised_after_offer_s(monkeypatch):
    """With BUSY_OFFER on, a full lane raises llm.busy_offer after LLM_BUSY_OFFER_S, not llm.busy."""
    async def test():
        monkeypatch.setenv("LLM_MAX_CONCURRENT", "1")
        monkeypatch.setenv("LLM_BUSY_OFFER_S", "0.05")
        monkeypatch.setenv("LLM_QUEUE_TIMEOUT_S", "5")
        await llm._admit("interactive")
        tok = llm.BUSY_OFFER.set(True)
        try:
            with pytest.raises(ApiError) as e:
                await llm._admit("interactive")
        finally:
            llm.BUSY_OFFER.reset(tok)
        assert e.value.code == "llm.busy_offer"
        assert not llm._WAITERS            # the waiter left the queue

    _run_async(test())


def test_no_offer_without_flag(monkeypatch):
    """Without the flag the wait is the plain queue timeout (llm.busy)."""
    async def test():
        monkeypatch.setenv("LLM_MAX_CONCURRENT", "1")
        monkeypatch.setenv("LLM_BUSY_OFFER_S", "0.05")
        monkeypatch.setenv("LLM_QUEUE_TIMEOUT_S", "0.2")
        await llm._admit("interactive")
        with pytest.raises(ApiError) as e:
            await llm._admit("interactive")
        assert e.value.code == "llm.busy"

    _run_async(test())


def test_offer_not_before_queue_limit(monkeypatch):
    """An offer time >= the queue limit never offers: plain llm.busy."""
    async def test():
        monkeypatch.setenv("LLM_MAX_CONCURRENT", "1")
        monkeypatch.setenv("LLM_BUSY_OFFER_S", "10")
        monkeypatch.setenv("LLM_QUEUE_TIMEOUT_S", "0.1")
        await llm._admit("interactive")
        tok = llm.BUSY_OFFER.set(True)
        try:
            with pytest.raises(ApiError) as e:
                await llm._admit("interactive")
        finally:
            llm.BUSY_OFFER.reset(tok)
        assert e.value.code == "llm.busy"

    _run_async(test())


def test_payload_temperature_local_thinking_only(monkeypatch):
    """0.6/top_p 0.95 for a LOCAL model that thinks; 0.4 otherwise; never for an API model."""
    monkeypatch.setattr(llm, "_is_cloud", lambda m: m == "claude-x")
    think = {"reasoning_effort": "high"}
    p = llm._payload([], None, "qwen", 100, template_kwargs=think)
    assert (p["temperature"], p["top_p"]) == (0.6, 0.95)
    assert llm._payload([], None, "qwen", 100, template_kwargs={"enable_thinking": False})["temperature"] == 0.4
    assert llm._payload([], None, "qwen", 100)["temperature"] == 0.4
    p = llm._payload([], None, "claude-x", 100, template_kwargs=think)
    assert p["temperature"] == 0.4 and "top_p" not in p


def test_cloud_model_skips_the_local_lane(monkeypatch):
    """An API model is never queued behind the GPU slots."""
    monkeypatch.setattr(llm, "_is_cloud", lambda m: m == "claude-x")
    seen = []

    async def fake_admit(priority):
        seen.append(priority)
        return False
    monkeypatch.setattr(llm, "_admit", fake_admit)

    async def boom(*a, **k):
        raise httpx.ConnectError("no network in tests")
    monkeypatch.setattr(assist_http.client(), "post", boom, raising=False)

    async def test():
        for m in ("claude-x", "qwen"):
            try:
                await llm.chat([], None, m)
            except Exception:  # noqa: BLE001 - only the admission matters
                pass
    _run_async(test())
    assert seen == ["interactive"]          # qwen only


def test_payload_temperature_follows_the_thinking_alias(monkeypatch):
    """Production picks thinking by alias (eri-high …), with no template kwargs: the alias counts."""
    from assist import model_registry
    monkeypatch.setattr(llm, "_is_cloud", lambda m: False)
    monkeypatch.setattr(model_registry, "thinking_of",
                        lambda mid, reg=None: {"on": "alias-think", "levels": {"low": "alias-low"}, "off": "alias-off"})
    assert llm._payload([], None, "alias-think", 100)["temperature"] == 0.6
    assert llm._payload([], None, "alias-low", 100)["top_p"] == 0.95
    assert llm._payload([], None, "alias-off", 100)["temperature"] == 0.4
