# SPDX-License-Identifier: MPL-2.0
"""Spaces, members and project membership — eri-brain-api (spaces design, Phase 1 PR 2).

Design: ``docs/design/spaces-and-work.md`` §2.3 (tables), §3.1 (matrix), §3.3
(server administrator), §6.1 step 0 (members first), §9.1 PR 2; SPEC §49.
The pure rules live in ``brain_core.scopes.spaces``; this module only stores
and serves them.

Routes (all JSON; errors carry ``X-Error-Code``):

  GET    /v1/spaces                                  the caller's spaces
  POST   /v1/spaces                                  create a work space (caller = owner)
  GET    /v1/spaces/{id}                             one space, as the caller may see it
  PATCH  /v1/spaces/{id}                             name, colour, icon, instructions, status
  DELETE /v1/spaces/{id}                             owner; only without projects
  GET    /v1/spaces/{id}/members                     members (selected scope: those it shares)
  POST   /v1/spaces/{id}/members                     add an existing account
  PATCH  /v1/spaces/{id}/members/{user}              role, project_scope, projects, code
  DELETE /v1/spaces/{id}/members/{user}              remove (or leave)
  GET    /v1/spaces/{id}/projects/{pid}/members      who is in one project
  PUT    /v1/spaces/{id}/projects/{pid}/members/{u}  set a project role
  DELETE /v1/spaces/{id}/projects/{pid}/members/{u}  remove from the project
  GET    /v1/spaces/{id}/audit                       owners/admins: all; members: own + admin reads
  GET    /v1/admin/spaces                            server admin: metadata of every work space
  GET    /v1/admin/spaces/{id}                       metadata (+ admin_read_all notice)
  GET    /v1/admin/spaces/{id}/memories              read-only content, only with
                                                     admin_read_all on, audited
  GET    /v1/admin/settings/spaces                   admin_read_all and the flag
  PATCH  /v1/admin/settings/spaces                   change admin_read_all (audited
                                                     in every work space)

``SPACES_ENABLED`` off (default): every route answers 404 ``spaces.disabled``
except ``GET /v1/spaces`` (the personal space only) and the admin settings, so
the operator can prepare the setting before the flip. Work spaces stay intact.

Non-members always get 404 ``space.not_found`` (no existence oracle).
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from brain_core.auth.actor import Actor
from brain_core.scopes import ownership as own
from brain_core.auth import tokens as _token_verdict  # the verify statements live with the verdict
from brain_core.scopes import spaces as sp

#: Admin content reads are audited at most once per 10 minutes per
#: (admin, space, area), like the §32.6 `view` rows.
ADMIN_READ_TTL_S = 600.0

_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}")
_ICON_RE = re.compile(r"[a-z0-9_-]{1,40}")
_WORK_ROLES = (sp.ROLE_OWNER, sp.ROLE_ADMIN, sp.ROLE_MEMBER)
_PROJECT_MEMBER_ROLES = ("admin", "member", "guest_readonly")


def _n(v: Any) -> str:
    return str(v or "").strip().lower()


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


def _from_space_error(e: sp.SpaceError) -> HTTPException:
    return _err(e.status, e.code, str(e))


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


# ── SQL of space-bound tokens (SPEC §50), kept here so the Postgres check
# (tests/pg_spaces_check.py) runs the very statements server.py runs ─────────

#: params: name, hash, prefix, user_scope, created_by, days|None, days|None, space_id
TOKEN_INSERT_SPACE_SQL = (
    "INSERT INTO mcp_tokens (name, token_hash, token_prefix, user_scope, created_by, "
    "expires_at, space_id) VALUES (%s,%s,%s,%s,%s, "
    "CASE WHEN %s::text IS NULL THEN NULL ELSE now() + (%s || ' days')::interval END, %s) "
    "RETURNING id, created_at, expires_at")
#: params: token_hash. The column list needs 0006; the caller falls back to
#: TOKEN_VERIFY_LEGACY_SQL when it is missing.
TOKEN_VERIFY_SQL = _token_verdict.TOUCH_SQL[1]
#: SPEC §65 (0009): a space token narrowed to one project / some capabilities.
#: params: name, hash, prefix, user_scope, created_by, days|None, days|None,
#: space_id, project_id|None, capabilities|None
TOKEN_INSERT_BOUND_SQL = (
    "INSERT INTO mcp_tokens (name, token_hash, token_prefix, user_scope, created_by, "
    "expires_at, space_id, project_id, capabilities) VALUES (%s,%s,%s,%s,%s, "
    "CASE WHEN %s::text IS NULL THEN NULL ELSE now() + (%s || ' days')::interval END, %s, %s, %s) "
    "RETURNING id, created_at, expires_at")
#: params: token_hash. Needs 0009; the caller falls back to TOKEN_VERIFY_SQL.
TOKEN_VERIFY_BOUND_SQL = _token_verdict.TOUCH_SQL[0]
#: SPEC §810: an UNBOUND token narrowed to `code.capture` (no space, no project).
#: params: name, hash, prefix, user_scope, created_by, days|None, days|None, capabilities
TOKEN_INSERT_CAPS_SQL = (
    "INSERT INTO mcp_tokens (name, token_hash, token_prefix, user_scope, created_by, "
    "expires_at, capabilities) VALUES (%s,%s,%s,%s,%s, "
    "CASE WHEN %s::text IS NULL THEN NULL ELSE now() + (%s || ' days')::interval END, %s) "
    "RETURNING id, created_at, expires_at")
TOKEN_VERIFY_LEGACY_SQL = _token_verdict.TOUCH_SQL[2]


# ── Schema mirror of migration 0006 (`_ensure_spaces_tables`) ────────────────

MIGRATION_VERSION = "0006_spaces"


def migration_path() -> Path:
    """The SQL of 0006, executed verbatim: one text, no drift between the
    migration and this mirror. /app/packages in the image, packages/ in git."""
    import brain_core
    return Path(brain_core.__file__).resolve().parent / "db" / "migrations" / f"{MIGRATION_VERSION}.sql"


_SCHEMA_PROBE = """
SELECT to_regclass('public.brain_spaces') IS NOT NULL
   AND to_regclass('public.brain_space_members') IS NOT NULL
   AND to_regclass('public.brain_projects') IS NOT NULL
   AND to_regclass('public.brain_project_links') IS NOT NULL
   AND to_regclass('public.brain_project_members') IS NOT NULL
   AND to_regclass('public.brain_space_audit') IS NOT NULL
   AND EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'mcp_tokens'
                  AND column_name = 'space_id')
   AND EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'brain_users'
                  AND column_name = 'account_type')
"""


def ensure_spaces_tables(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0006 if the database does not have it yet. Returns what happened.

    * Read-only probe first: on a database that already has the schema nothing
      is executed, so no ALTER TABLE takes a lock on brain_users / mcp_tokens
      at every start.
    * Otherwise the migration file runs in ONE transaction, and — when
      ``schema_migrations`` exists — ``0006_spaces`` is recorded with the
      file's checksum, exactly as ``migrate.py`` would, so a later
      ``migrate.py`` sees it as applied (and re-running it would be a no-op).
    """
    path = migration_path()
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(_SCHEMA_PROBE)
            row = cur.fetchone()
        conn.rollback()
        if row and row[0]:
            return "present"
        sql = path.read_text(encoding="utf-8")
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
        log(f"spaces: schema {MIGRATION_VERSION} applied")
        return "applied"
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()


# ── Schema mirror of migration 0009 (SPEC §65) ───────────────────────────────

TOKEN_BINDING_VERSION = "0009_token_binding"
_TOKEN_BINDING_PROBE = """
SELECT EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'mcp_tokens'
                  AND column_name = 'project_id')
   AND EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'mcp_tokens'
                  AND column_name = 'capabilities')
"""


def ensure_token_binding(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0009 when missing: a read-only probe first, so a database that
    has it takes no ALTER (no lock on mcp_tokens) at start."""
    import brain_core
    path = Path(brain_core.__file__).resolve().parent / "db" / "migrations" / f"{TOKEN_BINDING_VERSION}.sql"
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(_TOKEN_BINDING_PROBE)
            row = cur.fetchone()
            cur.execute("SELECT to_regclass('public.mcp_tokens') IS NOT NULL")
            r2 = cur.fetchone()
        conn.rollback()
        if row and row[0]:
            return "present"
        if not (r2 and r2[0]):
            return "waiting"
        sql = path.read_text(encoding="utf-8")
        from brain_core.db import migrate as _mig
        with conn.cursor() as cur:
            cur.execute(sql)
            cur.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
            has = cur.fetchone()
            if has and has[0]:
                cur.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s) "
                            "ON CONFLICT (version) DO NOTHING",
                            (TOKEN_BINDING_VERSION, _mig.compute_checksum(sql)))
        conn.commit()
        log(f"tokens: schema {TOKEN_BINDING_VERSION} applied")
        return "applied"
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()


# ── Schema mirror of migration 0012 (project color) ──────────────────────────

PROJECT_COLOR_VERSION = "0012_project_color"
PROJECT_COLOR = {"on": False}
_PROJECT_COLOR_PROBE = """
SELECT EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'brain_projects'
                  AND column_name = 'color')
