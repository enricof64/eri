# SPDX-License-Identifier: AGPL-3.0-only
"""Moving a chat into a project of ANOTHER space, and taking it out again.

Owner decision (2026-12-01): every chat can be filed in any project the person
can reach, whatever the space, and a mistake can always be undone. Spaces and
projects are one concept to the person: the picker lists the projects of every
space they belong to, and `PATCH /v1/history/conversations/{id}` with a
`project_id` of another space moves the chat there.

What a cross-space move changes, in ONE history transaction (`apply_history`):

* the conversation row: `owner` (the work scope of a work space, the person in
  Personal), `space_id`, `author`, `visibility` (a chat moved into a work
  project is shared with the project, exactly like one started there; a chat
  moved out into Personal is the person's alone), `project_id`;
* its linked document folders and its personal agent are dropped (they were
  valid in the old space only; they come back if the chat returns there);
* the person's own pin/archive follow the chat: Personal keeps them on the row,
  a work space keeps them per member in `conversation_user_state`, whose rows
  of other people are removed (they cannot see it any more);
* the end-of-conversation memory still to be distilled (`open`/`pending`) is
  closed as `moved` — it would be written to the OLD space's memory; episodes
  already `done` are never redone, and the next turn opens a new episode that
  belongs to the new space;
* `meta.origin` records where the chat lived before its FIRST move (space,
  project, owner, author, visibility, folders, agent), so «No project» takes it
  back there, unfiled. Moving it into a project of its origin space clears the
  record: it is home again.

Then, each in its own transaction and re-runnable (`sync_satellites`), the rows
of other stores that carry the chat's owner/space: artifacts, follow-ups that
are over, timers, feedback. Messages, attachments, the FTS index and the
condensed context are keyed by the conversation id only and need no change —
what the person can read is decided by the row above.

Refused, with a clear code: a turn running (`history.turn_running`), a memory
episode being distilled, an approval, background job, active follow-up or
schedule still bound to the chat (`history.move_blocked`), a chat of a shared
account or shared folder, an ERI Code or secretary chat, a read-only chat.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from ..errors import ApiError
from . import service as svc
from .store import _decode

log = logging.getLogger("brain-assist.history.move")

#: a `streaming` row older than this is a stale row of a restart, not a turn
STREAMING_S = 15 * 60
ORIGIN = "origin"
UNMOVABLE_CATEGORIES = ("code", "secretary")


@dataclass
class Dest:
    space_id: Optional[str]             # None = Personal
    owner: str
    author: Optional[str]
    visibility: Optional[str]
    project_id: Optional[str]
    restore: bool = False               # the way back to the origin space


def origin_of(conv: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    o = (conv.get("meta") or {}).get(ORIGIN)
    return o if isinstance(o, dict) and "space_id" in o else None


def public_origin(conv: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What a client may know of the way back: the space and the project."""
    o = origin_of(conv)
    if o is None:
        return None
    return {"space_id": o.get("space_id") or None, "project_id": o.get("project_id") or None}


# ── who may move what where ─────────────────────────────────────────────────

def _check_movable(conv: Dict[str, Any], acc: svc.Access) -> None:
    if conv.get("read_only"):
        raise ApiError(409, "history.read_only", "read-only conversations stay where they are")
    if (conv.get("category") or "chat") in UNMOVABLE_CATEGORIES:
        raise ApiError(409, "history.move_unsupported", "this kind of conversation stays in its space")
    if conv.get("visibility") == "folder" or conv["owner"] != acc.user_id:
        raise ApiError(409, "history.move_unsupported",
                       "a chat of a shared account or shared folder cannot change space")
    if conv.get("space_id") and conv.get("author") not in (None, "", acc.viewer):
        raise ApiError(403, "history.forbidden", "only its author can take this chat to another space")


async def _member_context(sid: str, person: str) -> Dict[str, Any]:
    """mem0-api's view of `person` in work space `sid`; 403 when they are not in it."""
    from .. import spaces
    try:
        return await spaces.context_of(sid, person)
    except ApiError as e:
        if e.status_code in (403, 404):
            raise ApiError(403, "history.space_forbidden", "you are not a member of that space")
        raise


