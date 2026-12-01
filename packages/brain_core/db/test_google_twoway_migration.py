#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0017_google_twoway: additive only, idempotent, exact rollback."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0017_google_twoway.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0017_google_twoway.sql").read_text(encoding="utf-8")
COLS = {"scopes", "sync_mode", "write_enabled", "dry_run", "review_state", "approve_once", "last_plan",
        "last_stats", "cal_tz"}
TABLES = {"brain_google_links", "brain_google_conflicts"}


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_follows_0016_and_is_additive(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0017_google_twoway") - 1], "0016_google_sync_state")
        code = _code(UP)
        self.assertEqual(set(re.findall(r"ADD COLUMN IF NOT EXISTS (\w+)", code)), COLS)
        self.assertEqual(set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", code)), TABLES)
        self.assertEqual(code.count("CREATE INDEX"), code.count("CREATE INDEX IF NOT EXISTS"))
        for forbidden in ("DROP ", "DELETE FROM", "UPDATE ", "INSERT ", "BEGIN", "COMMIT"):
            self.assertNotIn(forbidden, code.upper())

    def test_every_pair_starts_as_it_was(self):
        self.assertIn("sync_mode text NOT NULL DEFAULT 'readonly'", UP)
        self.assertIn("write_enabled boolean NOT NULL DEFAULT false", UP)
        self.assertIn("dry_run boolean NOT NULL DEFAULT true", UP)

    def test_no_event_text_in_the_log_table(self):
        block = UP.split("brain_google_conflicts (")[1]
        for col in re.findall(r"^\s+(\w+)\s", block, re.M):
            self.assertNotIn(col, ("summary", "description", "text", "title", "body"))

    def test_rollback(self):
        down = _code(DOWN)
        self.assertEqual(set(re.findall(r"DROP COLUMN IF EXISTS (\w+);", down)), COLS)
        self.assertEqual(set(re.findall(r"DROP TABLE IF EXISTS (\w+);", down)), TABLES)
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0017_google_twoway'", down)