"""


def ensure_project_color(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0012 when missing: a read-only probe first, so a database that
    has it takes no ALTER (no lock on brain_projects) at start."""
    import brain_core
    path = Path(brain_core.__file__).resolve().parent / "db" / "migrations" / f"{PROJECT_COLOR_VERSION}.sql"
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(_PROJECT_COLOR_PROBE)
            row = cur.fetchone()
            cur.execute("SELECT to_regclass('public.brain_projects') IS NOT NULL")
            r2 = cur.fetchone()
        conn.rollback()
        if row and row[0]:
            return "present"
        if not (r2 and r2[0]):
            return "waiting"
        sql = path.read_text(encoding="utf-8")
        from brain_core.db import migrate as _mig
        with conn.cursor() as cur:
            cur.execute(sql)
            cur.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
            has = cur.fetchone()
            if has and has[0]:
                cur.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s) "
                            "ON CONFLICT (version) DO NOTHING",
                            (PROJECT_COLOR_VERSION, _mig.compute_checksum(sql)))
        conn.commit()
        log(f"projects: schema {PROJECT_COLOR_VERSION} applied")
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

class PgSpaceStore:
    """Postgres store. Every method opens and closes its own connection,
    like the rest of server.py; writes that belong together share one
    transaction."""

    def __init__(self, get_pg_conn: Callable[[], Any]):
        self._conn = get_pg_conn

    # -- helpers --------------------------------------------------------------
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

    _SPACE_COLS = ("id, kind, scope_id, name, slug, color, icon, instructions, settings, "
                   "status, created_by, created_at")

    @staticmethod
    def _space(r) -> Dict[str, Any]:
        return {"id": r[0], "kind": r[1], "scope_id": r[2], "name": r[3], "slug": r[4],
                "color": r[5], "icon": r[6], "instructions": r[7] or "",
                "settings": r[8] or {}, "status": r[9], "created_by": r[10],
                "created_at": _iso(r[11])}

    # -- spaces ----------------------------------------------------------------
    def get_space(self, space_id: str) -> Optional[Dict[str, Any]]:
        r = self._q(f"SELECT {self._SPACE_COLS} FROM brain_spaces WHERE id=%s", (space_id,), one=True)
        return self._space(r) if r else None

    def work_spaces(self) -> List[Dict[str, Any]]:
        rows = self._q(f"SELECT {self._SPACE_COLS} FROM brain_spaces WHERE kind='work' "
                       "ORDER BY created_at, id")
        return [self._space(r) for r in rows]

    def slug_taken(self, slug: str, except_id: str = "") -> bool:
        return bool(self._q("SELECT 1 FROM brain_spaces WHERE kind='work' AND slug=%s AND id<>%s",
                            (slug, except_id), one=True))

    def create_work_space(self, space: Dict[str, Any], owner: str, agent_name: str) -> None:
        def run(cur):
            cur.execute("INSERT INTO brain_users(user_id, display_name, kind, emails, is_primary, "
                        "persona_prompt, is_admin) VALUES (%s,%s,'work','{}',false,NULL,false)",
                        (space["scope_id"], space["name"]))
            cur.execute("INSERT INTO brain_users(user_id, display_name, kind, emails, is_primary, "
                        "persona_prompt, is_admin, owner_id) "
                        "VALUES (%s,%s,'agent','{}',false,NULL,false,%s)",
                        (own.work_agent_scope(space["scope_id"]), agent_name, space["scope_id"]))
            cur.execute("INSERT INTO brain_spaces(id, kind, scope_id, name, slug, color, icon, "
                        "instructions, created_by) VALUES (%s,'work',%s,%s,%s,%s,%s,%s,%s)",
                        (space["id"], space["scope_id"], space["name"], space.get("slug"),
                         space.get("color"), space.get("icon"), space.get("instructions") or "",
                         owner))
            cur.execute("INSERT INTO brain_space_members(space_id, user_id, role, project_scope, "
                        "invited_by) VALUES (%s,%s,'owner','all',%s)", (space["id"], owner, owner))
        self._tx(run)

    def update_space(self, space_id: str, fields: Dict[str, Any]) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k}=%s" for k in fields)
        vals = [json.dumps(v) if k == "settings" else v for k, v in fields.items()]

        def run(cur):
            cur.execute(f"UPDATE brain_spaces SET {cols} WHERE id=%s", (*vals, space_id))
            if "name" in fields:
                cur.execute("UPDATE brain_users SET display_name=%s WHERE user_id="
                            "(SELECT scope_id FROM brain_spaces WHERE id=%s) AND kind='work'",
                            (fields["name"], space_id))
        self._tx(run)

    def delete_space(self, space_id: str, scope_id: str) -> None:
        """Remove the space and its memberships; the scope rows are only
        DEACTIVATED (the memories stay, like a deactivated person's)."""
        def run(cur):
            cur.execute("DELETE FROM brain_space_members WHERE space_id=%s", (space_id,))
            cur.execute("DELETE FROM brain_spaces WHERE id=%s AND kind='work'", (space_id,))
            cur.execute("UPDATE brain_users SET active=false WHERE user_id IN (%s,%s)",
                        (scope_id, own.work_agent_scope(scope_id)))
        self._tx(run)

    def ensure_personal(self, user_id: str) -> None:
        uid = _n(user_id)

        def run(cur):
            cur.execute("INSERT INTO brain_spaces(id, kind, scope_id, name, created_by) "
                        "VALUES (%s,'personal',%s,'Personale','api') ON CONFLICT DO NOTHING",
                        (sp.personal_space_id(uid), uid))
            cur.execute("INSERT INTO brain_space_members(space_id, user_id, role, project_scope, "
                        "invited_by) VALUES (%s,%s,'owner','all','api') ON CONFLICT DO NOTHING",
                        (sp.personal_space_id(uid), uid))
        self._tx(run)

    # -- members ----------------------------------------------------------------
    def _projects_of(self, space_id: str, users: Optional[Iterable[str]] = None
                     ) -> Dict[str, Dict[str, str]]:
        rows = self._q("SELECT pm.user_id, pm.project_id, pm.role FROM brain_project_members pm "
                       "JOIN brain_projects p ON p.id = pm.project_id WHERE p.space_id=%s",
                       (space_id,))
        out: Dict[str, Dict[str, str]] = {}
        for uid, pid, role in rows:
            if users is None or uid in users:
                out.setdefault(uid, {})[pid] = role
        return out

    def members(self, space_id: str) -> List[Dict[str, Any]]:
        rows = self._q("SELECT user_id, role, project_scope, limits, invited_by, created_at, "
                       "expires_at FROM brain_space_members WHERE space_id=%s "
                       "ORDER BY created_at, user_id", (space_id,))
        projects = self._projects_of(space_id)
        return [{"user_id": r[0], "role": r[1], "project_scope": r[2], "limits": r[3] or {},
                 "invited_by": r[4], "created_at": _iso(r[5]), "expires_at": r[6],
                 "projects": projects.get(r[0], {})} for r in rows]

    def member(self, space_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        for m in self.members(space_id):
            if m["user_id"] == user_id:
                return m
        return None

    def memberships_of(self, user_id: str) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        rows = self._q(f"SELECT {', '.join('s.' + c.strip() for c in self._SPACE_COLS.split(','))}, "
                       "m.role, m.project_scope, m.limits, m.expires_at "
                       "FROM brain_space_members m JOIN brain_spaces s ON s.id = m.space_id "
                       "WHERE m.user_id=%s ORDER BY (s.kind <> 'personal'), s.created_at, s.id", (user_id,))
        out = []
        for r in rows:
            space = self._space(r[:12])
            projects = self._projects_of(space["id"], [user_id]).get(user_id, {}) \
                if r[13] == sp.PROJECT_SCOPE_SELECTED else {}
            out.append((space, {"user_id": user_id, "role": r[12], "project_scope": r[13],
                                "limits": r[14] or {}, "expires_at": r[15], "projects": projects}))
        return out

    def upsert_member(self, space_id: str, user_id: str, role: str, project_scope: str,
                      invited_by: str, projects: Optional[Mapping[str, str]] = None) -> None:
        def run(cur):
            cur.execute("INSERT INTO brain_space_members(space_id, user_id, role, project_scope, "
                        "invited_by) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (space_id, user_id) "
                        "DO UPDATE SET role=EXCLUDED.role, project_scope=EXCLUDED.project_scope",
                        (space_id, user_id, role, project_scope, invited_by))
            if projects is not None:
                cur.execute("DELETE FROM brain_project_members WHERE user_id=%s AND project_id IN "
                            "(SELECT id FROM brain_projects WHERE space_id=%s)", (user_id, space_id))
                for pid, prole in projects.items():
                    cur.execute("INSERT INTO brain_project_members(project_id, user_id, role) "
                                "VALUES (%s,%s,%s)", (pid, user_id, prole))
        self._tx(run)

    def set_member_limits(self, space_id: str, user_id: str, limits: Mapping[str, Any]) -> None:
        """`limits` of a membership (SPEC §55: the member's ERI Code flag `code`)."""
        self._tx(lambda cur: cur.execute(
            "UPDATE brain_space_members SET limits=%s::jsonb WHERE space_id=%s AND user_id=%s",
            (json.dumps(dict(limits)), space_id, user_id)))

    def remove_member(self, space_id: str, user_id: str) -> bool:
        def run(cur):
            cur.execute("DELETE FROM brain_project_members WHERE user_id=%s AND project_id IN "
                        "(SELECT id FROM brain_projects WHERE space_id=%s)", (user_id, space_id))
            cur.execute("DELETE FROM brain_space_members WHERE space_id=%s AND user_id=%s",
                        (space_id, user_id))
            return cur.rowcount
        return bool(self._tx(run))

    # -- projects (rows created by PR 4; here only membership) -----------------
    def project_ids(self, space_id: str) -> List[str]:
        return [r[0] for r in self._q("SELECT id FROM brain_projects WHERE space_id=%s ORDER BY id",
                                      (space_id,))]

    def project_members(self, project_id: str) -> Dict[str, str]:
        return {r[0]: r[1] for r in self._q(
            "SELECT user_id, role FROM brain_project_members WHERE project_id=%s ORDER BY user_id",
            (project_id,))}

    def set_project_member(self, project_id: str, user_id: str, role: str) -> None:
        self._tx(lambda cur: cur.execute(
            "INSERT INTO brain_project_members(project_id, user_id, role) VALUES (%s,%s,%s) "
            "ON CONFLICT (project_id, user_id) DO UPDATE SET role=EXCLUDED.role",
            (project_id, user_id, role)))

    def remove_project_member(self, project_id: str, user_id: str) -> bool:
        def run(cur):
            cur.execute("DELETE FROM brain_project_members WHERE project_id=%s AND user_id=%s",
                        (project_id, user_id))
            return cur.rowcount
        return bool(self._tx(run))

    # -- projects (SPEC §51) ------------------------------------------------------
    _PROJECT_COLS_BASE = ("id, space_id, slug, key, name, description, instructions, status, "
                          "legacy_slug, created_by, created_at, updated_at")

    @property
    def _PROJECT_COLS(self) -> str:
        """Include color column only when migration 0012 is applied."""
        if PROJECT_COLOR["on"]:
            return "id, space_id, slug, key, name, description, instructions, status, legacy_slug, color, created_by, created_at, updated_at"
        return self._PROJECT_COLS_BASE

    def _project(self, r) -> Dict[str, Any]:
        if PROJECT_COLOR["on"]:
            return {"id": r[0], "space_id": r[1], "slug": r[2], "key": r[3], "name": r[4],
                    "description": r[5], "instructions": r[6] or "", "status": r[7],
                    "legacy_slug": r[8], "color": r[9], "created_by": r[10],
                    "created_at": _iso(r[11]), "updated_at": _iso(r[12])}
        return {"id": r[0], "space_id": r[1], "slug": r[2], "key": r[3], "name": r[4],
                "description": r[5], "instructions": r[6] or "", "status": r[7],
                "legacy_slug": r[8], "created_by": r[9], "created_at": _iso(r[10]),
                "updated_at": _iso(r[11])}

    def list_projects(self, space_id: str) -> List[Dict[str, Any]]:
        return [self._project(r) for r in self._q(
            f"SELECT {self._PROJECT_COLS} FROM brain_projects WHERE space_id=%s ORDER BY slug",
            (space_id,))]

    def get_project(self, space_id: str, project_id: str) -> Optional[Dict[str, Any]]:
        r = self._q(f"SELECT {self._PROJECT_COLS} FROM brain_projects WHERE space_id=%s AND id=%s",
                    (space_id, project_id), one=True)
        return self._project(r) if r else None

    def project_by_legacy_slug(self, space_id: str, slug: str) -> Optional[Dict[str, Any]]:
        r = self._q(f"SELECT {self._PROJECT_COLS} FROM brain_projects "
                    "WHERE space_id=%s AND legacy_slug=%s", (space_id, slug), one=True)
        return self._project(r) if r else None

    def project_slug_taken(self, space_id: str, slug: str, except_id: str = "") -> bool:
        return bool(self._q("SELECT 1 FROM brain_projects WHERE space_id=%s AND slug=%s AND id<>%s",
                            (space_id, slug, except_id), one=True))

    def project_key_taken(self, space_id: str, key: str, except_id: str = "") -> bool:
        return bool(self._q("SELECT 1 FROM brain_projects WHERE space_id=%s AND key=%s AND id<>%s",
                            (space_id, key, except_id), one=True))

    def links(self, project_id: str) -> List[Dict[str, Any]]:
        return [{"kind": r[0], "ref": r[1], "meta": r[2] or {}, "role": r[3], "mirror_of": r[4]}
                for r in self._q("SELECT kind, ref, meta, role, mirror_of FROM brain_project_links "
                                 "WHERE project_id=%s ORDER BY kind, ref", (project_id,))]

    def create_project(self, row: Dict[str, Any], links: Iterable[Mapping[str, Any]],
                       legacy: Optional[Dict[str, Any]] = None) -> None:
        """One transaction: the project, its links and (dual write, personal
        space of the primary user) the legacy registry row."""
        def run(cur):
            if legacy is not None:
                cur.execute("INSERT INTO projects (slug, name, description, forgejo_url, github_url, "
                            "language, status, siyuan_doc_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                            (legacy["slug"], legacy["name"], legacy.get("description"),
                             legacy.get("forgejo_url"), legacy.get("github_url"),
                             legacy.get("language"), legacy.get("status") or "active",
                             legacy.get("siyuan_doc_id")))
            _insert_project(cur, row, links)
        self._tx(run)

    def update_project(self, project_id: str, fields: Dict[str, Any],
                       legacy: Optional[Dict[str, Any]] = None) -> None:
        def run(cur):
            if fields:
                cols = ", ".join(f"{k}=%s" for k in fields)
                cur.execute(f"UPDATE brain_projects SET {cols}, updated_at=now() WHERE id=%s",
                            (*fields.values(), project_id))
            if legacy:
                _update_legacy(cur, legacy)
        self._tx(run)

    def delete_project(self, project_id: str, legacy_slug: Optional[str] = None) -> None:
        def run(cur):
            cur.execute("DELETE FROM brain_projects WHERE id=%s", (project_id,))
            if legacy_slug:
                cur.execute("DELETE FROM projects WHERE slug=%s", (legacy_slug,))
        self._tx(run)

    def set_link(self, project_id: str, link: Mapping[str, Any],
                 legacy: Optional[Dict[str, Any]] = None) -> None:
        def run(cur):
            cur.execute("INSERT INTO brain_project_links (project_id, kind, ref, meta, role, mirror_of) "
                        "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (project_id, kind, ref) DO UPDATE "
                        "SET meta=EXCLUDED.meta, role=EXCLUDED.role, mirror_of=EXCLUDED.mirror_of",
                        (project_id, link["kind"], link["ref"], json.dumps(dict(link.get("meta") or {})),
                         link.get("role"), link.get("mirror_of")))
            if legacy:
                _update_legacy(cur, legacy)
        self._tx(run)

    def remove_link(self, project_id: str, kind: str, ref: str,
                    legacy: Optional[Dict[str, Any]] = None) -> bool:
        def run(cur):
            cur.execute("DELETE FROM brain_project_links WHERE project_id=%s AND kind=%s AND ref=%s",
                        (project_id, kind, ref))
            n = cur.rowcount
            if n and legacy:
                _update_legacy(cur, legacy)
            return n
        return bool(self._tx(run))

    def legacy_row(self, slug: str) -> Optional[Dict[str, Any]]:
        r = self._q("SELECT slug, name, description, forgejo_url, github_url, language, status, "
                    "siyuan_doc_id FROM projects WHERE slug=%s", (slug,), one=True)
        return dict(zip(("slug", "name", "description", "forgejo_url", "github_url", "language",
                         "status", "siyuan_doc_id"), r)) if r else None

    # -- audit -----------------------------------------------------------------
    def audit(self, space_id: str, actor: str, via: str, action: str, target: str = "",
              detail: Optional[Mapping[str, Any]] = None) -> None:
        self._tx(lambda cur: cur.execute(
            "INSERT INTO brain_space_audit(space_id, actor, via, action, target, detail) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (space_id, actor, via, action, target or None, json.dumps(dict(detail or {}),
                                                                     default=str))))

    def audit_rows(self, space_id: str, limit: int = 200) -> List[Dict[str, Any]]:
        rows = self._q("SELECT id, created_at, actor, via, action, target, detail "
                       "FROM brain_space_audit WHERE space_id=%s ORDER BY created_at DESC, id DESC "
                       "LIMIT %s", (space_id, limit))
        return [{"id": r[0], "at": _iso(r[1]), "actor": r[2], "via": r[3], "action": r[4],
                 "target": r[5], "detail": r[6] or {}} for r in rows]

    # -- settings ----------------------------------------------------------------
    def get_setting(self, key: str) -> Any:
        r = self._q("SELECT value FROM brain_settings WHERE key=%s", (key,), one=True)
        v = r[0] if r else None
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                v = None
        return v

    def set_setting(self, key: str, value: Mapping[str, Any]) -> None:
        self._tx(lambda cur: cur.execute(
            "INSERT INTO brain_settings(key, value) VALUES (%s,%s) ON CONFLICT (key) "
            "DO UPDATE SET value=EXCLUDED.value, updated_at=now()", (key, json.dumps(dict(value)))))

    def memory_count(self, scope_id: str) -> int:
        r = self._q("SELECT count(*) FROM mem0_memories WHERE payload->>'user_id'=%s",
                    (scope_id,), one=True)
        return int(r[0]) if r else 0

    # -- registry snapshot -------------------------------------------------------
    def snapshot(self) -> Dict[str, Any]:
        """For registry(): spaces, space_members, projects — the same reader
        eri-rag-api uses (brain_core.scopes.spaces.load_snapshot)."""
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                snap = sp.load_snapshot(cur)
            conn.rollback()
        finally:
            conn.close()
        return snap


