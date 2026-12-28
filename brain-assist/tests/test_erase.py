# SPDX-License-Identifier: MPL-2.0
"""Audit P-1: brain-assist's half of an erasure. Invented data in throw-away stores."""
import json
import os
import sqlite3

import pytest

from assist import calls, erase


def _history(path):
    c = sqlite3.connect(path)
    c.executescript("""
    PRAGMA foreign_keys=ON;
    CREATE TABLE conversations (id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT);
    CREATE TABLE messages (pk INTEGER PRIMARY KEY, id TEXT UNIQUE, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, content TEXT);
    CREATE TABLE attachments (id TEXT PRIMARY KEY, message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE, conversation_id TEXT NOT NULL);
    CREATE TABLE schema_migrations (version INTEGER);
    -- the real history store has an external-content FTS5 index over messages, kept by triggers (history/migrations.py)
    CREATE VIRTUAL TABLE messages_fts USING fts5(content, content='messages', content_rowid='pk', tokenize='unicode61');
    CREATE TRIGGER messages_ai AFTER INSERT ON messages BEGIN
      INSERT INTO messages_fts(rowid, content) VALUES (new.pk, new.content); END;
    CREATE TRIGGER messages_ad AFTER DELETE ON messages BEGIN
      INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.pk, old.content); END;
    INSERT INTO conversations VALUES ('c1','bob','xyzzy title'),('c2','carol','kept');
    INSERT INTO messages (id, conversation_id, content) VALUES ('m1','c1','secret words xyzzy'),('m2','c2','kept words');
    INSERT INTO attachments VALUES ('aa11bb22cc33dd44ee55ff6600112233','m1','c1');
    INSERT INTO schema_migrations VALUES (1);
    """)
    c.commit()
    c.close()


def _apns(path):
    c = sqlite3.connect(path)
    c.executescript("CREATE TABLE apns_devices (token TEXT PRIMARY KEY, user_id TEXT NOT NULL);"
                    "INSERT INTO apns_devices VALUES ('t1','bob'),('t2','carol');")
    c.commit()
    c.close()


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ERI_RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setenv("ATTACH_FILES_DIR", str(tmp_path / "attachment-files"))
    _history(str(tmp_path / "history.sqlite"))
    _apns(str(tmp_path / "apns.sqlite"))
    (tmp_path / "attachment-files" / "aa").mkdir(parents=True)
    (tmp_path / "attachment-files" / "aa" / "aa11bb22cc33dd44ee55ff6600112233").write_bytes(b"bytes")
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "call1.m4a").write_bytes(b"audio")
    # the REAL call stores (calls.sqlite + the separate raw transcript file), not an invented schema
    monkeypatch.setenv("CALLS_STORE", str(tmp_path / "calls.sqlite"))
    monkeypatch.setenv("CALLS_RAW_STORE", str(raw / "calls-raw.sqlite"))
    calls._MIGRATED.clear()
    for cid, user, audio in (("k1", "bob", str(raw / "call1.m4a")), ("k2", "carol", None)):
        calls._exec("INSERT INTO calls(id,user_id,principal,filename,status,audio_path,note_text,created) "
                    "VALUES (?,?,?,?,?,?,?,?)", (cid, user, "{}", cid + ".m4a", "done", audio, "note of " + user, 1.0))
        calls.set_transcript(cid, "words of " + user)
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": "bob", "endpoint": "https://x.example/1"}, {"user_id": "carol", "endpoint": "https://x.example/2"}]}))
    (tmp_path / "notify_prefs.json").write_text(json.dumps({"users": {"bob": {"a": 1}, "carol": {"a": 2}}}))
    return tmp_path


def _count(path, sql):
    c = sqlite3.connect(path)
    try:
        return c.execute(sql).fetchone()[0]
    finally:
        c.close()


def test_dry_run_counts_and_changes_nothing(data):
    out = erase.erase(["bob"], dry_run=True)
    assert out["dry_run"] is True and out["removed"] > 0
    assert out["stores"]["history.sqlite"]["conversations"] == 1
    assert out["stores"]["apns.sqlite"]["apns_devices"] == 1
    assert _count(str(data / "history.sqlite"), "SELECT count(*) FROM conversations") == 2
    assert (data / "raw" / "call1.m4a").exists()
    assert "bob" in (data / "push.json").read_text()


