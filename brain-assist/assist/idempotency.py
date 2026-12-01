# SPDX-License-Identifier: AGPL-3.0-only
"""Idempotency keys for effectful tools and phone actions (SPEC §218).

Problem: a turn re-sent after a restart (or retried) starts from scratch;
`TurnState.executed` is lost, so a tool that writes OUTSIDE ERI (mail, SMS,
calendar...) could run twice. This module is the one place that stops that.

Contract, in one paragraph. Every effectful call gets a deterministic key
(`derive`), a row in a small SQLite table (`IDEMPOTENCY_STORE`, default
`/data/idempotency.sqlite`) is CLAIMED before the effect and settled after:

    first call              -> claim, run, settle `done` | `failed` | `unknown`
    repeat, `done`          -> NOT run again, the model is told it was already done
    repeat, `running`       -> waits a few seconds, then «in progress»
    repeat, `failed`        -> runs again (a failed call may be retried)
    repeat, `unknown`       -> NOT run again: it may or may not have happened

`unknown` is the crash-safety rule: a claimed row whose process died (another
`boot_id`) or whose call timed out / died with a non-4xx error is `unknown`.
We prefer «never twice» to «at least once»: the model and the person are told
plainly that it may have gone through, and a NEW message of the person (a new
turn id, hence a new key) is the explicit way to try again.

Key material. The model's tool-call id is NOT used: after a restart the turn
is generated again and the ids are new. The key is
`HMAC(secret, person | space | scope | tool | canonical args)`
where `scope` is the client's turn id (stable across a re-send) or, for
channels without one (REST, WhatsApp...), a hash of the user text plus a time
bucket. A tool may name the arguments that identify the effect
(`ServerTool.idem_fields`: «to + subject», not the body the model rewords) and
the calls that are not effects (`ServerTool.idem_when`, e.g. «no confirm_id»).

Privacy. The row holds the key hash, the tool name, status, timestamps, the
boot id and an error CODE. Never an argument, a result or a name. The replay
text is fixed-form. `inverse` is reserved for a future undo log, unused.

Not covered, on purpose: a model that rewords the identifying arguments of a
re-sent call is a different call; the key of a deliberate duplicate inside one
turn is the same (the second identical call is answered «already done»).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

log = logging.getLogger("brain-assist.idempotency")

# Declarations (`ServerTool.idempotency`). A new tool MUST pick one.
KEY = "key"          # effect outside ERI, repeat is harmful: guarded by a key
NATURAL = "natural"  # read-only, or repeating gives the same state
NONE = "none"        # deliberately not guarded here: another mechanism owns it
DECLARATIONS = (KEY, NATURAL, NONE)

# Statuses of a row.
RUNNING, DONE, FAILED, UNKNOWN = "running", "done", "failed", "unknown"

BOOT_ID = uuid.uuid4().hex          # one per process: a `running` row of another boot is `unknown`
SWEEP_EVERY_S = 600.0
_last_sweep = 0.0


def _num(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.getenv(name, str(default))))
    except ValueError:
        return default


def ttl_s() -> float:
    """Retention of a key, in hours (`IDEMPOTENCY_TTL_H`, default 24)."""
    return _num("IDEMPOTENCY_TTL_H", 24.0) * 3600.0


def bucket_s() -> float:
    """Time bucket of the fallback scope (`IDEMPOTENCY_BUCKET_S`, default 120)."""
    return max(1.0, _num("IDEMPOTENCY_BUCKET_S", 120.0))


def wait_s() -> float:
    """How long a repeat waits for the first call still running (default 5 s)."""
    return _num("IDEMPOTENCY_WAIT_S", 5.0)


def enabled() -> bool:
    return os.getenv("IDEMPOTENCY", "1").strip().lower() not in ("0", "off", "false", "no")


# ── store ───────────────────────────────────────────────────────────────────

MIGRATIONS = [
    (1, """
