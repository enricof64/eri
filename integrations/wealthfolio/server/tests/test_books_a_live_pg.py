# SPDX-License-Identifier: MPL-2.0
"""Books slice A on a REAL Postgres. Skipped unless `BOOKS_TEST_PG_DSN` points at a throw-away database owned by a NON-superuser role
(never a real one): the schema applies twice, the security link round-trips, a second live link on the same purchase or outflow is refused
by the partial unique indexes, one person never reads another's rows, the account flags are edited only for the owner, and the rollback
drops only this slice. No CI job provides a database."""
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


def test_schema_twice_roundtrip_unique_indexes_isolation_flags_and_rollback():
    from finance_agent.books.store_a import PgSecurity, SecLink
    from finance_agent.native.store import StoreError
    s = PgSecurity(DSN)
    for _ in range(2):
        run(s.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("TRUNCATE finance.security_link RESTART IDENTITY")
        c.execute("DELETE FROM finance.account")
        c.execute("INSERT INTO finance.account (id, person, name) VALUES ('a-bank', 'alice', 'Current'), ('b-bank', 'bob', 'Other')")

    def link(person="alice", act="act-1", out="aaaaaaaaaaaa", state="confirmed"):
        return SecLink(0, person, act, "a-brk", out, "a-bank", date(2026, 12, 9), 50250, 50000, 100, 250, None, state)

    async def go():
        a = await s.save("alice", link())
        assert a.id and a.state == "confirmed" and a.out_day == date(2026, 12, 9) and a.fee_after_cents == 250
        again = await s.save("alice", link())                                      # the same pair is one row
        assert again.id == a.id and len(await s.links("alice")) == 1
        with pytest.raises(StoreError):                                            # the same purchase, another outflow
            await s.save("alice", link(out="bbbbbbbbbbbb"))
        with pytest.raises(StoreError):                                            # the same outflow, another purchase
            await s.save("alice", link(act="act-2"))
        undone = await s.save("alice", link(state="undone"))
        assert undone.id == a.id and [x.state for x in await s.links("alice")] == ["undone"]
        await s.save("alice", link(act="act-2", out="bbbbbbbbbbbb"))                # an undone pair frees both sides
        assert [x.state for x in await s.links("alice", ("confirmed",))] == ["confirmed"]
        assert await s.links("bob") == []                                           # another person reads nothing
        assert await s.rev("alice", "act-2", "bbbbbbbbbbbb") != await s.rev("alice", "act-1", "aaaaaaaaaaaa")
        assert await s.set_flags("alice", "a-bank", True, "reserve") is True
        assert await s.set_flags("bob", "a-bank", True, "reserve") is False         # not bob's account
        assert await s.set_flags("alice", "a-bank", None, "") is True               # back to the default role, the card flag stays
        assert (await s.account_flags("alice"))["a-bank"] == (True, "")
        assert "a-bank" not in await s.account_flags("bob")

    run(go())
    with psycopg.connect(DSN) as c:
        c.execute((NATIVE / "schema_books_a_rollback.sql").read_text())
        assert c.execute("SELECT to_regclass('finance.security_link')").fetchone()[0] is None
        assert c.execute("SELECT to_regclass('finance.account')").fetchone()[0] is not None          # nothing else is touched
    run(s.ensure_schema())                                                          # and it applies again after a rollback
