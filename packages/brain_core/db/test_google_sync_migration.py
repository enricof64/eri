#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0016_google_sync_state: only idempotent ADD COLUMN, exact rollback."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0016_google_sync_state.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0016_google_sync_state.sql").read_text(encoding="utf-8")
COLS = {"last_reconcile", "fail_count", "nc_applied"}


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_follows_0015_and_only_adds_columns(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0016_google_sync_state") - 1], "0015_google_connect")
        code = _code(UP)
        self.assertEqual(set(re.findall(r"ADD COLUMN IF NOT EXISTS (\w+)", code)), COLS)
        self.assertEqual(code.count("ALTER TABLE"), len(COLS))
        for forbidden in ("DROP ", "DELETE FROM", "UPDATE ", "INSERT ", "CREATE TABLE"):
            self.assertNotIn(forbidden, code.upper())

    def test_rollback(self):
        down = _code(DOWN)
        self.assertEqual(set(re.findall(r"DROP COLUMN IF EXISTS (\w+);", down)), COLS)
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0016_google_sync_state'", down)
