# SPDX-License-Identifier: MPL-2.0
"""The prefetch never holds a turn longer than its budget: late or failing blocks are dropped (fail-open), one log line each."""
import asyncio
import logging
import time

import pytest

from conftest import bearer

from assist import brain, prompt, warmcache
from assist.orchestration import turn

A = bearer("sbmcp_alice")


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    return fake


def test_bounded_ok_timeout_and_error(caplog):
    timings = {}

    async def fine():
        return "x"

    async def hang():
        await asyncio.sleep(30)

    async def boom():
        raise RuntimeError("bad")

    async def go():
        dl = time.perf_counter() + 0.2
        a = await turn._bounded(fine(), "fine", dl, timings)
        t0 = time.perf_counter()
        b = await turn._bounded(hang(), "hang", dl, timings)
        c = await turn._bounded(boom(), "boom", dl + 5, timings)
        return a, b, c, time.perf_counter() - t0

    with caplog.at_level(logging.WARNING, logger="brain-assist.turn"):
        a, b, c, dt = asyncio.run(go())
    assert (a, b, c) == ("x", None, None)
    assert dt < 1.0
    assert timings["prefetch_timeouts"] == ["hang"] and timings["prefetch_errors"] == ["boom"]
    msgs = [r.getMessage() for r in caplog.records]
    assert sum("prefetch hang timed out" in m for m in msgs) == 1
    assert sum("prefetch boom failed" in m for m in msgs) == 1


def test_budget_env(monkeypatch):
    monkeypatch.setenv("PREFETCH_BUDGET_S", "1.5")
    assert turn.prefetch_budget_s() == 1.5
    monkeypatch.setenv("PREFETCH_BUDGET_S", "junk")
    assert turn.prefetch_budget_s() == 5.0


def test_hanging_prefetch_tool_does_not_hold_the_turn(client, users, monkeypatch, caplog):
    monkeypatch.setenv("PREFETCH_BUDGET_S", "0.3")

    async def hang(*a, **k):
        await asyncio.sleep(60)

    monkeypatch.setattr(warmcache, "exec_cached", hang)
    users.llm_reply("Ok.")
    t0 = time.perf_counter()
    with caplog.at_level(logging.WARNING, logger="brain-assist.turn"):
        r = client.post("/v1/assist", json={"text": "What do I have to do today?"}, headers=A)
    assert r.status_code == 200, r.text
    assert time.perf_counter() - t0 < 10
    assert any("prefetch tools timed out" in x.getMessage() for x in caplog.records)


def test_persona_cold_start_is_bounded_and_parallel(monkeypatch, caplog):
    monkeypatch.setenv("PERSONA_BUDGET_S", "0.2")
    brain._PERSONA.clear()

    async def hang(_u):
        await asyncio.sleep(60)

    async def reg():
        return {"users": {"a": {"kind": "human"}, "b": {"kind": "human"}, "c": {"kind": "human"}}}

    class P:
        @staticmethod
        def personal_users(_k):
            return ["a", "b", "c"]

    monkeypatch.setattr(brain, "persona", hang)
    monkeypatch.setattr(brain, "registry", reg)
    t0 = time.perf_counter()
    with caplog.at_level(logging.WARNING, logger="brain-assist.prompt"):
        out = asyncio.run(prompt.persona_text(P()))
    assert out == ""
    assert time.perf_counter() - t0 < 1.0        # not 3 x the budget
    assert sum("persona lookup timed out" in r.getMessage() for r in caplog.records) == 3
    # the failure is remembered briefly, so the next turn does not wait again
    assert all(brain._PERSONA[u][1] == "" for u in "abc")
