#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Static checks of migration 0047_agent_ledger: four new tables, idempotent, additive, rollback exact."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0047_agent_ledger.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0047_agent_ledger.sql").read_text(encoding="utf-8")
TABLES = {"agent_ledger_subject", "agent_ledger_entry", "agent_ledger_evidence", "agent_ledger_use"}


def _code(sql: str) -> str:
    return "\n".join(ln.split("--", 1)[0] for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestStatic(unittest.TestCase):
    def test_is_discovered_and_ordered(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertIn("0047_agent_ledger", v)
        self.assertEqual(len(v), len(set(v)))

    def test_only_new_tables_and_idempotent(self):
        code = _code(UP)
        self.assertEqual(set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", code)), TABLES)
        self.assertEqual(code.count("CREATE TABLE"), 4)
        for forbidden in ("DROP ", "DELETE FROM", "UPDATE ", "ALTER TABLE", "INSERT "):
            self.assertNotIn(forbidden, code.upper())
        self.assertEqual(re.findall(r"CREATE (?:UNIQUE )?INDEX (?!IF NOT EXISTS)\w+", code), [])

    def test_every_row_carries_its_scope(self):
        code = _code(UP)
        for table in ("agent_ledger_subject", "agent_ledger_entry"):
            body = code.split(f"CREATE TABLE IF NOT EXISTS {table}", 1)[1].split(");", 1)[0]
            for col in ("owner", "scope_kind", "scope_key"):
                self.assertRegex(body, rf"\b{col}\s+text\s+NOT NULL")
        self.assertIn("CHECK (scope_kind IN ('project', 'person'))", code)
        self.assertNotIn("family", code)
        self.assertNotIn("global", code.lower())

    def test_rollback(self):
        down = _code(DOWN)
        self.assertEqual(set(re.findall(r"DROP TABLE IF EXISTS (\w+);", down)), TABLES)
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0047_agent_ledger'", down)


class TestClaims(unittest.TestCase):
    UP = (HERE / "migrations" / "0048_agent_ledger_claims.sql").read_text(encoding="utf-8")
    DOWN = (HERE / "rollback" / "0048_agent_ledger_claims.sql").read_text(encoding="utf-8")

    def test_one_new_idempotent_table_with_scope(self):
        code = _code(self.UP)
        self.assertEqual(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", code), ["agent_ledger_claim"])
        for forbidden in ("DROP ", "DELETE FROM", "UPDATE ", "ALTER TABLE", "INSERT "):
            self.assertNotIn(forbidden, code.upper())
        self.assertEqual(re.findall(r"CREATE (?:UNIQUE )?INDEX (?!IF NOT EXISTS)\w+", code), [])
        for col in ("owner", "scope_kind", "scope_key"):
            self.assertRegex(code, rf"\b{col}\s+text\s+NOT NULL")

    def test_discovered_and_rollback_exact(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertIn("0048_agent_ledger_claims", v)
        down = _code(self.DOWN)
        self.assertEqual(re.findall(r"DROP TABLE IF EXISTS (\w+);", down), ["agent_ledger_claim"])
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0048_agent_ledger_claims'", down)


if __name__ == "__main__":
    unittest.main()
