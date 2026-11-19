"""Native tickets of work-space projects — mem0-api (Second Brain Work Phase 2 PR 1, SPEC §58).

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
* a personal space → 422 ``tickets.work_only``;
* a project or ticket the caller cannot read (another project for a
  project-scoped member, another space) → 404 ``project.not_found`` /
  ``tickets.not_found``; a readable one without the capability → 403.

The space of a ticket is its project's: every query filters on
``brain_projects.space_id`` of the URL's space, so a ticket of another space is
never found, not even by id.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from brain_core.auth.actor import Actor
from brain_core.scopes import ownership as own
from brain_core.scopes import spaces as sp
from brain_core.scopes import assignments as asg
from brain_core.scopes import tickets as tk

import spaces as _sp_api

#: SPEC §69: local changes of synced tickets write the tracker outbox in their
#: own transaction — on once mem0-api has the 0010 tables (server.py sets it).
OUTBOX = {"on": False}
#: SPEC §74: deletes go to the trash once the 0011 columns exist (server.py
#: sets it at start). Off — a database without 0011 — deletes stay permanent
#: as before, and the trash routes answer 503 `trash.unavailable`.
TRASH = {"on": False}
TRASH_VERSION = "0011_trash"
#: Days a trashed ticket or comment is kept before the daily purge.
TRASH_RETENTION_DEFAULT = 30
#: SPEC §106.1: project goals once 0013 is applied (server.py sets it).
GOALS = {"on": False}
GOALS_VERSION = "0013_ticket_goals"


def trash_retention_days(env: Optional[Mapping[str, str]] = None) -> int:
    """`TRASH_RETENTION_DAYS` (default 30, 1–3650; garbage = the default)."""
    raw = str((os.environ if env is None else env).get("TRASH_RETENTION_DAYS") or "").strip()
    try:
        v = int(raw)
    except ValueError:
        return TRASH_RETENTION_DEFAULT
    return v if 1 <= v <= 3650 else TRASH_RETENTION_DEFAULT


def _live(a: str = "t") -> str:
    """The «not in the trash» predicate of a ticket / comment alias."""
    return f" AND {a}.deleted_at IS NULL" if TRASH["on"] else ""


def _flag(env: Mapping[str, str], name: str) -> bool:
    return str(env.get(name, "")).strip().lower() in ("1", "true", "yes", "on")


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


def _from(e: Exception) -> HTTPException:
    return _err(getattr(e, "status", 422), getattr(e, "code", "tickets.invalid"), str(e))


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


# ── Goal validation helpers (SPEC §106.1) ────────────────────────────────────────

def clean_goal_title(value: str) -> str:
    """Validate and clean a goal title (1–120 chars)."""
    s = str(value or "").strip() if value else ""
    if not (1 <= len(s) <= 120):
        raise tk.TicketError("goals.bad_title", "Goal title must be 1–120 characters")
    return s


def clean_goal_description(value: str) -> str:
    """Validate and clean a goal description (≤4000 bytes)."""
    s = str(value or "").strip() if value else ""
    if len(s.encode("utf-8")) > 4000:
        raise tk.TicketError("goals.bad_description", "Goal description must be ≤4000 bytes")
    return s


def clean_goal_status(value: str) -> str:
    """Validate goal status."""
    s = str(value or "active").strip().lower()
    if s not in ("active", "done", "dropped"):
        raise tk.TicketError("goals.bad_status", "Goal status must be one of: active, done, dropped")
    return s


# ── Schema mirror of migration 0007 (`ensure_tickets_tables`) ────────────────

MIGRATION_VERSION = "0007_tickets"
TABLES = ("brain_ticket_counters", "brain_ticket_statuses", "brain_ticket_labels",
          "brain_tickets", "brain_ticket_comments", "brain_ticket_links", "brain_ticket_events")


def migration_path() -> Path:
    import brain_core
    return Path(brain_core.__file__).resolve().parent / "db" / "migrations" / f"{MIGRATION_VERSION}.sql"


_SCHEMA_PROBE = "SELECT " + " AND ".join(f"to_regclass('public.{t}') IS NOT NULL" for t in TABLES)


def ensure_tickets_tables(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0007 when the database does not have it yet (SPEC §49.4 pattern).

    A read-only probe first; 0007 only creates tables, so even the apply path
    takes no lock on a table older images use. Needs 0006 (brain_projects):
    without it nothing is done and the next start tries again."""
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(_SCHEMA_PROBE)
            row = cur.fetchone()
            present = bool(row and row[0])
            cur.execute("SELECT to_regclass('public.brain_projects') IS NOT NULL")
            r2 = cur.fetchone()
            has_projects = bool(r2 and r2[0])
        conn.rollback()
        if present:
            return "present"
        if not has_projects:
            log("tickets: schema 0007 waits for 0006 (brain_projects missing)")
            return "waiting"
        sql = migration_path().read_text(encoding="utf-8")
        from brain_core.db import migrate as _mig
        with conn.cursor() as cur:
            cur.execute(sql)
            cur.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
            has = cur.fetchone()
            if has and has[0]:
                cur.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s) "
                            "ON CONFLICT (version) DO NOTHING",
                            (MIGRATION_VERSION, _mig.compute_checksum(sql)))
        conn.commit()
        log(f"tickets: schema {MIGRATION_VERSION} applied")
        return "applied"
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()


_TRASH_PROBE = ("SELECT count(*) = 4 FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name IN ('brain_tickets', 'brain_ticket_comments') "
                "AND column_name IN ('deleted_at', 'deleted_by')")


def ensure_trash_columns(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0011 when missing (SPEC §74, the §49.4 pattern): a read-only probe
    first, so a database that has it takes no ALTER (no lock) at start. Needs
    0007 (the ticket tables): without it nothing is done."""
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(_TRASH_PROBE)
            row = cur.fetchone()
            cur.execute("SELECT to_regclass('public.brain_ticket_comments') IS NOT NULL")
            r2 = cur.fetchone()
        conn.rollback()
        if row and row[0]:
            return "present"
        if not (r2 and r2[0]):
            log("tickets: schema 0011 waits for 0007")
            return "waiting"
        import brain_core
        sql = (Path(brain_core.__file__).resolve().parent / "db" / "migrations"
               / f"{TRASH_VERSION}.sql").read_text(encoding="utf-8")
        from brain_core.db import migrate as _mig
        with conn.cursor() as cur:
            cur.execute(sql)
            cur.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
            has = cur.fetchone()
            if has and has[0]:
                cur.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s) "
                            "ON CONFLICT (version) DO NOTHING",
                            (TRASH_VERSION, _mig.compute_checksum(sql)))
        conn.commit()
        log(f"tickets: schema {TRASH_VERSION} applied")
        return "applied"
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()


_GOALS_PROBE = ("SELECT to_regclass('public.brain_project_goals') IS NOT NULL AND "
                "count(*) = 1 FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = 'brain_tickets' AND column_name = 'goal_id'")


def ensure_goals_schema(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0013 when missing (SPEC §106.1, the §49.4 pattern): a read-only probe
    first, so a database that has it takes no ALTER (no lock) at start. Needs
    0007 (the ticket tables): without it nothing is done."""
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(_GOALS_PROBE)
            row = cur.fetchone()
            cur.execute("SELECT to_regclass('public.brain_tickets') IS NOT NULL")
            r2 = cur.fetchone()
        conn.rollback()
        if row and row[0]:
            return "present"
        if not (r2 and r2[0]):
            log("tickets: schema 0013 waits for 0007 (brain_tickets missing)")
            return "waiting"
        import brain_core
        sql = (Path(brain_core.__file__).resolve().parent / "db" / "migrations"
               / f"{GOALS_VERSION}.sql").read_text(encoding="utf-8")
        from brain_core.db import migrate as _mig
        with conn.cursor() as cur:
            cur.execute(sql)
            cur.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
            has = cur.fetchone()
            if has and has[0]:
                cur.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s) "
                            "ON CONFLICT (version) DO NOTHING",
                            (GOALS_VERSION, _mig.compute_checksum(sql)))
        conn.commit()
        log(f"tickets: schema {GOALS_VERSION} applied")
        return "applied"
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()


