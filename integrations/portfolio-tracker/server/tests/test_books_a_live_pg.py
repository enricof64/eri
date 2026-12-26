# SPDX-License-Identifier: MPL-2.0
"""Books slice A on a REAL Postgres. Skipped unless `BOOKS_TEST_PG_DSN` points at a throw-away database owned by a NON-superuser role (never a real
one): the schema applies twice, allocations round-trip, partial allocations share one outflow, the two caps hold under CONCURRENT allocations (advisory
locks: they cannot both pass), one person never reads another's rows, the account flags are edited only for the owner, the rollback drops only this
slice. CI runs it on a scratch Postgres (tests-realdb/run_finance_live.py)."""
import asyncio
import os
from datetime import date
from pathlib import Path

import pytest

DSN = os.environ.get("BOOKS_TEST_PG_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="BOOKS_TEST_PG_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None
NATIVE = Path(__file__).resolve().parent.parent / "finance_agent" / "native"


def run(c):
    return asyncio.run(c)


def test_schema_twice_allocations_caps_concurrency_isolation_flags_and_rollback():
    from finance_agent.books.store_a import OverAllocated, PgSecurity, SecLink
    s = PgSecurity(DSN)
    for _ in range(2):
        run(s.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("TRUNCATE finance.security_allocation RESTART IDENTITY")
        c.execute("DELETE FROM finance.account")
        c.execute("INSERT INTO finance.account (id, person, name) VALUES ('a-bank', 'alice', 'Current'), ('b-bank', 'bob', 'Other')")

    def al(act="act-1", out="aaaaaaaaaaaa", amt=30000, person="alice", state="confirmed"):
        return SecLink(0, person, act, "a-brk", out, "a-bank", date(2026, 12, 9), amt, 50000, "EUR", act, state)

    async def go():
        a = await s.allocate("alice", al(), 50000, 40000)
        assert a.id and a.amount_cents == 30000 and a.currency == "EUR" and a.out_day == date(2026, 12, 9) and a.state == "confirmed"
        assert (await s.allocate("alice", al(), 50000, 40000)).id == a.id                     # the same pair is one row
        await s.allocate("alice", al(act="act-2", amt=20000), 50000, 40000)                  # a second purchase shares the outflow: 30000 + 20000
        with pytest.raises(OverAllocated):
            await s.allocate("alice", al(act="act-3", amt=1), 50000, 40000)                  # the outflow is fully allocated
        with pytest.raises(OverAllocated):
            await s.allocate("alice", al(out="bbbbbbbbbbbb", amt=10001), 50000, 40000)       # act-1 would hold 40001 > cap 40000
        await s.allocate("alice", al(out="bbbbbbbbbbbb", amt=10000), 50000, 40000)           # a second outflow funds act-1 up to the cap
        un = await s.save("alice", al(state="undone"))
        assert un.id == a.id and un.state == "undone"
        await s.allocate("alice", al(act="act-3", amt=30000), 50000, 40000)                  # undoing freed the room
        assert await s.links("bob") == []
        assert await s.rev("alice", "act-2", "aaaaaaaaaaaa") != await s.rev("bob", "act-2", "aaaaaaaaaaaa")
        # concurrency: eight allocations of 7000 on a fresh outflow of 50000: exactly seven fit, never more
        res = await asyncio.gather(*[s.allocate("alice", al(act=f"c-{i}", out="cccccccccccc", amt=7000), 50000, 40000) for i in range(8)], return_exceptions=True)
        ok = [r for r in res if not isinstance(r, Exception)]
        assert len(ok) == 7 and all(isinstance(r, OverAllocated) for r in res if isinstance(r, Exception))
        assert sum(x.amount_cents for x in await s.links("alice", ("confirmed",)) if x.out_tx == "cccccccccccc") == 49000
        # the same purchase from several outflows concurrently: its cap holds too
        res = await asyncio.gather(*[s.allocate("alice", al(act="d-1", out=f"{i:012x}", amt=15000), 50000, 40000) for i in range(5)], return_exceptions=True)
        assert len([r for r in res if not isinstance(r, Exception)]) == 2                    # 2 x 15000 = 30000; a third would make 45000 > 40000
        assert await s.set_flags("alice", "a-bank", True, "reserve") is True
        assert await s.set_flags("bob", "a-bank", True, "reserve") is False                 # not bob's account
        assert await s.set_flags("alice", "a-bank", None, "") is True
        assert (await s.account_flags("alice"))["a-bank"] == (True, "") and "a-bank" not in await s.account_flags("bob")

    run(go())
    with psycopg.connect(DSN) as c:
        c.execute((NATIVE / "schema_books_a_rollback.sql").read_text())
        assert c.execute("SELECT to_regclass('finance.security_allocation')").fetchone()[0] is None
        assert c.execute("SELECT to_regclass('finance.account')").fetchone()[0] is not None
    run(s.ensure_schema())
