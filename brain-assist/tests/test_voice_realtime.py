# SPDX-License-Identifier: MPL-2.0
"""SPEC §161: real-time voice — first piece to the TTS early, the transcript
taken at the user's pause (and the end-of-utterance hint), and the answer
the user talked over marked as interrupted."""
import array
import json

import pytest

from assist.voice import rt as voice_rt
from assist.history import service as history

from test_ws import _hello, _open, _until_done


# ── pure helpers ────────────────────────────────────────────────────────────
def test_first_piece_cuts_at_a_comma_or_before_a_clause():
    assert voice_rt.first_piece("Domani a Parigi sarà coperto, con temperature") == (
        "Domani a Parigi sarà coperto,", " con temperature")
    # too short to stand alone: wait
    assert voice_rt.first_piece("Sì, certo") is None
    # no comma: before a conjunction, once the text is long enough to need it
    cut = voice_rt.first_piece("Il cielo è blu perché l'atmosfera diffonde la luce")
    assert cut == ("Il cielo è blu", " perché l'atmosfera diffonde la luce")
    assert voice_rt.first_piece("Il cielo è blu perché l'aria") is None
    # «e» joins list items: never a cut there
    assert voice_rt.first_piece("Compra pane e burro e latte e uova e caffè") is None
    # a long first clause is cut between two words, never after an article
    assert voice_rt.first_piece("Perché l'atmosfera terrestre disperde più la luce blu di quella solare") == (
        "Perché l'atmosfera terrestre disperde più", " la luce blu di quella solare")
    assert voice_rt.first_piece("Sono le dieci e mezza e il treno per Milano parte dal binario sette") == (
        "Sono le dieci e mezza e il treno", " per Milano parte dal binario sette")
    # a comma right after «e» is no pause to stop on
    assert voice_rt.first_piece("I gatti dormono sedici ore e, quando") is None
    # a decimal comma is not a pause
    assert voice_rt.first_piece("La temperatura sarà di 12,5 gradi") is None


@pytest.mark.lang("it")      # the open-word rule is Italian-only (voice_rt._OPEN_WORDS)
def test_utterance_complete():
    assert voice_rt.utterance_complete("Che tempo fa domani a Parigi?") is True
    assert voice_rt.utterance_complete("Accendi la luce in cucina.") is True
    assert voice_rt.utterance_complete("Mi dici che cosa?") is True
    # the sentence stops on a word it cannot end with
    assert voice_rt.utterance_complete("Accendi la luce della.") is False
    assert voice_rt.utterance_complete("Ricordami di comprare il pane e") is False
    assert voice_rt.utterance_complete("Allora, volevo chiederti...") is False
    assert voice_rt.utterance_complete("Senti,") is False
    # cannot tell
    assert voice_rt.utterance_complete("Ehm.") is None
    assert voice_rt.utterance_complete("Accendi la luce") is None
    # SPEC §174: Whisper's full stop alone is no proof on a short sentence
    assert voice_rt.utterance_complete("C'è qualcosa che vola.") is None
    assert voice_rt.utterance_complete("Spegni la luce.") is None
    assert voice_rt.utterance_complete("") is None


def _pcm(*levels):
    """32 ms windows (512 samples) at the given amplitudes."""
    a = array.array("h")
    for lv in levels:
        a.extend([lv if i % 2 else -lv for i in range(512)])
    return a.tobytes()


def test_quiet_after():
    speech, silence = 6000, 20
    pcm = _pcm(speech, speech, silence, silence)
    assert voice_rt.quiet_after(pcm, 2 * 512 * 2)
    assert not voice_rt.quiet_after(pcm + _pcm(speech), 2 * 512 * 2)
    assert voice_rt.quiet_after(pcm, len(pcm))


def test_heard_until():
    pieces = [("Domani a Parigi sarà coperto,", 2000), ("con 7 gradi la mattina e 13 il pomeriggio.", 3000)]
    assert voice_rt.heard_until(pieces, 4900) is None          # the end: all heard
    assert voice_rt.heard_until(pieces, 1900) == (
        "Domani a Parigi sarà coperto,", "con 7 gradi la mattina e 13 il pomeriggio.")
    heard, rest = voice_rt.heard_until(pieces, 3500)
    assert heard.startswith("Domani a Parigi sarà coperto, con 7 gradi") and rest.endswith("pomeriggio.")
    assert voice_rt.heard_until([], 0) is None


