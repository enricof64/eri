#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0023_graph_exclusions: additive only, idempotent, exact rollback."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0023_graph_exclusions.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0023_graph_exclusions.sql").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_follows_0022_and_is_additive(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0023_graph_exclusions") - 1], "0022_ticket_board")
        code = _code(UP)
        self.assertEqual(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", code), ["graph_exclusions"])
        for forbidden in ("DROP ", "DELETE FROM", "UPDATE ", "INSERT ", "BEGIN", "COMMIT", "ALTER "):
            self.assertNotIn(forbidden, code.upper())

    def test_shape_matches_the_application(self):
        # the application creates the same table (mem0api.graph_exclusions.CREATE_SQL): the key must agree
        self.assertIn("PRIMARY KEY (source, ref)", UP)
        for col in ("scope", "source", "ref", "reason", "set_by", "created_at"):
            self.assertRegex(UP, rf"\b{col}\b")

    def test_rollback(self):
        self.assertEqual(re.findall(r"DROP TABLE IF EXISTS (\w+);", _code(DOWN)), ["graph_exclusions"])
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0023_graph_exclusions';", DOWN)


if __name__ == "__main__":
    unittest.main()
