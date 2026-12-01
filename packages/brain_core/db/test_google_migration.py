#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0015_google_connect: new tables only, idempotent, exact
rollback, no clear-text secret column. Executed for real by
mem0-api/tests/pg_google_check.py."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0015_google_connect.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0015_google_connect.sql").read_text(encoding="utf-8")
TABLES = {"brain_google_accounts", "brain_google_features", "brain_google_oauth_states",
          "brain_google_calendars", "brain_google_events", "brain_google_pushed"}


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_new_tables_only_and_idempotent(self):
        code = _code(UP)
        self.assertEqual(set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", code)), TABLES)
        self.assertEqual(code.count("CREATE TABLE"), len(TABLES))
        self.assertEqual(code.count("CREATE INDEX"), code.count("CREATE INDEX IF NOT EXISTS"))
        for forbidden in ("ALTER ", "DROP ", "DELETE FROM", "UPDATE ", "INSERT ", "BEGIN", "COMMIT"):
            self.assertNotIn(forbidden, code.upper())

    def test_no_clear_text_token_column(self):
        for col in re.findall(r"^\s+(\w+)\s", _code(UP), re.M):
            self.assertNotRegex(col, r"^(refresh_token|access_token|password|client_secret)$")
        self.assertIn("secrets      jsonb", UP)

    def test_rollback(self):
        down = _code(DOWN)
        self.assertEqual(set(re.findall(r"DROP TABLE IF EXISTS (\w+);", down)), TABLES)
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0015_google_connect'", down)
        self.assertLess(down.index("brain_google_pushed"), down.index("brain_google_calendars"))
        self.assertLess(down.index("brain_google_calendars"), down.index("brain_google_accounts"))

    def test_discovered(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertIn("0015_google_connect", v)
