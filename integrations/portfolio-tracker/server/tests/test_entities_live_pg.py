# SPDX-License-Identifier: MPL-2.0
"""SPEC 926.2: the schema and the store on a REAL Postgres. Skipped unless `ASSETS_TEST_PG_DSN` points at a throw-away database (never a real one):
the schema applies twice (and after the assets', in either order), the register sum is enforced inside the write, a non-member reads nothing, a
stake and its loans and flows round-trip, and the rollback restores the nine-category check. CI runs it on a scratch Postgres (tests-realdb/run_finance_live.py)."""
import asyncio
import os
from datetime import date
from pathlib import Path

import pytest

DSN = os.environ.get("ASSETS_TEST_PG_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="ASSETS_TEST_PG_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None


def run(c):
    return asyncio.run(c)


def test_schema_twice_the_store_and_the_rollback(monkeypatch):
    from finance_agent.assets.ops_assets import ASSET_OPS
    from finance_agent.assets.store import PgAssets
    from finance_agent.entities import ops as EO
    from finance_agent.entities.model import FlowRec, Holding
    from finance_agent.entities.store import PgEntities
    from finance_agent.native.store import StoreError
    from finance_agent.plan.opsbase import Ctx
    monkeypatch.setenv("FINANCE_ASSETS_ENABLED", "1")
    monkeypatch.setenv("FINANCE_ENTITIES_ENABLED", "1")
    a, e = PgAssets(DSN), PgEntities(DSN)
    for _ in range(2):
        run(e.ensure_schema())
        run(a.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("TRUNCATE finance.asset, finance.entity CASCADE")
    ctx = Ctx({"assets": a, "entities": e}, actor="person")
    ctx.today = lambda: date(2026, 10, 12)

    async def ap(name, who, args, table=EO.ENTITY_OPS):
        op = table[name]
        v = op.validate(args)
        p = await op.prepare(ctx, who, v)
        return await op.execute(ctx, who, {**v, "rev": p.rev})

    async def go():
        await ap("entity_create", "carol", {"name": "Alpha Works", "currency": "EUR", "equity": 500000, "register": [
            {"holder": "eri_member", "percent": 20}, {"holder": "external", "label": "x", "percent": 30}]})
        eid = (await e.entities("carol"))[0][0].id
        with pytest.raises(Exception, match="register_invalid"):
            await ap("shareholder_set", "carol", {"entity": eid, "holder": "external", "label": "y", "percent": 60})        # 20+30+60 > 100: refused INSIDE the write
        await ap("shareholder_set", "carol", {"entity": eid, "holder": "external", "label": "y", "percent": 50})            # exactly 100
        assert sum(r.percent for r in await e.register("carol", eid)) == 100.0
        assert await e.register("erin", eid) == [] and await e.entity("erin", eid) is None                                   # a non-member reads nothing
        await ap("entity_invite", "carol", {"entity": eid, "person": "dave"})
        assert await e.register("dave", eid) == []                                                                          # an invitation reads nothing
        await ap("entity_accept", "dave", {"entity": eid})
        with pytest.raises(Exception, match="forbidden"):
            await ap("shareholder_set", "dave", {"entity": eid, "holder": "external", "label": "z", "percent": 0})           # a member never edits the external rows
        await ap("stake_create", "carol", {"name": "S", "currency": "EUR", "entity": eid, "value": 1000, "cost_basis": 100, "acquired_on": "2024-01-01"})
        ast = (await a.assets("carol"))[0]
        st = (await e.stakes("carol"))[ast.id]
        assert st.stake_percent == 20.0 and st.shareholder_id and await e.stakes("dave") == {}
        await ap("shareholder_loan_set", "carol", {"asset": ast.id, "principal_initial": 10, "principal_residual": 5, "residual_as_of": "2026-01-01"})
        assert len(await e.loans("carol")) == 1 and await e.loans("dave") == []
        await e.put_flow("carol", FlowRec(ast.id, "t1", "dividend", date(2026, 3, 1), 12.5))
        assert [f.amount for f in await e.flows("carol")] == [12.5]
        await e.hold("carol", Holding(eid, "account", "acc-x", "carol"))
        assert await e.held("carol", "account") == {"acc-x"} and await e.held("dave", "account") == set()
        await ap("entity_leave", "dave", {"entity": eid})
        with pytest.raises(Exception, match="forbidden"):
            await ap("entity_leave", "carol", {"entity": eid})                                                              # the last owner cannot leave
        await ap("asset_create", "carol", {"name": "Car", "category": "vehicle", "currency": "EUR"}, ASSET_OPS)
        with pytest.raises(StoreError):
            from finance_agent.assets import model as M
            await a.save_asset("carol", M.AssetRec(id="ast_bad", scope="person:carol", person="carol", name="n", category="nonsense", currency="EUR", owners=(M.Owner("carol", 100),)))
    run(go())
    sql = Path(__file__).resolve().parents[1] / "finance_agent" / "native"
    with psycopg.connect(DSN) as c:
        c.execute((sql / "schema_entities_rollback.sql").read_text(encoding="utf-8"))
        assert c.execute("SELECT count(*) FROM finance.asset WHERE category = 'equity_stake'").fetchone()[0] == 0
        assert c.execute("SELECT to_regclass('finance.entity')").fetchone()[0] is None
        assert "equity_stake" not in c.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'asset_category_check'").fetchone()[0]
        c.execute((sql / "schema_entities.sql").read_text(encoding="utf-8"))                                                   # re-applies cleanly after the rollback
        c.execute((sql / "schema_entities.sql").read_text(encoding="utf-8"))
        assert "equity_stake" in c.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'asset_category_check'").fetchone()[0]
