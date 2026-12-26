# SPDX-License-Identifier: MPL-2.0
"""Slice CF7 on a REAL Postgres: the schema applies twice, the new alert knobs round-trip through `PgSettings` (defaults, tz, limits checked by the database), the memory of the alerts
round-trips and is person-scoped, and the rollback drops only what CF7 added and leaves `alert_state` and the CF0 columns. Skipped unless `FINANCE_PLAN_PG_TEST_DSN` points at a
throw-away database (never a real one). No CI job provides a database: NOT repeated in CI."""
import asyncio
import os
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

DSN = os.environ.get("FINANCE_PLAN_PG_TEST_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="FINANCE_PLAN_PG_TEST_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None


def run(c):
    return asyncio.run(c)


def test_settings_alert_memory_and_the_rollback():
    from finance_agent.plan.settings import PgSettings
    from finance_agent.plan.store_alert import AlertRow, PgAlerts
    st, al = PgSettings(DSN), PgAlerts(DSN)
    for _ in range(2):
        run(st.ensure_schema())
        run(al.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("DELETE FROM finance.plan_setting WHERE person IN ('alice', 'bob')")
        c.execute("DELETE FROM finance.alert_state WHERE person IN ('alice', 'bob')")
    s = run(st.get("alice"))
    assert (s.notify_trend, s.notify_reserve, s.tz, s.quiet_from, s.alert_short_days, s.alert_daily_cap, s.alert_repeat_days, s.reserve_lead_days, s.big_expense_ratio_bp) == (False, False, None, "21:00", 180, 2, 14, 60, 5000)
    new = run(st.put("alice", {"enabled": True, "cashflow_enabled": True, "notify_trend": True, "notify_reserve": True, "tz": "Europe/Paris", "alert_daily_cap": 1, "alert_short_days": 200}))
    got = run(st.get("alice"))
    assert got == new and (got.tz, got.alert_daily_cap, got.alert_short_days, got.notify_reserve) == ("Europe/Paris", 1, 200, True) and run(st.get("bob")).tz is None
    run(st.put("alice", {"tz": ""}))
    assert run(st.get("alice")).tz is None
    with pytest.raises(Exception):
        with psycopg.connect(DSN) as c:
            c.execute("UPDATE finance.plan_setting SET alert_daily_cap = 0 WHERE person = 'alice'")
    when = datetime(2027, 1, 10, 9, 0, tzinfo=timezone.utc)
    run(al.put("alice", AlertRow("trend:a", "short", when, -5000, 2, date(2027, 2, 1))))
    run(al.put("alice", AlertRow("trend:a", "covered", when, None, None, None)))                                          # an upsert, not a second row
    run(al.put("alice", AlertRow("reserve:r", "watch", None, None, None, date(2027, 3, 1))))
    run(al.put("bob", AlertRow("trend:a", "short", when, -1, 1)))
    mine = run(al.states("alice"))
    assert [(r.item_ref, r.last_status, r.last_sent_at, r.last_threshold, r.snoozed_until) for r in mine] == [("reserve:r", "watch", None, None, date(2027, 3, 1)), ("trend:a", "covered", when, None, None)]
    assert [r.item_ref for r in run(al.states("bob"))] == ["trend:a"]
    back = (Path(__file__).resolve().parents[1] / "finance_agent" / "native" / "schema_plan_cf7_rollback.sql").read_text()
    with psycopg.connect(DSN) as c:
        for _ in range(2):
            c.execute(back)
        cols = lambda t: {r[0] for r in c.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'finance' AND table_name = %s", (t,))}   # noqa: E731
        assert not cols("plan_setting") & {"notify_reserve", "alert_short_days", "alert_daily_cap", "alert_repeat_days"} and {"notify_trend", "quiet_from", "tz", "cashflow_enabled"} <= cols("plan_setting")
        assert not cols("alert_state") & {"last_threshold", "snoozed_until"} and {"person", "item_ref", "last_status", "last_sent_at"} <= cols("alert_state")
        assert c.execute("SELECT count(*) FROM finance.alert_state WHERE person = 'alice'").fetchone()[0] == 2
