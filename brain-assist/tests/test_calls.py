# SPDX-License-Identifier: MPL-2.0
"""P7 Chiamate: numeri, nomi dei file, schema del riassunto, scheda del
chiamante (scope compreso), importazione idempotente, elaborazione e annullamento."""
import asyncio
import json
import os

import httpx
import pytest
import sys

from conftest import bearer
from assist import calls


@pytest.fixture(autouse=True)
def _clean(fake):
    calls.reset_cache()
    for var in ("CALLS_STORE", "CALLS_RAW_STORE"):
        try:
            os.remove(os.environ[var])
        except FileNotFoundError:
            pass
    calls._MIGRATED.clear()
    yield
    calls.reset_cache()


def _tok(fake, scope="erin+family", allowed=("erin", "family"), tok="sbmcp_e"):
    fake.add_token(tok, scope, list(allowed))
    return bearer(tok)


# ── numeri ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("raw,e164", [
    ("+33 6 39 98 00 01", "+33639980001"),
    ("06 39 98 00 01", "+33639980001"),
    ("0033639980001", "+33639980001"),
    ("33639980001", "+33639980001"),
    ("+39 333 123 4567", "+393331234567"),
    ("3331234567", None),          # cellulare italiano senza prefisso: non si indovina
    ("3949", None), ("", None), ("privato", None),
])
def test_normalize_number(raw, e164):
    assert calls.normalize_number(raw, "33") == e164


def test_match_key_last_nine_digits_matches_all_formats():
    keys = {calls.match_key(x) for x in ("+33 6 39 98 00 01", "06.39.98.00.01", "0033639980001")}
    assert keys == {"639980001"}
    assert calls.match_key("3949") is None


# ── nomi dei file di ShizuCallRecorder ──────────────────────────────────────
def test_parse_recording_name_full():
    d = calls.parse_recording_name("20260912_195316.892+0200_out_+33639980001.ogg")
    assert d == {"started_at": "2026-09-12T19:53:16.892+02:00", "direction": "out",
                 "number": "+33639980001", "ext": "ogg"}


def test_parse_recording_name_variants():
    d = calls.parse_recording_name("/sdcard/CallRecording/20261001_080102-0500_in_0639980001.m4a")
    assert d["started_at"] == "2026-10-01T08:01:02-05:00" and d["direction"] == "in"
    assert d["number"] == "0639980001" and d["ext"] == "m4a"
    hidden = calls.parse_recording_name("20261001_080102.1+0200_in_.ogg")
    assert hidden["number"] is None and hidden["started_at"].endswith(".100+02:00")


@pytest.mark.parametrize("name", ["note.ogg", "20261301_080102+0200_in_06.ogg",
                                  "20261001_080102+0200_sideways_06.ogg", "20261001_080102+0200_in_06"])
def test_parse_recording_name_rejects(name):
    assert calls.parse_recording_name(name) is None


# ── schema del riassunto ────────────────────────────────────────────────────
def test_validate_summary_normalizes():
    s = calls.validate_summary({
        "summary": "  Parlato del preventivo.  ", "topics": ["preventivo", ""],
        "commitments": [{"who": "IO", "what": "mandare il PDF", "due": "2026-10-09"},
                        {"who": "boh", "what": "richiamare", "due": "venerdì"}, {"what": ""}],
        "dates": [{"date": "2026-10-10", "what": "sopralluogo"}],
        "amounts": [{"amount": "1.200 €", "what": "acconto"}], "follow_ups": ["sentire Cleo"],
        "tasks": [{"title": "Mandare il PDF", "due": "2026-02-30"}, "Prenotare"] + [{"title": f"t{i}"} for i in range(20)],
        "extra": "ignorato"})
    assert s["summary"] == "Parlato del preventivo."
    assert s["topics"] == ["preventivo"]
    assert s["commitments"] == [{"who": "io", "what": "mandare il PDF", "due": "2026-10-09"},
                                {"who": "", "what": "richiamare", "due": None}]
    assert s["tasks"][0] == {"title": "Mandare il PDF", "due": None}     # 30 febbraio
    assert s["tasks"][1] == {"title": "Prenotare", "due": None}
    assert len(s["tasks"]) == 10 and "extra" not in s
    assert set(s) == {"summary", "topics", "commitments", "dates", "amounts", "follow_ups", "tasks"}


@pytest.mark.parametrize("bad", [None, [], {"summary": ""}, {"topics": ["x"]}])
def test_validate_summary_rejects(bad):
    with pytest.raises(ValueError):
        calls.validate_summary(bad)


