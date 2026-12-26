# SPDX-License-Identifier: MPL-2.0
"""Slice CF4 on a REAL Postgres: the schema applies twice, the new recurring-item columns round-trip through the subscriptions store (a free-text cadence needs no
migration), the reserve mode is checked, earmarks are person-scoped and zero removes one, the plan setting keeps the runway and the cap, and the rollback drops only what
CF4 created. Skipped unless `FINANCE_PLAN_PG_TEST_DSN` points at a throw-away database (never a real one). CI runs it on a scratch Postgres (tests-realdb/run_finance_live.py)."""
import asyncio
import os
from pathlib import Path

import pytest

DSN = os.environ.get("FINANCE_PLAN_PG_TEST_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="FINANCE_PLAN_PG_TEST_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None


def run(c):
    return asyncio.run(c)


def test_columns_earmarks_settings_and_the_rollback():
    from finance_agent.plan.settings import PgSettings
    from finance_agent.plan.store_reserve import Earmark, PgReserve
    from finance_agent.plan.store_subs import Item, PgSubsStore
    subs, res, st = PgSubsStore(DSN), PgReserve(DSN), PgSettings(DSN)
    for _ in range(2):
        for s in (subs, res, st):
            run(s.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("TRUNCATE finance.reserve_earmark")
        c.execute("DELETE FROM finance.recurring_item WHERE person IN ('alice', 'bob')")
    it = Item("aaaaaaaaaaaa", "alice", "INSURANC", "cur", "annual", "out", "active", "Car insurance", {"planned_cents": 61418}, "detected", 0, 584.93, "2025-04-14", "2026-04-14",
              "2027-04-14", 0.9, "", (), 51376, 64342, 4, 14, 400, None, "sinking", "insurance")
    run(subs.put_item("alice", it))
    got = next(i for i in run(subs.items("alice")) if i.sid == it.sid)
    assert (got.amount_low, got.amount_high, got.season_month, got.season_day, got.drift_bp, got.annualised, got.reserve_mode, got.kind_signal, got.cadence) == \
        (51376, 64342, 4, 14, 400, None, "sinking", "insurance", "annual")
    run(subs.put_item("alice", Item("bbbbbbbbbbbb", "alice", "GARAGEDE", "cur", "irregular", "out", "active", annualised=60250, reserve_mode="smoothed")))
    again = {i.sid: i for i in run(subs.items("alice"))}
    assert again["bbbbbbbbbbbb"].annualised == 60250 and again["bbbbbbbbbbbb"].kind_signal == "" and run(subs.items("bob")) == []
    with pytest.raises(Exception):
        with psycopg.connect(DSN) as c:
            c.execute("UPDATE finance.recurring_item SET reserve_mode = 'bogus' WHERE sid = 'aaaaaaaaaaaa'")
    run(res.set_earmark("alice", Earmark("aaaaaaaaaaaa", "sav", 25000)))
    run(res.set_earmark("alice", Earmark("aaaaaaaaaaaa", "sav", 30000)))
    assert run(res.earmarks("alice")) == [Earmark("aaaaaaaaaaaa", "sav", 30000)] and run(res.earmarks("bob")) == []
    run(res.set_earmark("alice", Earmark("aaaaaaaaaaaa", "sav", 0)))
    assert run(res.earmarks("alice")) == []
    run(st.put("alice", {"enabled": True, "min_runway_periods": 5, "irregular_cap_bp": 2000}))
    s = run(st.get("alice"))
    assert (s.min_runway_periods, s.irregular_cap_bp) == (5, 2000)
    back = (Path(__file__).resolve().parents[1] / "finance_agent" / "native" / "schema_plan_cf4_rollback.sql").read_text()
    with psycopg.connect(DSN) as c:
        for _ in range(2):
            c.execute(back)
        assert c.execute("SELECT to_regclass('finance.reserve_earmark')").fetchone()[0] is None
        cols = {r[0] for r in c.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'finance' AND table_name = 'recurring_item'")}
        assert not cols & {"amount_low", "reserve_mode", "annualised", "kind_signal"} and {"cadence", "flags", "sid"} <= cols      # only CF4's own columns went
    run(subs.ensure_schema())
    assert any(i.sid == "aaaaaaaaaaaa" for i in run(subs.items("alice")))                                                          # the item survived, the columns came back empty
