# SPDX-License-Identifier: MPL-2.0
import json
import os
import time


from assist.voice.ws import WavStripper, split_sentences
from conftest import wav_bytes

TIMER = {"name": "set_timer", "description": "timer",
         "parameters": {"type": "object", "properties": {"seconds": {"type": "integer"}}},
         "risk": "low"}


def _open(client, fake, header=True):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    kw = {"headers": {"Authorization": "Bearer sbmcp_e"}} if header else {}
    return client.websocket_connect("/v1/assist/ws", **kw)


def _hello(ws, tts=True, header=True, session_id=None):
    hello = {"type": "hello", "device_id": "t", "device_tools": [TIMER], "tts": tts,
             "audio_format": "pcm16_16k"}
    if session_id:
        hello["session_id"] = session_id
    if not header:
        hello["token"] = "sbmcp_e"
    ws.send_text(json.dumps(hello))
    ready = json.loads(ws.receive_text())
    assert ready["type"] == "ready" and ready["profile"]["user_id"] == "erin"
    return ready["session_id"]


def _until_done(ws):
    msgs, audio = [], 0
    while True:
        m = ws.receive()
        if m.get("bytes") is not None:
            audio += len(m["bytes"])
            continue
        d = json.loads(m["text"])
        msgs.append(d)
        if d["type"] == "device_action":
            ws.send_text(json.dumps({"type": "action_result", "id": d["id"], "ok": True,
                                     "result": {"started": True}}))
        if d["type"] in ("done", "error"):
            return msgs, audio


def test_split_sentences():
    parts, rest = split_sentences("Ciao Erin. Oggi piove! E dom")
    assert parts == ["Ciao Erin.", "Oggi piove!"] and rest == " E dom"
    parts, rest = split_sentences("Domani a Parigi sarà brutto: temporale")
    assert parts == ["Domani a Parigi sarà brutto:"]


def test_wav_stripper_removes_header_and_keeps_alignment():
    raw = wav_bytes(0.01)
    st = WavStripper()
    out = b"".join(st.feed(raw[i:i + 7]) for i in range(0, len(raw), 7))
    assert out == raw[44:] and len(out) % 2 == 0


def test_ws_requires_valid_token(client, fake):
    with client.websocket_connect("/v1/assist/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "token": "sbmcp_wrong"}))
        d = json.loads(ws.receive_text())
        assert d["type"] == "error" and d["code"] == "auth.invalid"


def test_ws_token_in_hello(client, fake):
    with _open(client, fake, header=False) as ws:
        _hello(ws, header=False)


def test_ws_text_turn_streams_text_and_audio(client, fake):
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=True, header=True)
        fake.llm_reply("Domani piove. Prendi l'ombrello!")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "ciao"}))
        msgs, audio = _until_done(ws)
        types = [m["type"] for m in msgs]
        assert "text_delta" in types and "text_done" in types
        assert types.index("audio_start") < types.index("audio_end") < types.index("done")
        assert audio > 0
        assert [r["input"] for r in fake.tts_requests] == ["Domani piove.", "Prendi l'ombrello!"]
        done = msgs[-1]
        assert done["timings"]["tts_first_audio"] is not None


def test_ws_voice_turn_uses_stt(client, fake):
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=False, header=True)
        fake.stt_text = "Quali luci sono accese?"
        fake.llm_reply("Nessuna.")
        ws.send_text(json.dumps({"type": "audio_start", "turn_id": "v1"}))
        ws.send_bytes(b"\x00\x00" * 1600)
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        msgs, _ = _until_done(ws)
        tr = [m for m in msgs if m["type"] == "transcript"][0]
        assert tr["text"] == "Quali luci sono accese?" and tr["final"] is True
        assert msgs[-1]["timings"]["stt"] is not None


