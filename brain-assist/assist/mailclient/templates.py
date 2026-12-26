# SPDX-License-Identifier: MPL-2.0
"""Reply templates of ERI Mail (M9 slice 5): a short list of named texts per person, with a small CLOSED set of variables the
server fills in. No model is involved and nothing is sent: a filled text is what the composer will place in a draft for the person
to read and edit. Their own SQLite file (no DDL on a mailbox store), sealed by the file's own permissions like the card store.

Variables (anything else is left as written, never evaluated): `{{date}}` today in the person's zone, `{{name}}` the recipient's
name as the caller gives it, `{{me}}` the person's own display name as the caller gives it. The text is never run as a template
language: it is a plain substitution of these three tokens.
"""
from __future__ import annotations

import os
import re
import secrets
import sqlite3
import time
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from brain_core import sqlite_migrate as _sqlite_migrate

MAX_TEMPLATES = 50
MAX_NAME = 80
MAX_BODY = 8000
MAX_SUBJECT = 200
VARIABLES = ("date", "name", "me")
_VAR = re.compile(r"\{\{\s*(date|name|me)\s*\}\}")

MIGRATIONS = [
    _sqlite_migrate.Migration(1, "base", sql="""
CREATE TABLE IF NOT EXISTS mail_templates (
  id TEXT PRIMARY KEY,
  person TEXT NOT NULL,
  name TEXT NOT NULL,
  subject TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL,
  created REAL NOT NULL,
  updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_mail_templates_person ON mail_templates(person)
"""),
]
EXPECT = {"mail_templates": ("id", "person", "name", "subject", "body", "created", "updated")}


class TemplateError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


def enabled() -> bool:
    return (os.getenv("MAIL_TEMPLATES_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def _store() -> str:
    return os.getenv("MAIL_TEMPLATES_STORE", "/data/mail_templates.sqlite")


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
    return {"id": r["id"], "name": r["name"], "subject": r["subject"], "body": r["body"], "updated": int(r["updated"])}


def _clean(name: Any, subject: Any, body: Any) -> tuple:
    name = " ".join(str(name or "").split())
    subject = " ".join(str(subject or "").split())
    body = str(body or "").replace("\x00", "").replace("\r\n", "\n").strip()
    if not name or len(name) > MAX_NAME:
        raise TemplateError(422, "mail.template_name", f"a name of 1 to {MAX_NAME} characters")
    if len(subject) > MAX_SUBJECT:
        raise TemplateError(422, "mail.template_subject", f"a subject of at most {MAX_SUBJECT} characters")
    if not body or len(body) > MAX_BODY:
        raise TemplateError(422, "mail.template_body", f"a text of 1 to {MAX_BODY} characters")
    return name, subject, body


def list_all(person: str) -> List[Dict[str, Any]]:
    c = _db()
    try:
        return [_view(r) for r in c.execute("SELECT * FROM mail_templates WHERE person=? ORDER BY lower(name)", (person,))]
    finally:
        c.close()


def create(person: str, name: Any, subject: Any, body: Any) -> Dict[str, Any]:
    name, subject, body = _clean(name, subject, body)
    c = _db()
    try:
        if c.execute("SELECT COUNT(*) FROM mail_templates WHERE person=?", (person,)).fetchone()[0] >= MAX_TEMPLATES:
            raise TemplateError(409, "mail.template_limit", f"at most {MAX_TEMPLATES} templates")
        now, tid = time.time(), "tp_" + secrets.token_hex(8)
        c.execute("INSERT INTO mail_templates(id, person, name, subject, body, created, updated) VALUES(?,?,?,?,?,?,?)", (tid, person, name, subject, body, now, now))
        return _view(c.execute("SELECT * FROM mail_templates WHERE id=?", (tid,)).fetchone())
    finally:
        c.close()


def update(person: str, tid: str, name: Any, subject: Any, body: Any) -> Dict[str, Any]:
    name, subject, body = _clean(name, subject, body)
    c = _db()
    try:
        n = c.execute("UPDATE mail_templates SET name=?, subject=?, body=?, updated=? WHERE id=? AND person=?", (name, subject, body, time.time(), tid, person)).rowcount
        if not n:
            raise TemplateError(404, "mail.template_not_found", "no such template")
        return _view(c.execute("SELECT * FROM mail_templates WHERE id=?", (tid,)).fetchone())
    finally:
        c.close()


def delete(person: str, tid: str) -> None:
    c = _db()
    try:
        if not c.execute("DELETE FROM mail_templates WHERE id=? AND person=?", (tid, person)).rowcount:
            raise TemplateError(404, "mail.template_not_found", "no such template")
    finally:
        c.close()


def get(person: str, tid: str) -> Dict[str, Any]:
    c = _db()
    try:
        r = c.execute("SELECT * FROM mail_templates WHERE id=? AND person=?", (tid, person)).fetchone()
        if r is None:
            raise TemplateError(404, "mail.template_not_found", "no such template")
        return _view(r)
    finally:
        c.close()


def fill(text: str, *, name: str = "", me: str = "", tz: str = "UTC", now: Optional[datetime] = None) -> str:
    """Replace `{{date}}`, `{{name}}`, `{{me}}` and nothing else. A value is a plain string: one line, no markup, no further substitution."""
    try:
        zone = ZoneInfo(tz or "UTC")
    except Exception:  # noqa: BLE001 - an unknown zone name falls back to UTC
        zone = ZoneInfo("UTC")
    today = (now or datetime.now(zone)).astimezone(zone).date().isoformat()
    vals = {"date": today, "name": " ".join(str(name or "").split())[:120], "me": " ".join(str(me or "").split())[:120]}
    return _VAR.sub(lambda m: vals[m.group(1)], text or "")


def variables_in(text: str) -> List[str]:
    return sorted({m.group(1) for m in _VAR.finditer(text or "")})
