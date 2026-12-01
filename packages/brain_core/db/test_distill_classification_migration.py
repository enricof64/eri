#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Static checks of migration 0020_distill_classification: additive, idempotent, exact rollback, dry-run plan."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0020_distill_classification.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0020_distill_classification.sql").read_text(encoding="utf-8")
COLS = ["doc_type", "doc_subject", "doc_author", "doc_mode", "decision", "classification", "classified_at"]


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_follows_0019_and_is_additive(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0020_distill_classification") - 1], "0019_ticket_assignments")
        code = _code(UP)
        self.assertEqual(re.findall(r"ADD COLUMN IF NOT EXISTS (\w+)", code), COLS)
        self.assertEqual(code.count("ALTER TABLE distill_candidates"), len(COLS))
        for forbidden in ("DROP ", "DELETE FROM", "UPDATE ", "INSERT ", "BEGIN", "COMMIT"):
            self.assertNotIn(forbidden, code.upper())
        self.assertNotRegex(code.upper(), r"ADD COLUMN[^;]*NOT NULL")

    def test_rollback_drops_exactly_those_columns(self):
        down = _code(DOWN)
        self.assertEqual(sorted(re.findall(r"DROP COLUMN IF EXISTS (\w+);", down)), sorted(COLS))
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0020_distill_classification'", down)

    def test_dry_run_plan_lists_it_as_pending(self):
        found = migrate.discover_migrations(HERE / "migrations")
        applied = {m.version: m.checksum for m in found if m.version != "0020_distill_classification"}
        plan = migrate.build_plan(found, applied)
        self.assertEqual([m.version for m in plan.pending], ["0020_distill_classification"])


if __name__ == "__main__":
    unittest.main()