def test_parse_llm_json_with_fences():
    assert calls.parse_llm_json('```json\n{"summary": "x"}\n```') == {"summary": "x"}
    with pytest.raises(ValueError):
        calls.parse_llm_json("niente json")


# ── indice e scheda del chiamante ───────────────────────────────────────────
INDEX = {"entries": [
    {"contact_id": 123, "name": "Mario Rossi", "phone": "06 39 98 00 01", "description": "Idraulico",
     "job": None, "company": "Rossi SRL", "birthdate": "1980-05-12", "tags": ["notifica-compleanno", "casa"]},  # privacy-guard: allow (invented)
    {"contact_id": 123, "name": "Mario Rossi", "phone": "+33 6 39 98 00 01", "tags": []},   # doppione
    {"contact_id": 7, "name": "Segreto", "phone": "+33 7 00 00 00 01", "tags": ["privato"]},
    {"contact_id": 9, "name": "Senza numero", "phone": "12", "tags": []}]}

DETAIL = {"contact": {"id": 123, "complete_name": "Mario Rossi", "first_name": "Mario", "last_name": "Rossi",
                      "description": "Idraulico", "information": {
                          "career": {"company": "Rossi SRL"},
                          "dates": {"birthdate": {"date": "1980-05-12T00:00:00Z", "age": 46, "is_year_unknown": False}}}},
          "notes": [{"id": i, "body": f"<p>nota {i}</p>", "created_at": f"2026-0{1 + i % 8}-01"} for i in range(30)],
          "activities": [{"id": 1, "summary": "Caffè", "description": "parlato della caldaia",
                          "happened_at": "2026-09-30"}],
          "reminders": [{"title": "Richiamare", "next_expected_date": "2026-10-20"}], "tags": ["casa"]}


def _monica(fake, seen=None):
    def idx(r):
        if seen is not None:
            seen.append(("index", dict(r.url.params)))
        return httpx.Response(200, json=INDEX)
    fake.routes["GET mem0/v1/crm/phone-index"] = idx
    fake.routes["GET mem0/v1/crm/contacts/123"] = lambda r: httpx.Response(200, json=DETAIL)


def test_index_normalizes_dedupes_and_flags_exclusions(client, fake):
    h = _tok(fake)
    _monica(fake)
    d = client.get("/v1/app/caller/index", headers=h).json()
    assert d["user_id"] == "erin" and d["default_cc"] == "33" and isinstance(d["version"], int) and d["version"] > 0
    by = {(e["key"], e["contact_id"]): e for e in d["entries"]}
    assert set(by) == {("639980001", "123"), ("700000001", "7")}
    mario = by[("639980001", "123")]
    assert mario["e164"] == "+33639980001" and mario["birthday"] == "1980-05-12"
    assert mario["relation"] == "Idraulico · Rossi SRL · casa"      # niente tag interni
    assert by[("700000001", "7")]["excluded"] is True and mario["excluded"] is False


def test_index_without_mem0_endpoint_is_503(client, fake):
    h = _tok(fake)
    r = client.get("/v1/app/caller/index", headers=h)
    assert r.status_code == 503 and r.json()["error"]["code"] == "caller.index_unavailable"


def test_caller_scope_enforced(client, fake):
    h = _tok(fake)
    seen = []
    _monica(fake, seen)
    for url in ("/v1/app/caller?number=0639980001&user_id=cleo", "/v1/app/caller/index?user_id=cleo"):
        r = client.get(url, headers=h)
        assert r.status_code == 403 and r.json()["error"]["code"] == "scope.denied"
    assert seen == []                    # mai chiesto a eri-brain-api per conto di un altro
    assert client.get("/v1/app/caller?number=0639980001").status_code == 401
    r = client.get("/v1/app/caller/index?user_id=family", headers=h)
    assert r.status_code == 200 and seen[-1][1]["user_id"] == "family"


def test_caller_card_known_contact(client, fake, mem_tasks):
    h = _tok(fake)
    _monica(fake)
    store = mem_tasks([{"id": 5, "title": "Pagare Mario Rossi", "due": "2026-10-10"},
                       {"id": 6, "title": "Spesa"}])
    d = client.get("/v1/app/caller?number=%2B33639980001", headers=h).json()
    assert d["known"] is True and d["key"] == "639980001" and d["hits"] == []
    c = d["contact"]
    assert c["name"] == "Mario Rossi" and c["relation"].startswith("Idraulico")
    assert len(c["notes"]) == 30 and c["notes"][0]["body"] == "nota 0"     # TUTTE, senza HTML
    assert c["birthday"] == "1980-05-12" and c["age"] == 46 and isinstance(c["birthday_in_days"], int)
    assert [t["id"] for t in c["open_tasks"]] == [store.task("Pagare Mario Rossi").ref]
    assert c["last_talk"]["source"] == "activity" and "caldaia" in c["last_talk"]["text"]
    assert c["reminders"] == [{"title": "Richiamare", "next_expected_date": "2026-10-20"}]


