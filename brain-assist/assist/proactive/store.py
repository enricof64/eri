# SPDX-License-Identifier: AGPL-3.0-only
"""The event inbox of proactive ERI (SPEC §164.1): sqlite in
`/data/proactive.sqlite` (`PROACTIVE_STORE`), 30 days of history.

An event is one thing worth (maybe) a look: an alert, a mail thread, a
document, a calendar conflict. `key` identifies it inside its source (the
check's name, the thread's root Message-ID, the document id): a second
occurrence while the first still waits is COALESCED into it (`count` + 1),
and one arriving within the source's cooldown after the first was handled is
counted on the handled one instead of becoming a new event. So a check that
flaps is one event and a thread is one event.

Statuses: `queued` (waits for stage 2, not before `due`) → `done` (stage 2 and
its action ran) | `digest` (low value: the day's digest) | `dropped` (a stage-1
rule; `rule` says which) | `resolved` (an «up» arrived before the triage) |
`failed`. `action` is a frozen proposal the owner may accept on the log page
(`{kind, state: pending|accepted|dismissed|failed, ...}`).
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    source TEXT NOT NULL,
    key TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}',
    severity TEXT NOT NULL DEFAULT 'info',
    status TEXT NOT NULL,
    rule TEXT NOT NULL DEFAULT '',
    count INTEGER NOT NULL DEFAULT 1,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    due REAL NOT NULL,
    outcome TEXT NOT NULL DEFAULT '',
    action TEXT,
    notified INTEGER NOT NULL DEFAULT 0,
    digested REAL,
    verdict TEXT NOT NULL DEFAULT '',
    stage INTEGER NOT NULL DEFAULT 0,
    sender_class TEXT NOT NULL DEFAULT '',
    why TEXT NOT NULL DEFAULT '{}',
    shadow INTEGER NOT NULL DEFAULT 0,
    feedback TEXT NOT NULL DEFAULT '',
    feedback_at REAL
);
CREATE INDEX IF NOT EXISTS ix_pev_user ON events(user_id, created DESC);
CREATE INDEX IF NOT EXISTS ix_pev_key ON events(user_id, source, key, status);
CREATE INDEX IF NOT EXISTS ix_pev_queue ON events(status, due);
CREATE TABLE IF NOT EXISTS llm_calls (
    ts REAL NOT NULL,
    user_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    events INTEGER NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    ms INTEGER NOT NULL DEFAULT 0,
    ok INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_pllm ON llm_calls(user_id, ts);
CREATE TABLE IF NOT EXISTS golden (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    label TEXT NOT NULL,
    features TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cursors (
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (user_id, name)
);
"""
STATUSES = ("queued", "done", "digest", "dropped", "resolved", "failed", "shadow")
# Columns added after the first release: `CREATE TABLE IF NOT EXISTS` does not
# touch an existing production file, so `_db` adds the missing ones once.
_ADDED = (("verdict", "TEXT NOT NULL DEFAULT ''"), ("stage", "INTEGER NOT NULL DEFAULT 0"),
          ("sender_class", "TEXT NOT NULL DEFAULT ''"), ("why", "TEXT NOT NULL DEFAULT '{}'"),
          ("shadow", "INTEGER NOT NULL DEFAULT 0"), ("feedback", "TEXT NOT NULL DEFAULT ''"),
          ("feedback_at", "REAL"))
SEVERITIES = ("info", "warning", "critical")
RETENTION_S = 30 * 86400
_LOCK = threading.Lock()
_READY: set = set()


def path() -> str:
    return os.getenv("PROACTIVE_STORE", "/data/proactive.sqlite")


def _db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10)
    c.row_factory = sqlite3.Row
    if p not in _READY:
        have = {r["name"] for r in c.execute("PRAGMA table_info(events)").fetchall()}
        if have:                                  # an older file: add what is missing first
            for col, ddl in _ADDED:
                if col not in have:
                    c.execute(f"ALTER TABLE events ADD COLUMN {col} {ddl}")
            c.commit()
        c.executescript(_SCHEMA)
        _READY.add(p)
    return c