# ── Storage ──────────────────────────────────────────────────────────────────

TICKET_FIELDS = ("id", "project_id", "number", "type", "title", "body", "status",
                 "status_category", "priority", "assignee", "assignee_external", "reporter",
                 "reporter_external", "labels", "parent_id", "due", "estimate", "origin",
                 "trust", "version", "created_at", "updated_at", "closed_at")
#: Columns a PATCH / transition / workflow change may write.
WRITABLE = ("type", "title", "body", "status", "status_category", "priority", "assignee",
            "labels", "parent_id", "due", "estimate", "closed_at", "goal_id")

def _select() -> str:
    """The ticket SELECT; with the trash on it also reads who trashed it, when;
    with goals on it also reads goal_id."""
    sel = ("SELECT " + ", ".join(f"t.{c}" for c in TICKET_FIELDS) +
           ", p.space_id, p.key, p.slug" + (", t.deleted_at, t.deleted_by" if TRASH["on"] else "") +
           ("" if not GOALS["on"] else ", t.goal_id") +
           " FROM brain_tickets t JOIN brain_projects p ON p.id = t.project_id ")
    return sel


def _ticket(r) -> Dict[str, Any]:
    n = len(TICKET_FIELDS)
    d = dict(zip(TICKET_FIELDS, r[:n]))
    d["labels"] = list(d.get("labels") or [])
    for k in ("due", "created_at", "updated_at", "closed_at"):
        d[k] = _iso(d.get(k))
    d["space_id"], d["project_key"], d["project_slug"] = r[n:n + 3]
    idx = n + 3
    if TRASH["on"]:
        d["deleted_at"], d["deleted_by"] = _iso(r[idx]), r[idx + 1]
        idx += 2
    else:
        d.pop("deleted_at", None)
        d.pop("deleted_by", None)
    if GOALS["on"]:
        d["goal_id"] = r[idx] if idx < len(r) else None
    else:
        d.pop("goal_id", None)
    return d


_COMMENT_COLS = "id, ticket_id, author, author_external, body, origin, trust, created_at, edited_at"


def _comment(r) -> Dict[str, Any]:
    d = dict(zip([c.strip() for c in _COMMENT_COLS.split(",")], r))
    d["created_at"], d["edited_at"] = _iso(d["created_at"]), _iso(d["edited_at"])
    return d