def test_ws_voice_turn_discarded_by_the_phone_drops_its_audio(client, fake):
    # il telefono scarta un turno di solo rumore (SpeechEvidence): `cancel`
    # prima di `audio_end`, e l'audio raccolto non arriva mai allo STT
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=False, header=True)
        ws.send_text(json.dumps({"type": "audio_start", "turn_id": "n1"}))
        ws.send_bytes(b"\x00\x00" * 1600)
        ws.send_text(json.dumps({"type": "cancel", "turn_id": "n1"}))
        d = json.loads(ws.receive_text())
        assert d["type"] == "done" and d["turn_id"] == "n1"
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "n1"}))
        e = json.loads(ws.receive_text())
        assert e["type"] == "error" and e["code"] == "audio.no_start"
    assert not [c for c in fake.calls if c.url.path.endswith("/audio/transcriptions")]


def test_ws_device_action_roundtrip(client, fake):
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=False, header=True)
        fake.llm_reply("", [("set_timer", {"seconds": 180})])
        fake.llm_reply("Timer partito.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "timer di 3 minuti"}))
        msgs, _ = _until_done(ws)
        act = [m for m in msgs if m["type"] == "device_action"][0]
        assert act["name"] == "set_timer" and act["args"] == {"seconds": 180} and act["risk"] == "low"
        assert [m for m in msgs if m["type"] == "text_done"][0]["text"] == "Timer partito."


def test_ws_ping_and_unknown(client, fake):
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=True, header=True)
        ws.send_text(json.dumps({"type": "ping"}))
        assert json.loads(ws.receive_text())["type"] == "pong"
        ws.send_text(json.dumps({"type": "boh"}))
        assert json.loads(ws.receive_text())["code"] == "ws.unknown_type"


def test_ws_text_turn_honours_allowed_model_only(client, fake):
    """The chat app's "Reason" toggle sends `model` on `text`: an allowed model
    is used, anything else falls back to the router's choice."""
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=False, header=True)
        fake.llm_reply("Pensato.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "m1", "text": "ciao",
                                 "model": "eri-high"}))
        _until_done(ws)
        assert fake.llm_requests[-1]["model"] == "eri-high"
        fake.llm_reply("Ok.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "m2", "text": "ciao",
                                 "model": "not-allowed-model"}))
        _until_done(ws)
        assert fake.llm_requests[-1]["model"] != "not-allowed-model"


def test_ws_duplicate_action_result_does_not_fail_the_turn(client, fake):
    """B9: the phone sends the same action_result twice (network retry). The
    second one used to start another resume, get a 409 and mark the turn
    `error` although it went fine."""
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=False, header=True)
        fake.llm_reply("", [("set_timer", {"seconds": 60})])
        fake.llm_reply("Timer partito.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "d1", "text": "timer di un minuto"}))
        msgs = []
        while True:
            d = json.loads(ws.receive_text())
            msgs.append(d)
            if d["type"] == "device_action":
                res = json.dumps({"type": "action_result", "id": d["id"], "ok": True,
                                  "result": {"started": True}})
                ws.send_text(res)
                ws.send_text(res)
            if d["type"] in ("done", "error"):
                break
        assert [m for m in msgs if m["type"] == "error"] == []
        assert [m for m in msgs if m["type"] == "text_done"][0]["text"] == "Timer partito."
        ws.send_text(json.dumps({"type": "ping"}))          # the late duplicate is ignored
        assert json.loads(ws.receive_text())["type"] == "pong"


def test_ws_device_action_with_broken_args_is_not_sent(client, fake):
    """B1 on the phone path: unusable arguments never reach the phone as `{}`."""
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=False, header=True)
        fake.llm_queue.append({"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "set_timer", "arguments": '{"seconds": 6'}}]},
            "finish_reason": "length"}], "usage": {}})
        fake.llm_reply("Non sono riuscito, riprova.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "b1", "text": "timer"}))
        msgs, _ = _until_done(ws)
        assert not [m for m in msgs if m["type"] == "device_action"]
        tool_msg = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]
        assert json.loads(tool_msg["content"])["error"] == "invalid_arguments"