# ── the first piece reaches the TTS alone ───────────────────────────────────
def test_first_piece_goes_to_the_tts_before_the_sentence_ends(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=True)
        fake.llm_reply("Il cielo è blu perché l'atmosfera diffonde la luce blu più degli altri colori. "
                       "Lo fa di giorno.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "perché il cielo è blu"}))
        _until_done(ws)
    said = [r["input"] for r in fake.tts_requests]
    assert said[0] == "Il cielo è blu"
    assert said[1].startswith("perché l'atmosfera") and said[-1] == "Lo fa di giorno."


# ── early transcript at the pause ───────────────────────────────────────────
def _stt_calls(fake):
    return [c for c in fake.calls if c.url.path.endswith("/audio/transcriptions")]


def _ready_features(client, fake):
    with _open(client, fake) as ws:
        ws.send_text(json.dumps({"type": "hello", "device_id": "t", "tts": False}))
        return json.loads(ws.receive_text()).get("features")


def test_ready_announces_the_features(client, fake):
    assert {"audio_pause", "played"} <= set(_ready_features(client, fake))


def _speak(ws, turn_id, *, pause=True, after=b""):
    ws.send_text(json.dumps({"type": "audio_start", "turn_id": turn_id}))
    ws.send_bytes(_pcm(*[6000] * 8))               # 256 ms of voice before the pause
    if pause:
        ws.send_text(json.dumps({"type": "audio_pause", "turn_id": turn_id}))


def test_pause_transcript_is_reused_and_hints_the_endpoint(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.stt_text = "Che tempo fa domani a Parigi?"
        fake.llm_reply("Coperto.")
        _speak(ws, "v1")
        hint = json.loads(ws.receive_text())
        assert hint == {"type": "endpoint", "turn_id": "v1", "complete": True, "stt_ms": hint["stt_ms"]}
        ws.send_bytes(_pcm(20, 20))                 # the silence that closes the turn
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        msgs, _ = _until_done(ws)
    assert [m["text"] for m in msgs if m["type"] == "transcript"] == ["Che tempo fa domani a Parigi?"]
    assert len(_stt_calls(fake)) == 1               # never transcribed twice
    assert msgs[-1]["timings"]["stt_early"] >= 0


@pytest.mark.lang("it")      # «e» as a last word reads unfinished in Italian only
def test_unfinished_sentence_hints_to_wait(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.stt_text = "Ricordami di comprare il pane e"
        _speak(ws, "v1")
        assert json.loads(ws.receive_text())["complete"] is False
        ws.send_text(json.dumps({"type": "cancel", "turn_id": "v1"}))
        assert json.loads(ws.receive_text())["type"] == "done"


def test_talking_again_after_the_pause_transcribes_again(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.stt_text = "Accendi la luce della cucina."
        fake.llm_reply("Fatto.")
        _speak(ws, "v1")
        json.loads(ws.receive_text())               # endpoint hint
        ws.send_text(json.dumps({"type": "audio_resume", "turn_id": "v1"}))
        fake.stt_text = "Accendi la luce della cucina, grazie."
        ws.send_bytes(_pcm(6000, 6000))
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        msgs, _ = _until_done(ws)
    assert [m["text"] for m in msgs if m["type"] == "transcript"] == ["Accendi la luce della cucina, grazie."]
    assert len(_stt_calls(fake)) == 2
    assert "stt_early" not in msgs[-1]["timings"]


def test_speech_after_the_pause_without_resume_is_not_lost(client, fake):
    # an older phone (or a lost `audio_resume`): voice after the early
    # transcript means it is stale, whatever the phone said
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.stt_text = "Accendi la luce della cucina."
        fake.llm_reply("Fatto.")
        _speak(ws, "v1")
        json.loads(ws.receive_text())
        fake.stt_text = "Accendi la luce della cucina, grazie."
        ws.send_bytes(_pcm(6000, 6000))
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        msgs, _ = _until_done(ws)
    assert [m["text"] for m in msgs if m["type"] == "transcript"] == ["Accendi la luce della cucina, grazie."]


def test_early_stt_can_be_turned_off(client, fake, monkeypatch):
    monkeypatch.setenv("VOICE_EARLY_STT", "0")
    from assist import config
    config.reset()
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.llm_reply("Coperto.")
        _speak(ws, "v1")
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        msgs, _ = _until_done(ws)
    assert not [m for m in msgs if m["type"] == "endpoint"]
    assert len(_stt_calls(fake)) == 1


# ── the user talks over the end of an answer ────────────────────────────────
def test_played_marks_the_answer_as_interrupted(client, fake, monkeypatch):
    monkeypatch.setattr(voice_rt, "HEARD_SLACK_MS", 0)     # the fake voice is 50 ms per piece
    with _open(client, fake) as ws:
        _hello(ws, tts=True)
        fake.llm_reply("Domani a Parigi sarà coperto, con sette gradi la mattina e tredici il pomeriggio.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "che tempo fa a Parigi"}))
        msgs, _ = _until_done(ws)
        mid = msgs[-1]["message_id"]
        # the phone stopped the voice 10 ms into the second piece
        ws.send_text(json.dumps({"type": "played", "turn_id": "t1", "played_ms": 60}))
        fake.llm_reply("Prego.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t2", "text": "grazie"}))
        _until_done(ws)
    meta = history.store().get_message(mid)["meta"]["interrupted"]
    assert meta["heard"].startswith("Domani a Parigi sarà coperto,") and meta["played_ms"] == 60
    assert "pomeriggio" in meta["not_heard"]
    # the next turn knows: in the session and when the conversation is reloaded
    sent = json.dumps(fake.llm_requests[-1]["messages"], ensure_ascii=False)
    assert "NOT heard" in sent and "pomeriggio" in sent
    cid = msgs[-1]["conversation_id"]
    reloaded = json.dumps(history.context_messages(cid, None, 5), ensure_ascii=False)
    assert "NOT heard" in reloaded


def test_played_to_the_end_changes_nothing(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=True)
        fake.llm_reply("Coperto.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "tempo"}))
        msgs, _ = _until_done(ws)
        ws.send_text(json.dumps({"type": "played", "turn_id": "t1", "played_ms": 60_000}))
        ws.send_text(json.dumps({"type": "played", "turn_id": "nope", "played_ms": 1}))
        ws.send_text(json.dumps({"type": "ping"}))
        assert json.loads(ws.receive_text())["type"] == "pong"   # no error for either
    assert "interrupted" not in (history.store().get_message(msgs[-1]["message_id"])["meta"] or {})


def test_with_partials_the_pause_shows_its_transcript(client, fake):
    # the pill (hello.partials, §91): the early transcript is also the tentative text
    with _open(client, fake) as ws:
        ws.send_text(json.dumps({"type": "hello", "device_id": "t", "tts": False, "partials": True}))
        assert json.loads(ws.receive_text())["type"] == "ready"
        fake.stt_text = "Che ore sono?"
        fake.llm_reply("Le dieci.")
        _speak(ws, "v1")
        first, second = json.loads(ws.receive_text()), json.loads(ws.receive_text())
        assert first == {"type": "transcript", "turn_id": "v1", "text": "Che ore sono?", "final": False}
        assert second["type"] == "endpoint" and second["complete"] is True
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        msgs, _ = _until_done(ws)
    assert [m["text"] for m in msgs if m["type"] == "transcript" and m["final"]] == ["Che ore sono?"]
    assert len(_stt_calls(fake)) == 1


# ── SPEC §174: leading silence, silence only, an empty early transcript ─────
def _wait_stt(fake, n, timeout=2.0):
    import time
    end = time.monotonic() + timeout
    while len(_stt_calls(fake)) < n and time.monotonic() < end:
        time.sleep(0.01)
    time.sleep(0.05)                                # its answer reaches the task
    assert len(_stt_calls(fake)) >= n


def test_sound_ms():
    assert voice_rt.sound_ms(_pcm(20, 20, 20)) == 0
    assert voice_rt.sound_ms(_pcm(20, 6000, 6000, 20)) == 64
    assert voice_rt.sound_ms(b"") == 0


def test_pause_over_leading_silence_is_not_transcribed(client, fake):
    # the pre-roll before the user speaks: a pause hint there would give
    # Whisper only silence («Grazie per la visione!»)
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.stt_text = "Che ore sono?"
        fake.llm_reply("Le dieci.")
        ws.send_text(json.dumps({"type": "audio_start", "turn_id": "v1"}))
        ws.send_bytes(_pcm(20, 20, 20, 20, 20))
        ws.send_text(json.dumps({"type": "audio_pause", "turn_id": "v1"}))
        ws.send_bytes(_pcm(6000, 6000, 6000, 6000, 6000, 6000, 20))
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        msgs, _ = _until_done(ws)
    assert not [m for m in msgs if m["type"] == "endpoint"]
    assert [m["text"] for m in msgs if m["type"] == "transcript"] == ["Che ore sono?"]
    assert len(_stt_calls(fake)) == 1               # the full audio, once
    assert msgs[-1].get("empty") is not True


def test_empty_early_transcript_never_ends_the_turn(client, fake):
    # the early transcript came back as Whisper's subtitle line (discarded):
    # at audio_end the whole audio is transcribed fresh, not the empty text reused
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.stt_text = "Grazie per la visione!"
        fake.llm_reply("Le dieci.")
        _speak(ws, "v1")
        _wait_stt(fake, 1)
        fake.stt_text = "Che ore sono?"
        ws.send_bytes(_pcm(20, 20))
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        msgs, _ = _until_done(ws)
    assert not [m for m in msgs if m["type"] == "endpoint"]
    assert [m["text"] for m in msgs if m["type"] == "transcript"] == ["Che ore sono?"]
    assert len(_stt_calls(fake)) == 2
    assert "stt_early" not in msgs[-1]["timings"]


def test_silence_only_turn_ends_empty(client, fake):
    # nothing but silence and Whisper's line: no answer, an empty `done` (the
    # phone says «Non ho sentito» once and keeps listening)
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        fake.stt_text = "Grazie per la visione!"
        ws.send_text(json.dumps({"type": "audio_start", "turn_id": "v1"}))
        ws.send_bytes(_pcm(20, 20, 20, 20))
        ws.send_text(json.dumps({"type": "audio_pause", "turn_id": "v1"}))
        ws.send_bytes(_pcm(20, 20))
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        msgs, _ = _until_done(ws)
    assert [m["text"] for m in msgs if m["type"] == "transcript"] == [""]
    assert msgs[-1]["type"] == "done" and msgs[-1]["empty"] is True
    assert len(_stt_calls(fake)) == 1               # the pause over silence was not transcribed
    assert not [r for r in fake.llm_requests if r.get("max_tokens") != 1]   # only the prewarm