def test_live_erase_removes_rows_children_files_and_json_entries(data):
    out = erase.erase(["bob"], dry_run=False)
    h = str(data / "history.sqlite")
    assert _count(h, "SELECT count(*) FROM conversations WHERE owner='bob'") == 0
    assert _count(h, "SELECT count(*) FROM messages") == 1                  # the child went through ON DELETE CASCADE
    assert _count(h, "SELECT count(*) FROM attachments") == 0
    assert _count(h, "SELECT count(*) FROM schema_migrations") == 1         # bookkeeping untouched
    assert _count(str(data / "apns.sqlite"), "SELECT count(*) FROM apns_devices") == 1
    assert not (data / "attachment-files" / "aa" / "aa11bb22cc33dd44ee55ff6600112233").exists()
    assert not (data / "raw" / "call1.m4a").exists()
    raw = str(data / "raw" / "calls-raw.sqlite")
    assert _count(raw, "SELECT count(*) FROM call_transcripts WHERE call_id='k1'") == 0     # the transcript went too
    assert _count(raw, "SELECT count(*) FROM call_transcripts WHERE call_id='k2'") == 1     # someone else's: kept
    assert _count(str(data / "calls.sqlite"), "SELECT count(*) FROM calls WHERE user_id='bob'") == 0   # note_text with it
    assert _count(str(data / "calls.sqlite"), "SELECT count(*) FROM calls WHERE user_id='carol'") == 1
    assert b"words of bob" not in open(raw, "rb").read() and b"note of bob" not in (data / "calls.sqlite").read_bytes()
    push = json.loads((data / "push.json").read_text())
    assert [r["user_id"] for r in push["registrations"]] == ["carol"]
    assert list(json.loads((data / "notify_prefs.json").read_text())["users"]) == ["carol"]
    assert b"xyzzy" not in (data / "history.sqlite").read_bytes()           # secure_delete: the words are not left in free pages
    assert erase.erase(["bob"], dry_run=False)["removed"] == 0              # idempotent


def test_hostile_scopes_are_ignored(data):
    out = erase.erase(["", "../x", "A B", "*"], dry_run=False)
    assert out["removed"] == 0 and _count(str(data / "history.sqlite"), "SELECT count(*) FROM conversations") == 2


def test_route_needs_the_internal_token(client, data, monkeypatch):
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    body = {"user_ids": ["bob"], "dry_run": True}
    assert client.post("/v1/internal/erase", json=body).status_code in (401, 503)
    assert client.post("/v1/internal/erase", json=body, headers={"Authorization": "Bearer wrong"}).status_code == 401
    r = client.post("/v1/internal/erase", json=body, headers={"Authorization": "Bearer int-tok"})
    assert r.status_code == 200 and r.json()["removed"] > 0


def test_export_reads_what_erase_would_remove_and_withholds_secrets(data):
    c = sqlite3.connect(str(data / "apns.sqlite"))
    c.execute("ALTER TABLE apns_devices ADD COLUMN note TEXT")
    c.commit()
    c.close()
    out = erase.export(["bob"])
    hist = out["history.sqlite"]
    assert [r["id"] for r in hist["conversations"]] == ["c1"]
    assert [r["id"] for r in hist["messages"]] == ["m1"]                     # the child, through its foreign key
    assert [r["id"] for r in hist["attachments"]] == ["aa11bb22cc33dd44ee55ff6600112233"]
    assert out["apns.sqlite"]["apns_devices"][0]["token"] == "<withheld>"   # a column that names a secret
    assert out["json:push.json"]["entries"][0]["user_id"] == "bob"
    assert "carol" not in json.dumps(out)
    assert _count(str(data / "history.sqlite"), "SELECT count(*) FROM conversations") == 2   # reading changed nothing


def test_export_route_needs_the_internal_token(client, data, monkeypatch):
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    assert client.post("/v1/internal/export", json={"user_ids": ["bob"]}).status_code in (401, 503)
    r = client.post("/v1/internal/export", json={"user_ids": ["bob"]}, headers={"Authorization": "Bearer int-tok"})
    assert r.status_code == 200 and "history.sqlite" in r.json()["stores"]