CREATE TABLE idem_keys (
  key_hash TEXT PRIMARY KEY,
  tool TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('running','done','failed','unknown')),
  boot_id TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 1,
  created REAL NOT NULL,
  finished REAL,
  expires REAL NOT NULL,
  err_code TEXT,
  inverse TEXT          -- reserved for a future undo log (the inverse action), unused
);
CREATE INDEX ix_idem_expires ON idem_keys(expires);
CREATE TABLE idem_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""),
]


def _store() -> str:
    return os.getenv("IDEMPOTENCY_STORE", "/data/idempotency.sqlite")


def _db() -> sqlite3.Connection:
    path = _store()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5, isolation_level=None)   # explicit transactions
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    ver = c.execute("PRAGMA user_version").fetchone()[0]
    for v, sql in MIGRATIONS:
        if v > ver:
            try:
                c.execute("BEGIN IMMEDIATE")
                ver_now = c.execute("PRAGMA user_version").fetchone()[0]
                if v > ver_now:             # another worker may have migrated meanwhile
                    for stmt in [s for s in sql.split(";") if s.strip()]:
                        c.execute(stmt)
                    c.execute(f"PRAGMA user_version = {int(v)}")
                c.execute("COMMIT")
            except sqlite3.Error:
                c.execute("ROLLBACK")
                raise
    return c


def _secret() -> bytes:
    """Random per-install secret for the HMAC: a key hash cannot be matched
    against guessed arguments. Created on first use, kept in the store."""
    c = _db()
    try:
        r = c.execute("SELECT v FROM idem_meta WHERE k='secret'").fetchone()
        if r is None:
            c.execute("INSERT OR IGNORE INTO idem_meta(k, v) VALUES('secret', ?)", (secrets.token_hex(32),))
            r = c.execute("SELECT v FROM idem_meta WHERE k='secret'").fetchone()
        return bytes.fromhex(r["v"])
    finally:
        c.close()


_SECRET: Dict[str, bytes] = {}


def _hmac_key() -> bytes:
    path = _store()
    if path not in _SECRET:
        _SECRET[path] = _secret()
    return _SECRET[path]


# ── key derivation ──────────────────────────────────────────────────────────

_WS = re.compile(r"\s+")


def _norm(v: Any) -> Any:
    if isinstance(v, str):
        return _WS.sub(" ", v).strip().casefold()
    if isinstance(v, dict):
        return {str(k): _norm(x) for k, x in sorted(v.items(), key=lambda kv: str(kv[0]))}
    if isinstance(v, (list, tuple)):
        return [_norm(x) for x in v]
    return v


