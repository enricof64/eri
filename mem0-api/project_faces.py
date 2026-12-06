# SPDX-License-Identifier: AGPL-3.0-only
"""Project faces and templates: schema bootstrap (design 2026-12-05-business-projects).

Migration 0029 adds two tables (``brain_project_faces``, ``brain_project_template_runs``).
Like 0008 it is applied at startup when missing (the SPEC §49.4 pattern), so an
installation that upgrades the image gets the tables without a manual step; until then
the faces routes answer 503 (``FACES["on"]`` is False). The routes and the Postgres store
live in this module too.

Routes (errors carry ``X-Error-Code``; a non-member gets 404):

  GET /v1/project-faces                                  the vocabulary and what each face brings
  GET /v1/spaces/{id}/projects/{pid}/faces               faces, capabilities, applied templates
  PUT /v1/spaces/{id}/projects/{pid}/faces               replace the face set, apply new templates

and ``/v1/internal/…?as_user=`` for brain-assist. ``PUT`` needs ``projects.write`` (a
``guest_readonly`` member is refused). Applying a face template is **once per project and
face**: the ``brain_project_template_runs`` row is claimed first (``ON CONFLICT DO
NOTHING``) and the seeds are created only if the claim succeeded, in the same
transaction, so a concurrent double submit or a retry is a no-op. Only documents and
goals are created (goals count against the cap of 5); milestones, routines and suggested
link kinds come back as ``suggestions`` because their stores are not part of this change.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from brain_core.scopes import project_templates as pt
from brain_core.scopes import spaces as sp

MIGRATION_VERSION = "0029_project_faces"
TABLES = ("brain_project_faces", "brain_project_template_runs")

#: flipped by ``mounts`` after ``ensure_project_faces`` (like ``spaces.PROJECT_COLOR``)
FACES = {"on": False}


def migration_path() -> Path:
    import brain_core
    return Path(brain_core.__file__).resolve().parent / "db" / "migrations" / f"{MIGRATION_VERSION}.sql"


def ensure_project_faces(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0029 when missing. Needs ``brain_projects`` (0007). Returns ``present``,
    ``applied`` or ``waiting``."""
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT " + " AND ".join(f"to_regclass('public.{t}') IS NOT NULL"
                                                 for t in TABLES))
            row = cur.fetchone()
            present = bool(row and row[0])
            cur.execute("SELECT to_regclass('public.brain_projects') IS NOT NULL")
            r2 = cur.fetchone()
            ready = bool(r2 and r2[0])
        conn.rollback()
        if present:
            return "present"
        if not ready:
            log("project faces: schema 0029 waits for 0007 (brain_projects missing)")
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
        log(f"project faces: schema {MIGRATION_VERSION} applied")
        return "applied"
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


# ── Postgres store ───────────────────────────────────────────────────────────

