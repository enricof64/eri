# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §16.8: a cancelled pill turn still records its request — the user
message plus a short assistant note — so the next turn knows it was never
executed. Fictional users only."""
import json
import os
import sqlite3
import types

import pytest

from conftest import bearer

from assist.history import service as svc

A = bearer("sbmcp_alice")
NOTE = "Turno interrotto prima di rispondere: la richiesta non è stata eseguita."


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


def test_interrupted_turn_records_request_and_note(client, fake, users):
    cid = _new_conversation(client, fake)
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False, device_tools={})
    b = svc.Binding(conversation_id=cid, owner="alice", channel="app")
    out = svc.record_interrupted(b, sess, "chiama Bob", "voice", NOTE)
    assert out is not None and out["user_id"] and out["note_id"]
    rows = _rows(cid)
    assert rows[-1][1] == "assistant" and rows[-1][2] == NOTE
    assert '"interrupted"' in rows[-1][3]
    assert rows[-2][1] == "user" and rows[-2][2] == "chiama Bob"
    assert '"interrupted"' in rows[-2][3] and '"voice"' in rows[-2][3]


def test_interrupted_turn_without_binding_or_text_is_a_noop(fake, users):
    sess = types.SimpleNamespace(conversation_id=None, conversation_new=False, device_tools={})
    assert svc.record_interrupted(None, sess, "chiama Bob", "text", NOTE) is None
    assert svc.record_interrupted(None, sess, "  ", "text", NOTE) is None


def test_interrupted_note_never_breaks_a_turn(client, fake, users):
    # A conversation moved to the trash is not written (like a normal turn).
    cid = _new_conversation(client, fake)
    r = client.delete(f"/v1/history/conversations/{cid}", headers=A)
    assert r.status_code == 200, r.text
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False, device_tools={})
    b = svc.Binding(conversation_id=cid, owner="alice", channel="app")
    assert svc.record_interrupted(b, sess, "chiama Bob", "text", NOTE) is None


def _st(sess, cid, client="assist", executed=None):
    """A minimal turn state mid-flight in a conversation `cid`."""
    from assist.orchestrator import TurnState
    binding = svc.Binding(conversation_id=cid, owner="alice", channel="app")
    return TurnState(messages=[{"role": "user", "content": "chiama Bob"}],
                     tools=[], model="m", route=None,
                     ctx=types.SimpleNamespace(session=sess, turn_id="t9"), t0=0.0,
                     turn_id="t9", user_compact="chiama Bob", user_index=0,
                     binding=binding, input_kind="voice", client=client,
                     executed=dict(executed or {}))


def test_interrupted_turn_reports_the_actions_that_ran(client, fake, users):
    """SPEC §16.8.2: an action that already ran (even across a pause and a
    resume of the turn) is never reported as unexecuted."""
    from assist.orchestrator import note_interrupted
    cid = _new_conversation(client, fake)
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False,
                                 device_tools={}, history=[])
    st = _st(sess, cid, executed={"set_timer": True})
    note_interrupted(st)
    assert st.recorded is True
    assert any(m["role"] == "assistant" and "eseguite set_timer" in m["content"]
               for m in sess.history)
    assert _rows(cid)[-1][2].startswith("Turno interrotto: eseguite set_timer")

    # idempotent: a second call never records again
    note_interrupted(st)
    assert len(_rows(cid)) == 4


def test_interrupted_turn_closes_unanswered_tool_calls(client, fake, users):
    """SPEC §16.8.2: the in-memory context keeps provider-valid sequences:
    every tool call the interrupted turn made has its result (a synthetic
    «not executed» one if it never arrived)."""
    from assist.orchestrator import note_interrupted
    cid = _new_conversation(client, fake)
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False,
                                 device_tools={}, history=[])
    st = _st(sess, cid)
    st.messages = [{"role": "user", "content": "chiama Bob"},
                   {"role": "assistant", "content": "", "tool_calls": [
                       {"id": "call_1", "type": "function",
                        "function": {"name": "send_sms", "arguments": "{}"}},
                       {"id": "call_2", "type": "function",
                        "function": {"name": "call", "arguments": "{}"}}]},
                   {"role": "tool", "tool_call_id": "call_1", "content": "SMS inviato"}]
    note_interrupted(st)
    i = next(i for i, m in enumerate(sess.history) if m.get("tool_calls"))
    answered = {m.get("tool_call_id") for m in sess.history[i + 1:]
                if m.get("role") == "tool"}
    assert {"call_1", "call_2"} <= answered
    synthetic = [m for m in sess.history if m.get("tool_call_id") == "call_2"]
    assert synthetic and "Not run:" in synthetic[0]["content"]
    assert sess.history[-1]["role"] == "assistant" and "Turno interrotto" in sess.history[-1]["content"]


def test_interrupted_turn_in_the_prefetch_window(client, fake, users):
    """SPEC §16.8.2: a cancel before the turn state existed (prefetch,
    condensation) records the request too — nothing ran yet, and the note
    is built from the raw request."""
    from assist.orchestrator import note_interrupted
    cid = _new_conversation(client, fake)
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False,
                                 device_tools={}, history=[])
    binding = svc.Binding(conversation_id=cid, owner="alice", channel="app")
    note_interrupted(None, client="assist", sess=sess, binding=binding,
                     text="chiama Bob", input_kind="voice")
    rows = _rows(cid)
    assert rows[-1][1] == "assistant" and "Turno interrotto" in rows[-1][2]
    assert rows[-2][1] == "user" and rows[-2][2] == "chiama Bob"
    assert json.loads(rows[-2][3]) == {"input": "voice", "interrupted": True}
    assert [(m["role"], m["content"]) for m in sess.history] == [
        ("user", "chiama Bob"),
        ("assistant", NOTE)]


def test_interrupted_turn_of_a_background_client_is_discarded(client, fake, users):
    """SPEC §16.8.1/16.8.2: chat and api are background clients — their
    cancelled turns are forgotten (no note, no in-memory copy), both from
    a running turn and from the prefetch window."""
    from assist.orchestrator import note_interrupted
    cid = _new_conversation(client, fake)
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False,
                                 device_tools={}, history=[])
    st = _st(sess, cid, client="chat")
    note_interrupted(st)
    assert st.recorded is False and sess.history == []
    note_interrupted(None, client="api", sess=sess,
                     binding=svc.Binding(conversation_id=cid, owner="alice", channel="app"),
                     text="chiama Bob")
    assert sess.history == []
    assert len(_rows(cid)) == 2                    # only the baseline turn


def test_interrupted_turn_carries_the_stored_message_ids(client, fake, users):
    """SPEC §16.8.2/§34: the in-memory copy carries the stored ids, so a
    later condensation can end its summary exactly there."""
    from assist.orchestrator import note_interrupted
    cid = _new_conversation(client, fake)
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False,
                                 device_tools={}, history=[])
    st = _st(sess, cid)
    note_interrupted(st)
    first, last = sess.history[0], sess.history[-1]
    assert first.get("_mid") and last.get("_mid")
    assert {first["_mid"], last["_mid"]} <= {r[0] for r in _rows(cid)}


def test_interrupted_first_turn_keeps_the_binding_title(client, fake, users):
    """SPEC §16.8.2: creating the conversation from an interrupted first
    turn uses the binding's title (a daily conversation keeps its day), not
    the raw request."""
    import uuid
    cid = uuid.uuid4().hex
    binding = svc.Binding(conversation_id=cid, owner="alice", channel="app",
                          title="Venerdì 17 ottobre 2026", title_source="channel")
    sess = types.SimpleNamespace(conversation_id=None, conversation_new=True,
                                 device_tools={})
    out = svc.record_interrupted(binding, sess, "chiama Bob", "voice", NOTE)
    assert out is not None and out["conversation_id"] == cid
    conv = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["conversation"]
    assert conv["title"] == "Venerdì 17 ottobre 2026" and conv["title_source"] == "channel"
