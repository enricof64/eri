#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Static checks on migration 0034_pim_import and its rollback (docs/operate/pim-migration.md). No database.

The SQL is executed by `rust/bins/eri-pim/tests/import_pg.rs` (a real Postgres) and by scripts/migrations_roundtrip.py.

Run with:  python -m pytest test_pim_import_migration.py
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = HERE / "migrations" / "0034_pim_import.sql"
DOWN = HERE / "rollback" / "0034_pim_import.sql"
TABLES = ("import_run", "import_record", "import_undo", "import_review", "import_area")


def _code(sql: str) -> str:
    return "\n".join(re.sub(r"\s--\s.*$", "", l) for l in sql.splitlines() if not l.lstrip().startswith("--"))


class TestPimImportMigration(unittest.TestCase):
    def setUp(self):
        self.code = _code(UP.read_text(encoding="utf-8"))
        self.down = _code(DOWN.read_text(encoding="utf-8"))

    def test_discovered_after_the_schema(self):
        versions = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertIn("0034_pim_import", versions)
        self.assertLess(versions.index("0033_pim_schema"), versions.index("0034_pim_import"))

    def test_additive_idempotent_and_touches_nothing_existing(self):
        upper = self.code.upper()
        for forbidden in ("DROP ", "DELETE FROM", "TRUNCATE", "UPDATE ", "ALTER ", "RENAME", "INSERT INTO"):
            self.assertNotIn(forbidden, upper, forbidden)
        self.assertEqual(self.code.count("CREATE TABLE"), self.code.count("CREATE TABLE IF NOT EXISTS"))
        self.assertEqual(self.code.count("CREATE INDEX"), self.code.count("CREATE INDEX IF NOT EXISTS"))
        for t in TABLES:
            self.assertIn(f"pim.{t}", self.code)
        # only the new tables are created: 0033's tables are not referenced by DDL
        for m in re.finditer(r"CREATE TABLE IF NOT EXISTS pim\.(\w+)", self.code):
            self.assertIn(m.group(1), TABLES)

    def test_no_role_no_password_no_content_columns_except_the_undo_log(self):
        self.assertNotRegex(self.code.upper(), r"CREATE ROLE|PASSWORD|GRANT ")
        # the journal never stores a name or a text; only the undo log keeps previous bytes, to be able to undo
        for m in re.finditer(r"CREATE TABLE IF NOT EXISTS pim\.(\w+) \((.*?)\n\);", self.code, re.S):
            if m.group(1) != "import_undo":
                self.assertNotRegex(m.group(2), r"\bbytea\b|\braw\b", m.group(1))

    def test_rollback_drops_exactly_these_and_forgets_the_version(self):
        for t in TABLES:
            self.assertIn(f"DROP TABLE IF EXISTS pim.{t};", self.down)
        self.assertNotIn("DROP SCHEMA", self.down.upper())
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0034_pim_import'", self.down)


if __name__ == "__main__":
    unittest.main()
