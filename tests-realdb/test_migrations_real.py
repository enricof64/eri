# SPDX-License-Identifier: MPL-2.0
"""The migrations on a real Postgres, from an EMPTY database, the way a first install
meets them. (migrations.yml additionally walks every rollback; this is the fast "does a
new install come up and stay coherent" check, and it runs next to the other SQL tests.)"""
from __future__ import annotations

import psycopg2
import pytest

import migrate
from conftest import MIGRATIONS_DIR, migrate_up


def _scalar(dsn, sql, args=()):
    c = psycopg2.connect(dsn)
    try:
        cur = c.cursor()
        cur.execute(sql, args)
        return cur.fetchone()[0]
    finally:
        c.close()


def test_every_migration_applies_from_scratch_and_is_recorded(empty_db):
    migrate_up(empty_db)
    on_disk = [m.version for m in migrate.discover_migrations(MIGRATIONS_DIR)]
    assert len(on_disk) >= 20
    c = psycopg2.connect(empty_db)
    try:
        applied = migrate.read_applied(c)
    finally:
        c.close()
    assert sorted(applied) == sorted(on_disk)
    c = psycopg2.connect(empty_db)
    try:
        report = migrate.pending_report(c)
    finally:
        c.close()
    assert report == {"pending": 0, "pending_versions": [], "drifted": 0, "missing": 0,
                      "applied": len(on_disk)}


@pytest.mark.parametrize("table", ["brain_users", "brain_user_groups", "brain_scope_grants", "mcp_tokens",
                                   "ingest_jobs", "ingest_tombstones", "brain_spaces", "brain_projects"])
def test_core_tables_exist(migrated_db, table):
    assert _scalar(migrated_db, "SELECT to_regclass(%s) IS NOT NULL", (f"public.{table}",))


def test_second_run_is_a_no_op(migrated_db):
    before = _scalar(migrated_db, "SELECT count(*) FROM schema_migrations")
    migrate_up(migrated_db)
    assert _scalar(migrated_db, "SELECT count(*) FROM schema_migrations") == before


def test_edited_migration_is_refused_not_ignored(migrated_db, capsys):
    """A released migration whose recorded checksum no longer matches the file is drift: exit 1."""
    c = psycopg2.connect(migrated_db)
    try:
        with c, c.cursor() as cur:
            cur.execute("UPDATE schema_migrations SET checksum = repeat('0', 64) "
                        "WHERE version = '0003_scope_grants'")
    finally:
        c.close()
    assert migrate.main(["--database-url", migrated_db]) == 1
    assert migrate.main(["--database-url", migrated_db, "--dry-run"]) == 1


def test_failed_migration_leaves_no_half_state(empty_db, tmp_path):
    """The SQL and its bookkeeping row commit together: a migration that fails midway
    changes nothing and records nothing."""
    d = tmp_path / "migrations"
    d.mkdir()
    (d / "0001_ok.sql").write_text("CREATE TABLE t_ok (id int);")
    (d / "0002_bad.sql").write_text("CREATE TABLE t_half (id int); SELECT 1/0;")
    assert migrate.main(["--database-url", empty_db, "--migrations-dir", str(d)]) != 0
    assert _scalar(empty_db, "SELECT to_regclass('public.t_ok') IS NOT NULL")
    assert not _scalar(empty_db, "SELECT to_regclass('public.t_half') IS NOT NULL")
    assert _scalar(empty_db, "SELECT array_agg(version) FROM schema_migrations") == ["0001_ok"]
