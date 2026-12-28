# SPDX-License-Identifier: MPL-2.0
"""Saved searches of ERI Mail (M9 slice 5): a short list of named search texts per person, so the search page can run one in a
tap. A search text can hold an address or a word the person cares about, so it lives in its own SQLite file (mode 0600, like the
card and template stores; no DDL on a mailbox store), never in a URL, a log line or an error text. Nothing here reads mail: the
text is only handed back to the person's own search box and run through the ordinary search route.
"""
from __future__ import annotations

import os
import secrets
import sqlite3
import time
from typing import Any, Dict, List

from brain_core import sqlite_migrate as _sqlite_migrate

MAX_SAVED = 30
MAX_NAME = 80
MAX_TEXT = 500

MIGRATIONS = [
    _sqlite_migrate.Migration(1, "base", sql="""
CREATE TABLE IF NOT EXISTS mail_saved_searches (
  id TEXT PRIMARY KEY,
  person TEXT NOT NULL,
  name TEXT NOT NULL,
  text TEXT NOT NULL,
  created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_mail_saved_searches_person ON mail_saved_searches(person)
"""),
]
EXPECT = {"mail_saved_searches": ("id", "person", "name", "text", "created")}


class SavedSearchError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


def enabled() -> bool:
    return (os.getenv("MAIL_SAVED_SEARCHES_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def _store() -> str:
    return os.getenv("MAIL_SAVED_SEARCHES_STORE", "/data/mail_saved_searches.sqlite")


def _db() -> sqlite3.Connection:
    path = _store()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    _sqlite_migrate.migrate(c, MIGRATIONS, expect=EXPECT)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return c


def _view(r: sqlite3.Row) -> Dict[str, Any]:
    return {"id": r["id"], "name": r["name"], "text": r["text"]}


def _clean(name: Any, text: Any) -> tuple:
    text = " ".join(str(text or "").replace("\x00", "").split())
    name = " ".join(str(name or "").split()) or text[:40]
    if not text or len(text) > MAX_TEXT:
        raise SavedSearchError(422, "mail.saved_search_text", f"a search of 1 to {MAX_TEXT} characters")
    if len(name) > MAX_NAME:
        raise SavedSearchError(422, "mail.saved_search_name", f"a name of at most {MAX_NAME} characters")
    return name, text


def list_all(person: str) -> List[Dict[str, Any]]:
    c = _db()
    try:
        return [_view(r) for r in c.execute("SELECT * FROM mail_saved_searches WHERE person=? ORDER BY created, id", (person,))]
    finally:
        c.close()


def create(person: str, name: Any, text: Any) -> Dict[str, Any]:
    name, text = _clean(name, text)
    c = _db()
    try:
        if c.execute("SELECT COUNT(*) FROM mail_saved_searches WHERE person=?", (person,)).fetchone()[0] >= MAX_SAVED:
            raise SavedSearchError(409, "mail.saved_search_limit", f"at most {MAX_SAVED} saved searches")
        sid = "ss_" + secrets.token_hex(8)
        c.execute("INSERT INTO mail_saved_searches(id, person, name, text, created) VALUES(?,?,?,?,?)", (sid, person, name, text, time.time()))
        return _view(c.execute("SELECT * FROM mail_saved_searches WHERE id=?", (sid,)).fetchone())
    finally:
        c.close()


def delete(person: str, sid: str) -> None:
    c = _db()
    try:
        if not c.execute("DELETE FROM mail_saved_searches WHERE id=? AND person=?", (sid, person)).rowcount:
            raise SavedSearchError(404, "mail.saved_search_not_found", "no such saved search")
    finally:
        c.close()


def update(person: str, sid: str, name: Any, text: Any) -> Dict[str, Any]:
    """Rename a saved search (and, if the person changed it, its text). The id and the order stay; another person's id is just not found."""
    name, text = _clean(name, text)
    c = _db()
    try:
        if not c.execute("UPDATE mail_saved_searches SET name=?, text=? WHERE id=? AND person=?", (name, text, sid, person)).rowcount:
            raise SavedSearchError(404, "mail.saved_search_not_found", "no such saved search")
        return _view(c.execute("SELECT * FROM mail_saved_searches WHERE id=?", (sid,)).fetchone())
    finally:
        c.close()