def _insert_project(cur, row: Mapping[str, Any], links: Iterable[Mapping[str, Any]]) -> None:
    """INSERT a brain_projects row and its links on `cur` (shared by the API,
    the legacy dual write and scripts/migrate-projects-to-spaces.py)."""
    cur.execute(sp.PROJECT_INSERT_SQL,
                (row["id"], row["space_id"], row["slug"], row.get("key"), row["name"],
                 row.get("description"), row.get("instructions") or "", row.get("status") or "active",
                 row.get("legacy_slug"), row.get("created_by")))
    for lk in links:
        cur.execute(sp.LINK_INSERT_SQL,
                    (row["id"], lk["kind"], lk["ref"], json.dumps(dict(lk.get("meta") or {})),
                     lk.get("role"), lk.get("mirror_of")))


def _update_legacy(cur, legacy: Mapping[str, Any]) -> None:
    """Dual write towards the legacy `projects` row (old images read it)."""
    cols = [k for k in ("name", "description", "status", "github_url", "forgejo_url",
                        "siyuan_doc_id") if k in legacy]
    if not cols:
        return
    cur.execute(f"UPDATE projects SET {', '.join(f'{c}=%s' for c in cols)}, updated_at=now() "
                "WHERE slug=%s", (*[legacy[c] for c in cols], legacy["slug"]))


