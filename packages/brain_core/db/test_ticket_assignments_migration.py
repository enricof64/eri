#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0019_ticket_assignments: additive only, idempotent, exact rollback, dry-run plan."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0019_ticket_assignments.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0019_ticket_assignments.sql").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_follows_0018_and_is_additive(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0019_ticket_assignments") - 1], "0018_phone_sms")
        code = _code(UP)
        self.assertEqual(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", code), ["brain_ticket_assignments"])
        self.assertEqual(code.count("CREATE INDEX"), code.count("CREATE INDEX IF NOT EXISTS"))
        for forbidden in ("DROP ", "DELETE FROM", "UPDATE ", "INSERT ", "BEGIN", "COMMIT", "ALTER "):
            self.assertNotIn(forbidden, code.upper())

    def test_shape(self):
        for frag in ("REFERENCES brain_tickets(id) ON DELETE CASCADE", "CHECK (origin IN ('person','routine','outside'))",
                     "CHECK (mode IN ('work','consult','notify'))", "'blocked'", "restarts BETWEEN 0 AND 1"):
            self.assertIn(frag, UP)

    def test_rollback(self):
        down = _code(DOWN)
        self.assertEqual(re.findall(r"DROP TABLE IF EXISTS (\w+);", down), ["brain_ticket_assignments"])
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0019_ticket_assignments'", down)

    def test_dry_run_plan_lists_it_as_pending(self):
        """The dry-run planner (what `migrate.py --dry-run` prints) sees it as the only pending migration."""
        found = migrate.discover_migrations(HERE / "migrations")
        applied = {m.version: m.checksum for m in found if m.version != "0019_ticket_assignments"}
        plan = migrate.build_plan(found, applied)
        self.assertEqual([m.version for m in plan.pending], ["0019_ticket_assignments"])


if __name__ == "__main__":
    unittest.main()
