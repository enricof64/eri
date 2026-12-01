#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0025_wiki (SPEC §806.3): new tables only, idempotent, exact rollback.
The same SQL runs offline in mem0-api/tests/wiki_sqlite_pg.py."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0025_wiki.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0025_wiki.sql").read_text(encoding="utf-8")
TABLES = {"wiki_wikis", "wiki_pages", "wiki_links", "wiki_page_versions"}


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_is_in_the_chain(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertIn("0025_wiki", v)
        self.assertLess(v.index("0022_ticket_board"), v.index("0025_wiki"))

    def test_new_tables_only_and_idempotent(self):
        code = _code(UP)
        self.assertEqual(set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", code)), TABLES)
        self.assertEqual(code.count("CREATE TABLE"), len(TABLES))
        self.assertEqual(code.count("CREATE INDEX"), code.count("CREATE INDEX IF NOT EXISTS"))
        self.assertEqual(code.count("CREATE UNIQUE INDEX"), code.count("CREATE UNIQUE INDEX IF NOT EXISTS"))
        for forbidden in ("ALTER ", "DROP ", "DELETE FROM", "UPDATE ", "INSERT ", "BEGIN", "COMMIT"):
            self.assertNotIn(forbidden, code.upper())

    def test_rollback(self):
        down = _code(DOWN)
        self.assertEqual(set(re.findall(r"DROP TABLE IF EXISTS (\w+);", down)), TABLES)
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0025_wiki'", down)


if __name__ == "__main__":
    unittest.main()
