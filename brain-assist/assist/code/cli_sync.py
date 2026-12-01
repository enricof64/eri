# SPDX-License-Identifier: AGPL-3.0-only
"""CLI sessions mirrored read-only (SPEC «CLI sessions mirrored»; design
`docs/design/2026-11-16-eri-cli-sync-remote-and-integration.md` §3).

The `eri` CLI uploads its own sessions (already redacted on the machine) so the
person sees them in ERI Chat/Code lists. A SEPARATE sqlite store, not rows in
`code_sessions`: every `/v1/code/sessions/{sid}/*` route assumes a runner behind
the row, and a CLI row must never be driven.

    GET    /v1/code/cli/sync/config          {enabled, caps}
    GET    /v1/code/cli/ingest/{sid}         the CLI's resume point {last_seq}
    POST   /v1/code/cli/ingest/{sid}         a batch of events (idempotent by event id)
    DELETE /v1/code/cli/ingest               purge everything this MACHINE uploaded
    GET    /v1/code/cli/sessions             the person's mirrored sessions
    GET    /v1/code/cli/sessions/{id}        one session
    GET    /v1/code/cli/sessions/{id}/events its events (after / limit)
    DELETE /v1/code/cli/sessions/{id}        delete one

Rules: off unless `CODE_CLI_SYNC=1`; personal space only in this phase; the
owner and the machine come from the TOKEN (its name), never from the body; any
of the owner's own ERI Code clients may upload and read; the server runs the high
confidence secret patterns again and refuses what still matches.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import sqlite3
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import service as svc

router = APIRouter()

MAX_EVENT_BYTES = 64 * 1024
MAX_BATCH = 100
MAX_SESSION_BYTES = 20 * 1024 * 1024
MAX_PERSON_BYTES = 500 * 1024 * 1024
RATE_PER_MIN = 40               # a watched session flushes every ~2 s (SPEC §771), so 30 a minute plus the resume checks
KINDS = ("message", "tool_call", "tool_result", "model", "compaction", "label", "board")

_hits: Dict[str, Deque[float]] = defaultdict(deque)

# What the client should already have removed. A match is refused, never stored.
_SECRET_RES = [re.compile(p) for p in (
    r"sbmcp_[A-Za-z0-9]{8,}", r"sbpair_[A-Za-z0-9]{8,}", r"ecs1\.[A-Za-z0-9_-]{8,}",
    r"gh[pousr]_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}", r"sk-[A-Za-z0-9_-]{20,}",
    r"AKIA[0-9A-Z]{16}", r"xox[abp]-[A-Za-z0-9-]{10,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}",
)]


def enabled() -> bool:
    return os.environ.get("CODE_CLI_SYNC", "") in ("1", "true", "yes")


def retention_days() -> int:
    try:
        return max(1, int(os.environ.get("CODE_CLI_RETENTION_DAYS", "90")))
    except ValueError:
        return 90


def reset() -> None:
    _hits.clear()


def store_path() -> str:
    p = os.environ.get("CODE_CLI_STORE")
    if p:
        return p
    return os.path.join(os.path.dirname(svc.cfg()["store"]) or ".", "code_cli_sessions.sqlite")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS cli_sessions (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, machine TEXT NOT NULL, sid TEXT NOT NULL,
  machine_name TEXT, title TEXT, cwd TEXT, project TEXT, model TEXT, eri_version TEXT,
  started REAL, updated REAL NOT NULL, ended REAL, last_seq INTEGER NOT NULL DEFAULT 0,
  bytes INTEGER NOT NULL DEFAULT 0, events INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS cli_sessions_owner ON cli_sessions(owner, updated);
CREATE TABLE IF NOT EXISTS cli_events (
  session_id TEXT NOT NULL, event_id TEXT NOT NULL, seq INTEGER NOT NULL, ts REAL,
  kind TEXT NOT NULL, body TEXT NOT NULL, bytes INTEGER NOT NULL,
  UNIQUE(session_id, event_id));
CREATE INDEX IF NOT EXISTS cli_events_seq ON cli_events(session_id, seq);
"""


def _db() -> sqlite3.Connection:
    path = store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    c.executescript(_SCHEMA)
    try:
        c.execute("ALTER TABLE cli_sessions ADD COLUMN ticket TEXT")      # SPEC §482: `eri --ticket ID`
    except sqlite3.OperationalError:
        pass
    return c


def _q(sql: str, args: tuple = (), many: Optional[list] = None) -> List[Dict[str, Any]]:
    c = _db()
    try:
        with c:
            if many is not None:
                c.executemany(sql, many)
                return []
            return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


# ── who ──────────────────────────────────────────────────────────────────────

def _personal(p: Principal) -> None:
    if not enabled():
        raise ApiError(404, "cli_sync.disabled", "CLI session sync is not enabled on this server")
    if getattr(p, "space", None) is not None:
        raise ApiError(409, "cli_sync.personal_only", "CLI session sync is available in the personal space only")
    svc.require_code(p)