async def resolve(conv: Dict[str, Any], acc: svc.Access, target: Optional[str]) -> Optional[Dest]:
    """The cross-space destination of a refile, or None for an ordinary refile
    inside the chat's own space (handled by the caller as before)."""
    cur = conv.get("space_id") or None
    person = acc.viewer
    origin = origin_of(conv)
    if not target:
        if origin is None or (origin.get("space_id") or None) == cur:
            return None
        _check_movable(conv, acc)
        osid = origin.get("space_id") or None
        if osid is None:
            return Dest(None, person, None, None, None, restore=True)
        try:
            d = await _member_context(osid, person)
        except ApiError:
            return None                 # the origin is no longer reachable: just unfile it here
        return Dest(osid, d["space"]["scope_id"], person, "private", None, restore=True)
    if target in acc.shared_folders:
        return None
    pr = svc.store().get_project(target)
    if pr is None:
        raise ApiError(404, "history.project_not_found", "project not found")
    sid = pr.get("space_id") or None
    if sid == cur:
        return None
    _check_movable(conv, acc)
    if (pr.get("kind") or "user") != "user":
        raise ApiError(409, "history.system_project", "conversations cannot be moved here")
    if sid is None:
        if pr["owner"] != person:
            raise ApiError(403, "history.space_forbidden", "you are not a member of that space")
        return Dest(None, person, None, None, pr["id"])
    d = await _member_context(sid, person)
    scope = (d.get("space") or {}).get("scope_id")
    if pr["owner"] != scope:
        raise ApiError(404, "history.project_not_found", "project not found")
    if d.get("project_scope") == "selected" and pr.get("brain_project_id") not in (d.get("project_ids") or []):
        raise ApiError(403, "history.space_forbidden", "you cannot reach that project")
    vis = conv.get("visibility") if cur else "project"
    return Dest(sid, scope, person, vis or "project", pr["id"])


# ── blockers ────────────────────────────────────────────────────────────────

def _blockers(cid: str) -> Dict[str, int]:
    """Work tied to the chat that would go on in the OLD space (counts)."""
    from .. import approvals, bgtasks, followups
    from ..schedules import store as sched_store
    out: Dict[str, int] = {}

    def count(sql: str, conn_fn) -> int:
        c = conn_fn()
        try:
            return int(c.execute(sql, (cid,)).fetchone()[0])
        except sqlite3.Error:
            return 0
        finally:
            c.close()
    out["background_jobs"] = bgtasks.pending_in(cid)
    out["follow_ups"] = count("SELECT COUNT(*) FROM followups WHERE conversation_id=? AND state='active'",
                              followups.store()._conn)
    out["schedules"] = count("SELECT COUNT(*) FROM schedules WHERE conversation_id=?", sched_store._db)
    out["approvals"] = count("SELECT COUNT(*) FROM approvals WHERE conversation_id=? AND status='pending'",
                             approvals._db)
    return {k: v for k, v in out.items() if v}


def check_idle(cid: str) -> None:
    from .. import turns
    run = turns.running(cid)
    if run is not None and not getattr(run, "finished", False):
        raise ApiError(409, "history.turn_running",
                       "ERI is still answering in this chat: wait for the answer, then move it")
    b = _blockers(cid)
    if b:
        raise ApiError(409, "history.move_blocked",
                       "this chat still has work tied to its space (" +
                       ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in sorted(b.items())) +
                       "): finish or remove it first")


# ── the move ────────────────────────────────────────────────────────────────

def _new_meta_and_folders(conv: Dict[str, Any], dest: Dest, now: float):
    """(meta, knowledge_folders) of the chat after the move."""
    meta = dict(conv.get("meta") or {})
    origin = origin_of(conv)
    home = origin is not None and (origin.get("space_id") or None) == dest.space_id
    if home:
        folders = origin.get("knowledge_folders") or None
        meta.pop(ORIGIN, None)
        meta.pop("agent_id", None)
        if origin.get("agent_id"):
            meta["agent_id"] = origin["agent_id"]
        return meta, folders
    if origin is None:
        meta[ORIGIN] = {"space_id": conv.get("space_id") or None, "project_id": conv.get("project_id"),
                        "owner": conv["owner"], "author": conv.get("author"),
                        "visibility": conv.get("visibility"),
                        "knowledge_folders": [f for f in (conv.get("knowledge_folders") or [])
                                              if isinstance(f, dict)],
                        "agent_id": meta.get("agent_id"), "moved_at": now}
    meta.pop("agent_id", None)
    return meta, None