class PgFaceStore:
    """Every method opens and closes its own connection, like the other stores."""

    def __init__(self, get_pg_conn: Callable[[], Any]):
        self._conn = get_pg_conn

    def _q(self, sql: str, args=()):
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, args)
                rows = cur.fetchall()
            conn.rollback()
        finally:
            conn.close()
        return rows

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

    def faces(self, project_id: str) -> List[str]:
        return [r[0] for r in self._q("SELECT face FROM brain_project_faces WHERE project_id=%s",
                                      (project_id,))]

    def faces_many(self, project_ids: Sequence[str]) -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = {}
        if project_ids:
            for pid, face in self._q("SELECT project_id, face FROM brain_project_faces "
                                     "WHERE project_id = ANY(%s)", (list(project_ids),)):
                out.setdefault(pid, []).append(face)
        return out

    def runs(self, project_id: str) -> List[str]:
        return [r[0] for r in self._q("SELECT face FROM brain_project_template_runs "
                                      "WHERE project_id=%s", (project_id,))]

    def replace_faces(self, project_id: str, faces: Sequence[str], actor: str) -> None:
        def run(cur):
            cur.execute("DELETE FROM brain_project_faces WHERE project_id=%s AND NOT (face = ANY(%s))",
                        (project_id, list(faces)))
            for f in faces:
                cur.execute("INSERT INTO brain_project_faces (project_id, face, added_by) "
                            "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (project_id, f, actor))
        self._tx(run)

    def apply_face(self, project_id: str, face: str, actor: str, docs: Sequence[Mapping[str, Any]],
                   goals: Sequence[Mapping[str, Any]], goal_cap: int) -> Optional[Dict[str, List[str]]]:
        """Claim the (project, face) run and create its seeds in ONE transaction.
        Returns what was created, or None when the run was already claimed."""
        def run(cur):
            cur.execute("INSERT INTO brain_project_template_runs (project_id, face, applied_by) "
                        "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING face",
                        (project_id, face, actor))
            if not cur.fetchone():
                return None
            made: Dict[str, List[str]] = {"docs": [], "goals": []}
            if docs:
                cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"pd:{project_id}:doc",))
                cur.execute("SELECT COALESCE(max(number), 0) FROM brain_project_docs "
                            "WHERE project_id=%s AND kind='doc'", (project_id,))
                number = cur.fetchone()[0]
                for d in docs:
                    number += 1
                    cur.execute("INSERT INTO brain_project_docs (id, project_id, kind, number, title, "
                                "body, status, author) VALUES (%s,%s,'doc',%s,%s,%s,'draft',%s)",
                                (d["id"], project_id, number, d["title"], d["body"], actor))
                    made["docs"].append(d["id"])
            if goals:
                cur.execute("SELECT count(*) FROM brain_project_goals "
                            "WHERE project_id=%s AND status<>'dropped'", (project_id,))
                room = max(0, goal_cap - int(cur.fetchone()[0]))
                for g in goals[:room]:
                    cur.execute("INSERT INTO brain_project_goals (id, project_id, title, description, "
                                "status, created_by) VALUES (%s,%s,%s,'','active',%s)",
                                (g["id"], project_id, g["title"], actor))
                    made["goals"].append(g["id"])
            cur.execute("UPDATE brain_project_template_runs SET created=%s "
                        "WHERE project_id=%s AND face=%s", (json.dumps(made), project_id, face))
            return made
        return self._tx(run)


# ── the service: what the routes and project creation share ──────────────────

def catalog() -> List[Dict[str, Any]]:
    """The vocabulary with what each face brings (no database, no person)."""
    out = []
    for f in pt.FACES:
        t = pt.TEMPLATES[f]
        out.append({"face": f, "sections": list(t.sections), "capabilities": list(t.capabilities),
                    "docs": [{"key": d.key, "title": d.title, "pin": d.pin} for d in t.docs],
                    "goals": [{"key": g.key, "title": g.title} for g in t.goals],
                    "milestones": [{"key": m.key, "title": m.title, "offset_days": m.offset_days}
                                   for m in t.milestones],
                    "routines": [{"key": r.key, "title": r.title, "cron": r.cron} for r in t.routines],
                    "suggested_links": list(t.suggested_links)})
    return out


def effective_faces(stored: Sequence[str], links: Optional[Sequence[Mapping[str, Any]]]) -> tuple:
    """Stored faces, or those implied by old links (no backfill: see ``face_of_legacy``)."""
    return tuple(stored) or pt.face_of_legacy(links)


def set_faces(store, project: Mapping[str, Any], actor: str, faces: Optional[Sequence[Any]], *,
              can_goals: bool, new_doc_id: Callable[[], str], new_goal_id: Callable[[], str],
              anchor: Optional[date] = None, goals_on: bool = True) -> Dict[str, Any]:
    """Replace the project's face set, then apply the template of every face that has never
    been applied. Raises ``pt.FaceError`` on an unknown face (nothing is written)."""
    fs = pt.normalize_faces(faces)
    pid = project["id"]
    store.replace_faces(pid, fs, actor)
    applied: Dict[str, Dict[str, List[str]]] = {}
    for f in pt.unapplied(fs, store.runs(pid)):
        t = pt.TEMPLATES[f]
        docs = [{"id": new_doc_id(), "title": d.title, "body": d.body} for d in t.docs]
        goals = ([{"id": new_goal_id(), "title": g.title} for g in t.goals]
                 if (can_goals and goals_on) else [])
        made = store.apply_face(pid, f, actor, docs, goals, pt.MAX_GOALS)
        if made is not None:
            applied[f] = made
    plan = pt.compose(fs, anchor or datetime.now(timezone.utc).date())
    return {"faces": list(fs), "applied": applied,
            "suggestions": {"milestones": [{"key": m.key, "title": m.title,
                                            "date": d.isoformat() if d else None}
                                           for m, d in plan.milestones],
                            "routines": [{"key": r.key, "title": r.title, "cron": r.cron}
                                         for r in plan.routines],
                            "links": list(plan.suggested_links)},
            "sections": list(plan.sections), "capabilities": list(plan.capabilities)}


