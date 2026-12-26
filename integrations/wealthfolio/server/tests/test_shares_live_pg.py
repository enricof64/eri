# SPDX-License-Identifier: MPL-2.0
"""Shared ownership on a REAL Postgres. Skipped unless `SHARES_TEST_PG_DSN` points at a throw-away database (never a real one): the schema applies twice,
the store round-trips a whole item, a refused change leaves nothing behind, two concurrent proposals cannot both pass the 100% check (the row lock),
a non-party reads nothing, departure and the rollback work. CI runs it on a scratch Postgres (tests-realdb/run_finance_live.py)."""
import asyncio
import os
from datetime import date
from fractions import Fraction as F
from pathlib import Path

import pytest

DSN = os.environ.get("SHARES_TEST_PG_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="SHARES_TEST_PG_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None

T0 = date(2026, 12, 1)


def run(c):
    return asyncio.run(c)


def test_schema_twice_roundtrip_lock_authz_departure_and_rollback():
    from finance_agent.shares import machine
    from finance_agent.shares.model import CAPACITY, NOT_FOUND, ShareError
    from finance_agent.shares.store import PgShares
    s = PgShares(DSN)
    for _ in range(2):
        run(s.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("TRUNCATE finance.shared_item, finance.shared_audit CASCADE")

    async def go():
        b = machine.create_item("alice", "si_pg1", "liability", "Family mortgage", "EUR", T0, percent=F(50))
        await s.create("alice", b)
        await s.create("alice", b)                                                          # idempotent on the id
        with pytest.raises(ShareError, match=NOT_FOUND):
            await s.create("mallory", b)                                                    # somebody else's id is not found
        await s.mutate("alice", "si_pg1", lambda x: machine.propose(x, "alice", T0, T0, person="bob", percent=F("33.3333"), share_id="sh_bob"))
        await s.mutate("bob", "si_pg1", lambda x: machine.respond(x, "bob", "sh_bob", True, T0))
        await s.mutate("alice", "si_pg1", lambda x: machine.add_value(x, "alice", T0, 20000000, T0))
        await s.mutate("alice", "si_pg1", lambda x: machine.add_flow(x, "alice", "fl_1", T0, "repayment", 100001, T0))
        got = await s.bundle("bob", "si_pg1")
        assert sorted((x.person, x.state, x.percent) for x in got.shares) == [("alice", "accepted", F(50)), ("bob", "accepted", F("33.3333"))]
        assert got.values[0].cents == 20000000 and got.flows[0].parts == {"p:alice": 50000, "p:bob": 33334, "unlisted": 16667}
        assert sum(got.flows[0].parts.values()) == 100001
        assert [a.action for a in got.audit] == ["item_create", "share_proposed", "share_accepted", "value_add", "flow_add"]
        assert await s.bundle("carol", "si_pg1") is None and await s.bundles("carol") == []        # a stranger reads nothing

        with pytest.raises(ShareError, match=CAPACITY):                                      # a refused change leaves nothing behind
            await s.mutate("alice", "si_pg1", lambda x: machine.propose(x, "alice", T0, T0, label="x", percent=F(17)))
        assert len((await s.bundle("alice", "si_pg1")).shares) == 2

        async def add(label):
            try:
                await s.mutate("alice", "si_pg1", lambda x: machine.propose(x, "alice", T0, T0, label=label, percent=F(10)))
                return True
            except ShareError:
                return False
        r = await asyncio.gather(*[add("a%d" % i) for i in range(4)])                       # 50 + 33.3333 + 10 + 6.6667 free: exactly one 10 fits... then none
        assert sum(r) == 1
        assert sum(x.percent for x in (await s.bundle("alice", "si_pg1")).shares if x.state in ("accepted", "asserted")) <= 100

        await s.mutate("bob", "si_pg1", lambda x: machine.link_local(x, "bob", "sh_bob", "account", "bob-loan", T0))
        assert await s.ref_taken("bob", "account", "bob-loan") and not await s.ref_taken("bob", "account", "bob-loan", "sh_bob")
        assert await s.person_left("bob", T0) == 1
        left = (await s.bundle("alice", "si_pg1")).shares
        assert next(x for x in left if x.id == "sh_bob").state == "left" and next(x for x in left if x.id == "sh_bob").person is None
        assert await s.bundle("bob", "si_pg1") is None
        assert await s.rev("alice", "si_pg1") != "none"

    run(go())
    with psycopg.connect(DSN) as c:
        c.execute((Path(__file__).resolve().parent.parent / "finance_agent" / "native" / "schema_shares_rollback.sql").read_text())
        assert c.execute("SELECT to_regclass('finance.shared_item')").fetchone()[0] is None
        assert c.execute("SELECT to_regclass('finance.schema_version')").fetchone()[0] is not None             # no other table is touched
    run(s.ensure_schema())                                                                       # and it applies again after a rollback
