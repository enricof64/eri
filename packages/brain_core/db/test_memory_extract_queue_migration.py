#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Static checks of migration 0032_memory_extract_queue and its rollback."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = HERE / "migrations" / "0032_memory_extract_queue.sql"
DOWN = HERE / "rollback" / "0032_memory_extract_queue.sql"


def _code(sql: str) -> str:
    return "\n".join(re.sub(r"\s--\s.*$", "", ln) for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def setUp(self):
        self.code = _code(UP.read_text(encoding="utf-8"))
        self.down = _code(DOWN.read_text(encoding="utf-8"))

    def test_after_0031_and_never_the_documented_hole(self):
        versions = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertGreater(versions.index("0032_memory_extract_queue"), versions.index("0031_rag_lifespan_indexes"))
        self.assertNotIn("0028", UP.name)

    def test_new_table_only_and_idempotent(self):
        upper = self.code.upper()
        for forbidden in ("DROP ", "DELETE FROM", "TRUNCATE", "UPDATE ", "ALTER ", "INSERT INTO"):
            self.assertNotIn(forbidden, upper, forbidden)
        self.assertEqual(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", self.code), ["memory_extract_queue"])
        self.assertEqual(self.code.count("CREATE INDEX"), self.code.count("CREATE INDEX IF NOT EXISTS"))
        self.assertIn("UNIQUE (user_id, messages_hash)", self.code)

    def test_rollback_exact(self):
        self.assertEqual(re.findall(r"DROP TABLE IF EXISTS (\w+);", self.down), ["memory_extract_queue"])
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0032_memory_extract_queue'", self.down)


if __name__ == "__main__":
    unittest.main()
