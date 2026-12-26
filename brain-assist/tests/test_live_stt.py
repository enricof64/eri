# SPDX-License-Identifier: MPL-2.0
"""SPEC §91: live partial transcripts (dictation socket and the Assist's voice turns)."""
import asyncio
import json
import time

import pytest

from assist import config
from assist.voice import live_stt


def _run(coro):
    return asyncio.run(coro)


# ── LivePartials, alone ─────────────────────────────────────────────────────
def _partials(audio, texts, **kw):
    sent, calls = [], []

    async def emit(t):
        sent.append(t)

    async def stt(pcm):
        calls.append(len(pcm))
        return texts.pop(0) if texts else ""

    lp = live_stt.LivePartials(audio, emit, stt, interval_s=0, **kw)
    return lp, sent, calls


def test_partials_wait_for_enough_new_audio():
    audio = bytearray()
    lp, sent, calls = _partials(audio, ["scrivi", "scrivi a Bianca"])

    async def go():
        await lp.step()                                   # nothing yet
        audio.extend(b"\0" * live_stt.BYTES_PER_S)       # 1 s
        await lp.step()
        await lp.step()                                   # no new audio: no call
        audio.extend(b"\0" * (live_stt.BYTES_PER_S // 4))
        await lp.step()                                   # 0.25 s new: under min_new
        audio.extend(b"\0" * live_stt.BYTES_PER_S)
        await lp.step()
    _run(go())
    assert sent == ["scrivi", "scrivi a Bianca"]
    assert len(calls) == 2


def test_partials_same_text_is_not_sent_twice():
    audio = bytearray(b"\0" * live_stt.BYTES_PER_S)
    lp, sent, _ = _partials(audio, ["ciao", "ciao"])

    async def go():
        await lp.step()
        audio.extend(b"\0" * live_stt.BYTES_PER_S)
        await lp.step()
    _run(go())
    assert sent == ["ciao"]


def test_partials_commit_long_windows_and_only_send_the_tail():
    one = live_stt.BYTES_PER_S
    audio = bytearray(b"\0" * 3 * one)
    lp, sent, calls = _partials(audio, ["prima parte", "seconda"], window_s=2)

    async def go():
        await lp.step()                      # 3 s ≥ window 2 s: committed
        audio.extend(b"\0" * one)
        await lp.step()                      # only the last second goes to the STT
    _run(go())
    assert sent == ["prima parte", "prima parte seconda"]
    assert calls == [3 * one, one]


def test_partials_stop_after_a_failure():
    audio = bytearray(b"\0" * 2 * live_stt.BYTES_PER_S)
    sent = []

    async def emit(t):
        sent.append(t)

    async def stt(pcm):
        raise RuntimeError("gpu down")

    lp = live_stt.LivePartials(audio, emit, stt, interval_s=0)
    _run(lp.step())
    assert lp.failed and sent == []


# ── The dictation socket ────────────────────────────────────────────────────
def _tok(fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    return {"Authorization": "Bearer sbmcp_e"}


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setenv("STT_PARTIALS_MS", "20")
    config.reset()
    yield
    config.reset()


def _recv_until(ws, kind):
    out = []
    while True:
        d = json.loads(ws.receive_text())
        out.append(d)
        if d["type"] in (kind, "error"):
            return out


def test_dictation_ws_partials_then_final(client, fake, fast):
    h = _tok(fake)
    fake.stt_text = "Scrivi a Bianca"
    with client.websocket_connect("/v1/app/transcribe/ws", headers=h) as ws:
        ws.send_text(json.dumps({"type": "hello", "lang": "it"}))
        assert json.loads(ws.receive_text()) == {"type": "ready", "partials": True}
        ws.send_bytes(b"\0\0" * 16000)                     # 1 s
        d = json.loads(ws.receive_text())
        assert d == {"type": "partial", "text": "Scrivi a Bianca"}
        ws.send_text(json.dumps({"type": "end"}))
        msgs = _recv_until(ws, "final")
    assert msgs[-1] == {"type": "final", "text": "Scrivi a Bianca"}
    stt = [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"]
    assert len(stt) >= 2 and all(b'name="language"\r\n\r\nit' in c.content for c in stt)


def test_dictation_ws_token_in_hello_and_refusals(client, fake, fast):
    _tok(fake)
    with client.websocket_connect("/v1/app/transcribe/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "token": "sbmcp_e"}))
        assert json.loads(ws.receive_text())["type"] == "ready"
    with client.websocket_connect("/v1/app/transcribe/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "token": "sbmcp_wrong"}))
        assert json.loads(ws.receive_text())["code"] == "auth.invalid"
    with client.websocket_connect("/v1/app/transcribe/ws") as ws:
        ws.send_text(json.dumps({"type": "hello"}))
        assert json.loads(ws.receive_text())["code"] == "auth.missing"


def test_dictation_ws_empty_and_cancel_never_reach_the_stt(client, fake, fast):
    h = _tok(fake)
    with client.websocket_connect("/v1/app/transcribe/ws", headers=h) as ws:
        ws.send_text(json.dumps({"type": "hello"}))
        ws.receive_text()
        ws.send_text(json.dumps({"type": "end"}))
        assert json.loads(ws.receive_text())["code"] == "audio.empty"
    with client.websocket_connect("/v1/app/transcribe/ws", headers=h) as ws:
        ws.send_text(json.dumps({"type": "hello"}))
        ws.receive_text()
        ws.send_bytes(b"\0\0" * 100)                       # under the first partial's 0.8 s
        ws.send_text(json.dumps({"type": "cancel"}))
    assert not [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"]


def test_dictation_ws_partials_off(client, fake, monkeypatch):
    monkeypatch.setenv("STT_PARTIALS_MS", "0")
    config.reset()
    h = _tok(fake)
    fake.stt_text = "Solo alla fine"
    with client.websocket_connect("/v1/app/transcribe/ws", headers=h) as ws:
        ws.send_text(json.dumps({"type": "hello"}))
        assert json.loads(ws.receive_text()) == {"type": "ready", "partials": False}
        ws.send_bytes(b"\0\0" * 32000)
        time.sleep(0.1)
        ws.send_text(json.dumps({"type": "end"}))
        assert json.loads(ws.receive_text()) == {"type": "final", "text": "Solo alla fine"}
    config.reset()


# ── The Assist's voice turns (`hello.partials`) ─────────────────────────────
def _assist(client, fake, partials):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    ws = client.websocket_connect("/v1/assist/ws", headers={"Authorization": "Bearer sbmcp_e"})
    return ws, {"type": "hello", "device_id": "t", "tts": False, "partials": partials}


def _voice_turn(ws, hello, fake):
    ws.send_text(json.dumps(hello))
    assert json.loads(ws.receive_text())["type"] == "ready"
    fake.stt_text = "Quali luci sono accese?"
    fake.llm_reply("Nessuna.")
    ws.send_text(json.dumps({"type": "audio_start", "turn_id": "v1"}))
    ws.send_bytes(b"\0\0" * 16000)
    time.sleep(0.3)
    ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
    msgs = []
    while True:
        m = ws.receive()
        if m.get("bytes") is not None:
            continue
        d = json.loads(m["text"])
        msgs.append(d)
        if d["type"] in ("done", "error"):
            return [x for x in msgs if x["type"] == "transcript"]


def test_assist_partials_only_when_asked_and_never_after_the_final(client, fake, fast):
    ws, hello = _assist(client, fake, True)
    with ws:
        tr = _voice_turn(ws, hello, fake)
    assert tr[-1]["final"] is True and tr[-1]["text"] == "Quali luci sono accese?"
    assert len(tr) >= 2 and all(t["final"] is False for t in tr[:-1])


def test_assist_without_partials_sends_only_the_final(client, fake, fast):
    # car mode and older apps do not ask: nothing changes for them
    ws, hello = _assist(client, fake, None)
    with ws:
        tr = _voice_turn(ws, hello, fake)
    assert [t["final"] for t in tr] == [True]


# ── dictation socket: caps, rate limit, idle timeout ───────────────────────
def test_dictation_ws_caps_open_sockets_per_person(client, fake, fast, monkeypatch):
    monkeypatch.setenv("DICTATION_MAX_PER_USER", "1")
    h = _tok(fake)
    with client.websocket_connect("/v1/app/transcribe/ws", headers=h) as first:
        first.send_text(json.dumps({"type": "hello"}))
        assert json.loads(first.receive_text())["type"] == "ready"
        with client.websocket_connect("/v1/app/transcribe/ws", headers=h) as second:
            second.send_text(json.dumps({"type": "hello"}))
            assert json.loads(second.receive_text())["code"] == "ws.too_many_connections"
    # the slot is free again once the first one is gone
    with client.websocket_connect("/v1/app/transcribe/ws", headers=h) as again:
        again.send_text(json.dumps({"type": "hello"}))
        assert json.loads(again.receive_text())["type"] == "ready"


def test_dictation_ws_is_rate_limited_per_person(client, fake, fast, monkeypatch):
    from assist import ratelimit
    monkeypatch.setenv("ASSIST_RATE_VOICE", "1")
    ratelimit.reset()
    h = _tok(fake)
    with client.websocket_connect("/v1/app/transcribe/ws", headers=h) as ws:
        ws.send_text(json.dumps({"type": "hello"}))
        assert json.loads(ws.receive_text())["type"] == "ready"
    with client.websocket_connect("/v1/app/transcribe/ws", headers=h) as ws:
        ws.send_text(json.dumps({"type": "hello"}))
        assert json.loads(ws.receive_text())["code"] == "rate.limited"
    ratelimit.reset()


def test_dictation_ws_closes_when_nothing_arrives(client, fake, fast, monkeypatch):
    monkeypatch.setenv("DICTATION_IDLE_S", "0.2")
    h = _tok(fake)
    with client.websocket_connect("/v1/app/transcribe/ws", headers=h) as ws:
        ws.send_text(json.dumps({"type": "hello"}))
        assert json.loads(ws.receive_text())["type"] == "ready"
        assert json.loads(ws.receive_text())["code"] == "ws.idle"