# ── Request bodies ───────────────────────────────────────────────────────────

class SpaceCreate(BaseModel):
    name: str = Field(default="", max_length=80)
    slug: Optional[str] = Field(default=None, max_length=64)
    color: Optional[str] = None
    icon: Optional[str] = None
    instructions: str = Field(default="", max_length=8000)


class SpacePatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=80)
    slug: Optional[str] = Field(default=None, max_length=64)
    color: Optional[str] = None
    icon: Optional[str] = None
    instructions: Optional[str] = Field(default=None, max_length=8000)
    status: Optional[str] = None


class MemberBody(BaseModel):
    user_id: str = Field(min_length=2, max_length=63)
    role: str = sp.ROLE_MEMBER
    project_scope: str = sp.PROJECT_SCOPE_ALL
    #: project_id → role (admin | member | guest_readonly), or a plain list
    projects: Optional[Any] = None
    #: SPEC §55: a member may use ERI Code in the space (owners/admins by role)
    code: bool = False
    #: SPEC §53.7: share the chats created BEFORE this invitation too. Default false:
    #: the new member sees what comes after.
    share_history: bool = False


class MemberPatch(BaseModel):
    role: Optional[str] = None
    project_scope: Optional[str] = None
    projects: Optional[Any] = None
    code: Optional[bool] = None


class ProjectMemberBody(BaseModel):
    role: str = "member"
    #: Share the project with a person who is not in the space yet: they join as a
    #: project-scoped member (project_scope=selected) of THIS project only and see
    #: nothing else of the space. Never widens an existing membership.
    join: bool = False
    #: SPEC §53.7: share the project's earlier chats too (default false: only what comes after)
    share_history: bool = False


class SpacesSettingsPatch(BaseModel):
    admin_read_all: bool


def _set_history(store, space_id: str, uid: str, keys, share: bool) -> None:
    """SPEC §53.7: from when a member reads the chats of `keys` («*» = the whole space, or
    project ids). `share` = the full history: no cutoff. Otherwise the cutoff is now, and
    an earlier cutoff is never moved later (nothing is ever widened by a second share)."""
    cur = store.member(space_id, uid) or {}
    limits = dict(cur.get("limits") or {})
    hist = dict(limits.get("history_from") or {})
    now = datetime.now(timezone.utc).isoformat()
    for k in keys:
        if share:
            hist.pop(k, None)
        else:
            hist.setdefault(k, now)
    if hist:
        limits["history_from"] = hist
    else:
        limits.pop("history_from", None)
    store.set_member_limits(space_id, uid, limits)


# ── The router ───────────────────────────────────────────────────────────────

def _membership(space: Mapping[str, Any], m: Mapping[str, Any]) -> sp.Membership:
    exp = m.get("expires_at")
    if isinstance(exp, str):
        try:
            exp = datetime.fromisoformat(exp)
        except ValueError:
            exp = None
    return sp.Membership(space_id=space["id"], user_id=m["user_id"], role=m["role"],
                         project_scope=m.get("project_scope") or sp.PROJECT_SCOPE_ALL,
                         projects=dict(m.get("projects") or {}),
                         limits=dict(m.get("limits") or {}), expires_at=exp)


def _space_obj(s: Mapping[str, Any]) -> sp.Space:
    return sp.Space(id=s["id"], kind=s["kind"], scope_id=s["scope_id"], name=s.get("name") or "",
                    status=s.get("status") or "active", settings=s.get("settings") or {})


def _personal_row(uid: str) -> Dict[str, Any]:
    return {"id": sp.personal_space_id(uid), "kind": sp.SPACE_PERSONAL, "scope_id": uid,
            "name": "Personale", "slug": None, "color": None, "icon": None,
            "instructions": "", "settings": {}, "status": "active", "created_by": None,
            "created_at": None}


def _norm_projects(raw: Any) -> Optional[Dict[str, str]]:
    if raw is None:
        return None
    if isinstance(raw, Mapping):
        items = {str(k): _n(v) or "member" for k, v in raw.items()}
    elif isinstance(raw, (list, tuple)):
        items = {str(k): "member" for k in raw}
    else:
        raise _err(422, "space.bad_projects", "projects: a list of ids or {id: role}")
    for pid, role in items.items():
        if role not in _PROJECT_MEMBER_ROLES:
            raise _err(422, "space.bad_project_role",
                       f"project role must be one of {', '.join(_PROJECT_MEMBER_ROLES)}")
    return items