def _uploader(p: Principal, count: bool = False) -> str:
    """The machine of an UPLOAD: the token's name (server-side), never a client field.

    Any client that may use ERI Code may upload (`_personal` → `require_code`): a CLI paired with a
    «Collega l'app» code carries an `app-<owner>[-…]` token, one signed in with the identity provider an
    `app-<owner>-eri-cli-<host>` one. Isolation is per owner; the token's name keeps machines apart.
    Only POSTs count against the rate (`count=True`), so resume checks never starve the final flush."""
    _personal(p)
    name = (p.token_name or "").strip()
    if not name:
        raise ApiError(403, "cli_sync.client", "a named client token is needed")
    if count:
        now = time.monotonic()
        q = _hits[name]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= RATE_PER_MIN:
            raise ApiError(429, "cli_sync.rate", "too many uploads; retry in a minute")
        q.append(now)
    return name


def _store_id(owner: str, machine: str, sid: str) -> str:
    return "cli-" + hashlib.sha256(f"{owner}\0{machine}\0{sid}".encode()).hexdigest()[:24]


# Pi's own rule for a session id (assertValidSessionId), bounded: uuidv7 and custom ids both fit
_SID_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,78}[A-Za-z0-9])?$")
_EID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")


def _sweep() -> None:
    cutoff = time.time() - retention_days() * 86400
    ids = [r["id"] for r in _q("SELECT id FROM cli_sessions WHERE updated<?", (cutoff,))]
    for i in ids:
        _delete(i)


def _delete(sid: str) -> None:
    _q("DELETE FROM cli_events WHERE session_id=?", (sid,))
    _q("DELETE FROM cli_sessions WHERE id=?", (sid,))


def _owned(sid: str, p: Principal) -> Dict[str, Any]:
    rows = _q("SELECT * FROM cli_sessions WHERE id=? AND owner=?", (sid, p.user_id))
    if not rows:
        raise ApiError(404, "cli_sync.not_found", "session not found")
    return rows[0]


def public(r: Dict[str, Any]) -> Dict[str, Any]:
    """The shape an existing session list can show next to ERI Code's rows."""
    return {"id": r["id"], "origin": "cli", "read_only": True, "status": "mirrored",
            "title": r.get("title") or "", "path": r.get("cwd") or "", "project": r.get("project") or "",
            "model": r.get("model") or "", "machine": r.get("machine_name") or r.get("machine") or "",
            "created": r.get("started") or r.get("updated"), "updated": r.get("updated"),
            "ended": r.get("ended"), "last_seq": r.get("last_seq"), "events": r.get("events"),
            "eri_version": r.get("eri_version") or "", "ticket": r.get("ticket") or ""}


def list_for(p: Principal, limit: int = 50) -> List[Dict[str, Any]]:
    """For `GET /v1/code/sessions?include=cli`: [] when the feature is off or in a work space."""
    if not enabled() or getattr(p, "space", None) is not None:
        return []
    return [public(r) for r in _q("SELECT * FROM cli_sessions WHERE owner=? ORDER BY updated DESC LIMIT ?",
                                  (p.user_id, limit))]


def is_cli_id(sid: str) -> bool:
    return sid.startswith("cli-")


# ── upload ───────────────────────────────────────────────────────────────────

class SessionIn(BaseModel):
    machine_name: str = Field(default="", max_length=80)
    title: str = Field(default="", max_length=200)
    cwd: str = Field(default="", max_length=400)
    project: str = Field(default="", max_length=200)
    model: str = Field(default="", max_length=128)
    eri_version: str = Field(default="", max_length=40)
    ticket: str = Field(default="", max_length=64, pattern=r"^[A-Za-z0-9._#-]*$")
    started: Optional[float] = None
    ended: Optional[float] = None


class EventIn(BaseModel):
    id: str
    seq: int = Field(ge=0, le=10_000_000)
    ts: Optional[float] = None
    kind: str
    body: Dict[str, Any] = Field(default_factory=dict)


class BatchIn(BaseModel):
    session: SessionIn = Field(default_factory=SessionIn)
    events: List[EventIn] = Field(default_factory=list, max_length=MAX_BATCH)


def _leaks(text: str) -> bool:
    return any(rx.search(text) for rx in _SECRET_RES)


@router.get("/v1/code/cli/sync/config")
async def sync_config(p: Principal = Depends(require_principal)):
    if not enabled():
        return {"enabled": False}
    _personal(p)
    return {"enabled": True, "max_event_bytes": MAX_EVENT_BYTES, "max_batch": MAX_BATCH,
            "max_session_bytes": MAX_SESSION_BYTES, "retention_days": retention_days()}


@router.get("/v1/code/cli/ingest/{sid}")
async def ingest_state(sid: str, p: Principal = Depends(require_principal)):
    machine = _uploader(p)
    if not _SID_RE.match(sid):
        raise ApiError(422, "cli_sync.sid", "invalid session id")
    rows = _q("SELECT last_seq FROM cli_sessions WHERE id=?", (_store_id(p.user_id, machine, sid),))
    return {"last_seq": rows[0]["last_seq"] if rows else -1}


