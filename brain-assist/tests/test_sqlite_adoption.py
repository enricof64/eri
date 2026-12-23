# SPDX-License-Identifier: MPL-2.0
"""Pre-runner SQLite files (as the old code created them, at every historical level) are adopted by the
versioned runner: data kept, missing columns added, version stamped, a second open a no-op."""
import sqlite3

import pytest

from assist import bgtasks, followups, idempotency, mail_card, secret_card, share_links, timers, undo_log


def _make(path, *stmts):
    c = sqlite3.connect(path)
    for s in stmts:
        c.execute(s)
    c.commit()
    c.close()


def _ver(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("PRAGMA user_version").fetchone()[0]
    finally:
        c.close()


def _cols(path, table):
    c = sqlite3.connect(path)
    try:
        return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
    finally:
        c.close()


SHARE_OLD = ("CREATE TABLE share_links (id TEXT PRIMARY KEY, person TEXT NOT NULL, created REAL NOT NULL, "
             "expires REAL NOT NULL, files_json TEXT NOT NULL, protected INTEGER NOT NULL DEFAULT 0, revoked REAL)")


@pytest.mark.parametrize("with_acct", [False, True])
def test_share_links(tmp_path, monkeypatch, with_acct):
    p = str(tmp_path / "share_links.sqlite")
    ddl = SHARE_OLD if not with_acct else SHARE_OLD[:-1] + ", acct TEXT NOT NULL DEFAULT 'eri')"
    _make(p, ddl, "INSERT INTO share_links(id,person,created,expires,files_json) VALUES ('s1','p',1,2,'[]')")
    monkeypatch.setenv("SHARE_LINKS_STORE", p)
    for _ in range(2):
        c = share_links._conn()
        c.close()
    assert _ver(p) == 2 and "acct" in _cols(p, "share_links")
    r = sqlite3.connect(p).execute("SELECT id, acct FROM share_links").fetchall()
    assert r == [("s1", "eri")]


BG_V1 = ("CREATE TABLE bg_tasks (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, token_name TEXT, principal TEXT NOT NULL, "
         "goal TEXT NOT NULL, origin TEXT, status TEXT NOT NULL, created REAL NOT NULL, started REAL, finished REAL, "
         "result TEXT, error TEXT, attempts INTEGER DEFAULT 0, steps INTEGER DEFAULT 0, delivery TEXT)")


@pytest.mark.parametrize("extra", [[], ["conversation_id", "space_id"], ["conversation_id", "space_id", "requested_by",
                                                                           "meta", "ref", "followup"]])
def test_bgtasks_at_every_historical_level(tmp_path, monkeypatch, extra):
    p = str(tmp_path / "bg.sqlite")
    _make(p, BG_V1, "INSERT INTO bg_tasks(id,user_id,principal,goal,status,created) VALUES ('t','u','{}','g','done',1)",
          *[f"ALTER TABLE bg_tasks ADD COLUMN {c} TEXT" for c in extra])
    monkeypatch.setenv("BG_STORE", str(p))
    assert bgtasks._exec("SELECT id FROM bg_tasks") == [{"id": "t"}]
    assert bgtasks._exec("SELECT heartbeat, steps_done, followup FROM bg_tasks")[0]["heartbeat"] is None
    assert _ver(p) == 3


@pytest.mark.parametrize("with_space", [False, True])
def test_followups(tmp_path, with_space):
    p = str(tmp_path / "followups.sqlite")
    s = followups.SCHEMA
    _make(p, *s, *(["ALTER TABLE followups ADD COLUMN space_id TEXT"] if with_space else []))
    st = followups.FollowUpStore(p)
    followups.FollowUpStore(p)
    assert _ver(p) == 2 and "space_id" in _cols(p, "followups")
    assert st.get("nope") is None


def test_timers_and_undo_log(tmp_path):
    t = str(tmp_path / "timers.sqlite")
    _make(t, *timers.SCHEMA)
    timers.TimerStore(t)
    assert _ver(t) == 1
    u = str(tmp_path / "undo.sqlite")
    _make(u, *[s for s in undo_log._MIGRATIONS[0].sql.split(";") if s.strip()])
    c = sqlite3.connect(u)
    c.execute("INSERT INTO undo_log(ts,expires,person,tool,cls,status) VALUES (1,2,'p','t','c','s')")
    c.commit()
    c.close()
    import os
    os.environ["UNDO_LOG_STORE"] = u
    try:
        undo_log._db().close()
    finally:
        del os.environ["UNDO_LOG_STORE"]
    assert _ver(u) == 1
    assert sqlite3.connect(u).execute("SELECT COUNT(*) FROM undo_log").fetchone()[0] == 1


def test_versioned_cards_keep_their_old_user_version(tmp_path, monkeypatch):
    """mail_card / secret_card / idempotency used their own `user_version` loop: same numbers, nothing to redo."""
    for mod, env, name in [(mail_card, "MAIL_CARD_STORE", "m.sqlite"), (secret_card, "SECRET_CARD_STORE", "s.sqlite"),
                           (idempotency, "IDEMPOTENCY_STORE", "i.sqlite")]:
        p = str(tmp_path / name)
        monkeypatch.setenv(env, p)
        c = mod._open(p) if mod is secret_card else mod._db()
        c.close()
        v = _ver(p)
        assert v == len(mod.MIGRATIONS)
        # simulate a file written by the old loop at that version: reopening applies nothing, loses nothing
        c = mod._open(p) if mod is secret_card else mod._db()
        c.close()
        assert _ver(p) == v


def test_mail_card_v1_file_gets_the_attachment_columns(tmp_path, monkeypatch):
    p = str(tmp_path / "m.sqlite")
    c = sqlite3.connect(p)
    for stmt in [s for s in mail_card.MIGRATIONS[0].sql.split(";") if s.strip()]:
        c.execute(stmt)
    c.execute("PRAGMA user_version = 1")
    c.commit()
    c.close()
    monkeypatch.setenv("MAIL_CARD_STORE", p)
    mail_card._db().close()
    assert _ver(p) == len(mail_card.MIGRATIONS) and {"attach_json", "session_id", "thread_id", "from_addr", "due_utc", "draft_id"} <= _cols(p, "mail_cards")
