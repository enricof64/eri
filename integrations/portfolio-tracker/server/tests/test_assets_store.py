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
    for t in ("asset", "asset_owner", "asset_valuation", "liability_terms", "asset_link", "asset_rule", "asset_line", "valuation_setting", "valuation_audit", "provider_health"):
        assert f"DROP TABLE IF EXISTS finance.{t};" in down and f"finance.{t}" in c
    assert "version = 922" in down and "(922)" in c
    assert "REFERENCES finance.account" not in c                              # a wrapper liability is not an account row
    assert "one" in c.lower() or "asset_link_tx_one" in c


def test_the_flag_off_ensure_schema_runs_exactly_what_it_always_ran():
    """The assets file is applied by its OWN store only: `PgStore.ensure_schema` and the plan/portfolio lists never name it."""
    assert "schema_assets" not in [p.name.rsplit(".", 1)[0] for p in nstore.plan_schema_files()] and "assets" not in nstore.PgStore.ensure_schema.__code__.co_names
    assert S.PgAssets.schema_files == ("schema_assets.sql", "schema_liability_insurance.sql")


def test_every_statement_is_vetted_bound_and_filtered_by_the_caller():
    mine = [v for k, v in vars(S).items() if k.startswith("SQL_") and isinstance(v, str)]
    assert len(mine) >= 22
    for s in mine:
        assert s in pg._ALLOWED and "%s" not in s and "{" not in s
        assert not re.search(r"\b(DROP|TRUNCATE|ALTER|GRANT)\b", s.upper())
        assert s.upper().startswith("INSERT") or "WHERE" in s or s is S.SQL_PH
        if s.startswith(("SELECT", "UPDATE", "DELETE")) or "RETURNING" in s:
            assert "person" in s or s in (S.SQL_S_RES, S.SQL_AUDIT, S.SQL_PH, S.SQL_PH_PUT), s[:60]       # the provider rows are global, not a person's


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
        from finance_agent.assets.model import Rule, Terms
        pgs = S.PgAssets(DSN)
        await pgs.ensure_schema()
        await pgs.ensure_schema()                                                         # idempotent through the store as well
        await pgs.save_asset("alice", rec("live-1"))
        await pgs.save_asset("alice", rec("live-2", ("alice", "bob")))
        assert [a.id for a in await pgs.assets("bob")] == ["live-2"] and await pgs.asset("bob", "live-1") is None
        with pytest.raises(StoreError):
            await pgs.save_asset("bob", rec("live-1", ("bob",)))                         # cannot take over somebody else's id
        assert [a.id for a in await pgs.assets("alice")] == ["live-1", "live-2"] and [o.person for o in (await pgs.asset("alice", "live-1")).owners] == ["alice"]
        # an update replaces the fields and prunes an owner who is no longer listed
        two = rec("live-2", ("alice", "bob"))
        two.name, two.rental, two.attributes, two.purchase = "Renamed", {"rent_expected_monthly": 10.0}, {"k": "v"}, {"price": 5.0}
        two.owners = (Owner("alice", 100.0),)
        await pgs.save_asset("alice", two)
        got = await pgs.asset("alice", "live-2")
        assert got.name == "Renamed" and got.rental == {"rent_expected_monthly": 10.0} and got.purchase == {"price": 5.0} and [o.person for o in got.owners] == ["alice"]
        assert await pgs.asset("bob", "live-2") is None
        # valuations: append, pending, accept, drop
        v = await pgs.add_valuation("alice", Valuation("live-1", date(2026, 1, 1), 5.0, "EUR", "provider:x", "estimate", False, low=4.0, high=6.0, method="m"))
        w = await pgs.add_valuation("alice", Valuation("live-1", date(2026, 2, 1), 7.0, "EUR", "provider:x", "estimate", False))
        assert [x.low for x in await pgs.valuations("alice", "live-1")][:1] == [4.0] and await pgs.valuations("bob", "live-1") == []
        assert await pgs.accept_valuation("alice", "live-1", v.id) and await pgs.accept_valuation("bob", "live-1", v.id) is False
        assert await pgs.drop_pending("alice", "live-1", v.id) is False and await pgs.drop_pending("bob", "live-1", w.id) is False
        assert await pgs.drop_pending("alice", "live-1", w.id) is True
        with pytest.raises(StoreError):
            await pgs.add_valuation("bob", Valuation("live-1", date(2026, 1, 1), 1.0, "EUR"))
        # dated lines (SPEC 922.13): the owner only, newest-proof ordering, delete scoped to the asset
        from finance_agent.assets.model import Line
        ln = await pgs.add_line("alice", Line("live-1", "cost", "insurance", 240.0, date(2026, 1, 15), None, "year", "n"))
        assert [(x.kind, x.every, x.amount) for x in await pgs.lines("alice", "live-1")] == [("insurance", "year", 240.0)] and await pgs.lines("bob", "live-1") == []
        with pytest.raises(StoreError):
            await pgs.add_line("bob", Line("live-1", "cost", "other", 1.0, date(2026, 1, 1)))
        assert await pgs.delete_line("bob", "live-1", ln.id) is False and await pgs.delete_line("alice", "live-1", ln.id) is True
        # liability terms (no foreign key: a provider id)
        await pgs.put_terms("alice", Terms("loan-x", "alice", 100.0, 90.0, date(2026, 10, 1), 3.5, "fixed", 700.0, "month", date(2040, 1, 1), date(2026, 11, 1), "manual"))
        await pgs.put_terms("alice", Terms("loan-x", "alice", 100.0, 80.0, date(2026, 10, 2)))
        t = (await pgs.terms("alice"))["loan-x"]
        assert t.principal_residual == 80.0 and t.rate_annual is None and await pgs.terms("bob") == {}
        # links: one transaction, one asset; idempotent; confirm; delete; an orphan invoice_payment is the caller's own
        a1 = await pgs.add_link("alice", Link("transaction", "t-live", "live-1", cost_kind="rent", origin="rule", confirmed=False))
        assert (await pgs.add_link("alice", Link("transaction", "t-live", "live-1", cost_kind="rent"))).id == a1.id
        with pytest.raises(StoreError):
            await pgs.add_link("alice", Link("transaction", "t-live", "live-2", cost_kind="rent"))
        with pytest.raises(StoreError):
            await pgs.add_link("bob", Link("transaction", "t-other", "live-1", cost_kind="rent"))
        assert await pgs.set_confirmed("bob", a1.id, True) is False and await pgs.set_confirmed("alice", a1.id, True)
        await pgs.add_link("alice", Link("liability", "loan-x", "live-1", allocation_percent=60.0))
        await pgs.add_link("alice", Link("invoice_payment", "doc|t-live", None))
        assert [(l.kind, l.confirmed) for l in await pgs.links("alice", "live-1")] == [("transaction", True), ("liability", True)]
        assert len(await pgs.links("alice")) == 3 and await pgs.links("bob") == []
        assert await pgs.delete_link("bob", a1.id) is False and await pgs.delete_link("alice", a1.id) is True
        # rules
        r = await pgs.add_rule("alice", Rule("live-1", "alice", {"contains": "rent"}, "rent"))
        assert [x.id for x in await pgs.rules("alice", "live-1")] == [r.id] and await pgs.rules("bob") == []
        assert await pgs.delete_rule("bob", r.id) is False and await pgs.delete_rule("alice", r.id) is True
        # provider settings and the audit row
        await pgs.put_val_setting("alice", "live-1", "metals", True, False)
        await pgs.put_val_setting("alice", "live-1", "metals", True, True)
        await pgs.val_result("live-1", "metals", False, "boom")
        st = (await pgs.val_settings("alice", "live-1"))[0]
        assert st["auto_accept"] is True and st["last_error"] == "boom" and await pgs.val_settings("bob", "live-1") == []
        await pgs.provider_result("metals", False, "NotConfigured")
        await pgs.provider_result("metals", True)
        await pgs.provider_result("metals", False, "RateLimited")
        ph = (await pgs.provider_health())[0]
        assert ph["provider"] == "metals" and ph["state"] == "error" and ph["last_error"] == "RateLimited" and ph["last_ok_at"]       # the last success is kept
        await pgs.val_result("live-1", "metals", True)
        assert (await pgs.val_settings("alice", "live-1"))[0]["last_error"] == "" and (await pgs.val_settings("alice", "live-1"))[0]["last_ok_at"]
        with pytest.raises(StoreError):
            await pgs.put_val_setting("bob", "live-1", "metals", True, False)
        # the household read: co-owned assets only, every owner a member
        await pgs.save_asset("alice", rec("live-3", ("alice", "bob")))
        await pgs.add_valuation("alice", Valuation("live-3", date(2026, 3, 1), 200.0, "EUR"))
        hh = await pgs.household_assets(["alice", "bob"])
        assert [(h["id"], h["value_total"], sorted(o for o, _ in h["owners"])) for h in hh] == [("live-3", 200.0, ["alice", "bob"])]
        assert await pgs.household_assets(["alice"]) == [] and await pgs.household_assets(["carol", "dave"]) == []
        # removing an asset removes its links, rules and valuations, never anything else
        assert await pgs.delete_asset("alice", "live-1") and await pgs.delete_asset("alice", "live-2") and await pgs.delete_asset("alice", "live-3")
        left = await pgs.links("alice")
        assert await pgs.assets("alice") == [] and [(l.kind, l.asset_id) for l in left] == [("invoice_payment", None)]      # the orphan link is the caller's own
        assert await pgs.delete_link("alice", left[0].id) and await pgs.links("alice") == []
    asyncio.run(go())
