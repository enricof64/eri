# SPDX-License-Identifier: AGPL-3.0-only
"""Chat turns outlive their WebSocket (SPEC §16.8): a disconnect does not
cancel a `chat`/`api` turn, a reconnecting client re-attaches with `attach`,
and a turn that ends with nobody attached is notified. The Assist keeps the
old rule (disconnect = barge-in = cancel)."""
import asyncio
import json
import threading
import time

import pytest

from assist import notify, orchestrator
from conftest import bearer

H = bearer("sbmcp_e")


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None):
        self.sent.append({"user_id": user_id, "payload": payload, "category": category,
                          "channel": channel, "source": source})
        return notify.DeliveryResult(user_id=user_id, category=category or "job",
                                     requested="push", delivered=True, notification_id="n1")


class Gate:
    """A model step that writes a first part, then waits for the test."""

    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()

    async def step(self, st, tools, on_delta):
        await on_delta("First part. ")
        self.started.set()
        await asyncio.to_thread(self.release.wait, 10)
        await on_delta("Second part.")
        return {"message": {"role": "assistant", "content": "First part. Second part."},
                "ms": 1, "usage": {}, "first_token_ms": 1}


@pytest.fixture
def env(fake, monkeypatch):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    gate = Gate()
    monkeypatch.setattr(orchestrator, "_llm_step", gate.step)
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    yield {"gate": gate, "notify": fn}
    gate.release.set()


def _connect(client):
    return client.websocket_connect("/v1/assist/ws", headers=H)


def _hello(ws, client_name="chat", **extra):
    ws.send_text(json.dumps({"type": "hello", "device_id": "t", "tts": False,
                             "audio_format": "pcm16_16k", "client": client_name, **extra}))
    ready = json.loads(ws.receive_text())
    assert ready["type"] == "ready"
    return ready


def _recv_until(ws, types):
    out = []
    while True:
        d = json.loads(ws.receive_text())
        out.append(d)
        if d["type"] in types:
            return out


def _start_turn(ws, turn_id="t1", cid=None):
    """Sends a turn and returns its conversation id once the first text arrived."""
    msg = {"type": "text", "turn_id": turn_id, "text": "Write a long answer"}
    if cid:
        msg["conversation_id"] = cid
    ws.send_text(json.dumps(msg))
    msgs = _recv_until(ws, ("text_delta",))
    started = [m for m in msgs if m["type"] == "turn_started"]
    assert started and started[0]["turn_id"] == turn_id
    return started[0]["conversation_id"]


