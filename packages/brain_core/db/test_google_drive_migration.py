#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0030_google_drive and its rollback: one new table, idempotent, exact
rollback, no token column."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0030_google_drive.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0030_google_drive.sql").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(re.sub(r"\s--\s.*$", "", ln) for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_after_0029(self):
        versions = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertGreater(versions.index("0030_google_drive"), versions.index("0029_project_faces"))

    def test_one_new_table_idempotent(self):
        code = _code(UP)
        self.assertEqual(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", code), ["brain_google_drive_folders"])
        self.assertEqual(code.count("CREATE INDEX"), code.count("CREATE INDEX IF NOT EXISTS"))
        for forbidden in ("DROP ", "DELETE FROM", "TRUNCATE", "UPDATE ", "ALTER ", "INSERT INTO"):
            self.assertNotIn(forbidden, code.upper())
        self.assertIn("REFERENCES brain_google_accounts(id) ON DELETE CASCADE", code)

    def test_no_clear_text_token_column(self):
        for col in re.findall(r"^\s+(\w+)\s", _code(UP), re.M):
            self.assertNotRegex(col, r"(token|password|secret)")

    def test_rollback_exact(self):
        self.assertEqual(re.findall(r"DROP TABLE IF EXISTS (\w+);", DOWN), ["brain_google_drive_folders"])
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0030_google_drive'", DOWN)


if __name__ == "__main__":
    unittest.main()
