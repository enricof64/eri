# SPDX-License-Identifier: MPL-2.0
"""Books slice B on a REAL Postgres. Skipped unless `BOOKS_TEST_PG_DSN` points at a throw-away database owned by a NON-superuser role: the schema
applies twice, the tree is per person with case-insensitive unique names, runs and the last application per movement round-trip and are replaced,
one person never reads another's rows, and the rollback drops only this slice. CI runs it on a scratch Postgres (tests-realdb/run_finance_live.py)."""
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


def test_schema_twice_tree_runs_matches_isolation_and_rollback():
    from finance_agent.books.store_b import Cat, PgCategories
    from finance_agent.native.store import StoreError
    s = PgCategories(DSN)
    for _ in range(2):
        run(s.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("TRUNCATE finance.category, finance.classification_run, finance.rule_match RESTART IDENTITY")

    async def go():
        await s.put("alice", Cat("House"))
        await s.put("alice", Cat("Utilities", "House", "expense", 1))
        await s.put("bob", Cat("house"))                                                   # the same name is bob's own
        with pytest.raises(StoreError):
            await s.put("alice", Cat("HOUSE"))                                             # names ignore case within a person
        await s.put("alice", Cat("Utilities", "House", "expense", 1, True))                # archive = replace the row
        got = {c.name: c for c in await s.categories("alice")}
        assert set(got) == {"House", "Utilities"} and got["Utilities"].archived and got["Utilities"].parent == "House"
        assert [c.name for c in await s.categories("bob")] == ["house"]
        assert await s.rev("alice", ["House"]) != await s.rev("bob", ["house"])
        assert await s.last_run("alice") is None
        r1 = await s.add_run("alice", "python", 90, 40, 12, 3, 0)
        r2 = await s.add_run("alice", "rust", 30, 10, 4, 1, 1)
        last = await s.last_run("alice")
        assert last.id == r2 > r1 and (last.engine, last.days, last.matched, last.model_calls) == ("rust", 30, 4, 1)
        await s.replace_matches("alice", r1, [("aaaaaaaaaaaa", 1, "Food"), ("bbbbbbbbbbbb", 1, "Food"), ("cccccccccccc", 2, "Fuel")])
        await s.replace_matches("alice", r2, [("aaaaaaaaaaaa", 2, "Fuel")])                # the next run replaces the last application
        assert await s.match_counts("alice") == {1: 1, 2: 2}
        assert await s.match_counts("bob") == {} and await s.last_run("bob") is None
    run(go())
    with psycopg.connect(DSN) as c:
        c.execute((NATIVE / "schema_books_b_rollback.sql").read_text())
        assert c.execute("SELECT to_regclass('finance.category')").fetchone()[0] is None
        assert c.execute("SELECT to_regclass('finance.rule_match')").fetchone()[0] is None
        assert c.execute("SELECT to_regclass('finance.schema_version')").fetchone()[0] is not None
    run(s.ensure_schema())
