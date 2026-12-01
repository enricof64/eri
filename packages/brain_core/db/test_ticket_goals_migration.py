#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0013_ticket_goals (SPEC §106.1): new table, one nullable
column on brain_tickets, idempotent, rollback exact. Executed for real by
mem0-api/tests/pg_spaces_check.py (scripts/db-migration-rehearsal.sh)."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0013_ticket_goals.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0013_ticket_goals.sql").read_text(encoding="utf-8")
TABLE = "brain_project_goals"
COLUMN = ("brain_tickets", "goal_id")


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_after_0012(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0013_ticket_goals") - 1], "0012_project_color")

    def test_new_table_and_nullable_column(self):
        code = _code(UP)
        # Check CREATE TABLE IF NOT EXISTS for brain_project_goals
        self.assertIn("CREATE TABLE IF NOT EXISTS brain_project_goals", code)
        # Check the column on brain_tickets
        adds = re.findall(r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS (\w+) ([^;]+);", code)
        self.assertEqual(len(adds), 1)
        table, col, rest = adds[0]
        self.assertEqual((table, col), COLUMN)
        self.assertNotIn("NOT NULL", rest.upper())
        self.assertNotIn("DEFAULT", rest.upper())
        # No harmful statements
        self.assertEqual(code.count("ADD COLUMN"), code.count("ADD COLUMN IF NOT EXISTS"))
        for forbidden in ("DROP ", "DELETE FROM", "UPDATE ", "ALTER COLUMN", "INSERT "):
            self.assertNotIn(forbidden, code.upper())

    def test_rollback(self):
        down = _code(DOWN)
        # Check DROP INDEX
        self.assertIn("DROP INDEX IF EXISTS brain_tickets_goal_idx;", down)
        # Check DROP COLUMN
        drops = re.findall(r"ALTER TABLE (\w+) DROP COLUMN IF EXISTS (\w+);", down)
        self.assertEqual(len(drops), 1)
        self.assertEqual(drops[0], COLUMN)
        # Check DROP TABLE
        self.assertIn("DROP TABLE IF EXISTS brain_project_goals;", down)
        # Check schema_migrations deletion
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0013_ticket_goals'", down)


if __name__ == "__main__":
    unittest.main()
