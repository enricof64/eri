# SPDX-License-Identifier: MPL-2.0
"""Books slice C on a REAL Postgres. Skipped unless `BOOKS_TEST_PG_DSN` points at a throw-away database owned by a NON-superuser role: the schema applies
twice, a change closes the previous row and opens the next (history kept), the same-day change replaces in place, two concurrent changes leave exactly one
open row, one holder never reads the other's rows, a reset closes without deleting history, and the rollback drops only this slice."""
import asyncio
import os
from datetime import date
from fractions import Fraction as F
from pathlib import Path

import pytest

DSN = os.environ.get("BOOKS_TEST_PG_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="BOOKS_TEST_PG_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None
NATIVE = Path(__file__).resolve().parent.parent / "finance_agent" / "native"


def run(c):
    return asyncio.run(c)


def test_schema_twice_history_concurrency_isolation_reset_and_rollback():
    from finance_agent.books.store_c import PgAttribution
    from finance_agent.native.store import StoreError
    s = PgAttribution(DSN)
    for _ in range(2):
        run(s.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("TRUNCATE finance.attribution_param RESTART IDENTITY")

    async def go():
        a = await s.set("alice", "j", "", F("61.2345"), date(2026, 12, 1))
        assert a.percent == F("61.2345") and a.valid_to is None
        b = await s.set("alice", "j", "", F(55), date(2026, 12, 20))
        rows = await s.rows("alice", "j")
        assert [(r.percent, r.valid_from, r.valid_to) for r in rows] == [(F("61.2345"), date(2026, 12, 1), date(2026, 12, 20)), (F(55), date(2026, 12, 20), None)]
        assert rows[0].superseded_by == b.id
        await s.set("alice", "j", "", F(40), date(2026, 12, 20))                          # the same day: replaced in place
        assert [r.percent for r in await s.rows("alice", "j")] == [F("61.2345"), F(40)]
        with pytest.raises(StoreError, match="before"):
            await s.set("alice", "j", "", F(70), date(2026, 12, 10))
        await s.set("alice", "j", "Groceries", F(20), date(2026, 12, 5))                  # a category row is its own key
        assert len(await s.rows("alice", "j")) == 3
        assert await s.rows("bob", "j") == [] and await s.rows("bob") == []                # the other holder reads nothing of it
        await s.set("bob", "j", "", F(70), date(2026, 12, 1))
        assert [r.percent for r in await s.rows("bob")] == [F(70)] and len(await s.rows("alice")) == 3
        # two concurrent changes on the same key: both succeed in turn and exactly one row stays open
        await asyncio.gather(*[s.set("alice", "j", "", F(10 + i), date(2026, 12, 22)) for i in range(4)])
        opens = [r for r in await s.rows("alice", "j") if r.category == "" and r.valid_to is None]
        assert len(opens) == 1 and opens[0].valid_from == date(2026, 12, 22)
        assert await s.reset("alice", "j", "", date(2026, 12, 25)) is True and await s.reset("alice", "j", "", date(2026, 12, 25)) is False
        hist = [r for r in await s.rows("alice", "j") if r.category == ""]
        assert all(r.valid_to is not None for r in hist) and hist[-1].valid_to == date(2026, 12, 25)      # closed, never deleted
        assert await s.reset("alice", "j", "Groceries", date(2026, 12, 1)) is True                        # it never took effect before that day: gone
        assert not [r for r in await s.rows("alice", "j") if r.category == "Groceries"]
        assert await s.rev("alice", "j") != await s.rev("bob", "j")
    run(go())
    with psycopg.connect(DSN) as c:
        with pytest.raises(Exception):
            c.execute("INSERT INTO finance.attribution_param (person, account_id, percent, valid_from) VALUES ('x', 'j', 101, '2026-12-01')")
    with psycopg.connect(DSN) as c:
        c.execute((NATIVE / "schema_books_c_rollback.sql").read_text())
        assert c.execute("SELECT to_regclass('finance.attribution_param')").fetchone()[0] is None
        assert c.execute("SELECT to_regclass('finance.schema_version')").fetchone()[0] is not None
    run(s.ensure_schema())