class PgTicketStore:
    """Postgres store: one connection per call, one transaction per change
    (the change, its label catalogue entries and its event together)."""

    def __init__(self, get_pg_conn: Callable[[], Any]):
        self._conn = get_pg_conn

    def _q(self, sql: str, args: Tuple = (), one: bool = False):
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, args)
                rows = cur.fetchall()
            conn.rollback()
        finally:
            conn.close()
        return (rows[0] if rows else None) if one else rows

    def _tx(self, fn):
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                out = fn(cur)
            conn.commit()
            return out
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _event(cur, ev: Mapping[str, Any]) -> None:
        cur.execute("INSERT INTO brain_ticket_events (ticket_id, project_id, actor, via, kind, diff) "
                    "VALUES (%s,%s,%s,%s,%s,%s)",
                    (ev["ticket_id"], ev["project_id"], ev["actor"], ev.get("via") or None,
                     ev["kind"], json.dumps(ev.get("diff") or {}, default=str)))
        if OUTBOX["on"]:
            import ticket_sync
            ticket_sync.enqueue(cur, ev)

    @staticmethod
    def _labels(cur, project_id: str, names: Sequence[str]) -> None:
        for n in names or ():
            cur.execute("INSERT INTO brain_ticket_labels (project_id, name) VALUES (%s,%s) "
                        "ON CONFLICT DO NOTHING", (project_id, n))

    # -- workflow -----------------------------------------------------------------
    def workflow(self, project_id: str) -> Tuple[tk.Status, ...]:
        rows = self._q("SELECT id, name, category FROM brain_ticket_statuses WHERE project_id=%s "
                       "ORDER BY position, id", (project_id,))
        return tuple(tk.Status(*r) for r in rows) or tk.DEFAULT_WORKFLOW

    def has_custom_workflow(self, project_id: str) -> bool:
        return bool(self._q("SELECT 1 FROM brain_ticket_statuses WHERE project_id=%s LIMIT 1",
                            (project_id,), one=True))

    def status_counts(self, project_id: str) -> Dict[str, int]:
        return {r[0]: int(r[1]) for r in self._q(
            "SELECT status, count(*) FROM brain_tickets WHERE project_id=%s GROUP BY status",
            (project_id,))}

    def set_workflow(self, project_id: str, statuses: Sequence[tk.Status]) -> None:
        def run(cur):
            cur.execute("DELETE FROM brain_ticket_statuses WHERE project_id=%s", (project_id,))
            for i, s in enumerate(statuses):
                cur.execute("INSERT INTO brain_ticket_statuses (project_id, id, name, category, "
                            "position) VALUES (%s,%s,%s,%s,%s)",
                            (project_id, s.id, s.name, s.category, i))
                # A status that changed category drags its tickets along.
                cur.execute("UPDATE brain_tickets SET status_category=%s, "
                            "closed_at = CASE WHEN %s IN ('done','cancelled') "
                            "THEN COALESCE(closed_at, now()) ELSE NULL END, updated_at=now() "
                            "WHERE project_id=%s AND status=%s AND status_category<>%s",
                            (s.category, s.category, project_id, s.id, s.category))
        self._tx(run)

    # -- labels ---------------------------------------------------------------------
    def labels(self, project_id: str) -> List[Dict[str, Any]]:
        return [{"name": r[0], "color": r[1]} for r in self._q(
            "SELECT name, color FROM brain_ticket_labels WHERE project_id=%s ORDER BY lower(name)",
            (project_id,))]

    def set_label(self, project_id: str, name: str, color: Optional[str]) -> None:
        self._tx(lambda cur: cur.execute(
            "INSERT INTO brain_ticket_labels (project_id, name, color) VALUES (%s,%s,%s) "
            "ON CONFLICT (project_id, name) DO UPDATE SET color=EXCLUDED.color",
            (project_id, name, color)))

    def rename_label(self, project_id: str, old: str, new: str) -> bool:
        def run(cur):
            cur.execute("SELECT color FROM brain_ticket_labels WHERE project_id=%s AND name=%s",
                        (project_id, old))
            r = cur.fetchone()
            if not r:
                return False
            cur.execute("DELETE FROM brain_ticket_labels WHERE project_id=%s AND name=%s",
                        (project_id, old))
            cur.execute("INSERT INTO brain_ticket_labels (project_id, name, color) VALUES (%s,%s,%s) "
                        "ON CONFLICT (project_id, name) DO NOTHING", (project_id, new, r[0]))
            # Replace in place, drop a duplicate if the ticket already had `new`.
            cur.execute("UPDATE brain_tickets SET labels = (SELECT array_agg(DISTINCT x) FROM "
                        "unnest(array_replace(labels, %s, %s)) AS x), updated_at=now() "
                        "WHERE project_id=%s AND %s = ANY(labels)", (old, new, project_id, old))
            return True
        return bool(self._tx(run))

    def delete_label(self, project_id: str, name: str) -> bool:
        def run(cur):
            cur.execute("DELETE FROM brain_ticket_labels WHERE project_id=%s AND name=%s",
                        (project_id, name))
            n = cur.rowcount
            cur.execute("UPDATE brain_tickets SET labels = array_remove(labels, %s), updated_at=now() "
                        "WHERE project_id=%s AND %s = ANY(labels)", (name, project_id, name))
            return n or cur.rowcount
        return bool(self._tx(run))

    # -- goals (SPEC §106.1) -----------------------------------------------------------
    @staticmethod
    def _goal_sql(where: str) -> str:
        """Goals with their progress: live tickets linked to each (trashed ones
        left out when the trash exists); `cancelled` does not count in the total."""
        live = " AND t.deleted_at IS NULL" if TRASH["on"] else ""
        return ("SELECT g.id, g.project_id, g.title, g.description, g.target_date, g.status, "
                "g.position, g.created_by, g.created_at, g.updated_at, "
                f"count(t.id) FILTER (WHERE t.status_category = 'done'{live}), "
                f"count(t.id) FILTER (WHERE t.status_category <> 'cancelled'{live}) "
                "FROM brain_project_goals g LEFT JOIN brain_tickets t ON t.goal_id = g.id "
                f"WHERE {where} GROUP BY g.id ORDER BY g.position, g.created_at")

    @staticmethod
    def _goal(r) -> Dict[str, Any]:
        return {"id": r[0], "project_id": r[1], "title": r[2], "description": r[3],
                "target_date": _iso(r[4]), "status": r[5], "position": int(r[6]),
                "created_by": r[7], "created_at": _iso(r[8]), "updated_at": _iso(r[9]),
                "progress": {"done": int(r[10]), "total": int(r[11])}}

    def goals(self, project_id: str) -> List[Dict[str, Any]]:
        """Goals of the project, ordered by position and creation time."""
        if not GOALS["on"]:
            return []
        return [self._goal(r) for r in self._q(self._goal_sql("g.project_id = %s"), (project_id,))]

    def get_goal(self, project_id: str, goal_id: str) -> Optional[Dict[str, Any]]:
        """A goal of the project, with progress."""
        if not GOALS["on"]:
            return None
        r = self._q(self._goal_sql("g.project_id = %s AND g.id = %s"), (project_id, goal_id), one=True)
        return self._goal(r) if r else None

    def goal_count_active(self, project_id: str) -> int:
        """Count of non-dropped goals."""
        if not GOALS["on"]:
            return 0
        r = self._q("SELECT count(*) FROM brain_project_goals WHERE project_id=%s AND status<>'dropped'",
                    (project_id,), one=True)
        return int(r[0]) if r else 0

    def create_goal(self, row: Mapping[str, Any], event: Mapping[str, Any]) -> Dict[str, Any]:
        """Create a new goal, return the full goal record."""
        def run(cur):
            cur.execute(
                "INSERT INTO brain_project_goals (id, project_id, title, description, target_date, "
                "status, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (row["id"], row["project_id"], row["title"], row.get("description") or "",
                 row.get("target_date"), row.get("status") or "active", event["actor"]))
        self._tx(run)
        return self.get_goal(row["project_id"], row["id"])

    def update_goal(self, goal_id: str, fields: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        """Update a goal's fields, return the full goal record."""
        if not GOALS["on"]:
            return None
        allowed = ("title", "description", "target_date", "status", "position")
        sets = [f"{k}=%s" for k in fields if k in allowed]
        vals = [v for k, v in fields.items() if k in allowed]

        def run(cur):
            cur.execute(f"UPDATE brain_project_goals SET {', '.join(sets + ['updated_at=now()'])} "
                        "WHERE id=%s RETURNING project_id", (*vals, goal_id))
            r = cur.fetchone()
            return r[0] if r else None
        pid = self._tx(run)
        return self.get_goal(pid, goal_id) if pid else None

    def delete_goal(self, goal_id: str) -> bool:
        """Delete a goal; linked tickets' goal_id → NULL."""
        if not GOALS["on"]:
            return False
        def run(cur):
            cur.execute("UPDATE brain_tickets SET goal_id=NULL WHERE goal_id=%s", (goal_id,))
            cur.execute("DELETE FROM brain_project_goals WHERE id=%s", (goal_id,))
            return cur.rowcount
        return bool(self._tx(run))

    # -- tickets --------------------------------------------------------------------
    def ticket_count(self, project_id: str) -> int:
        try:
            r = self._q("SELECT count(*) FROM brain_tickets WHERE project_id=%s", (project_id,),
                        one=True)
        except Exception:  # noqa: BLE001 — table missing (0007 not applied): no tickets
            return 0
        return int(r[0]) if r else 0

    def _by_idempotency(self, row: Mapping[str, Any]) -> Optional[str]:
        r = self._q("SELECT id FROM brain_tickets WHERE project_id=%s AND reporter=%s "
                    "AND idempotency_key=%s", (row["project_id"], row["reporter"],
                                               row["idempotency_key"]), one=True)
        return r[0] if r else None

    def create_ticket(self, row: Mapping[str, Any], event: Mapping[str, Any]) -> Tuple[str, bool]:
        """(ticket id, created). A replay with the same idempotency key returns
        the first ticket and writes nothing."""
        def run(cur):
            if row.get("idempotency_key"):
                cur.execute("SELECT id FROM brain_tickets WHERE project_id=%s AND reporter=%s "
                            "AND idempotency_key=%s",
                            (row["project_id"], row["reporter"], row["idempotency_key"]))
                hit = cur.fetchone()
                if hit:
                    return hit[0], False
            cur.execute("INSERT INTO brain_ticket_counters (project_id, next_number) VALUES (%s, 2) "
                        "ON CONFLICT (project_id) DO UPDATE SET "
                        "next_number = brain_ticket_counters.next_number + 1 "
                        "RETURNING next_number - 1", (row["project_id"],))
            number = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO brain_tickets (id, project_id, number, type, title, body, status, "
                "status_category, priority, assignee, reporter, labels, parent_id, due, estimate, "
                "origin, trust, idempotency_key, closed_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,"
                "%s,%s,%s,%s,%s,%s,%s,%s, CASE WHEN %s THEN now() ELSE NULL END)",
                (row["id"], row["project_id"], number, row["type"], row["title"], row["body"],
                 row["status"], row["status_category"], row["priority"], row.get("assignee"),
                 row["reporter"], list(row.get("labels") or []), row.get("parent_id"),
                 row.get("due"), row.get("estimate"), row.get("origin") or "native",
                 row.get("trust") or "member", row.get("idempotency_key"),
                 row["status_category"] in tk.CLOSED_CATEGORIES))
            self._labels(cur, row["project_id"], row.get("labels") or ())
            diff = {**(event.get("diff") or {}), "number": number}
            if GOALS["on"] and row.get("goal_id"):
                cur.execute("UPDATE brain_tickets SET goal_id=%s WHERE id=%s",
                            (row["goal_id"], row["id"]))
                diff["goal_id"] = row["goal_id"]
            self._event(cur, {**event, "ticket_id": row["id"], "project_id": row["project_id"],
                              "diff": diff})
            return row["id"], True
        try:
            return self._tx(run)
        except Exception as e:
            # Two retries racing on the same key: the unique index decides.
            if row.get("idempotency_key") and getattr(e, "pgcode", "") == "23505":
                tid = self._by_idempotency(row)
                if tid:
                    return tid, False
            raise

    def get_ticket(self, space_id: str, ticket_id: str,
                   trashed: bool = False) -> Optional[Dict[str, Any]]:
        """A live ticket of the space; `trashed=True`: one in the trash instead."""
        cond = " AND t.deleted_at IS NOT NULL" if trashed else _live()
        if trashed and not TRASH["on"]:
            return None
        r = self._q(_select() + "WHERE p.space_id=%s AND t.id=%s" + cond, (space_id, ticket_id), one=True)
        return _ticket(r) if r else None

    def get_ticket_by_key(self, space_id: str, project_key: str, number: int
                          ) -> Optional[Dict[str, Any]]:
        r = self._q(_select() + "WHERE p.space_id=%s AND upper(p.key)=%s AND t.number=%s" + _live(),
                    (space_id, project_key.upper(), int(number)), one=True)
        return _ticket(r) if r else None

    def list_tickets(self, space_id: str, project_ids: Optional[Sequence[str]],
                     f: Mapping[str, Any], limit: int,
                     cursor: Optional[Tuple[str, str]] = None) -> List[Dict[str, Any]]:
        if project_ids is not None and not project_ids:
            return []
        where, args = ["p.space_id=%s" + _live()], [space_id]
        if project_ids is not None:
            where.append("t.project_id = ANY(%s)")
            args.append(list(project_ids))
        for col in ("project_id", "status", "status_category", "type", "reporter"):
            if f.get(col):
                where.append(f"t.{col}=%s")
                args.append(f[col])
        if f.get("open"):
            where.append("t.status_category NOT IN ('done','cancelled')")
        if f.get("assignee") == "":
            where.append("t.assignee IS NULL")
        elif f.get("assignee"):
            where.append("t.assignee=%s")
            args.append(f["assignee"])
        if f.get("label"):
            where.append("%s = ANY(t.labels)")
            args.append(f["label"])
        if f.get("q"):
            where.append("t.search @@ plainto_tsquery('simple', %s)")
            args.append(f["q"])
        if f.get("updated_since"):
            where.append("t.updated_at >= %s::timestamptz")
            args.append(f["updated_since"])
        if cursor:
            where.append("(t.updated_at, t.id) < (%s::timestamptz, %s)")
            args.extend(cursor)
        sql = (_select() + "WHERE " + " AND ".join(where) +
               " ORDER BY t.updated_at DESC, t.id DESC LIMIT %s")
        return [_ticket(r) for r in self._q(sql, (*args, int(limit)))]

    def update_ticket(self, ticket_id: str, version: Optional[int], fields: Mapping[str, Any],
                      event: Mapping[str, Any]) -> bool:
        """False when `version` is given and is not the current one."""
        bad = set(fields) - set(WRITABLE)
        assert not bad, bad

        def run(cur):
            sets = [f"{k}=%s" for k in fields]
            vals = [list(v) if k == "labels" else v for k, v in fields.items()]
            sql = (f"UPDATE brain_tickets SET {', '.join(sets + ['version=version+1', 'updated_at=now()'])} "
                   "WHERE id=%s" + (" AND version=%s" if version is not None else "") +
                   " RETURNING project_id")
            cur.execute(sql, (*vals, ticket_id, *([int(version)] if version is not None else [])))
            r = cur.fetchone()
            if not r:
                return False
            if "labels" in fields:
                self._labels(cur, r[0], fields["labels"])
            self._event(cur, {**event, "ticket_id": ticket_id, "project_id": r[0]})
            return True
        return bool(self._tx(run))

    def delete_ticket(self, ticket_id: str) -> bool:
        """Permanent: the row and, by cascade, its comments, links, events,
        attachments' metadata and tracker mapping (never the remote issue)."""
        def run(cur):
            cur.execute("DELETE FROM brain_tickets WHERE id=%s", (ticket_id,))
            return cur.rowcount
        return bool(self._tx(run))

    # -- the trash (SPEC §74) ---------------------------------------------------------
    def trash_ticket(self, ticket_id: str, actor: str, event: Mapping[str, Any]) -> Optional[str]:
        """Into the trash; the deletion time (ISO), or None when it was not live."""
        def run(cur):
            cur.execute("UPDATE brain_tickets SET deleted_at=now(), deleted_by=%s "
                        "WHERE id=%s AND deleted_at IS NULL RETURNING project_id, deleted_at",
                        (actor, ticket_id))
            r = cur.fetchone()
            if not r:
                return None
            self._event(cur, {**event, "ticket_id": ticket_id, "project_id": r[0]})
            return _iso(r[1])
        return self._tx(run)

    def restore_ticket(self, ticket_id: str, event: Mapping[str, Any]) -> bool:
        def run(cur):
            cur.execute("UPDATE brain_tickets SET deleted_at=NULL, deleted_by=NULL "
                        "WHERE id=%s AND deleted_at IS NOT NULL RETURNING project_id", (ticket_id,))
            r = cur.fetchone()
            if not r:
                return False
            self._event(cur, {**event, "ticket_id": ticket_id, "project_id": r[0]})
            return True
        return bool(self._tx(run))

    def purge_ticket(self, ticket_id: str) -> bool:
        """Delete forever a ticket that is in the trash (never a live one)."""
        def run(cur):
            cur.execute("DELETE FROM brain_tickets WHERE id=%s AND deleted_at IS NOT NULL", (ticket_id,))
            return cur.rowcount
        return bool(self._tx(run))

    def trash_comment(self, comment_id: str, actor: str, event: Mapping[str, Any]) -> Optional[str]:
        def run(cur):
            cur.execute("UPDATE brain_ticket_comments SET deleted_at=now(), deleted_by=%s "
                        "WHERE id=%s AND deleted_at IS NULL RETURNING deleted_at", (actor, comment_id))
            r = cur.fetchone()
            if not r:
                return None
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (event["ticket_id"],))
            self._event(cur, event)
            return _iso(r[0])
        return self._tx(run)

    def restore_comment(self, comment_id: str, event: Mapping[str, Any]) -> bool:
        def run(cur):
            cur.execute("UPDATE brain_ticket_comments SET deleted_at=NULL, deleted_by=NULL "
                        "WHERE id=%s AND deleted_at IS NOT NULL", (comment_id,))
            if not cur.rowcount:
                return False
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (event["ticket_id"],))
            self._event(cur, event)
            return True
        return bool(self._tx(run))

    def purge_comment(self, comment_id: str, event: Mapping[str, Any]) -> bool:
        """Delete forever a comment in the trash. A comment WE published on the
        tracker is deleted there too, as a delete always did (SPEC §69)."""
        def run(cur):
            cur.execute("SELECT 1 FROM brain_ticket_comments WHERE id=%s AND deleted_at IS NOT NULL "
                        "FOR UPDATE", (comment_id,))
            if not cur.fetchone():
                return False
            if OUTBOX["on"]:
                import ticket_sync
                ticket_sync.before_comment_delete(cur, event["ticket_id"], comment_id)
            cur.execute("DELETE FROM brain_ticket_comments WHERE id=%s", (comment_id,))
            self._event(cur, event)
            return True
        return bool(self._tx(run))

    _TRASH_T = ("SELECT t.id, t.project_id, t.number, t.title, t.deleted_at, t.deleted_by, t.reporter, "
                "p.key FROM brain_tickets t JOIN brain_projects p ON p.id = t.project_id "
                "WHERE p.space_id=%s AND t.deleted_at IS NOT NULL")
    _TRASH_C = ("SELECT c.id, c.ticket_id, t.project_id, t.number, t.title, c.author, c.body, "
                "c.deleted_at, c.deleted_by, p.key FROM brain_ticket_comments c "
                "JOIN brain_tickets t ON t.id = c.ticket_id JOIN brain_projects p ON p.id = t.project_id "
                "WHERE p.space_id=%s AND c.deleted_at IS NOT NULL AND t.deleted_at IS NULL")

    def trash(self, space_id: str, project_ids: Optional[Sequence[str]]) -> Dict[str, List[Dict[str, Any]]]:
        """The space's trashed tickets, and the trashed comments of its live
        tickets (a trashed ticket's comments go and come back with it); newest
        deletion first. Callers filter by right."""
        if not TRASH["on"] or (project_ids is not None and not project_ids):
            return {"tickets": [], "comments": []}
        extra, args = "", [space_id]
        if project_ids is not None:
            extra, args = " AND t.project_id = ANY(%s)", [space_id, list(project_ids)]
        tickets = [{"id": r[0], "project_id": r[1], "number": r[2], "title": r[3],
                    "deleted_at": _iso(r[4]), "deleted_by": r[5], "reporter": r[6],
                    "key": tk.ticket_key(r[7], r[2])}
                   for r in self._q(self._TRASH_T + extra + " ORDER BY t.deleted_at DESC, t.id", tuple(args))]
        comments = [{"id": r[0], "ticket_id": r[1], "project_id": r[2], "ticket_title": r[4],
                     "author": r[5], "body": r[6], "deleted_at": _iso(r[7]), "deleted_by": r[8],
                     "ticket_key": tk.ticket_key(r[9], r[3])}
                    for r in self._q(self._TRASH_C + extra + " ORDER BY c.deleted_at DESC, c.id", tuple(args))]
        return {"tickets": tickets, "comments": comments}

    def trashed_comment(self, space_id: str, comment_id: str) -> Optional[Dict[str, Any]]:
        if not TRASH["on"]:
            return None
        r = self._q(self._TRASH_C + " AND c.id=%s", (space_id, comment_id), one=True)
        if not r:
            return None
        return {"id": r[0], "ticket_id": r[1], "project_id": r[2], "ticket_title": r[4],
                "author": r[5], "deleted_at": _iso(r[7]), "deleted_by": r[8],
                "ticket_key": tk.ticket_key(r[9], r[3])}

    def purge_expired(self, days: int) -> Dict[str, int]:
        """The daily purge: what has been in the trash longer than `days`.
        Comments one by one (a published one is deleted on the tracker too)."""
        if not TRASH["on"]:
            return {"tickets": 0, "comments": 0}
        old = self._q("SELECT c.id, c.ticket_id, t.project_id FROM brain_ticket_comments c "
                      "JOIN brain_tickets t ON t.id = c.ticket_id WHERE c.deleted_at IS NOT NULL "
                      "AND t.deleted_at IS NULL AND c.deleted_at < now() - make_interval(days => %s)",
                      (int(days),))
        n_c = sum(1 for cid, tid, pid in old if self.purge_comment(
            cid, {"ticket_id": tid, "project_id": pid, "actor": "system:trash", "via": "trash",
                  "kind": "comment_delete", "diff": {"comment_id": cid, "purged": True}}))

        def run(cur):
            cur.execute("DELETE FROM brain_tickets WHERE deleted_at IS NOT NULL "
                        "AND deleted_at < now() - make_interval(days => %s)", (int(days),))
            return cur.rowcount
        return {"tickets": int(self._tx(run) or 0), "comments": n_c}

    # -- comments -------------------------------------------------------------------
    def comments(self, ticket_id: str) -> List[Dict[str, Any]]:
        return [_comment(r) for r in self._q(
            f"SELECT {_COMMENT_COLS} FROM brain_ticket_comments c WHERE ticket_id=%s" + _live("c") +
            " ORDER BY created_at, id", (ticket_id,))]

    def get_comment(self, ticket_id: str, comment_id: str) -> Optional[Dict[str, Any]]:
        r = self._q(f"SELECT {_COMMENT_COLS} FROM brain_ticket_comments c WHERE ticket_id=%s AND id=%s"
                    + _live("c"), (ticket_id, comment_id), one=True)
        return _comment(r) if r else None

    def add_comment(self, row: Mapping[str, Any], event: Mapping[str, Any]) -> None:
        def run(cur):
            cur.execute("INSERT INTO brain_ticket_comments (id, ticket_id, author, body, origin, trust) "
                        "VALUES (%s,%s,%s,%s,%s,%s)",
                        (row["id"], row["ticket_id"], row["author"], row["body"],
                         row.get("origin") or "native", row.get("trust") or "member"))
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (row["ticket_id"],))
            self._event(cur, event)
        self._tx(run)

    def update_comment(self, comment_id: str, body: str, event: Mapping[str, Any]) -> None:
        def run(cur):
            cur.execute("UPDATE brain_ticket_comments SET body=%s, edited_at=now() WHERE id=%s",
                        (body, comment_id))
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (event["ticket_id"],))
            self._event(cur, event)
        self._tx(run)

    def delete_comment(self, comment_id: str, event: Mapping[str, Any]) -> None:
        def run(cur):
            if OUTBOX["on"]:
                import ticket_sync
                ticket_sync.before_comment_delete(cur, event["ticket_id"], comment_id)
            cur.execute("DELETE FROM brain_ticket_comments WHERE id=%s", (comment_id,))
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (event["ticket_id"],))
            self._event(cur, event)
        self._tx(run)

    # -- links -------------------------------------------------------------------------
    def links(self, ticket_id: str) -> List[Dict[str, Any]]:
        return [{"kind": r[0], "ref": r[1], "relation": r[2], "meta": r[3] or {},
                 "created_by": r[4], "created_at": _iso(r[5])}
                for r in self._q("SELECT kind, ref, relation, meta, created_by, created_at "
                                 "FROM brain_ticket_links WHERE ticket_id=%s ORDER BY created_at, "
                                 "kind, ref", (ticket_id,))]

    def add_link(self, ticket_id: str, link: Mapping[str, Any], event: Mapping[str, Any]) -> bool:
        def run(cur):
            cur.execute("INSERT INTO brain_ticket_links (ticket_id, kind, ref, relation, meta, created_by) "
                        "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (ticket_id, kind, ref) DO UPDATE "
                        "SET relation=EXCLUDED.relation, meta=EXCLUDED.meta RETURNING (xmax = 0)",
                        (ticket_id, link["kind"], link["ref"], link.get("relation"),
                         json.dumps(dict(link.get("meta") or {})), event["actor"]))
            new = bool(cur.fetchone()[0])
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (ticket_id,))
            self._event(cur, event)
            return new
        return bool(self._tx(run))

    def remove_link(self, ticket_id: str, kind: str, ref: str, event: Mapping[str, Any]) -> bool:
        def run(cur):
            cur.execute("DELETE FROM brain_ticket_links WHERE ticket_id=%s AND kind=%s AND ref=%s",
                        (ticket_id, kind, ref))
            if not cur.rowcount:
                return False
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (ticket_id,))
            self._event(cur, event)
            return True
        return bool(self._tx(run))

    # -- events ------------------------------------------------------------------------
    def events(self, ticket_id: str, after: int = 0, limit: int = 200) -> List[Dict[str, Any]]:
        return [{"seq": r[0], "actor": r[1], "via": r[2], "kind": r[3], "diff": r[4] or {},
                 "at": _iso(r[5])}
                for r in self._q("SELECT seq, actor, via, kind, diff, at FROM brain_ticket_events "
                                 "WHERE ticket_id=%s AND seq > %s ORDER BY seq LIMIT %s",
                                 (ticket_id, int(after), int(limit)))]


    # -- hand-off records (SPEC §427): brain_ticket_assignments, migration 0019 ------------------
    # The trail is rows of brain_ticket_events (kind handoff.*), written here with a plain INSERT: the
    # tracker outbox never sees them, and an event is never updated or deleted.
    _ASG = ("a.id, a.ticket_id, a.root_id, a.parent_id, a.depth, a.origin, a.requester, a.assignee, a.mode, "
            "a.status, a.outcome, a.result, a.restarts, a.done_when, a.created_at, a.updated_at, "
            "p.key, t.number, p.id, p.space_id, t.status_category, t.labels")
    _ASG_FROM = (" FROM brain_ticket_assignments a JOIN brain_tickets t ON t.id = a.ticket_id "
                 "JOIN brain_projects p ON p.id = t.project_id ")

    @staticmethod
    def _asg(r) -> Dict[str, Any]:
        return {"id": r[0], "ticket_id": r[1], "root_id": r[2], "parent_id": r[3], "depth": r[4],
                "origin": r[5], "requester": r[6], "assignee": r[7], "mode": r[8], "status": r[9],
                "outcome": r[10], "result": r[11], "restarts": r[12], "done_when": r[13],
                "created_at": _iso(r[14]), "updated_at": _iso(r[15]),
                "ticket": tk.ticket_key(r[16], r[17]), "project_id": r[18], "space_id": r[19],
                "ticket_category": r[20],
                "proposed_done": asg.PROPOSED_LABEL in (r[21] or [])}

    @staticmethod
    def _asg_event(cur, ev: Mapping[str, Any]) -> None:
        cur.execute("INSERT INTO brain_ticket_events (ticket_id, project_id, actor, via, kind, diff) "
                    "VALUES (%s,%s,%s,%s,%s,%s)",
                    (ev["ticket_id"], ev["project_id"], ev["actor"], ev.get("via") or None, ev["kind"],
                     json.dumps(ev.get("diff") or {}, default=str)))

    def get_assignment(self, space_id: str, aid: str) -> Optional[Dict[str, Any]]:
        r = self._q("SELECT " + self._ASG + self._ASG_FROM + "WHERE p.space_id=%s AND a.id=%s" + _live(),
                    (space_id, aid), one=True)
        return self._asg(r) if r else None

    def ticket_assignments(self, ticket_id: str) -> List[Dict[str, Any]]:
        return [self._asg(r) for r in self._q(
            "SELECT " + self._ASG + self._ASG_FROM + "WHERE a.ticket_id=%s ORDER BY a.created_at, a.id",
            (ticket_id,))]

    def list_assignments(self, space_id: str, project_ids: Optional[Sequence[str]], assignee: Optional[str],
                         status: Optional[str], limit: int) -> List[Dict[str, Any]]:
        if project_ids is not None and not project_ids:
            return []
        where, args = ["p.space_id=%s" + _live()], [space_id]
        if project_ids is not None:
            where.append("t.project_id = ANY(%s)")
            args.append(list(project_ids))
        if assignee:
            where.append("a.assignee=%s")
            args.append(assignee)
        if status:
            where.append("a.status=%s")
            args.append(status)
        return [self._asg(r) for r in self._q(
            "SELECT " + self._ASG + self._ASG_FROM + "WHERE " + " AND ".join(where) +
            " ORDER BY a.updated_at DESC, a.id LIMIT %s", (*args, int(limit)))]

    def create_assignment(self, row: Mapping[str, Any], event: Mapping[str, Any]) -> Dict[str, Any]:
        """Insert one assignment and its event. The parent is locked while its children are counted, so two
        concurrent hand-offs cannot both take the last slot (fan-out cap)."""
        def run(cur):
            if row.get("parent_id"):
                cur.execute("SELECT id FROM brain_ticket_assignments WHERE id=%s FOR UPDATE", (row["parent_id"],))
                if cur.fetchone() is None:
                    raise asg.AssignmentError("the parent hand-off does not exist", "handoff.not_found", 404)
                cur.execute("SELECT count(*) FROM brain_ticket_assignments WHERE parent_id=%s", (row["parent_id"],))
                if int(cur.fetchone()[0]) >= asg.MAX_FANOUT:
                    raise asg.AssignmentError(f"a hand-off has at most {asg.MAX_FANOUT} children",
                                              "handoff.too_wide")
            cur.execute("INSERT INTO brain_ticket_assignments (id, ticket_id, root_id, parent_id, depth, origin, "
                        "requester, assignee, mode, status, done_when) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued',%s)",
                        (row["id"], row["ticket_id"], row["root_id"], row.get("parent_id"), row["depth"],
                         row["origin"], row["requester"], row["assignee"], row["mode"], row.get("done_when")))
            self._asg_event(cur, event)
        self._tx(run)
        return self._asg(self._q("SELECT " + self._ASG + self._ASG_FROM + "WHERE a.id=%s", (row["id"],), one=True))

    def update_assignment(self, aid: str, expect_status: str, fields: Mapping[str, Any],
                          event: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        """Compare-and-set on the status: None when the assignment is no longer in `expect_status`."""
        sets = ["updated_at=now()"]
        args: List[Any] = []
        for k in ("status", "outcome", "result"):
            if k in fields:
                sets.append(f"{k}=%s")
                args.append(fields[k])

        def run(cur):
            cur.execute("UPDATE brain_ticket_assignments SET " + ", ".join(sets) + " WHERE id=%s AND status=%s",
                        (*args, aid, expect_status))
            if cur.rowcount != 1:
                return False
            self._asg_event(cur, event)
            return True
        if not self._tx(run):
            return None
        return self._asg(self._q("SELECT " + self._ASG + self._ASG_FROM + "WHERE a.id=%s", (aid,), one=True))

    def restart_assignment(self, aid: str, ev_rerun: Mapping[str, Any], ev_fail: Mapping[str, Any]
                           ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """SPEC §427 restart rule, atomic: a `running` assignment cut by a restart goes back to `queued` ONCE
        (restarts 0 -> 1); cut again, it is `failed` with the warning. Never a third try. `ignore` when it was
        not running (someone else already decided)."""
        def run(cur):
            cur.execute("SELECT status, restarts FROM brain_ticket_assignments WHERE id=%s FOR UPDATE", (aid,))
            r = cur.fetchone()
            if r is None:
                return "ignore"
            d = asg.restart_decision(r[0], r[1])
            if d == "rerun":
                cur.execute("UPDATE brain_ticket_assignments SET status='queued', restarts=restarts+1, "
                            "updated_at=now() WHERE id=%s", (aid,))
                self._asg_event(cur, ev_rerun)
            elif d == "fail":
                cur.execute("UPDATE brain_ticket_assignments SET status='failed', outcome=%s, updated_at=now() "
                            "WHERE id=%s", (asg.FAIL_WARNING, aid))
                self._asg_event(cur, ev_fail)
            return d
        d = self._tx(run)
        row = self._q("SELECT " + self._ASG + self._ASG_FROM + "WHERE a.id=%s", (aid,), one=True)
        return d, (self._asg(row) if row else None)

    def running_assignments(self, limit: int) -> List[Dict[str, Any]]:
        """Every `running` assignment of every work space (service only: the recovery after a restart)."""
        out = []
        for r in self._q(
                "SELECT " + self._ASG + ", (SELECT e.actor FROM brain_ticket_events e WHERE e.ticket_id = a.ticket_id "
                "AND e.kind = 'handoff.created' AND e.diff->>'assignment' = a.id ORDER BY e.seq LIMIT 1)" +
                self._ASG_FROM + "WHERE a.status='running'" + _live() + " ORDER BY a.updated_at LIMIT %s",
                (int(limit),)):
            d = self._asg(r)
            d["person"] = r[22]
            out.append(d)
        return out

    # -- feeds (SPEC §59) ----------------------------------------------------------------
    def feed(self, space_id: str, project_ids: Optional[Sequence[str]], after: int,
             limit: int) -> List[Dict[str, Any]]:
        """Events of the space's tickets after `seq`, oldest first (the space is
        the ticket's project's NOW: a moved project's history moves with it)."""
        if project_ids is not None and not project_ids:
            return []
        where, args = ["p.space_id=%s" + _live(), "e.seq > %s"], [space_id, int(after)]
        if project_ids is not None:
            where.append("t.project_id = ANY(%s)")
            args.append(list(project_ids))
        rows = self._q("SELECT e.seq, e.ticket_id, t.project_id, e.actor, e.via, e.kind, e.diff, "
                       "e.at, t.number, p.key FROM brain_ticket_events e "
                       "JOIN brain_tickets t ON t.id = e.ticket_id "
                       "JOIN brain_projects p ON p.id = t.project_id WHERE " + " AND ".join(where) +
                       " ORDER BY e.seq LIMIT %s", (*args, int(limit)))
        return [{"seq": r[0], "ticket_id": r[1], "project_id": r[2], "actor": r[3], "via": r[4],
                 "kind": r[5], "diff": r[6] or {}, "at": _iso(r[7]),
                 "key": tk.ticket_key(r[9], r[8])} for r in rows]

    def events_since(self, after: int, limit: int) -> List[Dict[str, Any]]:
        """Every work space's events after `seq`, with what a notifier needs
        (service only: brain-assist's notifications, SPEC §59)."""
        rows = self._q(
            "SELECT e.seq, e.ticket_id, t.project_id, p.space_id, s.name, e.actor, e.via, e.kind, "
            "e.diff, e.at, t.number, p.key, t.title, t.reporter, t.assignee, t.status_category, "
            "t.trust, p.name FROM brain_ticket_events e "
            "JOIN brain_tickets t ON t.id = e.ticket_id "
            "JOIN brain_projects p ON p.id = t.project_id "
            "JOIN brain_spaces s ON s.id = p.space_id "
            "WHERE e.seq > %s AND s.kind = 'work'" + _live() + " ORDER BY e.seq LIMIT %s",
            (int(after), int(limit)))
        return [{"seq": r[0], "ticket_id": r[1], "project_id": r[2], "space_id": r[3],
                 "space_name": r[4], "actor": r[5], "via": r[6], "kind": r[7], "diff": r[8] or {},
                 "at": _iso(r[9]), "key": tk.ticket_key(r[11], r[10]), "title": r[12],
                 "reporter": r[13], "assignee": r[14], "status_category": r[15], "trust": r[16],
                 "project_name": r[17]} for r in rows]

    def feed_latest(self, space_id: str, project_ids: Optional[Sequence[str]],
                    n: int) -> List[Dict[str, Any]]:
        """The last `n` events (oldest first) — the hub's «recent activity»."""
        if project_ids is not None and not project_ids:
            return []
        where, args = ["p.space_id=%s" + _live()], [space_id]
        if project_ids is not None:
            where.append("t.project_id = ANY(%s)")
            args.append(list(project_ids))
        rows = self._q("SELECT e.seq, e.ticket_id, t.project_id, e.actor, e.via, e.kind, e.diff, "
                       "e.at, t.number, p.key FROM brain_ticket_events e "
                       "JOIN brain_tickets t ON t.id = e.ticket_id "
                       "JOIN brain_projects p ON p.id = t.project_id WHERE " + " AND ".join(where) +
                       " ORDER BY e.seq DESC LIMIT %s", (*args, int(n)))
        return [{"seq": r[0], "ticket_id": r[1], "project_id": r[2], "actor": r[3], "via": r[4],
                 "kind": r[5], "diff": r[6] or {}, "at": _iso(r[7]),
                 "key": tk.ticket_key(r[9], r[8])} for r in reversed(rows)]

    # -- attachments (SPEC §61: metadata here, bytes in brain-assist) ---------------------
    _ATT = "a.id, a.ticket_id, a.comment_id, a.name, a.mime, a.size, a.sha256, a.uploaded_by, a.created_at"

    @staticmethod
    def _att_live() -> str:
        """SPEC §74: the file of a trashed comment is hidden with it (kept on
        disk: `known_attachments` still lists it until the purge)."""
        return (" AND (a.comment_id IS NULL OR NOT EXISTS (SELECT 1 FROM brain_ticket_comments ac "
                "WHERE ac.id = a.comment_id AND ac.deleted_at IS NOT NULL))") if TRASH["on"] else ""

    @staticmethod
    def _att(r) -> Dict[str, Any]:
        return {"id": r[0], "ticket_id": r[1], "comment_id": r[2], "name": r[3], "mime": r[4],
                "size": int(r[5]), "sha256": r[6], "uploaded_by": r[7], "created_at": _iso(r[8])}

    def attachments(self, ticket_id: str) -> List[Dict[str, Any]]:
        try:
            rows = self._q(f"SELECT {self._ATT} FROM brain_ticket_attachments a WHERE a.ticket_id=%s "
                           + self._att_live() + " ORDER BY a.created_at, a.id", (ticket_id,))
        except Exception:  # noqa: BLE001 — 0008 not applied yet: none
            return []
        return [self._att(r) for r in rows]

    def get_attachment(self, space_id: str, att_id: str) -> Optional[Dict[str, Any]]:
        r = self._q(f"SELECT {self._ATT}, t.project_id FROM brain_ticket_attachments a "
                    "JOIN brain_tickets t ON t.id = a.ticket_id "
                    "JOIN brain_projects p ON p.id = t.project_id "
                    "WHERE p.space_id=%s AND a.id=%s" + _live() + self._att_live(),
                    (space_id, att_id), one=True)
        if not r:
            return None
        return {**self._att(r), "project_id": r[9]}

    def add_attachment(self, row: Mapping[str, Any], event: Mapping[str, Any]) -> None:
        def run(cur):
            cur.execute("INSERT INTO brain_ticket_attachments (id, ticket_id, comment_id, name, mime, "
                        "size, sha256, uploaded_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                        (row["id"], row["ticket_id"], row.get("comment_id"), row["name"],
                         row["mime"], int(row["size"]), row["sha256"], row["uploaded_by"]))
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (row["ticket_id"],))
            self._event(cur, event)
        self._tx(run)

    def delete_attachment(self, att_id: str, event: Mapping[str, Any]) -> bool:
        def run(cur):
            cur.execute("DELETE FROM brain_ticket_attachments WHERE id=%s", (att_id,))
            if not cur.rowcount:
                return False
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (event["ticket_id"],))
            self._event(cur, event)
            return True
        return bool(self._tx(run))

    def known_attachments(self, ids: Sequence[str]) -> List[str]:
        """The ids among `ids` that still have a metadata row (raises when the
        table is missing: the caller must not take that for «none»)."""
        return [r[0] for r in self._q("SELECT id FROM brain_ticket_attachments WHERE id = ANY(%s)",
                                      (list(ids),))]

    def max_seq(self) -> int:
        r = self._q("SELECT COALESCE(max(seq), 0) FROM brain_ticket_events", one=True)
        return int(r[0]) if r else 0