def _wait(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def _assistant_texts(client, cid):
    r = client.get(f"/v1/history/conversations/{cid}", headers=H)
    if r.status_code != 200:
        return []
    return [m["content"] for m in r.json()["messages"] if m["role"] == "assistant"]


def test_chat_disconnect_keeps_turn_running_and_notifies(client, env):
    gate = env["gate"]
    with _connect(client) as ws:
        _hello(ws)
        cid = _start_turn(ws)
        assert client.get(f"/v1/history/conversations/{cid}/turn", headers=H).json()["status"] == "streaming"
    # the socket is closed: the turn goes on in the background
    gate.release.set()
    assert _wait(lambda: _assistant_texts(client, cid) == ["First part. Second part."])
    assert _wait(lambda: env["notify"].sent)
    n = env["notify"].sent[0]
    assert n["user_id"] == "erin" and n["category"] == "message" and n["channel"] is None
    assert n["payload"]["title"].startswith("ERI ha risposto: ")
    assert n["payload"]["deep_link"] == f"brain://chat/{cid}"
    assert "Second part." in n["payload"]["body"]
    st = client.get(f"/v1/history/conversations/{cid}/turn", headers=H).json()
    assert st["status"] == "done" and st["turn_id"] == "t1"


def test_no_push_when_the_conversation_is_on_screen_in_another_client(client, env):
    """The socket that started the turn died, but the chat shows the
    conversation on a newer one (reconnected, not yet attached): no
    «ERI ha risposto», that client gets `turn_state` and reloads."""
    gate = env["gate"]
    with _connect(client) as ws1:
        _hello(ws1)
        cid = _start_turn(ws1)
    with _connect(client) as ws2:
        _hello(ws2)
        ws2.send_text(json.dumps({"type": "view", "conversation_id": cid, "visible": True}))
        time.sleep(0.2)
        gate.release.set()
        st = _recv_until(ws2, ("turn_state",))[-1]
        assert st["conversation_id"] == cid and st["status"] == "done" and st["turn_id"] == "t1"
    assert _wait(lambda: _assistant_texts(client, cid) == ["First part. Second part."])
    time.sleep(0.2)
    assert env["notify"].sent == []


def test_a_hidden_viewer_does_not_stop_the_push(client, env):
    gate = env["gate"]
    with _connect(client) as ws1:
        _hello(ws1)
        cid = _start_turn(ws1)
    with _connect(client) as ws2:
        _hello(ws2)
        ws2.send_text(json.dumps({"type": "view", "conversation_id": cid, "visible": False}))
        time.sleep(0.2)
        gate.release.set()
        assert _wait(lambda: env["notify"].sent)
    assert env["notify"].sent[0]["payload"]["deep_link"] == f"brain://chat/{cid}"


def test_grace_lets_a_reconnecting_client_take_the_answer(client, env, monkeypatch):
    """The push waits TURN_NOTIFY_GRACE_S: a client that attaches meanwhile
    (the phone was reconnecting) gets the answer and there is no push."""
    monkeypatch.setenv("TURN_NOTIFY_GRACE_S", "1.5")
    gate = env["gate"]
    with _connect(client) as ws1:
        _hello(ws1)
        cid = _start_turn(ws1)
    gate.release.set()
    assert _wait(lambda: _assistant_texts(client, cid) == ["First part. Second part."])
    with _connect(client) as ws2:
        _hello(ws2)
        ws2.send_text(json.dumps({"type": "attach", "conversation_id": cid}))
        st = json.loads(ws2.receive_text())
        assert st["type"] == "turn_state" and st["status"] == "done"
        time.sleep(2.0)
    assert env["notify"].sent == []


def test_grace_still_pushes_when_nobody_comes_back(client, env, monkeypatch):
    monkeypatch.setenv("TURN_NOTIFY_GRACE_S", "0.3")
    gate = env["gate"]
    with _connect(client) as ws1:
        _hello(ws1)
        cid = _start_turn(ws1)
    gate.release.set()
    assert _wait(lambda: env["notify"].sent)
    assert env["notify"].sent[0]["payload"]["deep_link"] == f"brain://chat/{cid}"


def test_reattach_replays_partial_text_and_streams_the_rest(client, env):
    gate = env["gate"]
    with _connect(client) as ws1:
        _hello(ws1)
        cid = _start_turn(ws1)
    with _connect(client) as ws2:
        _hello(ws2, conversation_id=cid)
        ws2.send_text(json.dumps({"type": "attach", "conversation_id": cid}))
        snap = json.loads(ws2.receive_text())
        assert snap["type"] == "turn_state" and snap["status"] == "streaming"
        assert snap["turn_id"] == "t1" and snap["conversation_id"] == cid
        assert snap["text"] == "First part. " and snap["user_text"] == "Write a long answer"
        gate.release.set()
        msgs = _recv_until(ws2, ("done",))
        deltas = "".join(m["delta"] for m in msgs if m["type"] == "text_delta")
        assert deltas == "Second part."
        done = msgs[-1]
        assert done["turn_id"] == "t1" and done["conversation_id"] == cid
    assert _assistant_texts(client, cid) == ["First part. Second part."]
    assert env["notify"].sent == []          # a client was attached at the end


def test_attach_after_the_turn_ended_reports_done(client, env):
    env["gate"].release.set()
    with _connect(client) as ws:
        _hello(ws)
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "hi"}))
        msgs = _recv_until(ws, ("done",))
        cid = msgs[-1]["conversation_id"]
        ws.send_text(json.dumps({"type": "attach", "conversation_id": cid}))
        st = json.loads(ws.receive_text())
        assert st["type"] == "turn_state" and st["status"] == "done" and st["turn_id"] == "t1"
        ws.send_text(json.dumps({"type": "attach", "conversation_id": "nope"}))
        assert json.loads(ws.receive_text())["code"] == "history.not_found"
    assert env["notify"].sent == []


def test_explicit_stop_still_cancels_a_chat_turn(client, env):
    # created first, as the apps do: the conversation exists without answers
    cid = client.post("/v1/history/conversations", json={}, headers=H).json()["id"]
    with _connect(client) as ws:
        _hello(ws)
        assert _start_turn(ws, cid=cid) == cid
        ws.send_text(json.dumps({"type": "cancel", "turn_id": "t1"}))
        done = _recv_until(ws, ("done",))[-1]
        assert done["cancelled"] is True
    env["gate"].release.set()
    time.sleep(0.3)
    # SPEC §16.8.1: a CHAT (background) client's cancelled turn is
    # intentionally forgotten — the outbox keeps the message until it is
    # visible, and cancelling forgets it: no note (the assist client is the
    # opposite, §16.8.2).
    assert _assistant_texts(client, cid) == []
    body = client.get(f"/v1/history/conversations/{cid}", headers=H).json()
    assert body["messages"] == []
    st = client.get(f"/v1/history/conversations/{cid}/turn", headers=H).json()
    assert st["status"] == "error" and st["error"] == "cancelled"
    assert env["notify"].sent == []


def test_assist_disconnect_still_cancels(client, env):
    with _connect(client) as ws:
        _hello(ws, client_name="assist")
        ws.send_text(json.dumps({"type": "text", "turn_id": "a1", "text": "Write a long answer"}))
        msgs = _recv_until(ws, ("text_delta",))
        cid = [m for m in msgs if m["type"] == "turn_started"][0]["conversation_id"]
    env["gate"].release.set()
    time.sleep(0.3)
    # SPEC §16.8: a disconnect no longer eats the turn — its request stays
    # recorded, closed by a note.
    from assist.history import service as history
    assert history.store().get_conversation(cid) is not None
    assert _assistant_texts(client, cid) == [
        "Turno interrotto prima di rispondere: la richiesta non è stata eseguita."]
    body = client.get(f"/v1/history/conversations/{cid}", headers=H).json()
    assert any(m["role"] == "user" and m["content"] == "Write a long answer" for m in body["messages"])
    assert env["notify"].sent == []
    from assist import turns
    assert turns.running(cid) is None