CARD = {"person_id": 123, "is_self": False, "first_name": "Mario", "last_name": "Rossi", "nickname": "Zio",
        "name": "Mario Rossi", "summary": {"text": "Idraulico di famiglia.", "pinned": False, "generated_at": "2026-12-01T10:00:00+00:00",
                                           "edited_at": None, "stale": False},
        "last": {"date": "2026-12-20", "kind": "message", "source": "messaging", "text": "×2 (↓1 ↑1)", "counts": True},
        "important": {"birthday": {"month_day": "05-12", "in_days": 140, "age": 46}, "relations": [{"code": "uncle_aunt", "side": None}],
                      "commitments": [{"text": "restituire la scala", "due": None, "direction": "owed_by_me"}], "notes": ["allergico alle noci"]}}


def test_caller_card_carries_the_person_card(client, fake, mem_tasks):
    h = _tok(fake)
    _monica(fake)
    mem_tasks([])
    fake.routes["GET mem0/v1/people/123/card"] = lambda r: httpx.Response(200, json=CARD)
    c = client.get("/v1/app/caller?number=%2B33639980001", headers=h).json()["contact"]
    assert c["nickname"] == "Zio" and c["is_self"] is False and c["summary"]["text"] == "Idraulico di famiglia."
    assert c["important"]["notes"] == ["allergico alle noci"]
    # the CRM activity of 2026-09-30 is older than the message count of 2026-12-20: the newest wins
    assert c["last_contact"] == {"date": "2026-12-20", "channel": "message", "text": "×2 (↓1 ↑1)", "counts": True}


def test_the_owners_own_card_is_empty_and_flagged(client, fake, mem_tasks):
    h = _tok(fake)
    _monica(fake)
    mem_tasks([])
    fake.routes["GET mem0/v1/people/123/card"] = lambda r: httpx.Response(200, json={**CARD, "is_self": True})
    c = client.get("/v1/app/caller?number=%2B33639980001", headers=h).json()["contact"]
    assert c["is_self"] is True and c["notes"] == [] and c["last_talk"] is None and "summary" not in c


def test_an_older_server_without_the_card_still_answers(client, fake, mem_tasks):
    h = _tok(fake)
    _monica(fake)
    mem_tasks([])
    c = client.get("/v1/app/caller?number=%2B33639980001", headers=h).json()["contact"]       # no card route: 404 upstream
    assert c["name"] == "Mario Rossi" and "summary" not in c and "last_contact" not in c


def test_last_contact_prefers_words_over_counts_on_the_same_day():
    a = {"date": "2026-12-20", "kind": "message", "text": "×2", "counts": True}
    b = {"date": "2026-12-20", "source": "call", "text": "parlato della scala"}
    assert calls.merge_last_contact(a, b)["text"] == "parlato della scala"
    assert calls.merge_last_contact(None, None) is None


def test_the_index_carries_nickname_and_self(client, fake):
    h = _tok(fake)
    fake.routes["GET mem0/v1/crm/phone-index"] = lambda r: httpx.Response(200, json={"entries": [
        {"contact_id": 5, "name": "Nova Example (Nonna)", "first_name": "Nova", "last_name": "Example", "nickname": "Nonna",
         "is_self": False, "phone": "+33 6 39 98 00 05"},
        {"contact_id": 6, "name": "Me Example", "first_name": "Me", "last_name": "Example", "nickname": None,
         "is_self": True, "phone": "+33 6 39 98 00 06"}]})
    by = {e["contact_id"]: e for e in client.get("/v1/app/caller/index", headers=h).json()["entries"]}
    assert by["5"]["nickname"] == "Nonna" and by["5"]["first_name"] == "Nova" and by["5"]["is_self"] is False
    assert by["6"]["is_self"] is True and by["6"]["nickname"] is None


