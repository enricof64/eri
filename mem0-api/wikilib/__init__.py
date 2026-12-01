# SPDX-License-Identifier: AGPL-3.0-only
"""The native wiki (SPEC §806): Markdown files in a vault plus a rebuildable index.

`fm` (front matter and Markdown facts) · `vault` (files, safe paths) · `index` (memory and
Postgres stores) · `access` (who may read or write a wiki: the Work/space rules, reused) ·
`service` (the rules) · `routes` (`/v1/wiki/*` and `/v1/internal/wiki/*`) · `transfer`
(import and export). No import from `notes_*`: the module is meant to be extractable.
"""
from __future__ import annotations

from typing import Any, Callable

MIGRATION_VERSION = "0025_wiki"
TABLES = ("wiki_wikis", "wiki_pages", "wiki_links", "wiki_page_versions")
_SCHEMA_PROBE = "SELECT " + " AND ".join(f"to_regclass('public.{t}') IS NOT NULL" for t in TABLES)


def migration_path():
    from pathlib import Path
    import brain_core
    return Path(brain_core.__file__).resolve().parent / "db" / "migrations" / f"{MIGRATION_VERSION}.sql"


def ensure_wiki_tables(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0025 when the database does not have it yet (the §49.4 pattern: a read-only probe
    first; 0025 only creates tables)."""
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(_SCHEMA_PROBE)
            row = cur.fetchone()
        conn.rollback()
        if row and row[0]:
            return "present"
        sql = migration_path().read_text(encoding="utf-8")
        from brain_core.db import migrate as _mig
        with conn.cursor() as cur:
            cur.execute(sql)
            cur.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
            has = cur.fetchone()
            if has and has[0]:
                cur.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s) "
                            "ON CONFLICT (version) DO NOTHING", (MIGRATION_VERSION, _mig.compute_checksum(sql)))
        conn.commit()
        log(f"wiki: schema {MIGRATION_VERSION} applied")
        return "applied"
    except Exception:
        try:
            conn.rollback()
        except Exception:                                   # noqa: BLE001
            pass
        raise
    finally:
        try:
            conn.close()
        except Exception:                                   # noqa: BLE001
            pass
