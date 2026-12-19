#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Versioned SQL migration runner for the Second Brain Postgres database.

Design notes
------------
* No Alembic, no SQLAlchemy: psycopg2 only, so the package stays importable
  from every service container without extra dependencies.
* Migrations are plain ``.sql`` files in ``migrations/`` named
  ``NNNN_description.sql``. The version is the filename without ``.sql``.
* Applied migrations are recorded in ``schema_migrations`` together with a
  SHA-256 checksum of the file, so an edit to an already-released migration is
  detected instead of silently ignored.
* ``ACCEPTED_CHECKSUMS`` lists earlier checksums of a migration that are
  still accepted as "the same migration". It exists for one case only: a
  comment-only edit to a released file (no SQL change). A database that
  recorded the old checksum must not report drift for it.
* Each migration runs inside a single transaction; the bookkeeping INSERT is
  part of that same transaction, so a failure leaves no half-recorded state.
* A Postgres advisory lock serialises concurrent runners: several containers
  boot at once and must not migrate in parallel.
* ``--dry-run`` performs no writes at all -- it does not even create
  ``schema_migrations`` and does not take the lock.

Usage
-----
    python migrate.py --dry-run
    python migrate.py
    python migrate.py --database-url postgresql://user:pw@host:5432/db

Connection settings come from ``--database-url``, then ``DATABASE_URL``, then
the ``POSTGRES_*`` environment variables used by the rest of the stack.

Exit codes: 0 success / nothing to do, 1 checksum drift or migration failure,
2 usage or connection error.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

# Il lock consultivo è identificato da un intero a 64 bit scelto a caso ma
# fisso: tutti i runner devono usare lo stesso numero perché si escludano a
# vicenda. Non collide con nessun altro lock del progetto.
ADVISORY_LOCK_KEY = 7264193058471002

MIGRATIONS_DIRNAME = "migrations"
VERSION_RE = re.compile(r"^(\d{4})_[A-Za-z0-9][A-Za-z0-9_.-]*$")

SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    text NOT NULL,
    applied_at timestamp with time zone NOT NULL DEFAULT now(),
    checksum   text NOT NULL,
    CONSTRAINT schema_migrations_pkey PRIMARY KEY (version)
)
"""


# Checksum storici ancora validi, per versione. Servono SOLO per modifiche ai
# commenti di una migrazione già rilasciata: l'SQL eseguito è identico, quindi
# un database che ha registrato il checksum vecchio non è in deriva. Qualunque
# altra modifica va fatta con una migrazione NUOVA, non aggiungendo qui righe.
ACCEPTED_CHECKSUMS: dict[str, frozenset[str]] = {
    "0001_baseline": frozenset({
        # prima versione rilasciata
        "185c1dff12ffd0ca0768969c4e24e87a2dbb798c8d430eec760e0b1720f4e5ef",
        # commenti rivisti, SQL invariato
        "07abe79da8d9017f4295862dd5d83d72846ac82f97b2395149fd239a74d2d3c5",
    }),
    "0003_scope_grants": frozenset({
        "20e6f7b970cd813e0a56612a50ea07872651e30e39b8611c284e537aad579650",
    }),
}


class MigrationError(RuntimeError):
    """Raised when the migration set or the database state is inconsistent."""


# ---------------------------------------------------------------------------
# Pure logic -- no database involved, so it is testable without Postgres.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Migration:
    """A single migration file on disk."""

    version: str
    path: Path
    sql: str
    checksum: str

    @property
    def number(self) -> int:
        """Numeric prefix, used for ordering."""
        return int(self.version[:4])


@dataclass(frozen=True)
class Plan:
    """What a run would do, computed before touching anything."""

    pending: tuple[Migration, ...]
    already_applied: tuple[Migration, ...]
    drifted: tuple[tuple[Migration, str], ...]  # (migration, recorded checksum)
    missing: tuple[str, ...]  # recorded in the DB but absent from disk


def compute_checksum(sql: str) -> str:
    """Return the SHA-256 of a migration body.

    Line endings are normalised so that a checkout with CRLF does not look like
    a tampered migration.
    """
    normalised = sql.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


def discover_migrations(directory: Path) -> list[Migration]:
    """Load every ``NNNN_*.sql`` file from *directory*, ordered by number.

    Files not ending in ``.sql`` are ignored, which is what keeps
    ``0002_example.sql.template`` out of the run. A duplicated numeric prefix
    is an error: the order would be ambiguous.
    """
    if not directory.is_dir():
        raise MigrationError(f"migrations directory not found: {directory}")

    migrations: list[Migration] = []
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix != ".sql":
            continue
        version = path.name[: -len(".sql")]
        if not VERSION_RE.match(version):
            raise MigrationError(
                f"bad migration filename {path.name!r}: expected NNNN_description.sql"
            )
        sql = path.read_text(encoding="utf-8")
        migrations.append(
            Migration(version=version, path=path, sql=sql, checksum=compute_checksum(sql))
        )

    seen: dict[int, str] = {}
    for migration in migrations:
        if migration.number in seen:
            raise MigrationError(
                f"duplicate migration number {migration.number:04d}: "
                f"{seen[migration.number]} and {migration.version}"
            )
        seen[migration.number] = migration.version

    migrations.sort(key=lambda m: m.number)
    return migrations


def checksum_matches(migration: Migration, recorded: str,
                     accepted: dict[str, frozenset[str]] | None = None) -> bool:
    """True when *recorded* is the file's checksum or an accepted earlier one."""
    if recorded == migration.checksum:
        return True
    table = ACCEPTED_CHECKSUMS if accepted is None else accepted
    return recorded in table.get(migration.version, frozenset())