class _Refuse(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def apply_history(cid: str, dest: Dest, person: str, now: Optional[float] = None) -> Dict[str, Any]:
    """The conversation, its per-member state and its memory episodes, in one
    transaction. Returns what changed (`moved` False = already there)."""
    now = now or time.time()
    st = svc.store()
    c = st._connect()               # type: ignore[attr-defined]
    c.row_factory = sqlite3.Row
    try:
        c.execute("BEGIN IMMEDIATE")
        try:
            row = c.execute("SELECT * FROM conversations WHERE id=? AND deleted_at IS NULL", (cid,)).fetchone()
            if row is None:
                raise _Refuse(404, "history.not_found", "conversation not found")
            conv = _decode(row)  # type: ignore[assignment]
            if (conv.get("space_id") or None) == dest.space_id and conv.get("project_id") == dest.project_id \
                    and conv["owner"] == dest.owner:
                c.execute("ROLLBACK")
                return {"moved": False}
            if c.execute("SELECT 1 FROM turn_runs WHERE conversation_id=? AND status='streaming' "
                         "AND updated_at>?", (cid, now - STREAMING_S)).fetchone():
                raise _Refuse(409, "history.turn_running",
                              "ERI is still answering in this chat: wait for the answer, then move it")
            if c.execute("SELECT 1 FROM memory_episodes WHERE conversation_id=? AND status='processing'",
                         (cid,)).fetchone():
                raise _Refuse(409, "history.move_blocked",
                              "ERI is saving the memory of this chat right now: try again in a minute")
            meta, folders = _new_meta_and_folders(conv, dest, now)
            # the person's own pin/archive, wherever they are kept
            if conv.get("space_id"):
                us = c.execute("SELECT pinned, archived FROM conversation_user_state WHERE conversation_id=? "
                               "AND user_id=?", (cid, person)).fetchone()
                pinned, archived = (us["pinned"], us["archived"]) if us else (0, 0)
            else:
                pinned, archived = conv.get("pinned") or 0, conv.get("archived") or 0
            c.execute("DELETE FROM conversation_user_state WHERE conversation_id=?", (cid,))
            if dest.space_id:
                if pinned or archived:
                    c.execute("INSERT INTO conversation_user_state (conversation_id, user_id, pinned, "
                              "archived, updated_at) VALUES (?,?,?,?,?)", (cid, person, pinned, archived, now))
                pinned = archived = 0
            closed = c.execute("UPDATE memory_episodes SET status='moved' WHERE conversation_id=? "
                               "AND status IN ('open','pending')", (cid,)).rowcount
            c.execute("UPDATE conversations SET owner=?, project_id=?, space_id=?, author=?, visibility=?, "
                      "knowledge_folders=?, meta=?, pinned=?, archived=? WHERE id=?",
                      (dest.owner, dest.project_id, dest.space_id, dest.author, dest.visibility,
                       json.dumps(folders) if folders else None, json.dumps(meta, ensure_ascii=False),
                       int(pinned), int(archived), cid))
            c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
    except _Refuse as e:
        raise ApiError(e.status, e.code, e.message)
    finally:
        c.close()
    return {"moved": True, "from": {"space_id": conv.get("space_id") or None, "project_id": conv.get("project_id"),
                                     "owner": conv["owner"]},
            "episodes_closed": closed, "pinned": bool(pinned), "archived": bool(archived)}


def sync_satellites(cid: str, owner: str, space_id: Optional[str]) -> Dict[str, int]:
    """Rows of the other stores that carry the chat's owner/space follow it.
    Fixed values on a fixed conversation id: running it twice changes nothing,
    and it is also run when a move is repeated (a crash between the two halves
    is healed by the next call)."""
    from .. import followups, timers
    from ..artifacts import store as art_store
    from ..feedback import store as fb
    out: Dict[str, int] = {}
    for name, conn_fn, sql, args in (
            ("artifacts", lambda: art_store.store()._conn(),
             "UPDATE artifacts SET owner=?, space_id=? WHERE conversation_id=? AND (owner<>? OR space_id IS NOT ?)",
             (owner, space_id, cid, owner, space_id)),
            ("followups", lambda: followups.store()._conn(),
             "UPDATE followups SET owner=?, space_id=? WHERE conversation_id=? AND (owner<>? OR space_id IS NOT ?)",
             (owner, space_id, cid, owner, space_id)),
            ("timers", lambda: timers.store()._conn(),
             "UPDATE timers SET owner=? WHERE conversation_id=? AND owner<>?", (owner, cid, owner)),
            ("feedback", fb._db,
             "UPDATE feedback SET owner=?, space_id=? WHERE conversation_id=? AND (owner<>? OR space_id IS NOT ?)",
             (owner, space_id, cid, owner, space_id))):
        try:
            c = conn_fn()
            try:
                with c:
                    out[name] = c.execute(sql, args).rowcount
            finally:
                c.close()
        except Exception:  # noqa: BLE001 — the history row is authoritative; the next call heals this
            log.exception("move: %s of chat %s not synced", name, cid)
    return out


async def audit(person: str, cid: str, before: Dict[str, Any], dest: Dest) -> None:
    """One log line, and a row in each work space involved (names and ids only)."""
    log.info("chat moved: conversation=%s person=%s from_space=%s to_space=%s from_project=%s to_project=%s",
             cid, person, before.get("space_id"), dest.space_id, before.get("project_id"), dest.project_id)
    from .. import brain
    for sid in {s for s in (before.get("space_id"), dest.space_id) if s}:
        try:
            await brain.space_audit(sid, person, "chat.move", cid,
                                    {"from_space": before.get("space_id"), "to_space": dest.space_id,
                                     "from_project": before.get("project_id"), "to_project": dest.project_id})
        except Exception:  # noqa: BLE001
            log.warning("move: space audit failed for %s", sid)


async def move(conv: Dict[str, Any], acc: svc.Access, dest: Dest) -> Dict[str, Any]:
    """Run the move; the chat as stored afterwards, with `moved`."""
    cid = conv["id"]
    check_idle(cid)
    res = apply_history(cid, dest, acc.viewer)
    sync_satellites(cid, dest.owner, dest.space_id)
    if res["moved"]:
        await audit(acc.viewer, cid, res["from"], dest)
    new = svc.store().get_conversation(cid) or conv
    out = svc.public_conversation(new, None)
    out["pinned"], out["archived"] = bool(res.get("pinned")), bool(res.get("archived"))
    out["moved"] = res["moved"]
    out["space_id"] = new.get("space_id")
    out["origin"] = public_origin(new)
    return out
