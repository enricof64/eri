# SPDX-License-Identifier: AGPL-3.0-only
"""Moving a project to another space — the mem0-api half (Phase 1 PR 10, SPEC §57).

Design: ``docs/design/spaces-and-work.md`` §2.8 M5, §3.5, §3.7, owner decision 11.

A project moves with everything tagged with it. This module owns what lives
in Postgres:

* the project row (``brain_projects.space_id``; its links ride along, they are
  keyed by the project id);
* the project's memories: ``mem0_memories`` rows of the SOURCE space's scope
  whose ``project`` (or ``metadata.project``) is the project's slug, plus those
  that only carry the slug among their ``tags`` (the «labels»). Moving one
  rewrites **only** ``payload.user_id`` — the scope every search filters on —
  so the target space finds it and the source no longer does; text, vector,
  hash, tags and the project tag are untouched (re-linked by the same slug);
* ``mem_graph_cache.user_id`` of those memories (a derived cache: the graph
  snapshot of each scope is rebuilt from ``mem0_memories`` at its next refresh);
* the project members of a work source (dropped, recorded, restored on the way
  back);
* the **move record** ``brain_project_moves`` (every memory id, the dropped
  members, the counts) and an audit row in BOTH spaces.

brain-assist owns the rest (chat folder, chats, ERI Code sessions, artifacts,
schedules, follow-ups) and drives the operation through the internal route
below, AS the person, in four idempotent phases:

  plan   → permissions, counts, a pending (unfinished) move of the project
  begin  → the record (status ``started``); returns the pending one if any
  apply  → ONE transaction: project, members, memories, graph cache (``pg_done``)
  finish → brain-assist's counts, audit in both spaces (``done``)
  cancel → drops a record that is still ``started`` (nothing was applied)

A crash anywhere is resumed by running the same move again: ``begin`` hands
back the unfinished record, ``apply`` does nothing once ``pg_done``, every
statement selects by the SOURCE scope, so a second run finds nothing left.

Who may move: an owner or admin of the source space AND of the target space
(a personal space's owner is its person). Never anybody else, not even a
server administrator who is not a member.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Mapping, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from brain_core.auth.actor import Actor
from brain_core.scopes import ownership as own
from brain_core.scopes import spaces as sp

MOVERS = (sp.ROLE_OWNER, sp.ROLE_ADMIN)
STATUS_STARTED, STATUS_PG_DONE, STATUS_DONE = "started", "pg_done", "done"
PHASES = ("plan", "begin", "apply", "finish", "cancel")

# ── SQL (shared with tests/pg_move_check.py, which runs it on real Postgres) ──

MOVES_DDL = (
    "CREATE TABLE IF NOT EXISTS brain_project_moves ("
    " id text PRIMARY KEY, project_id text NOT NULL, slug text NOT NULL,"
    " source_space_id text NOT NULL, target_space_id text NOT NULL,"
    " source_scope text NOT NULL, target_scope text NOT NULL,"
    " actor text NOT NULL, status text NOT NULL,"         # started | pg_done | done
    " reverse_of text, plan_id text,"
    " options jsonb NOT NULL DEFAULT '{}', counts jsonb NOT NULL DEFAULT '{}',"
    " record jsonb NOT NULL DEFAULT '{}',"                  # memory ids, dropped members
    " created_at timestamptz NOT NULL DEFAULT now(),"
    " updated_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz)",
    # at most one unfinished move per project: a second «begin» gets the first
    "CREATE UNIQUE INDEX IF NOT EXISTS brain_project_moves_open "
    "ON brain_project_moves (project_id) WHERE status <> 'done'",
)

#: a memory tagged with the project (the indexed key, or the nested metadata
#: some older writers used)
TAGGED = ("(payload->>'project' = %(slug)s OR payload->'metadata'->>'project' = %(slug)s)")
#: a «label»: the slug among the memory's tags, without the project key
LABELLED = ("(jsonb_typeof(payload->'tags') = 'array' AND payload->'tags' ? %(slug)s)")

#: params: slug, scopes (array). One row per (scope, kind).
COUNT_SQL = (
    "SELECT payload->>'user_id', "
    f"CASE WHEN {TAGGED} THEN COALESCE(NULLIF(payload->>'type', ''), 'memory') ELSE 'label' END, "
    "count(*) FROM mem0_memories "
    f"WHERE payload->>'user_id' = ANY(%(scopes)s) AND ({TAGGED} OR {LABELLED}) GROUP BY 1, 2")

#: params: slug, src, dst. Only `user_id` changes (see the module docstring).
MOVE_MEMORIES_SQL = (
    "UPDATE mem0_memories SET payload = jsonb_set(payload, '{user_id}', to_jsonb(%(dst)s::text)) "
    f"WHERE payload->>'user_id' = %(src)s AND ({TAGGED} OR {LABELLED}) RETURNING id::text")

GRAPH_CACHE_SQL = "UPDATE mem_graph_cache SET user_id=%s WHERE memory_id = ANY(%s) AND user_id=%s"


def kind_of(mem_type: str) -> str:
    """The dry run's bucket of a memory: journal entries and coding-journal
    sessions are counted apart from plain memories."""
    if mem_type == "coding_session":
        return "coding_journal"
    if mem_type == "journal":
        return "journal"
    if mem_type == "label":
        return "labels"
    return "memories"


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


# ── Storage ──────────────────────────────────────────────────────────────────

class PgMoveStore:
    """The Postgres side of a move. Every method opens its own connection;
    `apply` is ONE transaction."""

    _COLS = ("id, project_id, slug, source_space_id, target_space_id, source_scope, target_scope, "
             "actor, status, reverse_of, plan_id, options, counts, record, created_at, updated_at, "
             "finished_at")

    def __init__(self, get_pg_conn: Callable[[], Any]):
        self._conn = get_pg_conn
        self._ready = False

    def _ensure(self, cur) -> None:
        if self._ready:
            return
        cur.execute("SELECT to_regclass('public.brain_project_moves') IS NOT NULL")
        r = cur.fetchone()
        if not (r and r[0]):
            for ddl in MOVES_DDL:
                cur.execute(ddl)
        self._ready = True

    def _run(self, fn, write: bool = False):
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                self._ensure(cur)
                out = fn(cur)
            conn.commit()
            return out
        except Exception:
            conn.rollback()
            self._ready = False
            raise
        finally:
            conn.close()

    @classmethod
    def _row(cls, r) -> Dict[str, Any]:
        keys = [k.strip() for k in cls._COLS.split(",")]
        d = dict(zip(keys, r))
        for k in ("options", "counts", "record"):
            if isinstance(d.get(k), str):
                d[k] = json.loads(d[k])
            d[k] = d.get(k) or {}
        for k in ("created_at", "updated_at", "finished_at"):
            d[k] = _iso(d.get(k))
        return d

    def memory_counts(self, slug: str, scopes: List[str]) -> Dict[str, Dict[str, int]]:
        def run(cur):
            cur.execute(COUNT_SQL, {"slug": slug, "scopes": list(scopes)})
            out: Dict[str, Dict[str, int]] = {}
            for scope, mtype, n in cur.fetchall():
                k = kind_of(mtype)
                out.setdefault(scope, {})[k] = out.get(scope, {}).get(k, 0) + int(n)
            return out
        return self._run(run)

    def open_move(self, project_id: str) -> Optional[Dict[str, Any]]:
        def run(cur):
            cur.execute(f"SELECT {self._COLS} FROM brain_project_moves WHERE project_id=%s "
                        "AND status <> 'done'", (project_id,))
            r = cur.fetchone()
            return self._row(r) if r else None
        return self._run(run)

    def last_done(self, project_id: str) -> Optional[Dict[str, Any]]:
        def run(cur):
            cur.execute(f"SELECT {self._COLS} FROM brain_project_moves WHERE project_id=%s "
                        "AND status='done' ORDER BY finished_at DESC, created_at DESC LIMIT 1",
                        (project_id,))
            r = cur.fetchone()
            return self._row(r) if r else None
        return self._run(run)

    def get_move(self, move_id: str) -> Optional[Dict[str, Any]]:
        def run(cur):
            cur.execute(f"SELECT {self._COLS} FROM brain_project_moves WHERE id=%s", (move_id,))
            r = cur.fetchone()
            return self._row(r) if r else None
        return self._run(run)

    def list_moves(self, project_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        def run(cur):
            cur.execute(f"SELECT {self._COLS} FROM brain_project_moves WHERE project_id=%s "
                        "ORDER BY created_at DESC LIMIT %s", (project_id, limit))
            return [self._row(r) for r in cur.fetchall()]
        return self._run(run)

    def begin(self, row: Mapping[str, Any]) -> Dict[str, Any]:
        """Insert the record, or return the project's unfinished one (the
        partial unique index makes the race safe)."""
        def run(cur):
            cur.execute(f"SELECT {self._COLS} FROM brain_project_moves WHERE project_id=%s "
                        "AND status <> 'done'", (row["project_id"],))
            r = cur.fetchone()
            if r:
                return self._row(r)
            cur.execute("INSERT INTO brain_project_moves (id, project_id, slug, source_space_id, "
                        "target_space_id, source_scope, target_scope, actor, status, reverse_of, "
                        "plan_id, options, counts) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                        f"RETURNING {self._COLS}",
                        (row["id"], row["project_id"], row["slug"], row["source_space_id"],
                         row["target_space_id"], row["source_scope"], row["target_scope"],
                         row["actor"], STATUS_STARTED, row.get("reverse_of"), row.get("plan_id"),
                         json.dumps(dict(row.get("options") or {})),
                         json.dumps(dict(row.get("counts") or {}))))
            return self._row(cur.fetchone())
        return self._run(run)

    def apply(self, move_id: str, restore_members: List[Mapping[str, str]]) -> Dict[str, Any]:
        """The Postgres part, in ONE transaction. Does nothing unless the
        record is `started` (so a re-run after a crash is harmless)."""
        def run(cur):
            cur.execute(f"SELECT {self._COLS} FROM brain_project_moves WHERE id=%s FOR UPDATE",
                        (move_id,))
            r = cur.fetchone()
            if not r:
                raise KeyError(move_id)
            mv = self._row(r)
            if mv["status"] != STATUS_STARTED:
                return mv
            pid, dst_sid = mv["project_id"], mv["target_space_id"]
            cur.execute("UPDATE brain_projects SET space_id=%s, updated_at=now() WHERE id=%s",
                        (dst_sid, pid))
            cur.execute("DELETE FROM brain_project_members WHERE project_id=%s RETURNING user_id, role",
                        (pid,))
            dropped = [{"user_id": u, "role": role} for u, role in cur.fetchall()]
            for m in restore_members:
                cur.execute("INSERT INTO brain_project_members (project_id, user_id, role) "
                            "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (pid, m["user_id"], m["role"]))
            cur.execute(MOVE_MEMORIES_SQL, {"slug": mv["slug"], "src": mv["source_scope"],
                                            "dst": mv["target_scope"]})
            ids = sorted(x[0] for x in cur.fetchall())
            cur.execute("SELECT to_regclass('public.mem_graph_cache') IS NOT NULL")
            g = cur.fetchone()
            if ids and g and g[0]:
                cur.execute(GRAPH_CACHE_SQL, (mv["target_scope"], ids, mv["source_scope"]))
            record = {**mv["record"], "memory_ids": ids, "members_dropped": dropped,
                      "members_restored": [dict(m) for m in restore_members]}
            cur.execute("UPDATE brain_project_moves SET status=%s, record=%s, updated_at=now() "
                        f"WHERE id=%s RETURNING {self._COLS}",
                        (STATUS_PG_DONE, json.dumps(record), move_id))
            return self._row(cur.fetchone())
        return self._run(run)

    def cancel(self, move_id: str) -> bool:
        """Drop a record nothing was applied for (status `started`)."""
        def run(cur):
            cur.execute("DELETE FROM brain_project_moves WHERE id=%s AND status=%s",
                        (move_id, STATUS_STARTED))
            return cur.rowcount
        return bool(self._run(run))

    def finish(self, move_id: str, assist: Mapping[str, Any]) -> Dict[str, Any]:
        def run(cur):
            cur.execute(f"SELECT {self._COLS} FROM brain_project_moves WHERE id=%s FOR UPDATE",
                        (move_id,))
            r = cur.fetchone()
            if not r:
                raise KeyError(move_id)
            mv = self._row(r)
            if mv["status"] != STATUS_PG_DONE:
                return mv
            record = {**mv["record"], "assist": dict(assist or {})}
            cur.execute("UPDATE brain_project_moves SET status=%s, record=%s, updated_at=now(), "
                        f"finished_at=now() WHERE id=%s RETURNING {self._COLS}",
                        (STATUS_DONE, json.dumps(record, default=str), move_id))
            return self._row(cur.fetchone())
        return self._run(run)


# ── Request body ─────────────────────────────────────────────────────────────

class MoveBody(BaseModel):
    target_space_id: str = Field(min_length=3, max_length=80)
    phase: str = "plan"
    move_id: Optional[str] = Field(default=None, max_length=40)
    plan_id: Optional[str] = Field(default=None, max_length=80)
    options: Dict[str, Any] = Field(default_factory=dict)
    #: brain-assist's counts, stored with the record at `finish` (numbers only)
    assist: Dict[str, Any] = Field(default_factory=dict)


def _clip_counts(d: Mapping[str, Any]) -> Dict[str, Any]:
    """Numbers (and nested numbers) only: the record and the audit carry
    names and counts, never content."""
    out: Dict[str, Any] = {}
    for k, v in list((d or {}).items())[:40]:
        k = str(k)[:40]
        if isinstance(v, bool) or isinstance(v, (int, float)):
            out[k] = v
        elif isinstance(v, Mapping):
            out[k] = {str(a)[:40]: b for a, b in list(v.items())[:40]
                      if isinstance(b, (int, float)) and not isinstance(b, bool)}
    return out


# ── The router ───────────────────────────────────────────────────────────────

def make_router(*, get_store: Callable[[], Any], get_move_store: Callable[[], Any],
                get_registry: Callable[[], Mapping[str, Any]], spaces_router,
                require_service, refresh: Callable[[], None] = lambda: None,
                new_id: Callable[[], str] = lambda: "mv_" + sp.new_ulid(),
                ticket_count: Optional[Callable[[str], int]] = None) -> APIRouter:
    """`get_store()`: the PgSpaceStore (projects, members, audit);
    `get_move_store()`: PgMoveStore (tests: in-memory doubles of both).
    `ticket_count(project_id)` (SPEC §59): the plan counts the project's
    tickets, which ride with it (their space is the project's)."""
    router = APIRouter()
    load = spaces_router.load_space

    def users() -> Mapping[str, Any]:
        return (get_registry() or {}).get("users") or {}

    def as_person(as_user: str) -> Actor:
        uid = (as_user or "").strip().lower()
        d = users().get(uid) or {}
        if not d.get("active") or (d.get("kind") or "human") != own.KIND_HUMAN:
            raise _err(422, "move.bad_person", "as_user must be an active person")
        return Actor(user_id=uid, is_admin=False, via="service-as-user", scopes=[uid])

    def mover_in(space_id: str, act: Actor):
        """(space, membership): 404 for a non-member (no oracle), 403 for a
        member who is not an owner or admin there."""
        s, ms = load(space_id, act)
        if ms is None or ms.role not in MOVERS or ms.project_scoped:
            raise _err(403, "move.forbidden",
                       "moving a project needs an owner or admin of both spaces")
        return s, ms

    def target_members(s: Mapping[str, Any], act: Actor) -> List[str]:
        """Who can reach a project of `s` once it is there: its person for a
        personal space; the whole-space members of a work space (a
        project-scoped member is not invited to a project that just arrived)."""
        if s["kind"] != sp.SPACE_WORK:
            return [act.user_id]
        return sorted(m["user_id"] for m in get_store().members(s["id"])
                      if (m.get("project_scope") or "all") == sp.PROJECT_SCOPE_ALL)

    def space_info(s: Mapping[str, Any], ms) -> Dict[str, Any]:
        return {"id": s["id"], "kind": s["kind"], "name": s.get("name") or "",
                "scope_id": s["scope_id"], "role": ms.role if ms is not None else None}

    def project_of(space_id: str, pid: str) -> Dict[str, Any]:
        p = get_store().get_project(space_id, pid)
        if not p:
            raise _err(404, "project.not_found", "project not found")
        return p

    def other_scopes(s: Mapping[str, Any], act: Actor) -> List[str]:
        """Scopes the SOURCE space also reads but that never move: a
        household group, an agent scope (counted as «left behind»)."""
        if s["kind"] == sp.SPACE_WORK:
            return [own.work_agent_scope(s["scope_id"])]
        reg = get_registry() or {}
        out = [g for g in (reg.get("groups") or {}).get(act.user_id, [])]
        out += [u for u, d in users().items()
                if (d.get("kind") or "") == own.KIND_AGENT and d.get("owner_id") == act.user_id]
        return sorted(set(x for x in out if x and x != s["scope_id"]))

    def plan(space_id: str, pid: str, req: MoveBody, act: Actor) -> Dict[str, Any]:
        mstore = get_move_store()
        pending = mstore.open_move(pid)
        if pending is not None:
            # A move that did not finish: its own spaces, whatever the path says.
            src_id, dst_id = pending["source_space_id"], pending["target_space_id"]
            if req.target_space_id not in (dst_id, src_id):
                raise _err(409, "move.in_progress", "this project has a move to finish first")
        else:
            src_id, dst_id = space_id, req.target_space_id
        src, src_ms = mover_in(src_id, act)
        if not sp.is_personal_space_id(dst_id) and not sp.is_work_space_id(dst_id):
            raise _err(404, "space.not_found", "space not found")
        dst, dst_ms = mover_in(dst_id, act)
        if src["id"] == dst["id"]:
            raise _err(422, "move.same_space", "the project is already in that space")
        p = get_store().get_project(dst["id"] if pending and pending["status"] != STATUS_STARTED
                                    else src["id"], pid)
        if not p:
            raise _err(404, "project.not_found", "project not found")
        if pending is None:
            if get_store().project_slug_taken(dst["id"], p["slug"], p["id"]):
                raise _err(409, "project.slug_taken",
                           f"the target space already has a project '{p['slug']}'")
            if p.get("key") and get_store().project_key_taken(dst["id"], p["key"], p["id"]):
                raise _err(409, "project.key_taken",
                           f"the target space already uses the key '{p['key']}'")
        mem = mstore.memory_counts(p["slug"], [src["scope_id"], *other_scopes(src, act)])
        moving = mem.get(src["scope_id"], {})
        left = {k: v for scope, d in mem.items() if scope != src["scope_id"] for k, v in d.items()}
        links = get_store().links(p["id"])
        counts = {"memories": moving.get("memories", 0), "journal": moving.get("journal", 0),
                  "coding_journal": moving.get("coding_journal", 0),
                  "labels": moving.get("labels", 0),
                  "links": len(links), "repo_links": sum(1 for lk in links if lk["kind"] == "repo"),
                  "legacy_registry": 1 if p.get("legacy_slug") else 0,
                  "project_members": len(get_store().project_members(p["id"])),
                  # SPEC §59: tickets move with the project row; into a
                  # personal space they are kept but hidden (work only)
                  "tickets": int(ticket_count(p["id"])) if ticket_count is not None else 0,
                  "left_behind": sum(left.values())}
        last = mstore.last_done(pid)
        reverses = (last["id"] if last and last["source_space_id"] == dst["id"]
                    and last["target_space_id"] == src["id"] else None)
        return {"project": {k: p.get(k) for k in ("id", "slug", "name", "key", "legacy_slug")},
                "links": links,
                "source": space_info(src, src_ms), "target": space_info(dst, dst_ms),
                "target_members": target_members(dst, act),
                "counts": counts, "reverses": reverses,
                "pending": ({k: pending[k] for k in ("id", "status", "source_space_id",
                                                     "target_space_id", "plan_id", "options")}
                            if pending else None)}

    def audit_both(mv: Mapping[str, Any], act: Actor) -> None:
        detail = {"move_id": mv["id"], "slug": mv["slug"], **_clip_counts(mv.get("counts") or {})}
        for sid, action, other in ((mv["source_space_id"], "project.move.out", mv["target_space_id"]),
                                   (mv["target_space_id"], "project.move.in", mv["source_space_id"])):
            try:
                get_store().audit(sid, act.user_id, "brain-assist", action, mv["project_id"],
                                  {**detail, "other_space": other})
            except Exception as e:  # noqa: BLE001 — the move is done; the audit never undoes it
                print(f"move audit: write failed ({type(e).__name__})")

    @router.post("/v1/internal/spaces/{space_id}/projects/{project_id}/move")
    def internal_move(space_id: str, project_id: str, req: MoveBody, as_user: str = Query(...),
                      _svc=Depends(require_service)):
        """The four phases (module docstring). Always AS the person: the
        service credential vouches for `as_user`, the rules are theirs."""
        act = as_person(as_user)
        if req.phase not in PHASES:
            raise _err(422, "move.bad_phase", "phase: plan, begin, apply, finish or cancel")
        pl = plan(space_id, project_id, req, act)
        if req.phase == "plan":
            return pl
        mstore = get_move_store()
        if req.phase == "begin":
            if pl["target"]["kind"] == sp.SPACE_PERSONAL:
                # brain_projects.space_id references brain_spaces: the person's
                # row exists since the 0006 backfill; make sure of it anyway
                get_store().ensure_personal(act.user_id)
            if pl["pending"] is not None:
                mv = mstore.get_move(pl["pending"]["id"])
            else:
                mv = mstore.begin({
                    "id": new_id(), "project_id": project_id, "slug": pl["project"]["slug"],
                    "source_space_id": pl["source"]["id"], "target_space_id": pl["target"]["id"],
                    "source_scope": pl["source"]["scope_id"], "target_scope": pl["target"]["scope_id"],
                    "actor": act.user_id, "reverse_of": pl["reverses"], "plan_id": req.plan_id,
                    "options": _clip_counts(req.options), "counts": _clip_counts(pl["counts"])})
            return {**pl, "move": mv}
        mv = mstore.get_move(str(req.move_id or ""))
        if not mv or mv["project_id"] != project_id or (pl["pending"] or {}).get("id") != mv["id"]:
            raise _err(409, "move.not_pending", "no unfinished move with that id for this project")
        if req.phase == "cancel":
            if mv["status"] != STATUS_STARTED or not mstore.cancel(mv["id"]):
                raise _err(409, "move.not_cancellable", "only a move nothing was applied for")
            return {**pl, "move": {**mv, "status": "cancelled"}}
        if req.phase == "apply":
            restore: List[Dict[str, str]] = []
            if mv.get("reverse_of"):
                # The way back: the project members the forward move dropped,
                # if they can still reach the project here.
                back = mstore.get_move(mv["reverse_of"]) or {}
                dst = get_store().get_space(mv["target_space_id"]) or {}
                if dst.get("kind") == sp.SPACE_WORK:
                    sel = {m["user_id"] for m in get_store().members(dst["id"])
                           if m.get("project_scope") == sp.PROJECT_SCOPE_SELECTED}
                    restore = [m for m in (back.get("record") or {}).get("members_dropped") or []
                               if m.get("user_id") in sel]
            mv = mstore.apply(mv["id"], restore)
            refresh()
            return {**pl, "move": mv}
        # finish
        if mv["status"] == STATUS_STARTED:
            raise _err(409, "move.not_applied", "apply the move before finishing it")
        was = mv["status"]
        mv = mstore.finish(mv["id"], _clip_counts(req.assist))
        if was == STATUS_PG_DONE:
            audit_both({**mv, "counts": {**(mv.get("counts") or {}), **_clip_counts(req.assist)}}, act)
        refresh()
        return {**pl, "move": mv}

    @router.get("/v1/internal/spaces/{space_id}/projects/{project_id}/moves")
    def internal_moves(space_id: str, project_id: str, as_user: str = Query(...),
                       _svc=Depends(require_service)):
        """The project's move record, newest first (owners/admins of the
        space the project is in now)."""
        act = as_person(as_user)
        mover_in(space_id, act)
        project_of(space_id, project_id)
        rows = get_move_store().list_moves(project_id)
        return {"moves": [{k: m.get(k) for k in ("id", "status", "source_space_id", "target_space_id",
                                                 "actor", "reverse_of", "counts", "created_at",
                                                 "finished_at")} for m in rows]}

    return router