def canonical(args: Dict[str, Any], fields: Iterable[str] = ()) -> str:
    """Normalised JSON of the identifying arguments: sorted keys, strings
    trimmed / whitespace-collapsed / case-folded; empty values dropped, so an
    absent optional argument and an empty one are the same call."""
    names = tuple(fields)
    sel = {k: v for k, v in (args or {}).items() if (not names or k in names)}
    sel = {k: v for k, v in sel.items() if v not in (None, "", [], {})}
    return json.dumps(_norm(sel), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def scope_of(turn_id: str, user_text: str = "", now: Optional[float] = None, extra: str = "",
             shift: int = 0) -> str:
    """The scope a re-sent turn shares with its first run: the id the caller gave
    (a client's turn id plus a hash of its text, or a job/consult scope); without
    one (REST, WhatsApp...) a hash of the text, `extra` (the chat and sender) and a
    time bucket. `shift` = -1 is the previous bucket."""
    if turn_id:
        return "t:" + turn_id
    b = int((now if now is not None else time.time()) // bucket_s()) + shift
    h = hashlib.sha256(f"{_norm(user_text or '')}\x1f{extra}".encode()).hexdigest()[:16]
    return f"b:{h}:{b}"


def text_hash(text: str) -> str:
    return hashlib.sha256(str(_norm(text or "")).encode()).hexdigest()[:10]


def derive(person: str, scope: str, tool: str, args: Dict[str, Any], fields: Iterable[str] = (),
           space: str = "", conversation: str = "") -> str:
    material = "\x1f".join([person or "", space or "", conversation or "", scope, tool,
                            canonical(args, fields)])
    return hmac.new(_hmac_key(), material.encode(), hashlib.sha256).hexdigest()


# ── claim / settle ──────────────────────────────────────────────────────────

@dataclass
class Claim:
    action: str                 # "run" | "replay" | "in_progress" | "unknown"
    status: str = ""
    finished: Optional[float] = None
    attempts: int = 1


def _sweep(c: sqlite3.Connection, now: float) -> None:
    global _last_sweep
    if now - _last_sweep < SWEEP_EVERY_S:
        return
    _last_sweep = now
    c.execute("DELETE FROM idem_keys WHERE expires < ?", (now,))


def claim(key: str, tool: str, lease_s: float = 120.0, now: Optional[float] = None,
          alt: str = "") -> Claim:
    """Atomically claim `key` or say what the first call left behind. `alt` is the
    same call in the previous time bucket: if THAT one happened (or may have), so did this."""
    now = now if now is not None else time.time()
    c = _db()
    try:
        c.execute("BEGIN IMMEDIATE")
        _sweep(c, now)
        row = c.execute("SELECT * FROM idem_keys WHERE key_hash=?", (key,)).fetchone()
        if row is None and alt:
            row = c.execute("SELECT * FROM idem_keys WHERE key_hash=? AND status IN (?,?,?) AND expires>=?",
                            (alt, DONE, UNKNOWN, RUNNING, now)).fetchone()
            key = alt if row is not None else key
        if row is not None and row["expires"] < now:
            c.execute("DELETE FROM idem_keys WHERE key_hash=?", (key,))
            row = None
        if row is None:
            c.execute("INSERT INTO idem_keys(key_hash, tool, status, boot_id, attempts, created, expires)"
                      " VALUES(?,?,?,?,1,?,?)", (key, tool, RUNNING, BOOT_ID, now, now + ttl_s()))
            c.execute("COMMIT")
            return Claim("run")
        st = row["status"]
        if st == FAILED:
            c.execute("UPDATE idem_keys SET status=?, boot_id=?, attempts=attempts+1, created=?, "
                      "finished=NULL, err_code=NULL, expires=? WHERE key_hash=?",
                      (RUNNING, BOOT_ID, now, now + ttl_s(), key))
            c.execute("COMMIT")
            return Claim("run", attempts=row["attempts"] + 1)
        if st == RUNNING and (row["boot_id"] != BOOT_ID or now - row["created"] > lease_s):
            # the process that claimed it died (or the call leaked): the effect may have happened
            c.execute("UPDATE idem_keys SET status=?, finished=? WHERE key_hash=?", (UNKNOWN, now, key))
            st = UNKNOWN
        c.execute("COMMIT")
        if st == DONE:
            return Claim("replay", DONE, row["finished"], row["attempts"])
        if st == UNKNOWN:
            return Claim("unknown", UNKNOWN, row["finished"], row["attempts"])
        return Claim("in_progress", RUNNING, None, row["attempts"])
    except sqlite3.Error:
        try:
            c.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        c.close()


async def acquire(key: str, tool: str, lease_s: float = 120.0, alt: str = "") -> Claim:
    """`claim`, waiting up to `IDEMPOTENCY_WAIT_S` for a first call that is
    still running in this process."""
    deadline = time.monotonic() + wait_s()
    while True:
        res = claim(key, tool, lease_s, alt=alt)
        if res.action != "in_progress" or time.monotonic() >= deadline:
            return res
        await asyncio.sleep(0.25)


def settle(key: str, status: str, err_code: str = "", now: Optional[float] = None) -> None:
    """Close a claim: `done`, `unknown`, or `failed` (the call may be retried)."""
    if status not in (DONE, FAILED, UNKNOWN):
        raise ValueError(status)
    now = now if now is not None else time.time()
    c = _db()
    try:
        c.execute("UPDATE idem_keys SET status=?, finished=?, err_code=?, expires=? "
                  "WHERE key_hash=? AND status IN (?,?)",
                  (status, now, (err_code or "")[:40] or None, now + ttl_s(), key, RUNNING, UNKNOWN))
    finally:
        c.close()


def release(key: str) -> None:
    """Forget a claim that was not an effect (a draft, a phone wait)."""
    c = _db()
    try:
        c.execute("DELETE FROM idem_keys WHERE key_hash=? AND status=?", (key, RUNNING))
    finally:
        c.close()


def purge(now: Optional[float] = None) -> int:
    c = _db()
    try:
        return c.execute("DELETE FROM idem_keys WHERE expires < ?",
                         (now if now is not None else time.time(),)).rowcount
    finally:
        c.close()


def row(key: str) -> Optional[Dict[str, Any]]:
    c = _db()
    try:
        r = c.execute("SELECT * FROM idem_keys WHERE key_hash=?", (key,)).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


_REFUSED_PREFIX = ("NOT ", "Not ", "Nothing ", "Unknown ", "Invalid ", "Missing ", "Too many ", "No such ",
                   "No project", "Several projects", "Both the ", "A description ", "Action not allowed",
                   "The approval could not", "Background jobs are turned off")
_REFUSED_SHORT = ("nothing was started", "nothing was done", "not started", "not created", "not sent",
                  "not written", "cannot start", "cannot work", "not linked", "is required", "are required")
_SHORT = 220      # a refusal is a sentence; a success text may carry long instructions for the model


def refused(out: str) -> bool:
    """A plain-text refusal («NOT created: ...», «Missing text», «Nothing was started»): the
    handler returned normally but did nothing. The default `idem_ok` for a `key` tool is
    `not refused(out)`: such a call is released for a retry instead of remembered as done.
    A wrong guess goes either way: a missed refusal gives a false «already ran»; a success text
    that looks like a refusal would allow ONE retry of the effect. So the phrases only count in a
    SHORT result, and `tests/test_idempotency_dispatch.py` pins the real success text of every
    `key` tool that has one (a reworded handler fails there)."""
    t = (out or "").strip()
    if t.startswith(_REFUSED_PREFIX):
        return True
    return len(t) <= _SHORT and any(m in t.lower() for m in _REFUSED_SHORT)


# ── texts the model reads (fixed form: nothing of the first call is stored) ──

def _ago(finished: Optional[float]) -> str:
    if not finished:
        return "earlier"
    m = max(0, round((time.time() - finished) / 60))
    return "just now" if m < 1 else f"{m} min ago"


def text_for(claim_: Claim, tool: str, device: bool = False) -> str:
    where = "on the phone " if device else ""
    if claim_.action == "replay":
        return (f"{tool}: this same call already ran {where}({_ago(claim_.finished)}) in answer to this same "
                "request and finished without error; it was NOT repeated. Do not call it again; tell the "
                "person it was already handled.")
    if claim_.action == "unknown":
        return (f"{tool}: the same call was started earlier for this request but the outcome is unknown "
                f"(the server restarted or the call timed out), so it was NOT repeated to avoid doing it "
                f"twice. It may or may not have gone through. Say so plainly, suggest checking, and only "
                "if the person asks again in a new message will it be tried again.")
    return (f"{tool}: the same call is already running for this request; wait for it, "
            "do not call it again.")


# ── declaration helpers ─────────────────────────────────────────────────────

def unconfirmed(args: Dict[str, Any]) -> bool:
    """`idem_when` of the two-step tools: only the call that is not the
    `confirm_id` follow-up can be a direct effect (the draft is single-use)."""
    return not (args or {}).get("confirm_id")


@dataclass
class Plan:
    """What the dispatcher decided for one call: `key` is empty = not guarded.
    `alt` is the same call's key in the previous time bucket (bucket scopes only)."""
    key: str = ""
    lease_s: float = 120.0
    alt: str = ""


def plan_for(ctx: Any, tool: Any, name: str, args: Dict[str, Any]) -> Plan:
    """Key of this call if the tool is guarded, else an empty plan. An
    undeclared tool is guarded (the safe default); `natural` / `none` are not."""
    if not enabled():
        return Plan()
    decl = getattr(tool, "idempotency", "") or KEY
    if decl in (NATURAL, NONE):
        return Plan()
    when: Optional[Callable[[Dict[str, Any]], bool]] = getattr(tool, "idem_when", None)
    if when is not None and not when(args):
        return Plan()
    fields = getattr(tool, "idem_fields", ()) or ()
    return Plan(key_for(ctx, name, args, fields), (getattr(tool, "timeout_s", None) or 60.0) + 30.0,
                key_for(ctx, name, args, fields, shift=-1) if not getattr(ctx, "idem_scope", "") else "")


def channel_key(ctx: Any) -> str:
    """Who the text came from, for a bucket scope: two chats under one principal that
    say «ciao» in the same two minutes are two messages, not one."""
    ch = getattr(ctx, "channel", None) or {}
    return "|".join(str(ch.get(k) or "") for k in ("channel", "chat", "sender", "room", "room_id", "message_id"))


def key_for(ctx: Any, name: str, args: Dict[str, Any], fields: Iterable[str] = (), shift: int = 0) -> str:
    """The conversation is NOT in the key: a REST or first-message re-send lands in a
    NEW conversation (it has no id yet), and that is exactly the case to catch. The
    caller's scope (`ctx.idem_scope`) is unique per message; without one the scope is
    a bucketed hash of the text and the channel's chat and sender."""
    p = ctx.principal
    sp = getattr(p, "space", None)
    scope = scope_of(getattr(ctx, "idem_scope", ""), getattr(ctx, "user_text", ""),
                     extra=channel_key(ctx), shift=shift)
    return derive(p.user_id, scope, name, args, fields, space=getattr(sp, "id", "") or "")


# ── the phone's own actions (SPEC §218.5) ───────────────────────────────────
# Device tools are announced by the phone, so their class lives here. An
# unknown phone tool is guarded unless it is declared low risk by the phone.
DEVICE_LEASE_S = 900.0     # a phone that never answers: after this the claim is `unknown`
_RECIPIENT = ("to", "contact", "number", "name", "via")
DEVICE: Dict[str, Tuple[str, Tuple[str, ...], Optional[Callable[[Dict[str, Any]], bool]]]] = {
    # effects outside ERI that repeat: guarded, identified by who/what (not by the wording)
    "call": (KEY, _RECIPIENT, None),
    "send_sms": (KEY, _RECIPIENT, None),
    "reply_notification": (KEY, ("id", "key", "app", "notification_id", "to"), None),
    "calendar_create": (KEY, ("title", "start"), None),
    "set_alarm": (KEY, ("time", "at", "hour", "minute", "label"), None),
    "set_timer": (KEY, ("seconds", "duration", "label"), None),
    "tasker_run": (KEY, ("task", "name"), None),
    "media_control": (KEY, (), lambda a: str(a.get("action") or "") in ("toggle", "next", "previous")),
    # read-only, or the state they set is the same when set again
    "read_notifications": (NATURAL, (), None), "calendar_events": (NATURAL, (), None),
    "contacts_search": (NATURAL, (), None), "clipboard_read": (NATURAL, (), None),
    "current_location": (NATURAL, (), None), "take_photo": (NATURAL, (), None),
    "share_screen": (NATURAL, (), None), "open_app": (NATURAL, (), None),
    "navigate": (NATURAL, (), None), "set_volume": (NATURAL, (), None),
    "flashlight": (NATURAL, (), None), "dnd": (NATURAL, (), None),
}


def device_plan(ctx: Any, name: str, args: Dict[str, Any], risk: str = "low") -> Plan:
    if not enabled():
        return Plan()
    decl, fields, when = DEVICE.get(name, (NATURAL if risk == "low" else KEY, (), None))
    if decl != KEY or (when is not None and not when(args)):
        return Plan()
    return Plan(key_for(ctx, "device:" + name, args, fields), DEVICE_LEASE_S,
                key_for(ctx, "device:" + name, args, fields, shift=-1)
                if not getattr(ctx, "idem_scope", "") else "")
