# SPDX-License-Identifier: AGPL-3.0-only
"""Approval auto-continuation loop prevention (2026-10-25).

Stop expired approvals from restarting the chat, coalesce multiple outcomes
into one turn, respect chain limits, and prevent re-requesting denied actions.
"""
import asyncio
import time

import pytest

from conftest import bearer
from test_agent_resume import AGENTS, _approve, _messages, _setup, _wait_answer, phone  # noqa: F401
from test_openapi import ALICE, add_api, api_url, env  # noqa: F401 - fixtures

from assist import approvals, autoresume, orchestrator, turns

H = bearer("sbmcp_alice")


@pytest.fixture(autouse=True)
def _short_debounce(monkeypatch):
    """Make debounce 50ms for tests (default 3s)."""
    monkeypatch.setenv("AUTORESUME_DEBOUNCE_S", "0.05")
    monkeypatch.setenv("AUTORESUME_MAX_CHAIN", "1")
    autoresume.reset()
    turns.reset()
    yield
    autoresume.reset()
    turns.reset()


def test_expired_approval_adds_silent_note_no_turn(client, fake, env, phone):  # noqa: F811
    """An expired approval does NOT start a continuation (2026-10-25)."""
    aid, read, write, wargs = _setup(client, env, AGENTS[0].values[0])
    fake.llm_reply("", [(write, wargs)])
    fake.llm_reply("Asked on the phone.")
    d = client.post("/v1/assist", headers=H, json={"text": "do it", "agent_id": aid,
                                                   "client": "chat"}).json()
    cid = d["conversation_id"]
    n = len(fake.llm_requests)

    # Force the approval to expire
    r = approvals.get(phone.sent[-1]["payload"]["approval"]["id"])
    approvals._write("UPDATE approvals SET status='expired' WHERE id=?", (r["id"],))
    r = approvals.get(r["id"])
    assert r["status"] == "expired"

    # Trigger the sweep (the outcome dispatch)
    asyncio.run(approvals.sweep())

    # Wait for any background tasks
    for _ in range(100):
        time.sleep(0.02)
        if turns.running(cid) is None:
            break

    msgs = _messages(client, cid)
    # No new LLM request (no continuation)
    assert len(fake.llm_requests) == n, f"got {len(fake.llm_requests)} instead of {n}"
    # Outcome in the timeline as silent note (role=assistant)
    outcomes = [m for m in msgs if (m["content"] or "").startswith("[Esito")]
    assert len(outcomes) == 1, f"got {len(outcomes)} outcomes: {[m['content'][:60] for m in outcomes]}"
    assert outcomes[0]["role"] == "assistant"
    assert outcomes[0]["kind"] == "approval_outcome"
    # No turn running
    assert turns.running(cid) is None


def test_continuation_after_execution(client, fake, env, phone):  # noqa: F811
    """An executed approval starts a continuation turn (2026-10-25)."""
    aid, read, write, wargs = _setup(client, env, AGENTS[0].values[0])
    fake.llm_reply("", [(write, wargs)])
    fake.llm_reply("Asked on the phone.")
    d = client.post("/v1/assist", headers=H, json={"text": "do it", "agent_id": aid,
                                                   "client": "chat"}).json()
    cid = d["conversation_id"]
    n = len(fake.llm_requests)

    # Approve the request
    app_id = phone.sent[-1]["payload"]["approval"]["id"]
    fake.llm_reply("All done.")
    _approve(client, phone)

    # Wait for continuation
    for _ in range(200):
        time.sleep(0.02)
        if turns.running(cid) is None and len(fake.llm_requests) > n:
            break

    msgs = _messages(client, cid)
    # We should have at least one new LLM request (continuation)
    assert len(fake.llm_requests) >= n + 1, f"got {len(fake.llm_requests) - n} extra"
    # Outcome in timeline
    outcomes = [m for m in msgs if (m["content"] or "").startswith("[Esito")]
    assert len(outcomes) >= 1, f"got {len(outcomes)} outcomes"
    assert outcomes[0]["role"] == "user", "outcome should be user-side (starts continuation)"


