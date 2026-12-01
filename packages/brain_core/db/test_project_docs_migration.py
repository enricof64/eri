#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0008_project_docs and its rollback (SPEC §61).
Executed for real by mem0-api/tests/pg_tickets_check.py through
scripts/db-migration-rehearsal.sh 0008_project_docs."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = HERE / "migrations" / "0008_project_docs.sql"
DOWN = HERE / "rollback" / "0008_project_docs.sql"
NEW_TABLES = ("brain_project_docs", "brain_ticket_attachments")


def _code(sql: str) -> str:
    return "\n".join(re.sub(r"\s--\s.*$", "", ln) for ln in sql.splitlines()
                     if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def setUp(self):
        self.code = _code(UP.read_text(encoding="utf-8"))
        self.down = _code(DOWN.read_text(encoding="utf-8"))

    def test_after_0007(self):
        versions = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(versions[versions.index("0008_project_docs") - 1], "0007_tickets")

    def test_new_tables_only_and_idempotent(self):
        upper = self.code.upper()
        for forbidden in ("DROP ", "DELETE FROM", "TRUNCATE", "UPDATE ", "ALTER ", "INSERT INTO"):
            self.assertNotIn(forbidden, upper, forbidden)
        self.assertEqual(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", self.code), list(NEW_TABLES))
        self.assertEqual(self.code.count("CREATE TABLE"), self.code.count("CREATE TABLE IF NOT EXISTS"))
        self.assertEqual(self.code.count("CREATE INDEX"), self.code.count("CREATE INDEX IF NOT EXISTS"))
        for table in re.findall(r"CREATE (?:UNIQUE )?INDEX IF NOT EXISTS \w+\s+ON (\w+)", self.code):
            self.assertIn(table, NEW_TABLES)

    def test_no_cascade_from_projects(self):
        self.assertIn("project_id  text NOT NULL REFERENCES brain_projects(id),", self.code)

    def test_rollback_exact(self):
        drops = re.findall(r"DROP TABLE IF EXISTS (\w+);", self.down)
        self.assertEqual(sorted(drops), sorted(NEW_TABLES))
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0008_project_docs'", self.down)


if __name__ == "__main__":
    unittest.main()
