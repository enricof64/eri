# SPDX-License-Identifier: AGPL-3.0-only
"""Project faces and templates: schema bootstrap (design 2026-12-05-business-projects).

Migration 0029 adds two tables (``brain_project_faces``, ``brain_project_template_runs``).
Like 0008 it is applied at startup when missing (the SPEC §49.4 pattern), so an
installation that upgrades the image gets the tables without a manual step; until then
the faces routes answer 503 (``FACES["on"]`` is False). The routes and the Postgres store
live in this module too (added by the API change of the same design).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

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
