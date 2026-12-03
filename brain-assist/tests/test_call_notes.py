# SPDX-License-Identifier: AGPL-3.0-only
"""Notes left from the after-call popup: idempotent intake, the retention class, the distilled fact
(one per note, attributed, tagged, never a secret, held until the contacts-facts sink exists) and the
outcome chip that proposes a task."""
import asyncio
import json
import os
import sys
import types

import pytest

from assist import call_notes, calls
from test_calls import NAME, SUMMARY, _clean, _monica, _tok, _writes  # noqa: F401  (shared fixtures/helpers)

CID = "0f3c9a1e-77aa-4b1d"


def _post(client, h, **body):
    return client.post("/v1/calls/notes", headers=h, json={
        "client_id": CID, "number": "06 39 98 00 01", "direction": "out",
        "started_at": "2026-09-12T19:53:16+02:00", "text": "Mario preferisce essere chiamato la mattina.", **body})


def _run():
    return asyncio.run(calls.process_next())


NOTE_SUMMARY = {**SUMMARY, "summary": "Mario preferisce la mattina.", "tasks": [],
                "fact": "Mario preferisce essere chiamato la mattina."}


# ── pure rules ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,secret", [
    ("la carta è 4539 1488 0343 6467", True),            # Luhn-valid test number
    ("la carta è 1234 5678 9012 3456", False),           # not a card (Luhn fails)
    ("IBAN FR76 3000 6000 0112 3456 7890 189", True),
    ("la password è rosa", True),
    ("il PIN del bancomat", True),
    ("preferisce la mattina", False),
    ("richiamare il 0639980001", False),                  # a phone number is not a card
])
def test_has_secret(text, secret):
    assert call_notes.has_secret(text) is secret


def test_tags_and_fact_shape():
    assert call_notes.tags_for("ha una visita dal medico") == ["sensibile", "salute"]
    assert call_notes.tags_for("vuole sentire l'avvocato per la causa") == ["sensibile", "legale"]
    assert call_notes.tags_for("preferisce la mattina") == []
    f = call_notes.build_fact("Sua figlia inizia la scuola a settembre. Altro.", "Mario Rossi", "2026-09-12", "Erin")
    assert f["text"].startswith("Erin's note on the call of 2026-09-12 with Mario Rossi: ")
    assert f["text"].endswith("settembre.") and "Altro" not in f["text"]      # ONE sentence
    assert f["tags"] == ["sensibile", "famiglia"] and f["source"] == "call_note"


def test_fact_with_a_secret_or_nothing_is_dropped():
    assert call_notes.build_fact("la password del wifi è rosa", "M", "2026-09-12", "Erin") is None
    assert call_notes.build_fact("", "M", "2026-09-12", "Erin") is None
    assert call_notes.build_fact("nessuno", "M", "2026-09-12", "Erin") is None


def test_outcome_chip_task_and_retention():
    assert call_notes.outcome_task("callback", "Mario")["title"] == "Call back Mario"
    assert call_notes.outcome_task("none", "Mario") is None and call_notes.outcome_task(None, "M") is None
    assert call_notes.retention("note")["class"] == "call_note"
    assert call_notes.retention("recording")["class"] == "call_recording"
    assert call_notes.client_id_ok(CID) and not call_notes.client_id_ok("short") and not call_notes.client_id_ok("a b c d e f g h")


# ── intake ──────────────────────────────────────────────────────────────────
def test_text_note_is_idempotent_and_marked_for_retention(client, fake):
    h = _tok(fake)
    r = _post(client, h, mode="dictated", outcome="callback")
    assert r.status_code == 202
    d = r.json()
    assert d["kind"] == "note" and d["status"] == "queued" and d["note_mode"] == "dictated"
    assert d["retention"]["class"] == "call_note" and d["e164"] == "+33639980001"
    r2 = _post(client, h)
    assert r2.status_code == 200 and r2.json()["duplicate"] is True and r2.json()["id"] == d["id"]
    assert len(client.get("/v1/calls", headers=h).json()["calls"]) == 1
    # the same phone-side id from another account is another note
    h2 = _tok(fake, scope="ann", allowed=("ann",), tok="sbmcp_a")
    assert _post(client, h2).status_code == 202


def test_note_validation(client, fake):
    h = _tok(fake)
    assert client.post("/v1/calls/notes", headers=h, json={"text": "x"}).json()["error"]["code"] == "calls.client_id"
    assert client.post("/v1/calls/notes", headers=h, json={"client_id": CID}).json()["error"]["code"] == "calls.note_empty"
    assert _post(client, h, direction="sideways").json()["error"]["code"] == "calls.direction"
    assert _post(client, h, started_at="ieri").json()["error"]["code"] == "calls.timestamp"
    assert _post(client, h, text="x" * (calls.NOTE_MAX_CHARS + 1)).status_code == 413
    assert client.post("/v1/calls/notes", headers=h, content=b"nope",
                       ).status_code in (415, 422)


