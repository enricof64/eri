#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Unit tests for the migration runner. No live database required.

Everything that touches Postgres goes through a small fake connection
(``FakeConn``) that records the SQL it was given, so ordering, transaction
boundaries, checksum drift and dry-run behaviour can be asserted offline.

Run with:  python -m pytest test_migrate.py
       or: python test_migrate.py
"""

from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402


# ---------------------------------------------------------------------------
# Doppio della connessione psycopg2
# ---------------------------------------------------------------------------


class FakeCursor:
    """Minimal psycopg2 cursor stand-in driven by the parent FakeConn."""

    def __init__(self, conn: "FakeConn") -> None:
        self._conn = conn
        self._result: list[tuple] = []

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def execute(self, sql: str, params=None) -> None:
        self._conn.executed.append((sql, params))
        if self._conn.fail_on and self._conn.fail_on in sql:
            raise RuntimeError("boom: SQL deliberatamente rotto")

        stripped = sql.strip()
        if stripped.startswith("SELECT to_regclass"):
            self._result = [(self._conn.has_table,)]
        elif stripped.startswith("SELECT version, checksum"):
            self._result = sorted(self._conn.applied.items())
        elif "INSERT INTO schema_migrations" in sql:
            # Registrata solo in memoria: diventa definitiva al commit.
            self._conn.staged.append((params[0], params[1]))
            self._result = []
        elif "CREATE TABLE IF NOT EXISTS schema_migrations" in sql:
            self._conn.has_table = True
            self._result = []
        else:
            self._result = []

    def fetchone(self):
        return self._result[0] if self._result else None

    def fetchall(self):
        return list(self._result)


class FakeConn:
    """Records SQL, simulates commit/rollback of the pending INSERTs."""

    def __init__(self, applied: dict[str, str] | None = None, has_table: bool = True,
                 fail_on: str | None = None) -> None:
        self.applied: dict[str, str] = dict(applied or {})
        self.has_table = has_table
        self.fail_on = fail_on
        self.executed: list[tuple[str, object]] = []
        self.staged: list[tuple[str, str]] = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        self.commits += 1
        for version, checksum in self.staged:
            self.applied[version] = checksum
        self.staged.clear()

    def rollback(self) -> None:
        self.rollbacks += 1
        self.staged.clear()

    def close(self) -> None:
        self.closed = True


def write_migrations(directory: Path, files: dict[str, str]) -> None:
    """Helper: materialise a set of migration files on disk."""
    for name, body in files.items():
        (directory / name).write_text(body, encoding="utf-8")


# ---------------------------------------------------------------------------
# Discovery e ordinamento
# ---------------------------------------------------------------------------


class TestDiscovery(unittest.TestCase):
    def test_orders_by_numeric_prefix_not_lexicographically(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {
                "0010_dieci.sql": "SELECT 10;",
                "0002_due.sql": "SELECT 2;",
                "0001_baseline.sql": "SELECT 1;",
            })
            versions = [m.version for m in migrate.discover_migrations(d)]
            self.assertEqual(versions, ["0001_baseline", "0002_due", "0010_dieci"])

    def test_ignores_template_and_non_sql_files(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {
                "0001_baseline.sql": "SELECT 1;",
                "0002_example.sql.template": "SELECT 'non eseguire';",
                "README.md": "# nope",
                "0003_x.sql.bak": "SELECT 3;",
            })
            versions = [m.version for m in migrate.discover_migrations(d)]
            self.assertEqual(versions, ["0001_baseline"])

    def test_rejects_bad_filename(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {"aggiunge_colonna.sql": "SELECT 1;"})
            with self.assertRaises(migrate.MigrationError):
                migrate.discover_migrations(d)

    def test_rejects_duplicate_number(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {
                "0001_uno.sql": "SELECT 1;",
                "0001_altro_uno.sql": "SELECT 2;",
            })
            with self.assertRaises(migrate.MigrationError):
                migrate.discover_migrations(d)

    def test_missing_directory_is_an_error(self):
        with self.assertRaises(migrate.MigrationError):
            migrate.discover_migrations(Path("/non/esiste/davvero"))


class TestChecksum(unittest.TestCase):
    def test_stable_and_content_sensitive(self):
        a = migrate.compute_checksum("SELECT 1;")
        self.assertEqual(a, migrate.compute_checksum("SELECT 1;"))
        self.assertNotEqual(a, migrate.compute_checksum("SELECT 2;"))

    def test_line_endings_are_normalised(self):
        self.assertEqual(
            migrate.compute_checksum("SELECT 1;\nSELECT 2;\n"),
            migrate.compute_checksum("SELECT 1;\r\nSELECT 2;\r\n"),
        )


# ---------------------------------------------------------------------------
# Pianificazione
# ---------------------------------------------------------------------------


class TestPlan(unittest.TestCase):
    def _three(self, directory: Path):
        write_migrations(directory, {
            "0001_a.sql": "SELECT 1;",
            "0002_b.sql": "SELECT 2;",
            "0003_c.sql": "SELECT 3;",
        })
        return migrate.discover_migrations(directory)

    def test_all_pending_on_empty_database(self):
        with TemporaryDirectory() as tmp:
            migrations = self._three(Path(tmp))
            plan = migrate.build_plan(migrations, {})
            self.assertEqual([m.version for m in plan.pending],
                             ["0001_a", "0002_b", "0003_c"])
            self.assertEqual(plan.already_applied, ())
            self.assertEqual(plan.drifted, ())

    def test_only_the_new_one_is_pending(self):
        with TemporaryDirectory() as tmp:
            migrations = self._three(Path(tmp))
            applied = {m.version: m.checksum for m in migrations[:2]}
            plan = migrate.build_plan(migrations, applied)
            self.assertEqual([m.version for m in plan.pending], ["0003_c"])
            self.assertEqual(len(plan.already_applied), 2)

    def test_idempotent_second_run_has_nothing_pending(self):
        with TemporaryDirectory() as tmp:
            migrations = self._three(Path(tmp))
            applied = {m.version: m.checksum for m in migrations}
            plan = migrate.build_plan(migrations, applied)
            self.assertEqual(plan.pending, ())
            self.assertEqual(len(plan.already_applied), 3)

    def test_detects_checksum_drift(self):
        with TemporaryDirectory() as tmp:
            migrations = self._three(Path(tmp))
            applied = {m.version: m.checksum for m in migrations}
            applied["0002_b"] = "0" * 64  # qualcuno ha modificato il file
            plan = migrate.build_plan(migrations, applied)
            self.assertEqual(plan.pending, ())
            self.assertEqual([m.version for m, _ in plan.drifted], ["0002_b"])
            self.assertIn("CHECKSUM DIVERSO", migrate.format_plan(plan))

    def test_detects_migration_recorded_but_deleted_from_disk(self):
        with TemporaryDirectory() as tmp:
            migrations = self._three(Path(tmp))
            applied = {m.version: m.checksum for m in migrations}
            applied["0004_sparita"] = "f" * 64
            plan = migrate.build_plan(migrations, applied)
            self.assertEqual(plan.missing, ("0004_sparita",))


class TestAcceptedChecksums(unittest.TestCase):
    """Comment-only edits to released migrations must not look like drift."""

    REAL_DIR = Path(__file__).resolve().parent / "migrations"

    def _real(self):
        return migrate.discover_migrations(self.REAL_DIR)

    def test_database_with_historical_checksums_has_no_drift(self):
        migrations = self._real()
        applied = {m.version: m.checksum for m in migrations}
        for version, olds in migrate.ACCEPTED_CHECKSUMS.items():
            for old in olds:
                applied[version] = old
                plan = migrate.build_plan(migrations, applied)
                self.assertEqual(plan.drifted, (), version)

    def test_production_checksums_before_the_comment_rewrite_are_accepted(self):
        migrations = {m.version: m for m in self._real()}
        before = {
            "0001_baseline": "07abe79da8d9017f4295862dd5d83d72846ac82f97b2395149fd239a74d2d3c5",
            "0003_scope_grants": "20e6f7b970cd813e0a56612a50ea07872651e30e39b8611c284e537aad579650",
        }
        for version, old in before.items():
            self.assertTrue(migrate.checksum_matches(migrations[version], old), version)

    def test_unknown_checksum_still_drifts(self):
        migrations = self._real()
        applied = {m.version: m.checksum for m in migrations}
        applied["0001_baseline"] = "e" * 64
        plan = migrate.build_plan(migrations, applied)
        self.assertEqual([m.version for m, _ in plan.drifted], ["0001_baseline"])

    def test_accepted_checksum_does_not_leak_to_other_versions(self):
        migrations = self._real()
        applied = {m.version: m.checksum for m in migrations}
        old = next(iter(migrate.ACCEPTED_CHECKSUMS["0001_baseline"]))
        applied["0003_scope_grants"] = old
        plan = migrate.build_plan(migrations, applied)
        self.assertEqual([m.version for m, _ in plan.drifted], ["0003_scope_grants"])

    # SHA-256 of the SQL with every ``--`` comment line removed. If one of
    # these changes, the SQL changed: drop the accepted checksums and write a
    # new migration instead.
    SQL_ONLY = {
        "0001_baseline": "f65f76365189a4ff877c15644c0ec7d5a2590d119d8fa245a405cacc073a0988",
        "0003_scope_grants": "cb9869b6847a491bea3f8490f8176f9d31d5fdca97656ebe5195609c1c338a49",
    }

    def test_released_files_keep_the_same_sql(self):
        """The accepted set is only honest if the SQL itself is unchanged."""
        import hashlib
        self.assertEqual(set(self.SQL_ONLY), set(migrate.ACCEPTED_CHECKSUMS))
        for version, expected in self.SQL_ONLY.items():
            text = (self.REAL_DIR / f"{version}.sql").read_text(encoding="utf-8")
            sql = "".join(l for l in text.splitlines(keepends=True)
                          if not l.lstrip().startswith("--"))
            self.assertEqual(hashlib.sha256(sql.encode()).hexdigest(), expected, version)


# ---------------------------------------------------------------------------
# Applicazione contro la connessione finta
# ---------------------------------------------------------------------------


class TestApply(unittest.TestCase):
    def test_applies_in_order_and_records_each(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {
                "0001_a.sql": "SELECT 1;",
                "0002_b.sql": "SELECT 2;",
            })
            migrations = migrate.discover_migrations(d)
            conn = FakeConn(applied={})
            plan = migrate.build_plan(migrations, migrate.read_applied(conn))
            count = migrate.run_migrations(conn, migrations, plan, log=lambda *_: None)

            self.assertEqual(count, 2)
            bodies = [sql for sql, _ in conn.executed if sql in ("SELECT 1;", "SELECT 2;")]
            self.assertEqual(bodies, ["SELECT 1;", "SELECT 2;"])
            self.assertEqual(sorted(conn.applied), ["0001_a", "0002_b"])
            # Una commit per migrazione: ognuna e' la propria transazione.
            self.assertEqual(conn.commits, 2)
            self.assertEqual(conn.rollbacks, 0)

    def test_records_the_checksum_of_the_file(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {"0001_a.sql": "SELECT 1;"})
            migrations = migrate.discover_migrations(d)
            conn = FakeConn(applied={})
            migrate.apply_migration(conn, migrations[0])
            self.assertEqual(conn.applied["0001_a"], migrate.compute_checksum("SELECT 1;"))

    def test_failure_rolls_back_and_records_nothing(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {"0001_rotta.sql": "SELECT esplodi;"})
            migrations = migrate.discover_migrations(d)
            conn = FakeConn(applied={}, fail_on="esplodi")
            with self.assertRaises(RuntimeError):
                migrate.apply_migration(conn, migrations[0])
            self.assertEqual(conn.applied, {})
            self.assertEqual(conn.rollbacks, 1)
            self.assertEqual(conn.commits, 0)

    def test_second_run_applies_nothing(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {"0001_a.sql": "SELECT 1;", "0002_b.sql": "SELECT 2;"})
            migrations = migrate.discover_migrations(d)
            conn = FakeConn(applied={})
            plan = migrate.build_plan(migrations, migrate.read_applied(conn))
            migrate.run_migrations(conn, migrations, plan, log=lambda *_: None)

            plan2 = migrate.build_plan(migrations, migrate.read_applied(conn))
            count = migrate.run_migrations(conn, migrations, plan2, log=lambda *_: None)
            self.assertEqual(count, 0)

    def test_read_applied_tolerates_missing_table(self):
        conn = FakeConn(applied={}, has_table=False)
        self.assertEqual(migrate.read_applied(conn), {})
        # Nessuna SELECT sulla tabella inesistente.
        self.assertFalse(
            any("FROM schema_migrations" in sql for sql, _ in conn.executed)
        )


# ---------------------------------------------------------------------------
# CLI e dry-run
# ---------------------------------------------------------------------------


class _FakePsycopg2:
    """Stands in for the psycopg2 module imported inside main()."""

    def __init__(self, conn: FakeConn) -> None:
        self._conn = conn

    def connect(self, dsn):  # noqa: D401
        self._conn.dsn = dsn
        return self._conn


class TestCli(unittest.TestCase):
    def setUp(self):
        self._saved = sys.modules.get("psycopg2")

    def tearDown(self):
        if self._saved is None:
            sys.modules.pop("psycopg2", None)
        else:
            sys.modules["psycopg2"] = self._saved

    def _run(self, conn: FakeConn, directory: Path, extra: list[str]) -> tuple[int, str, str]:
        sys.modules["psycopg2"] = _FakePsycopg2(conn)
        out, err = io.StringIO(), io.StringIO()
        argv = ["--database-url", "postgresql://fake/db",
                "--migrations-dir", str(directory)] + extra
        with redirect_stdout(out), redirect_stderr(err):
            code = migrate.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_dry_run_writes_nothing(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {"0001_a.sql": "SELECT 1;", "0002_b.sql": "SELECT 2;"})
            conn = FakeConn(applied={}, has_table=False)
            code, out, _ = self._run(conn, d, ["--dry-run"])

            self.assertEqual(code, 0)
            self.assertIn("applicherei 2", out)
            self.assertIn("0001_a", out)
            # Nessuna scrittura: niente CREATE, niente INSERT, niente lock.
            joined = " ".join(sql for sql, _ in conn.executed)
            self.assertNotIn("CREATE TABLE", joined)
            self.assertNotIn("INSERT INTO", joined)
            self.assertNotIn("pg_advisory_lock", joined)
            self.assertEqual(conn.applied, {})

    def test_dry_run_on_aligned_database(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {"0001_a.sql": "SELECT 1;"})
            migrations = migrate.discover_migrations(d)
            conn = FakeConn(applied={m.version: m.checksum for m in migrations})
            code, out, _ = self._run(conn, d, ["--dry-run"])
            self.assertEqual(code, 0)
            self.assertIn("niente da applicare", out)

    def test_dry_run_reports_drift_and_exits_one(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {"0001_a.sql": "SELECT 1;"})
            conn = FakeConn(applied={"0001_a": "0" * 64})
            code, out, _ = self._run(conn, d, ["--dry-run"])
            self.assertEqual(code, 1)
            self.assertIn("CHECKSUM DIVERSO", out)

    def test_real_run_takes_and_releases_the_advisory_lock(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {"0001_a.sql": "SELECT 1;"})
            conn = FakeConn(applied={}, has_table=False)
            code, out, _ = self._run(conn, d, [])

            self.assertEqual(code, 0)
            joined = " ".join(sql for sql, _ in conn.executed)
            self.assertIn("pg_advisory_lock", joined)
            self.assertIn("pg_advisory_unlock", joined)
            self.assertIn("CREATE TABLE IF NOT EXISTS schema_migrations", joined)
            self.assertEqual(sorted(conn.applied), ["0001_a"])

    def test_real_run_aborts_on_drift(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {"0001_a.sql": "SELECT 1;", "0002_b.sql": "SELECT 2;"})
            conn = FakeConn(applied={"0001_a": "0" * 64})
            code, _, err = self._run(conn, d, [])
            self.assertEqual(code, 1)
            self.assertIn("modificata", err)
            # La 0002 non deve essere stata applicata.
            self.assertNotIn("0002_b", conn.applied)
            # Il lock viene comunque rilasciato.
            joined = " ".join(sql for sql, _ in conn.executed)
            self.assertIn("pg_advisory_unlock", joined)

    def test_drift_can_be_forced(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {"0001_a.sql": "SELECT 1;", "0002_b.sql": "SELECT 2;"})
            conn = FakeConn(applied={"0001_a": "0" * 64})
            code, _, _ = self._run(conn, d, ["--allow-checksum-drift"])
            self.assertEqual(code, 0)
            self.assertIn("0002_b", conn.applied)

    def test_failing_migration_exits_one_and_releases_lock(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_migrations(d, {"0001_rotta.sql": "SELECT esplodi;"})
            conn = FakeConn(applied={}, has_table=False, fail_on="esplodi")
            code, _, err = self._run(conn, d, [])
            self.assertEqual(code, 1)
            self.assertIn("rollback", err)
            joined = " ".join(sql for sql, _ in conn.executed)
            self.assertIn("pg_advisory_unlock", joined)


# ---------------------------------------------------------------------------
# Le migrazioni vere del repo
# ---------------------------------------------------------------------------


class TestRealMigrations(unittest.TestCase):
    """Sanity checks on the files actually shipped in migrations/."""

    def setUp(self):
        self.dir = Path(__file__).resolve().parent / "migrations"

    def test_baseline_is_discovered_and_template_is_not(self):
        versions = [m.version for m in migrate.discover_migrations(self.dir)]
        self.assertIn("0001_baseline", versions)
        self.assertNotIn("0002_example", versions)
        self.assertNotIn("0002_example.sql", versions)

    def test_baseline_is_written_idempotently(self):
        sql = (self.dir / "0001_baseline.sql").read_text(encoding="utf-8")
        code = "\n".join(
            line for line in sql.splitlines() if not line.lstrip().startswith("--")
        )
        for stmt, marker in (
            ("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"),
            ("CREATE EXTENSION", "CREATE EXTENSION IF NOT EXISTS"),
        ):
            self.assertEqual(
                code.count(stmt), code.count(marker),
                f"ogni {stmt} deve essere {marker}",
            )
        # Anche gli indici, unici compresi.
        self.assertEqual(
            code.count("CREATE INDEX"), code.count("CREATE INDEX IF NOT EXISTS")
        )
        self.assertEqual(
            code.count("CREATE UNIQUE INDEX"),
            code.count("CREATE UNIQUE INDEX IF NOT EXISTS"),
        )
        # Nessun ADD COLUMN senza IF NOT EXISTS.
        self.assertEqual(
            code.count("ADD COLUMN"), code.count("ADD COLUMN IF NOT EXISTS")
        )

    def test_baseline_has_no_destructive_statements(self):
        sql = (self.dir / "0001_baseline.sql").read_text(encoding="utf-8").upper()
        code = "\n".join(
            line for line in sql.splitlines() if not line.lstrip().startswith("--")
        )
        for forbidden in ("DROP TABLE", "DROP COLUMN", "DELETE FROM", "TRUNCATE"):
            self.assertNotIn(forbidden, code)

    def test_baseline_covers_the_18_production_tables(self):
        sql = (self.dir / "0001_baseline.sql").read_text(encoding="utf-8")
        expected = [
            "brain_service_config", "brain_user_groups", "brain_user_services",
            "brain_users", "distill_candidates", "doc_graph_cache", "graph_alias",
            "graph_node_seen", "ingest_jobs", "ingest_source_status",
            "ingest_tombstones", "jarvis_rag", "mcp_tokens", "mem0_memories",
            "mem0migrations", "mem_graph_cache", "projects",
            "siyuan_notebook_owners",
        ]
        for table in expected:
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table} (", sql)


if __name__ == "__main__":
    unittest.main(verbosity=2)


def test_migration_numbers_have_no_undocumented_gap():
    """0028 is the one documented hole (see README, 'Numbering gap'); the same set in rollback/."""
    base = Path(__file__).resolve().parent
    for sub in ("migrations", "rollback"):
        nums = sorted(int(p.name[:4]) for p in (base / sub).iterdir()
                      if p.name[:4].isdigit() and p.name[4:5] == "_")
        missing = [n for n in range(nums[0], nums[-1] + 1) if n not in nums]
        assert missing == [28], f"{sub}: unexpected hole(s) {missing}"
