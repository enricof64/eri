#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0010_ticket_sync (SPEC §68): new tables only,
idempotent, rollback exact. Executed for real by
mem0-api/tests/pg_sync_check.py (scripts/db-migration-rehearsal.sh)."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0010_ticket_sync.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0010_ticket_sync.sql").read_text(encoding="utf-8")
TABLES = {"brain_ticket_remote", "brain_comment_remote", "brain_sync_state", "brain_sync_outbox",
          "brain_sync_deliveries", "brain_sync_identities"}


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_after_0009(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0010_ticket_sync") - 1], "0009_token_binding")

    def test_new_tables_only(self):
        code = _code(UP)
        self.assertEqual(set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", code)), TABLES)
        self.assertEqual(code.count("CREATE TABLE"), code.count("CREATE TABLE IF NOT EXISTS"))
        self.assertEqual(code.count("CREATE INDEX"), code.count("CREATE INDEX IF NOT EXISTS"))
        for forbidden in ("ALTER ", "DROP ", "DELETE FROM", "UPDATE ", "INSERT "):
            self.assertNotIn(forbidden, code.upper())
        # no secret ever lands here: credentials stay in brain-assist
        for word in ("token", "secret", "password"):
            self.assertNotIn(word, code.lower())

    def test_rollback(self):
        down = _code(DOWN)
        self.assertEqual(set(re.findall(r"DROP TABLE IF EXISTS (\w+);", down)), TABLES)
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0010_ticket_sync'", down)


if __name__ == "__main__":
    unittest.main()
