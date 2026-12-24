# SPDX-License-Identifier: MPL-2.0
"""What the AI layer keeps, and how: one small SQLite file, every mail-derived value SEALED (AES-256-GCM) under a key derived from the
mail store's key file. Without that key file nothing mail-derived is kept (results are computed again on demand) and the answer says so.

Two tables: `item` (a cached result: summary, triage verdict, extraction, style profile; with an expiry) and `pref` (the person's AI
settings per mailbox: plain JSON, no mail content). Rows are addressed by person + mailbox, so one person's reads never reach another's.
`forget_mailbox` removes everything of one mailbox; `purge` drops what expired.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, Optional

from .. import crypto

_LOCK = threading.Lock()
_READY: set = set()
_SCHEMA = """
CREATE TABLE IF NOT EXISTS item (
  user TEXT NOT NULL, mailbox TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, ts REAL NOT NULL, expires REAL NOT NULL,
  sealed BLOB NOT NULL, PRIMARY KEY (user, mailbox, kind, key)
);
CREATE INDEX IF NOT EXISTS ix_item_exp ON item(expires);
CREATE TABLE IF NOT EXISTS pref (user TEXT NOT NULL, mailbox TEXT NOT NULL, doc TEXT NOT NULL, PRIMARY KEY (user, mailbox));
"""
DEFAULT_TTL_S = 30 * 86400
PREFS_DEFAULT: Dict[str, Any] = {"enabled": True, "summaries": "auto", "triage": "on", "extraction": "on", "style_learning": False,
                                 "triage_live": False, "reply_cloud": False, "semantic_index": False}
BOOLS = ("enabled", "style_learning", "triage_live", "reply_cloud", "semantic_index")
PREF_CHOICES = {"summaries": ("auto", "manual", "off"), "triage": ("on", "off"), "extraction": ("on", "off")}


def path() -> str:
    return os.getenv("MAIL_AI_DB", "/data/mail_ai.sqlite")


def reset() -> None:
    _READY.clear()


def _db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10)
    if p not in _READY:
        c.executescript(_SCHEMA)
        _READY.add(p)
    return c


def _key() -> Optional[bytes]:
    try:
        m = crypto.load_master()
    except Exception:  # noqa: BLE001 - no key file: nothing mail-derived is kept
        return None
    return hmac.new(m.wrap_key, b"eri-mail-ai/v1", hashlib.sha256).digest()


def available() -> bool:
    return _key() is not None


def put(user: str, mailbox: str, kind: str, key: str, value: Any, ttl_s: int = DEFAULT_TTL_S) -> bool:
    """Seal and keep `value` (JSON-able). False = not kept (no key file): the caller still has the value."""
    k = _key()
    if k is None:
        return False
    now = time.time()
    blob = crypto.seal(k, "ai", f"{user}|{mailbox}|{kind}|{key}", json.dumps(value, ensure_ascii=False, sort_keys=True).encode())
    with _LOCK:
        c = _db()
        try:
            c.execute("INSERT OR REPLACE INTO item VALUES (?,?,?,?,?,?,?)", (user, mailbox, kind, key, now, now + ttl_s, blob))
            c.commit()
        finally:
            c.close()
    return True


def get(user: str, mailbox: str, kind: str, key: str) -> Optional[Any]:
    k = _key()
    if k is None:
        return None
    c = _db()
    try:
        r = c.execute("SELECT sealed, expires FROM item WHERE user=? AND mailbox=? AND kind=? AND key=?", (user, mailbox, kind, key)).fetchone()
    finally:
        c.close()
    if not r or r[1] < time.time():
        return None
    try:
        return json.loads(crypto.open_sealed(k, "ai", f"{user}|{mailbox}|{kind}|{key}", bytes(r[0])).decode())
    except Exception:  # noqa: BLE001 - another key file or a damaged row: a miss, not an error
        return None


def drop(user: str, mailbox: str, kind: str, key: Optional[str] = None) -> int:
    with _LOCK:
        c = _db()
        try:
            cur = c.execute("DELETE FROM item WHERE user=? AND mailbox=? AND kind=?" + (" AND key=?" if key is not None else ""),
                            (user, mailbox, kind) + ((key,) if key is not None else ()))
            c.commit()
            return cur.rowcount
        finally:
            c.close()


def items(user: str, mailbox: str, kind: str, limit: int = 200) -> list:
    """`[(key, ts, value)]`, newest first, of the unexpired rows of one kind (a row another key sealed is skipped)."""
    k = _key()
    if k is None:
        return []
    c = _db()
    try:
        rows = c.execute("SELECT key, ts, sealed FROM item WHERE user=? AND mailbox=? AND kind=? AND expires>=? ORDER BY ts DESC LIMIT ?",
                         (user, mailbox, kind, time.time(), max(1, min(1000, int(limit))))).fetchall()
    finally:
        c.close()
    out = []
    for key, ts, blob in rows:
        try:
            out.append((key, ts, json.loads(crypto.open_sealed(k, "ai", f"{user}|{mailbox}|{kind}|{key}", bytes(blob)).decode())))
        except Exception:  # noqa: BLE001 - another key file or a damaged row: skipped
            continue
    return out


def count(user: str, mailbox: str, kind: str) -> int:
    c = _db()
    try:
        return int(c.execute("SELECT COUNT(*) FROM item WHERE user=? AND mailbox=? AND kind=? AND expires>=?", (user, mailbox, kind, time.time())).fetchone()[0])
    finally:
        c.close()


def forget_mailbox(user: str, mailbox: str) -> int:
    with _LOCK:
        c = _db()
        try:
            n = c.execute("DELETE FROM item WHERE user=? AND mailbox=?", (user, mailbox)).rowcount
            c.execute("DELETE FROM pref WHERE user=? AND mailbox=?", (user, mailbox))
            c.commit()
            return n
        finally:
            c.close()


def purge(now: Optional[float] = None) -> int:
    with _LOCK:
        c = _db()
        try:
            n = c.execute("DELETE FROM item WHERE expires<?", (now or time.time(),)).rowcount
            c.commit()
            return n
        finally:
            c.close()


# ── the person's settings per mailbox ───────────────────────────────────────

def prefs(user: str, mailbox: str) -> Dict[str, Any]:
    c = _db()
    try:
        r = c.execute("SELECT doc FROM pref WHERE user=? AND mailbox=?", (user, mailbox)).fetchone()
    finally:
        c.close()
    try:
        d = json.loads(r[0]) if r else {}
    except ValueError:
        d = {}
    out = dict(PREFS_DEFAULT)
    for k, v in (d if isinstance(d, dict) else {}).items():
        if k in BOOLS and isinstance(v, bool):
            out[k] = v
        elif k in PREF_CHOICES and v in PREF_CHOICES[k]:
            out[k] = v
    return out


def set_prefs(user: str, mailbox: str, changes: Dict[str, Any]) -> Dict[str, Any]:
    cur = prefs(user, mailbox)
    for k, v in changes.items():
        if k in BOOLS and isinstance(v, bool):
            cur[k] = v
        elif k in PREF_CHOICES and v in PREF_CHOICES[k]:
            cur[k] = v
    with _LOCK:
        c = _db()
        try:
            c.execute("INSERT OR REPLACE INTO pref VALUES (?,?,?)", (user, mailbox, json.dumps(cur, sort_keys=True)))
            c.commit()
        finally:
            c.close()
    return cur
