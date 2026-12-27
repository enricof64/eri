# SPDX-License-Identifier: MPL-2.0
"""WhatsApp text to a THIRD PERSON from the assistant's own number: store, caps, introduction, audit.

The tool is `send_whatsapp_to_contact` (tools/wa_contact.py). This module holds what must outlive a
process and what is policy:

- `recipients`: which numbers this person's assistant has already written to. Only a salted hash of
  the number is kept (never the number), so the very first message to a number can carry a one-line
  introduction and later ones do not.
- `sends`: one audit row per attempt (who, which contact, last 2 digits of the number, when, result,
  text length). NEVER the text, never the full number.
- caps: new recipients per 24 h (`WHATSAPP_THIRD_PARTY_NEW_PER_DAY`, 20) and messages per 24 h
  (`WHATSAPP_THIRD_PARTY_MSGS_PER_DAY`, 100), per person.
- a pause between two sends (`WHATSAPP_THIRD_PARTY_GAP_S` plus up to `..._JITTER_S` of jitter).
- the kill switch `WHATSAPP_THIRD_PARTY_SEND` (default OFF).

Sender strategies: only `assistant` exists. `owner` (from the person's own number, which needs a
second linked device) is declared in `SENDERS` and answers "not available yet", so the tool schema
does not change when it arrives.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import random
import re
import sqlite3
import time
from typing import Any, Dict, Optional, Tuple

from brain_core import sqlite_migrate as _sqlite_migrate

log = logging.getLogger("brain-assist.wa-outbound")

SENDERS = {"assistant": True, "owner": False}        # name -> implemented
NOT_AVAILABLE = "Sending from {sender}'s own number is not available yet: only the assistant's number can send."
_E164 = re.compile(r"^\+[1-9]\d{7,14}$")
MAX_TEXT = 1000


def enabled() -> bool:
    return os.environ.get("WHATSAPP_THIRD_PARTY_SEND", "").strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, str(default))))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, str(default))))
    except ValueError:
        return default


def limits() -> Dict[str, Any]:
    return {"new_per_day": _int("WHATSAPP_THIRD_PARTY_NEW_PER_DAY", 20),
            "msgs_per_day": _int("WHATSAPP_THIRD_PARTY_MSGS_PER_DAY", 100),
            "gap_s": _float("WHATSAPP_THIRD_PARTY_GAP_S", 4.0),
            "jitter_s": _float("WHATSAPP_THIRD_PARTY_JITTER_S", 3.0)}


def to_e164(raw: Optional[str], default_cc: Optional[str] = None) -> Optional[str]:
    """E.164 or None. Reuses the call stack's normaliser, then checks the shape."""
    from . import calls
    n = calls.normalize_number(raw, default_cc)
    return n if n and _E164.match(n) else None


def mask(e164: str) -> str:
    """`+447700900123` -> `+44 ••• ••• 123`: enough for the owner to recognise it, not to copy it."""
    d = e164[1:]
    return f"+{d[:2]} ••• ••• {d[-3:]}"


# ── store ───────────────────────────────────────────────────────────────────

_MIGRATIONS = [
    _sqlite_migrate.Migration(1, "base", sql="""
CREATE TABLE IF NOT EXISTS wa_recipients (
  user_id TEXT NOT NULL, num_hash TEXT NOT NULL, first_at REAL NOT NULL, PRIMARY KEY (user_id, num_hash));
CREATE TABLE IF NOT EXISTS wa_sends (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, ts REAL NOT NULL, contact_id TEXT,
  tail TEXT, sender TEXT, result TEXT NOT NULL, new_recipient INTEGER NOT NULL DEFAULT 0, text_len INTEGER);
CREATE INDEX IF NOT EXISTS wa_sends_user_ts ON wa_sends (user_id, ts)"""),
]
_EXPECT = {"wa_recipients": ("user_id", "num_hash", "first_at"),
           "wa_sends": ("id", "user_id", "ts", "contact_id", "tail", "sender", "result", "new_recipient", "text_len")}


def store_path() -> str:
    return os.environ.get("WA_OUTBOUND_STORE", "/data/wa-outbound.sqlite")