@router.post("/v1/code/cli/ingest/{sid}")
async def ingest(sid: str, body: BatchIn, p: Principal = Depends(require_principal)):
    machine = _uploader(p, count=True)
    if not _SID_RE.match(sid):
        raise ApiError(422, "cli_sync.sid", "invalid session id")
    sess = body.session
    store_id = _store_id(p.user_id, machine, sid)
    now = time.time()
    total = _q("SELECT COALESCE(SUM(bytes),0) AS b FROM cli_sessions WHERE owner=?", (p.user_id,))[0]["b"]
    cur = _q("SELECT * FROM cli_sessions WHERE id=?", (store_id,))
    sbytes = cur[0]["bytes"] if cur else 0
    accepted = duplicate = 0
    rejected: List[Dict[str, str]] = []
    c = _db()
    try:
        with c:
            if not cur:
                c.execute("INSERT INTO cli_sessions (id, owner, machine, sid, updated) VALUES (?,?,?,?,?)",
                          (store_id, p.user_id, machine, sid, now))
            last_seq = cur[0]["last_seq"] if cur else -1
            for ev in body.events:
                if not _EID_RE.match(ev.id) or ev.kind not in KINDS:
                    rejected.append({"id": ev.id[:80], "why": "shape"})
                    continue
                raw = json.dumps(ev.body, ensure_ascii=False, separators=(",", ":"))
                n = len(raw.encode())
                if n > MAX_EVENT_BYTES:
                    rejected.append({"id": ev.id, "why": "too_big"})
                    continue
                if _leaks(raw):
                    rejected.append({"id": ev.id, "why": "secret"})
                    continue
                if sbytes + n > MAX_SESSION_BYTES or total + n > MAX_PERSON_BYTES:
                    raise ApiError(413, "cli_sync.quota", "the mirrored-session quota is used up")
                try:
                    c.execute("INSERT INTO cli_events (session_id, event_id, seq, ts, kind, body, bytes) "
                              "VALUES (?,?,?,?,?,?,?)", (store_id, ev.id, ev.seq, ev.ts or now, ev.kind, raw, n))
                except sqlite3.IntegrityError:
                    duplicate += 1
                    continue
                accepted += 1
                sbytes += n
                total += n
                last_seq = max(last_seq, ev.seq)
            meta = {k: v for k, v in (("machine_name", sess.machine_name), ("title", sess.title), ("cwd", sess.cwd),
                                      ("project", sess.project), ("model", sess.model),
                                      ("eri_version", sess.eri_version), ("ticket", sess.ticket), ("started", sess.started),
                                      ("ended", sess.ended)) if v not in ("", None)}
            if any(_leaks(str(v)) for v in meta.values()):
                raise ApiError(422, "cli_sync.secret", "session metadata still contains a secret pattern")
            sets = "".join(f", {k}=?" for k in meta)
            c.execute(f"UPDATE cli_sessions SET updated=?, last_seq=?, bytes=?, "
                      f"events=(SELECT COUNT(*) FROM cli_events WHERE session_id=?){sets} WHERE id=?",
                      (now, last_seq, sbytes, store_id, *meta.values(), store_id))
    finally:
        c.close()
    _sweep()
    return {"accepted": accepted, "duplicate": duplicate, "rejected": rejected, "last_seq": last_seq}


@router.delete("/v1/code/cli/ingest")
async def purge_machine(p: Principal = Depends(require_principal)):
    machine = _uploader(p, count=True)
    ids = [r["id"] for r in _q("SELECT id FROM cli_sessions WHERE owner=? AND machine=?", (p.user_id, machine))]
    for i in ids:
        _delete(i)
    return {"deleted": len(ids)}


# ── read ─────────────────────────────────────────────────────────────────────

@router.get("/v1/code/cli/sessions")
async def list_sessions(limit: int = Query(50, ge=1, le=200), p: Principal = Depends(require_principal)):
    _personal(p)
    return {"results": list_for(p, limit)}


@router.get("/v1/code/cli/sessions/{sid}")
async def get_session(sid: str, p: Principal = Depends(require_principal)):
    _personal(p)
    return public(_owned(sid, p))


@router.get("/v1/code/cli/sessions/{sid}/events")
async def get_events(sid: str, after: int = -1, limit: int = Query(200, ge=1, le=500),
                     p: Principal = Depends(require_principal)):
    _personal(p)
    _owned(sid, p)
    rows = _q("SELECT event_id, seq, ts, kind, body FROM cli_events WHERE session_id=? AND seq>? "
              "ORDER BY seq LIMIT ?", (sid, after, limit))
    return {"results": [{"id": r["event_id"], "seq": r["seq"], "ts": r["ts"], "kind": r["kind"],
                         "body": json.loads(r["body"])} for r in rows]}


@router.delete("/v1/code/cli/sessions/{sid}")
async def delete_session(sid: str, p: Principal = Depends(require_principal)):
    _personal(p)
    _owned(sid, p)
    _delete(sid)
    return {"deleted": True}