def build_plan(
    migrations: Sequence[Migration], applied: dict[str, str],
    accepted: dict[str, frozenset[str]] | None = None,
) -> Plan:
    """Diff the files on disk against the ``schema_migrations`` rows.

    *applied* maps version -> recorded checksum. *accepted* overrides
    ``ACCEPTED_CHECKSUMS`` (tests only).
    """
    pending: list[Migration] = []
    already: list[Migration] = []
    drifted: list[tuple[Migration, str]] = []

    for migration in migrations:
        recorded = applied.get(migration.version)
        if recorded is None:
            pending.append(migration)
            continue
        already.append(migration)
        if not checksum_matches(migration, recorded, accepted):
            drifted.append((migration, recorded))

    on_disk = {m.version for m in migrations}
    missing = tuple(sorted(v for v in applied if v not in on_disk))

    return Plan(
        pending=tuple(pending),
        already_applied=tuple(already),
        drifted=tuple(drifted),
        missing=missing,
    )


def format_plan(plan: Plan) -> str:
    """Render a plan as the human-readable report printed by ``--dry-run``."""
    lines: list[str] = []

    lines.append(f"Migrazioni gia' applicate : {len(plan.already_applied)}")
    for migration in plan.already_applied:
        lines.append(f"  [ok]      {migration.version}")

    lines.append(f"Migrazioni da applicare   : {len(plan.pending)}")
    for migration in plan.pending:
        lines.append(f"  [pending] {migration.version}  ({migration.checksum[:12]})")

    if plan.drifted:
        lines.append("")
        lines.append("!! CHECKSUM DIVERSO: queste migrazioni sono state modificate")
        lines.append("!! dopo essere state applicate. Non vanno mai toccate.")
        for migration, recorded in plan.drifted:
            lines.append(
                f"  [drift]   {migration.version}: "
                f"nel DB {recorded[:12]}, su disco {migration.checksum[:12]}"
            )

    if plan.missing:
        lines.append("")
        lines.append("!! Registrate nel DB ma assenti su disco:")
        for version in plan.missing:
            lines.append(f"  [missing] {version}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Database access
# ---------------------------------------------------------------------------


def resolve_dsn(explicit: str | None = None) -> str:
    """Build a libpq connection string from CLI arg, DATABASE_URL or POSTGRES_*."""
    if explicit:
        return explicit
    env_url = os.getenv("DATABASE_URL")
    if env_url:
        return env_url

    host = os.getenv("POSTGRES_HOST")
    if not host:
        raise MigrationError(
            "no connection settings: pass --database-url, or set DATABASE_URL, "
            "or set POSTGRES_HOST/POSTGRES_USER/POSTGRES_PASSWORD/POSTGRES_DB"
        )
    parts = {
        "host": host,
        "port": os.getenv("POSTGRES_PORT", "5432"),
        "user": os.getenv("POSTGRES_USER", ""),
        "password": os.getenv("POSTGRES_PASSWORD", ""),
        "dbname": os.getenv("POSTGRES_DB", ""),
    }
    return " ".join(f"{k}={v}" for k, v in parts.items() if v)


def schema_migrations_exists(conn) -> bool:
    """True when the bookkeeping table is already present (read-only check)."""
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
        return bool(cur.fetchone()[0])


def read_applied(conn) -> dict[str, str]:
    """Return version -> checksum for everything already applied.

    Read-only, and tolerant of the table not existing yet, so ``--dry-run``
    works against a virgin database.
    """
    if not schema_migrations_exists(conn):
        return {}
    with conn.cursor() as cur:
        cur.execute("SELECT version, checksum FROM schema_migrations")
        return {row[0]: row[1] for row in cur.fetchall()}


def pending_report(conn, directory: Path | None = None) -> dict:
    """Read-only "are the migrations applied?" for a service's health check (audit R10).

    Never writes and never takes the lock. Returns counts and version names only:
    ``{"pending": n, "pending_versions": [...], "drifted": n, "missing": n, "applied": n}``.
    ``directory`` defaults to the migrations shipped next to this file; when that directory is
    absent (an image that does not carry them) it raises MigrationError, so a caller can say
    "unknown" instead of a false "0 pending".
    """
    directory = directory or Path(__file__).resolve().parent / MIGRATIONS_DIRNAME
    plan = build_plan(discover_migrations(directory), read_applied(conn))
    return {"pending": len(plan.pending), "pending_versions": [m.version for m in plan.pending],
            "drifted": len(plan.drifted), "missing": len(plan.missing),
            "applied": len(plan.already_applied)}


def ensure_schema_migrations(conn) -> None:
    """Create the bookkeeping table. Committed on its own before any migration."""
    with conn.cursor() as cur:
        cur.execute(SCHEMA_MIGRATIONS_DDL)
    conn.commit()


def apply_migration(conn, migration: Migration) -> None:
    """Run one migration and record it, atomically.

    psycopg2 opens an implicit transaction on the first statement, so the SQL
    body and the bookkeeping INSERT commit or roll back together.
    """
    try:
        with conn.cursor() as cur:
            cur.execute(migration.sql)
            cur.execute(
                "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                (migration.version, migration.checksum),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def run_migrations(conn, migrations: Iterable[Migration], plan: Plan, log=print) -> int:
    """Apply every pending migration in order. Returns how many were applied."""
    applied = 0
    for migration in plan.pending:
        log(f"-> applico {migration.version} ...")
        apply_migration(conn, migration)
        applied += 1
        log(f"   {migration.version} applicata")
    return applied


class DriftError(MigrationError):
    """An already-applied migration was edited on disk (checksum differs)."""


def upgrade(conn, migrations: Sequence[Migration], *, allow_drift: bool = False, log=print) -> int:
    """Bring ANY database up to date: empty, partially migrated or created by the old ``ensure_*``.

    Idempotent and safe to call on every upgrade or start. Takes the advisory lock, creates
    ``schema_migrations`` if missing, applies only the migrations not recorded (in order, one
    transaction each, bookkeeping included), releases the lock. A database whose tables were
    created before the runner existed has no rows: every file is applied once, which is safe
    because each migration is written to be re-runnable (``IF NOT EXISTS``; the CI round trip
    applies each one twice). Raises ``DriftError`` for an edited released migration unless
    *allow_drift*; any other failure rolls back that one migration and propagates, leaving the
    earlier ones recorded. Returns how many were applied.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_lock(%s)", (ADVISORY_LOCK_KEY,))
    conn.commit()
    try:
        ensure_schema_migrations(conn)
        plan = build_plan(migrations, read_applied(conn))
        log(format_plan(plan))
        log("")
        if plan.drifted and not allow_drift:
            raise DriftError("; ".join(m.version for m, _ in plan.drifted))
        if not plan.pending:
            log("database allineato, niente da applicare.")
            return 0
        count = run_migrations(conn, migrations, plan, log=log)
        log("")
        log(f"fatto: {count} migrazione/i applicata/e.")
        return count
    finally:
        try:
            conn.rollback()  # a failed statement leaves the session aborted: unlock needs a clean one
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_KEY,))
            conn.commit()
        except Exception:  # the lock dies with the session anyway; never mask the real error
            pass


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Applica le migrazioni SQL versionate di ERI."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="elenca cosa verrebbe applicato senza scrivere niente",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="DSN libpq; in mancanza usa DATABASE_URL o le POSTGRES_*",
    )
    parser.add_argument(
        "--migrations-dir",
        default=None,
        help=f"cartella delle migrazioni (default: ./{MIGRATIONS_DIRNAME} accanto a questo file)",
    )
    parser.add_argument(
        "--allow-checksum-drift",
        action="store_true",
        help="prosegue anche se una migrazione gia' applicata e' stata modificata",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point. Returns the process exit code."""
    args = _parse_args(argv)

    directory = (
        Path(args.migrations_dir)
        if args.migrations_dir
        else Path(__file__).resolve().parent / MIGRATIONS_DIRNAME
    )

    try:
        migrations = discover_migrations(directory)
    except MigrationError as exc:
        print(f"errore: {exc}", file=sys.stderr)
        return 2

    if not migrations:
        print(f"nessuna migrazione trovata in {directory}")
        return 0

    try:
        dsn = resolve_dsn(args.database_url)
    except MigrationError as exc:
        print(f"errore: {exc}", file=sys.stderr)
        return 2

    import psycopg2  # importato qui: i test unitari non devono averne bisogno

    try:
        conn = psycopg2.connect(dsn)
    except Exception as exc:  # pragma: no cover - dipende dall'ambiente
        print(f"errore: connessione fallita: {exc}", file=sys.stderr)
        return 2

    try:
        print(f"migrazioni  : {directory}")
        print(f"file trovati: {len(migrations)}")
        print()

        if args.dry_run:
            # Sola lettura: nessun advisory lock, nessuna CREATE TABLE.
            plan = build_plan(migrations, read_applied(conn))
            print(format_plan(plan))
            print()
            if plan.drifted and not args.allow_checksum_drift:
                print("DRY RUN: checksum non coerenti (vedi sopra).")
                return 1
            if plan.pending:
                print(f"DRY RUN: applicherei {len(plan.pending)} migrazione/i. Niente e' stato scritto.")
            else:
                print("DRY RUN: database allineato, niente da applicare.")
            return 0

        # Da qui in poi si scrive: upgrade() prende il lock consultivo PRIMA di leggere
        # lo stato, altrimenti due container potrebbero pianificare la stessa
        # migrazione e applicarla due volte.
        try:
            upgrade(conn, migrations, allow_drift=args.allow_checksum_drift)
        except DriftError:
            print(
                "interrotto: una migrazione gia' applicata e' stata modificata.\n"
                "Correggi con una migrazione NUOVA, oppure rilancia con "
                "--allow-checksum-drift se sai cosa stai facendo.",
                file=sys.stderr,
            )
            return 1
        except Exception as exc:
            print(f"errore: migrazione fallita, rollback eseguito: {exc}", file=sys.stderr)
            return 1
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
