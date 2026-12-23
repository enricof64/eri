# SPDX-License-Identifier: MPL-2.0
"""Migration 0035 (PIM scheduling): additive, off, and nothing that exists before it can ever invite."""
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
UP = HERE / "migrations" / "0035_pim_scheduling.sql"
DOWN = HERE / "rollback" / "0035_pim_scheduling.sql"


def _code(sql: str) -> str:
    return "\n".join(re.sub(r"\s--\s.*$", "", ln) for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestPimSchedulingMigration(unittest.TestCase):
    def setUp(self):
        self.up = UP.read_text(encoding="utf-8")
        self.code = _code(self.up)
        self.down = _code(DOWN.read_text(encoding="utf-8"))

    def test_every_existing_event_cannot_invite(self):
        # the column default is the whole safeguard: a row from import, restore or rebuild never names a mode
        self.assertRegex(self.code, r"sched_mode text NOT NULL DEFAULT 'none'")
        self.assertNotRegex(self.code, r"UPDATE\s+pim\.cal_object")

    def test_additive_and_idempotent(self):
        for stmt in re.findall(r"CREATE TABLE[^(]*", self.code):
            self.assertIn("IF NOT EXISTS", stmt)
        self.assertNotRegex(self.code, r"\bDROP\b|\bDELETE\b|\bTRUNCATE\b")

    def test_the_switch_is_off(self):
        self.assertRegex(self.code, r"'enabled', false")

    def test_the_ledger_key_is_unique(self):
        self.assertRegex(self.code, r"idem_key\s+text\s+NOT NULL UNIQUE")

    def test_rollback_removes_its_own_row_last(self):
        stmts = [s.strip() for s in self.down.split(";") if s.strip()]
        self.assertEqual(stmts[-1], "DELETE FROM schema_migrations WHERE version = '0035_pim_scheduling'")
        self.assertNotIn("DROP SCHEMA", self.down)

    def test_no_personal_data(self):
        for text in (self.up, DOWN.read_text(encoding="utf-8")):
            self.assertNotRegex(text, r"@[a-z0-9-]+\.[a-z]{2,}")


if __name__ == "__main__":
    unittest.main()
