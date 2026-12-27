# SPDX-License-Identifier: MPL-2.0
"""SPEC §822: raw call data (audio + transcript) in a separate store, and its tiered expiry. Invented data only."""
import asyncio
import os
import sqlite3
import time

import pytest

from brain_core import retention as R
from assist import calls, retention_calls

D = 86400
NOW = time.time()


@pytest.fixture(autouse=True)
def _clean(fake):
    for var in ("CALLS_STORE", "CALLS_RAW_STORE"):
        try:
            os.remove(os.environ[var])
        except FileNotFoundError:
            pass
    calls._MIGRATED.clear()
    yield
    calls._MIGRATED.clear()


def _call(cid, age_days, status="done", summary='{"summary": "x"}', audio=True, transcript="uno due tre", user="erin", keep=0):
    path = None
    if audio:
        os.makedirs(calls._cfg()["audio_dir"], exist_ok=True)
        path = os.path.join(calls._cfg()["audio_dir"], cid + ".m4a")
        open(path, "wb").write(b"RIFFfake")
    calls._exec("INSERT INTO calls(id,user_id,principal,filename,status,audio_path,summary,created,keep) VALUES (?,?,?,?,?,?,?,?,?)",
                (cid, user, "{}", cid + ".m4a", status, path, summary, NOW - age_days * D, keep))
    if transcript:
        calls.set_transcript(cid, transcript)
    return path


def test_raw_store_is_a_separate_file_under_raw_dir():
    cfg = calls._cfg()
    assert os.path.dirname(cfg["raw_store"]).endswith("raw") and cfg["raw_store"] != cfg["store"]
    _call("c1", 1)
    main = sqlite3.connect(cfg["store"])
    text = " ".join(str(v) for row in main.execute("SELECT * FROM calls") for v in row)
    assert "uno due tre" not in text                      # the file that is backed up has no transcript
    assert calls.get_transcript("c1") == "uno due tre" and calls.get("c1")["transcript"] == "uno due tre"
    assert calls.public(calls.get("c1"))["transcript_chars"] == 11


def test_legacy_transcripts_are_moved_out_of_the_main_db_and_vacuumed():
    cfg = calls._cfg()
    legacy = sqlite3.connect(cfg["store"])
    legacy.execute("CREATE TABLE calls (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, principal TEXT NOT NULL, filename TEXT NOT NULL, "
                   "direction TEXT, number TEXT, e164 TEXT, mkey TEXT, started_at TEXT, duration_s REAL, status TEXT NOT NULL, error TEXT, "
                   "audio_path TEXT, audio_deleted INTEGER DEFAULT 0, transcript TEXT, summary TEXT, contact_id TEXT, contact_name TEXT, "
                   "monica_activity_id TEXT, journal_id TEXT, created REAL NOT NULL, finished REAL, attempts INTEGER DEFAULT 0, "
                   "not_before REAL DEFAULT 0, undone_at REAL, undo TEXT, delivery TEXT, UNIQUE(user_id, filename))")
    legacy.execute("INSERT INTO calls(id,user_id,principal,filename,status,transcript,created) VALUES ('old','erin','{}','f','done',?,1)",
                   ("legacy secret words " * 50,))
    legacy.commit()
    legacy.close()
    assert calls.get("old")["transcript"].startswith("legacy secret words")
    raw = open(cfg["store"], "rb").read()
    assert b"legacy secret words" not in raw              # gone from the backed-up file, free pages included
    assert calls.get("old")["transcript_chars"] == len("legacy secret words " * 50)


def test_purge_removes_audio_and_transcript_but_keeps_summary():
    path = _call("old", 200)
    rep = R.run_class(retention_calls.ADAPTER, {}, "live", now=NOW)
    assert rep.purged == 1 and rep.layers == {"audio_file": 1, "transcript": 1, "note_text": 0}
    r = calls.get("old")
    assert not os.path.exists(path) and r["transcript"] == "" and r["summary"] and r["transcript_purged_at"]
    assert calls.public(r)["transcript_purged"] is True
    assert R.run_class(retention_calls.ADAPTER, {}, "live", now=NOW).purged == 0       # idempotent


def test_gate_young_keep_and_undistilled_are_untouched():
    p_young = _call("young", 3)
    p_keep = _call("pinned", 200, keep=1)
    p_fail = _call("failed", 200, status="failed", summary=None)
    p_empty = _call("empty", 200, status="empty", summary=None, transcript="")
    rep = R.run_class(retention_calls.ADAPTER, {}, "live", now=NOW)
    assert (rep.purged, rep.kept, rep.undistilled) == (1, 1, 1)
    for p in (p_young, p_keep, p_fail):
        assert os.path.exists(p)
    assert not os.path.exists(p_empty)                      # nothing was said: nothing to distil, nothing to keep
    assert calls.get_transcript("young") and calls.get_transcript("pinned") and calls.get_transcript("failed")


def test_failed_call_goes_back_in_the_queue_not_purged():
    _call("failed", 200, status="failed", summary=None)
    R.run_class(retention_calls.ADAPTER, {}, "live", now=NOW)
    assert calls.get("failed")["status"] == "queued" and calls.get_transcript("failed")


