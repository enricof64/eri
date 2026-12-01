#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0014_notes (SPEC §243): new tables only, idempotent,
rollback exact. Executed for real by mem0-api/tests/pg_notes_check.py
(scripts/db-migration-rehearsal.sh)."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0014_notes.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0014_notes.sql").read_text(encoding="utf-8")
TABLES = {"brain_notes", "brain_note_files", "brain_notes_backend"}


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_follows_the_previous_migration(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0014_notes") - 1], "0013_ticket_goals")

    def test_new_tables_only_and_idempotent(self):
        code = _code(UP)
        self.assertEqual(set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", code)), TABLES)
        self.assertEqual(code.count("CREATE TABLE"), len(TABLES))
        self.assertEqual(code.count("CREATE INDEX"), code.count("CREATE INDEX IF NOT EXISTS"))
        self.assertEqual(code.count("CREATE UNIQUE INDEX"), code.count("CREATE UNIQUE INDEX IF NOT EXISTS"))
        for forbidden in ("ALTER ", "DROP ", "DELETE FROM", "UPDATE ", "INSERT ", "BEGIN", "COMMIT"):
            self.assertNotIn(forbidden, code.upper())

    def test_every_note_statement_is_owner_scoped_by_schema(self):
        # the owner is a column of the notes and the files hang off the note id
        self.assertIn("owner        text   NOT NULL", UP)
        self.assertIn("REFERENCES brain_notes(id) ON DELETE CASCADE", UP)

    def test_rollback(self):
        down = _code(DOWN)
        self.assertEqual(set(re.findall(r"DROP TABLE IF EXISTS (\w+);", down)), TABLES)
        self.assertLess(down.index("DROP TABLE IF EXISTS brain_note_files"),
                        down.index("DROP TABLE IF EXISTS brain_notes;"))
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0014_notes'", down)


if __name__ == "__main__":
    unittest.main()