class FacesBody(BaseModel):
    faces: List[str] = Field(default_factory=list, max_length=pt.MAX_FACES)


def make_router(*, get_store: Callable[[], Any], get_space_store: Callable[[], Any], any_actor,
                spaces_router, internal: bool = False, new_doc_id: Callable[[], str],
                new_goal_id: Callable[[], str], goals_on: Callable[[], bool] = lambda: True,
                env: Optional[Mapping[str, str]] = None) -> APIRouter:
    """``internal=True``: under ``/v1/internal`` with ``any_actor`` = ``tickets.internal_actor``."""
    import os
    router = APIRouter()
    B = "/v1/internal" if internal else "/v1"
    load_space = spaces_router.load_space
    space_audit = spaces_router.space_audit

    def load(space_id: str, act, pid: str):
        if not sp.spaces_enabled(os.environ if env is None else env):
            raise _err(404, "spaces.disabled", "spaces are not enabled on this server")
        if not FACES["on"]:
            raise _err(503, "project.faces_unavailable", "project faces are not available yet")
        s, ms = load_space(space_id, act)
        p = get_space_store().get_project(s["id"], str(pid or ""))
        if not p or not sp.can(ms, sp.C_PROJECTS_READ, p["id"]):
            raise _err(404, "project.not_found", "project not found")
        return s, ms, p

    def view(p, ms) -> Dict[str, Any]:
        st = get_store()
        stored = st.faces(p["id"])
        links = get_space_store().links(p["id"]) if sp.can(ms, sp.C_LINKS_READ, p["id"]) else []
        eff = effective_faces(stored, links)
        return {"project_id": p["id"], "faces": stored, "effective_faces": list(eff),
                "applied": sorted(st.runs(p["id"])),
                "capabilities": sp.project_capabilities(links, eff),
                "can_write": sp.can(ms, sp.C_PROJECTS_WRITE, p["id"])}

    @router.get(B + "/project-faces")
    def faces_catalog(act=Depends(any_actor)):
        return {"faces": catalog(), "max_goals": pt.MAX_GOALS}

    @router.get(B + "/spaces/{space_id}/projects/{project_id}/faces")
    def get_faces(space_id: str, project_id: str, act=Depends(any_actor)):
        _s, ms, p = load(space_id, act, project_id)
        return view(p, ms)

    @router.put(B + "/spaces/{space_id}/projects/{project_id}/faces")
    def put_faces(space_id: str, project_id: str, req: FacesBody, act=Depends(any_actor)):
        s, ms, p = load(space_id, act, project_id)
        try:
            sp.ensure(ms, sp.C_PROJECTS_WRITE, p["id"])
        except sp.SpaceError as e:
            raise _err(e.status, e.code, str(e))
        if p.get("status") == "archived":
            raise _err(422, "project.archived", "the project is archived")
        try:
            out = set_faces(get_store(), p, act.user_id, req.faces,
                            can_goals=sp.can(ms, sp.C_TICKETS_WRITE, p["id"]),
                            new_doc_id=new_doc_id, new_goal_id=new_goal_id, goals_on=goals_on())
        except pt.FaceError as e:
            raise _err(422, e.code, str(e))
        space_audit(s["id"], act, "project.faces", p["id"], faces=out["faces"],
                    applied=sorted(out["applied"]))
        return {**view(p, ms), "applied_now": out["applied"], "suggestions": out["suggestions"],
                "sections": out["sections"]}

    return router
