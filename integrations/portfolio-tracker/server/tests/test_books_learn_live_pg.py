# SPDX-License-Identifier: MPL-2.0
"""The learning audit (`finance.category_auto`) on a REAL Postgres. Skipped unless `BOOKS_TEST_PG_DSN` points at a throw-away database owned by a
NON-superuser role: the schema applies twice next to slice B, rows are per person and replaced by the next application, the state moves
applied -> confirmed | undone, and the rollback drops only this table."""
import asyncio
import os
from pathlib import Path

import pytest

DSN = os.environ.get("BOOKS_TEST_PG_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="BOOKS_TEST_PG_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None
NATIVE = Path(__file__).resolve().parent.parent / "finance_agent" / "native"


def run(c):
    return asyncio.run(c)


def test_auto_rows_round_trip_isolation_and_rollback():
    from finance_agent.books.store_b import PgCategories
    s = PgCategories(DSN)
    for _ in range(2):
        run(s.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("TRUNCATE finance.category_auto")

    async def go():
        assert await s.auto_row("alice", "aaaaaaaaaaaa") is None
        await s.auto_put("alice", "aaaaaaaaaaaa", "Groceries", 0.97, "5 of 5 earlier corrections")
        await s.auto_put("alice", "bbbbbbbbbbbb", "Eating out", 0.96, "5 of 5")
        await s.auto_put("bob", "aaaaaaaaaaaa", "Fuel", 0.99, "")
        assert {r["tx_id"] for r in await s.autos("alice")} == {"aaaaaaaaaaaa", "bbbbbbbbbbbb"}
        row = await s.auto_row("alice", "aaaaaaaaaaaa")
        assert (row["category"], row["state"]) == ("Groceries", "applied") and abs(row["confidence"] - 0.97) < 1e-9
        await s.auto_set_state("alice", "aaaaaaaaaaaa", "undone")
        await s.auto_set_state("alice", "bbbbbbbbbbbb", "confirmed")
        assert await s.autos("alice") == [] and [r["tx_id"] for r in await s.autos("alice", "undone")] == ["aaaaaaaaaaaa"]
        await s.auto_put("alice", "aaaaaaaaaaaa", "Gifts", 0.95, "again")                  # a new application replaces the row and re-opens it
        assert (await s.auto_row("alice", "aaaaaaaaaaaa"))["state"] == "applied"
        assert (await s.auto_row("bob", "aaaaaaaaaaaa"))["category"] == "Fuel"            # bob's row is his own
    run(go())
    with psycopg.connect(DSN) as c:
        c.execute((NATIVE / "schema_books_learn_rollback.sql").read_text())
        assert c.execute("SELECT to_regclass('finance.category_auto')").fetchone()[0] is None
        assert c.execute("SELECT to_regclass('finance.category')").fetchone()[0] is not None     # slice B is untouched
    run(s.ensure_schema())
