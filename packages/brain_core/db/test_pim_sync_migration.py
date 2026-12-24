# SPDX-License-Identifier: MPL-2.0
"""Migration 0038 (PIM calendar sync): additive, nothing that exists before it can be pushed, every link starts disabled and read-only."""
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
UP = HERE / "migrations" / "0038_pim_sync.sql"
DOWN = HERE / "rollback" / "0038_pim_sync.sql"


def _code(sql: str) -> str:
    return "\n".join(re.sub(r"\s--\s.*$", "", ln) for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestPimSyncMigration(unittest.TestCase):
    def setUp(self):
        self.up = UP.read_text(encoding="utf-8")
        self.code = _code(self.up)
        self.down = _code(DOWN.read_text(encoding="utf-8"))

    def test_old_and_unlabelled_changes_are_never_pushed(self):
        self.assertRegex(self.code, r"origin text NOT NULL DEFAULT 'import'")
        self.assertNotRegex(self.code, r"UPDATE\s+pim\.")

    def test_a_link_starts_disabled_read_only_and_in_preview(self):
        self.assertRegex(self.code, r"enabled\s+boolean\s+NOT NULL DEFAULT false")
        self.assertRegex(self.code, r"direction\s+text\s+NOT NULL DEFAULT 'read'")
        self.assertRegex(self.code, r"dry_run\s+boolean\s+NOT NULL DEFAULT true")
        self.assertRegex(self.code, r"notify\s+text\s+NOT NULL DEFAULT 'suppress'")
        self.assertRegex(self.code, r"invited\s+text\s+NOT NULL DEFAULT 'hold'")

    def test_additive_and_idempotent(self):
        for stmt in re.findall(r"CREATE TABLE[^(]*", self.code):
            self.assertIn("IF NOT EXISTS", stmt)
        for stmt in re.findall(r"ADD COLUMN[^\n]*", self.code):
            self.assertIn("IF NOT EXISTS", stmt)
        self.assertNotRegex(self.code, r"\bDROP\b|\bDELETE\s+FROM\b|\bTRUNCATE\b")

    def test_the_switch_is_off(self):
        self.assertRegex(self.code, r"'enabled', false")

    def test_no_secret_column(self):
        self.assertNotRegex(self.code, r"(?i)\b(token|secret|password|refresh)\b\s+(text|bytea)")

    def test_rollback_removes_its_own_row_last(self):
        stmts = [s.strip() for s in self.down.split(";") if s.strip()]
        self.assertEqual(stmts[-1], "DELETE FROM schema_migrations WHERE version = '0038_pim_sync'")
        self.assertNotIn("DROP SCHEMA", self.down)

    def test_no_personal_data(self):
        for text in (self.up, DOWN.read_text(encoding="utf-8")):
            self.assertNotRegex(text, r"@[a-z0-9-]+\.[a-z]{2,}")


if __name__ == "__main__":
    unittest.main()