def test_reserve_makes_running_synchronous(client, fake, env):  # noqa: F811
    """turns.reserve makes turns.running(cid) non-None before the task runs."""
    cid = "test-conv"
    run = turns.TurnRun("t-test", "alice", "chat", "test")

    # Before reserve, running returns None
    assert turns.running(cid) is None

    # After reserve, it returns the run immediately
    turns.reserve(cid, run)
    assert turns.running(cid) is run

    # Cleanup
    turns._RUNS.clear()


def test_fingerprint_for_recently_refused():
    """_fingerprint function enables recently_refused duplicate detection (2026-10-25)."""
    # Test that _fingerprint produces consistent output
    fp1 = approvals._fingerprint("ops", "restart", "llama-swap", None)
    fp2 = approvals._fingerprint("ops", "restart", "llama-swap", None)
    assert fp1 == fp2, "same request should have same fingerprint"

    # Different arguments should have different fingerprints
    fp3 = approvals._fingerprint("ops", "restart", "mem0-api", None)
    assert fp1 != fp3, "different args should have different fingerprints"


def test_autoresume_reset():
    """autoresume.reset() clears pending state (2026-10-25)."""
    # Add some pending approvals
    autoresume._PENDING["cid1"] = [{"id": "r1"}]
    autoresume._CHAIN["cid1"] = (1, time.time())

    # Reset
    autoresume.reset()

    # Verify cleared
    assert len(autoresume._PENDING) == 0
    assert len(autoresume._CHAIN) == 0
    assert len(autoresume._FLUSH_TASKS) == 0


# ── coalescing and the chain limit, driven directly ─────────────────────────

class _Notes:
    def __init__(self):
        self.notes = []
        self.starts = []

    def install(self, monkeypatch):
        from assist.history import service as history
        monkeypatch.setattr(history, "can_note", lambda cid, owner: True)

        def append_note(cid, owner, content, kind, extra=None, role="assistant"):
            self.notes.append({"cid": cid, "content": content, "role": role, "extra": extra or {}})
            return f"m{len(self.notes)}"
        monkeypatch.setattr(history, "append_note", append_note)
        monkeypatch.setattr(approvals, "_session_note", lambda r, text: None)

        def start(row, cid, owner, prompt, note_id):
            self.starts.append((cid, prompt, note_id))
            run = turns.TurnRun("approval-x", owner, "chat", prompt)

            async def done():
                return None
            run.task = asyncio.ensure_future(done())
            return run
        monkeypatch.setattr(autoresume, "_start", start)
        return self


def _row(i, status="executed", cid="c1"):
    return {"id": f"a{i}", "owner": "alice", "conversation_id": cid, "status": status, "result": ""}


def test_three_outcomes_make_one_entry_and_one_turn(monkeypatch):
    n = _Notes().install(monkeypatch)

    async def scenario():
        for i in range(3):
            assert await autoresume.after_approval(_row(i), f"Fatto: item {i}", "ok", "") == "queued"
        await asyncio.sleep(0.2)
    asyncio.run(scenario())
    assert len(n.starts) == 1
    users = [x for x in n.notes if x["role"] == "user"]
    assert len(users) == 1 and all(f"item {i}" in users[0]["content"] for i in range(3))
    assert [a["approval_id"] for a in users[0]["extra"]["approvals"]] == ["a0", "a1", "a2"]


def test_chain_limit_needs_a_user_message(monkeypatch):
    n = _Notes().install(monkeypatch)          # AUTORESUME_MAX_CHAIN=1 (fixture)

    async def one(i):
        await autoresume.after_approval(_row(i), f"Fatto: item {i}", "ok", "")
        await asyncio.sleep(0.15)

    async def scenario():
        await one(1)
        await one(2)                           # no user message in between: no turn
        turns._USER_AT["c1"] = time.time() + 1  # the person wrote
        await one(3)
    asyncio.run(scenario())
    assert len(n.starts) == 2
    silent = [x for x in n.notes if x["extra"].get("silent")]
    assert len(silent) == 1 and "item 2" in silent[0]["content"]


def test_expiry_and_cancellation_never_start_a_turn(monkeypatch):
    n = _Notes().install(monkeypatch)

    async def scenario():
        await autoresume.after_approval(_row(1, "expired"), "Scaduta: x", "", "")
        await autoresume.after_approval(_row(2, "cancelled"), "Annullata: y", "", "")
        await asyncio.sleep(0.15)
    asyncio.run(scenario())
    assert n.starts == [] and len(n.notes) == 2
    assert all(x["role"] == "assistant" and x["extra"]["silent"] for x in n.notes)