def test_dry_run_deletes_nothing_and_per_person_days():
    p1 = _call("a", 200, user="erin")
    p2 = _call("b", 200, user="sam")
    prefs = {"erin": {"calls": 0}, "sam": {"calls": 365}}
    rep = R.run_class(retention_calls.ADAPTER, prefs, "live", now=NOW)
    assert rep.purged == 0 and os.path.exists(p1) and os.path.exists(p2)                  # 0 = forever; 365 > 200 days
    rep = R.run_class(retention_calls.ADAPTER, {"erin": {"calls": 30}}, "dry_run", now=NOW)
    assert rep.eligible == 2 and rep.purged == 0 and os.path.exists(p1)   # sam: default 7


def test_audio_that_cannot_be_deleted_keeps_the_transcript(monkeypatch):
    path = _call("old", 200)
    monkeypatch.setattr(os, "remove", lambda p: (_ for _ in ()).throw(PermissionError()))
    rep = R.run_class(retention_calls.ADAPTER, {}, "live", now=NOW)
    assert rep.failed == 1 and rep.purged == 0 and calls.get_transcript("old")
    monkeypatch.undo()
    assert R.run_class(retention_calls.ADAPTER, {}, "live", now=NOW).purged == 1 and not os.path.exists(path)


def test_delete_call_drops_raw_transcript(client, fake):
    from conftest import bearer
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    _call("c9", 1)
    assert client.delete("/v1/calls/c9", headers=bearer("sbmcp_e")).status_code == 200
    assert calls.get_transcript("c9") == ""


def test_job_combines_both_services_and_needs_both_live(monkeypatch):
    seen = {}

    async def fake_req(method, url, **kw):
        if url.endswith("/prefs"):
            return {"mode": "live", "prefs": {}}
        seen["body"] = kw["json"]
        return {"classes": [{"class": "capture", "mode": kw["json"]["mode"], "eligible": 2, "purged": 0, "undistilled": 1}]}
    monkeypatch.setattr(retention_calls.brain, "_req", fake_req)
    path = _call("old", 200)
    monkeypatch.setenv("RETENTION_MODE", "dry_run")
    out = asyncio.run(retention_calls.job({}))
    assert out["status"] == "ok" and seen["body"]["mode"] == "dry_run" and os.path.exists(path)
    assert "UNDISTILLED=1" in out["detail"] and "erin" not in out["detail"]
    monkeypatch.setenv("RETENTION_MODE", "live")
    out = asyncio.run(retention_calls.job({}))
    assert seen["body"]["mode"] == "live" and not os.path.exists(path)
    out = asyncio.run(retention_calls.job({"dry_run": True}))
    assert seen["body"]["mode"] == "dry_run"


def test_default_is_seven_days_audio_and_transcript_go_summary_stays():
    young = _call("young", 5, user="nova")
    old = _call("old", 8, user="nova", summary='{"summary": "Nova promised to send the plan by Friday"}')
    rep = R.run_class(retention_calls.ADAPTER, {}, "live", now=NOW)           # nobody chose: the 7-day default
    assert rep.purged == 1
    assert os.path.exists(young) and calls.get_transcript("young")
    assert not os.path.exists(old) and calls.get("old")["audio_path"] is None and calls.get("old")["audio_deleted"]
    assert calls.get_transcript("old") == ""
    assert "send the plan" in calls.get("old")["summary"]                       # the distilled facts stay
    assert R.days_for({}, "calls") == 7


def _note(cid, age_days, status="done", summary='{"summary": "x"}', text="verbatim after-call words", user="erin"):
    calls._exec("INSERT INTO calls(id,user_id,principal,filename,status,summary,created,kind,note_text) VALUES (?,?,?,?,?,?,?,?,?)",
                (cid, user, "{}", cid + ".txt", status, summary, NOW - age_days * D, "note", text))


def test_note_text_expires_with_the_transcript_once_the_summary_exists():
    _note("n1", 200)
    _note("n2", 200, status="failed", summary=None)          # no summary yet: the words are all there is
    _note("n3", 3)                                           # inside the window
    rep = R.run_class(retention_calls.ADAPTER, {}, "live", now=NOW)
    assert rep.purged == 1 and rep.layers.get("note_text") == 1
    assert not calls.get("n1")["note_text"] and calls.get("n1")["summary"]        # the summary stays
    assert calls.get("n2")["note_text"] and calls.get("n3")["note_text"]
    assert R.run_class(retention_calls.ADAPTER, {}, "live", now=NOW).purged == 0   # idempotent


def test_note_text_is_not_left_in_a_free_page():
    _note("n1", 200, text="distinctive-words-xyz " * 5)
    R.run_class(retention_calls.ADAPTER, {}, "live", now=NOW)
    assert b"distinctive-words-xyz" not in open(calls._cfg()["store"], "rb").read()


def test_note_text_dry_run_changes_nothing():
    _note("n1", 200)
    rep = R.run_class(retention_calls.ADAPTER, {}, "dry_run", now=NOW)
    assert rep.eligible == 1 and rep.purged == 0 and calls.get("n1")["note_text"]


def test_transcripts_carry_their_owner_and_orphans_are_swept():
    _call("c1", 1, user="erin")
    rc = sqlite3.connect(calls._cfg()["raw_store"])
    assert rc.execute("SELECT user_id FROM call_transcripts WHERE call_id='c1'").fetchone()[0] == "erin"
    rc.execute("INSERT INTO call_transcripts(call_id, transcript, stored) VALUES ('ghost','words',1)")
    rc.commit()
    rc.close()
    assert calls.sweep_orphan_transcripts() == 1
    assert calls.get_transcript("ghost") == "" and calls.get_transcript("c1")