def test_caller_unknown_number_searches_documents(client, fake):
    h = _tok(fake)
    _monica(fake)
    bodies = []

    def rag(r):
        bodies.append(json.loads(r.content))
        return httpx.Response(200, json={"results": [
            {"doc_id": "d1", "title": "Fattura idraulico", "source": "paperless", "user_id": "erin",
             "text": "Tel. 06 39 98 00 02 - grazie"},
            {"doc_id": "d2", "title": "Rumore", "source": "nextcloud", "user_id": "erin",
             "text": "nessun numero qui"}]})
    fake.routes["POST rag/v1/search"] = rag
    d = client.get("/v1/app/caller?number=0639980002", headers=h).json()
    assert d["known"] is False and d["contact"] is None
    assert [x["doc_id"] for x in d["hits"]] == ["d1"]
    assert [b["query"] for b in bodies] == ["+33639980002"]
    assert all(b["user_ids"] == ["erin", "family"] for b in bodies)


def test_caller_create_contact_invalidates_index(client, fake):
    h = _tok(fake)
    _monica(fake)
    client.get("/v1/app/caller/index", headers=h)
    sent = []
    fake.routes["POST mem0/v1/crm/contacts"] = lambda r: (sent.append(json.loads(r.content)),
                                                          httpx.Response(200, json={"id": 99, "complete_name": "Anna B"}))[1]
    d = client.post("/v1/app/caller/contact", headers=h,
                    json={"number": "06 39 98 00 02", "first_name": "Anna", "last_name": "B"}).json()
    assert d == {"contact_id": "99", "name": "Anna B"}
    assert sent[0]["phone"] == "+33639980002" and sent[0]["user_id"] == "erin"
    assert "erin" not in calls._INDEX


# ── importazione ed elaborazione ────────────────────────────────────────────
NAME = "20260912_195316.892+0200_out_+33639980001.ogg"
SUMMARY = {"summary": "Mario manda il preventivo della caldaia.", "topics": ["caldaia"],
           "commitments": [{"who": "altro", "what": "mandare il preventivo", "due": "2026-09-15"}],
           "dates": [], "amounts": [{"amount": "1.200 €", "what": "caldaia"}],
           "follow_ups": [], "tasks": [{"title": "Rispondere a Mario", "due": None}]}


def _upload(client, h, name=NAME, data=b"OggS-finto", **fields):
    return client.post("/v1/calls", headers=h, files={"file": (name, data, "audio/ogg")},
                       data={"filename": name, **fields})


def _writes(fake):
    w = {"act": [], "journal": [], "del_act": [], "del_mem": []}

    def act(r):
        w["act"].append(json.loads(r.content))
        return httpx.Response(200, json={"id": 555})

    def jr(r):
        w["journal"].append(json.loads(r.content))
        return httpx.Response(200, json={"results": [{"id": "mem-9", "event": "ADD"}]})
    fake.routes["POST mem0/v1/crm/activities"] = act
    fake.routes["POST mem0/v1/journal/"] = jr
    fake.routes["DELETE mem0/v1/crm/activities/555"] = lambda r: (w["del_act"].append(dict(r.url.params)),
                                                                    httpx.Response(200, json={"deleted": 555}))[1]
    fake.routes["DELETE mem0/v1/memories/mem-9"] = lambda r: (w["del_mem"].append(1),
                                                               httpx.Response(200, json={"ok": True}))[1]
    return w


def _run():
    return asyncio.run(calls.process_next())


def test_upload_is_idempotent_by_filename(client, fake):
    h = _tok(fake)
    r = _upload(client, h)
    assert r.status_code == 202
    d = r.json()
    assert d["status"] == "queued" and d["direction"] == "out" and d["e164"] == "+33639980001"
    assert d["started_at"] == "2026-09-12T19:53:16.892+02:00"     # dal nome del file
    r2 = _upload(client, h)
    assert r2.status_code == 200 and r2.json()["duplicate"] is True and r2.json()["id"] == d["id"]
    assert len(client.get("/v1/calls", headers=h).json()["calls"]) == 1


def test_upload_validation(client, fake):
    h = _tok(fake)
    assert _upload(client, h, name="registrazione.ogg").status_code == 422      # direzione ignota
    r = _upload(client, h, name="registrazione.ogg", direction="in", number="06", timestamp="ieri")
    assert r.json()["error"]["code"] == "calls.timestamp"
    assert _upload(client, h, data=b"").status_code == 422