def _rows(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    with _LOCK:
        c = _db()
        try:
            return [dict(r) for r in c.execute(sql, args).fetchall()]
        finally:
            c.close()


def _write(sql: str, args: tuple = ()) -> int:
    with _LOCK:
        c = _db()
        try:
            n = c.execute(sql, args).rowcount
            c.commit()
            return n
        finally:
            c.close()


def reset() -> None:
    """Tests only."""
    with _LOCK:
        c = _db()
        try:
            c.executescript("DELETE FROM events; DELETE FROM llm_calls; DELETE FROM cursors; DELETE FROM golden;")
            c.commit()
        finally:
            c.close()


def decode(r: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(r)
    for k, empty in (("data", {}), ("action", None), ("why", {})):
        try:
            out[k] = json.loads(r.get(k) or "null") or empty
        except ValueError:
            out[k] = empty
    return out


def get(eid: str) -> Optional[Dict[str, Any]]:
    rows = _rows("SELECT * FROM events WHERE id=?", (eid,))
    return decode(rows[0]) if rows else None


def ingest(user_id: str, source: str, key: str, title: str, body: str, *, status: str,
           rule: str = "", severity: str = "info", data: Optional[Dict[str, Any]] = None,
           due: Optional[float] = None, cooldown_s: float = 0.0,
           now: Optional[float] = None, verdict: str = "", stage: int = 0, sender_class: str = "",
           why: Optional[Dict[str, Any]] = None, shadow: bool = False) -> Tuple[Dict[str, Any], str]:
    """Record one occurrence. Returns `(event, how)`, `how` = `new` | `coalesced`
    (merged into the same key still `queued`) | `handled` (counted on the
    same key handled less than `cooldown_s` ago)."""
    now = time.time() if now is None else now
    sev = severity if severity in SEVERITIES else "info"
    key = (key or "")[:300]
    with _LOCK:
        c = _db()
        try:
            q = c.execute("SELECT * FROM events WHERE user_id=? AND source=? AND key=? AND status='queued'"
                          " ORDER BY created DESC LIMIT 1", (user_id, source, key)).fetchone()
            if q is not None and status in ("queued", "resolved"):
                if status == "resolved":
                    c.execute("UPDATE events SET status='resolved', updated=?, outcome=?, count=count+1"
                              " WHERE id=?", (now, rule or "risolto da solo prima dell'analisi", q["id"]))
                else:
                    worse = SEVERITIES.index(sev) > SEVERITIES.index(q["severity"])
                    c.execute("UPDATE events SET count=count+1, updated=?, title=?, body=?, data=?,"
                              " severity=? WHERE id=?",
                              (now, title[:200], body[:4000], json.dumps(data or {}, ensure_ascii=False),
                               sev if worse else q["severity"], q["id"]))
                c.commit()
                r = c.execute("SELECT * FROM events WHERE id=?", (q["id"],)).fetchone()
                return decode(dict(r)), "coalesced"
            if cooldown_s > 0 and status == "queued":
                h = c.execute("SELECT * FROM events WHERE user_id=? AND source=? AND key=? AND"
                              " status IN ('done','digest') AND updated>? ORDER BY updated DESC LIMIT 1",
                              (user_id, source, key, now - cooldown_s)).fetchone()
                if h is not None:
                    c.execute("UPDATE events SET count=count+1 WHERE id=?", (h["id"],))
                    c.commit()
                    return decode(dict(h)), "handled"
            if status == "resolved":
                return {}, "ignored"          # an «up» with nothing waiting: nothing to record
            eid = uuid.uuid4().hex
            c.execute("INSERT INTO events (id, user_id, source, key, title, body, data, severity, status,"
                      " rule, created, updated, due, verdict, stage, sender_class, why, shadow)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (eid, user_id, source, key, title[:200], body[:4000],
                       json.dumps(data or {}, ensure_ascii=False), sev, status, rule[:80], now, now,
                       now if due is None else due, verdict[:12], int(stage), sender_class[:40],
                       json.dumps(why or {}, ensure_ascii=False), 1 if shadow else 0))
            c.commit()
            r = c.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()
            return decode(dict(r)), "new"
        finally:
            c.close()


def due(user_id: str, now: float, source: Optional[str] = None) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM events WHERE user_id=? AND status='queued' AND due<=?"
    args: tuple = (user_id, now)
    if source:
        sql += " AND source=?"
        args += (source,)
    return [decode(r) for r in _rows(sql + " ORDER BY due, created", args)]


def queued(user_id: str, source: Optional[str] = None) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM events WHERE user_id=? AND status='queued'"
    args: tuple = (user_id,)
    if source:
        sql += " AND source=?"
        args += (source,)
    return [decode(r) for r in _rows(sql + " ORDER BY created", args)]


def finish(eid: str, status: str, outcome: str, *, action: Optional[Dict[str, Any]] = None,
           notified: bool = False, rule: Optional[str] = None, now: Optional[float] = None) -> bool:
    """Close a queued event (conditional: one winner)."""
    now = time.time() if now is None else now
    sets = "status=?, outcome=?, updated=?, notified=?"
    args: list = [status, outcome[:1000], now, 1 if notified else 0]
    if action is not None:
        sets += ", action=?"
        args.append(json.dumps(action, ensure_ascii=False))
    if rule is not None:
        sets += ", rule=?"
        args.append(rule[:80])
    return _write(f"UPDATE events SET {sets} WHERE id=? AND status='queued'", (*args, eid)) == 1


def note(eid: str, outcome: str, due_at: Optional[float] = None) -> None:
    """A queued event stays queued: why (budget, quiet hours…) and when next."""
    if due_at is None:
        _write("UPDATE events SET outcome=? WHERE id=? AND status='queued'", (outcome[:300], eid))
    else:
        _write("UPDATE events SET outcome=?, due=? WHERE id=? AND status='queued'", (outcome[:300], due_at, eid))


def set_data(eid: str, data: Dict[str, Any]) -> None:
    """Replace a queued event's data (a leave alert's next stage, SPEC §176)."""
    _write("UPDATE events SET data=? WHERE id=? AND status='queued'", (json.dumps(data, ensure_ascii=False), eid))


def set_action(eid: str, action: Dict[str, Any], expect_state: str = "pending") -> bool:
    """Move a proposal to its next state, only from `expect_state` (one winner)."""
    r = get(eid)
    if r is None or not r.get("action") or r["action"].get("state") != expect_state:
        return False
    return _write("UPDATE events SET action=?, updated=? WHERE id=? AND action=?",
                  (json.dumps(action, ensure_ascii=False), time.time(), eid,
                   json.dumps(r["action"], ensure_ascii=False))) == 1


def latest_by_key(user_id: str, source: str, key: str) -> Optional[Dict[str, Any]]:
    rows = _rows("SELECT * FROM events WHERE user_id=? AND source=? AND key=? ORDER BY created DESC LIMIT 1",
                 (user_id, source, key[:300]))
    return decode(rows[0]) if rows else None


def room_events(user_id: str, source: str, room_id: str, limit: int = 30) -> List[Dict[str, Any]]:
    """The newest events of one chat (their keys start with the room id): the cards the app showed there."""
    esc = room_id[:100].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = _rows("SELECT * FROM events WHERE user_id=? AND source=? AND key LIKE ? ESCAPE '\\' ORDER BY created DESC LIMIT ?",
                 (user_id, source, esc + "|%", limit))
    return [decode(r) for r in rows]


def update_event(eid: str, title: str, action: Dict[str, Any]) -> bool:
    """Refresh a PENDING proposal in place (proposed -> agreed, new free/busy): conditional on it
    still being pending, so a card the person already decided is never rewritten."""
    r = get(eid)
    if r is None or not r.get("action") or r["action"].get("state") != "pending":
        return False
    return _write("UPDATE events SET title=?, action=?, updated=? WHERE id=? AND action=?",
                  (title[:200], json.dumps(action, ensure_ascii=False), time.time(), eid,
                   json.dumps(r["action"], ensure_ascii=False))) == 1


def mark_digested(ids: List[str], now: float) -> None:
    for i in ids:
        _write("UPDATE events SET digested=? WHERE id=?", (now, i))


def day_events(user_id: str, start: float, end: float, limit: int = 500,
               shadow: bool = False) -> List[Dict[str, Any]]:
    """The day's events. Shadow rows (SPEC §226: classified, never acted on)
    are left out unless asked for: they are not part of the digest or the stats."""
    return [decode(r) for r in _rows(
        "SELECT * FROM events WHERE user_id=? AND ((created>=? AND created<?) OR (updated>=? AND updated<?))"
        + ("" if shadow else " AND shadow=0") + " ORDER BY created DESC LIMIT ?",
        (user_id, start, end, start, end, limit))]


def previous_done(user_id: str, source: str, key: str, since: float, before: float) -> Optional[Dict[str, Any]]:
    """The latest handled event of the same key in `[since, before)` (a standing failure)."""
    r = _rows("SELECT * FROM events WHERE user_id=? AND source=? AND key=? AND status='done' AND shadow=0"
              " AND created>=? AND created<? ORDER BY created DESC LIMIT 1", (user_id, source, key, since, before))
    return decode(r[0]) if r else None


def merge_data(eid: str, extra: Dict[str, Any]) -> None:
    r = get(eid)
    if r is not None:
        _write("UPDATE events SET data=? WHERE id=?", (json.dumps({**(r.get("data") or {}), **extra},
                                                                  ensure_ascii=False), eid))


def set_feedback(eid: str, value: str, now: float) -> bool:
    return _write("UPDATE events SET feedback=?, feedback_at=? WHERE id=?",
                  (value, now if value else None, eid)) == 1


def feedback_rows(user_id: str, since: float) -> List[Dict[str, Any]]:
    return [decode(r) for r in _rows("SELECT * FROM events WHERE user_id=? AND feedback!='' AND feedback_at>=?"
                                     " ORDER BY feedback_at", (user_id, since))]


def sample(user_id: str, since: float, sources: tuple = ("mail", "documents")) -> List[Dict[str, Any]]:
    q = ",".join("?" * len(sources))
    return [decode(r) for r in _rows(f"SELECT * FROM events WHERE user_id=? AND created>=?  AND source IN ({q})"
                                     " ORDER BY created", (user_id, since, *sources))]


# ── the golden set: what the owner confirmed, as features (never text) ──────

def add_golden(user_id: str, eid: str, label: str, features: Dict[str, Any], pinned: bool, now: float) -> None:
    _write("INSERT INTO golden (id, user_id, label, features, pinned, created) VALUES (?,?,?,?,?,?)"
           " ON CONFLICT(id) DO UPDATE SET label=excluded.label, features=excluded.features, pinned=excluded.pinned",
           (eid, user_id, label, json.dumps(features), 1 if pinned else 0, now))


def remove_golden(user_id: str, eid: str) -> None:
    _write("DELETE FROM golden WHERE id=? AND user_id=?", (eid, user_id))


def golden_rows(user_id: str) -> List[Dict[str, Any]]:
    out = []
    for r in _rows("SELECT * FROM golden WHERE user_id=? ORDER BY created", (user_id,)):
        try:
            r["features"] = json.loads(r["features"])
        except ValueError:
            r["features"] = {}
        out.append(r)
    return out


def count_promoted(user_id: str, source: str, since: float, shadow: bool = False) -> int:
    """Items promoted to urgent by the lexicon since `since` (the storm guard's count)."""
    r = _rows("SELECT COUNT(*) AS n FROM events WHERE user_id=? AND source=? AND verdict='urgent' AND shadow=? AND"
              " created>=? AND rule LIKE 'promossa a urgente%'", (user_id, source, 1 if shadow else 0, since))
    return int(r[0]["n"]) if r else 0


def shadow_rows(user_id: str, since: float, source: Optional[str] = None) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM events WHERE user_id=? AND shadow=1 AND created>=?"
    args: tuple = (user_id, since)
    if source:
        sql += " AND source=?"
        args += (source,)
    return [decode(r) for r in _rows(sql + " ORDER BY created", args)]


# ── LLM accounting (the budget and the noise measure) ──────────────────────

def record_call(user_id: str, purpose: str, events: int, prompt_tokens: int, completion_tokens: int,
                ms: int, ok: bool, now: Optional[float] = None) -> None:
    _write("INSERT INTO llm_calls (ts, user_id, purpose, events, prompt_tokens, completion_tokens, ms, ok)"
           " VALUES (?,?,?,?,?,?,?,?)",
           (time.time() if now is None else now, user_id, purpose[:40], int(events), int(prompt_tokens or 0),
            int(completion_tokens or 0), int(ms or 0), 1 if ok else 0))


def calls_since(user_id: str, since: float) -> int:
    r = _rows("SELECT COUNT(*) AS n FROM llm_calls WHERE user_id=? AND ts>=?", (user_id, since))
    return int(r[0]["n"]) if r else 0


def calls_between(user_id: str, start: float, end: float) -> List[Dict[str, Any]]:
    return _rows("SELECT * FROM llm_calls WHERE user_id=? AND ts>=? AND ts<? ORDER BY ts", (user_id, start, end))


# ── cursors (what a source already saw) ─────────────────────────────────────

def cursor(user_id: str, name: str) -> Optional[str]:
    r = _rows("SELECT value FROM cursors WHERE user_id=? AND name=?", (user_id, name))
    return r[0]["value"] if r else None


def set_cursor(user_id: str, name: str, value: str) -> None:
    _write("INSERT INTO cursors (user_id, name, value) VALUES (?,?,?)"
           " ON CONFLICT(user_id, name) DO UPDATE SET value=excluded.value", (user_id, name, value[:20000]))


def ensure_cursor(user_id: str, name: str, value: str) -> None:
    """Set a cursor only the first time (when a thing started)."""
    _write("INSERT OR IGNORE INTO cursors (user_id, name, value) VALUES (?,?,?)", (user_id, name, value[:20000]))


def purge(now: Optional[float] = None) -> int:
    now = time.time() if now is None else now
    n = _write("DELETE FROM events WHERE updated<?", (now - RETENTION_S,))
    _write("DELETE FROM llm_calls WHERE ts<?", (now - RETENTION_S,))
    _write("DELETE FROM golden WHERE pinned=0 AND created<?", (now - 180 * 86400,))   # `was_urgent` rows are pinned: never
    return n