def test_flush_waits_for_a_running_turn(monkeypatch):
    n = _Notes().install(monkeypatch)
    run = turns.TurnRun("t-user", "alice", "chat", "busy")
    turns.reserve("c1", run)

    async def scenario():
        await autoresume.after_approval(_row(1), "Fatto: item 1", "ok", "")
        await asyncio.sleep(0.15)
        assert n.starts == []                  # the person's turn is streaming
        await turns.finish(run, "done")
        await asyncio.sleep(0.15)
    asyncio.run(scenario())
    assert len(n.starts) == 1


def test_auto_resume_request_refused_after_a_recent_denial(client, fake, env, phone):  # noqa: F811
    payload = {"server_id": "srv", "tool": "conferma_rimozione", "args": {"token": "tok-1"},
               "preview": {"tool": "proponi_rimozione", "args": {"item_id": "1"}}}

    def create(channel, token):
        p = dict(payload, args={"token": token})
        return asyncio.run(approvals.create_custom(ALICE, channel, None, "mcp", "mcp", "queue.x",
                                                   "Remove item 1", p, "t", "b", "mcp"))
    first = create({}, "tok-1")
    assert first["status"] == "created"
    approvals._write("UPDATE approvals SET status='denied' WHERE id=?", (first["row"]["id"],))
    sent = len(phone.sent)
    again = create({"auto_resume": True}, "tok-2")      # same item, new token
    assert again["status"] == "recently_refused" and len(phone.sent) == sent
    assert create({}, "tok-3")["status"] == "created"  # the person asking again may


def _outcome_row(aid, status, created, cid="c-stale"):
    return {"id": aid, "owner": "alice", "conversation_id": cid, "status": status, "created": created,
            "result": "", "kind": "mcp"}


def test_outcome_of_older_requests_is_a_silent_note_when_the_person_moved_on(monkeypatch, caplog):
    """2026-12-11 10:14:56 -> 10:15:27: three cards were denied, the person asked again at once, and
    the continuation of the denial ran AFTER the new turn and said «all denied» while new cards were
    being approved. A turn newer than the requests: outcomes recorded, no turn, INFO log."""
    import logging
    from assist.history import service as history
    cid, t0 = "c-stale", time.time() - 250
    notes, started = [], []
    monkeypatch.setattr(history, "can_note", lambda c, o: True)
    monkeypatch.setattr(autoresume, "_note_only_impl", lambda row, c, o, prompt, extra: notes.append(row["id"]) or True)
    monkeypatch.setattr(autoresume, "_start", lambda *a, **k: started.append(a) or None)
    turns._USER_AT[cid] = t0 + 245                   # the person wrote again after the cards were asked
    with caplog.at_level(logging.INFO, logger="brain-assist.autoresume"):
        for i in range(3):
            asyncio.run(autoresume.after_approval(_outcome_row(f"d{i}", "denied", t0), "Negato", "", ""))
        asyncio.run(autoresume._flush(cid, "alice"))
    assert notes == ["d0", "d1", "d2"] and started == []
    assert any("without a turn (newer turn)" in r.message for r in caplog.records)


def test_outcome_continues_when_nothing_newer_exists(monkeypatch):
    from assist.history import service as history
    cid, t0 = "c-fresh", time.time() - 20
    notes, started = [], []
    monkeypatch.setattr(history, "can_note", lambda c, o: True)
    monkeypatch.setattr(history, "append_note", lambda *a, **k: "n1")
    monkeypatch.setattr(autoresume, "_note_only_impl", lambda row, c, o, prompt, extra: notes.append(row["id"]) or True)
    monkeypatch.setattr(autoresume, "_start", lambda *a, **k: started.append(a) or None)
    turns._USER_AT[cid] = t0 - 5                     # the turn that asked started BEFORE the request
    asyncio.run(autoresume.after_approval(_outcome_row("e0", "executed", t0, cid), "Fatto", "", ""))
    asyncio.run(autoresume._flush(cid, "alice"))
    assert notes == [] and len(started) == 1
