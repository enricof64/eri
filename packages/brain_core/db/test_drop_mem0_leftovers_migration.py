#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Static checks of migration 0033_drop_mem0_leftovers (step D of the mem0 removal) and its rollback."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = HERE / "migrations" / "0033_drop_mem0_leftovers.sql"
DOWN = HERE / "rollback" / "0033_drop_mem0_leftovers.sql"


def _code(sql: str) -> str:
    return "\n".join(re.sub(r"\s--\s.*$", "", ln) for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def setUp(self):
        self.code = _code(UP.read_text(encoding="utf-8"))
        self.down = _code(DOWN.read_text(encoding="utf-8"))

    def test_after_0032(self):
        versions = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertGreater(versions.index("0033_drop_mem0_leftovers"), versions.index("0032_memory_extract_queue"))

    def test_drops_exactly_two_tables_each_behind_a_guard(self):
        self.assertEqual(sorted(re.findall(r"DROP TABLE (\w+);", self.code)), ["mem0migrations", "memory_shadow_log"])
        self.assertEqual(self.code.count("to_regclass("), 2)
        self.assertNotIn("mem0_memories", self.code)                 # the memories are never touched
        for forbidden in ("TRUNCATE", "ALTER ", "DELETE FROM", "CASCADE"):
            self.assertNotIn(forbidden, self.code.upper(), forbidden)

    def test_rollback_restores_the_baseline_table_with_its_indexes_and_forgets_the_version(self):
        # memory_shadow_log was never created by a migration of this repo: recreating it would break up/down/up.
        self.assertEqual(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", self.down), ["mem0migrations"])
        self.assertEqual(sorted(re.findall(r"CREATE INDEX IF NOT EXISTS (\w+)", self.down)),
                         ["mem0migrations_hnsw_idx", "mem0migrations_text_lemmatized_idx"])
        self.assertIn("CONSTRAINT mem0migrations_pkey PRIMARY KEY (id)", self.down)
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0033_drop_mem0_leftovers'", self.down)


if __name__ == "__main__":
    unittest.main()