def test_ws_voice_turn_drops_the_cue_heard_as_the_user(client, fake, tmp_path, monkeypatch):
    # SPEC §41.3: the greeting can reach Whisper glued to the user's words
    d = tmp_path / "pack"
    d.mkdir()
    (d / "hi.mp3").write_bytes(b"ID3" * 10)
    (d / "earcons.json").write_text(json.dumps(
        {"events": {"greet": [{"file": "hi.mp3", "text": "Bentornato, signore."}]}}))
    monkeypatch.setenv("EARCONS_DIR", str(d))
    monkeypatch.setenv("EARCONS_USERS", "erin")
    monkeypatch.setenv("EARCONS_PREFS_STORE", str(tmp_path / "prefs.json"))
    (tmp_path / "prefs.json").write_text(json.dumps({"users": {"erin": {"enabled": True}}}))
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=False, header=True)
        fake.stt_text = "Bentornato, signore. Lumus."
        fake.llm_reply("Luce accesa.")
        ws.send_text(json.dumps({"type": "audio_start", "turn_id": "v1"}))
        ws.send_bytes(b"\x00\x00" * 1600)
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        msgs, _ = _until_done(ws)
        assert [m for m in msgs if m["type"] == "transcript"][0]["text"] == "Lumus."
    # the model is told the turn was spoken (IDENTITY: ask, do not guess)
    user = fake.llm_requests[-1]["messages"][-1]["content"]
    text = user if isinstance(user, str) else " ".join(p.get("text", "") for p in user)
    assert "[By voice:" in text and "Lumus." in text and "Bentornato" not in text


def test_ws_text_turn_has_no_voice_note(client, fake):
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=False, header=True)
        fake.llm_reply("Ciao.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "ciao"}))
        _until_done(ws)
    user = fake.llm_requests[-1]["messages"][-1]["content"]
    text = user if isinstance(user, str) else " ".join(p.get("text", "") for p in user)
    assert "[A voce:" not in text


def _until_device_action(ws):
    while True:
        m = ws.receive()
        if m.get("bytes") is not None:
            continue
        d = json.loads(m["text"])
        if d["type"] == "device_action":
            return d
        if d["type"] in ("done", "error"):
            raise AssertionError(f"ended before the device_action: {d}")


def _hist_texts():
    import sqlite3
    c = sqlite3.connect(os.environ["CHAT_HISTORY_STORE"])
    try:
        return [r[0] for r in c.execute("SELECT content FROM messages")]
    finally:
        c.close()


def test_pill_turn_paused_then_disconnected_keeps_its_request(client, fake):
    # SPEC §16.8: the pill closes its overlay on a pending confirmation card.
    # The request must stay in the session's own context (and in the history)
    # so the next turn knows it was never executed.
    with _open(client, fake, header=True) as ws:
        sid = _hello(ws, tts=False, header=True)
        fake.llm_reply("", [("set_timer", {"seconds": 180})])
        ws.send_text(json.dumps({"type": "text", "turn_id": "c1",
                                 "text": "metti un timer di 3 minuti"}))
        _until_device_action(ws)
        # the pill goes away: for the assist client a disconnect is a barge-in
    for _ in range(100):
        if any("Turno interrotto" in t for t in _hist_texts()):
            break
        time.sleep(0.05)
    assert any("Turno interrotto" in t for t in _hist_texts()), _hist_texts()

    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=False, header=True, session_id=sid)
        fake.llm_reply("No timer.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "c2",
                                 "text": "c'è ancora il timer?"}))
        _until_done(ws)
    contents = [m["content"] for m in fake.llm_requests[-1]["messages"]
                if m["role"] in ("user", "assistant")]
    assert "metti un timer di 3 minuti" in contents
    assert any("Turno interrotto" in c for c in contents)


