#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0029_project_faces and its rollback (design 2026-12-05).
Static only for now: the live rehearsal (scripts/db-migration-rehearsal.sh) arrives
with the mem0-api endpoints that use these tables."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = HERE / "migrations" / "0029_project_faces.sql"
DOWN = HERE / "rollback" / "0029_project_faces.sql"
NEW_TABLES = ("brain_project_faces", "brain_project_template_runs")


def _code(sql: str) -> str:
    return "\n".join(re.sub(r"\s--\s.*$", "", ln) for ln in sql.splitlines()
                     if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def setUp(self):
        self.code = _code(UP.read_text(encoding="utf-8"))
        self.down = _code(DOWN.read_text(encoding="utf-8"))

    def test_after_0027(self):
        versions = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertGreater(versions.index("0029_project_faces"), versions.index("0027_graph_prompt_version"))

    def test_new_tables_only_and_idempotent(self):
        upper = self.code.upper()
        for forbidden in ("DROP ", "DELETE FROM", "TRUNCATE", "UPDATE ", "ALTER ", "INSERT INTO"):
            self.assertNotIn(forbidden, upper, forbidden)
        self.assertEqual(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", self.code), list(NEW_TABLES))
        self.assertEqual(self.code.count("CREATE TABLE"), self.code.count("CREATE TABLE IF NOT EXISTS"))
        self.assertEqual(self.code.count("CREATE INDEX"), self.code.count("CREATE INDEX IF NOT EXISTS"))
        for table in re.findall(r"CREATE (?:UNIQUE )?INDEX IF NOT EXISTS \w+\s+ON (\w+)", self.code):
            self.assertIn(table, NEW_TABLES)

    def test_cascade_from_projects(self):
        # bookkeeping rows must never block deleting a project (FK violation = HTTP 500)
        self.assertEqual(self.code.count("REFERENCES brain_projects(id) ON DELETE CASCADE,"), 2)

    def test_rollback_exact(self):
        drops = re.findall(r"DROP TABLE IF EXISTS (\w+);", self.down)
        self.assertEqual(sorted(drops), sorted(NEW_TABLES))
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0029_project_faces'", self.down)


if __name__ == "__main__":
    unittest.main()
