# SPDX-License-Identifier: MPL-2.0
"""SPEC §843.6: a background job saves the tool results it got and a heartbeat, so an interrupted run
resumes from them and a silent `running` row is reaped. Every text here is invented."""
import asyncio
import json
import time

import httpx
import pytest

from assist import bgtasks
from assist.auth import Principal

P = Principal("erin", ("erin", "family"), "t", "erin+family")


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "bg.sqlite"))
    monkeypatch.setenv("BG_MAX_STEPS", "4")
    bgtasks._RUNNING.clear()
    yield
    bgtasks._RUNNING.clear()


def _searx(fake):
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"title": "Orbit launch", "url": "https://example.org/t", "content": "Launch on 3 March"}]})


def _tool_messages(body):
    return [m for m in body["messages"] if m.get("role") == "tool"]


def test_results_are_saved_as_the_job_goes_and_cleared_when_it_ends(client, fake):
    _searx(fake)
    row = bgtasks.enqueue(P, "find the Orbit launch date")
    tid = row["id"]
    fake.llm_reply("", tool_calls=[("web_search", {"query": "Orbit launch date"})])
    fake.llm_reply("It launches on 3 March.")
    seen = {}
    orig = bgtasks._save_step

    def spy(t, ctx, name, args, res):
        orig(t, ctx, name, args, res)
        seen["after"] = bgtasks._saved_steps(t)
    bgtasks._save_step = spy
    try:
        asyncio.run(bgtasks.process_next())
    finally:
        bgtasks._save_step = orig
    assert [s["name"] for s in seen["after"]] == ["web_search"]            # saved while the job ran
    assert bgtasks.get(tid)["status"] == "done"
    assert bgtasks._saved_steps(tid) == []                                  # not kept after the end
    assert "steps_done" not in bgtasks._public(bgtasks.get(tid), full=True)


