# SPDX-License-Identifier: MPL-2.0
"""Slice CF5b on a REAL Postgres: the schema applies twice, the new settings round-trip and are checked (month mode, a negative sweep), an old row keeps its old behaviour, and the
rollback drops only the three columns it added (CF0's `forecast_horizon_days` stays). Skipped unless `FINANCE_PLAN_PG_TEST_DSN` points at a throw-away database (never a real
one). No CI job provides a database: NOT repeated in CI."""
import asyncio
import os
from pathlib import Path

import pytest

DSN = os.environ.get("FINANCE_PLAN_PG_TEST_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="FINANCE_PLAN_PG_TEST_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None


def run(c):
    return asyncio.run(c)


def test_the_settings_round_trip_the_checks_hold_and_the_rollback_is_its_own():
    from finance_agent.plan.settings import PgSettings
    st = PgSettings(DSN)
    for _ in range(2):
        run(st.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("DELETE FROM finance.plan_setting WHERE person IN ('alice', 'old')")
        c.execute("INSERT INTO finance.plan_setting (person) VALUES ('old')")
    old = run(st.get("old"))
    assert (old.forecast_horizon_days, old.month_mode, old.split_personal, old.activity_sweep_cents) == (90, "calendar", False, 0)      # a row of before: the old behaviour
    run(st.put("alice", {"forecast_horizon_days": 45, "month_mode": "pay_aligned", "split_personal": True, "activity_sweep_cents": 25000}))
    got = run(st.get("alice"))
    assert (got.forecast_horizon_days, got.month_mode, got.split_personal, got.activity_sweep_cents) == (45, "pay_aligned", True, 25000) and run(st.get("old")).month_mode == "calendar"
    for sql in ("UPDATE finance.plan_setting SET month_mode = 'weekly' WHERE person = 'alice'", "UPDATE finance.plan_setting SET activity_sweep_cents = -1 WHERE person = 'alice'"):
        with pytest.raises(Exception):
            with psycopg.connect(DSN) as c:
                c.execute(sql)
    down = (Path(__file__).resolve().parents[1] / "finance_agent" / "native" / "schema_plan_cf5b_rollback.sql").read_text()
    with psycopg.connect(DSN) as c:
        c.execute(down)
        c.execute(down)
        cols = {r[0] for r in c.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'finance' AND table_name = 'plan_setting'").fetchall()}
        assert not ({"month_mode", "split_personal", "activity_sweep_cents"} & cols) and "forecast_horizon_days" in cols and "cashflow_enabled" in cols
        c.execute("DELETE FROM finance.plan_setting WHERE person IN ('alice', 'old')")
    run(st.ensure_schema())                                                      # and it comes back
