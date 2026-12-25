# SPDX-License-Identifier: MPL-2.0
"""Native tickets of work-space projects — eri-brain-api (Second Brain Work Phase 2 PR 1, SPEC §58).

Design: ``docs/design/work-phase2.md`` §2–§5; decision record ADR 0003. The
pure rules live in ``brain_core.scopes.tickets`` (fields, workflow, keys) and
``brain_core.scopes.spaces`` (capabilities); this module stores and serves.

Routes (errors carry ``X-Error-Code``):

  GET    /v1/spaces/{sid}/tickets                          list (filters, keyset cursor)
  POST   /v1/spaces/{sid}/projects/{pid}/tickets           create (Idempotency-Key)
  GET    /v1/spaces/{sid}/tickets/{ref}                    one ticket + comments + links
  PATCH  /v1/spaces/{sid}/tickets/{ref}                    edit (If-Match: <version>)
  DELETE /v1/spaces/{sid}/tickets/{ref}                    delete (owner/admin)
  POST   /v1/spaces/{sid}/tickets/{ref}/transition         change status
  GET    /v1/spaces/{sid}/tickets/{ref}/comments           comments
  POST   /v1/spaces/{sid}/tickets/{ref}/comments           add a comment
  PATCH  /v1/spaces/{sid}/tickets/{ref}/comments/{cid}     edit own comment
  DELETE /v1/spaces/{sid}/tickets/{ref}/comments/{cid}     own, or any for owner/admin
  GET    /v1/spaces/{sid}/tickets/{ref}/links              links
  POST   /v1/spaces/{sid}/tickets/{ref}/links              add a link
  DELETE /v1/spaces/{sid}/tickets/{ref}/links?kind=&ref=   remove a link
  GET    /v1/spaces/{sid}/tickets/{ref}/events             timeline
  GET    /v1/spaces/{sid}/projects/{pid}/workflow          statuses (default or custom)
  PUT    /v1/spaces/{sid}/projects/{pid}/workflow          customise (owner/admin)
  GET    /v1/spaces/{sid}/projects/{pid}/labels            label catalogue
  PUT    /v1/spaces/{sid}/projects/{pid}/labels/{name}     create, recolour, rename
  DELETE /v1/spaces/{sid}/projects/{pid}/labels/{name}     delete (removed from tickets)

  GET    /v1/spaces/{sid}/tickets/feed?after=&wait=        events after a seq (long-poll ≤ 25 s)
  GET    /v1/me/work                                       the caller's open work, every work space

  The 30-day trash (SPEC §74): DELETE of a ticket or a comment moves it there.
  GET    /v1/spaces/{sid}/trash?project=                   what the caller may restore
  POST   /v1/spaces/{sid}/trash/{id}/restore               put a ticket / comment back
  DELETE /v1/spaces/{sid}/trash/{id}                       delete it forever
  DELETE /v1/spaces/{sid}/trash?project=                   «Svuota cestino» (what the caller may purge)
  POST   /v1/internal/trash/purge {days?}                  the daily purge (service only)

``{ref}`` is a ticket id (``tk_…``) or a key (``ACME-12``).

For brain-assist (SPEC §59), service credential only: the same routes under
``/v1/internal/…?as_user=<person>&via=eri`` (the person's rules, unchanged),
and ``GET /v1/internal/tickets/events?after=`` (every work space, for the
notifications).

Rules, in the order they apply:

* ``SPACES_ENABLED`` off → 404 ``spaces.disabled`` on every route (nothing
  else changes: these routes did not exist before);
* a token bound to another space → 403 ``space.token_bound``;
* not a member (administrators included) → 404 ``space.not_found``;
* a personal space works like any other (since the fence-removal plan; it used
  to answer 422 ``tickets.work_only``): its owner is its only member;
* a project or ticket the caller cannot read (another project for a
  project-scoped member, another space) → 404 ``project.not_found`` /
  ``tickets.not_found``; a readable one without the capability → 403.

The space of a ticket is its project's: every query filters on
``brain_projects.space_id`` of the URL's space, so a ticket of another space is
never found, not even by id.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from brain_core.auth.actor import Actor
from brain_core.scopes import ownership as own
from brain_core.scopes import spaces as sp
from brain_core.scopes import assignments as asg
from brain_core.scopes import tickets as tk

# The implementation is split by responsibility into the `ticketing` package
# (common, schema, rows, models, store_*, store); this module keeps the HTTP routes and
# re-exports every name other modules and tests use, so `import tickets` is unchanged.
from ticketing.common import (  # noqa: F401
    OUTBOX,
    TRASH,
    TRASH_VERSION,
    TRASH_RETENTION_DEFAULT,
    GOALS,
    GOALS_VERSION,
    BOARD,
    BOARD_VERSION,
    QUARANTINE,
    QUARANTINE_VERSION,
    trash_retention_days,
    _live,
    _flag,
    _err,
    _from,
    _iso,
    clean_goal_title,
    clean_goal_description,
    clean_goal_status,
)
from ticketing.schema import (  # noqa: F401
    MIGRATION_VERSION,
    TABLES,
    migration_path,
    _SCHEMA_PROBE,
    ensure_tickets_tables,
    _TRASH_PROBE,
    ensure_trash_columns,
    _GOALS_PROBE,
    ensure_goals_schema,
    ensure_board_schema,
    ensure_quarantine_columns,
)
from ticketing.rows import (  # noqa: F401
    TICKET_FIELDS,
    WRITABLE,
    BOARD_WRITABLE,
    _select,
    _ticket,
    _COMMENT_COLS,
    _comment,
)
from ticketing.models import (  # noqa: F401
    TicketCreate,
    TicketPatch,
    GoalCreate,
    GoalPatch,
    TransitionBody,
    CommentBody,
    LinkBody,
    StatusBody,
    WorkflowBody,
    AttachmentBody,
    HandoffBody,
    ReportBody,
    LabelBody,
    _enc_cursor,
    _dec_cursor,
    _version,
    _SECRETISH,
    MAX_ATTACHMENTS,
    _ATT_ID_RE,
    _SHA_RE,
    FEED_MAX_WAIT_S,
    FEED_POLL_S,
    WORK_LIST_MAX,
    DUE_SOON_DAYS,
    _VIA_RE,
    KnownAttachments,
    PurgeBody,
)
from ticketing.store import PgTicketStore  # noqa: F401


import spaces as _sp_api


# ── The router ───────────────────────────────────────────────────────────────

QUARANTINED_MSG = "quarantined external ticket, approve it in the dashboard"


def _register_helpers(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes/helpers of make_router(): ticket-service helpers shared by every area. Names come from `ns` (see make_router)."""
    env, get_space_store, get_store, internal, load_space = ns.env, ns.get_space_store, ns.get_store, ns.internal, ns.load_space
    def enabled() -> bool:
        return sp.spaces_enabled(os.environ if env is None else env)

    def ensure(ms, cap: str, pid: Optional[str] = None) -> None:
        try:
            sp.ensure(ms, cap, pid)
        except sp.SpaceError as e:
            raise _from(e)

    def via(act) -> str:
        return getattr(act, "via", "") or ""

    def handoff_on() -> bool:
        return _flag(os.environ if env is None else env, "AGENT_HANDOFF_RECORD")

    def ev(act, kind: str, diff: Optional[Mapping[str, Any]] = None, **extra) -> Dict[str, Any]:
        # SPEC §69: `bound` = a space-bound (agent) token — its comments wait for a person
        bound = {"bound": True} if getattr(act, "bound_space", "") else {}
        return {"actor": act.user_id, "via": via(act), "kind": kind, "diff": dict(diff or {}),
                **bound, **extra}

    # -- who, where ---------------------------------------------------------------------
    def load(space_id: str, act) -> Tuple[Dict[str, Any], sp.Membership]:
        if not enabled():
            raise _err(404, "spaces.disabled", "spaces are not enabled on this server")
        bound = getattr(act, "bound_space", "") or ""
        if bound and bound != str(space_id or ""):
            raise _err(403, "space.token_bound", "this token is bound to another space")
        s, ms = load_space(space_id, act)
        # Fence-removal plan: tickets are no longer a work-only feature. The
        # personal space works like any space (its only member is its owner);
        # `load_space` already 404s everybody else. A project's tickets are
        # exactly as visible as the project.
        return s, ms

    def project(s, ms, pid: str) -> Dict[str, Any]:
        p = get_space_store().get_project(s["id"], str(pid or ""))
        if not p or not sp.can(ms, sp.C_PROJECTS_READ, p["id"]) \
                or not sp.can(ms, sp.C_TICKETS_READ, p["id"]):
            raise _err(404, "project.not_found", "project not found")
        return p

    def readable_projects(s, ms) -> Optional[List[str]]:
        """None = every project of the space (whole-space roles)."""
        if not ms.project_scoped:
            return None
        return sorted(p for p in ms.projects if sp.can(ms, sp.C_TICKETS_READ, p))

    #: who may read a quarantined item: a person at the web door — never an agent: not the internal
    #: router (brain-assist acts AS the person, for ERI, the tools and the MCP agents), not a
    #: space-bound token, not an MCP token.
    REVIEW_VIA = ("oidc", "lan", "app-login")

    def may_review(act) -> bool:
        return (not internal) and not getattr(act, "bound_space", "") and via(act) in REVIEW_VIA

    def ticket(s, ms, ref: str, act=None) -> Dict[str, Any]:
        try:
            r = tk.parse_ref(ref)
        except tk.TicketError as e:
            raise _from(e)
        st = get_store()
        t = None
        if r.kind == "id":
            t = st.get_ticket(s["id"], r.value)
        elif r.kind == "key":
            t = st.get_ticket_by_key(s["id"], r.project_key, r.number)
        if not t or not sp.can(ms, sp.C_TICKETS_READ, t["project_id"]):
            raise _err(404, "tickets.not_found", "ticket not found")
        if t.get("quarantine") and (act is None or not may_review(act)):
            # held external tracker text: an agent neither reads nor writes it (0043)
            raise _err(403, "tickets.quarantined", QUARANTINED_MSG)
        return t

    def check_assignee(s, pid: str, value: Any, act) -> Optional[str]:
        u = str(value or "").strip().lower()
        if not u:
            return None
        if tk.is_crew_actor(u):
            # SPEC §854.5: a crew is assigned by brain-assist when it starts the crew, like ERI
            if not internal or not via(act).startswith("eri"):
                raise _err(422, "tickets.crew_by_action", "a crew is assigned by starting it, not by a plain edit")
            return u
        if u == tk.ERI_ACTOR:
            # SPEC §85: ERI is assigned by brain-assist when it starts working
            # («Fai lavorare ERI»), never by a plain edit
            if not internal or not via(act).startswith("eri"):
                raise _err(422, "tickets.eri_by_action",
                           "ERI is assigned with «Fai lavorare ERI», which starts its session")
            return u
        if u == "me":
            u = act.user_id
        m = get_space_store().member(s["id"], u)
        if not m:
            raise _err(422, "tickets.bad_assignee", "the assignee must be a member of the space")
        mm = _sp_api._membership(s, m)
        if mm.expired() or not sp.can(mm, sp.C_TICKETS_READ, pid):
            raise _err(422, "tickets.bad_assignee", "the assignee cannot see this project")
        return u

    def check_parent(s, ms, pid: str, parent: Any, self_id: Optional[str] = None) -> Optional[str]:
        v = str(parent or "").strip()
        if not v:
            return None
        st = get_store()
        seen = {self_id} if self_id else set()
        cur, depth = v, 0
        while cur:
            if cur in seen or depth > 20:
                raise _err(422, "tickets.bad_parent", "a ticket cannot be its own ancestor")
            seen.add(cur)
            t = st.get_ticket(s["id"], cur) if tk.is_ticket_id(cur) else None
            if not t or t["project_id"] != pid:
                raise _err(422, "tickets.bad_parent", "the parent must be a ticket of the same project")
            cur, depth = t.get("parent_id"), depth + 1
        return v

    def check_goal(pid: str, value: Any) -> Optional[str]:
        """Validate a goal_id: None/"" clears, GOALS off and a value → error,
        must be a goal of the same project else error."""
        if not GOALS["on"] and value:
            raise _err(422, "goals.unavailable", "goals are not available on this server")
        v = str(value or "").strip()
        if not v:
            return None
        st = get_store()
        g = st.get_goal(pid, v)
        if not g:
            raise _err(422, "tickets.bad_goal", "the goal must exist in this project")
        return v

    def view(t: Mapping[str, Any]) -> Dict[str, Any]:
        out = {k: t.get(k) for k in TICKET_FIELDS}
        out["key"] = tk.ticket_key(t.get("project_key"), t["number"])
        out["space_id"] = t.get("space_id")
        out["project"] = {"id": t["project_id"], "key": t.get("project_key"),
                          "slug": t.get("project_slug")}
        if GOALS["on"]:
            out["goal_id"] = t.get("goal_id")
        else:
            out.pop("goal_id", None)
        if BOARD["on"]:                                    # SPEC §778.3
            out["rank"] = t.get("rank")
        if QUARANTINE["on"]:
            out["quarantine"] = t.get("quarantine")
        return out

    def comment_view(c: Mapping[str, Any], act) -> Dict[str, Any]:
        return {**c, "mine": c.get("author") == act.user_id}

    def full(s, ms, t: Mapping[str, Any], act) -> Dict[str, Any]:
        st = get_store()
        pid = t["project_id"]
        out = {**view(t),
                "comments": [comment_view(c, act) for c in st.comments(
                    t["id"], "show" if may_review(act) else "hide")],
                "links": st.links(t["id"]),
                "attachments": st.attachments(t["id"]),
                "can": {"edit": sp.can(ms, sp.C_TICKETS_WRITE, pid),
                        "close": sp.can(ms, sp.C_TICKETS_CLOSE, pid),
                        "delete": sp.can(ms, sp.C_TICKETS_DELETE, pid),
                        "comment": sp.can(ms, sp.C_COMMENTS_WRITE, pid)}}
        if BOARD["on"]:
            # SPEC §778.3/§778.4: the sheet's prompt (never in lists) and the open blockers,
            # from BOTH link directions — the one source the board's ⛔ and the agent start share
            out["agent_prompt"] = t.get("agent_prompt")
            ids = {x["ref"] for x in out["links"] if x.get("kind") == "ticket" and x.get("relation") == "blocked_by"}
            ids |= set(st.blocking_me(t["id"]))
            bl = []
            for oid in sorted(ids):
                o = st.get_ticket(t["space_id"], oid)
                if o is not None and sp.can(ms, sp.C_TICKETS_READ, o["project_id"]):
                    bl.append({"id": o["id"], "ref": tk.ticket_key(o.get("project_key"), o["number"]),
                               "open": o["status_category"] not in tk.CLOSED_CATEGORIES})
            out["blocked_by"] = bl
        if GOALS["on"] and t.get("goal_id"):
            g = st.get_goal(pid, t["goal_id"])
            if g:
                out["goal"] = {k: g.get(k) for k in ("id", "title", "description", "status", "target_date")}
        if handoff_on():                                   # SPEC §427: flag off, the ticket is exactly as before
            try:
                out["assignments"] = asg.nest(st.ticket_assignments(t["id"]))
            except Exception:  # noqa: BLE001 - 0019 not applied yet: the ticket still opens
                out["assignments"] = []
        return out

    def clean(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except tk.TicketError as e:
            raise _from(e)
    ns.may_review = may_review
    ns.check_assignee, ns.check_goal, ns.check_parent, ns.clean, ns.comment_view, ns.enabled, ns.ensure, ns.ev, ns.full, ns.handoff_on, ns.load, ns.project, ns.readable_projects, ns.ticket, ns.via, ns.view = check_assignee, check_goal, check_parent, clean, comment_view, enabled, ensure, ev, full, handoff_on, load, project, readable_projects, ticket, via, view


def _register_tickets(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes/helpers of make_router(): ticket list/create/feed/my-work/get/patch/transition/delete. Names come from `ns` (see make_router)."""
    B, any_actor, check_assignee, check_goal, check_parent, clean, enabled, ensure, env, ev, full, get_space_store, get_store, load, project, readable_projects, router, space_audit, ticket, view = ns.B, ns.any_actor, ns.check_assignee, ns.check_goal, ns.check_parent, ns.clean, ns.enabled, ns.ensure, ns.env, ns.ev, ns.full, ns.get_space_store, ns.get_store, ns.load, ns.project, ns.readable_projects, ns.router, ns.space_audit, ns.ticket, ns.view
    may_review = ns.may_review

    # -- list ----------------------------------------------------------------------------
    @router.get(B + "/spaces/{space_id}/tickets")
    def list_tickets(space_id: str, project_q: Optional[str] = Query(default=None, alias="project"),
                     status: Optional[str] = None,
                     category: Optional[str] = None, assignee: Optional[str] = None,
                     label: Optional[str] = None,
                     type_q: Optional[str] = Query(default=None, alias="type"),
                     q: Optional[str] = Query(default=None, max_length=200),
                     updated_since: Optional[str] = None, limit: int = 50,
                     open_q: Optional[bool] = Query(default=None, alias="open"),
                     quarantine: Optional[str] = None,
                     cursor: Optional[str] = None, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        allowed = readable_projects(s, ms)
        f: Dict[str, Any] = {}
        if quarantine == "only":
            if not may_review(act):
                raise _err(403, "tickets.quarantine_review", "only a person at the dashboard reviews quarantined items")
            f["quarantine"] = "only"
        if project_q:
            f["project_id"] = project(s, ms, project_q)["id"]
        if status:
            f["status"] = str(status).strip().lower()
        if category:
            f["status_category"] = clean(tk.clean_choice, category, tk.CATEGORIES, "tickets.bad_status")
        if type_q:
            f["type"] = clean(tk.clean_choice, type_q, tk.TYPES, "tickets.bad_type")
        if assignee is not None:
            a = str(assignee).strip().lower()
            f["assignee"] = "" if a in ("none", "") else (act.user_id if a == "me" else a)
        if label:
            f["label"] = clean(tk.clean_label, label)
        if open_q:
            f["open"] = True                     # not done / cancelled (SPEC §59)
        if q and q.strip():
            f["q"] = q.strip()
        if updated_since:
            try:
                datetime.fromisoformat(updated_since.replace("Z", "+00:00"))
            except ValueError:
                raise _err(422, "tickets.bad_since", "updated_since: an ISO 8601 timestamp")
            f["updated_since"] = updated_since
        lim = max(1, min(int(limit), 200))
        rows = get_store().list_tickets(s["id"], allowed, f, lim + 1,
                                        _dec_cursor(cursor) if cursor else None)
        # Belt and braces: the store filtered by space and projects already.
        rows = [t for t in rows if t.get("space_id") == s["id"]
                and sp.can(ms, sp.C_TICKETS_READ, t["project_id"])]
        more = len(rows) > lim
        rows = rows[:lim]
        return {"space_id": s["id"], "tickets": [view(t) for t in rows],
                "next_cursor": _enc_cursor(rows[-1]) if more and rows else None}

    # -- create ----------------------------------------------------------------------------
    @router.post(B + "/spaces/{space_id}/projects/{project_id}/tickets", status_code=201)
    def create_ticket(space_id: str, project_id: str, req: TicketCreate,
                      idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
                      act=Depends(any_actor)):
        s, ms = load(space_id, act)
        p = project(s, ms, project_id)
        ensure(ms, sp.C_TICKETS_WRITE, p["id"])
        if p.get("status") == "archived":
            raise _err(422, "tickets.project_archived", "the project is archived")
        st = get_store()
        wf = st.workflow(p["id"])
        status = clean(tk.find_status, wf, req.status) if req.status else tk.initial_status(wf)
        if status.category in tk.CLOSED_CATEGORIES:
            ensure(ms, sp.C_TICKETS_CLOSE, p["id"])
        key = (idempotency_key or "").strip() or None
        if key is not None and len(key) > 100:
            raise _err(422, "tickets.bad_idempotency_key", "Idempotency-Key: at most 100 characters")
        row = {"id": tk.new_ticket_id(), "project_id": p["id"],
               "type": clean(tk.clean_choice, req.type, tk.TYPES, "tickets.bad_type"),
               "title": clean(tk.clean_title, req.title), "body": clean(tk.clean_body, req.body),
               "status": status.id, "status_category": status.category,
               "priority": clean(tk.clean_choice, req.priority, tk.PRIORITIES, "tickets.bad_priority"),
               "assignee": check_assignee(s, p["id"], req.assignee, act),
               "reporter": act.user_id, "labels": clean(tk.clean_labels, req.labels),
               "parent_id": check_parent(s, ms, p["id"], req.parent_id),
               "goal_id": check_goal(p["id"], req.goal_id),
               "due": req.due, "estimate": clean(tk.clean_estimate, req.estimate),
               "origin": "native", "trust": "member", "idempotency_key": key}
        diff_fields = ("title", "body", "type", "status", "status_category", "priority", "assignee",
                       "labels", "parent_id", "due", "estimate", "goal_id")
        diff = tk.event_diff({k: row[k] for k in diff_fields
                              if row.get(k) not in (None, "", [])})
        tid, created = st.create_ticket(row, ev(act, "created", diff, export=bool(req.export)))
        t = st.get_ticket(s["id"], tid)
        if t is None:      # replayed key of a ticket since moved away or deleted
            raise _err(409, "tickets.idempotency_gone", "the ticket of this key is gone")
        out = full(s, ms, t, act)
        if not created:
            return JSONResponse(jsonable_encoder(out), status_code=200,
                                headers={"Idempotent-Replayed": "true"})
        return out

    # -- feed and «my work» (SPEC §59) ------------------------------------------------------
    # Declared BEFORE /tickets/{ref}: `feed` is not a ticket reference.
    @router.get(B + "/spaces/{space_id}/tickets/feed")
    async def ticket_feed(space_id: str, after: int = 0, limit: int = 100, wait: float = 0,
                          project_q: Optional[str] = Query(default=None, alias="project"),
                          latest: int = 0, act=Depends(any_actor)):
        """Events of the tickets the caller can read, after `seq`. `wait` ≤ 25 s:
        long-poll, answered as soon as something happens. SPEC §61: `project`
        narrows to one project; `latest=N` answers the last N events instead."""
        s, ms = await run_in_threadpool(load, space_id, act)
        allowed = readable_projects(s, ms)
        if project_q:
            p = await run_in_threadpool(project, s, ms, project_q)
            allowed = [p["id"]]
        lim = max(1, min(int(limit), 500))
        if latest > 0:
            rows = await run_in_threadpool(get_store().feed_latest, s["id"], allowed,
                                           min(int(latest), 200))
            rows = [r for r in rows if sp.can(ms, sp.C_TICKETS_READ, r["project_id"])]
            return {"space_id": s["id"], "events": rows,
                    "next": rows[-1]["seq"] if rows else max(0, int(after))}
        deadline = time.monotonic() + max(0.0, min(float(wait), FEED_MAX_WAIT_S))
        cur = max(0, int(after))
        while True:
            rows = await run_in_threadpool(get_store().feed, s["id"], allowed, cur, lim)
            rows = [r for r in rows if sp.can(ms, sp.C_TICKETS_READ, r["project_id"])]
            if rows or time.monotonic() >= deadline:
                break
            await asyncio.sleep(FEED_POLL_S)
        return {"space_id": s["id"], "events": rows, "next": rows[-1]["seq"] if rows else cur}

    @router.get(B + "/me/work")
    def my_work(act=Depends(any_actor)):
        """The caller's open work across their work spaces (a bound token: its
        space only): assigned to them, due soon, waiting in review on what
        they reported. For the brief (opt-in), ERI Task and the apps."""
        if not enabled():
            raise _err(404, "spaces.disabled", "spaces are not enabled on this server")
        uid = act.user_id
        bound = getattr(act, "bound_space", "") or ""
        st = get_store()
        soon = (datetime.now(timezone.utc).date() + timedelta(days=DUE_SOON_DAYS)).isoformat()
        out = []
        try:
            mine = get_space_store().memberships_of(uid)
        except Exception:  # noqa: BLE001 — tables missing: nothing to say
            mine = []
        for s, m in mine:
            if s["kind"] != sp.SPACE_WORK or (bound and s["id"] != bound):
                continue
            ms = _sp_api._membership(s, m)
            if ms.expired():
                continue
            allowed = readable_projects(s, ms)
            assigned = [t for t in st.list_tickets(s["id"], allowed, {"assignee": uid, "open": True},
                                                   WORK_LIST_MAX + 1)
                        if sp.can(ms, sp.C_TICKETS_READ, t["project_id"])]
            review = [t for t in st.list_tickets(s["id"], allowed,
                                                 {"reporter": uid, "status_category": "review"},
                                                 WORK_LIST_MAX + 1)
                      if sp.can(ms, sp.C_TICKETS_READ, t["project_id"])]
            due = [t for t in assigned if t.get("due") and str(t["due"]) <= soon]
            out.append({"space": {"id": s["id"], "name": s.get("name") or ""},
                        "counts": {"assigned": len(assigned[:WORK_LIST_MAX]),
                                   "urgent": sum(1 for t in assigned if t["priority"] == "urgent"),
                                   "due_soon": len(due), "in_review": len(review[:WORK_LIST_MAX]),
                                   "more": len(assigned) > WORK_LIST_MAX or len(review) > WORK_LIST_MAX},
                        # a count, and only for who may review: the people with the right to delete
                        **({"quarantined": st.quarantine_count(s["id"], [
                            p for p in (allowed if allowed is not None else
                                        [x["id"] for x in get_space_store().list_projects(s["id"])])
                            if sp.can(ms, sp.C_TICKETS_DELETE, p)])}
                           if QUARANTINE["on"] else {}),
                        "assigned": [brief(t) for t in assigned[:WORK_LIST_MAX]],
                        "due_soon": [brief(t) for t in due[:WORK_LIST_MAX]],
                        "in_review": [brief(t) for t in review[:WORK_LIST_MAX]]})
        return {"user_id": uid, "spaces": out}

    def brief(t: Mapping[str, Any]) -> Dict[str, Any]:
        return {"id": t["id"], "key": tk.ticket_key(t.get("project_key"), t["number"]),
                "title": t["title"], "status": t["status"], "status_category": t["status_category"],
                "priority": t["priority"], "due": t.get("due"), "trust": t.get("trust"),
                "project": {"id": t["project_id"], "key": t.get("project_key"),
                            "slug": t.get("project_slug")}}

    # -- one ticket -------------------------------------------------------------------------
    @router.get(B + "/spaces/{space_id}/tickets/{ref}")
    def get_ticket(space_id: str, ref: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        try:
            t = ticket(s, ms, ref, act)
        except HTTPException as e:
            # a quarantined ticket read by an agent: a stub that says so, nothing of its text
            if (e.headers or {}).get("X-Error-Code") != "tickets.quarantined":
                raise
            return {"quarantined": True, "ref": str(ref)[:60], "message": QUARANTINED_MSG}
        return full(s, ms, t, act)

    def apply_change(s, ms, t, act, version: Optional[int], changes: Dict[str, Any], kind: str):
        pid = t["project_id"]
        changes = {k: v for k, v in changes.items() if t.get(k) != _iso(v) and t.get(k) != v}
        if not changes:
            return full(s, ms, t, act)
        if "status_category" in changes:
            was_closed = t["status_category"] in tk.CLOSED_CATEGORIES
            now_closed = changes["status_category"] in tk.CLOSED_CATEGORIES
            if now_closed or was_closed:
                ensure(ms, sp.C_TICKETS_CLOSE, pid)
            if now_closed != was_closed:
                changes["closed_at"] = datetime.now(timezone.utc) if now_closed else None
        diff = tk.event_diff({k: v for k, v in changes.items() if k != "closed_at"})
        if not get_store().update_ticket(t["id"], version, changes, ev(act, kind, diff)):
            cur = get_store().get_ticket(s["id"], t["id"])
            if cur is None:
                raise _err(404, "tickets.not_found", "ticket not found")
            raise HTTPException(409, detail={"message": "the ticket changed meanwhile",
                                             "current": view(cur)},
                                headers={"X-Error-Code": "tickets.conflict"})
        return full(s, ms, get_store().get_ticket(s["id"], t["id"]) or t, act)

    @router.patch(B + "/spaces/{space_id}/tickets/{ref}")
    def patch_ticket(space_id: str, ref: str, req: TicketPatch,
                     if_match: Optional[str] = Header(default=None, alias="If-Match"),
                     act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        pid = t["project_id"]
        ensure(ms, sp.C_TICKETS_WRITE, pid)
        version = _version(if_match, req.version)
        if version is None:
            raise _err(428, "tickets.version_required",
                       "send the ticket's version (If-Match header or `version`)")
        given = req.model_fields_set - {"version"}
        ch: Dict[str, Any] = {}
        if "title" in given:
            ch["title"] = clean(tk.clean_title, req.title)
        if "body" in given:
            ch["body"] = clean(tk.clean_body, req.body)
        if "type" in given:
            ch["type"] = clean(tk.clean_choice, req.type, tk.TYPES, "tickets.bad_type")
        if "priority" in given:
            ch["priority"] = clean(tk.clean_choice, req.priority, tk.PRIORITIES, "tickets.bad_priority")
        if "status" in given:
            stt = clean(tk.find_status, get_store().workflow(pid), req.status)
            ch["status"], ch["status_category"] = stt.id, stt.category
        if "assignee" in given:
            # an editor that sends every field back keeps ERI as it is
            same_eri = (str(req.assignee or "").strip().lower() == t.get("assignee")
                        and (t.get("assignee") == tk.ERI_ACTOR or tk.is_crew_actor(t.get("assignee"))))
            ch["assignee"] = t["assignee"] if same_eri else check_assignee(s, pid, req.assignee, act)
        if "labels" in given:
            ch["labels"] = clean(tk.clean_labels, req.labels or [])
        if "parent_id" in given:
            ch["parent_id"] = check_parent(s, ms, pid, req.parent_id, t["id"])
        if "due" in given:
            ch["due"] = req.due
        if "estimate" in given:
            ch["estimate"] = clean(tk.clean_estimate, req.estimate)
        if "goal_id" in given:
            ch["goal_id"] = check_goal(pid, req.goal_id)
        if "agent_prompt" in given:
            if not BOARD["on"]:
                raise _err(503, "board.unavailable", "the board needs migration 0022_ticket_board")
            text = str(req.agent_prompt or "").strip()
            if len(text.encode("utf-8")) > 8192:
                raise _err(422, "board.prompt_too_long", "agent_prompt: at most 8 KiB")
            ch["agent_prompt"] = text or None
        kind = "status" if set(ch) <= {"status", "status_category"} and ch else "field"
        return apply_change(s, ms, t, act, version, ch, kind)

    @router.post(B + "/spaces/{space_id}/tickets/{ref}/transition")
    def transition(space_id: str, ref: str, req: TransitionBody,
                   if_match: Optional[str] = Header(default=None, alias="If-Match"),
                   act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        ensure(ms, sp.C_TICKETS_WRITE, t["project_id"])
        stt = clean(tk.find_status, get_store().workflow(t["project_id"]), req.status)
        return apply_change(s, ms, t, act, _version(if_match, req.version),
                            {"status": stt.id, "status_category": stt.category}, "status")

    @router.delete(B + "/spaces/{space_id}/tickets/{ref}")
    def delete_ticket(space_id: str, ref: str, act=Depends(any_actor)):
        """SPEC §74: into the trash for TRASH_RETENTION_DAYS (permanent only on
        a database without 0011). A synced ticket's remote issue is never
        touched; its mapping stays, so a restore resumes the sync."""
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        ensure(ms, sp.C_TICKETS_DELETE, t["project_id"])
        key = tk.ticket_key(t.get("project_key"), t["number"])
        if not TRASH["on"]:
            get_store().delete_ticket(t["id"])
            space_audit(s["id"], act, "ticket.delete", t["id"], key=key, project=t["project_id"])
            return {"status": "deleted", "id": t["id"], "key": key}
        at = get_store().trash_ticket(t["id"], act.user_id, ev(act, "trash"))
        if at is None:
            raise _err(404, "tickets.not_found", "ticket not found")
        space_audit(s["id"], act, "ticket.trash", t["id"], key=key, project=t["project_id"])
        return {"status": "trashed", "id": t["id"], "key": key, "deleted_at": at,
                "purge_after": _purge_after(at, env)}


def _register_comments(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes/helpers of make_router(): ticket comments. Names come from `ns` (see make_router)."""
    B, any_actor, clean, comment_view, ensure, env, ev, get_store, internal, load, router, ticket, via = ns.B, ns.any_actor, ns.clean, ns.comment_view, ns.ensure, ns.env, ns.ev, ns.get_store, ns.internal, ns.load, ns.router, ns.ticket, ns.via
    may_review = ns.may_review

    # -- comments ---------------------------------------------------------------------------
    @router.get(B + "/spaces/{space_id}/tickets/{ref}/comments")
    def list_comments(space_id: str, ref: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        ensure(ms, sp.C_COMMENTS_READ, t["project_id"])
        return {"ticket_id": t["id"],
                "comments": [comment_view(c, act) for c in get_store().comments(
                    t["id"], "show" if may_review(act) else "hide")]}

    @router.post(B + "/spaces/{space_id}/tickets/{ref}/comments", status_code=201)
    def add_comment(space_id: str, ref: str, req: CommentBody, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        ensure(ms, sp.C_COMMENTS_WRITE, t["project_id"])
        author = act.user_id
        if req.as_eri:
            # SPEC §85: ERI's reply, written by brain-assist for the person who
            # drives the session (their rights, their name in the event)
            if not internal or not via(act).startswith("eri"):
                raise _err(422, "tickets.bad_author", "only ERI writes as ERI")
            author = tk.ERI_ACTOR
        row = {"id": tk.new_comment_id(), "ticket_id": t["id"], "author": author,
               "body": clean(tk.clean_body, req.body, required=True)}
        get_store().add_comment(row, ev(act, "comment", {"comment_id": row["id"]},
                                        ticket_id=t["id"], project_id=t["project_id"]))
        c = get_store().get_comment(t["id"], row["id"]) or row
        return comment_view(c, act)

    def find_comment(t, cid: str) -> Dict[str, Any]:
        c = get_store().get_comment(t["id"], str(cid or ""))
        if not c:
            raise _err(404, "tickets.comment_not_found", "comment not found")
        return c

    @router.patch(B + "/spaces/{space_id}/tickets/{ref}/comments/{comment_id}")
    def edit_comment(space_id: str, ref: str, comment_id: str, req: CommentBody,
                     act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        ensure(ms, sp.C_COMMENTS_WRITE, t["project_id"])
        c = find_comment(t, comment_id)
        if c["author"] != act.user_id:
            raise _err(403, "tickets.not_author", "only the author edits a comment")
        body = clean(tk.clean_body, req.body, required=True)
        get_store().update_comment(c["id"], body, ev(act, "comment_edit", {"comment_id": c["id"]},
                                                     ticket_id=t["id"], project_id=t["project_id"]))
        return comment_view(get_store().get_comment(t["id"], c["id"]) or c, act)

    @router.delete(B + "/spaces/{space_id}/tickets/{ref}/comments/{comment_id}")
    def delete_comment(space_id: str, ref: str, comment_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        c = find_comment(t, comment_id)
        if c["author"] == act.user_id:
            ensure(ms, sp.C_COMMENTS_DELETE_OWN, t["project_id"])
        else:
            ensure(ms, sp.C_COMMENTS_DELETE, t["project_id"])
        if not TRASH["on"]:
            get_store().delete_comment(c["id"], ev(act, "comment_delete",
                                                   {"comment_id": c["id"], "author": c["author"]},
                                                   ticket_id=t["id"], project_id=t["project_id"]))
            return {"status": "deleted", "id": c["id"]}
        # SPEC §74: into the trash; a copy published on the tracker stays there
        # until the purge (a restore would otherwise have nothing to put back).
        at = get_store().trash_comment(c["id"], act.user_id,
                                       ev(act, "comment_trash", {"comment_id": c["id"], "author": c["author"]},
                                          ticket_id=t["id"], project_id=t["project_id"]))
        if at is None:
            raise _err(404, "tickets.comment_not_found", "comment not found")
        return {"status": "trashed", "id": c["id"], "deleted_at": at, "purge_after": _purge_after(at, env)}


def _register_trash(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes/helpers of make_router(): the 30-day trash (SPEC §74). Names come from `ns` (see make_router)."""
    B, any_actor, comment_view, env, ev, full, get_store, load, project, readable_projects, router, space_audit = ns.B, ns.any_actor, ns.comment_view, ns.env, ns.ev, ns.full, ns.get_store, ns.load, ns.project, ns.readable_projects, ns.router, ns.space_audit

    # -- the trash (SPEC §74) -------------------------------------------------------------------
    def trash_on() -> None:
        if not TRASH["on"]:
            raise _err(503, "trash.unavailable", "the trash needs migration 0011 (deletes are permanent)")

    def may_manage_ticket(ms, row: Mapping[str, Any], act) -> bool:
        """Restore / delete forever: who trashed it (while they still read the
        project) or who may delete tickets there (owner/admin, project admin)."""
        pid = row["project_id"]
        if not sp.can(ms, sp.C_TICKETS_READ, pid):
            return False
        return row.get("deleted_by") == act.user_id or sp.can(ms, sp.C_TICKETS_DELETE, pid)

    def may_manage_comment(ms, row: Mapping[str, Any], act) -> bool:
        """Who trashed it, its author (who may delete their own), or who may
        delete any comment of the project — always among those who read it."""
        pid = row["project_id"]
        if not sp.can(ms, sp.C_COMMENTS_READ, pid):
            return False
        if row.get("deleted_by") == act.user_id or sp.can(ms, sp.C_COMMENTS_DELETE, pid):
            return True
        return row.get("author") == act.user_id and sp.can(ms, sp.C_COMMENTS_DELETE_OWN, pid)

    def trash_rows(s, ms, act, project_q: Optional[str]) -> Dict[str, List[Dict[str, Any]]]:
        allowed = readable_projects(s, ms)
        if project_q:
            allowed = [project(s, ms, project_q)["id"]]
        got = get_store().trash(s["id"], allowed)
        return {"tickets": [r for r in got["tickets"] if may_manage_ticket(ms, r, act)],
                "comments": [r for r in got["comments"] if may_manage_comment(ms, r, act)]}

    def trashed(s, ms, act, item_id: str) -> Tuple[str, Dict[str, Any]]:
        """("ticket" | "comment", the row) — 404 for anything the caller may not
        restore: another space, a live item, someone else's without the right."""
        iid = str(item_id or "")
        st = get_store()
        if tk.is_ticket_id(iid):
            t = st.get_ticket(s["id"], iid, trashed=True)
            if t and may_manage_ticket(ms, t, act):
                return "ticket", t
        elif tk.is_comment_id(iid):
            c = st.trashed_comment(s["id"], iid)
            if c and may_manage_comment(ms, c, act):
                return "comment", c
        raise _err(404, "trash.not_found", "not in the trash")

    def trash_view(kind: str, r: Mapping[str, Any]) -> Dict[str, Any]:
        out = {"kind": kind, "id": r["id"], "project_id": r["project_id"],
               "deleted_at": r.get("deleted_at"), "deleted_by": r.get("deleted_by"),
               "purge_after": _purge_after(r.get("deleted_at"), env)}
        if kind == "ticket":
            out.update(key=r.get("key") or tk.ticket_key(r.get("project_key"), r["number"]),
                       title=r.get("title"))
        else:
            body = " ".join(str(r.get("body") or "").split())
            out.update(ticket_id=r["ticket_id"], ticket_key=r.get("ticket_key"),
                       ticket_title=r.get("ticket_title"), author=r.get("author"),
                       excerpt=body[:160] + ("…" if len(body) > 160 else ""))
        return out

    @router.get(B + "/spaces/{space_id}/trash")
    def list_trash(space_id: str, project_q: Optional[str] = Query(default=None, alias="project"),
                   act=Depends(any_actor)):
        """What the caller may restore in this space, newest deletion first."""
        s, ms = load(space_id, act)
        trash_on()
        rows = trash_rows(s, ms, act, project_q)
        items = [trash_view("ticket", r) for r in rows["tickets"]] + \
                [trash_view("comment", r) for r in rows["comments"]]
        items.sort(key=lambda x: (str(x.get("deleted_at") or ""), x["id"]), reverse=True)
        return {"space_id": s["id"], "retention_days": trash_retention_days(env), "items": items}

    @router.post(B + "/spaces/{space_id}/trash/{item_id}/restore")
    def restore_item(space_id: str, item_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        trash_on()
        kind, r = trashed(s, ms, act, item_id)
        st = get_store()
        if kind == "ticket":
            if not st.restore_ticket(r["id"], ev(act, "restore")):
                raise _err(404, "trash.not_found", "not in the trash")
            key = tk.ticket_key(r.get("project_key"), r["number"])
            space_audit(s["id"], act, "ticket.restore", r["id"], key=key, project=r["project_id"])
            t = st.get_ticket(s["id"], r["id"])
            return {"status": "restored", "kind": kind, "ticket": full(s, ms, t, act) if t else None}
        if not st.restore_comment(r["id"], ev(act, "comment_restore", {"comment_id": r["id"]},
                                              ticket_id=r["ticket_id"], project_id=r["project_id"])):
            raise _err(404, "trash.not_found", "not in the trash")
        c = st.get_comment(r["ticket_id"], r["id"])
        return {"status": "restored", "kind": kind, "comment": comment_view(c, act) if c else None}

    def purge_one(s, act, kind: str, r: Mapping[str, Any]) -> bool:
        st = get_store()
        if kind == "ticket":
            if not st.purge_ticket(r["id"]):
                return False
            space_audit(s["id"], act, "ticket.purge", r["id"],
                        key=r.get("key") or tk.ticket_key(r.get("project_key"), r["number"]),
                        project=r["project_id"])
            return True
        return st.purge_comment(r["id"], ev(act, "comment_delete", {"comment_id": r["id"], "purged": True},
                                            ticket_id=r["ticket_id"], project_id=r["project_id"]))

    @router.delete(B + "/spaces/{space_id}/trash/{item_id}")
    def purge_item(space_id: str, item_id: str, act=Depends(any_actor)):
        """Delete forever, now. The attachments' files follow at the next sweep
        (SPEC §64); a synced ticket's remote issue stays, its mapping goes."""
        s, ms = load(space_id, act)
        trash_on()
        kind, r = trashed(s, ms, act, item_id)
        if not purge_one(s, act, kind, r):
            raise _err(404, "trash.not_found", "not in the trash")
        return {"status": "purged", "kind": kind, "id": r["id"]}

    @router.delete(B + "/spaces/{space_id}/trash")
    def empty_trash(space_id: str, project_q: Optional[str] = Query(default=None, alias="project"),
                    act=Depends(any_actor)):
        """«Svuota cestino»: everything the caller may delete forever here."""
        s, ms = load(space_id, act)
        trash_on()
        rows = trash_rows(s, ms, act, project_q)
        n_t = sum(1 for r in rows["tickets"] if purge_one(s, act, "ticket", r))
        # comments of tickets just purged went with them (cascade): purge_one says False
        n_c = sum(1 for r in rows["comments"] if purge_one(s, act, "comment", r))
        return {"status": "purged", "tickets": n_t, "comments": n_c}


def _register_links(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes/helpers of make_router(): ticket links and the event timeline. Names come from `ns` (see make_router)."""
    B, any_actor, clean, ensure, ev, get_store, load, router, ticket = ns.B, ns.any_actor, ns.clean, ns.ensure, ns.ev, ns.get_store, ns.load, ns.router, ns.ticket

    # -- links ---------------------------------------------------------------------------------
    @router.get(B + "/spaces/{space_id}/tickets/{ref}/links")
    def list_links(space_id: str, ref: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        return {"ticket_id": t["id"], "links": get_store().links(t["id"])}

    @router.post(B + "/spaces/{space_id}/tickets/{ref}/links", status_code=201)
    def add_link(space_id: str, ref: str, req: LinkBody, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        ensure(ms, sp.C_TICKETS_WRITE, t["project_id"])
        kind, r, rel = clean(tk.validate_link, req.kind, req.ref, req.relation)
        meta = req.meta or {}
        if len(json.dumps(meta, default=str)) > 2000:
            raise _err(422, "tickets.bad_link", "meta: a small JSON object")
        if any(any(w in str(k).lower() for w in _SECRETISH) for k in meta):
            raise _err(422, "tickets.bad_link", "meta must not carry secrets")
        if kind == "ticket":
            other = get_store().get_ticket(s["id"], r)
            if r == t["id"] or not other or not sp.can(ms, sp.C_TICKETS_READ, other["project_id"]):
                raise _err(422, "tickets.bad_link", "the linked ticket must be another ticket "
                                                    "of this space you can read")
        get_store().add_link(t["id"], {"kind": kind, "ref": r, "relation": rel, "meta": meta},
                             ev(act, "link", {"kind": kind, "ref": r, "relation": rel},
                                ticket_id=t["id"], project_id=t["project_id"]))
        return {"ticket_id": t["id"], "links": get_store().links(t["id"])}

    @router.delete(B + "/spaces/{space_id}/tickets/{ref}/links")
    def remove_link(space_id: str, ref: str, kind: str = Query(...), link_ref: str = Query(..., alias="ref"),
                    act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        ensure(ms, sp.C_TICKETS_WRITE, t["project_id"])
        if not get_store().remove_link(t["id"], kind, link_ref,
                                       ev(act, "unlink", {"kind": kind, "ref": link_ref},
                                          ticket_id=t["id"], project_id=t["project_id"])):
            raise _err(404, "tickets.link_not_found", "link not found")
        return {"ticket_id": t["id"], "links": get_store().links(t["id"])}

    # -- events -----------------------------------------------------------------------------------
    @router.get(B + "/spaces/{space_id}/tickets/{ref}/events")
    def list_events(space_id: str, ref: str, after: int = 0, limit: int = 200,
                    act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        return {"ticket_id": t["id"],
                "events": get_store().events(t["id"], max(0, int(after)), max(1, min(int(limit), 500)))}


def _register_assignments(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes/helpers of make_router(): handoff assignments and the agent board (SPEC §59). Names come from `ns` (see make_router)."""
    B, any_actor, ensure, env, get_store, handoff_on, internal, load, readable_projects, router, ticket, via = ns.B, ns.any_actor, ns.ensure, ns.env, ns.get_store, ns.handoff_on, ns.internal, ns.load, ns.readable_projects, ns.router, ns.ticket, ns.via

    # -- hand-off records (SPEC §427) ----------------------------------------------------------------
    # Everything below answers 404 `tickets.handoff_off` unless AGENT_HANDOFF_RECORD is on. A hand-off
    # never writes the ticket row: finishing one does not close the ticket (only a person does, §423).
    def need_handoff() -> None:
        if not handoff_on():
            raise _err(404, "tickets.handoff_off", "hand-off records are not enabled")

    def hclean(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except asg.AssignmentError as e:
            raise _err(e.status, e.code, str(e))

    def hmax_depth() -> int:
        try:
            return max(1, min(10, int((os.environ if env is None else env).get("AGENT_HANDOFF_MAX_DEPTH")
                                      or asg.DEFAULT_MAX_DEPTH)))
        except ValueError:
            return asg.DEFAULT_MAX_DEPTH

    def hview(a: Mapping[str, Any]) -> Dict[str, Any]:
        keys = ("id", "ticket", "ticket_id", "root_id", "parent_id", "depth", "origin", "requester",
                "assignee", "mode", "status", "outcome", "result", "restarts", "done_when", "created_at",
                "updated_at")
        return {k: a.get(k) for k in keys}

    def hevent(act, a: Mapping[str, Any], kind: str, **diff) -> Dict[str, Any]:
        # ids and names only: the message and the result text never go into an event
        return {"actor": act.user_id, "via": via(act), "kind": kind, "ticket_id": a["ticket_id"],
                "project_id": a["project_id"],
                "diff": {"assignment": a["id"], "assignee": a["assignee"], "mode": a["mode"],
                         "depth": a["depth"], **diff}}

    def assignment(s, ms, aid: str) -> Dict[str, Any]:
        a = get_store().get_assignment(s["id"], str(aid or "")) if asg.is_id(aid) else None
        if not a or not sp.can(ms, sp.C_TICKETS_READ, a["project_id"]):
            raise _err(404, "handoff.not_found", "hand-off not found")
        return a

    if internal:
        @router.post(B + "/spaces/{space_id}/tickets/{ref}/assignments", status_code=201)
        def create_assignment(space_id: str, ref: str, req: HandoffBody, act=Depends(any_actor)):
            need_handoff()
            s, ms = load(space_id, act)
            t = ticket(s, ms, ref, act)
            ensure(ms, sp.C_TICKETS_WRITE, t["project_id"])
            if t.get("status_category") in tk.CLOSED_CATEGORIES:
                raise _err(409, "handoff.ticket_closed", "the ticket is closed")
            agent = asg.agent_of(via(act))
            requester = agent or act.user_id
            to = hclean(asg.clean_agent, req.to)
            if to == requester:
                raise _err(422, "handoff.cycle", "an agent cannot hand work to itself")
            mode = hclean(asg.clean_choice, req.mode, asg.MODES, "mode")
            done_when = hclean(asg.clean_text, req.done_when, "done_when") or None
            st = get_store()
            rows = st.ticket_assignments(t["id"])
            parent, chain, siblings = None, [], 0
            if req.parent_assignment:
                parent = next((r for r in rows if r["id"] == req.parent_assignment), None)
                if parent is None:
                    raise _err(404, "handoff.not_found", "the parent hand-off is not on this ticket")
                up = asg.ancestors(rows, parent["id"])
                chain = [r["assignee"] for r in up] + [up[-1]["requester"]] if up else []
                siblings = sum(1 for r in rows if r.get("parent_id") == parent["id"])
            depth, root, pid = hclean(asg.plan_child, parent, siblings, to, chain, hmax_depth(),
                                      agent if (parent and agent) else "")
            origin = hclean(asg.resolve_origin, req.origin, parent, bool(agent))
            hclean(asg.check_mode, origin, mode,
                   _flag(os.environ if env is None else env, "AGENT_HANDOFF_OUTSIDE_WORK"))
            aid = asg.new_id()
            row = {"id": aid, "ticket_id": t["id"], "root_id": root or aid, "parent_id": pid, "depth": depth,
                   "origin": origin, "requester": requester, "assignee": to, "mode": mode,
                   "done_when": done_when}
            probe = {**row, "project_id": t["project_id"]}
            try:
                created = st.create_assignment(row, hevent(act, probe, "handoff.created", origin=origin,
                                                           requester=requester))
            except asg.AssignmentError as e:
                raise _err(e.status, e.code, str(e))
            return JSONResponse({"assignment": hview(created)}, status_code=201)

        @router.post(B + "/spaces/{space_id}/assignments/{aid}/restart")
        def restart_assignment(space_id: str, aid: str, act=Depends(any_actor)):
            """The restart rule (§427): only the server's own recovery (`via=eri`) may ask. `rerun` puts the
            assignment back in the queue ONCE with `note`; the second cut is `failed` with `warning`."""
            need_handoff()
            s, ms = load(space_id, act)
            if via(act) != "eri":
                raise _err(403, "handoff.system_only", "only the server's recovery restarts a hand-off")
            a = assignment(s, ms, aid)
            probe = {**a}
            d, row = get_store().restart_assignment(
                a["id"], hevent(act, probe, "handoff.restarted", restarts=1),
                hevent(act, probe, "handoff.failed", reason="interrupted twice"))
            out: Dict[str, Any] = {"decision": d, "assignment": hview(row or a)}
            if d == "rerun":
                out["note"] = asg.RESTART_NOTE
            elif d == "fail":
                out["warning"] = asg.FAIL_WARNING
            return out

    @router.get(B + "/spaces/{space_id}/tickets/{ref}/assignments")
    def ticket_assignments(space_id: str, ref: str, act=Depends(any_actor)):
        need_handoff()
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        rows = get_store().ticket_assignments(t["id"])
        return {"ticket_id": t["id"], "assignments": [hview(r) for r in rows],
                "tree": [_tree_view(n) for n in asg.nest(rows)]}

    def _tree_view(n: Mapping[str, Any]) -> Dict[str, Any]:
        return {**hview(n), "children": [_tree_view(c) for c in n.get("children") or []]}

    @router.get(B + "/spaces/{space_id}/assignments")
    def list_assignments(space_id: str, assignee: Optional[str] = None, status: Optional[str] = None,
                         limit: int = 100, act=Depends(any_actor)):
        need_handoff()
        s, ms = load(space_id, act)
        if status is not None and status not in asg.STATUSES:
            raise _err(422, "handoff.bad_status", "status: one of " + ", ".join(asg.STATUSES))
        rows = get_store().list_assignments(s["id"], readable_projects(s, ms),
                                            (assignee or "").strip().lower() or None, status,
                                            max(1, min(int(limit), 500)))
        return {"assignments": [hview(r) for r in rows]}

    @router.get(B + "/spaces/{space_id}/assignments/{aid}")
    def get_assignment(space_id: str, aid: str, act=Depends(any_actor)):
        need_handoff()
        s, ms = load(space_id, act)
        return {"assignment": hview(assignment(s, ms, aid))}

    @router.patch(B + "/spaces/{space_id}/assignments/{aid}")
    def report_assignment(space_id: str, aid: str, req: ReportBody, act=Depends(any_actor)):
        """The assignee reports (running, done, failed, blocked) — only on its OWN assignment; the requester
        (a person) or a space manager may cancel. The ticket is never touched."""
        need_handoff()
        s, ms = load(space_id, act)
        a = assignment(s, ms, aid)
        new = hclean(asg.clean_choice, req.status, asg.STATUSES, "status")
        manager = ms.role in (sp.ROLE_OWNER, sp.ROLE_ADMIN)
        allowed = (asg.may_cancel(act.user_id, via(act), a, manager) if new == "cancelled"
                   else asg.may_report(via(act), a))
        if not allowed:
            raise _err(403, "handoff.not_yours", "an agent updates only its own hand-off")
        hclean(asg.check_move, a["status"], new)
        outcome = hclean(asg.clean_text, req.outcome, "outcome") or None
        result = " ".join(str(req.result or "").split()) or None
        if result and a["mode"] == "notify":
            raise _err(422, "handoff.no_result", "a notify hand-off has no result")
        if new == "blocked" and not outcome:
            raise _err(422, "handoff.reason_required", "say what blocks you (outcome)")
        fields: Dict[str, Any] = {"status": new}
        if outcome is not None:
            fields["outcome"] = outcome
        if result is not None:
            fields["result"] = result
        row = get_store().update_assignment(a["id"], a["status"], fields,
                                            hevent(act, a, asg.event_kind(new), status=new))
        if row is None:
            raise _err(409, "handoff.conflict", "the hand-off changed in the meantime")
        return {"assignment": hview(row)}

    @router.get(B + "/spaces/{space_id}/agents/{agent_id}/board")
    def agent_board(space_id: str, agent_id: str, act=Depends(any_actor)):
        """One agent's board: To do / In progress / In review / Blocked / Done. «Done» is only a ticket a
        person has closed; a finished hand-off on an open ticket waits «In review»."""
        need_handoff()
        s, ms = load(space_id, act)
        name = hclean(asg.clean_agent, agent_id, "agent")
        rows = get_store().list_assignments(s["id"], readable_projects(s, ms), name, None, 300)
        cols = asg.board(rows, {r["ticket_id"]: r.get("ticket_category") for r in rows},
                         {r["ticket_id"]: bool(r.get("proposed_done")) for r in rows})
        def card(a):
            return {**hview(a), "result": (a.get("result") or "")[:240] or None,
                    "proposed_done": bool(a.get("proposed_done"))}
        return {"agent": name, "columns": {c: [card(a) for a in v] for c, v in cols.items()},
                "counts": {c: len(v) for c, v in cols.items()}}


def _register_attachments(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes/helpers of make_router(): ticket attachments. Names come from `ns` (see make_router)."""
    B, any_actor, ensure, ev, get_store, internal, load, router, ticket = ns.B, ns.any_actor, ns.ensure, ns.ev, ns.get_store, ns.internal, ns.load, ns.router, ns.ticket

    # -- attachments (SPEC §61) ---------------------------------------------------------------------
    @router.get(B + "/spaces/{space_id}/tickets/{ref}/attachments")
    def list_attachments(space_id: str, ref: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref, act)
        return {"ticket_id": t["id"], "attachments": get_store().attachments(t["id"])}

    @router.get(B + "/spaces/{space_id}/attachments/{att_id}")
    def get_attachment(space_id: str, att_id: str, act=Depends(any_actor)):
        """Metadata of one attachment; 404 unless its ticket is readable."""
        s, ms = load(space_id, act)
        a = get_store().get_attachment(s["id"], str(att_id or ""))
        if not a or not sp.can(ms, sp.C_TICKETS_READ, a["project_id"]):
            raise _err(404, "tickets.attachment_not_found", "attachment not found")
        return {**a, "space_id": s["id"]}

    if internal:
        # Registering and removing go through brain-assist, which holds the bytes.
        @router.post(B + "/spaces/{space_id}/tickets/{ref}/attachments", status_code=201)
        def add_attachment(space_id: str, ref: str, req: AttachmentBody, act=Depends(any_actor)):
            s, ms = load(space_id, act)
            t = ticket(s, ms, ref, act)
            cid = (req.comment_id or "").strip() or None
            if cid:
                ensure(ms, sp.C_COMMENTS_WRITE, t["project_id"])
                c = get_store().get_comment(t["id"], cid)
                if not c or c["author"] != act.user_id:
                    raise _err(422, "tickets.bad_comment", "attach to one of your own comments")
            else:
                ensure(ms, sp.C_TICKETS_WRITE, t["project_id"])
            if len(get_store().attachments(t["id"])) >= MAX_ATTACHMENTS:
                raise _err(409, "tickets.too_many_attachments",
                           f"at most {MAX_ATTACHMENTS} files per ticket")
            if not _ATT_ID_RE.fullmatch(req.id) or not _SHA_RE.fullmatch(req.sha256):
                raise _err(422, "tickets.bad_attachment", "id ta_<ulid>, sha256 hex")
            name = " ".join(str(req.name or "").split())[:200] or "file"
            row = {"id": req.id, "ticket_id": t["id"], "comment_id": cid, "name": name,
                   "mime": str(req.mime or "application/octet-stream")[:100], "size": int(req.size),
                   "sha256": req.sha256, "uploaded_by": act.user_id}
            get_store().add_attachment(row, ev(act, "attach", {"attachment_id": req.id,
                                                               "size": int(req.size)},
                                               ticket_id=t["id"], project_id=t["project_id"]))
            return get_store().get_attachment(s["id"], req.id) or row

        @router.delete(B + "/spaces/{space_id}/attachments/{att_id}")
        def delete_attachment(space_id: str, att_id: str, act=Depends(any_actor)):
            s, ms = load(space_id, act)
            a = get_store().get_attachment(s["id"], str(att_id or ""))
            if not a or not sp.can(ms, sp.C_TICKETS_READ, a["project_id"]):
                raise _err(404, "tickets.attachment_not_found", "attachment not found")
            if a["uploaded_by"] == act.user_id:
                ensure(ms, sp.C_TICKETS_WRITE, a["project_id"])
            else:
                ensure(ms, sp.C_TICKETS_DELETE, a["project_id"])
            get_store().delete_attachment(a["id"], ev(act, "detach", {"attachment_id": a["id"]},
                                                      ticket_id=a["ticket_id"],
                                                      project_id=a["project_id"]))
            return {"status": "deleted", "id": a["id"], "space_id": s["id"]}


def _register_workflow(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes/helpers of make_router(): project workflow and label catalogue. Names come from `ns` (see make_router)."""
    B, any_actor, clean, ensure, get_store, load, project, router, space_audit = ns.B, ns.any_actor, ns.clean, ns.ensure, ns.get_store, ns.load, ns.project, ns.router, ns.space_audit

    # -- workflow and labels ------------------------------------------------------------------------
    @router.get(B + "/spaces/{space_id}/projects/{project_id}/workflow")
    def get_workflow(space_id: str, project_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        p = project(s, ms, project_id)
        st = get_store()
        return {"project_id": p["id"], "custom": st.has_custom_workflow(p["id"]),
                "statuses": [x.as_dict() for x in st.workflow(p["id"])]}

    @router.put(B + "/spaces/{space_id}/projects/{project_id}/workflow")
    def put_workflow(space_id: str, project_id: str, req: WorkflowBody, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        p = project(s, ms, project_id)
        ensure(ms, sp.C_LINKS_WRITE, p["id"])
        wf = clean(tk.validate_workflow, [x.model_dump() for x in req.statuses])
        st = get_store()
        ids = {x.id for x in wf}
        in_use = sorted(k for k, n in st.status_counts(p["id"]).items() if n and k not in ids)
        if in_use:
            raise _err(409, "tickets.status_in_use",
                       f"statuses still used by tickets: {', '.join(in_use)}")
        st.set_workflow(p["id"], wf)
        space_audit(s["id"], act, "tickets.workflow", p["id"], statuses=sorted(ids))
        return get_workflow(space_id, project_id, act=act)

    @router.get(B + "/spaces/{space_id}/projects/{project_id}/labels")
    def get_labels(space_id: str, project_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        p = project(s, ms, project_id)
        return {"project_id": p["id"], "labels": get_store().labels(p["id"])}

    @router.put(B + "/spaces/{space_id}/projects/{project_id}/labels/{name}")
    def put_label(space_id: str, project_id: str, name: str, req: LabelBody,
                  act=Depends(any_actor)):
        s, ms = load(space_id, act)
        p = project(s, ms, project_id)
        st = get_store()
        old = clean(tk.clean_label, name)
        if req.new_name is not None and clean(tk.clean_label, req.new_name) != old:
            ensure(ms, sp.C_LINKS_WRITE, p["id"])
            new = clean(tk.clean_label, req.new_name)
            if not st.rename_label(p["id"], old, new):
                raise _err(404, "tickets.label_not_found", "label not found")
            if req.color is not None:
                st.set_label(p["id"], new, clean(tk.clean_color, req.color))
            space_audit(s["id"], act, "tickets.label.rename", p["id"])
        else:
            ensure(ms, sp.C_TICKETS_WRITE, p["id"])
            st.set_label(p["id"], old, clean(tk.clean_color, req.color))
        return {"project_id": p["id"], "labels": st.labels(p["id"])}

    @router.delete(B + "/spaces/{space_id}/projects/{project_id}/labels/{name}")
    def delete_label(space_id: str, project_id: str, name: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        p = project(s, ms, project_id)
        ensure(ms, sp.C_LINKS_WRITE, p["id"])
        if not get_store().delete_label(p["id"], clean(tk.clean_label, name)):
            raise _err(404, "tickets.label_not_found", "label not found")
        space_audit(s["id"], act, "tickets.label.delete", p["id"])
        return {"project_id": p["id"], "labels": get_store().labels(p["id"])}


def _register_goals(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes/helpers of make_router(): project goals. Names come from `ns` (see make_router)."""
    B, any_actor, clean, ensure, ev, get_store, load, project, router, space_audit = ns.B, ns.any_actor, ns.clean, ns.ensure, ns.ev, ns.get_store, ns.load, ns.project, ns.router, ns.space_audit

    # -- goals (SPEC §106.1) -----------------------------------------------------------------------
    @router.get(B + "/spaces/{space_id}/projects/{project_id}/goals")
    def get_goals(space_id: str, project_id: str, act=Depends(any_actor)):
        """List goals of a project."""
        if not GOALS["on"]:
            raise _err(404, "goals.unavailable", "goals are not available on this server")
        s, ms = load(space_id, act)
        p = project(s, ms, project_id)
        ensure(ms, sp.C_TICKETS_READ, p["id"])
        st = get_store()
        return {"project_id": p["id"],
                "goals": st.goals(p["id"]),
                "can_edit": sp.can(ms, sp.C_TICKETS_WRITE, p["id"]),
                "can_delete": sp.can(ms, sp.C_TICKETS_DELETE, p["id"]),
                "max_goals": 5}

    @router.post(B + "/spaces/{space_id}/projects/{project_id}/goals", status_code=201)
    def create_goal(space_id: str, project_id: str, req: GoalCreate, act=Depends(any_actor)):
        """Create a new goal."""
        if not GOALS["on"]:
            raise _err(404, "goals.unavailable", "goals are not available on this server")
        s, ms = load(space_id, act)
        p = project(s, ms, project_id)
        ensure(ms, sp.C_TICKETS_WRITE, p["id"])
        if p.get("status") == "archived":
            raise _err(422, "tickets.project_archived", "the project is archived")
        st = get_store()
        count = st.goal_count_active(p["id"])
        if count >= 5:
            raise _err(409, "goals.limit", "maximum 5 active goals per project")
        goal = {"id": tk.new_ticket_id().replace("tk_", "tg_"), "project_id": p["id"],
                "title": clean(clean_goal_title, req.title),
                "description": clean(clean_goal_description, req.description),
                "target_date": req.target_date,
                "status": clean(clean_goal_status, req.status)}
        g = st.create_goal(goal, ev(act, "goal.created"))
        space_audit(s["id"], act, "goal.created", p["id"], goal_id=g["id"])
        return g

    @router.patch(B + "/spaces/{space_id}/projects/{project_id}/goals/{goal_id}")
    def patch_goal(space_id: str, project_id: str, goal_id: str, req: GoalPatch,
                   act=Depends(any_actor)):
        """Update a goal."""
        if not GOALS["on"]:
            raise _err(404, "goals.unavailable", "goals are not available on this server")
        s, ms = load(space_id, act)
        p = project(s, ms, project_id)
        ensure(ms, sp.C_TICKETS_WRITE, p["id"])
        st = get_store()
        g = st.get_goal(p["id"], goal_id)
        if not g:
            raise _err(404, "goals.not_found", "goal not found")
        fields = {}
        given = req.model_fields_set
        if "title" in given:
            fields["title"] = clean(clean_goal_title, req.title)
        if "description" in given:
            fields["description"] = clean(clean_goal_description, req.description)
        if "target_date" in given:
            fields["target_date"] = req.target_date
        if "status" in given:
            fields["status"] = clean(clean_goal_status, req.status)
        if "position" in given:
            fields["position"] = req.position
        if not fields:
            return g
        # If moving back to active from dropped, check limit
        if fields.get("status") in ("active", "done") and g["status"] == "dropped":
            count = st.goal_count_active(p["id"])
            if count >= 5:
                raise _err(409, "goals.limit", "maximum 5 active goals per project")
        g_new = st.update_goal(goal_id, fields)
        space_audit(s["id"], act, "goal.updated", p["id"], goal_id=goal_id)
        return g_new or g

    @router.delete(B + "/spaces/{space_id}/projects/{project_id}/goals/{goal_id}")
    def delete_goal(space_id: str, project_id: str, goal_id: str, act=Depends(any_actor)):
        """Delete a goal; linked tickets' goal_id → NULL."""
        if not GOALS["on"]:
            raise _err(404, "goals.unavailable", "goals are not available on this server")
        s, ms = load(space_id, act)
        p = project(s, ms, project_id)
        ensure(ms, sp.C_TICKETS_DELETE, p["id"])
        st = get_store()
        if not st.get_goal(p["id"], goal_id):
            raise _err(404, "goals.not_found", "goal not found")
        st.delete_goal(goal_id)
        space_audit(s["id"], act, "goal.deleted", p["id"], goal_id=goal_id)
        return {"status": "deleted", "id": goal_id}


def _register_quarantine(router: APIRouter, ns: SimpleNamespace) -> None:
    """The owner's review of quarantined external tracker text (0043): list, approve, dismiss.
    Registered ONLY on the public router and refused to every agent door: an agent never
    approves its own input."""
    if ns.internal:
        return
    B, any_actor, ensure, ev, get_store, load, may_review, readable_projects, space_audit = (
        ns.B, ns.any_actor, ns.ensure, ns.ev, ns.get_store, ns.load, ns.may_review,
        ns.readable_projects, ns.space_audit)

    def need(act) -> None:
        if not QUARANTINE["on"]:
            raise _err(503, "quarantine.unavailable", "the quarantine needs migration 0043")
        if not may_review(act):
            raise _err(403, "tickets.quarantine_review",
                       "only a person at the dashboard reviews quarantined items")

    @router.get(B + "/spaces/{space_id}/quarantine")
    def list_quarantine(space_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        need(act)
        allowed = readable_projects(s, ms)
        got = get_store().quarantine_pending(s["id"], allowed)
        tickets = [t for t in got["tickets"] if sp.can(ms, sp.C_TICKETS_DELETE, t["project_id"])]
        comments = [c for c in got["comments"] if sp.can(ms, sp.C_TICKETS_DELETE, c["project_id"])]
        def card(t):
            return {**{k: t.get(k) for k in ("id", "number", "title", "body", "labels",
                                              "reporter_external", "origin", "created_at")},
                    "key": tk.ticket_key(t.get("project_key"), t["number"]), "project_id": t["project_id"],
                    "comments": [{"id": c["id"], "author_external": c.get("author_external"),
                                  "body": c["body"], "created_at": c["created_at"]}
                                 for c in get_store().comments(t["id"], "show")]}
        return {"space_id": s["id"], "count": len(tickets) + len(comments),
                "tickets": [card(t) for t in tickets], "comments": comments}

    def act_on(space_id: str, item_id: str, state: Optional[str], act, audit: str):
        s, ms = load(space_id, act)
        need(act)
        st = get_store()
        if item_id.startswith(tk.COMMENT_PREFIX):
            got = st.quarantine_pending(s["id"], readable_projects(s, ms), comment_id=item_id)
            c = next((x for x in got["comments"] if x["id"] == item_id), None)
            if c is None:
                raise _err(404, "quarantine.not_found", "nothing pending with this id")
            ensure(ms, sp.C_TICKETS_DELETE, c["project_id"])
            kind, pid, tid = "comment", c["project_id"], c["ticket_id"]
        else:
            t = st.get_ticket(s["id"], item_id) if tk.is_ticket_id(item_id) else None
            if t is None or t.get("quarantine") != "pending" or not sp.can(ms, sp.C_TICKETS_READ, t["project_id"]):
                raise _err(404, "quarantine.not_found", "nothing pending with this id")
            ensure(ms, sp.C_TICKETS_DELETE, t["project_id"])
            kind, pid, tid = "ticket", t["project_id"], t["id"]
        diff = {"comment_id": item_id} if kind == "comment" else {}
        if not st.set_quarantine(kind, item_id, state, ev(act, audit, diff, ticket_id=tid, project_id=pid)):
            raise _err(404, "quarantine.not_found", "nothing pending with this id")
        space_audit(s["id"], act, "ticket." + audit, item_id, project=pid)
        return {"status": "approved" if state is None else "dismissed", "id": item_id}

    @router.post(B + "/spaces/{space_id}/quarantine/{item_id}/approve")
    def approve(space_id: str, item_id: str, act=Depends(any_actor)):
        return act_on(space_id, item_id, None, act, "quarantine_approve")

    @router.post(B + "/spaces/{space_id}/quarantine/{item_id}/dismiss")
    def dismiss(space_id: str, item_id: str, act=Depends(any_actor)):
        return act_on(space_id, item_id, "dismissed", act, "quarantine_dismiss")


def make_router(*, get_store: Callable[[], Any], get_space_store: Callable[[], Any], any_actor,
                spaces_router, env: Optional[Mapping[str, str]] = None,
                internal: bool = False) -> APIRouter:
    """`get_store()` → PgTicketStore (tests: the in-memory double);
    `get_space_store()` → PgSpaceStore (projects and memberships);
    `spaces_router` is spaces.make_router()'s router (load_space, space_audit).

    `internal=True` (SPEC §59): the same routes under ``/v1/internal/…`` for
    brain-assist, with `any_actor` = :func:`internal_actor` (the service
    credential acting AS a person named by ``as_user``): every rule above
    applies to that person exactly as if they had called."""
    router = APIRouter()
    B = "/v1/internal" if internal else "/v1"
    load_space = spaces_router.load_space
    space_audit = spaces_router.space_audit
    ns = SimpleNamespace(get_store=get_store, get_space_store=get_space_store, any_actor=any_actor,
                         spaces_router=spaces_router, env=env, internal=internal, router=router,
                         B=B, load_space=load_space, space_audit=space_audit)
    _register_helpers(router, ns)
    _register_tickets(router, ns)
    _register_comments(router, ns)
    _register_trash(router, ns)
    _register_links(router, ns)
    _register_assignments(router, ns)
    _register_attachments(router, ns)
    _register_workflow(router, ns)
    _register_goals(router, ns)
    _register_quarantine(router, ns)
    from ticketing import board_routes
    board_routes.register(router, ns)
    return router


def _purge_after(deleted_at: Any, env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """When the daily purge may delete it (ISO), from its deletion time."""
    if not deleted_at:
        return None
    try:
        d = deleted_at if isinstance(deleted_at, datetime) else \
            datetime.fromisoformat(str(deleted_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d + timedelta(days=trash_retention_days(env))).isoformat()


# ── brain-assist's door (SPEC §59) ───────────────────────────────────────────

def internal_actor(require_service, get_registry: Callable[[], Mapping[str, Any]]):
    """The actor of an internal ticket route: the service credential vouches
    for `as_user` (brain-assist authenticated them), who must be an active
    person; `via` says who acted for them (default ``eri``)."""
    def dep(as_user: str = Query(...), via: str = Query(default="eri"),
            _svc=Depends(require_service)) -> Actor:
        uid = (as_user or "").strip().lower()
        d = ((get_registry() or {}).get("users") or {}).get(uid) or {}
        if not d.get("active") or (d.get("kind") or "human") != own.KIND_HUMAN:
            raise _err(422, "tickets.bad_person", "as_user must be an active person")
        v = (via or "eri").strip()
        if not _VIA_RE.fullmatch(v):
            raise _err(422, "tickets.bad_via", "via: eri, eri:<agent> or mcp:<token>")
        return Actor(user_id=uid, is_admin=False, via=v, scopes=[uid])
    return dep


def make_events_router(*, get_store: Callable[[], Any], require_service,
                       env: Optional[Mapping[str, str]] = None) -> APIRouter:
    """``GET /v1/internal/tickets/events?after=`` — every work space's ticket
    events after `seq`, for brain-assist's notifications (service credential
    only). ``after`` < 0 answers no events and the current cursor, so a first
    run starts from now instead of replaying history."""
    router = APIRouter()

    @router.get("/v1/internal/tickets/events")
    def internal_events(after: int = -1, limit: int = 200, _svc=Depends(require_service)):
        if not sp.spaces_enabled(os.environ if env is None else env):
            raise _err(404, "spaces.disabled", "spaces are not enabled on this server")
        st = get_store()
        if int(after) < 0:
            return {"events": [], "next": st.max_seq()}
        rows = st.events_since(int(after), max(1, min(int(limit), 500)))
        return {"events": rows, "next": rows[-1]["seq"] if rows else int(after)}

    @router.post("/v1/internal/trash/purge")
    def internal_trash_purge(req: PurgeBody, _svc=Depends(require_service)):
        """SPEC §74: the daily purge — tickets and comments in the trash for
        more than `days` (default TRASH_RETENTION_DAYS) are deleted for good.
        Counts only. brain-assist's worker calls it, then sweeps the files."""
        e = os.environ if env is None else env
        if not sp.spaces_enabled(e):
            raise _err(404, "spaces.disabled", "spaces are not enabled on this server")
        if not TRASH["on"]:
            return {"tickets": 0, "comments": 0, "days": None, "available": False}
        days = int(req.days) if req.days else trash_retention_days(e)
        try:
            out = get_store().purge_expired(days)
        except Exception as ex:  # noqa: BLE001
            raise _err(503, "tickets.store_unavailable", type(ex).__name__)
        return {**out, "days": days, "available": True}

    @router.get("/v1/internal/assignments/running")
    def internal_running_assignments(limit: int = 200, _svc=Depends(require_service)):
        """SPEC §427: the hand-offs a restart may have cut (`running`), every work space, for brain-assist's
        recovery. Off (the default) = 404."""
        e = os.environ if env is None else env
        if not sp.spaces_enabled(e) or not _flag(e, "AGENT_HANDOFF_RECORD"):
            raise _err(404, "tickets.handoff_off", "hand-off records are not enabled")
        try:
            rows = get_store().running_assignments(max(1, min(int(limit), 500)))
        except Exception as ex:  # noqa: BLE001
            raise _err(503, "tickets.store_unavailable", type(ex).__name__)
        keys = ("id", "ticket", "space_id", "person", "assignee", "requester", "mode", "origin", "restarts")
        return {"assignments": [{k: r.get(k) for k in keys} for r in rows]}

    @router.post("/v1/internal/tickets/attachments/known")
    def internal_known_attachments(req: KnownAttachments, _svc=Depends(require_service)):
        """SPEC §64: which of these attachment ids still have their metadata —
        brain-assist's sweep removes the files of the others (a deleted ticket
        takes its rows, not its bytes). Ids only, nothing else."""
        if not sp.spaces_enabled(os.environ if env is None else env):
            raise _err(404, "spaces.disabled", "spaces are not enabled on this server")
        ids = sorted({i for i in req.ids if _ATT_ID_RE.fullmatch(i)})
        try:
            known = get_store().known_attachments(ids) if ids else []
        except Exception as e:  # noqa: BLE001 — never answer «none known» on a failure
            raise _err(503, "tickets.store_unavailable", type(e).__name__)
        return {"known": sorted(known)}

    return router
