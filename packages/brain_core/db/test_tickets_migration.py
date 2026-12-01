#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0007_tickets and its rollback (SPEC §58).

0007 uses Postgres-only features (a generated tsvector column, regex CHECKs,
GIN indexes), so it is executed for real by pg_tickets_check.py through
scripts/db-migration-rehearsal.sh; here only the shipped text is checked:
new tables only, idempotent, and the rollback removes exactly them.
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = HERE / "migrations" / "0007_tickets.sql"
DOWN = HERE / "rollback" / "0007_tickets.sql"
NEW_TABLES = ("brain_ticket_counters", "brain_ticket_statuses", "brain_ticket_labels",
              "brain_tickets", "brain_ticket_comments", "brain_ticket_links", "brain_ticket_events")


def _code(sql: str) -> str:
    return "\n".join(re.sub(r"\s--\s.*$", "", ln) for ln in sql.splitlines()
                     if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def setUp(self):
        self.code = _code(UP.read_text(encoding="utf-8"))
        self.down = _code(DOWN.read_text(encoding="utf-8"))

    def test_discovered_after_0006(self):
        versions = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        i = versions.index("0007_tickets")
        self.assertEqual(versions[i - 1], "0006_spaces")

    def test_new_tables_only(self):
        upper = self.code.upper()
        for forbidden in ("DROP ", "DELETE FROM", "TRUNCATE", "UPDATE ", "ALTER ", "INSERT INTO",
                          "RENAME"):
            self.assertNotIn(forbidden, upper, forbidden)
        created = re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", self.code)
        self.assertEqual(created, list(NEW_TABLES))
        # every index is on a new table
        for table in re.findall(r"CREATE (?:UNIQUE )?INDEX IF NOT EXISTS \w+\s+ON (\w+)", self.code):
            self.assertIn(table, NEW_TABLES)

    def test_idempotent(self):
        c = self.code
        self.assertEqual(c.count("CREATE TABLE"), c.count("CREATE TABLE IF NOT EXISTS"))
        self.assertEqual(c.count("CREATE INDEX"), c.count("CREATE INDEX IF NOT EXISTS"))
        self.assertEqual(c.count("CREATE UNIQUE INDEX"), c.count("CREATE UNIQUE INDEX IF NOT EXISTS"))
        self.assertNotRegex(c.upper(), r"(?m)^\s*(BEGIN|COMMIT)\s*;")   # the runner owns the tx

    def test_no_cascade_from_projects_to_tickets(self):
        m = re.search(r"CREATE TABLE IF NOT EXISTS brain_tickets \((.*?)\n\);", self.code, re.S)
        self.assertIn("project_id        text NOT NULL REFERENCES brain_projects(id),", m.group(1))
        self.assertNotIn("space_id", m.group(1))

    def test_rollback_drops_exactly_the_new_tables_children_first(self):
        drops = re.findall(r"DROP TABLE IF EXISTS (\w+);", self.down)
        self.assertEqual(sorted(drops), sorted(NEW_TABLES))
        self.assertLess(drops.index("brain_ticket_events"), drops.index("brain_tickets"))
        self.assertLess(drops.index("brain_ticket_comments"), drops.index("brain_tickets"))
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0007_tickets'", self.down)
        self.assertNotIn("brain_projects", " ".join(drops))

    def test_no_personal_data(self):
        for text in (UP.read_text(), DOWN.read_text()):
            self.assertNotRegex(text, r"@[a-z0-9-]+\.[a-z]{2,}")


if __name__ == "__main__":
    unittest.main()
