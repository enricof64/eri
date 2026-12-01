# SPDX-License-Identifier: AGPL-3.0-only
"""2026-10-25 (A, B, C): Turn errors, truncation fallback, auto_resume model."""
import json
import os
import sqlite3
import types

import pytest

from conftest import bearer

from assist.history import service as svc
from assist.errors import ApiError

A = bearer("sbmcp_alice")


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    return fake


def _new_conversation(client, fake):
    fake.llm_reply("Ok.")
    r = client.post("/v1/assist", json={"text": "domanda"}, headers=A)
    assert r.status_code == 200, r.text
    return r.json()["conversation_id"]


def _rows(cid):
    c = sqlite3.connect(os.environ["CHAT_HISTORY_STORE"])
    try:
        return c.execute("SELECT id, role, content, meta FROM messages "
                         "WHERE conversation_id=? ORDER BY seq", (cid,)).fetchall()
    finally:
        c.close()


def _meta(meta_json):
    """Parse meta JSON string."""
    if isinstance(meta_json, str):
        return json.loads(meta_json)
    return meta_json or {}


# ── (A) Deduplication by turn_id ──────────────────────────────────────────

def test_dedup_user_message_by_turn_id(client, fake, users):
    """2026-10-25 (A3): record_interrupted deduplicates by turn_id."""
    cid = _new_conversation(client, fake)
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False, device_tools={})
    b = svc.Binding(conversation_id=cid, owner="alice", channel="app")

    # Record first time
    turn_id = "test-dedup-123"
    out1 = svc.record_interrupted(b, sess, "duplicate message", "text",
                                  "Note 1", turn_id=turn_id)
    assert out1 is not None
    user_id_1 = out1["user_id"]

    # Record second time with same turn_id
    out2 = svc.record_interrupted(b, sess, "duplicate message", "text",
                                  "Note 2", turn_id=turn_id)
    assert out2 is not None
    user_id_2 = out2["user_id"]

    # Should be the SAME user message
    assert user_id_1 == user_id_2, "Should reuse user message for same turn_id"

    rows = _rows(cid)
    user_msgs = [r for r in rows if r[1] == "user" and "duplicate message" in r[2]]
    assert len(user_msgs) == 1, f"Should be only 1 user message, got {len(user_msgs)}"


def test_record_interrupted_with_attachments_and_error(client, fake, users):
    """2026-10-25 (A2): record_interrupted stores attachments and error in meta."""
    cid = _new_conversation(client, fake)
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False, device_tools={})
    b = svc.Binding(conversation_id=cid, owner="alice", channel="app")

    attachments = [{"name": "file.txt", "mime": "text/plain", "size": 100, "kind": "file"}]
    out = svc.record_interrupted(b, sess, "message with file", "text", "Error: timeout",
                                attachments=attachments, turn_id="t1", error="llm.timeout")
    assert out is not None

    rows = _rows(cid)
    # Check user message has turn_id in meta
    user_rows = [r for r in rows if r[1] == "user"]
    assert user_rows, "User message recorded"
    meta = _meta(user_rows[-1][3])
    assert meta.get("turn_id") == "t1", "turn_id in user message meta"

    # Check note has error in meta
    note_rows = [r for r in rows if r[1] == "assistant"]
    assert note_rows, "Note recorded"
    meta = _meta(note_rows[-1][3])
    assert meta.get("error") == "llm.timeout", "error in note meta"


def test_set_turn_status_research_does_not_overwrite_error(fake, users):
    """2026-10-25 (A4): research-mode turn_status does not overwrite error."""
    st = svc.store()
    cid = "conv-test-abc123"

    # Create a conversation
    st.create_conversation("alice", "assist", cid=cid, title="Test")

    # Set an error status on a non-research turn
    st.set_turn_status(cid, "user-1", "turn-normal", "error", error="llm.timeout")
    row = st.get_turn_status(cid)
    assert row["turn_id"] == "turn-normal"
    assert row["status"] == "error"

    # Try to overwrite with a research turn - should NOT succeed
    st.set_turn_status(cid, "user-1", "research-xyz", "done")
    row = st.get_turn_status(cid)

    # Should NOT be overwritten
    assert row["turn_id"] == "turn-normal", "Research turn should not overwrite error status"
    assert row["status"] == "error"


def test_set_turn_status_research_overwrites_research(fake, users):
    """2026-10-25 (A4): research-mode turn_status CAN overwrite another research."""
    st = svc.store()
    cid = "conv-test-research-123"

    # Create a conversation
    st.create_conversation("alice", "assist", cid=cid, title="Test")

    # Set a research status
    st.set_turn_status(cid, "user-1", "research-abc", "streaming")
    row = st.get_turn_status(cid)
    assert row["turn_id"] == "research-abc"

    # Overwrite with another research turn - should succeed
    st.set_turn_status(cid, "user-1", "research-xyz", "done")
    row = st.get_turn_status(cid)
    assert row["turn_id"] == "research-xyz"
    assert row["status"] == "done"


# ── Existing test files don't need modification for (B) and (C) ──────────────
# The test_agent_resume.py tests cover truncation scenarios.
# The auto_resume model choice is tested implicitly in integration tests.


# ── a failing turn keeps the message (chat clients too) ─────────────────────

@pytest.mark.parametrize("client_name", ["chat", "app"])
def test_llm_timeout_keeps_the_user_message(client, fake, users, monkeypatch, client_name):
    cid = _new_conversation(client, fake)
    from assist import llm

    async def boom(*a, **k):
        raise ApiError(504, "llm.timeout", "the model did not answer in time")
        yield  # pragma: no cover - makes it an async generator

    async def boom_chat(*a, **k):
        raise ApiError(504, "llm.timeout", "the model did not answer in time")

    monkeypatch.setattr(llm, "chat_stream", boom)
    monkeypatch.setattr(llm, "chat", boom_chat)
    r = client.post("/v1/assist", json={"text": "question about houseplants", "conversation_id": cid,
                                        "client": client_name}, headers=A)
    assert r.status_code >= 500
    rows = _rows(cid)
    users_msgs = [x for x in rows if x[1] == "user" and x[2] == "question about houseplants"]
    assert len(users_msgs) == 1
    note = rows[-1]
    assert note[1] == "assistant" and "Riprova" in note[2]
    assert _meta(note[3]).get("error", "").startswith("llm.timeout")


def test_auto_resume_turn_uses_the_default_model(client, fake, users):
    from assist import orchestrator
    from assist.auth import Principal
    from assist.config import settings
    import asyncio
    p = Principal("alice", ("alice",), "app-alice", "alice")
    sess = orchestrator.get_session(p, None)
    fake.llm_reply("Done.")
    asyncio.run(orchestrator.start_turn(p, sess, "[Esito dell'approvazione] Fatto", model="eri-high",
                                        client="chat", channel={"client": "chat", "auto_resume": True}))
    assert fake.llm_requests[-1]["model"] == settings().model_default
