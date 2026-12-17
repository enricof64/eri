# SPDX-License-Identifier: MPL-2.0
"""SPEC 922.2: the schema file (additive, idempotent, rollback, applied only by the assets store), vetted statements, person filtering.
The live part needs a throw-away Postgres (`FINANCE_PLAN_PG_TEST_DSN`, the same variable as the plan schema test) and is skipped otherwise."""
import asyncio
import os
import re
from datetime import date
from pathlib import Path

import pytest
from assets_support import run

from finance_agent.assets import store as S
from finance_agent.assets.model import AssetRec, Link, Owner, Valuation
from finance_agent.native import store as nstore
from finance_agent.native.store import StoreError
from finance_agent.plan import pg

NATIVE = Path(nstore.__file__).parent


def code(name):
    return re.sub(r"--[^\n]*", "", (NATIVE / name).read_text())


def test_the_schema_file_is_additive_idempotent_and_has_a_rollback():
    c = code("schema_assets.sql")
    assert c.count("CREATE TABLE") == c.count("CREATE TABLE IF NOT EXISTS") >= 8
    assert c.count("CREATE INDEX") + c.count("CREATE UNIQUE INDEX") == c.count("INDEX IF NOT EXISTS")
    assert not re.search(r"\bDROP\b|\bTRUNCATE\b|\bDELETE FROM\b|\bUPDATE finance\.|\bALTER\b", c)
    down = code("schema_assets_rollback.sql")
    for t in ("asset", "asset_owner", "asset_valuation", "liability_terms", "asset_link", "asset_rule", "valuation_setting", "valuation_audit"):
        assert f"DROP TABLE IF EXISTS finance.{t};" in down and f"finance.{t}" in c
    assert "version = 922" in down and "(922)" in c
    assert "REFERENCES finance.account" not in c                              # a wrapper liability is not an account row
    assert "one" in c.lower() or "asset_link_tx_one" in c


def test_the_flag_off_ensure_schema_runs_exactly_what_it_always_ran():
    """The assets file is applied by its OWN store only: `PgStore.ensure_schema` and the plan/portfolio lists never name it."""
    assert "schema_assets" not in [p.name.rsplit(".", 1)[0] for p in nstore.plan_schema_files()] and "assets" not in nstore.PgStore.ensure_schema.__code__.co_names
    assert S.PgAssets.schema_files == ("schema_assets.sql",)


def test_every_statement_is_vetted_bound_and_filtered_by_the_caller():
    mine = [v for k, v in vars(S).items() if k.startswith("SQL_") and isinstance(v, str)]
    assert len(mine) >= 20
    for s in mine:
        assert s in pg._ALLOWED and "%s" not in s and "{" not in s
        assert not re.search(r"\b(DROP|TRUNCATE|ALTER|GRANT)\b", s.upper())
        assert s.upper().startswith("INSERT") or "WHERE" in s
        if s.startswith(("SELECT", "UPDATE", "DELETE")) or "RETURNING" in s:
            assert "person" in s or s is S.SQL_S_RES or s is S.SQL_AUDIT, s[:60]


def rec(i, owners=("alice",), scope=None):
    return AssetRec(i, scope or ("person:" + owners[0] if len(owners) == 1 else "joint:" + "+".join(owners)), owners[0], "Thing " + i, "other", "EUR",
                    owners=tuple(Owner(o, 100 / len(owners)) for o in owners))


def test_one_person_never_reads_another_persons_rows():
    s = S.MemoryAssets()
    run(s.save_asset("alice", rec("a1")))
    run(s.save_asset("bob", rec("b1", ("bob",))))
    run(s.save_asset("alice", rec("j1", ("alice", "bob"))))
    run(s.add_valuation("alice", Valuation("a1", date(2026, 1, 1), 5.0, "EUR")))
    run(s.add_link("alice", Link("project", "p1", "a1")))
    assert [a.id for a in run(s.assets("bob"))] == ["b1", "j1"] and [a.id for a in run(s.assets("alice"))] == ["a1", "j1"]
    assert run(s.valuations("bob", "a1")) == [] and run(s.links("bob")) == [] and run(s.asset("bob", "a1")) is None
    with pytest.raises(StoreError):
        run(s.add_valuation("bob", Valuation("a1", date(2026, 1, 1), 1.0, "EUR")))
    with pytest.raises(StoreError):
        run(s.save_asset("bob", rec("a1", ("bob",))))                 # cannot overwrite somebody else's id
    assert run(s.delete_asset("bob", "a1")) is False and run(s.asset("alice", "a1")) is not None
    assert run(s.delete_asset("alice", "a1")) is True and run(s.links("alice")) == []


def test_valuations_are_append_only_except_accepting_a_pending_one():
    s = S.MemoryAssets()
    run(s.save_asset("alice", rec("a1")))
    v = run(s.add_valuation("alice", Valuation("a1", date(2026, 1, 1), 5.0, "EUR", "provider:x", "estimate", False)))
    assert run(s.accept_valuation("bob", "a1", v.id)) is False
    assert run(s.accept_valuation("alice", "a1", v.id)) is True and run(s.valuations("alice", "a1"))[0].accepted
    assert run(s.drop_pending("alice", "a1", v.id)) is False                       # an accepted value is history: it cannot be dropped
    assert not hasattr(s, "update_valuation") and not hasattr(s, "delete_valuation")


DSN = os.environ.get("FINANCE_PLAN_PG_TEST_DSN", "")


@pytest.mark.skipif(not DSN, reason="FINANCE_PLAN_PG_TEST_DSN (a throw-away Postgres) is not set")
def test_live_assets_schema_applies_twice_rolls_back_and_the_store_works():
    async def go():
        import psycopg
        conn = await psycopg.AsyncConnection.connect(DSN)
        try:
            async with conn.cursor() as cur:
                for _ in range(2):
                    for n in ("schema", "schema_assets"):
                        await cur.execute((NATIVE / f"{n}.sql").read_text())
                await cur.execute((NATIVE / "schema_assets_rollback.sql").read_text())
                await cur.execute((NATIVE / "schema_assets.sql").read_text())
            await conn.commit()
        finally:
            await conn.close()
        pgs = S.PgAssets(DSN)
        await pgs.ensure_schema()
        await pgs.save_asset("alice", rec("live-1"))
        await pgs.save_asset("alice", rec("live-2", ("alice", "bob")))
        assert [a.id for a in await pgs.assets("bob")] == ["live-2"]
        v = await pgs.add_valuation("alice", Valuation("live-1", date(2026, 1, 1), 5.0, "EUR", "provider:x", "estimate", False))
        assert await pgs.accept_valuation("alice", "live-1", v.id) and await pgs.accept_valuation("bob", "live-1", v.id) is False
        await pgs.add_link("alice", Link("transaction", "t-live", "live-1", cost_kind="rent"))
        with pytest.raises(StoreError):
            await pgs.add_link("alice", Link("transaction", "t-live", "live-2", cost_kind="rent"))
        assert await pgs.delete_asset("alice", "live-1") and await pgs.delete_asset("alice", "live-2")
    asyncio.run(go())