def _register_helpers(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes of make_router(): shared closures: enabled/load/ensure/audit/space_view/my_spaces. Names come from `ns` (see make_router)."""
    env, get_registry, get_store = ns.env, ns.get_registry, ns.get_store

    def enabled() -> bool:
        return sp.spaces_enabled(os.environ if env is None else env)

    def need_enabled() -> None:
        if not enabled():
            raise _err(404, "spaces.disabled", "spaces are not enabled on this server")

    def users() -> Mapping[str, Any]:
        return (get_registry() or {}).get("users") or {}

    def admin_read_all() -> bool:
        return sp.resolve_admin_read_all(get_store().get_setting(sp.SETTING_ADMIN_READ_ALL),
                                         get_registry())

    def via(act) -> str:
        return getattr(act, "via", "") or ""

    # -- who is the caller in this space ---------------------------------------
    def load(space_id: str, act, *, allow_admin: bool = False
             ) -> Tuple[Dict[str, Any], Optional[sp.Membership]]:
        """(space row, caller's membership or None). 404 when the caller may
        not even know the space exists."""
        sid = str(space_id or "")
        bound = getattr(act, "bound_space", "") or ""
        if bound and bound != sid:
            # SPEC §59: a token bound to one space (§50.4) reaches that space's
            # URLs only — before, only the X-Brain-Space header was checked.
            raise _err(403, "space.token_bound", "this token is bound to another space")
        if sp.is_personal_space_id(sid):
            owner = sp.owner_of_personal_space(sid)
            if owner != act.user_id:
                raise _err(404, "space.not_found", "space not found")
            return (get_store().get_space(sid) or _personal_row(owner)), \
                sp.personal_membership(owner)
        need_enabled()
        s = get_store().get_space(sid)
        if not s or s["kind"] != sp.SPACE_WORK:
            raise _err(404, "space.not_found", "space not found")
        m = get_store().member(sid, act.user_id)
        ms = _membership(s, m) if m else None
        if ms is not None and not ms.expired():
            bp = getattr(act, "bound_project", "") or ""
            if bp:
                # SPEC §65: a token bound to one project sees the space as a
                # member of that project only
                ms = sp.bind_project(ms, bp) if bp in set(get_store().project_ids(sid)) else None
                if ms is None:
                    raise _err(403, "token.project_gone", "this token's project is gone or no longer yours")
            return s, ms
        if allow_admin and act.is_admin:
            return s, None
        raise _err(404, "space.not_found", "space not found")

    def ensure(ms: Optional[sp.Membership], cap: str, pid: Optional[str] = None) -> sp.Membership:
        try:
            return sp.ensure(ms, cap, pid)
        except sp.SpaceError as e:
            raise _from_space_error(e)

    def audit(space_id: str, act, action: str, target: str = "", **detail) -> None:
        try:
            get_store().audit(space_id, act.user_id or "?", via(act), action, target, detail)
        except Exception as e:  # noqa: BLE001 — the change is made; audit never fails it
            print(f"space audit: write failed ({type(e).__name__})")

    def space_view(s: Mapping[str, Any], ms: Optional[sp.Membership]) -> Dict[str, Any]:
        out: Dict[str, Any] = {"id": s["id"], "kind": s["kind"], "name": s.get("name") or "",
                               "color": s.get("color"), "icon": s.get("icon"),
                               "status": s.get("status") or "active"}
        if ms is not None:
            # SPEC §56: the memory scope a member's data routes default to in
            # this space (the dashboard names it as `user_id` there)
            out.update(role=ms.role, project_scope=ms.project_scope, scope_id=s.get("scope_id"))
            if ms.project_scoped:
                out["projects"] = sorted(ms.projects)
            if sp.can(ms, sp.C_SPACE_READ):
                out.update(slug=s.get("slug"), instructions=s.get("instructions") or "",
                           created_by=s.get("created_by"), created_at=s.get("created_at"))
        if s["kind"] == sp.SPACE_WORK:
            # Shown in «Membri» so members and guests know (§3.3).
            out["admin_read_all"] = admin_read_all()
        return out

    def my_spaces(act) -> List[Dict[str, Any]]:
        uid = act.user_id
        rows = []
        seen_personal = False
        try:
            mine = get_store().memberships_of(uid)
        except Exception:  # noqa: BLE001 — tables missing (rolled back): personal only
            mine = []
        for s, m in mine:
            if s["kind"] == sp.SPACE_PERSONAL:
                if s["scope_id"] != uid:
                    continue
                seen_personal = True
            ms = _membership(s, m)
            if ms.expired():
                continue
            rows.append((s, ms))
        if not seen_personal:
            rows.insert(0, (_personal_row(uid), sp.personal_membership(uid)))
        visible = {v.id for v in sp.visible_spaces([_space_obj(s) for s, _ in rows], enabled())}
        return [space_view(s, ms) for s, ms in rows if s["id"] in visible]
    ns.admin_read_all, ns.audit, ns.enabled, ns.ensure, ns.load, ns.my_spaces, ns.need_enabled, ns.space_view, ns.users = admin_read_all, audit, enabled, ensure, load, my_spaces, need_enabled, space_view, users


def _register_spaces(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes of make_router(): list/create/get/patch/delete a space. Names come from `ns` (see make_router)."""
    any_actor, audit, clock, enabled, ensure, get_store, load, my_spaces, need_enabled, refresh, space_view, users = ns.any_actor, ns.audit, ns.clock, ns.enabled, ns.ensure, ns.get_store, ns.load, ns.my_spaces, ns.need_enabled, ns.refresh, ns.space_view, ns.users

    # -- the caller's spaces ---------------------------------------------------------
    @router.get("/v1/spaces")
    def list_spaces(act=Depends(any_actor)):
        return {"spaces": my_spaces(act), "default_space": sp.personal_space_id(act.user_id),
                "enabled": enabled()}

    @router.post("/v1/spaces", status_code=201)
    def create_space(req: SpaceCreate, act=Depends(any_actor)):
        need_enabled()
        me = users().get(act.user_id) or {}
        if not me.get("active") or _n(me.get("kind")) != own.KIND_HUMAN \
                or _n(me.get("account_type") or "member") != "member":
            raise _err(403, "space.create_forbidden", "only a person with a full account "
                                                      "can create a work space")
        store = get_store()
        name = " ".join((req.name or "").split()) or \
            (_setting_value(store.get_setting(sp.SETTING_DEFAULT_SPACE)) or sp.DEFAULT_WORK_SPACE_NAME)
        fields = _validated_fields(req.model_dump(), creating=True)
        slug = fields.get("slug") or _slugify(name)
        if slug and store.slug_taken(slug):
            if req.slug:
                raise _err(409, "space.slug_taken", f"slug '{slug}' is already used")
            slug = None     # an automatic slug never blocks creation
        scope = sp.new_work_scope_id()
        while scope in users():
            scope = sp.new_work_scope_id()
        space = {"id": sp.new_work_space_id(int(clock() * 1000)), "scope_id": scope, "name": name,
                 "slug": slug, "color": fields.get("color"), "icon": fields.get("icon"),
                 "instructions": fields.get("instructions") or ""}
        store.create_work_space(space, act.user_id, f"{name} — agents")
        refresh()
        audit(space["id"], act, "space.create", space["id"])
        s = store.get_space(space["id"]) or {**space, "kind": sp.SPACE_WORK, "status": "active"}
        return space_view(s, sp.Membership(space["id"], act.user_id, sp.ROLE_OWNER))

    @router.get("/v1/spaces/{space_id}")
    def get_space(space_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        return space_view(s, ms)

    @router.patch("/v1/spaces/{space_id}")
    def patch_space(space_id: str, req: SpacePatch, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        if s["kind"] != sp.SPACE_WORK:
            raise _err(422, "space.personal", "the personal space is not edited here")
        ensure(ms, sp.C_SPACE_WRITE)
        fields = _validated_fields({k: v for k, v in req.model_dump().items() if v is not None})
        if fields.get("status") == "archived":
            ensure(ms, sp.C_SPACE_DELETE)
        if fields.get("slug") and get_store().slug_taken(fields["slug"], s["id"]):
            raise _err(409, "space.slug_taken", f"slug '{fields['slug']}' is already used")
        get_store().update_space(s["id"], fields)
        refresh()
        audit(s["id"], act, "space.update", s["id"], fields=sorted(fields))
        return space_view(get_store().get_space(s["id"]) or s, ms)

    @router.delete("/v1/spaces/{space_id}")
    def delete_space(space_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        if s["kind"] != sp.SPACE_WORK:
            raise _err(422, "space.personal", "the personal space cannot be deleted")
        ensure(ms, sp.C_SPACE_DELETE)
        if get_store().project_ids(s["id"]):
            raise _err(409, "space.has_projects", "move or delete its projects first")
        get_store().delete_space(s["id"], s["scope_id"])
        refresh()
        audit(s["id"], act, "space.delete", s["id"])
        # The scope rows are only deactivated: without this the space's memories, graph and documents would stay
        # behind for ever (audit P-17). A layer that cannot be reached leaves `partial`: repeat with
        # POST /v1/admin/erase {kind: space, id: <scope>, confirm: <scope>}.
        purge = {"status": "unavailable"}
        try:
            from brain_api.erase import erase_deleted_space
            r = erase_deleted_space(s["scope_id"], getattr(act, "impersonator", "") or getattr(act, "user_id", ""), s["id"])
            purge = {"status": r["status"], "failed": sorted(r["failed"])}
        except Exception as e:            # noqa: BLE001 - the space IS deleted; the purge can be repeated by an administrator
            purge = {"status": "failed", "error": type(e).__name__}
        return {"status": "deleted", "id": s["id"], "data_purge": purge}


def _changed(ns: SimpleNamespace, space_id: str, project_id: Optional[str] = None) -> None:
    """SPEC 1001 P2: tell the project-storage reconciler that who reaches a project changed. Best effort by contract."""
    hook = getattr(ns, "members_changed", None)
    if hook is not None:
        try:
            hook(space_id, project_id)
        except Exception:     # noqa: BLE001 - the membership change is already committed
            pass


def _register_members(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes of make_router(): members and candidates. Names come from `ns` (see make_router)."""
    admin_read_all, any_actor, audit, ensure, get_registry, get_store, load, refresh, users = ns.admin_read_all, ns.any_actor, ns.audit, ns.ensure, ns.get_registry, ns.get_store, ns.load, ns.refresh, ns.users

    # -- members -----------------------------------------------------------------------
    def member_view(m: Mapping[str, Any], full: bool) -> Dict[str, Any]:
        d = users().get(m["user_id"]) or {}
        out = {"user_id": m["user_id"], "display_name": d.get("display_name") or m["user_id"],
               "role": m["role"], "project_scope": m.get("project_scope") or "all"}
        if full:
            out.update(projects=dict(m.get("projects") or {}), invited_by=m.get("invited_by"),
                       created_at=m.get("created_at"), expires_at=_iso(m.get("expires_at")),
                       # SPEC §55: ERI Code in this space (owners/admins by role)
                       code=m["role"] in (sp.ROLE_OWNER, sp.ROLE_ADMIN)
                       or bool((m.get("limits") or {}).get("code")),
                       # SPEC §53.7: «*» or project id -> ISO time before which earlier chats are not shared
                       history_from=dict((m.get("limits") or {}).get("history_from") or {}))
        return out

    def set_code(space_id: str, uid: str, cur: Optional[Mapping[str, Any]], flag: bool) -> None:
        limits = dict((cur or {}).get("limits") or {})
        if bool(limits.get("code")) == flag:
            return
        limits["code"] = flag
        if not flag:
            limits.pop("code")
        get_store().set_member_limits(space_id, uid, limits)

    @router.get("/v1/spaces/{space_id}/members")
    def list_members(space_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        if s["kind"] != sp.SPACE_WORK:
            return {"members": [member_view({"user_id": act.user_id, "role": "owner"}, True)]}
        rows = get_store().members(s["id"])
        if not ms.project_scoped:
            ensure(ms, sp.C_MEMBERS_READ)
            full = sp.can(ms, sp.C_MEMBERS_WRITE)
            return {"members": [member_view(m, full) for m in rows],
                    "admin_read_all": admin_read_all()}
        # Project-scoped: whole-space members, and those sharing a project.
        mine = {p for p in ms.projects if sp.can(ms, sp.C_MEMBERS_READ, p)}
        out = [member_view(m, False) for m in rows
               if (m.get("project_scope") or "all") == "all" or set(m.get("projects") or {}) & mine]
        return {"members": out, "admin_read_all": admin_read_all()}

    def target_person(uid: str) -> str:
        u = _n(uid)
        d = users().get(u) or {}
        if not d.get("active") or _n(d.get("kind")) != own.KIND_HUMAN:
            raise _err(422, "space.member_not_person", "members are existing, active people")
        if _n(d.get("account_type") or "member") != "member":
            raise _err(422, "space.guest_phase4", "guests are invited with the guest flow")
        return u

    def check_projects(space_id: str, projects: Optional[Mapping[str, str]]) -> None:
        if not projects:
            return
        valid = set(get_store().project_ids(space_id))
        bad = sorted(p for p in projects if p not in valid)
        if bad:
            raise _err(422, "space.unknown_project", f"not projects of this space: {', '.join(bad)}")

    def owners(space_id: str) -> List[str]:
        return [m["user_id"] for m in get_store().members(space_id) if m["role"] == sp.ROLE_OWNER]

    @router.get("/v1/spaces/{space_id}/candidates")
    def member_candidates(space_id: str, act=Depends(any_actor)):
        """SPEC §56: the people an owner/admin may invite — active people with
        a full account who are not members yet. Names only."""
        s, ms = load(space_id, act)
        if s["kind"] != sp.SPACE_WORK:
            raise _err(422, "space.personal", "a personal space has only its person")
        ensure(ms, sp.C_MEMBERS_WRITE)
        have = {m["user_id"] for m in get_store().members(s["id"])}
        reg = get_registry() or {}
        out = []
        for uid, d in sorted(users().items()):
            if uid in have or not d.get("active") or _n(d.get("kind")) != own.KIND_HUMAN:
                continue
            if _n(d.get("account_type") or "member") != "member" or own.is_space_scope(reg, uid):
                continue
            out.append({"user_id": uid, "display_name": d.get("display_name") or uid})
        return {"people": out}

    @router.post("/v1/spaces/{space_id}/members", status_code=201)
    def add_member(space_id: str, req: MemberBody, act=Depends(any_actor)):
        s, ms = load(space_id, act, allow_admin=True)
        if s["kind"] != sp.SPACE_WORK:
            raise _err(422, "space.personal", "a personal space has only its person")
        uid = target_person(req.user_id)
        role, scope = _n(req.role), _n(req.project_scope) or sp.PROJECT_SCOPE_ALL
        if role not in _WORK_ROLES:
            raise _err(422, "space.role_unavailable",
                       "role must be owner, admin or member (guests: Phase 4, services: Phase 3)")
        if scope not in sp.PROJECT_SCOPES:
            raise _err(422, "space.bad_project_scope", "project_scope must be all or selected")
        projects = _norm_projects(req.projects) or {}
        if scope == sp.PROJECT_SCOPE_ALL and projects:
            raise _err(422, "space.projects_need_selected", "projects apply to project_scope=selected")
        if ms is None:
            # A server administrator who is not a member may add THEMSELVES,
            # as a plain member (§3.3): audited and visible to the members.
            if uid != act.user_id or role != sp.ROLE_MEMBER:
                raise _err(404, "space.not_found", "space not found")
            action = "member.add.admin_self"
        else:
            ensure(ms, sp.C_MEMBERS_OWNERS if role == sp.ROLE_OWNER else sp.C_MEMBERS_WRITE)
            action = "member.add"
        if get_store().member(s["id"], uid):
            raise _err(409, "space.already_member", f"'{uid}' is already a member")
        check_projects(s["id"], projects)
        get_store().upsert_member(s["id"], uid, role, scope, act.user_id,
                                  projects if scope == sp.PROJECT_SCOPE_SELECTED else {})
        if req.code:
            set_code(s["id"], uid, get_store().member(s["id"], uid), True)
        _set_history(get_store(), s["id"], uid, ["*"] if scope == sp.PROJECT_SCOPE_ALL else sorted(projects), req.share_history)
        refresh()
        _changed(ns, s["id"])
        audit(s["id"], act, action, uid, role=role, project_scope=scope, projects=sorted(projects),
              share_history=bool(req.share_history), **({"code": True} if req.code else {}))
        return member_view(get_store().member(s["id"], uid) or
                           {"user_id": uid, "role": role, "project_scope": scope}, True)

    @router.patch("/v1/spaces/{space_id}/members/{user_id}")
    def patch_member(space_id: str, user_id: str, req: MemberPatch, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        if s["kind"] != sp.SPACE_WORK:
            raise _err(422, "space.personal", "a personal space has only its person")
        uid = _n(user_id)
        cur = get_store().member(s["id"], uid)
        if not cur:
            raise _err(404, "space.member_not_found", "not a member")
        role = _n(req.role) or cur["role"]
        scope = _n(req.project_scope) or cur.get("project_scope") or sp.PROJECT_SCOPE_ALL
        if role not in _WORK_ROLES:
            raise _err(422, "space.role_unavailable", "role must be owner, admin or member")
        if scope not in sp.PROJECT_SCOPES:
            raise _err(422, "space.bad_project_scope", "project_scope must be all or selected")
        touches_owner = sp.ROLE_OWNER in (role, cur["role"])
        ensure(ms, sp.C_MEMBERS_OWNERS if touches_owner else sp.C_MEMBERS_WRITE)
        if cur["role"] == sp.ROLE_OWNER and role != sp.ROLE_OWNER and owners(s["id"]) == [uid]:
            raise _err(422, "space.last_owner", "a space keeps at least one owner")
        projects = _norm_projects(req.projects)
        if scope == sp.PROJECT_SCOPE_ALL:
            if projects:
                raise _err(422, "space.projects_need_selected",
                           "projects apply to project_scope=selected")
            # Widening to the whole space drops the per-project rows.
            projects = {} if cur.get("project_scope") == sp.PROJECT_SCOPE_SELECTED else None
        check_projects(s["id"], projects)
        get_store().upsert_member(s["id"], uid, role, scope, cur.get("invited_by") or act.user_id,
                                  projects)
        if req.code is not None:
            set_code(s["id"], uid, cur, bool(req.code))
        refresh()
        _changed(ns, s["id"])
        audit(s["id"], act, "member.update", uid, role=role, project_scope=scope,
              role_changed=role != cur["role"],
              projects=sorted(projects) if projects is not None else None,
              **({"code": bool(req.code)} if req.code is not None else {}))
        return member_view(get_store().member(s["id"], uid) or cur, True)

    @router.delete("/v1/spaces/{space_id}/members/{user_id}")
    def remove_member(space_id: str, user_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        if s["kind"] != sp.SPACE_WORK:
            raise _err(422, "space.personal", "a personal space has only its person")
        uid = _n(user_id)
        cur = get_store().member(s["id"], uid)
        if not cur:
            raise _err(404, "space.member_not_found", "not a member")
        if uid != act.user_id:      # leaving is always allowed (but the last owner)
            ensure(ms, sp.C_MEMBERS_OWNERS if cur["role"] == sp.ROLE_OWNER else sp.C_MEMBERS_WRITE)
        if cur["role"] == sp.ROLE_OWNER and owners(s["id"]) == [uid]:
            raise _err(422, "space.last_owner", "a space keeps at least one owner")
        get_store().remove_member(s["id"], uid)
        refresh()
        _changed(ns, s["id"])
        audit(s["id"], act, "member.leave" if uid == act.user_id else "member.remove", uid)
        return {"status": "removed", "user_id": uid}
    ns.member_view = member_view
    ns.target_person = target_person


def _register_project_members(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes of make_router(): per-project roles of the members. Names come from `ns` (see make_router)."""
    any_actor, audit, ensure, get_store, load, member_view, refresh = ns.any_actor, ns.audit, ns.ensure, ns.get_store, ns.load, ns.member_view, ns.refresh
    target_person = ns.target_person

    # -- project membership ----------------------------------------------------------
    def load_project(s: Mapping[str, Any], ms: sp.Membership, pid: str) -> str:
        if s["kind"] != sp.SPACE_WORK or pid not in set(get_store().project_ids(s["id"])):
            raise _err(404, "project.not_found", "project not found")
        if not sp.can(ms, sp.C_PROJECTS_READ, pid):
            raise _err(404, "project.not_found", "project not found")
        return pid

    @router.get("/v1/spaces/{space_id}/projects/{project_id}/members")
    def list_project_members(space_id: str, project_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        pid = load_project(s, ms, project_id)
        roles = get_store().project_members(pid)
        rows = []
        for m in get_store().members(s["id"]):
            if (m.get("project_scope") or "all") == "all":
                rows.append({**member_view(m, False), "project_role": None, "via": "space"})
            elif m["user_id"] in roles:
                rows.append({**member_view(m, False), "project_role": roles[m["user_id"]],
                             "via": "project"})
        return {"project_id": pid, "members": rows,
                "can_manage": sp.can(ms, sp.C_MEMBERS_WRITE)}

    @router.put("/v1/spaces/{space_id}/projects/{project_id}/members/{user_id}")
    def set_project_member(space_id: str, project_id: str, user_id: str, req: ProjectMemberBody,
                           act=Depends(any_actor)):
        s, ms = load(space_id, act)
        pid = load_project(s, ms, project_id)
        ensure(ms, sp.C_MEMBERS_WRITE)
        role = _n(req.role)
        if role not in _PROJECT_MEMBER_ROLES:
            raise _err(422, "space.bad_project_role",
                       f"project role must be one of {', '.join(_PROJECT_MEMBER_ROLES)}")
        uid = _n(user_id)
        cur = get_store().member(s["id"], uid)
        joined = False
        if not cur and req.join:
            # share one project with a person outside the space: selected scope, this project only
            uid = target_person(uid)
            get_store().upsert_member(s["id"], uid, sp.ROLE_MEMBER, sp.PROJECT_SCOPE_SELECTED,
                                      act.user_id, {pid: role})
            joined = True
        elif not cur:
            raise _err(422, "space.not_member", "add the person to the space first")
        elif (cur.get("project_scope") or "all") != sp.PROJECT_SCOPE_SELECTED:
            raise _err(422, "space.member_has_all_projects",
                       "this member already has every project (project_scope=all)")
        else:
            get_store().set_project_member(pid, uid, role)
        if joined or not cur or cur.get("project_scope") == sp.PROJECT_SCOPE_SELECTED:
            _set_history(get_store(), s["id"], uid, [pid], req.share_history)
        refresh()
        _changed(ns, s["id"], pid)
        audit(s["id"], act, "project_member.set", uid, project=pid, role=role,
              share_history=bool(req.share_history), **({"joined": True} if joined else {}))
        return {"status": "set", "project_id": pid, "user_id": uid, "role": role, "joined": joined}

    @router.delete("/v1/spaces/{space_id}/projects/{project_id}/members/{user_id}")
    def remove_project_member(space_id: str, project_id: str, user_id: str,
                              prune: bool = False, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        pid = load_project(s, ms, project_id)
        uid = _n(user_id)
        if uid != act.user_id:          # leaving a project is always allowed
            ensure(ms, sp.C_MEMBERS_WRITE)
        if not get_store().remove_project_member(pid, uid):
            raise _err(404, "space.member_not_found", "not a member of this project")
        pruned = False
        if prune:
            # a person who joined only through shared projects leaves the space with the last one
            cur = get_store().member(s["id"], uid)
            if (cur and cur["role"] == sp.ROLE_MEMBER
                    and (cur.get("project_scope") or "all") == sp.PROJECT_SCOPE_SELECTED
                    and not (cur.get("projects") or {})):
                get_store().remove_member(s["id"], uid)
                pruned = True
        refresh()
        _changed(ns, s["id"], pid)
        audit(s["id"], act, "project_member.remove", uid, project=pid,
              **({"left_space": True} if pruned else {}))
        return {"status": "removed", "project_id": pid, "user_id": uid, "left_space": pruned}

    # ── for brain-assist: the same routes AS a person (the service vouches for `as_user`) ──
    if ns.require_service is not None:
        def as_person(as_user: str) -> Actor:
            uid = _n(as_user)
            d = ns.users().get(uid) or {}
            if not d.get("active") or _n(d.get("kind") or "human") != own.KIND_HUMAN:
                raise _err(422, "space.bad_person", "as_user must be an active person")
            return Actor(user_id=uid, is_admin=False, via="service-as-user", scopes=[uid])

        @router.get("/v1/internal/spaces/{space_id}/projects/{project_id}/members")
        def internal_list_project_members(space_id: str, project_id: str, as_user: str = Query(...),
                                          _svc=Depends(ns.require_service)):
            return list_project_members(space_id, project_id, act=as_person(as_user))

        @router.put("/v1/internal/spaces/{space_id}/projects/{project_id}/members/{user_id}")
        def internal_set_project_member(space_id: str, project_id: str, user_id: str,
                                        req: ProjectMemberBody, as_user: str = Query(...),
                                        _svc=Depends(ns.require_service)):
            return set_project_member(space_id, project_id, user_id, req, act=as_person(as_user))

        @router.delete("/v1/internal/spaces/{space_id}/projects/{project_id}/members/{user_id}")
        def internal_remove_project_member(space_id: str, project_id: str, user_id: str,
                                           as_user: str = Query(...), _svc=Depends(ns.require_service)):
            return remove_project_member(space_id, project_id, user_id, prune=True,
                                         act=as_person(as_user))


def _register_audit(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes of make_router(): the space audit log. Names come from `ns` (see make_router)."""
    any_actor, ensure, get_store, load = ns.any_actor, ns.ensure, ns.get_store, ns.load

    # -- audit -----------------------------------------------------------------------
    @router.get("/v1/spaces/{space_id}/audit")
    def space_audit(space_id: str, limit: int = 200, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        if s["kind"] != sp.SPACE_WORK:
            return {"events": []}
        lim = max(1, min(int(limit), 1000))
        rows = get_store().audit_rows(s["id"], lim)
        if sp.can(ms, sp.C_AUDIT_READ):
            return {"events": rows}
        ensure(ms, sp.C_AUDIT_READ_OWN)
        # Members: their own actions, plus every server-administrator read and
        # setting change — «un amministratore ha consultato questo spazio».
        return {"events": [r for r in rows if r["actor"] == act.user_id
                           or r["action"].startswith(("admin.", "settings."))]}


def _register_admin(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes of make_router(): the admin views and settings. Names come from `ns` (see make_router)."""
    admin_only, admin_read_all, admin_reads, audit, clock, enabled, get_registry, get_store, list_memories, member_view, need_enabled = ns.admin_only, ns.admin_read_all, ns.admin_reads, ns.audit, ns.clock, ns.enabled, ns.get_registry, ns.get_store, ns.list_memories, ns.member_view, ns.need_enabled

    # -- server administrator ------------------------------------------------------------
    def admin_meta(s: Mapping[str, Any]) -> Dict[str, Any]:
        rows = get_store().members(s["id"])
        try:
            storage = get_store().memory_count(s["scope_id"])
        except Exception:  # noqa: BLE001
            storage = None
        return {"id": s["id"], "kind": s["kind"], "name": s.get("name") or "",
                "status": s.get("status") or "active", "created_at": s.get("created_at"),
                "owners": sorted(m["user_id"] for m in rows if m["role"] == sp.ROLE_OWNER),
                "members": [member_view(m, False) for m in rows],
                "projects": len(get_store().project_ids(s["id"])),
                "memories": storage}

    @router.get("/v1/admin/spaces")
    def admin_spaces(act=Depends(admin_only)):
        need_enabled()
        on = admin_read_all()
        return {"admin_read_all": on,
                "spaces": [{**admin_meta(s), "content_readable": on}
                           for s in get_store().work_spaces()]}

    @router.get("/v1/admin/spaces/{space_id}")
    def admin_space(space_id: str, act=Depends(admin_only)):
        need_enabled()
        s = get_store().get_space(str(space_id))
        if not s or s["kind"] != sp.SPACE_WORK:
            raise _err(404, "space.not_found", "space not found")
        m = get_store().member(s["id"], act.user_id)
        acc = sp.admin_access(_space_obj(s), is_server_admin=True, admin_read_all=admin_read_all(),
                              membership=_membership(s, m) if m else None)
        return {**admin_meta(s), "access": {"metadata": acc.metadata, "read": acc.read,
                                            "write": acc.write, "audited": acc.audit,
                                            "member": bool(m)}}

    @router.get("/v1/admin/spaces/{space_id}/memories")
    def admin_space_memories(space_id: str, limit: int = 100, act=Depends(admin_only)):
        """Read-only content for the administration view (never ERI turns)."""
        need_enabled()
        s = get_store().get_space(str(space_id))
        if not s or s["kind"] != sp.SPACE_WORK:
            raise _err(404, "space.not_found", "space not found")
        m = get_store().member(s["id"], act.user_id)
        ms = _membership(s, m) if m else None
        acc = sp.admin_access(_space_obj(s), is_server_admin=True,
                              admin_read_all=admin_read_all(), membership=ms)
        if not acc.read:
            if ms is not None and sp.can(ms, sp.C_MEMORY_READ):
                pass        # a member reads as a member, without an admin row
            else:
                raise _err(404, "space.not_found", "space not found")
        if acc.audit:
            key = (act.user_id, s["id"], "memories")
            now = clock()
            if admin_reads.get(key, 0) <= now:
                admin_reads[key] = now + ADMIN_READ_TTL_S
                audit(s["id"], act, "admin.read", s["id"], area="memories")
        lim = max(1, min(int(limit), 500))
        return {"space_id": s["id"], "read_only": True,
                "memories": list_memories(s["scope_id"], lim)}

    @router.get("/v1/admin/settings/spaces")
    def admin_settings(act=Depends(admin_only)):
        stored = get_store().get_setting(sp.SETTING_ADMIN_READ_ALL)
        return {"admin_read_all": sp.resolve_admin_read_all(stored, get_registry()),
                "source": "stored" if isinstance(stored, Mapping) and
                isinstance(stored.get("value"), bool) else "default",
                "default": sp.default_admin_read_all(get_registry()),
                "breakglass": False, "enabled": enabled()}

    @router.patch("/v1/admin/settings/spaces")
    def patch_admin_settings(req: SpacesSettingsPatch, act=Depends(admin_only)):
        before = admin_read_all()
        get_store().set_setting(sp.SETTING_ADMIN_READ_ALL, {
            "value": bool(req.admin_read_all), "source": "api",
            "updated_by": act.user_id,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        if before != bool(req.admin_read_all):
            # Every change is visible to the owners/admins of every work space (§3.3).
            try:
                spaces = get_store().work_spaces()
            except Exception:  # noqa: BLE001
                spaces = []
            for s in spaces:
                audit(s["id"], act, "settings.admin_read_all", s["id"],
                      before=before, after=bool(req.admin_read_all))
        return admin_settings(act)


def _register_internal(router: APIRouter, ns: SimpleNamespace) -> None:
    """Routes of make_router(): the brain-assist internal routes (SPEC §53). Names come from `ns` (see make_router)."""
    enabled, get_registry, get_store, my_spaces, need_enabled, require_service, users = ns.enabled, ns.get_registry, ns.get_store, ns.my_spaces, ns.need_enabled, ns.require_service, ns.users

    # ── for brain-assist (SPEC §53): the space a turn runs in ─────────────────
    if require_service is not None:
        @router.get("/v1/internal/spaces")
        def internal_list_spaces(as_user: str = Query(...), _svc=Depends(require_service)):
            """The person's spaces: personal + work spaces they are a member of.
            Same shape as GET /v1/spaces."""
            uid = _n(as_user)
            d = users().get(uid) or {}
            if not d.get("active") or _n(d.get("kind") or "human") != own.KIND_HUMAN:
                raise _err(422, "space.bad_person", "as_user must be an active person")
            act = Actor(user_id=uid, is_admin=False, via="service-as-user", scopes=[uid])
            return {"spaces": my_spaces(act), "default_space": sp.personal_space_id(uid),
                    "enabled": enabled()}

        @router.get("/v1/internal/spaces/{space_id}/context")
        def internal_space_context(space_id: str, as_user: str, _svc=Depends(require_service)):
            """What a turn needs to run in `space_id` as `as_user`: the scopes it
            may read and write (sp.resolve_active_space, the same rule as
            X-Brain-Space here), the membership and the space's instructions.
            404 for a non-member or an unknown space; with the flag off the
            request stays personal (`personal: true`)."""
            uid = _n(as_user)
            d = users().get(uid) or {}
            if not d.get("active") or _n(d.get("kind") or "human") != own.KIND_HUMAN:
                raise _err(422, "space.bad_person", "as_user must be an active person")
            try:
                active = sp.resolve_active_space(get_registry(), person=uid, requested=space_id,
                                                 enabled=enabled())
            except sp.SpaceError as e:
                raise _from_space_error(e)
            if active is None:
                return {"space": {"id": sp.personal_space_id(uid), "kind": sp.SPACE_PERSONAL},
                        "personal": True}
            s = get_store().get_space(active.context.id) or {}
            ctx = active.context
            # SPEC §55: may the person use ERI Code here, and in which projects
            # (owners/admins by role, a member with the `code` flag; fail-closed
            # without the membership row)
            code, code_pids = False, []
            m_row = get_store().member(ctx.id, uid)
            if m_row:
                ms = _membership({"id": ctx.id}, m_row)
                flag = bool((ms.limits or {}).get("code"))
                if ms.project_scoped:
                    code_pids = sorted(p for p in ms.projects
                                       if sp.can(ms, sp.C_CODE, p, code_permission=flag))
                    code = bool(code_pids)
                else:
                    code = sp.can(ms, sp.C_CODE, code_permission=flag)
            # Fence-removal plan: does anybody else read this space? Fail-closed
            # (a failure to tell = shared), so a personal tool never runs on a guess.
            try:
                everyone = [_membership({"id": ctx.id}, r) for r in get_store().members(ctx.id)]
                shared = bool(sp.other_readers(everyone, uid))
                # only the projects KNOWN to have no other reader: an id missing from
                # this list is treated as shared by the caller (fail-closed)
                private_pids = sorted(pid for pid in get_store().project_ids(ctx.id)
                                      if not sp.other_readers(everyone, uid, pid))
            except Exception:
                shared, private_pids = True, []
            hist = dict(((m_row or {}).get("limits") or {}).get("history_from") or {})
            return {"personal": False,
                    "history_from": hist,
                    "shared": shared, "private_project_ids": private_pids,
                    "space": {"id": ctx.id, "kind": ctx.kind, "scope_id": ctx.scope_id,
                              "agent_scope": ctx.agent_scope, "name": s.get("name") or "",
                              "instructions": s.get("instructions") or "",
                              "status": s.get("status") or "active"},
                    "role": ctx.role,
                    "project_scope": "selected" if ctx.project_filter is not None else "all",
                    "projects": sorted(ctx.project_slugs or ()),
                    # SPEC §54: the project ids too (brain-assist binds chats,
                    # schedules and folders to project ids, not slugs)
                    "project_ids": sorted(ctx.project_filter or ()),
                    "code": code, "code_project_ids": code_pids,
                    "readable": list(active.readable), "writable": list(active.writable)}

        @router.get("/v1/internal/space-scopes")
        def internal_space_scopes(_svc=Depends(require_service)):
            """SPEC §60: the memory scopes of the active work spaces, for the
            nightly memory jobs (consolidation, hierarchy, hygiene, insights).
            `/v1/users` hides them on purpose; a job reaches a work scope only
            with its space's `X-Brain-Space` (§50.3). Names and ids only."""
            need_enabled()
            out = []
            for s in get_store().work_spaces():
                if (s.get("status") or "active") != "active":
                    continue
                out.append({"space_id": s["id"], "scope_id": s["scope_id"],
                            "agent_scope": own.work_agent_scope(s["scope_id"]),
                            "name": s.get("name") or ""})
            return {"scopes": out}

        @router.post("/v1/internal/spaces/{space_id}/audit", status_code=201)
        def internal_space_audit(space_id: str, req: InternalAudit, as_user: str,
                                 _svc=Depends(require_service)):
            """A row in a work space's audit written by brain-assist for
            something a member did there (SPEC §54.7: a forge connection
            linked or unlinked). The person must be a member; names only."""
            uid = _n(as_user)
            d = users().get(uid) or {}
            if not d.get("active") or _n(d.get("kind") or "human") != own.KIND_HUMAN:
                raise _err(422, "space.bad_person", "as_user must be an active person")
            need_enabled()
            s = get_store().get_space(str(space_id or ""))
            m = get_store().member(str(space_id or ""), uid) if s else None
            if not s or s["kind"] != sp.SPACE_WORK or m is None:
                raise _err(404, "space.not_found", "space not found")
            detail = {str(k)[:40]: (v if isinstance(v, (bool, int, float)) else str(v)[:120])
                      for k, v in list((req.detail or {}).items())[:10]}
            try:
                get_store().audit(s["id"], uid, "brain-assist", req.action, req.target, detail)
            except Exception as e:  # noqa: BLE001
                raise _err(503, "space.audit_unavailable", f"audit not written ({type(e).__name__})")
            return {"ok": True}


def make_router(*, get_store: Callable[[], Any], any_actor, admin_only,
                get_registry: Callable[[], Mapping[str, Any]],
                refresh: Callable[[], None],
                list_memories: Callable[[str, int], List[Dict[str, Any]]],
                env: Optional[Mapping[str, str]] = None,
                clock: Callable[[], float] = time.time,
                require_service=None,
                members_changed: Optional[Callable[..., Any]] = None) -> APIRouter:
    """`members_changed(space_id, project_id=None)`: SPEC 1001 P2, called after a member or a project member changed (never raises).
    `get_store()` returns a PgSpaceStore (tests: an in-memory double).
    `list_memories(scope, limit)` is the admin's read-only content path."""
    router = APIRouter()
    admin_reads: Dict[Tuple[str, str, str], float] = {}
    ns = SimpleNamespace(get_store=get_store, any_actor=any_actor, admin_only=admin_only,
                         get_registry=get_registry, refresh=refresh, list_memories=list_memories,
                         env=env, clock=clock, require_service=require_service, router=router, members_changed=members_changed,
                         admin_reads=admin_reads)
    _register_helpers(router, ns)
    _register_spaces(router, ns)
    _register_members(router, ns)
    _register_project_members(router, ns)
    _register_audit(router, ns)
    _register_admin(router, ns)
    _register_internal(router, ns)
    router.my_spaces = ns.my_spaces          # type: ignore[attr-defined]  (/v1/me)
    router.load_space = ns.load              # type: ignore[attr-defined]  (projects.py)
    router.space_audit = ns.audit            # type: ignore[attr-defined]  (projects.py)
    return router


# ── Small helpers ────────────────────────────────────────────────────────────

class InternalAudit(BaseModel):
    """What brain-assist may write in a space's audit (SPEC §54.7): only its
    own actions, never free text from a person."""
    action: str = Field(pattern=r"^connection\.(link|unlink)$")
    target: str = Field("", max_length=64)
    detail: Dict[str, Any] = Field(default_factory=dict)


def _setting_value(v: Any) -> Any:
    return v.get("value") if isinstance(v, Mapping) else v


def _slugify(name: str) -> Optional[str]:
    s = re.sub(r"[^a-z0-9]+", "-", _n(name)).strip("-")[:64]
    return s if sp.valid_project_slug(s) else None


def _validated_fields(d: Mapping[str, Any], creating: bool = False) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if d.get("name") is not None and not creating:
        name = " ".join(str(d["name"]).split())
        if not name:
            raise _err(422, "space.bad_name", "name cannot be empty")
        out["name"] = name
    if d.get("slug"):
        if not sp.valid_project_slug(d["slug"]):
            raise _err(422, "space.bad_slug", "slug: lowercase [a-z0-9._-], 1-64 chars")
        out["slug"] = d["slug"]
    if d.get("color"):
        if not _COLOR_RE.fullmatch(d["color"]):
            raise _err(422, "space.bad_color", "color: #rrggbb")
        out["color"] = d["color"].lower()
    if d.get("icon"):
        if not _ICON_RE.fullmatch(d["icon"]):
            raise _err(422, "space.bad_icon", "icon: a short lowercase name")
        out["icon"] = d["icon"]
    if d.get("instructions") is not None:
        out["instructions"] = str(d["instructions"])
    if d.get("status") is not None:
        if d["status"] not in ("active", "archived"):
            raise _err(422, "space.bad_status", "status: active or archived")
        out["status"] = d["status"]
    return out
