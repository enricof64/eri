# SPDX-License-Identifier: AGPL-3.0-only
"""The `code_sessions` table: schema, row access, who sees/drives a session, the principal stored with it."""
from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import replace
from typing import Any, Dict, List, Optional

from ..auth import Principal
from ..errors import ApiError
from .access import cfg


ACTIVE = ("queued", "running", "waiting_approval")


CLOSED = ("finished", "discarded", "denied", "deleted")


# keys of the `approvals` map that are not runner request ids: the phone
# approval that starts a direct session, the draft PR, the new-repo publish,
# host access
SESSION_APPROVALS = ("start", "pr", "publish", "host_access")


# ── store ───────────────────────────────────────────────────────────────────

_SCHEMA = """CREATE TABLE IF NOT EXISTS code_sessions (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, principal TEXT NOT NULL, conversation_id TEXT,
  mode TEXT NOT NULL, path TEXT, title TEXT, model TEXT, planner_model TEXT, status TEXT NOT NULL,
  created REAL NOT NULL, updated REAL NOT NULL, last_seq INTEGER NOT NULL DEFAULT 0,
  approvals TEXT NOT NULL DEFAULT '{}', start_request TEXT, pr_url TEXT, branch TEXT)"""


# P3 columns, added to older stores on open
_COLUMNS = {"summary": "TEXT", "paid": "INTEGER NOT NULL DEFAULT 0", "paid_recorded": "TEXT",
            # session modes (SPEC §25.16)
            "session_mode": "TEXT NOT NULL DEFAULT 'classic'", "code_mode": "TEXT NOT NULL DEFAULT 'classic'", "plan_state": "TEXT",
            # SPEC §28.5: created without a task — {mode, path, graph_repo} for the
            # project context of its first message; NULL once that message is sent
            "first_context": "TEXT",
            # SPEC §54.5: the WORK space, brain project and ticket of a session
            # (NULL = personal, as before). ERI Code itself stays the owner's
            # in the personal space until Phase 1 PR 8 opens it to spaces.
            "space_id": "TEXT", "project_id": "TEXT", "ticket_id": "TEXT",
            # SPEC §55: the PERSON who started a work session, its visibility
            # (`project` | `private`), who drove its latest run (approvals and
            # pushes go there) and the project's slug (its coding journal)
            "author": "TEXT", "visibility": "TEXT", "driver": "TEXT", "project_slug": "TEXT",
            # PR status cache: compact JSON {number,url,state,draft,merged,mergeable_state,ci:{state,total,passed,failed,pending},merge_ready,checked_at}
            "pr_status": "TEXT",
            # SPEC §147: artifacts sent to the session with «Manda a ERI Code» (JSON list of ids),
            # readable by its read_artifact tool while the person may see them
            "artifacts": "TEXT",
            # SPEC §193: the advisor — the API model the person picked, and whether it is on (the model stays
            # chosen while it is off, so turning it back on is one tap)
            "advisor_model": "TEXT", "advisor_on": "INTEGER NOT NULL DEFAULT 0"}


def _db() -> sqlite3.Connection:
    path = cfg()["store"]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    c.execute(_SCHEMA)
    have = {r["name"] for r in c.execute("PRAGMA table_info(code_sessions)").fetchall()}
    for col, decl in _COLUMNS.items():
        if col not in have:
            c.execute(f"ALTER TABLE code_sessions ADD COLUMN {col} {decl}")
    # Migration: map old session_mode to code_mode
    if "code_mode" in have:
        with c:
            c.execute("UPDATE code_sessions SET code_mode='semi_auto' WHERE session_mode='auto' AND code_mode='classic'")
            c.execute("UPDATE code_sessions SET code_mode='plan' WHERE session_mode IN ('plan','task') AND code_mode='classic'")
    return c


