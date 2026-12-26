# SPDX-License-Identifier: MPL-2.0
"""Migration 0036 (PIM relations): additive, off, nothing existing changes meaning, every relation type has an inverse."""
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
UP = HERE / "migrations" / "0036_pim_relations.sql"
DOWN = HERE / "rollback" / "0036_pim_relations.sql"


def _code(sql: str) -> str:
    return "\n".join(re.sub(r"\s--\s.*$", "", ln) for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


class TestPimRelationsMigration(unittest.TestCase):
    def setUp(self):
        self.up = UP.read_text(encoding="utf-8")
        self.code = _code(self.up)
        self.down = _code(DOWN.read_text(encoding="utf-8"))

    def test_additive_and_idempotent(self):
        for stmt in re.findall(r"CREATE TABLE[^(]*", self.code):
            self.assertIn("IF NOT EXISTS", stmt)
        for stmt in re.findall(r"ALTER TABLE[^;]*", self.code):
            self.assertIn("ADD COLUMN IF NOT EXISTS", stmt)
        self.assertNotRegex(self.code, r"\bDROP\b|\bDELETE FROM\b|\bTRUNCATE\b|\bUPDATE\s+pim")

    def test_the_legacy_kind_is_untouched(self):
        self.assertNotRegex(self.code, r"relationship\s+(DROP|ALTER COLUMN kind|RENAME)")
        self.assertNotIn("kind", re.findall(r"ALTER TABLE pim\.relationship ADD COLUMN IF NOT EXISTS (\w+)", self.code))

    def test_every_type_has_an_inverse_that_points_back(self):
        rows = re.findall(r"\('(\w+)',\s*'(\w+)',\s*(true|false),\s*(true|false)", self.code)
        by = {c: (i, s == "true", k == "true") for c, i, s, k in rows}
        self.assertGreaterEqual(len(by), 15)
        for c, (inv, sym, canon) in by.items():
            self.assertIn(inv, by, c)
            self.assertEqual(by[inv][0], c, c)
            self.assertEqual(sym, c == inv, c)
            if sym:
                self.assertTrue(canon, c)
            else:
                self.assertNotEqual(canon, by[inv][2], c)

    def test_the_switch_is_off_and_nothing_stores_a_photo(self):
        self.assertRegex(self.code, r"'pim\.relations', jsonb_build_object\('enabled', false")
        photo = re.search(r"CREATE TABLE IF NOT EXISTS pim\.photo_link \((.*?)\n\);", self.code, re.S).group(1)
        self.assertNotRegex(photo, r"\b(bytea|blob|thumbnail|embedding|face)\b")

    def test_a_commitment_is_born_proposed_and_recording_defaults_to_none(self):
        self.assertRegex(self.code, r"status\s+text\s+NOT NULL DEFAULT 'proposed'")
        self.assertRegex(self.code, r"recording_consent text NOT NULL DEFAULT 'none'")

    def test_rollback_removes_its_own_row_last_and_keeps_the_schema(self):
        stmts = [s.strip() for s in self.down.split(";") if s.strip()]
        self.assertEqual(stmts[-1], "DELETE FROM schema_migrations WHERE version = '0036_pim_relations'")
        self.assertNotIn("DROP SCHEMA", self.down)

    def test_no_personal_data(self):
        for text in (self.up, DOWN.read_text(encoding="utf-8")):
            self.assertNotRegex(text, r"@[a-z0-9-]+\.[a-z]{2,}")


if __name__ == "__main__":
    unittest.main()