# ── a message re-sent by the phone (SPEC §16.8.1) ───────────────────────────
# Field report 2026-10-14: a message sent while brain-assist was being
# recreated by a deploy vanished. The phone now keeps it until the server has
# stored it and re-sends it with the SAME turn_id; the server must never answer
# it twice.

class CountingGate(Gate):
    def __init__(self):
        super().__init__()
        self.calls = 0

    async def step(self, st, tools, on_delta):
        self.calls += 1
        return await super().step(st, tools, on_delta)


@pytest.fixture
def counting(env, monkeypatch):
    gate = CountingGate()
    monkeypatch.setattr(orchestrator, "_llm_step", gate.step)
    yield gate
    gate.release.set()


def test_a_resent_message_of_a_running_turn_attaches_instead_of_running_twice(client, env, counting):
    with _connect(client) as ws1:
        _hello(ws1)
        cid = _start_turn(ws1)
    with _connect(client) as ws2:
        _hello(ws2, conversation_id=cid)
        ws2.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "Write a long answer",
                                  "conversation_id": cid}))
        snap = json.loads(ws2.receive_text())
        assert snap["type"] == "turn_state" and snap["status"] == "streaming" and snap["turn_id"] == "t1"
        counting.release.set()
        msgs = _recv_until(ws2, ("done",))
        assert msgs[-1]["turn_id"] == "t1"
    assert counting.calls == 1
    assert _assistant_texts(client, cid) == ["First part. Second part."]


def test_a_resent_message_already_answered_is_not_answered_again(client, env, counting):
    counting.release.set()
    with _connect(client) as ws:
        _hello(ws)
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "hi"}))
        cid = _recv_until(ws, ("done",))[-1]["conversation_id"]
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "hi", "conversation_id": cid}))
        st = json.loads(ws.receive_text())
        assert st["type"] == "turn_state" and st["status"] == "done" and st["turn_id"] == "t1"
    assert counting.calls == 1
    assert _assistant_texts(client, cid) == ["First part. Second part."]


def test_a_turn_interrupted_by_a_restart_runs_when_sent_again(client, env, counting):
    from assist.history import service as history
    cid = client.post("/v1/history/conversations", json={}, headers=H).json()["id"]
    # the process died mid-turn: the row says streaming, nothing is running
    history.set_turn_status(cid, "erin", "t1", "streaming")
    assert client.get(f"/v1/history/conversations/{cid}/turn", headers=H).json()["error"] == "interrupted"
    counting.release.set()
    with _connect(client) as ws:
        _hello(ws)
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "hi", "conversation_id": cid}))
        assert _recv_until(ws, ("done",))[-1]["turn_id"] == "t1"
    assert counting.calls == 1
    assert _assistant_texts(client, cid) == ["First part. Second part."]


def test_someone_else_cannot_attach_by_reusing_a_turn_id(client, env, fake, counting):
    fake.add_token("sbmcp_f", "frank", ["frank"])
    with _connect(client) as ws1:
        _hello(ws1)
        cid = _start_turn(ws1)
    from assist import turns
    assert turns.seen(cid, "t1", "erin") == "running"
    assert turns.seen(cid, "t1", "frank") is None
    assert turns.seen(cid, "other", "erin") is None
    counting.release.set()
    assert _wait(lambda: _assistant_texts(client, cid) == ["First part. Second part."])
    assert turns.seen(cid, "t1", "erin") == "done"
    assert turns.seen(cid, "t1", "frank") is None


# ── shutdown: a deploy waits for the answers being written ──────────────────

def test_shutdown_waits_for_running_turns_then_gives_up():
    from assist import turns

    async def go():
        quick, slow = turns.TurnRun("q", "erin", "chat"), turns.TurnRun("s", "erin", "chat")
        quick.task = asyncio.create_task(asyncio.sleep(0.05))
        slow.task = asyncio.create_task(asyncio.sleep(5))
        turns._RUNS.update({"c-quick": quick})
        assert await turns.drain(2.0) == 0 and quick.task.done()
        turns._RUNS.update({"c-slow": slow})
        assert await turns.drain(0.05) == 1
        assert await turns.drain(0) == 1            # 0 = do not wait
        slow.task.cancel()
        turns._RUNS.pop("c-quick", None)
        turns._RUNS.pop("c-slow", None)

    asyncio.run(go())


def test_drain_seconds(monkeypatch):
    from assist import turns
    monkeypatch.delenv("TURN_DRAIN_S", raising=False)
    assert turns.drain_seconds() == 20.0
    monkeypatch.setenv("TURN_DRAIN_S", "0")
    assert turns.drain_seconds() == 0.0
    monkeypatch.setenv("TURN_DRAIN_S", "x")
    assert turns.drain_seconds() == 20.0