def test_a_second_attempt_starts_from_the_saved_results(client, fake, monkeypatch):
    _searx(fake)
    row = bgtasks.enqueue(P, "find the Orbit launch date")
    tid = row["id"]
    cfg = bgtasks._cfg()
    # attempt 1: the tool ran, then the process "died" on the next model call
    fake.llm_reply("", tool_calls=[("web_search", {"query": "Orbit launch date"})])
    calls = {"n": 0}
    from assist import llm
    real = llm.chat

    async def dying(*a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("process died")
        return await real(*a, **k)
    monkeypatch.setattr(llm, "chat", dying)
    with pytest.raises(RuntimeError):
        asyncio.run(bgtasks._loop(P, row["goal"], cfg, tid))
    monkeypatch.setattr(llm, "chat", real)
    saved = bgtasks._saved_steps(tid)
    assert len(saved) == 1 and saved[0]["name"] == "web_search" and "3 March" in saved[0]["out"]
    # attempt 2: the model sees the earlier result as a tool message and answers without searching again
    fake.llm_reply("It launches on 3 March.")
    n_search = len([c for c in fake.calls if c.url.host == "searx"])
    text, steps = asyncio.run(bgtasks._loop(P, row["goal"], cfg, tid))
    assert "3 March" in text and steps == 1
    assert len([c for c in fake.calls if c.url.host == "searx"]) == n_search          # no second search
    body = fake.llm_requests[-1]
    tm = _tool_messages(body)
    assert tm and "3 March" in tm[0]["content"]
    roles = [m["role"] for m in body["messages"]]
    assert roles[-2:] == ["assistant", "tool"] and "user" not in roles[-2:]      # the data stays in a tool role


def test_only_read_only_background_tools_are_ever_saved(client, fake):
    row = bgtasks.enqueue(P, "turn off the lights")
    bgtasks._save_step(row["id"], None, "home_control", {"action": "off"}, ("c1", "home_control", "done", True, 1, {}))
    bgtasks._save_step(row["id"], None, "web_search", {"query": "x"}, ("c2", "web_search", "boom", False, 1, {}))
    assert bgtasks._saved_steps(row["id"]) == []                            # an effect tool and a failure: nothing
    bgtasks._save_step(row["id"], None, "weather", {}, ("c3", "weather", "x" * 5000, True, 1, {}))
    got = bgtasks._saved_steps(row["id"])
    assert len(got) == 1 and len(got[0]["out"]) == bgtasks.STEP_OUT_CHARS
    for i in range(bgtasks.STEPS_KEPT + 5):
        bgtasks._save_step(row["id"], None, "weather", {"i": i}, (f"d{i}", "weather", "ok", True, 1, {}))
    assert len(bgtasks._saved_steps(row["id"])) == bgtasks.STEPS_KEPT        # bounded


def test_replay_messages_keep_data_in_tool_role():
    assert bgtasks._replay_messages([]) == []
    msgs = bgtasks._replay_messages([{"id": "c1", "name": "weather", "args": {"q": 1}, "out": "20 C"}])
    assert [m["role"] for m in msgs] == ["assistant", "tool"]
    assert msgs[0]["tool_calls"][0]["function"]["name"] == "weather" and msgs[1]["content"] == "20 C"


def test_a_running_job_writes_a_heartbeat(client, fake, monkeypatch):
    monkeypatch.setattr(bgtasks, "HEARTBEAT_S", 0.01)
    row = bgtasks.enqueue(P, "slow thing")
    from assist import llm

    async def slow(*a, **k):
        await asyncio.sleep(0.15)
        return {"message": {"role": "assistant", "content": "done"}, "usage": {}, "ms": 1}
    monkeypatch.setattr(llm, "chat", slow)
    t0 = time.time()
    asyncio.run(bgtasks.process_next())
    hb = bgtasks._exec("SELECT heartbeat FROM bg_tasks WHERE id=?", (row["id"],))[0]["heartbeat"]
    assert hb is not None and hb >= t0 and bgtasks.get(row["id"])["status"] == "done"
    assert row["id"] not in bgtasks._RUNNING                                 # released at the end


def _running(tid, hb, attempts=1, origin=None):
    bgtasks._exec("UPDATE bg_tasks SET status='running', heartbeat=?, attempts=?, origin=? WHERE id=?",
                  (hb, attempts, origin, tid))


def test_reap_stale_requeues_once_then_fails_and_spares_the_living(client, fake):
    ids = [bgtasks.enqueue(P, f"job {i}")["id"] for i in range(3)]
    now = time.time()
    old = now - bgtasks.STALE_AFTER_S - 5
    _running(ids[0], old, attempts=1)
    _running(ids[1], old, attempts=2)
    _running(ids[2], now - 10, attempts=1)                                   # a fresh beat
    assert bgtasks.reap_stale(now) == 2
    assert bgtasks.get(ids[0])["status"] == "queued"                          # retried once
    failed = bgtasks.get(ids[1])
    assert failed["status"] == "failed" and failed["error"] and failed["finished"]
    assert bgtasks.get(ids[2])["status"] == "running"


def test_reap_stale_leaves_alone_a_job_of_this_process_a_code_task_and_an_old_row(client, fake):
    a, b, c = (bgtasks.enqueue(P, f"job {i}")["id"] for i in range(3))
    old = time.time() - bgtasks.STALE_AFTER_S - 5
    _running(a, old)
    bgtasks._RUNNING.add(a)                                                   # alive here, only slow to beat
    _running(b, old, origin=bgtasks.ORIGIN_CODE)                              # follows its session, never reaped
    bgtasks._exec("UPDATE bg_tasks SET status='running', heartbeat=NULL WHERE id=?", (c,))   # pre-heartbeat row
    assert bgtasks.reap_stale() == 0
    assert {bgtasks.get(x)["status"] for x in (a, b, c)} == {"running"}


def test_the_worker_loop_reaps_each_round(client, fake, monkeypatch):
    calls = []
    monkeypatch.setattr(bgtasks, "reap_stale", lambda *a, **k: calls.append(1) or 0)

    async def go():
        monkeypatch.setattr(bgtasks, "_WAKE", asyncio.Event())
        t = asyncio.ensure_future(bgtasks._worker())
        await asyncio.sleep(0.05)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass
    asyncio.run(go())
    assert calls


def test_the_new_columns_are_added_to_an_existing_store(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.sqlite"
    c = sqlite3.connect(path)
    c.execute(bgtasks._MIGRATIONS[0].sql)
    c.commit()
    c.close()
    monkeypatch.setenv("BG_STORE", str(path))
    bgtasks._exec("SELECT 1")
    cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(bg_tasks)")}
    assert {"heartbeat", "steps_done"} <= cols
