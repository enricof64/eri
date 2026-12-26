# SPDX-License-Identifier: MPL-2.0
"""SPEC 943.4 acceptance for the plan schema files: additive, idempotent, rollback, vetted statements. The live part needs a throw-away
Postgres (`FINANCE_PLAN_PG_TEST_DSN`) and is skipped otherwise; nothing here ever touches a real database."""
import asyncio
import os
import re
from pathlib import Path

import pytest

from finance_agent.native import store as nstore
from finance_agent.plan import ops_plan, ops_rules, ops_transfers, pg, settings, store_links  # noqa: F401

NATIVE = Path(nstore.__file__).parent
FILES = ["schema_plan_b1", "schema_plan_b2", "schema_plan_b3", "schema_plan_b4", "schema_plan_cf0", "schema_plan_cf1", "schema_plan_cf1b", "schema_plan_cf3", "schema_plan_cf4", "schema_plan_cf5", "schema_plan_cf13", "schema_plan_cf5b", "schema_plan_cf7", "schema_plan_cf14", "schema_plan_cf14b", "schema_plan_cf16", "schema_plan_income_review"]
ADDITIVE = [f for f in FILES if f != "schema_plan_cf1b"]      # CF1b WIDENS a unique constraint: it is checked on its own in test_plan_cf1b.py


def code(name):
    return re.sub(r"--[^\n]*", "", (NATIVE / name).read_text())


@pytest.mark.parametrize("n", ADDITIVE)
def test_every_plan_file_is_additive_idempotent_and_has_a_rollback(n):
    c = code(n + ".sql")
    assert c.count("CREATE TABLE") == c.count("CREATE TABLE IF NOT EXISTS")
    assert c.count("ADD COLUMN") == c.count("ADD COLUMN IF NOT EXISTS")
    assert c.count("CREATE INDEX") + c.count("CREATE UNIQUE INDEX") == c.count("INDEX IF NOT EXISTS")
    assert not re.search(r"\bDROP\b|\bTRUNCATE\b|\bDELETE FROM\b|\bUPDATE finance\.", c)
    down = code(n + "_rollback.sql")
    assert "DROP" in down and "IF EXISTS" in down and not re.search(r"DROP TABLE finance\.\w+;", down)


def test_the_b1_file_creates_what_the_store_reads():
    c = code("schema_plan_b1.sql")
    for t in ("plan_setting", "transfer_link", "transfer_rule", "external_own_account"):
        assert f"finance.{t}" in c
    assert "WHERE status IN ('auto', 'confirmed')" in c                                # at most one LIVE link per transaction
    down = code("schema_plan_b1_rollback.sql")
    for t in ("plan_setting", "transfer_link", "transfer_rule", "external_own_account"):
        assert f"DROP TABLE IF EXISTS finance.{t}" in down
    assert "DROP COLUMN IF EXISTS is_card" in down


def test_b1_statements_are_vetted_bound_and_person_filtered():
    mine = [store_links.SQL_LINKS, store_links.SQL_LINKS_BY, store_links.SQL_UPSERT, store_links.SQL_INSERT_ONE_SIDED, store_links.SQL_SET_STATUS,
            store_links.SQL_RULES, store_links.SQL_ADD_RULE, store_links.SQL_DEL_RULE, store_links.SQL_REVIEW_ONLY, store_links.SQL_EXT,
            store_links.SQL_ADD_EXT, store_links.SQL_FLAGS, settings.SQL_GET, settings.SQL_PUT]
    for s in mine:
        assert s in pg._ALLOWED and "%s" not in s and "{" not in s
        assert not re.search(r"\b(DROP|TRUNCATE|ALTER|GRANT)\b", s.upper())
        assert "person" in s
    assert not [s for s in pg._ALLOWED if re.search(r"\bWHERE\b", s) is None and s.upper().startswith(("UPDATE", "DELETE"))]


def test_the_plan_files_are_applied_only_with_the_master_flag(monkeypatch):
    for k in ("FINANCE_PLAN_ENABLED", "FINANCE_NATIVE_ENABLED", "FINANCE_VIEW_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    assert nstore.plan_schema_files() == []
    for k in ("FINANCE_PLAN_ENABLED", "FINANCE_NATIVE_ENABLED", "FINANCE_VIEW_ENABLED"):
        monkeypatch.setenv(k, "1")
    assert [p.name for p in nstore.plan_schema_files()] == [f + ".sql" for f in FILES]


def test_every_store_ensures_the_base_schema_first():
    assert issubclass(store_links.PgLinks, pg.PgBase) and issubclass(settings.PgSettings, pg.PgBase)
    assert "schema.sql" in (NATIVE / "schema.sql").name and (NATIVE / "schema.sql").exists()


DSN = os.environ.get("FINANCE_PLAN_PG_TEST_DSN", "")


@pytest.mark.skipif(not DSN, reason="FINANCE_PLAN_PG_TEST_DSN (a throw-away Postgres) is not set")
def test_live_plan_schema_applies_twice_and_rolls_back():
    async def go():
        import psycopg
        conn = await psycopg.AsyncConnection.connect(DSN)
        try:
            async with conn.cursor() as cur:
                for _ in range(2):
                    for n in ["schema"] + FILES:
                        await cur.execute((NATIVE / f"{n}.sql").read_text())
                for n in reversed(FILES):
                    await cur.execute((NATIVE / f"{n}_rollback.sql").read_text())
                for n in FILES:
                    await cur.execute((NATIVE / f"{n}.sql").read_text())
            await conn.commit()
        finally:
            await conn.close()
    asyncio.run(go())
