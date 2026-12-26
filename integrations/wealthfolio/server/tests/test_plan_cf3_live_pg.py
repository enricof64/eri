# SPDX-License-Identifier: MPL-2.0
"""Slice CF3 on a REAL Postgres: the decisions table applies twice, a `state` decision replaces the other one of the same occurrence, a movement confirms at most
one occurrence, a refused movement is remembered, one person never reads another's rows, and the rollback drops the table. Skipped unless `FINANCE_PLAN_PG_TEST_DSN`
points at a throw-away database (never a real one). CI runs it on a scratch Postgres (tests-realdb/run_finance_live.py)."""
import asyncio
import os
from datetime import date
from pathlib import Path

import pytest

DSN = os.environ.get("FINANCE_PLAN_PG_TEST_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="FINANCE_PLAN_PG_TEST_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None


def run(c):
    return asyncio.run(c)


def test_schema_twice_the_store_and_the_rollback():
    from finance_agent.plan.store_occ import Decision, PgOcc
    st = PgOcc(DSN)
    for _ in range(2):
        run(st.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("TRUNCATE finance.expected_occurrence")
    d = date(2026, 12, 12)
    run(st.put("alice", Decision("s1", d, "manual_paid", "", 4200, date(2026, 12, 18), "person", date(2026, 12, 1))))
    first = run(st.decisions("alice"))[0]
    assert (first.decided_on, first.paid_on, first.amount_cents) == (date(2026, 12, 18), date(2026, 12, 1), 4200)
    run(st.put("alice", Decision("s1", d, "skipped", decided_on=date(2026, 12, 19))))
    assert [x.decision for x in run(st.decisions("alice"))] == ["skipped"]
    run(st.put("alice", Decision("s1", d, "rejected", "t1", decided_on=date(2026, 12, 19))))
    run(st.put("alice", Decision("s1", d, "rejected", "t2", decided_on=date(2026, 12, 19))))
    assert [(x.decision, x.tx_id) for x in run(st.decisions("alice"))] == [("rejected", "t1"), ("rejected", "t2"), ("skipped", "")]
    run(st.put("alice", Decision("s1", d, "confirmed", "t3", decided_on=date(2026, 12, 19))))          # replaces the skip
    run(st.put("alice", Decision("s2", d, "confirmed", "t3", decided_on=date(2026, 12, 19))))          # t3 now confirms s2: it leaves s1
    got = {(x.sid, x.decision, x.tx_id) for x in run(st.decisions("alice"))}
    assert ("s2", "confirmed", "t3") in got and ("s1", "confirmed", "t3") not in got and ("s1", "rejected", "t1") in got
    assert run(st.decisions("bob")) == []
    assert run(st.clear("bob", "s1", d)) == 0
    assert run(st.clear("alice", "s1", d, "rejected")) == 2 and run(st.clear("alice", "s2", d)) == 1
    with pytest.raises(Exception):                                                                       # the CHECK: a confirmation needs its movement
        with psycopg.connect(DSN) as c:
            c.execute("INSERT INTO finance.expected_occurrence (person, item_sid, due_date, decision) VALUES ('alice', 's9', '2026-12-12', 'confirmed')")
    back = (Path(__file__).resolve().parents[1] / "finance_agent" / "native" / "schema_plan_cf3_rollback.sql").read_text()
    with psycopg.connect(DSN) as c:
        for _ in range(2):
            c.execute(back)
        assert c.execute("SELECT to_regclass('finance.expected_occurrence')").fetchone()[0] is None
    run(st.ensure_schema())                                                                              # and it comes back
