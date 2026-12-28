# SPDX-License-Identifier: MPL-2.0
"""The production portfolio source on a REAL Postgres. Skipped unless `PORTFOLIO_TEST_PG_DSN` points at a throw-away database owned by a NON-superuser role
(never a real one; CI sets it in tests-realdb/run_finance_live.py). Invented people and amounts only: the source serves a person's ledger from the real
tables, agrees with the stored recompute, is empty for a person without accounts, and the gate keeps a wrapper person out."""
import asyncio
import os

import pytest

DSN = os.environ.get("PORTFOLIO_TEST_PG_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="PORTFOLIO_TEST_PG_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None


def run(c):
    return asyncio.run(c)


def test_source_on_real_tables(monkeypatch):
    from portfolio_store_support import Backend
    from portfolio_switch_support import ACC, CAROL, DAVE, TODAY, seed

    from finance_agent.native.portfolio import recompute as RC
    from finance_agent.native.portfolio import switch as SW
    from finance_agent.native.portfolio.readmodel import PortfolioView
    from finance_agent.native.portfolio.store import PgPortfolioStore
    from finance_agent.native.portfolio.store_source import StorePortfolioSource
    from finance_agent.native.store import PgStore
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    nat, ps = PgStore(DSN), PgPortfolioStore(DSN)
    run(nat.ensure_schema())
    for _ in range(2):
        run(ps.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("DELETE FROM finance.account WHERE person IN (%s, %s)", (CAROL, DAVE))
    be = Backend("pg-live", ps, native=nat)
    run(seed(be))
    src = StorePortfolioSource(ps)
    d = run(src.load(CAROL, TODAY))
    assert d is not None and {a.account_id for a in d.activities} == {ACC}
    assert run(src.load(DAVE, TODAY)) is None
    run(RC.recompute_account(ps, CAROL, ACC, TODAY, full=True))
    snap = run(ps.snapshots(CAROL, ACC, start=TODAY, end=TODAY))[-1]
    v = PortfolioView(d, [ACC], TODAY)
    assert v.value(ACC) == round(float(snap.total_value), 2) > 0 and v.positions(ACC) and v.lots(ACC)
    sw = SW.PgSwitchStore(DSN)
    run(sw.ensure_schema())
    run(sw.put(CAROL, "native", None, "active", False, "", ("switch", "wrapper", "native")))
    g = SW.GatedPortfolioSource(src, sw)
    assert run(g.load(CAROL, TODAY)) is not None and run(g.load(DAVE, TODAY)) is None
    run(sw.put(CAROL, "wrapper", "native", "active", False, "", ("revert", "native", "wrapper")))
    assert run(g.load(CAROL, TODAY)) is None
    with psycopg.connect(DSN) as c:
        c.execute("DELETE FROM finance.account WHERE person = %s", (CAROL,))
        c.execute("DELETE FROM finance.portfolio_setting WHERE person = %s", (CAROL,))
