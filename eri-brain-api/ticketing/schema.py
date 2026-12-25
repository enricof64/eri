# SPDX-License-Identifier: MPL-2.0
"""Schema mirror of the ticket migrations (`ensure_*`): idempotent table/column creation at start."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable


from .common import BOARD_VERSION, GOALS_VERSION, QUARANTINE_VERSION, TRASH_VERSION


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


_BOARD_PROBE = ("SELECT count(*) = 2 FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = 'brain_tickets' AND column_name IN ('rank', 'agent_prompt')")


def ensure_board_schema(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0022 when missing (SPEC §778.3, the §49.4 pattern): a read-only probe
    first, so a database that has it takes no ALTER at start. Needs 0007."""
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(_BOARD_PROBE)
            row = cur.fetchone()
            cur.execute("SELECT to_regclass('public.brain_tickets') IS NOT NULL")
            r2 = cur.fetchone()
        conn.rollback()
        if row and row[0]:
            return "present"
        if not (r2 and r2[0]):
            log("tickets: schema 0022 waits for 0007 (brain_tickets missing)")
            return "waiting"
        import brain_core
        sql = (Path(brain_core.__file__).resolve().parent / "db" / "migrations"
               / f"{BOARD_VERSION}.sql").read_text(encoding="utf-8")
        from brain_core.db import migrate as _mig
        with conn.cursor() as cur:
            cur.execute(sql)
            cur.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
            has = cur.fetchone()
            if has and has[0]:
                cur.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s) "
                            "ON CONFLICT (version) DO NOTHING",
                            (BOARD_VERSION, _mig.compute_checksum(sql)))
        conn.commit()
        log(f"tickets: schema {BOARD_VERSION} applied")
        return "applied"
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()


_QUARANTINE_PROBE = ("SELECT count(*) = 3 FROM information_schema.columns WHERE table_schema = 'public' "
                     "AND ((table_name IN ('brain_tickets', 'brain_ticket_comments') AND column_name = 'quarantine') "
                     "OR (table_name = 'brain_tickets' AND column_name = 'sync_gate'))")


def ensure_quarantine_columns(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0043 when missing (the §49.4 pattern): a read-only probe first, so a database that
    has it takes no ALTER (no lock) at start. Needs 0007 (the ticket tables)."""
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(_QUARANTINE_PROBE)
            row = cur.fetchone()
            cur.execute("SELECT to_regclass('public.brain_ticket_comments') IS NOT NULL")
            r2 = cur.fetchone()
        conn.rollback()
        if row and row[0]:
            return "present"
        if not (r2 and r2[0]):
            log("tickets: schema 0043 waits for 0007")
            return "waiting"
        import brain_core
        sql = (Path(brain_core.__file__).resolve().parent / "db" / "migrations"
               / f"{QUARANTINE_VERSION}.sql").read_text(encoding="utf-8")
        from brain_core.db import migrate as _mig
        with conn.cursor() as cur:
            cur.execute(sql)
            cur.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
            has = cur.fetchone()
            if has and has[0]:
                cur.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s) "
                            "ON CONFLICT (version) DO NOTHING",
                            (QUARANTINE_VERSION, _mig.compute_checksum(sql)))
        conn.commit()
        log(f"tickets: schema {QUARANTINE_VERSION} applied")
        return "applied"
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()
