#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Static checks of migration 0043_ticket_quarantine: two nullable columns and two partial indexes,
idempotent, rollback exact."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0043_ticket_quarantine.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0043_ticket_quarantine.sql").read_text(encoding="utf-8")
TABLES = {"brain_tickets", "brain_ticket_comments"}
INDEXES = {"brain_tickets_quarantine_idx", "brain_ticket_comments_quarantine_idx"}


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_is_discovered_and_ordered(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertIn("0043_ticket_quarantine", v)
        self.assertEqual(len(v), len(set(v)))

    def test_only_nullable_columns_and_partial_indexes(self):
        code = _code(UP)
        adds = re.findall(r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS quarantine text\s+"
                          r"CHECK \(quarantine IN \('pending', 'dismissed'\)\);", code)
        self.assertEqual(set(adds), TABLES)
        self.assertEqual(re.findall(r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS sync_gate text\s+"
                                    r"CHECK \(sync_gate IN \('trusted', 'external'\)\);", code), ["brain_tickets"])
        self.assertEqual(code.count("ADD COLUMN"), 3)
        self.assertNotIn("NOT NULL", code.upper().replace("IS NOT NULL", ""))
        self.assertNotIn("DEFAULT", code.upper())           # no table rewrite, no backfill
        idx = re.findall(r"CREATE INDEX IF NOT EXISTS (\w+)\s+ON \w+ \(\w+\) WHERE quarantine IS NOT NULL;", code)
        self.assertEqual(set(idx), INDEXES)
        for forbidden in ("DROP ", "DELETE FROM", "UPDATE ", "CREATE TABLE", "ALTER COLUMN", "INSERT "):
            self.assertNotIn(forbidden, code.upper())

    def test_rollback(self):
        down = _code(DOWN)
        self.assertEqual(set(re.findall(r"ALTER TABLE (\w+) DROP COLUMN IF EXISTS quarantine;", down)), TABLES)
        self.assertEqual(re.findall(r"ALTER TABLE (\w+) DROP COLUMN IF EXISTS sync_gate;", down), ["brain_tickets"])
        self.assertEqual(set(re.findall(r"DROP INDEX IF EXISTS (\w+);", down)), INDEXES)
        self.assertLess(down.index("DELETE FROM brain_ticket_comments WHERE quarantine"),
                        down.index("DELETE FROM brain_tickets WHERE quarantine"))
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0043_ticket_quarantine'", down)


if __name__ == "__main__":
    unittest.main()
