#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0022_ticket_board (SPEC §778.3): two nullable columns, idempotent, exact rollback."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0022_ticket_board.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0022_ticket_board.sql").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_additive_nullable_and_idempotent(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0022_ticket_board") - 1], "0021_memory_proposals")
        code = _code(UP).upper()
        self.assertEqual(re.findall(r"ADD COLUMN IF NOT EXISTS (\w+)", _code(UP)), ["rank", "agent_prompt"])
        self.assertNotIn("NOT NULL", code)
        self.assertNotIn("DEFAULT", code)       # no table rewrite
        self.assertEqual(code.count("CREATE INDEX"), code.count("CREATE INDEX IF NOT EXISTS"))
        for forbidden in ("DROP ", "DELETE FROM", "UPDATE ", "INSERT ", "BEGIN", "COMMIT"):
            self.assertNotIn(forbidden, code)

    def test_rollback(self):
        down = _code(DOWN)
        self.assertEqual(re.findall(r"DROP COLUMN IF EXISTS (\w+);", down), ["agent_prompt", "rank"])
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0022_ticket_board'", down)


if __name__ == "__main__":
    unittest.main()
