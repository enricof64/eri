# SPDX-License-Identifier: AGPL-3.0-only
"""Per-agent scratchpad notes: the storage primitive and the exclusion helpers (SPEC §422).

A note is a row of the EXISTING memory table (`mem0_memories`), not a fifth layer: the same scope as the
person's memories, tagged `agent:<id>`, `type = agent_note`. That is exactly why it is dangerous: a row in
the person's scope is found by every search, so an agent's note (text the agent wrote while reading mail,
web pages, other agents) would flow into every other turn: a persistent prompt injection. Two halves:

* `exclude(...)`, `sql_not_note()`, `is_note(...)`: used by EVERY general read path of mem0-api (search, list,
  by-id, ask, graph, space listing, mounts). With `AGENT_NOTES_ENABLED` off they return their input unchanged
  and `sql_not_note()` returns "" (the SQL of every query stays byte for byte what it was).
* the service-only routes below (`/v1/internal/agent-notes/*`): the ONLY way to read or write a note. They
  expose nothing to a person or a model; brain-assist (agents/notes.py) is the only caller and does the
  budget, the redaction and the access rules.

Rows are written WITHOUT an embedding (`vector` NULL): nothing here needs a similarity search, and a note
never competes with the person's facts for the embedder or the LLM that dedupes `remember`.
A row is trusted by the loader only when it carries `note_writer` (set here, never accepted from a client:
`refuse_forged`) and its text still matches `note_hash`; a row edited behind our back is reported
`tampered` and loads nothing.

Versioning: `expected_version` is checked in the UPDATE's WHERE clause (compare-and-set), so two runs cannot
interleave. Every rewrite first writes a `snapshot` row with the previous full text (and, when the budget
pushed lines out, an `overflow` row): if either write fails the rewrite is aborted and the active note is
untouched. `undo` restores the last snapshot and is itself journaled (and snapshotted, so it toggles).
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import traceback
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .safelog import safe_trace
from .identity import _lc, require_service
from .store import get_pg_conn

router = APIRouter()

ENV = "AGENT_NOTES_ENABLED"
NOTE_TYPE = "agent_note"
ARCHIVE_TAG = "agent_note_archive"
TAG_PREFIX = "agent:"
WRITER_MARK = "agent-notes-v1"
JOURNAL_KEEP = 20
SNAPSHOT_KEEP = 50
MAX_LINES_HARD = 500            # a defensive ceiling above any budget (the budget lives in brain-assist)
MAX_BYTES_HARD = 65536
FORGED_KEYS = ("note_writer", "note_version", "note_hash", "note_kind", "agent_id")


def enabled() -> bool:
    return os.getenv(ENV, "").strip().lower() in ("1", "true", "yes", "on")


# ── exclusion helpers (used by every general read path) ──────────────────────────────────────────────────

def is_note(meta: Any) -> bool:
    """`meta` is a memory's metadata (or a row payload): is it an agent note, an overflow or a snapshot?"""
    if not isinstance(meta, dict):
        return False
    if meta.get("type") == NOTE_TYPE or meta.get("note_writer"):
        return True
    tags = meta.get("tags")
    if isinstance(tags, (list, tuple)):
        return any(isinstance(t, str) and (t.startswith(TAG_PREFIX) or t == ARCHIVE_TAG) for t in tags)
    return False


def memory_is_note(mem: Any) -> bool:
    """A memory as mem0 returns it (`{"metadata": {...}}`) or a bare payload, only while the flag is on."""
    if not enabled() or not isinstance(mem, dict):
        return False
    return is_note(mem.get("metadata")) or is_note(mem)


