# SPDX-License-Identifier: MPL-2.0
"""SPEC §892: a live voice conversation is answered as speech.

- the block is in the USER message of a live turn only (never typed, never the pill), and the system prompt
  and the tool block stay byte-identical (prompt cache);
- the mode is decided on the server: a spoken turn + the voice on + a chat client;
- a specialist consulted in a live turn is told the same, and a background consult can save a document;
- a table that still reaches the voice is spoken as sentences, header and separator consumed.
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from conftest import bearer

from assist import bgtasks, llm, orchestrator
from assist.voice import style as voice_style, ws
from assist.agents import consult
from assist.agents import service as agents
from assist.artifacts.store import store as art_store
from assist.auth import Principal
from assist.voice import speech_text

A = bearer("sbmcp_alice")
P = Principal("alice", ("alice", "family"), "app-alice", "alice")
LIVE = {voice_style.CONTEXT_KEY: True}


@pytest.fixture
def fam(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "bg.sqlite"))
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
         "memberships": ["family"]},
        {"user_id": "family", "display_name": "Family", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    agents.store()._rows("DELETE FROM agents")
    return fake


def _turn(fam, text="how are my savings?", *, client="chat", input_kind="text", context=None, reply="ok", **kw):
    fam.llm_reply(reply)
    sess = orchestrator.get_session(P, None)
    sess.client = client
    asyncio.run(orchestrator.start_turn(P, sess, text, context, input_kind=input_kind, client=client, **kw))
    return fam.llm_requests[-1]


def _system(req):
    return req["messages"][0]["content"]


def _user(req):
    c = req["messages"][-1]["content"]
    return c if isinstance(c, str) else json.dumps(c)


MARK = "Live voice conversation"


# ── the mode ────────────────────────────────────────────────────────────────

def test_mode_of_tells_live_pill_and_text_apart():
    assert voice_style.mode_of("chat", "voice", True, "chat") == voice_style.LIVE      # ERI Chat's voice mode, the car call
    assert voice_style.mode_of("assist", "voice", True, "voice") == voice_style.PILL   # the side-key assistant
    assert voice_style.mode_of("chat", "text", False, "chat") == voice_style.TEXT      # a typed chat turn
    assert voice_style.mode_of("chat", "text", True, "chat") == voice_style.TEXT       # typed on a voice socket
    assert voice_style.mode_of("chat", "voice", False, "chat") == voice_style.PILL     # audio in, no voice out: not live


def test_live_needs_the_server_mark_and_a_spoken_turn():
    assert voice_style.is_live(LIVE, "voice")
    assert not voice_style.is_live(LIVE, "text")
    assert not voice_style.is_live({}, "voice") and not voice_style.is_live(None, "voice")
    assert not voice_style.is_live({voice_style.CONTEXT_KEY: "yes"}, "voice")


def test_switch_off(monkeypatch):
    monkeypatch.setenv("VOICE_LIVE_STYLE", "0")
    assert not voice_style.is_live(LIVE, "voice")
    assert voice_style.enabled() is False
    monkeypatch.delenv("VOICE_LIVE_STYLE")
    assert voice_style.enabled() is True               # default on


# ── the block in the turn ───────────────────────────────────────────────────

def test_the_live_block_is_in_the_user_message_of_a_live_turn(fam):
    req = _turn(fam, "com'è andato il mese?", input_kind="voice", context=LIVE)
    u = _user(req)
    assert MARK in u and "no tables" in u and "SPOKEN ALOUD" in u
    assert "automatic transcript" in u                                  # next to the existing voice note
    assert MARK not in _system(req)


def test_absent_in_a_typed_chat_turn_and_in_the_pill(fam):
    typed = _turn(fam, input_kind="text", context=None)
    assert MARK not in _user(typed) and MARK not in _system(typed)
    typed_ctx = _turn(fam, input_kind="text", context=LIVE)             # the mark alone, without a spoken turn
    assert MARK not in _user(typed_ctx)
    pill = _turn(fam, input_kind="voice", client="assist", context=None)
    assert MARK not in _user(pill) and MARK not in _system(pill)
    assert "READ ALOUD" in _system(pill)                                  # the pill's own, existing instruction


def test_the_system_prompt_and_tools_are_byte_identical_live_or_typed(fam):
    typed = _turn(fam, input_kind="text", context=None)
    live = _turn(fam, input_kind="voice", context=LIVE)
    assert _system(typed) == _system(live)
    assert json.dumps(typed.get("tools"), sort_keys=True) == json.dumps(live.get("tools"), sort_keys=True)
    assert "renders Markdown" in _system(live)                           # the chat style is untouched


def test_the_note_is_golden_text():
    plain = voice_style.note()
    assert plain.startswith("[Live voice conversation: your answer will be SPOKEN ALOUD")
    for must in ("no tables", "no bullet or numbered lists", "no Markdown", "no emoji", "no raw URLs",
                 "Lead with the answer", "round when precision is not needed", "user's language",
                 "Never read out citations", "offer to prepare it as a document"):
        assert must in plain
    assert "consult_agent" not in plain and "artifact tool" not in plain
    assert "consult_agent (background=true, as_artifact=true)" in voice_style.note(consult=True, artifact=True)
    assert "artifact tool" in voice_style.note(artifact=True) and "consult_agent" not in voice_style.note(artifact=True)
    assert voice_style.note() == voice_style.note()                       # constant text


def test_the_history_keeps_no_trace_of_the_note(fam):
    _turn(fam, "dimmi il saldo", input_kind="voice", context=LIVE)
    sess = orchestrator.get_session(P, None)
    # a later typed turn on the same session sees plain history
    fam.llm_reply("ok")
    _turn(fam, "e ora?", input_kind="text", context=None)
    assert all(MARK not in json.dumps(m) for m in fam.llm_requests[-1]["messages"][:-1])


def test_a_live_turn_offers_the_background_document_when_consult_is_offered(fam, client):
    r = client.post("/v1/agents", json={"name": "Finance", "description": "Personal finances.",
                                        "instructions": "You are the finance agent.", "tools": ["web_search"]},
                    headers=A)
    assert r.status_code == 201
    req = _turn(fam, input_kind="voice", context=LIVE)
    assert "as_artifact=true" in _user(req)


# ── the socket marks a live turn ────────────────────────────────────────────

def test_the_socket_marks_only_spoken_turns_of_chat_clients_with_voice_out(fam, monkeypatch):
    seen = []

    async def fake_start(p, sess, text, context=None, **kw):
        seen.append(context)
        return SimpleNamespace(device_actions=None, text="", conversation_id=None, reply="", sources=[])
    monkeypatch.setattr(orchestrator, "start_turn", fake_start)

    def run(client, tts, stt_ms):
        conn = ws.Conn.__new__(ws.Conn)
        conn.p, conn.sess, conn.tts = P, SimpleNamespace(lock=asyncio.Lock()), tts
        conn.context, conn.conversation_id = {"mode": "app"}, None

        async def after(*a, **k):
            return None
        conn._after = after
        r = SimpleNamespace(client=client, conn=None, emit=None, early_stt_ms=None)
        asyncio.run(conn.run_text_turn(r, "t1", "ciao", 0.0, stt_ms))
        return seen[-1]

    assert (run("chat", True, 120) or {}).get(voice_style.CONTEXT_KEY) is True
    assert voice_style.CONTEXT_KEY not in (run("assist", True, 120) or {})      # the pill
    assert voice_style.CONTEXT_KEY not in (run("chat", False, 120) or {})       # no voice out
    assert voice_style.CONTEXT_KEY not in (run("chat", True, None) or {})       # typed on that socket
    assert voice_style.CONTEXT_KEY not in {"mode": "app"}                       # never kept on the connection


# ── a consulted specialist ──────────────────────────────────────────────────

def _ctx(conv=True, live=True, cid="conv-1"):
    from assist.tools import ToolContext
    sess = SimpleNamespace(id="s-1", client="chat", conversation_id=cid, history=[], token_name="t",
                           device_tools={}, attachments=[], attachments_at=0.0)
    ctx = ToolContext(principal=P, session=sess, turn_id="t-1")
    if conv:
        ctx.conversation = {"id": cid, "owner": "alice"}
    ctx.live_voice = live
    return ctx


def test_a_foreground_consult_in_a_live_turn_is_told_to_speak(fam, client, monkeypatch):
    client.post("/v1/agents", json={"name": "Finance", "description": "x", "instructions": "y",
                                    "tools": ["web_search"]}, headers=A)
    briefs = []

    async def fake_sub(p, a, text, **kw):
        briefs.append(text)
        return SimpleNamespace(text="Roughly four hundred euro.", sources=[], confirm=None, awaiting=[])
    monkeypatch.setattr(consult, "_sub_turn", fake_sub)
    asyncio.run(consult.run(_ctx(live=True), {"agent": "Finance", "question": "monthly spend?"}))
    asyncio.run(consult.run(_ctx(live=False), {"agent": "Finance", "question": "monthly spend?"}))
    assert MARK in briefs[0] and MARK not in briefs[1]


def test_a_background_consult_asked_as_a_document_is_saved_as_an_artifact(fam, client, monkeypatch):
    a = client.post("/v1/agents", json={"name": "Finance", "description": "x", "instructions": "y",
                                        "tools": ["web_search"]}, headers=A).json()
    out = asyncio.run(consult.run(_ctx(cid="conv-doc"), {"agent": "Finance", "question": "yearly table of expenses",
                                           "background": True, "as_artifact": True}))
    assert "saved as a document" in out and "in the background (job" in out
    jobs = [j for j in bgtasks._exec("SELECT * FROM bg_tasks") if j["origin"] == consult.ORIGIN]
    assert len(jobs) == 1 and json.loads(jobs[0]["meta"])["artifact"] is True
    briefs = []

    async def fake_sub(p, ag, text, **kw):
        briefs.append(text)
        return SimpleNamespace(text="# Expenses\n\n| Month | Total |\n|---|---|\n| Jan | 100 |", sources=[],
                               steps=[{"kind": "tool"}])
    monkeypatch.setattr(consult, "_sub_turn", fake_sub)
    text, steps = asyncio.run(consult.run_job(jobs[0]["id"], jobs[0], P))
    assert voice_style.ARTIFACT_BRIEF in briefs[0] and MARK not in briefs[0]
    arts = art_store().by_conversation("conv-doc")
    assert len(arts) == 1 and arts[0]["type"] == "markdown" and arts[0]["title"].startswith("Finance: ")
    assert "| Jan | 100 |" in art_store().version(arts[0]["id"])["content"]
    assert arts[0]["id"] in text and text.startswith("**Finance:**")      # the report names the artifact
    assert a["id"]


def test_without_the_flag_the_background_report_is_the_answer(fam, client, monkeypatch):
    client.post("/v1/agents", json={"name": "Finance", "description": "x", "instructions": "y",
                                    "tools": ["web_search"]}, headers=A)
    asyncio.run(consult.run(_ctx(cid="conv-plain"), {"agent": "Finance", "question": "q", "background": True}))
    jobs = [j for j in bgtasks._exec("SELECT * FROM bg_tasks") if j["origin"] == consult.ORIGIN]
    assert "artifact" not in json.loads(jobs[0]["meta"])

    async def fake_sub(p, ag, text, **kw):
        assert voice_style.ARTIFACT_BRIEF not in text
        return SimpleNamespace(text="Plain answer.", sources=[], steps=[])
    monkeypatch.setattr(consult, "_sub_turn", fake_sub)
    text, _ = asyncio.run(consult.run_job(jobs[0]["id"], jobs[0], P))
    assert text == "**Finance:**\n\nPlain answer." and art_store().by_conversation("conv-plain") == []


# ── the table that slips through ────────────────────────────────────────────

TABLE = ("Ecco il confronto:\n| Fondo | Rendimento | Costo |\n|---|---|---|\n"
         "| Alfa | 5 | 2 |\n| Beta | 4 | 1 |\n\nIn sintesi Alfa rende di più.")


def _speak(monkeypatch, chunks, lang="it", labels=None):
    monkeypatch.setenv("ASSIST_LANG", lang)
    sent = []

    async def fake_stream(text, fmt="pcm", lang=None):
        sent.append(text)
        yield b"RIFF" + b"\x00" * 36 + b"data" + b"\x00\x00\x00\x00" + b"\x01\x00" * 480
    monkeypatch.setattr(llm, "speech_stream", fake_stream)

    class Out:
        async def emit(self, m):
            pass

        async def send_bytes(self, b):
            pass

    async def run():
        sp = ws.Speaker(Out(), "t", 0.0, True)
        if labels:
            sp.hide_labels(labels)
        for c in chunks:
            sp.feed(c)
        await sp.finish()
        return sp
    sp = asyncio.run(run())
    return sent, sp


@pytest.mark.parametrize("size", [1, 3, 7, 1000])
def test_a_streamed_table_never_reads_its_header_as_a_row(monkeypatch, size):
    chunks = [TABLE[i:i + size] for i in range(0, len(TABLE), size)]
    sent, sp = _speak(monkeypatch, chunks)
    joined = "\n".join(sent)
    assert "Alfa: Rendimento" in joined and "Beta: Rendimento" in joined
    assert not any("Fondo" in s for s in sent)                      # the header row is not a sentence of its own
    assert not any(c in joined for c in "|"), sent
    assert sent[0].startswith("Ecco il confronto") and sent[-1].startswith("In sintesi")
    assert not any("Fondo" in w for w, _ in sp.pieces)               # pieces (written) hold sentences, no header row


def test_a_table_at_the_end_of_the_answer_is_flushed(monkeypatch):
    sent, _ = _speak(monkeypatch, ["| Voce | Valore |\n|---|---|\n| Rata | 512 |"])
    assert len(sent) == 1 and sent[0].startswith("Rata:") and "Voce" not in sent[0]


def test_a_long_table_is_cut_and_says_the_rest_is_on_screen(monkeypatch):
    monkeypatch.setenv("VOICE_TABLE_MAX_ROWS", "2")
    rows = "".join(f"| Voce{i} | {i} |\n" for i in range(5))
    sent, _ = _speak(monkeypatch, ["| Nome | Valore |\n|---|---|\n" + rows + "\nFine."])
    assert len(sent) == 4 and "Le altre tre righe sono sullo schermo." in sent[2] and sent[3].startswith("Fine")
    assert not any("Voce3" in s for s in sent)


def test_a_cap_of_zero_reads_every_row(monkeypatch):
    monkeypatch.setenv("VOICE_TABLE_MAX_ROWS", "0")
    rows = "".join(f"| Voce{i} | {i} |\n" for i in range(12))
    sent, _ = _speak(monkeypatch, ["| Nome | Valore |\n|---|---|\n" + rows])
    assert len(sent) == 12


def test_split_sentences_keeps_a_row_whole():
    out, rest = ws.split_sentences("Ecco:\n| Voce | Costo: stimato circa dodici euro, tutto compreso, davvero | x |\n| B |")
    assert out[0] == "Ecco:" and out[1].endswith("x |") and rest == "| B |"


def test_the_text_on_screen_is_not_changed(monkeypatch):
    # the written text of the turn is what the chat shows: only the engine's string differs
    _, sp = _speak(monkeypatch, [TABLE])
    assert all("|" not in w for w, _ in sp.pieces)                   # pieces are the spoken-side units
    assert "| Alfa | 5 | 2 |" in TABLE                              # the table itself is never rewritten here
    assert speech_text.is_table_line("| a | b |") and not speech_text.is_table_line("a | b")


def test_a_relayed_agent_label_is_shown_but_not_said(monkeypatch):
    sent, _ = _speak(monkeypatch, ["Nova Tax: Ecco i dati.\n\nLuna Desk: Altro dato."], labels=["Nova Tax", "Luna Desk"])
    joined = " ".join(sent)
    assert "Nova" not in joined and "Luna" not in joined and "Ecco i dati" in joined and "Altro dato" in joined


def test_without_labels_a_colon_phrase_is_still_said(monkeypatch):
    sent, _ = _speak(monkeypatch, ["Attenzione: domani piove."])
    assert "Attenzione" in " ".join(sent)