def test_pill_turn_action_ran_then_interrupted_notes_it(client, fake, monkeypatch):
    # SPEC §16.8.2: a phone action that already RAN (the turn resumed after
    # its result) must not be reported as unexecuted when the follow-up LLM
    # step is cancelled by a barge-in.
    import asyncio
    import threading

    from assist import orchestrator

    class Gate:
        def __init__(self):
            self.started = threading.Event()
            self.release = threading.Event()

        async def step(self, st, tools, on_delta):
            self.started.set()
            await asyncio.to_thread(self.release.wait, 10)
            return {"message": {"role": "assistant", "content": "Timer."},
                    "ms": 1, "usage": {}, "first_token_ms": 1}

    gate = Gate()
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=False, header=True)
        fake.llm_reply("", [("set_timer", {"seconds": 180})])
        ws.send_text(json.dumps({"type": "text", "turn_id": "c1",
                                 "text": "metti un timer di 3 minuti"}))
        da = _until_device_action(ws)
        # gate ONLY the follow-up (the resume's LLM step), then confirm the
        # timer: the turn resumes and blocks inside it
        monkeypatch.setattr(orchestrator, "_llm_step", gate.step)
        ws.send_text(json.dumps({"type": "action_result", "id": da["id"],
                                 "ok": True, "result": {"timer_id": "t1"}}))
        for _ in range(100):
            if gate.started.is_set():
                break
            time.sleep(0.02)
        assert gate.started.is_set(), "il follow-up non è partito"
        ws.close()                     # barge-in while the follow-up is running
    gate.release.set()
    for _ in range(100):
        if any(t.startswith("Turno interrotto: eseguite set_timer") for t in _hist_texts()):
            break
        time.sleep(0.05)
    rows = _hist_texts()
    assert any(t == "metti un timer di 3 minuti" for t in rows), rows
    assert any(t.startswith("Turno interrotto: eseguite set_timer") for t in rows), rows


def test_pill_cancel_during_prefetch_keeps_the_request(client, fake, monkeypatch):
    # SPEC §16.8.2: a barge-in in the PREPARATION window (before the turn
    # state exists: prefetch, window, condensation) also keeps the request.
    import asyncio

    import assist.context as budget
    import threading

    orig = budget.window_for
    reached = threading.Event()
    release = threading.Event()

    async def slow_window(model):
        reached.set()
        await asyncio.to_thread(release.wait, 10)
        return await orig(model)

    monkeypatch.setattr(budget, "window_for", slow_window)
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=False, header=True)
        fake.llm_reply("Ok.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "c1",
                                 "text": "riordinami il giorno"}))
        for _ in range(100):
            if reached.is_set():
                break
            time.sleep(0.02)
        assert reached.is_set(), "il turno non ha raggiunto la finestra di contesto"
        ws.close()                     # barge-in while the preparation runs
    release.set()
    for _ in range(100):
        if any("Turno interrotto" in t for t in _hist_texts()):
            break
        time.sleep(0.05)
    rows = _hist_texts()
    assert "riordinami il giorno" in rows, rows
    assert any("Turno interrotto" in t for t in rows), rows


def test_ws_turns_are_rate_limited_per_person(client, fake, monkeypatch):
    """SPEC §909: the socket never passes `require_principal`; a looping client is stopped after the budget."""
    monkeypatch.setenv("ASSIST_RATE_VOICE", "2")
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=False, header=True)
        for i in range(2):
            fake.llm_reply("ok")
            ws.send_text(json.dumps({"type": "text", "turn_id": f"t{i}", "text": "ciao"}))
            _until_done(ws)
        ws.send_text(json.dumps({"type": "text", "turn_id": "t9", "text": "ciao"}))
        err = json.loads(ws.receive_text())
        assert err["type"] == "error" and err["code"] == "rate.limited" and err["turn_id"] == "t9"
        # a refused spoken turn drops its audio and costs no transcription
        n = len([c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"])
        ws.send_text(json.dumps({"type": "audio_start", "turn_id": "v9"}))
        ws.send_bytes(b"\0\0" * 1600)
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v9"}))
        err = json.loads(ws.receive_text())
        assert err["code"] == "rate.limited"
        assert len([c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"]) == n
