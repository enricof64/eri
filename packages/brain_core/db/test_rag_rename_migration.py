#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Migration 0026_rename_rag_table: the RAG table gets its new name.

Static checks always run. The real-Postgres checks run when RAG_MIGRATION_PG_DSN is
set (a scratch database with the pgvector extension available, NEVER a real one):

    docker run -d --rm --name rag-mig -e POSTGRES_PASSWORD=t -p 55433:5432 pgvector/pgvector:pg16
    RAG_MIGRATION_PG_DSN=postgresql://postgres:t@127.0.0.1:55433/postgres \\
        python -m pytest packages/brain_core/db/test_rag_rename_migration.py
"""
from __future__ import annotations

import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0026_rename_rag_table.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0026_rename_rag_table.sql").read_text(encoding="utf-8")
BASELINE = (HERE / "migrations" / "0001_baseline.sql").read_text(encoding="utf-8")
DSN = os.getenv("RAG_MIGRATION_PG_DSN", "")

OLD, NEW = "jarvis_rag", "eri_rag"
# what eri-rag-api's lifespan adds on top of the baseline (production has them)
EXTRA_INDEXES = (
    "CREATE INDEX {p}_doc_prefix_idx ON {t} ((payload->>'doc_id') text_pattern_ops)",
    "CREATE INDEX {p}_doc_head_idx ON {t} ((payload->>'user_id'), (payload->>'source'), created_at) "
    "WHERE (payload->>'chunk_index') = '0'",
    "CREATE INDEX {p}_doc_date_idx ON {t} ((payload->>'user_id'), (payload->>'doc_date')) "
    "WHERE (payload->>'chunk_index') = '0'",
)


class TestStatic(unittest.TestCase):
    def test_follows_0025_and_deletes_its_own_row_in_the_down(self):
        v = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertEqual(v[v.index("0026_rename_rag_table") - 1], "0025_wiki")
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0026_rename_rag_table'", DOWN)

    def test_no_data_is_touched(self):
        code = "\n".join(ln for ln in (UP + DOWN).splitlines() if not ln.lstrip().startswith("--"))
        for forbidden in ("TRUNCATE", "DELETE FROM public", "UPDATE ", "INSERT "):
            self.assertNotIn(forbidden, code)

    def test_every_baseline_index_of_the_table_is_covered_by_the_prefix_rule(self):
        names = set(re.findall(rf"(?:INDEX IF NOT EXISTS|CONSTRAINT) ({OLD}_\w+)", BASELINE))
        self.assertGreaterEqual(len(names), 8)
        self.assertIn(r"LIKE 'jarvis\_rag\_%'", UP)
        self.assertIn(r"LIKE 'eri\_rag\_%'", DOWN)


@unittest.skipUnless(DSN, "RAG_MIGRATION_PG_DSN not set (scratch Postgres, opt-in)")
class TestOnRealPostgres(unittest.TestCase):
    def setUp(self):
        import psycopg2
        self.conn = psycopg2.connect(DSN)
        self.conn.autocommit = True
        self.cur = self.conn.cursor()
        self.cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public; CREATE EXTENSION IF NOT EXISTS vector")

    def tearDown(self):
        self.conn.close()

    def _legacy_table(self, rows=3, table=OLD):
        # the baseline's definition, then the indexes the service adds
        start = BASELINE.index(f"CREATE TABLE IF NOT EXISTS {OLD}")
        end = BASELINE.index("-- Coda di ingest")
        self.cur.execute(BASELINE[start:end].replace(OLD, table))
        for ddl in EXTRA_INDEXES:
            self.cur.execute(ddl.format(p=table, t=table))
        for i in range(rows):
            self.cur.execute(f"INSERT INTO {table} (payload) VALUES (%s::jsonb)",
                             (f'{{"user_id":"u","doc_id":"d{i}","chunk_index":"0","source":"s","text":"t{i}"}}',))

    def _names(self):
        self.cur.execute("SELECT relname, relkind FROM pg_class WHERE relnamespace='public'::regnamespace "
                         "AND relname LIKE '%rag%' ORDER BY 1")
        return self.cur.fetchall()

    def _count(self, table):
        self.cur.execute(f"SELECT count(*) FROM {table}")
        return self.cur.fetchone()[0]

    def test_up_renames_table_and_every_index_and_keeps_the_rows(self):
        self._legacy_table()
        before = self._names()
        self.assertEqual(len([n for n, k in before if k == "i"]), 11)   # pkey + 7 baseline + 3 service
        self.cur.execute(UP)
        after = self._names()
        self.assertEqual(after, [(n.replace(OLD, NEW), k) for n, k in before])
        self.assertEqual(self._count(NEW), 3)
        self.cur.execute("SELECT conname FROM pg_constraint WHERE conrelid='eri_rag'::regclass")
        self.assertEqual([r[0] for r in self.cur.fetchall()], ["eri_rag_pkey"])
        self.assertFalse([n for n, _ in after if OLD in n])

    def test_up_is_idempotent_and_down_restores_the_exact_names(self):
        self._legacy_table()
        before = self._names()
        self.cur.execute(UP)
        self.cur.execute(UP)
        self.cur.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY, applied_at timestamptz "
                         "DEFAULT now(), checksum text)")
        self.cur.execute("INSERT INTO schema_migrations (version, checksum) VALUES ('0026_rename_rag_table', 'x')")
        self.cur.execute(DOWN)
        self.assertEqual(self._names(), before)
        self.assertEqual(self._count(OLD), 3)
        self.cur.execute("SELECT count(*) FROM schema_migrations")
        self.assertEqual(self.cur.fetchone()[0], 0)

    def test_an_empty_table_created_early_by_the_service_is_dropped(self):
        self._legacy_table(rows=3)
        self._legacy_table(rows=0, table=NEW)             # eri_rag created first, empty
        self.cur.execute(UP)
        self.assertEqual(self._count(NEW), 3)
        self.assertFalse([n for n, _ in self._names() if OLD in n])

    def test_an_empty_old_table_is_dropped_when_the_new_one_has_the_data(self):
        self._legacy_table(rows=0)
        self._legacy_table(rows=2, table=NEW)
        self.cur.execute(UP)
        self.assertEqual(self._count(NEW), 2)
        self.assertFalse([n for n, _ in self._names() if OLD in n])

    def test_both_with_rows_stops_and_changes_nothing(self):
        import psycopg2
        self._legacy_table(rows=1)
        self._legacy_table(rows=1, table=NEW)
        before = self._names()
        with self.assertRaises(psycopg2.Error):
            self.cur.execute(UP)
        self.assertEqual(self._names(), before)
        self.assertEqual((self._count(OLD), self._count(NEW)), (1, 1))

    def test_database_without_the_table_is_a_no_op(self):
        self.cur.execute(UP)
        self.cur.execute(DOWN.replace("DELETE FROM schema_migrations", "SELECT 1 -- "))
        self.assertEqual(self._names(), [])


if __name__ == "__main__":
    unittest.main()