def test_audio_note_is_multipart(client, fake):
    h = _tok(fake)
    r = client.post("/v1/calls/notes", headers=h, files={"file": ("n.m4a", b"fake-aac", "audio/mp4")},
                    data={"client_id": CID, "number": "0639980001", "direction": "in", "mode": "audio"})
    assert r.status_code == 202 and r.json()["note_mode"] == "audio"
    assert os.path.exists(calls.get(r.json()["id"])["audio_path"])
    assert client.post("/v1/calls/notes", headers=h, files={"file": ("n.m4a", b"", "audio/mp4")},
                       data={"client_id": CID + "x"}).json()["error"]["code"] == "calls.empty"


# ── processing ──────────────────────────────────────────────────────────────
def test_text_note_end_to_end_holds_the_fact_without_a_sink(client, fake):
    h = _tok(fake)
    _monica(fake)
    w = _writes(fake)
    fake.llm_reply(json.dumps(NOTE_SUMMARY))
    cid = _post(client, h, outcome="callback").json()["id"]
    assert _run() == cid
    d = client.get(f"/v1/calls/{cid}", headers=h).json()
    assert d["status"] == "done" and d["contact_name"] == "Mario Rossi" and d["kind"] == "note"
    assert d["transcript"] == "Mario preferisce essere chiamato la mattina."       # verbatim, no STT
    assert not [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"]
    assert d["summary"]["tasks"][0] == {"title": "Call back Mario Rossi", "due": None}   # the chip's proposal
    assert d["saved"] == {"monica_activity": True, "journal": True}
    assert w["act"][0]["summary"] == "Nota sulla telefonata"
    assert "nota-chiamata" in w["journal"][0]["tags"]
    assert d["facts_status"] == "held"                                             # no contacts-facts sink yet
    assert json.loads(calls.get(cid)["fact"])["tags"] == []
    # the note prompt (not the recording one) went to the model
    assert "NOTE" in fake.llm_requests[-1]["messages"][0]["content"]


def test_fact_goes_through_the_sink_when_it_exists(client, fake, monkeypatch):
    h = _tok(fake)
    _monica(fake)
    _writes(fake)
    seen = []

    class Sink:
        async def publish(self, user_id, contact_id, fact):
            seen.append((user_id, contact_id, fact))
            return call_notes.FACT_PUBLISHED

    mod = types.ModuleType("assist.contacts_facts")
    mod.SINK = Sink()
    monkeypatch.setitem(sys.modules, "assist.contacts_facts", mod)
    monkeypatch.setattr("assist.contacts_facts", mod, raising=False)
    fake.llm_reply(json.dumps({**NOTE_SUMMARY, "fact": "Ha una visita dal medico a ottobre."}))
    cid = _post(client, h).json()["id"]
    _run()
    assert client.get(f"/v1/calls/{cid}", headers=h).json()["facts_status"] == "published"
    assert seen[0][0] == "erin" and seen[0][1] == "123" and seen[0][2]["tags"] == ["sensibile", "salute"]


def test_a_secret_in_the_fact_is_never_published(client, fake):
    h = _tok(fake)
    _monica(fake)
    _writes(fake)
    fake.llm_reply(json.dumps({**NOTE_SUMMARY, "fact": "Il PIN della carta è 4821."}))
    cid = _post(client, h).json()["id"]
    _run()
    assert client.get(f"/v1/calls/{cid}", headers=h).json()["facts_status"] == "none"
    assert calls.get(cid)["fact"] is None


def test_audio_note_is_transcribed_then_processed(client, fake):
    h = _tok(fake)
    _monica(fake)
    _writes(fake)
    fake.stt_text = "Mario preferisce essere chiamato la mattina."
    fake.llm_reply(json.dumps(NOTE_SUMMARY))
    cid = client.post("/v1/calls/notes", headers=h, files={"file": ("n.m4a", b"fake-aac", "audio/mp4")},
                      data={"client_id": CID, "number": "0639980001", "direction": "out", "mode": "audio"}).json()["id"]
    audio = calls.get(cid)["audio_path"]
    _run()
    d = client.get(f"/v1/calls/{cid}", headers=h).json()
    assert d["status"] == "done" and d["transcript"].startswith("Mario") and d["audio_deleted"] is True
    assert not os.path.exists(audio)
    assert [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"]


def test_excluded_contact_note_keeps_no_text(client, fake):
    h = _tok(fake)
    _monica(fake)
    cid = client.post("/v1/calls/notes", headers=h, json={
        "client_id": CID, "number": "+33 7 00 00 00 01", "direction": "in", "text": "segreto"}).json()["id"]
    _run()
    r = calls.get(cid)
    assert r["status"] == "excluded" and not r["note_text"] and not r["transcript"]


def test_legacy_database_is_migrated(client, fake, tmp_path, monkeypatch):
    import sqlite3
    path = str(tmp_path / "old.sqlite")
    c = sqlite3.connect(path)
    c.execute(calls._SCHEMA)
    c.commit()
    c.close()
    monkeypatch.setenv("CALLS_STORE", path)
    calls.reset_cache()
    assert calls._exec("SELECT kind FROM calls") == []
