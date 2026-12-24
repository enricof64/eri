# SPDX-License-Identifier: MPL-2.0
"""Slice CF13 on a REAL Postgres: the schema applies twice, the saved debt plan round-trips, is person-scoped, is checked (strategy, extra) and the rollback drops only it. Skipped
unless `FINANCE_PLAN_PG_TEST_DSN` points at a throw-away database (never a real one). No CI job provides a database: NOT repeated in CI."""
import asyncio
import os
from pathlib import Path

import pytest

DSN = os.environ.get("FINANCE_PLAN_PG_TEST_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="FINANCE_PLAN_PG_TEST_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None


def run(c):
    return asyncio.run(c)


def test_the_plan_round_trips_and_the_rollback_drops_only_it():
    from finance_agent.plan.store_goal import DebtPlan, DebtTerm, PgGoals
    g = PgGoals(DSN)
    for _ in range(2):
        run(g.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("DELETE FROM finance.debt_plan WHERE person IN ('alice', 'bob')")
    assert run(g.debt_plan("alice")) is None
    run(g.put_debt_plan("alice", DebtPlan("custom", 12500, False, ("2", "liability:x"))))
    assert run(g.debt_plan("alice")) == DebtPlan("custom", 12500, False, ("2", "liability:x")) and run(g.debt_plan("bob")) is None
    run(g.put_debt_plan("alice", DebtPlan("snowball", 0, True, ())))
    assert run(g.debt_plan("alice")) == DebtPlan("snowball", 0, True, ())
    with pytest.raises(Exception):
        with psycopg.connect(DSN) as c:
            c.execute("UPDATE finance.debt_plan SET strategy = 'random' WHERE person = 'alice'")
    with pytest.raises(Exception):
        with psycopg.connect(DSN) as c:
            c.execute("UPDATE finance.debt_plan SET extra_cents = -1 WHERE person = 'alice'")
    run(g.put_debt_plan("alice", None))
    assert run(g.debt_plan("alice")) is None
    i = run(g.put_debt("alice", DebtTerm("", "Car loan", 12000, "loan", 450, 5, 800000)))
    run(g.put_debt_plan("alice", DebtPlan()))
    down = (Path(__file__).resolve().parents[1] / "finance_agent" / "native" / "schema_plan_cf13_rollback.sql").read_text()
    with psycopg.connect(DSN) as c:
        c.execute(down)
        c.execute(down)
        assert c.execute("SELECT to_regclass('finance.debt_plan')").fetchone()[0] is None
        assert c.execute("SELECT count(*) FROM finance.debt_terms WHERE id = %s", (int(i),)).fetchone()[0] == 1          # the debt itself is untouched
        c.execute("DELETE FROM finance.debt_terms WHERE id = %s", (int(i),))
