# SPDX-License-Identifier: AGPL-3.0-only
"""Project registry (/v1/projects): the historical `projects` table, written alongside first-class projects."""

import projects as _projects_api
import psycopg2
import re
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from .store import get_pg_conn
from .identity import default_user, require_owner

router = APIRouter()

# ── Project registry ──────────────────────────────────────────────────────────

_projects_ready = False
# No preloaded projects. The list of this installation's repos used to be here
# — including real customer names, which in a publishable repository are a
# leak of commercial information disguised as a seed.
# Projects are created from the dashboard or via POST /v1/projects.
_INITIAL_PROJECTS: List[tuple] = []

def _ensure_projects_table():
    global _projects_ready
    if _projects_ready: return
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS projects (
                    slug        TEXT PRIMARY KEY,
                    name        TEXT NOT NULL,
                    description TEXT,
                    forgejo_url TEXT,
                    github_url  TEXT,
                    language    TEXT,
                    status      TEXT NOT NULL DEFAULT 'active',
                    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
                )""")
            cur.execute("ALTER TABLE projects ADD COLUMN IF NOT EXISTS siyuan_doc_id TEXT")
            cur.execute("SELECT COUNT(*) FROM projects")
            if cur.fetchone()[0] == 0:
                cur.executemany(
                    "INSERT INTO projects (slug, name, description, forgejo_url, github_url) "
                    "VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    _INITIAL_PROJECTS)
        _projects_ready = True
    finally:
        conn.close()

class ProjectCreateRequest(BaseModel):
    slug: str
    name: str
    description: Optional[str] = None
    forgejo_url: Optional[str] = None
    github_url: Optional[str] = None
    language: Optional[str] = None
    status: str = "active"

class ProjectPatchRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    forgejo_url: Optional[str] = None
    github_url: Optional[str] = None
    language: Optional[str] = None
    status: Optional[str] = None

@router.get("/v1/projects/")
def list_projects(status: Optional[str] = None):
    require_owner()
    _ensure_projects_table()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            if status:
                cur.execute("""SELECT slug, name, description, forgejo_url, github_url,
                    language, status, created_at FROM projects WHERE status=%s ORDER BY slug""", (status,))
            else:
                cur.execute("""SELECT slug, name, description, forgejo_url, github_url,
                    language, status, created_at FROM projects ORDER BY slug""")
            rows = cur.fetchall()
    finally:
        conn.close()
    return {"results": [{"slug": r[0], "name": r[1], "description": r[2],
                         "forgejo_url": r[3], "github_url": r[4], "language": r[5],
                         "status": r[6], "created_at": r[7].isoformat() if r[7] else None}
                        for r in rows]}

@router.post("/v1/projects/")
def create_project(req: ProjectCreateRequest):
    require_owner()
    _ensure_projects_table()
    slug = req.slug.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", slug):
        raise HTTPException(422, "slug: lowercase letters/digits/._- only")
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO projects (slug, name, description, forgejo_url, github_url, language, status) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING created_at",
                (slug, req.name, req.description, req.forgejo_url, req.github_url, req.language, req.status))
            row = cur.fetchone()
            # Double write (SPEC §51): the project in the owner's personal space,
            # with its attachments. Never fatal.
            _projects_api.legacy_mirror_create(cur, default_user(), {
                "slug": slug, "name": req.name, "description": req.description,
                "forgejo_url": req.forgejo_url, "github_url": req.github_url, "status": req.status})
    except psycopg2.errors.UniqueViolation:
        raise HTTPException(409, f"project '{slug}' already exists")
    finally:
        conn.close()
    return {"slug": slug, "created_at": row[0].isoformat()}

@router.get("/v1/projects/{slug}")
def get_project(slug: str):
    require_owner()
    _ensure_projects_table()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""SELECT slug, name, description, forgejo_url, github_url,
                language, status, created_at, updated_at FROM projects WHERE slug=%s""",
                (slug.strip().lower(),))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(404, "project not found")
    return {"slug": row[0], "name": row[1], "description": row[2],
            "forgejo_url": row[3], "github_url": row[4], "language": row[5],
            "status": row[6], "created_at": row[7].isoformat() if row[7] else None,
            "updated_at": row[8].isoformat() if row[8] else None}

@router.patch("/v1/projects/{slug}")
def update_project(slug: str, req: ProjectPatchRequest):
    require_owner()
    _ensure_projects_table()
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(422, "no fields to update")
    set_parts = [f"{k} = %s" for k in updates] + ["updated_at = now()"]
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                f"UPDATE projects SET {', '.join(set_parts)} WHERE slug=%s RETURNING slug",
                list(updates.values()) + [slug.strip().lower()])
            row = cur.fetchone()
            if row:
                _projects_api.legacy_mirror_update(cur, default_user(), row[0], updates)
    finally:
        conn.close()
    if not row:
        raise HTTPException(404, "project not found")
    return {"slug": row[0], "status": "updated"}

@router.delete("/v1/projects/{slug}")
def delete_project(slug: str):
    require_owner()
    _ensure_projects_table()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("DELETE FROM projects WHERE slug=%s RETURNING slug", (slug.strip().lower(),))
            row = cur.fetchone()
            if row:
                _projects_api.legacy_mirror_delete(cur, default_user(), row[0])
    finally:
        conn.close()
    if not row:
        raise HTTPException(404, "project not found")
    return {"deleted": slug}