# ── Request bodies ───────────────────────────────────────────────────────────

class TicketCreate(BaseModel):
    title: str = Field(max_length=400)
    body: str = ""
    type: str = "task"
    priority: str = "none"
    status: Optional[str] = None
    assignee: Optional[str] = None
    labels: List[str] = Field(default_factory=list, max_length=50)
    parent_id: Optional[str] = None
    due: Optional[date] = None
    estimate: Optional[int] = None
    # SPEC §106.1: goal this ticket serves
    goal_id: Optional[str] = None
    # SPEC §69: «Pubblica su GitHub» — publish to the project's tracker when its
    # export setting is `ask` (ignored for `all` / `none`)
    export: Optional[bool] = None


class TicketPatch(BaseModel):
    title: Optional[str] = Field(default=None, max_length=400)
    body: Optional[str] = None
    type: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None
    assignee: Optional[str] = None
    labels: Optional[List[str]] = Field(default=None, max_length=50)
    parent_id: Optional[str] = None
    due: Optional[date] = None
    estimate: Optional[int] = None
    goal_id: Optional[str] = None
    version: Optional[int] = None


class GoalCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = ""
    target_date: Optional[date] = None
    status: str = "active"


class GoalPatch(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = None
    target_date: Optional[date] = None
    status: Optional[str] = None
    position: Optional[int] = None


class TransitionBody(BaseModel):
    status: str
    version: Optional[int] = None


class CommentBody(BaseModel):
    body: str
    # SPEC §85: brain-assist writes ERI's own replies (internal door, `via`
    # eri…): the author is ERI, the rights stay the person's
    as_eri: bool = False


class LinkBody(BaseModel):
    kind: str
    ref: str = Field(min_length=1, max_length=500)
    relation: Optional[str] = None
    meta: Dict[str, Any] = Field(default_factory=dict)


class StatusBody(BaseModel):
    id: str
    name: str
    category: str


class WorkflowBody(BaseModel):
    statuses: List[StatusBody] = Field(max_length=tk.MAX_STATUSES + 1)


class AttachmentBody(BaseModel):
    id: str
    name: str = Field(max_length=400)
    mime: str = Field(default="application/octet-stream", max_length=100)
    size: int = Field(ge=0, le=104857600)
    sha256: str
    comment_id: Optional[str] = None


class HandoffBody(BaseModel):
    to: str = Field(max_length=80)
    mode: str = Field(default="work", max_length=10)
    done_when: Optional[str] = Field(default=None, max_length=asg.MAX_TEXT)
    parent_assignment: Optional[str] = Field(default=None, max_length=40)
    origin: Optional[str] = Field(default=None, max_length=10)


class ReportBody(BaseModel):
    status: str = Field(max_length=12)
    result: Optional[str] = Field(default=None, max_length=8000)
    outcome: Optional[str] = Field(default=None, max_length=500)


class LabelBody(BaseModel):
    color: Optional[str] = None
    new_name: Optional[str] = None


# ── Cursor ───────────────────────────────────────────────────────────────────

def _enc_cursor(t: Mapping[str, Any]) -> str:
    raw = f"{t['updated_at']}|{t['id']}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _dec_cursor(c: str) -> Tuple[str, str]:
    try:
        raw = base64.urlsafe_b64decode(c + "=" * (-len(c) % 4)).decode()
        ts, tid = raw.rsplit("|", 1)
        datetime.fromisoformat(ts)
        if not tk.is_ticket_id(tid):
            raise ValueError
        return ts, tid
    except Exception:  # noqa: BLE001
        raise _err(422, "tickets.bad_cursor", "invalid cursor")


def _version(if_match: Optional[str], body_version: Optional[int]) -> Optional[int]:
    if body_version is not None:
        return int(body_version)
    v = (if_match or "").strip()
    if v.startswith("W/"):
        v = v[2:]
    v = v.strip('"')
    if not v:
        return None
    try:
        return int(v)
    except ValueError:
        raise _err(422, "tickets.bad_version", "If-Match: the ticket's version number")


_SECRETISH = ("token", "secret", "password", "authorization", "cookie")

#: SPEC §61: attachments per ticket, ids and digests.
MAX_ATTACHMENTS = 50
_ATT_ID_RE = re.compile(r"ta_[0-9A-HJKMNP-TV-Z]{26}")
_SHA_RE = re.compile(r"[0-9a-f]{64}")

#: The feed's long-poll (SPEC §59): at most this long, checking this often.
FEED_MAX_WAIT_S = 25.0
FEED_POLL_S = 1.0
#: /v1/me/work: per list and space; «due soon» = within this many days.
WORK_LIST_MAX = 20
DUE_SOON_DAYS = 3
#: `via` of an internal call (who acted for the person): ERI, an ERI agent,
#: an MCP token (Phase 2 PR 7). Recorded in the events, never trusted for rights.
_VIA_RE = re.compile(r"(eri|eri:[a-z0-9_-]{1,40}|mcp:[A-Za-z0-9._-]{1,60})")


# ── The router ───────────────────────────────────────────────────────────────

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
        if s["kind"] != sp.SPACE_WORK:
            raise _err(422, "tickets.work_only", "tickets exist in work spaces only")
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

    def ticket(s, ms, ref: str) -> Dict[str, Any]:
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
        return t

    def check_assignee(s, pid: str, value: Any, act) -> Optional[str]:
        u = str(value or "").strip().lower()
        if not u:
            return None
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
        return out

    def comment_view(c: Mapping[str, Any], act) -> Dict[str, Any]:
        return {**c, "mine": c.get("author") == act.user_id}

    def full(s, ms, t: Mapping[str, Any], act) -> Dict[str, Any]:
        st = get_store()
        pid = t["project_id"]
        out = {**view(t),
                "comments": [comment_view(c, act) for c in st.comments(t["id"])],
                "links": st.links(t["id"]),
                "attachments": st.attachments(t["id"]),
                "can": {"edit": sp.can(ms, sp.C_TICKETS_WRITE, pid),
                        "close": sp.can(ms, sp.C_TICKETS_CLOSE, pid),
                        "delete": sp.can(ms, sp.C_TICKETS_DELETE, pid),
                        "comment": sp.can(ms, sp.C_COMMENTS_WRITE, pid)}}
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
                     cursor: Optional[str] = None, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        allowed = readable_projects(s, ms)
        f: Dict[str, Any] = {}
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
        return full(s, ms, ticket(s, ms, ref), act)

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
        t = ticket(s, ms, ref)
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
            same_eri = str(req.assignee or "").strip().lower() == tk.ERI_ACTOR == t.get("assignee")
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
        kind = "status" if set(ch) <= {"status", "status_category"} and ch else "field"
        return apply_change(s, ms, t, act, version, ch, kind)

    @router.post(B + "/spaces/{space_id}/tickets/{ref}/transition")
    def transition(space_id: str, ref: str, req: TransitionBody,
                   if_match: Optional[str] = Header(default=None, alias="If-Match"),
                   act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref)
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
        t = ticket(s, ms, ref)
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

    # -- comments ---------------------------------------------------------------------------
    @router.get(B + "/spaces/{space_id}/tickets/{ref}/comments")
    def list_comments(space_id: str, ref: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref)
        ensure(ms, sp.C_COMMENTS_READ, t["project_id"])
        return {"ticket_id": t["id"],
                "comments": [comment_view(c, act) for c in get_store().comments(t["id"])]}

    @router.post(B + "/spaces/{space_id}/tickets/{ref}/comments", status_code=201)
    def add_comment(space_id: str, ref: str, req: CommentBody, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref)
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
        t = ticket(s, ms, ref)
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
        t = ticket(s, ms, ref)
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

    # -- links ---------------------------------------------------------------------------------
    @router.get(B + "/spaces/{space_id}/tickets/{ref}/links")
    def list_links(space_id: str, ref: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref)
        return {"ticket_id": t["id"], "links": get_store().links(t["id"])}

    @router.post(B + "/spaces/{space_id}/tickets/{ref}/links", status_code=201)
    def add_link(space_id: str, ref: str, req: LinkBody, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref)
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
        t = ticket(s, ms, ref)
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
        t = ticket(s, ms, ref)
        return {"ticket_id": t["id"],
                "events": get_store().events(t["id"], max(0, int(after)), max(1, min(int(limit), 500)))}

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
            t = ticket(s, ms, ref)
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
        t = ticket(s, ms, ref)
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

    # -- attachments (SPEC §61) ---------------------------------------------------------------------
    @router.get(B + "/spaces/{space_id}/tickets/{ref}/attachments")
    def list_attachments(space_id: str, ref: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref)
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
            t = ticket(s, ms, ref)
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


class KnownAttachments(BaseModel):
    ids: List[str] = Field(default_factory=list, max_length=1000)


class PurgeBody(BaseModel):
    #: override of TRASH_RETENTION_DAYS (≥ 1: the purge never empties a fresh trash)
    days: Optional[int] = Field(default=None, ge=1, le=3650)
