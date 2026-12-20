# SPDX-License-Identifier: MPL-2.0
"""Migration 0031: the three eri_rag indexes eri-rag-api's startup used to create alone.

* a new install gets them from the migrations, with the definitions the lifespan writes;
* where the lifespan already built them, the migration adds nothing (no second index);
* where they exist, it takes NO lock on eri_rag (a long ingest transaction must not stall it);
* where one is missing and eri_rag is locked, it skips with a warning instead of queueing.
"""
from __future__ import annotations

import re
import shutil
import threading
import time

import psycopg2
import pytest

import migrate
from conftest import MIGRATIONS_DIR, ROOT, migrate_up

NAMES = ("eri_rag_doc_prefix_idx", "eri_rag_doc_head_idx", "eri_rag_doc_date_idx")
V31 = "0031_rag_lifespan_indexes"

# pg_get_indexdef() of the indexes eri-rag-api's lifespan built on a live database (pg16)
EXPECTED = {
    "eri_rag_doc_prefix_idx": "CREATE INDEX eri_rag_doc_prefix_idx ON public.eri_rag USING btree "
                              "(((payload ->> 'doc_id'::text)) text_pattern_ops)",
    "eri_rag_doc_head_idx": "CREATE INDEX eri_rag_doc_head_idx ON public.eri_rag USING btree "
                            "(((payload ->> 'user_id'::text)), ((payload ->> 'source'::text)), created_at) "
                            "WHERE ((payload ->> 'chunk_index'::text) = '0'::text)",
    "eri_rag_doc_date_idx": "CREATE INDEX eri_rag_doc_date_idx ON public.eri_rag USING btree "
                            "(((payload ->> 'user_id'::text)), ((payload ->> 'doc_date'::text))) "
                            "WHERE ((payload ->> 'chunk_index'::text) = '0'::text)",
}


def _defs(dsn) -> dict:
    c = psycopg2.connect(dsn)
    try:
        cur = c.cursor()
        cur.execute("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'eri_rag'")
        return dict(cur.fetchall())
    finally:
        c.close()


def _lifespan_statements() -> list:
    """The CREATE INDEX statements of the three indexes, as eri-rag-api's lifespan writes them."""
    src = (ROOT / "eri-rag-api" / "server.py").read_text(encoding="utf-8")
    out = []
    for name in NAMES:
        m = re.search(r'cur\.execute\("""(CREATE INDEX IF NOT EXISTS ' + name + r'\b.*?)"""\)', src, re.S)
        assert m, f"{name} is no longer created by the lifespan: update this test and the migration"
        out.append(m.group(1))
    return out


def _migrations_without_0031(tmp_path):
    d = tmp_path / "migrations"
    d.mkdir()
    for p in MIGRATIONS_DIR.iterdir():
        if p.suffix == ".sql" and not p.name.startswith("0031_"):
            shutil.copy(p, d / p.name)
    return d


def _run(dsn, sql, args=()):
    c = psycopg2.connect(dsn)
    try:
        with c, c.cursor() as cur:
            cur.execute(sql, args)
    finally:
        c.close()


def test_new_install_gets_the_three_indexes_with_the_lifespan_definitions(migrated_db):
    defs = _defs(migrated_db)
    for name in NAMES:
        assert defs.get(name) == EXPECTED[name]


def test_after_the_lifespan_the_migration_adds_no_second_index(empty_db, tmp_path):
    assert migrate.main(["--database-url", empty_db, "--migrations-dir", str(_migrations_without_0031(tmp_path))]) == 0
    for stmt in _lifespan_statements():          # what eri-rag-api's startup did on a database before 0031
        _run(empty_db, stmt)
    before = _defs(empty_db)
    assert {n: before[n] for n in NAMES} == EXPECTED
    migrate_up(empty_db)
    assert _defs(empty_db) == before             # same names, same definitions, nothing added


def _hold_eri_rag_lock(dsn, ready: threading.Event, release: threading.Event):
    c = psycopg2.connect(dsn)
    try:
        cur = c.cursor()
        cur.execute("LOCK TABLE eri_rag IN ACCESS EXCLUSIVE MODE")
        ready.set()
        release.wait(30)
        c.rollback()
    finally:
        c.close()


def _apply_0031(dsn, timeout_ms=4000):
    """0031's SQL in a session that gives up after `timeout_ms` (a stall fails the test, never hangs it)."""
    sql = (MIGRATIONS_DIR / f"{V31}.sql").read_text(encoding="utf-8")
    c = psycopg2.connect(dsn, options=f"-c statement_timeout={timeout_ms}")
    try:
        c.notices.clear()
        with c, c.cursor() as cur:
            cur.execute(sql)
        return list(c.notices)
    finally:
        c.close()


def test_existing_indexes_take_no_lock_while_an_ingest_holds_the_table(migrated_db):
    """A plain `CREATE INDEX IF NOT EXISTS` waits for the table lock even when the index exists."""
    ready, release = threading.Event(), threading.Event()
    t = threading.Thread(target=_hold_eri_rag_lock, args=(migrated_db, ready, release))
    t.start()
    try:
        assert ready.wait(10)
        t0 = time.monotonic()
        _apply_0031(migrated_db)
        assert time.monotonic() - t0 < 2.0
    finally:
        release.set()
        t.join()


def test_a_missing_index_on_a_locked_table_is_skipped_with_a_warning(migrated_db):
    _run(migrated_db, "DROP INDEX eri_rag_doc_date_idx")
    ready, release = threading.Event(), threading.Event()
    t = threading.Thread(target=_hold_eri_rag_lock, args=(migrated_db, ready, release))
    t.start()
    try:
        assert ready.wait(10)
        notices = _apply_0031(migrated_db, timeout_ms=15000)      # lock_timeout (5 s) fires first
    finally:
        release.set()
        t.join()
    assert any("eri_rag_doc_date_idx" in n and "locked" in n for n in notices)
    assert "eri_rag_doc_date_idx" not in _defs(migrated_db)
    _apply_0031(migrated_db)                                         # free again: built
    assert _defs(migrated_db)["eri_rag_doc_date_idx"] == EXPECTED["eri_rag_doc_date_idx"]


def test_rollback_drops_the_three_and_the_row(migrated_db):
    down = (ROOT / "packages" / "brain_core" / "db" / "rollback" / f"{V31}.sql").read_text(encoding="utf-8")
    _run(migrated_db, down)
    defs = _defs(migrated_db)
    assert not any(n in defs for n in NAMES)
    c = psycopg2.connect(migrated_db)
    try:
        cur = c.cursor()
        cur.execute("SELECT count(*) FROM schema_migrations WHERE version = %s", (V31,))
        assert cur.fetchone()[0] == 0
    finally:
        c.close()
    migrate_up(migrated_db)
    assert {n: _defs(migrated_db)[n] for n in NAMES} == EXPECTED


@pytest.mark.parametrize("name", NAMES)
def test_the_big_table_guard_names_the_index(name):
    """Above ~50k rows a missing index is NOT built inside the migration (it would block writes)."""
    sql = (MIGRATIONS_DIR / f"{V31}.sql").read_text(encoding="utf-8")
    assert "big_table CONSTANT bigint := 50000" in sql and name in sql and "CONCURRENTLY" in sql
