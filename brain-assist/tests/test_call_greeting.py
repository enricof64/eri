# SPDX-License-Identifier: MPL-2.0
"""The spoken opening of a voice call: the line table, the two per-person settings, and the `greet` message."""
import json
import random

import pytest

from assist import call_greeting as g
from conftest import bearer

A = bearer("sbmcp_e")
PREFS = "/v1/app/chat/prefs"


def test_off_says_nothing_even_with_a_phrase():
    assert g.pick("off", "Hello there", "en", name="Nova", hour=9) is None


@pytest.mark.parametrize("style", ["formal", "informal", "playful"])
@pytest.mark.parametrize("lang", ["it", "en", "fr"])
def test_every_style_and_language_has_lines_with_and_without_name(style, lang):
    named, anon = g.TABLE[style][lang]
    assert named and anon
    assert all("{name}" in x for x in named) and not any("{name}" in x for x in anon)
    for hour in (3, 9, 14, 20):
        line = g.pick(style, None, lang, name="Nova", hour=hour, rng=random.Random(1))
        assert line and "{" not in line and "Nova" in line
        anon_line = g.pick(style, None, lang, name="", hour=hour, rng=random.Random(1))
        assert anon_line and "{" not in anon_line and "Nova" not in anon_line


def test_formal_follows_the_time_of_day():
    r = random.Random(0)
    assert g.pick("formal", None, "it", "Nova", 8, r).startswith("Buongiorno")
    assert g.pick("formal", None, "it", "Nova", 15, r).startswith("Buon pomeriggio")
    assert g.pick("formal", None, "en", "Nova", 21, r).startswith("Good evening")
    assert g.pick("formal", None, "fr", "Nova", 2, r).startswith("Bonsoir")
    assert g.day_part(None) == "afternoon" and g.day_part(99) == "afternoon"


def test_custom_phrase_wins_and_fills_the_name():
    assert g.pick("playful", "Buongiorno signore", "it", "Nova", 9) == "Buongiorno signore"
    assert g.pick("formal", "Salve, {name}!", "it", "Nova", 9) == "Salve, Nova!"
    assert g.pick("formal", "Salve, {name}!", "it", "", 9) == "Salve!"
    # an unknown style falls back to the default style; a blank phrase is no phrase
    assert g.pick("loud", "   ", "en", "", 9) in g.TABLE["informal"]["en"][1]
    assert g.pick(None, None, "de", "", 9) in g.TABLE["informal"]["en"][1]


def test_phrase_and_name_are_cleaned():
    assert g.clean_phrase("  hi\u202e   <b>you</b>\n") == "hi b you /b"
    assert len(g.clean_phrase("x" * 500)) == g.MAX_PHRASE
    assert g.clean_phrase(None) == "" and g.clean_phrase(5) == ""
    assert g.first_name("Nova Rossi") == "Nova"
    assert g.first_name("") == "" and g.first_name("<script>") == "" and g.first_name("1234") == ""


def test_prefs_roundtrip_and_validation(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
    fake.add_token("sbmcp_e", "erin", ["erin"])
    got = client.get(PREFS, headers=A).json()
    assert got["call_greeting"] == "informal" and got["call_greeting_phrase"] is None
    r = client.put(PREFS, json={"call_greeting": "playful", "call_greeting_phrase": "  Ciao  Nova "}, headers=A).json()
    assert r["call_greeting"] == "playful" and r["call_greeting_phrase"] == "Ciao Nova"
    assert client.put(PREFS, json={"call_greeting": "shouting"}, headers=A).status_code == 422
    r = client.put(PREFS, json={"call_greeting": "", "call_greeting_phrase": ""}, headers=A).json()
    assert r["call_greeting"] == "informal" and r["call_greeting_phrase"] is None


# ── the `greet` message on the assist socket ────────────────────────────────

def _open(client, fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    return client.websocket_connect("/v1/assist/ws", headers={"Authorization": "Bearer sbmcp_e"})


def _hello(ws, tts=True):
    ws.send_text(json.dumps({"type": "hello", "device_id": "t", "tts": tts, "audio_format": "pcm16_16k"}))
    ready = json.loads(ws.receive_text())
    assert ready["type"] == "ready" and "greet" in ready["features"]


def _greet(ws, turn_id="g1", hour=9):
    ws.send_text(json.dumps({"type": "greet", "turn_id": turn_id, "hour": hour}))
    msgs, audio = [], 0
    while True:
        m = ws.receive()
        if m.get("bytes") is not None:
            audio += len(m["bytes"])
            continue
        d = json.loads(m["text"])
        msgs.append(d)
        if d["type"] in ("done", "error"):
            return msgs, audio


def test_greet_speaks_once_and_not_again_on_the_same_connection(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
    monkeypatch.setenv("ASSIST_LANG", "it")
    with _open(client, fake) as ws:
        client.put(PREFS, json={"call_greeting": "formal"}, headers={"Authorization": "Bearer sbmcp_e"})
        _hello(ws)
        msgs, audio = _greet(ws)
        types = [m["type"] for m in msgs]
        assert types.index("audio_start") < types.index("audio_end") < types.index("done")
        assert audio > 0 and msgs[-1]["greeting"] is True and msgs[-1]["expect_followup"] is False
        assert [r["input"] for r in fake.tts_requests] and fake.tts_requests[0]["input"].startswith("Buongiorno")
        n = len(fake.tts_requests)
        msgs2, audio2 = _greet(ws, "g2")
        assert [m["type"] for m in msgs2] == ["done"] and audio2 == 0 and len(fake.tts_requests) == n


def test_greet_custom_phrase_and_off(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
    h = {"Authorization": "Bearer sbmcp_e"}
    with _open(client, fake) as ws:
        client.put(PREFS, json={"call_greeting": "playful", "call_greeting_phrase": "At your service"}, headers=h)
        _hello(ws)
        _greet(ws)
        assert fake.tts_requests[-1]["input"] == "At your service"
    n = len(fake.tts_requests)
    with _open(client, fake) as ws:
        client.put(PREFS, json={"call_greeting": "off"}, headers=h)
        _hello(ws)
        msgs, audio = _greet(ws)
        assert [m["type"] for m in msgs] == ["done"] and msgs[0]["greeting"] is False and audio == 0
        assert len(fake.tts_requests) == n


def test_greet_without_tts_is_a_bare_done(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        msgs, audio = _greet(ws)
        assert [m["type"] for m in msgs] == ["done"] and audio == 0
