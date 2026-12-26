# SPDX-License-Identifier: MPL-2.0
"""The manual lot matches of a sale (docs/dev/eri-finance-settings.md 3.2.1) on a REAL Postgres. Skipped unless `BOOKS_TEST_PG_DSN` points at a throw-away
database owned by a NON-superuser role (never a real one): the schema applies twice, matches round-trip, a pair is revived not duplicated, the two caps
hold under CONCURRENT matches (advisory locks plus the caps inside the one statement), one person never reads another's, the rollback drops only this
table. CI runs it on a scratch Postgres (tests-realdb/run_finance_live.py)."""
import asyncio
import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

DSN = os.environ.get("BOOKS_TEST_PG_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="BOOKS_TEST_PG_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None
NATIVE = Path(__file__).resolve().parent.parent / "finance_agent" / "native"
D = Decimal


def run(c):
    return asyncio.run(c)


def test_schema_twice_caps_concurrency_isolation_and_rollback():
    from finance_agent.native.portfolio.matching import LotMatch, OverMatched
    from finance_agent.native.portfolio.store import PgPortfolioStore
    from finance_agent.native.store import PgStore
    run(PgStore(DSN).ensure_schema())                                  # the base schema first: the portfolio one references it
    s = PgPortfolioStore(DSN)
    for _ in range(2):
        run(s.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("TRUNCATE finance.sale_lot_match RESTART IDENTITY")
        c.execute("DELETE FROM finance.portfolio_account")
        c.execute("DELETE FROM finance.account WHERE id IN ('m-brk', 'n-brk')")
        c.execute("INSERT INTO finance.account (id, person, name, kind) VALUES ('m-brk', 'alice', 'Broker', 'investment'), ('n-brk', 'bob', 'Other', 'investment')")
        c.execute("INSERT INTO finance.portfolio_account (account_id, person) VALUES ('m-brk', 'alice'), ('n-brk', 'bob')")

    def mt(sell="S1", lot="B1", units="6", person="alice", account="m-brk", opened=date(2026, 1, 5)):
        return LotMatch(0, person, account, sell, lot, opened, D(units), date(2026, 4, 10))

    async def go():
        a = await s.match_lot("alice", mt(), D("10"), D("10"))
        assert a.id and a.units == D("6") and a.state == "confirmed" and a.decided_by == "person" and a.sale_day == date(2026, 4, 10)
        assert (await s.match_lot("alice", mt(), D("10"), D("10"))).id == a.id                          # the same pair is one row
        assert (await s.account("alice", "m-brk")).dirty_from == date(2026, 4, 10)
        with pytest.raises(OverMatched):
            await s.match_lot("alice", mt(lot="B2", units="5"), D("10"), D("10"))                       # 6 + 5 > the sale's 10
        await s.match_lot("alice", mt(lot="B2", units="4"), D("10"), D("10"))
        with pytest.raises(OverMatched):
            await s.match_lot("alice", mt(sell="S2", units="5"), D("10"), D("10"))                      # B1: 6 + 5 > 10
        u = await s.undo_match("alice", a.id)
        assert u.state == "undone"
        await s.match_lot("alice", mt(sell="S2", units="10"), D("10"), D("10"))                         # undoing freed the room
        assert await s.lot_matches("bob") == [] and await s.undo_match("bob", a.id) is None
        # a match on somebody else's account is refused by the statement itself
        with pytest.raises(Exception):
            await s.match_lot("bob", mt(person="bob", account="m-brk"), D("10"), D("10"))
        # concurrency: eight matches of 7 units of eight different lots on ONE sale of 50 units: exactly seven fit, never more
        res = await asyncio.gather(*[s.match_lot("alice", mt(sell="C1", lot=f"L{i}", units="7"), D("50"), D("10")) for i in range(8)], return_exceptions=True)
        assert len([r for r in res if not isinstance(r, Exception)]) == 7 and all(isinstance(r, OverMatched) for r in res if isinstance(r, Exception))
        assert sum(x.units for x in await s.lot_matches("alice", None, ("confirmed",)) if x.sell_root == "C1") == 49
        # the same lot from several sales concurrently: its cap holds too
        res = await asyncio.gather(*[s.match_lot("alice", mt(sell=f"E{i}", lot="LOT", units="4"), D("10"), D("10")) for i in range(5)], return_exceptions=True)
        assert len([r for r in res if not isinstance(r, Exception)]) == 2                               # 2 x 4 = 8; a third would make 12 > 10
    run(go())
    with psycopg.connect(DSN) as c:
        c.execute((NATIVE / "schema_portfolio_match_rollback.sql").read_text())
        assert c.execute("SELECT to_regclass('finance.sale_lot_match')").fetchone()[0] is None
        assert c.execute("SELECT to_regclass('finance.portfolio_account')").fetchone()[0] is not None     # only this table went
    run(s.ensure_schema())
