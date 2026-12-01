#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0009_token_binding (SPEC §65): two nullable
columns on mcp_tokens, idempotent, rollback exact. Executed for real by
mem0-api/tests/pg_token_check.py (scripts/db-migration-rehearsal.sh)."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0009_token_binding.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0009_token_binding.sql").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_after_0008(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0009_token_binding") - 1], "0008_project_docs")

    def test_only_two_nullable_columns(self):
        code = _code(UP)
        adds = re.findall(r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS (\w+) ([^;]+);", code)
        self.assertEqual({(t, c) for t, c, _ in adds}, {("mcp_tokens", "project_id"),
                                                        ("mcp_tokens", "capabilities")})
        for _t, _c, rest in adds:
            self.assertNotIn("NOT NULL", rest.upper())
        for forbidden in ("DROP ", "DELETE", "UPDATE ", "CREATE TABLE", "ALTER COLUMN"):
            self.assertNotIn(forbidden, code.upper())
        self.assertEqual(code.count("ADD COLUMN"), code.count("ADD COLUMN IF NOT EXISTS"))

    def test_rollback(self):
        down = _code(DOWN)
        self.assertIn("DROP COLUMN IF EXISTS capabilities", down)
        self.assertIn("DROP COLUMN IF EXISTS project_id", down)
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0009_token_binding'", down)


if __name__ == "__main__":
    unittest.main()
