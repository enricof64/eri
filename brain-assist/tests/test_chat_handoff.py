# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §893: the pill's «continue in Chat» hand-off object and its one-line hint."""
import json

import pytest

from assist import chat_handoff as ch
from assist import server_texts
from assist.history import service as history

from test_ws import _hello, _open, _until_done

TABLE = "| a | b |\n|---|---|\n| 1 | 2 |"


def test_short_answer_never_suggests():
    assert ch.build("c1", "Sunny, 21 degrees.", "weather?")["suggest"] is False


@pytest.mark.parametrize("answer,question,artifacts,steps,why", [
    ("x" * 600, "q", None, None, "long"),
    (TABLE, "q", None, None, "table"),
    ("ok", "q", [{"id": "a1"}], None, "artifact"),
    ("ok", "q" * 300, None, None, "deep"),
    ("ok", "q", None, [{"kind": "tool"}] * 4, "tools"),
])
def test_each_signal_suggests(answer, question, artifacts, steps, why):
    h = ch.build("c1", answer, question, artifacts, steps)
    assert h["suggest"] is True and why in h["reasons"]
    assert h["link"] == "brain://chat/c1" and h["conversation_id"] == "c1"


def test_below_thresholds_and_reasoning_steps_do_not_count():
    steps = [{"kind": "reasoning"}] * 9 + [{"kind": "tool"}] * 3
    assert ch.build("c1", "x" * 499, "q" * 279, None, steps)["suggest"] is False


def test_thresholds_are_env(monkeypatch):
    monkeypatch.setenv("PILL_HANDOFF_MIN_ANSWER_CHARS", "20")
    monkeypatch.setenv("PILL_HANDOFF_MIN_TOOL_CALLS", "0")
    assert ch.build("c1", "y" * 20)["suggest"] is True
    assert ch.reasons("ok", steps=[{"kind": "tool"}] * 9) == []


def test_no_conversation_no_handoff():
    assert ch.build(None, "x" * 900) is None          # a temporary chat: nothing to continue


@pytest.mark.parametrize("code", ["it", "en", "fr"])
def test_hint_is_localised(code, monkeypatch):
    monkeypatch.setenv("ASSIST_LANG", code)
    assert ch.hint() == server_texts.t("pill_handoff_hint", code)
    assert "Chat" in ch.hint()


def _turn(client, fake, reply, text="ciao"):
    with _open(client, fake, header=True) as ws:
        _hello(ws, tts=True, header=True)
        fake.llm_reply(reply)
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": text}))
        msgs, _ = _until_done(ws)
    return msgs


def test_pill_long_answer_gets_handoff_and_one_hint(client, fake, monkeypatch):
    monkeypatch.setenv("ASSIST_LANG", "en")
    reply = ("Here is the long explanation. " * 25).strip()
    msgs = _turn(client, fake, reply)
    done = msgs[-1]
    assert done["handoff"]["suggest"] is True and done["handoff"]["link"] == f"brain://chat/{done['conversation_id']}"
    line = ch.hint()
    done_text = [m for m in msgs if m["type"] == "text_done"][0]["text"]
    assert done_text == reply + "\n\n" + line
    assert done_text.count(line) == 1
    assert sum(1 for r in fake.tts_requests if r["input"] == line) == 1       # spoken once
    stored = history.store().get_conversation(done["conversation_id"])
    assert stored is not None
    msgs_db = history.store().all_messages(done["conversation_id"])
    assert all(line not in (m.get("content") or "") for m in msgs_db)       # never stored


def test_pill_short_answer_has_no_hint(client, fake):
    msgs = _turn(client, fake, "Sunny.")
    done = msgs[-1]
    assert done["handoff"]["suggest"] is False and "hint" not in done["handoff"]
    assert [m for m in msgs if m["type"] == "text_done"][0]["text"] == "Sunny."
