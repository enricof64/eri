#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0011_trash (SPEC §74): four nullable columns and
two partial indexes, idempotent, rollback exact. Executed for real by
mem0-api/tests/pg_trash_check.py (scripts/db-migration-rehearsal.sh)."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0011_trash.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0011_trash.sql").read_text(encoding="utf-8")
COLUMNS = {("brain_tickets", "deleted_at"), ("brain_tickets", "deleted_by"),
           ("brain_ticket_comments", "deleted_at"), ("brain_ticket_comments", "deleted_by")}
INDEXES = {"brain_tickets_trash_idx", "brain_ticket_comments_trash_idx"}


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_after_0010(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0011_trash") - 1], "0010_ticket_sync")

    def test_only_nullable_columns_and_partial_indexes(self):
        code = _code(UP)
        adds = re.findall(r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS (\w+) ([^;]+);", code)
        self.assertEqual({(t, c) for t, c, _ in adds}, COLUMNS)
        for _t, _c, rest in adds:
            self.assertNotIn("NOT NULL", rest.upper())
            self.assertNotIn("DEFAULT", rest.upper())      # no table rewrite, no backfill
        self.assertEqual(code.count("ADD COLUMN"), code.count("ADD COLUMN IF NOT EXISTS"))
        idx = re.findall(r"CREATE INDEX IF NOT EXISTS (\w+)\s+ON \w+ \(deleted_at\) "
                         r"WHERE deleted_at IS NOT NULL;", code)
        self.assertEqual(set(idx), INDEXES)
        self.assertEqual(code.count("CREATE INDEX"), 2)
        for forbidden in ("DROP ", "DELETE FROM", "UPDATE ", "CREATE TABLE", "ALTER COLUMN", "INSERT "):
            self.assertNotIn(forbidden, code.upper())

    def test_rollback(self):
        down = _code(DOWN)
        drops = set(re.findall(r"ALTER TABLE (\w+) DROP COLUMN IF EXISTS (\w+);", down))
        self.assertEqual(drops, COLUMNS)
        self.assertEqual(set(re.findall(r"DROP INDEX IF EXISTS (\w+);", down)), INDEXES)
        # the trash is emptied before the columns go: nothing comes back silently
        self.assertLess(down.index("DELETE FROM brain_tickets WHERE deleted_at IS NOT NULL"),
                        down.index("DROP COLUMN IF EXISTS deleted_at"))
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0011_trash'", down)


if __name__ == "__main__":
    unittest.main()
