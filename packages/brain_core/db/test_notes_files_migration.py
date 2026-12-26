#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Static checks of migration 0041_notes_files_backend: one constraint widened, nothing else, idempotent, rollback refuses
while somebody is on `files`."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0041_notes_files_backend.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0041_notes_files_backend.sql").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_is_discovered(self):
        self.assertIn("0041_notes_files_backend", [m.version for m in migrate.discover_migrations(HERE / "migrations")])

    def test_only_the_constraint(self):
        code = _code(UP).upper()
        self.assertEqual(code.count("ALTER TABLE"), 2)
        for forbidden in ("CREATE ", "DELETE FROM", "UPDATE ", "INSERT ", "TRUNCATE", "DROP TABLE", "BEGIN", "COMMIT"):
            self.assertNotIn(forbidden, code)
        self.assertIn("DROP CONSTRAINT IF EXISTS BRAIN_NOTES_BACKEND_BACKEND_CHECK", code)
        self.assertIn("'INTERNAL', 'NEXTCLOUD', 'FILES'", code)

    def test_rollback_refuses_while_somebody_is_on_files(self):
        code = _code(DOWN)
        self.assertIn("backend = 'files'", code)
        self.assertIn("RAISE EXCEPTION", code)
        self.assertIn("CHECK (backend IN ('internal', 'nextcloud'))", code)
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0041_notes_files_backend'", code)


if __name__ == "__main__":
    unittest.main()