def test_process_call_end_to_end_and_undo(client, fake):
    h = _tok(fake)
    _monica(fake)
    w = _writes(fake)
    fake.stt_text = "Allora le mando il preventivo entro lunedì, sono milleduecento euro."
    fake.llm_reply("```json\n" + json.dumps(SUMMARY) + "\n```")
    cid = _upload(client, h).json()["id"]
    audio = calls.get(cid)["audio_path"]
    assert os.path.exists(audio)
    assert _run() == cid
    d = client.get(f"/v1/calls/{cid}", headers=h).json()
    assert d["status"] == "done" and d["contact_name"] == "Mario Rossi" and d["contact_id"] == "123"
    assert d["summary"] == calls.validate_summary(SUMMARY)
    assert d["transcript"].startswith("Allora") and d["audio_deleted"] is True
    assert not os.path.exists(audio)                             # audio cancellato dopo la trascrizione
    assert d["saved"] == {"monica_activity": True, "journal": True}
    assert w["act"][0]["contact_id"] == 123 and w["act"][0]["happened_at"] == "2026-09-12"
    assert "mandare il preventivo" in w["act"][0]["description"]
    assert w["journal"][0]["user_id"] == "erin" and "chiamata" in w["journal"][0]["tags"]
    # STT senza lingua forzata (chiamate in italiano o francese) e modello del riassunto
    stt = [r for r in fake.calls if r.url.path == "/v1/audio/transcriptions"][0]
    assert b'name="language"' not in stt.content
    assert fake.llm_requests[-1]["model"] == "role-batch-fixture"
    # la scheda del chiamante ora ricorda la chiamata
    card = client.get("/v1/app/caller?number=0639980001", headers=h).json()
    assert card["contact"]["last_talk"] == {"source": "call", "date": "2026-09-12",
                                           "text": SUMMARY["summary"], "call_id": cid}
    # annulla
    u = client.post(f"/v1/calls/{cid}/undo", headers=h)
    assert u.status_code == 200 and u.json()["status"] == "undone"
    assert u.json()["undo"] == {"monica_activity": "deleted", "journal": "deleted"}
    assert w["del_act"] == [{"user_id": "erin"}] and w["del_mem"] == [1]
    assert client.post(f"/v1/calls/{cid}/undo", headers=h).json()["status"] == "undone"   # idempotente
    assert len(w["del_act"]) == 1
    # la trascrizione resta finché non si cancella
    assert client.get(f"/v1/calls/{cid}", headers=h).json()["transcript"]
    assert client.delete(f"/v1/calls/{cid}", headers=h).json() == {"deleted": cid}
    assert client.get(f"/v1/calls/{cid}", headers=h).status_code == 404


def _entry_routes(fake, status=200):
    w = {"entry": [], "remove": []}
    fake.routes["POST mem0/v1/people/call-entry"] = lambda r: (w["entry"].append(json.loads(r.content)),
                                                               httpx.Response(status, json={"status": "written"}))[1]
    fake.routes["POST mem0/v1/people/call-entry/remove"] = lambda r: (w["remove"].append(json.loads(r.content)),
                                                                      httpx.Response(200, json={"status": "removed"}))[1]
    return w


def test_a_call_is_one_entry_of_the_contacts_timeline_only_when_switched_on(client, fake, monkeypatch):
    h = _tok(fake)
    _monica(fake)
    _writes(fake)
    e = _entry_routes(fake)
    fake.stt_text = "Allora le mando il preventivo entro lunedi."
    fake.llm_reply("```json\n" + json.dumps(SUMMARY) + "\n```")
    cid = _upload(client, h).json()["id"]
    assert _run() == cid
    assert e["entry"] == []                                               # off by default: the call is saved as before
    # a second call with the switch on
    monkeypatch.setenv("PEOPLE_INGEST_CALLS", "on")
    name2 = "20260913_101010.000+0200_in_+33639980001.ogg"
    fake.llm_reply("```json\n" + json.dumps(SUMMARY) + "\n```")
    cid2 = _upload(client, h, name=name2).json()["id"]
    assert _run() == cid2
    assert len(e["entry"]) == 1
    body = e["entry"][0]
    assert body["person_id"] == 123 and body["call_id"] == cid2 and body["day"] == "2026-09-13" and body["user_id"] == "erin"
    assert body["summary"] == SUMMARY["summary"] and "mandare il preventivo (2026-09-15)" in body["details"]
    assert "1.200" not in json.dumps(body) and "Allora" not in json.dumps(body)       # no amounts, no transcript
    # undo takes it off the timeline again
    u = client.post(f"/v1/calls/{cid2}/undo", headers=h)
    assert u.status_code == 200 and u.json()["undo"]["timeline"] == "removed"
    assert e["remove"] == [{"user_id": "erin", "person_id": 123, "call_id": cid2}]