def test_without_the_fts_rebuild_the_words_would_survive(data, monkeypatch):
    """Control for the assertion above: the index really keeps the tokens until it is rebuilt."""
    monkeypatch.setattr(erase, "_rebuild_fts", lambda c: None)
    erase.erase(["bob"], dry_run=False)
    assert b"xyzzy" in (data / "history.sqlite").read_bytes()


def _voice_store(path):
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE voice_profile (user_id TEXT PRIMARY KEY, enc TEXT NOT NULL, model_id TEXT NOT NULL, centroids INTEGER NOT NULL, updated_at INTEGER NOT NULL);
    CREATE TABLE wake_enrolment (user_id TEXT PRIMARY KEY, enc TEXT NOT NULL, samples INTEGER NOT NULL, updated_at INTEGER NOT NULL);
    CREATE TABLE voice_meta (user_id TEXT PRIMARY KEY, version INTEGER NOT NULL, updated_at INTEGER NOT NULL);
    INSERT INTO voice_profile VALUES ('bob','x','m1',3,1),('carol','y','m1',3,1);
    INSERT INTO wake_enrolment VALUES ('bob','x',5,1);
    INSERT INTO voice_meta VALUES ('bob',4,1),('carol',2,1);
    """)
    c.commit()
    c.close()


def test_erase_keeps_the_voice_counter_moving_forward(data):
    """Another device polls the counter: back to 0 would look like «never written», forward means «deleted»."""
    v = str(data / "voice-profile.sqlite")
    _voice_store(v)
    erase.erase(["bob"], dry_run=False)
    assert _count(v, "SELECT count(*) FROM voice_profile WHERE user_id='bob'") == 0
    assert _count(v, "SELECT count(*) FROM wake_enrolment WHERE user_id='bob'") == 0
    assert _count(v, "SELECT version FROM voice_meta WHERE user_id='bob'") == 5
    assert _count(v, "SELECT version FROM voice_meta WHERE user_id='carol'") == 2       # someone else's: untouched
    assert _count(v, "SELECT count(*) FROM voice_profile WHERE user_id='carol'") == 1
    erase.erase(["bob"], dry_run=False)                                                  # idempotent: no second bump
    assert _count(v, "SELECT version FROM voice_meta WHERE user_id='bob'") == 5


def test_dry_run_does_not_report_the_counter_row(data):
    v = str(data / "voice-profile.sqlite")
    _voice_store(v)
    out = erase.erase(["bob"], dry_run=True)
    assert "voice_meta" not in out["stores"].get("voice-profile.sqlite", {})
    assert _count(v, "SELECT version FROM voice_meta WHERE user_id='bob'") == 4


def test_dry_run_counts_the_call_transcripts_and_notes(data):
    out = erase.erase(["bob"], dry_run=True)
    assert out["stores"]["calls-raw.sqlite"]["call_transcripts"] == 1
    assert out["stores"]["calls.sqlite"]["calls"] == 1
    assert _count(str(data / "raw" / "calls-raw.sqlite"), "SELECT count(*) FROM call_transcripts") == 2


def test_erase_reaches_a_transcript_written_before_the_owner_link_existed(data):
    """A raw file from an older release has no owner on its rows: the erasure fills it from the call row first."""
    raw = str(data / "raw" / "calls-raw.sqlite")
    c = sqlite3.connect(raw)
    c.execute("UPDATE call_transcripts SET user_id=NULL")
    c.commit()
    c.close()
    erase.erase(["bob"], dry_run=False)
    assert _count(raw, "SELECT count(*) FROM call_transcripts WHERE call_id='k1'") == 0
    assert _count(raw, "SELECT count(*) FROM call_transcripts WHERE call_id='k2'") == 1


def test_export_includes_the_call_transcript_of_the_person_only(data):
    out = erase.export(["bob"])
    rows = out["calls-raw.sqlite"]["call_transcripts"]
    assert [r["call_id"] for r in rows] == ["k1"]
    assert "words of carol" not in json.dumps(out)