def exclude(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """`rows` without agent notes. The same list when the flag is off."""
    if not enabled():
        return rows
    return [r for r in rows if not memory_is_note(r)]


_NOT_NOTE = (" AND NOT (COALESCE(payload->>'type', '') = 'agent_note' OR payload ? 'note_writer' "
             "OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(payload->'tags') = 'array' "
             "THEN payload->'tags' ELSE '[]'::jsonb END) AS _nt(t) "
             "WHERE starts_with(_nt.t, 'agent:') OR _nt.t = 'agent_note_archive')) ")


def sql_not_note(alias: str = "") -> str:
    """` AND NOT (<is an agent note>)` for a query over `mem0_memories`, `""` while the flag is off."""
    if not enabled():
        return ""
    if alias:
        return _NOT_NOTE.replace("payload", f"{alias}.payload")
    return _NOT_NOTE


def refuse_forged(metadata: Optional[Dict[str, Any]], tags: Optional[List[str]] = None) -> None:
    """A general write may not create or mimic a note (a model calling `remember` must not plant text in an
    agent's always-loaded notes). 422 while the flag is on; nothing while it is off (no row can exist then)."""
    if not enabled():
        return
    md = metadata if isinstance(metadata, dict) else {}
    if md.get("type") in (NOTE_TYPE,) or any(k in md for k in FORGED_KEYS) or is_note({"tags": md.get("tags")}):
        raise HTTPException(422, "agent notes are written only by the agent notes service",
                            headers={"X-Error-Code": "agent_notes.forged"})
    if is_note({"tags": tags}):
        raise HTTPException(422, "agent notes are written only by the agent notes service",
                            headers={"X-Error-Code": "agent_notes.forged"})


# ── storage ──────────────────────────────────────────────────────────────────────────────────────────────

def _hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


class Conflict(Exception):
    def __init__(self, version: int):
        super().__init__(f"version is {version}")
        self.version = version


class PgStore:
    """Rows of `mem0_memories` with a NULL vector (SQL only: no mem0 call, no embedder, no LLM)."""

    def _run(self, sql: str, args: tuple, fetch: bool = True):
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute(sql, args)
                rows = cur.fetchall() if fetch else []
                return rows, cur.rowcount
        finally:
            conn.close()

    @staticmethod
    def _p(p: Any) -> Dict[str, Any]:
        return json.loads(p) if isinstance(p, str) else (p or {})

    def active(self, user: str, agent: str) -> List[Tuple[str, Dict[str, Any]]]:
        rows, _ = self._run("SELECT id::text, payload FROM mem0_memories WHERE payload->>'user_id' = %s "
                            "AND payload->>'type' = 'agent_note' AND payload->>'agent_id' = %s "
                            "AND payload->>'note_kind' = 'active' ORDER BY id::text", (user, agent))
        return [(r[0], self._p(r[1])) for r in rows]

    def rows_of(self, user: str, agent: str, kind: str) -> List[Tuple[str, Dict[str, Any]]]:
        rows, _ = self._run("SELECT id::text, payload FROM mem0_memories WHERE payload->>'user_id' = %s "
                            "AND payload->>'type' = 'agent_note' AND payload->>'agent_id' = %s "
                            "AND payload->>'note_kind' = %s", (user, agent, kind))
        return [(r[0], self._p(r[1])) for r in rows]

    def insert(self, payload: Dict[str, Any]) -> str:
        rid = str(uuid.uuid4())
        self._run("INSERT INTO mem0_memories (id, vector, payload) VALUES (%s, NULL, %s::jsonb)",
                  (rid, json.dumps(payload)), fetch=False)
        return rid

    def cas(self, rid: str, expected: int, patch: Dict[str, Any]) -> bool:
        """The version check IS the WHERE clause: two writers cannot both win."""
        _, n = self._run("UPDATE mem0_memories SET payload = payload || %s::jsonb WHERE id::text = %s "
                         "AND COALESCE((payload->>'note_version')::int, 0) = %s AND payload->>'type' = 'agent_note'",
                         (json.dumps(patch), rid, expected), fetch=False)
        return n == 1

    def delete(self, rid: str) -> None:
        self._run("DELETE FROM mem0_memories WHERE id::text = %s AND payload->>'type' = 'agent_note'",
                  (rid,), fetch=False)


class MemStore:
    """In-memory twin of PgStore (tests, like `notes_store.py`)."""

    def __init__(self):
        self.rows: Dict[str, Dict[str, Any]] = {}
        self.fail_inserts_of: Optional[str] = None      # a note_kind whose insert must fail (abort tests)
        self.race_before_cas = None                     # callable run between the version read and the CAS

    def _sel(self, user, agent, kind):
        return [(i, json.loads(json.dumps(p))) for i, p in sorted(self.rows.items())
                if p.get("user_id") == user and p.get("agent_id") == agent
                and p.get("type") == NOTE_TYPE and p.get("note_kind") == kind]

    def active(self, user, agent):
        return self._sel(user, agent, "active")

    def rows_of(self, user, agent, kind):
        return self._sel(user, agent, kind)

    def insert(self, payload):
        if self.fail_inserts_of and payload.get("note_kind") == self.fail_inserts_of:
            raise RuntimeError("insert failed")
        rid = str(uuid.uuid4())
        self.rows[rid] = json.loads(json.dumps(payload))
        return rid

    def cas(self, rid, expected, patch):
        if self.race_before_cas:
            self.race_before_cas()
        p = self.rows.get(rid)
        if p is None or int(p.get("note_version") or 0) != expected:
            return False
        p.update(json.loads(json.dumps(patch)))
        return True

    def delete(self, rid):
        self.rows.pop(rid, None)


_store: Any = None


def store() -> Any:
    global _store
    if _store is None:
        _store = PgStore()
    return _store


def _lines_of(text: str) -> List[str]:
    return [l for l in (text or "").split("\n") if l.strip()]


def _diff_summary(before: List[str], after: List[str]) -> str:
    b, a = list(before), list(after)
    added = 0
    for l in a:
        if l in b:
            b.remove(l)
        else:
            added += 1
    return f"+{added} line{'s' if added != 1 else ''}, -{len(b)}"


def _trusted(p: Dict[str, Any]) -> bool:
    return p.get("note_writer") == WRITER_MARK and p.get("note_hash") == _hash(p.get("data") or "")


def _base(user: str, agent: str, space_id: Optional[str], kind: str, text: str, now: float) -> Dict[str, Any]:
    day = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now))
    tags = [TAG_PREFIX + agent] + ([ARCHIVE_TAG] if kind != "active" else [])
    return {"data": text, "user_id": user, "type": NOTE_TYPE, "agent_id": agent, "space_id": space_id,
            "tags": tags, "note_kind": kind, "note_writer": WRITER_MARK, "note_hash": _hash(text),
            "source_ui": "agent-notes", "created_at": day, "updated_at": day}