def test_a_refused_timeline_entry_never_fails_the_call(client, fake, monkeypatch):
    h = _tok(fake)
    _monica(fake)
    _writes(fake)
    _entry_routes(fake, status=503)
    monkeypatch.setenv("PEOPLE_INGEST_CALLS", "on")
    fake.stt_text = "Allora le mando il preventivo."
    fake.llm_reply("```json\n" + json.dumps(SUMMARY) + "\n```")
    cid = _upload(client, h).json()["id"]
    assert _run() == cid
    assert client.get(f"/v1/calls/{cid}", headers=h).json()["status"] == "done"


def test_a_call_with_an_unknown_number_writes_no_timeline_entry(client, fake, monkeypatch):
    h = _tok(fake)
    _monica(fake)
    _writes(fake)
    e = _entry_routes(fake)
    monkeypatch.setenv("PEOPLE_INGEST_CALLS", "on")
    fake.stt_text = "Pronto?"
    fake.llm_reply("```json\n" + json.dumps(SUMMARY) + "\n```")
    cid = _upload(client, h, name="20260914_090000.000+0200_in_+33600000000.ogg").json()["id"]
    assert _run() == cid
    assert e["entry"] == []


def test_recording_kept_then_expires_at_seven_days_only_facts_stay(client, fake, monkeypatch):
    """Whole path with the audio kept for the retention window: upload -> transcript -> facts in the CRM
    timeline -> day 8 purge deletes the audio file AND the raw transcript, the summary and the activity stay."""
    import time
    from brain_core import retention as R
    from assist import retention_calls
    monkeypatch.setenv("CALLS_KEEP_AUDIO", "1")
    h = _tok(fake)
    _monica(fake)
    w = _writes(fake)
    fake.stt_text = "Allora le mando il preventivo entro lunedì, sono milleduecento euro."
    fake.llm_reply(json.dumps(SUMMARY))
    cid = _upload(client, h).json()["id"]
    audio = calls.get(cid)["audio_path"]
    assert _run() == cid
    assert os.path.exists(audio) and calls.get_transcript(cid)          # kept during the window
    assert len(w["act"]) == 1
    now = time.time()
    calls._exec("UPDATE calls SET created=? WHERE id=?", (now - 6 * 86400, cid))
    assert R.run_class(retention_calls.ADAPTER, {}, "live", now=now).purged == 0   # day 6: still there
    assert os.path.exists(audio)
    calls._exec("UPDATE calls SET created=? WHERE id=?", (now - 8 * 86400, cid))
    assert R.run_class(retention_calls.ADAPTER, {}, "live", now=now).purged == 1   # day 8: the default of 7
    assert not os.path.exists(audio) and calls.get_transcript(cid) == ""
    row = calls.get(cid)
    assert row["audio_path"] is None and row["summary"] and "preventivo" in row["summary"]


def test_undo_partial_failure_is_reported(client, fake):
    h = _tok(fake)
    _monica(fake)
    _writes(fake)
    fake.routes["DELETE mem0/v1/crm/activities/555"] = lambda r: httpx.Response(500)
    fake.llm_reply(json.dumps(SUMMARY))
    cid = _upload(client, h).json()["id"]
    _run()
    r = client.post(f"/v1/calls/{cid}/undo", headers=h)
    assert r.status_code == 502 and r.json()["error"]["code"] == "calls.undo_partial"
    assert calls.get(cid)["status"] == "done"          # si puo' riprovare


def test_undo_before_done_is_409(client, fake):
    h = _tok(fake)
    cid = _upload(client, h).json()["id"]
    r = client.post(f"/v1/calls/{cid}/undo", headers=h)
    assert r.status_code == 409


def test_calls_are_private_to_the_uploader(client, fake):
    h = _tok(fake)
    cid = _upload(client, h).json()["id"]
    hc = _tok(fake, "cleo+family", ("cleo", "family"), tok="sbmcp_c")
    assert client.get(f"/v1/calls/{cid}", headers=hc).status_code == 404
    assert client.post(f"/v1/calls/{cid}/undo", headers=hc).status_code == 404
    assert client.delete(f"/v1/calls/{cid}", headers=hc).status_code == 404
    assert client.get("/v1/calls", headers=hc).json()["calls"] == []
    # stesso nome file per un altro utente: chiamata distinta, non un doppione
    assert _upload(client, hc).status_code == 202