def _q(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = _db()
    try:
        with c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def row(sid: str) -> Optional[Dict[str, Any]]:
    r = _q("SELECT * FROM code_sessions WHERE id=?", (sid,))
    return r[0] if r else None


def update(sid: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    _q(f"UPDATE code_sessions SET {cols} WHERE id=?", (*fields.values(), sid))


def sees(r: Optional[Dict[str, Any]], p: Principal) -> bool:
    """May `p` see (and so continue and act in) this session? Personal: its
    owner, as before. Work space (SPEC §55, the chat rule of §54.2): a
    `project` session every member with ERI Code in its project, a `private`
    one its author only."""
    from .. import spaces
    if r is None or r["owner"] != p.user_id or r["status"] == "deleted":
        return False
    sp = getattr(p, "space", None)
    if (r.get("space_id") or None) != (sp.id if sp is not None else None):
        return False
    if sp is None:
        return True
    if not sp.code_in(r.get("project_id")):
        return False
    return r.get("visibility") != "private" or r.get("author") == spaces.person(p)


def owned(sid: str, p: Principal) -> Dict[str, Any]:
    if sid.startswith("cli-"):
        # a mirrored `eri` CLI session (cli_sync.py): read-only, nothing to drive (no runner behind it)
        raise ApiError(409, "code.read_only", "this session runs in a terminal and is mirrored read-only")
    r = row(sid)
    if not sees(r, p):
        raise ApiError(404, "code.not_found", "no such Code session")
    return r  # type: ignore[return-value]


def can_manage(r: Dict[str, Any], p: Principal) -> bool:
    """Delete it, change its visibility: its author or an owner/admin of the
    space (personal: the owner, as before)."""
    from .. import spaces
    if getattr(p, "space", None) is None:
        return True
    return spaces.manager(p) or r.get("author") in (None, "", spaces.person(p))


def drive(r: Dict[str, Any], p: Principal) -> None:
    """A member sent a message / resumed / reviewed: the next run's approvals
    and pushes go to them (SPEC §55)."""
    from .. import spaces
    if r.get("space_id"):
        who = spaces.person(p)
        if who and who != r.get("driver"):
            update(r["id"], driver=who)
            r["driver"] = who


def driver_fields(r: Dict[str, Any], p: Optional[Principal]) -> Dict[str, Any]:
    """SPEC §143: the runner's view of who drives a work session and whether
    they are an owner/admin of the space (the server tools on request)."""
    from .. import spaces
    if p is None or not r.get("space_id") or getattr(p, "space", None) is None:
        return {}
    who = spaces.person(p)
    return {"driver": who, "driver_manager": spaces.manager(p)} if who else {}


def payer(r: Dict[str, Any]) -> str:
    """Whose paid-model spend a session is (the person, in a work space)."""
    return r.get("author") or r["owner"]


GONE = ("space.member_gone", "code.permission_gone")


async def acting(r: Dict[str, Any]) -> Principal:
    """The principal later work of the session runs as. Personal: the stored
    one. Work space: the person who drove the latest run, in the space, with
    the membership asked to mem0-api NOW (SPEC §55): `space.member_gone` once
    they left, `code.permission_gone` once they cannot use ERI Code in the
    project any more."""
    from .. import spaces
    p = principal_of(r)
    if not r.get("space_id"):
        return p
    who = r.get("driver") or r.get("author") or p.speaker
    p = await spaces.recheck(replace(p, speaker=who))
    if not p.space.code_in(r.get("project_id")):
        raise ApiError(403, "code.permission_gone", "no longer allowed to use ERI Code in this project")
    return p


def _conversation_live(r: Dict[str, Any]) -> bool:
    """SPEC §74: a session whose chat is in the trash (or purged) is not listed; restoring the chat brings it back."""
    cid = r.get("conversation_id")
    if not cid:
        return True
    from ..history import service as history
    try:
        return history.store().get_conversation(cid) is not None
    except Exception:  # noqa: BLE001 - the history never hides a session by mistake
        return True


def list_visible(p: Principal, status: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    """The sessions `p` sees in the active space (personal: `list_rows`)."""
    from .. import spaces
    sid = spaces.space_id(p)
    if sid is None:
        return [r for r in list_rows(p.user_id, status, 1000, None) if _conversation_live(r)][:limit]
    return [r for r in list_rows(p.user_id, status, 1000, sid) if sees(r, p) and _conversation_live(r)][:limit]


def _principal_json(p: Principal) -> str:
    from .. import spaces
    return json.dumps({"user_id": p.user_id, "scopes": list(p.scopes), "token_name": p.token_name,
                       "declared_scope": p.declared_scope, "unrestricted": p.unrestricted,
                       "display_name": p.display_name, **spaces.dump(p)})


def principal_of(r: Dict[str, Any]) -> Principal:
    from .. import spaces
    d = json.loads(r["principal"])
    p = Principal(d["user_id"], tuple(d["scopes"]), d["token_name"], d.get("declared_scope", ""),
                  bool(d.get("unrestricted")), d.get("display_name", ""))
    return spaces.stub(p, d)


def insert(sid: str, p: Principal, mode: str, path: str, title: str, model: str,
           planner: Optional[str], status: str, conversation_id: Optional[str],
           start_request: Optional[Dict[str, Any]] = None, branch: Optional[str] = None,
           paid: bool = False, session_mode: str = "classic", code_mode: str = "classic",
           project: Optional[Dict[str, Any]] = None, visibility: Optional[str] = None) -> None:
    now = time.time()
    _q("INSERT INTO code_sessions (id, owner, principal, conversation_id, mode, path, title, model, "
       "planner_model, status, created, updated, start_request, branch, paid, session_mode, code_mode) "
       "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
       (sid, p.user_id, _principal_json(p), conversation_id, mode, path, title, model, planner, status,
        now, now, json.dumps(start_request) if start_request else None, branch, 1 if paid else 0,
        session_mode, code_mode))
    from .. import spaces
    if spaces.space_id(p):
        who = spaces.person(p)
        update(sid, space_id=spaces.space_id(p), author=who, driver=who,
               visibility=visibility or "project",
               **({"project_id": project["id"], "project_slug": project.get("slug") or None}
                  if project else {}))


def list_rows(owner: str, status: Optional[str] = None, limit: int = 50,
              space_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Sessions of `owner` in the personal space (`space_id` None, as before)
    or in one work space (SPEC §54.5)."""
    sw, sa = ("space_id IS NULL", ()) if space_id is None else ("space_id=?", (space_id,))
    if status:
        return _q(f"SELECT * FROM code_sessions WHERE owner=? AND {sw} AND status=? "
                  "ORDER BY updated DESC LIMIT ?", (owner, *sa, status, limit))
    return _q(f"SELECT * FROM code_sessions WHERE owner=? AND {sw} AND status<>'deleted' "
              "ORDER BY updated DESC LIMIT ?", (owner, *sa, limit))