def _db() -> sqlite3.Connection:
    path = store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    _sqlite_migrate.migrate(c, _MIGRATIONS, expect=_EXPECT)
    return c


def _hash(user_id: str, e164: str) -> str:
    return hashlib.sha256(f"wa-outbound|{user_id}|{e164}".encode()).hexdigest()[:32]


def is_new_recipient(user_id: str, e164: str) -> bool:
    c = _db()
    try:
        return c.execute("SELECT 1 FROM wa_recipients WHERE user_id=? AND num_hash=?",
                         (user_id, _hash(user_id, e164))).fetchone() is None
    finally:
        c.close()


def counts(user_id: str, now: Optional[float] = None) -> Tuple[int, int]:
    """(new recipients, messages) of the last 24 h; only messages that were really sent count."""
    since = (now or time.time()) - 86400
    c = _db()
    try:
        r = c.execute("SELECT COALESCE(SUM(new_recipient),0), COUNT(*) FROM wa_sends "
                      "WHERE user_id=? AND ts>=? AND result='sent'", (user_id, since)).fetchone()
        return int(r[0]), int(r[1])
    finally:
        c.close()


def cap_refusal(user_id: str, will_be_new: bool) -> str:
    lim = limits()
    new, msgs = counts(user_id)
    if msgs >= lim["msgs_per_day"]:
        return f"Daily limit reached ({lim['msgs_per_day']} messages to other people in 24 h): not sent. Try again tomorrow."
    if will_be_new and new >= lim["new_per_day"]:
        return (f"Daily limit reached ({lim['new_per_day']} new people in 24 h): not sent. "
                "Messaging many new numbers is what gets a WhatsApp number banned. Try again tomorrow.")
    return ""


def record(user_id: str, contact_id: str, e164: str, sender: str, result: str, new_recipient: bool, text_len: int) -> None:
    """One audit row per attempt. `result`: sent | failed | not_on_whatsapp | refused. No text, no full number."""
    c = _db()
    try:
        with c:
            c.execute("INSERT INTO wa_sends (user_id, ts, contact_id, tail, sender, result, new_recipient, text_len) "
                      "VALUES (?,?,?,?,?,?,?,?)",
                      (user_id, time.time(), str(contact_id or ""), e164[-2:], sender, result,
                       1 if (new_recipient and result == "sent") else 0, int(text_len)))
            if result == "sent":
                c.execute("INSERT OR IGNORE INTO wa_recipients (user_id, num_hash, first_at) VALUES (?,?,?)",
                          (user_id, _hash(user_id, e164), time.time()))
    finally:
        c.close()
    log.info("wa-third-party send user=%s contact=%s tail=..%s sender=%s result=%s new=%s len=%d",
             user_id, contact_id, e164[-2:], sender, result, new_recipient, text_len)


# ── pause between sends ─────────────────────────────────────────────────────

_gap_lock = asyncio.Lock()
_last_send = 0.0


async def pace() -> None:
    """Hold the (single) send lane for the configured gap since the last send, with jitter. A burst of confirmed
    messages is therefore spread out instead of leaving the number in one second."""
    global _last_send
    lim = limits()
    async with _gap_lock:
        want = _last_send + lim["gap_s"] + random.uniform(0, lim["jitter_s"])
        wait = want - time.monotonic()
        if _last_send and wait > 0:
            await asyncio.sleep(wait)
        _last_send = time.monotonic()


# ── introduction ────────────────────────────────────────────────────────────

def introduction(user_id: str, owner_first_name: str, assistant: str, lang: Optional[str] = None) -> str:
    """The one line put before the FIRST message to a number, in the owner's language (catalogue key `wa_third_intro`)."""
    from .server_texts import t as tx
    first = (owner_first_name or "").strip().split(" ")[0] or "my owner"
    return tx("wa_third_intro", lang, assistant=assistant, owner=first)


def owner_first_name(principal: Any) -> str:
    name = str(getattr(principal, "display_name", "") or "").strip()
    return name.split(" ")[0] if name else ""