def test_excluded_contact_is_not_transcribed(client, fake):
    h = _tok(fake)
    _monica(fake)
    cid = _upload(client, h, name="20261001_080102+0200_in_+33700000001.ogg").json()["id"]
    _run()
    r = calls.get(cid)
    assert r["status"] == "excluded" and r["audio_deleted"] == 1 and not r["transcript"]
    assert not [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"]


def test_number_shared_by_two_contacts_is_excluded_when_any_is_flagged(client, fake):
    """Two contacts on one number, the unflagged one sorted first (the index sorts by contact id): the flag of the second still holds."""
    shared = {"entries": [
        {"contact_id": 5, "name": "Nova", "phone": "+33 7 00 00 00 01", "tags": []},
        {"contact_id": 9, "name": "Luna", "phone": "+33 7 00 00 00 01", "tags": ["privato"]}]}
    h = _tok(fake)
    _monica(fake)
    fake.routes["GET mem0/v1/crm/phone-index"] = lambda r: httpx.Response(200, json=shared)
    cid = _upload(client, h, name="20261001_080102+0200_in_+33700000001.ogg").json()["id"]
    _run()
    r = calls.get(cid)
    assert r["status"] == "excluded" and r["audio_deleted"] == 1 and not r["transcript"]
    assert not [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"]


def test_contact_flagged_after_the_index_was_cached_is_still_excluded(client, fake):
    """The index is cached for a while: a contact flagged «never record» a minute ago must hold for the next call."""
    import copy
    h = _tok(fake)
    _monica(fake)
    assert client.get("/v1/app/caller/index", headers=h).status_code == 200      # cached: contact 123 is NOT excluded
    flagged = copy.deepcopy(INDEX)
    for e in flagged["entries"]:
        if str(e.get("contact_id")) == "123":
            e["tags"] = list(e.get("tags") or []) + ["privato"]
    fake.routes["GET mem0/v1/crm/phone-index"] = lambda r: httpx.Response(200, json=flagged)
    cid = _upload(client, h).json()["id"]
    _run()
    r = calls.get(cid)
    assert r["status"] == "excluded" and r["audio_deleted"] == 1 and not r["transcript"]
    assert not [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"]


def test_summary_fallback_when_model_breaks_schema(client, fake):
    h = _tok(fake)
    _monica(fake)
    _writes(fake)
    fake.llm_reply("non è json")
    fake.llm_reply('{"topics": []}')
    cid = _upload(client, h).json()["id"]
    _run()
    d = client.get(f"/v1/calls/{cid}", headers=h).json()
    assert d["status"] == "done" and d["error"] == "summary_fallback"
    assert d["summary"]["summary"].startswith("(riassunto non disponibile)")


def test_unknown_number_saves_only_journal(client, fake):
    h = _tok(fake)
    _monica(fake)
    w = _writes(fake)
    fake.llm_reply(json.dumps(SUMMARY))
    cid = _upload(client, h, name="20261001_080102+0200_in_+33611111111.ogg").json()["id"]
    _run()
    d = client.get(f"/v1/calls/{cid}", headers=h).json()
    assert d["status"] == "done" and d["contact_id"] is None
    assert d["saved"] == {"monica_activity": False, "journal": True} and w["act"] == []


def test_stt_failure_requeues_then_fails(client, fake, monkeypatch):
    h = _tok(fake)
    _monica(fake)
    monkeypatch.setenv("CALLS_MAX_ATTEMPTS", "2")

    async def boom(*a, **k):
        from assist.errors import ApiError
        raise ApiError(502, "stt.error", "STT HTTP 500")
    monkeypatch.setattr(calls.llm, "transcribe", boom)
    cid = _upload(client, h).json()["id"]
    _run()
    r = calls.get(cid)
    assert r["status"] == "queued" and r["not_before"] > 0 and r["audio_path"]
    calls._exec("UPDATE calls SET not_before=0 WHERE id=?", (cid,))
    _run()
    r = calls.get(cid)
    assert r["status"] == "failed" and "stt.error" in r["error"] and r["audio_deleted"] == 1
    # un file fallito si puo' ricaricare: torna in coda
    r2 = _upload(client, h)
    assert r2.status_code == 202 and r2.json()["status"] == "queued" and r2.json()["id"] == cid


def test_long_audio_is_chunked(client, fake, monkeypatch):
    h = _tok(fake)
    _monica(fake)
    _writes(fake)
    monkeypatch.setattr(calls, "_split_audio", lambda path, s: (900.0, [b"a", b"b", b"c"]))
    texts = iter(["uno", "", "tre"])
    got = []

    async def stt(raw, filename, lang="it", mime="", timeout=60):
        got.append((filename, lang, mime))
        return next(texts)
    monkeypatch.setattr(calls.llm, "transcribe", stt)
    fake.llm_reply(json.dumps(SUMMARY))
    cid = _upload(client, h).json()["id"]
    _run()
    r = calls.get(cid)
    assert r["transcript"] == "uno\ntre" and r["duration_s"] == 900.0
    assert got == [(f"parte0{i}.wav", None, "audio/wav") for i in (1, 2, 3)]


def test_internal_status_counts_calls(client, fake, monkeypatch):
    monkeypatch.setenv("INTERNAL_TOKEN", "itok")
    h = _tok(fake)
    _upload(client, h)
    d = client.get("/v1/internal/status", headers={"Authorization": "Bearer itok"}).json()
    assert d["calls"]["by_status"] == {"queued": 1} and d["calls"]["last_created"]


# ── a decompression bomb never gets decoded (duration cap) ───────────────────

class _FakeAv:
    """A stand-in for PyAV: a container that declares `declared_s` and decodes `frames` frames of 1 s."""

    def __init__(self, declared_s, frames):
        self.declared_s, self.frames, self.decoded = declared_s, frames, 0
        outer = self

        class _Plane:
            def __init__(self, n): self.n = n
            def __bytes__(self): return b"\0" * (self.n * 2)

        class _Out:
            def __init__(self): self.samples = 16000; self.planes = [bytes(16000 * 2)]

        class _Res:
            def __init__(self, **kw): pass
            def resample(self, frame): return [] if frame is None else [_Out()]

        class _Cont:
            duration = int(outer.declared_s * 1_000_000)
            streams = [type("S", (), {"type": "audio"})()]
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def decode(self, stream):
                for _ in range(outer.frames):
                    outer.decoded += 1
                    yield object()

        self.AudioResampler = _Res
        self.open = lambda path: _Cont()


def test_a_recording_that_declares_too_long_is_refused_before_decoding(monkeypatch):
    fav = _FakeAv(declared_s=10 * 3600, frames=5)
    monkeypatch.setitem(sys.modules, "av", fav)
    with pytest.raises(calls.CallTooLong):
        calls._split_audio("x.m4a", 300)
    assert fav.decoded == 0


def test_a_recording_that_lies_about_its_length_stops_decoding_at_the_cap(monkeypatch):
    monkeypatch.setenv("CALLS_MAX_DURATION_S", "10")
    fav = _FakeAv(declared_s=0, frames=1000)
    monkeypatch.setitem(sys.modules, "av", fav)
    with pytest.raises(calls.CallTooLong):
        calls._split_audio("x.m4a", 300)
    assert fav.decoded <= 12


def test_a_normal_recording_still_decodes(monkeypatch):
    monkeypatch.setitem(sys.modules, "av", _FakeAv(declared_s=5, frames=5))
    duration, chunks = calls._split_audio("x.m4a", 300)
    assert duration == 5.0 and chunks is None


def test_a_recording_waits_when_the_caller_index_cannot_be_read(client, fake):
    """No index and no old copy: nobody can say whether the contact is «never record», so the audio is kept and retried."""
    h = _tok(fake)                                       # no phone-index route: the fake answers 404 -> 503
    cid = _upload(client, h).json()["id"]
    _run()
    r = calls.get(cid)
    assert r["status"] == "queued" and r["attempts"] == 1 and not r["transcript"] and not r["summary"]
    assert not [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"]


def test_task_mention_needs_the_whole_name_as_words():
    """A business named after a town: a task about the town is not about the business. Invented data."""
    from assist.calls import _mentions
    biz = {"complete_name": "24/7 Artisan plombier Springfield", "first_name": "24/7 Artisan plombier Springfield"}
    assert not _mentions({"title": "Renew the lease in Springfield"}, biz)
    assert _mentions({"title": "Call 24/7 Artisan Plombier Springfield about the tap"}, biz)
    nova = {"complete_name": "Nova Bianchi (Nova)", "first_name": "Nova", "last_name": "Bianchi", "nickname": "Novi"}
    assert _mentions({"title": "Send Bianchi the draft, ask Nova"}, nova)
    assert _mentions({"title": "Ask Novi"}, nova)
    assert not _mentions({"title": "Nova Bianchini party"}, {"complete_name": "Nova Bianchi", "first_name": "Nova", "last_name": "Bianchi"})
    assert _mentions({"title": "Chiama Zoe Muller"}, {"complete_name": "Zoé Müller"})
