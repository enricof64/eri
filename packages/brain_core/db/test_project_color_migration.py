#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0012_project_color: one nullable column, idempotent,
rollback exact. Executed for real by mem0-api/tests/pg_spaces_check.py
(scripts/db-migration-rehearsal.sh)."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0012_project_color.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0012_project_color.sql").read_text(encoding="utf-8")
COLUMN = ("brain_projects", "color")


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_after_0011(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0012_project_color") - 1], "0011_trash")

    def test_only_nullable_column(self):
        code = _code(UP)
        adds = re.findall(r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS (\w+) ([^;]+);", code)
        self.assertEqual(len(adds), 1)
        table, col, rest = adds[0]
        self.assertEqual((table, col), COLUMN)
        self.assertNotIn("NOT NULL", rest.upper())
        self.assertNotIn("DEFAULT", rest.upper())
        self.assertEqual(code.count("ADD COLUMN"), code.count("ADD COLUMN IF NOT EXISTS"))
        for forbidden in ("DROP ", "DELETE FROM", "UPDATE ", "CREATE TABLE", "CREATE INDEX",
                         "ALTER COLUMN", "INSERT "):
            self.assertNotIn(forbidden, code.upper())

    def test_rollback(self):
        down = _code(DOWN)
        drops = re.findall(r"ALTER TABLE (\w+) DROP COLUMN IF EXISTS (\w+);", down)
        self.assertEqual(len(drops), 1)
        self.assertEqual(drops[0], COLUMN)
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0012_project_color'", down)


if __name__ == "__main__":
    unittest.main()