# ── operations (pure over a store: the routes and the tests call these) ─────────────────────────────────────

def read(user: str, agent: str, st: Any = None) -> Dict[str, Any]:
    st = st or store()
    rows = st.active(user, agent)
    snaps = len(st.rows_of(user, agent, "snapshot"))
    if not rows:
        return {"exists": False, "version": 0, "lines": [], "journal": [], "tampered": False, "snapshots": snaps,
                "updated_at": None}
    _, p = rows[0]
    ok = _trusted(p)
    return {"exists": True, "version": int(p.get("note_version") or 0), "lines": _lines_of(p.get("data")) if ok else [],
            "journal": list(p.get("journal") or [])[-JOURNAL_KEEP:], "tampered": not ok, "snapshots": snaps,
            "updated_at": p.get("updated_at")}


def write(user: str, agent: str, lines: List[str], expected_version: int, *, run: str = "", actor: str = "agent",
          space_id: Optional[str] = None, overflow: Optional[List[str]] = None, st: Any = None,
          now: Optional[float] = None) -> Dict[str, Any]:
    """Replace the note with `lines` (rewrite, never append). Raises `Conflict` on a stale version."""
    st = st or store()
    now = time.time() if now is None else now
    clean = [" ".join(str(l).split()) for l in lines if str(l).strip()]
    text = "\n".join(clean)
    if len(clean) > MAX_LINES_HARD or len(text.encode("utf-8")) > MAX_BYTES_HARD:
        raise HTTPException(422, "note too large", headers={"X-Error-Code": "agent_notes.too_large"})
    cur = st.active(user, agent)
    ver = int(cur[0][1].get("note_version") or 0) if cur else 0
    if ver != expected_version:
        raise Conflict(ver)
    before = _lines_of(cur[0][1].get("data")) if cur else []
    new_ver = ver + 1
    # 1) the archives FIRST: a failure here aborts the rewrite and the active note is untouched
    snap_id = None
    if cur and before:
        snap_id = st.insert({**_base(user, agent, space_id, "snapshot", "\n".join(before), now), "of_version": ver})
    if overflow:
        try:
            st.insert({**_base(user, agent, space_id, "overflow", "\n".join(overflow), now), "of_version": new_ver})
        except Exception:
            if snap_id:
                st.delete(snap_id)
            raise
    entry = {"at": int(now), "run": str(run or "")[:80], "actor": actor, "before_hash": _hash("\n".join(before)),
             "after_hash": _hash(text), "diff_summary": _diff_summary(before, clean)}
    journal = (list(cur[0][1].get("journal") or []) + [entry])[-JOURNAL_KEEP:] if cur else [entry]
    # 2) the active row, compare-and-set on the version
    if cur:
        rid = cur[0][0]
        patch = {"data": text, "note_hash": _hash(text), "note_version": new_ver, "journal": journal,
                 "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now))}
        if not st.cas(rid, ver, patch):
            if snap_id:
                st.delete(snap_id)
            raise Conflict(read(user, agent, st)["version"])
    else:
        rid = st.insert({**_base(user, agent, space_id, "active", text, now), "note_version": new_ver, "journal": journal})
        rows = st.active(user, agent)
        if len(rows) > 1:                           # two first writes raced: the lowest id wins, the other is a conflict
            if rows[0][0] != rid:
                st.delete(rid)
                raise Conflict(new_ver)
            for other, _p in rows[1:]:
                st.delete(other)
    snaps = sorted(st.rows_of(user, agent, "snapshot"), key=lambda r: int(r[1].get("of_version") or 0))
    for old_id, _p in snaps[:-SNAPSHOT_KEEP]:
        st.delete(old_id)
    return read(user, agent, st)


def undo(user: str, agent: str, expected_version: int, *, run: str = "", st: Any = None,
         now: Optional[float] = None) -> Dict[str, Any]:
    """Restore the text the last rewrite replaced. The undo is journaled and snapshotted like any rewrite (so
    undoing it again returns to where you were)."""
    st = st or store()
    cur = st.active(user, agent)
    if not cur:
        raise HTTPException(404, "no notes", headers={"X-Error-Code": "agent_notes.none"})
    snaps = sorted(st.rows_of(user, agent, "snapshot"), key=lambda r: int(r[1].get("of_version") or 0))
    snaps = [s for s in snaps if _trusted(s[1])]
    if not snaps:
        raise HTTPException(409, "nothing to undo", headers={"X-Error-Code": "agent_notes.nothing_to_undo"})
    prev = _lines_of(snaps[-1][1].get("data"))
    return write(user, agent, prev, expected_version, run=run, actor="undo",
                 space_id=cur[0][1].get("space_id"), st=st, now=now)


# ── routes: service only (brain-assist is the one caller) ────────────────────────────────────────────────

def _on() -> None:
    if not enabled():
        raise HTTPException(404, "not found")


class _Ref(BaseModel):
    user_id: str = Field(min_length=1, max_length=80)
    agent_id: str = Field(min_length=1, max_length=80)


class _Write(_Ref):
    lines: List[str] = Field(default_factory=list, max_length=MAX_LINES_HARD)
    expected_version: int = Field(ge=0)
    run: str = Field(default="", max_length=80)
    actor: str = Field(default="agent", pattern="^(agent|owner)$")
    space_id: Optional[str] = Field(default=None, max_length=80)
    overflow: List[str] = Field(default_factory=list, max_length=MAX_LINES_HARD)


class _Undo(_Ref):
    expected_version: int = Field(ge=0)
    run: str = Field(default="", max_length=80)


def _conflict(e: Conflict) -> HTTPException:
    return HTTPException(409, f"stale version (now {e.version})",
                         headers={"X-Error-Code": "agent_notes.version_conflict", "X-Notes-Version": str(e.version)})


@router.post("/v1/internal/agent-notes/read")
def route_read(req: _Ref, act=Depends(require_service)):
    _on()
    return read(_lc(req.user_id), req.agent_id)


@router.post("/v1/internal/agent-notes/write")
def route_write(req: _Write, act=Depends(require_service)):
    _on()
    try:
        return write(_lc(req.user_id), req.agent_id, req.lines, req.expected_version, run=req.run, actor=req.actor,
                     space_id=req.space_id, overflow=req.overflow or None)
    except Conflict as e:
        raise _conflict(e)
    except HTTPException:
        raise
    except Exception:
        print(safe_trace())
        raise HTTPException(500, "internal server error")


@router.post("/v1/internal/agent-notes/undo")
def route_undo(req: _Undo, act=Depends(require_service)):
    _on()
    try:
        return undo(_lc(req.user_id), req.agent_id, req.expected_version, run=req.run)
    except Conflict as e:
        raise _conflict(e)
    except HTTPException:
        raise
    except Exception:
        print(safe_trace())
        raise HTTPException(500, "internal server error")
