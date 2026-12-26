# SPDX-License-Identifier: MPL-2.0
"""Slice CF5 on a REAL Postgres: the schema applies twice, the goal's standing contribution and a debt's minimum round-trip and are person-scoped, a goal that is not the person's is
refused, the new columns are checked, §922's loan record is read when it is there and ignored when it is not, and the rollback drops only what CF5 created and leaves the goal.
Skipped unless `FINANCE_PLAN_PG_TEST_DSN` points at a throw-away database (never a real one). CI (`realdb.yml`, `tests-realdb/run_finance_live.py`) runs it on a scratch Postgres with the other `*_live_pg.py` files."""
import asyncio
import os
from pathlib import Path

import pytest

DSN = os.environ.get("FINANCE_PLAN_PG_TEST_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="FINANCE_PLAN_PG_TEST_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None


def run(c):
    return asyncio.run(c)


def test_contribution_debts_loans_and_the_rollback():
    from finance_agent.plan.store_goal import DebtTerm, PgGoals
    g = PgGoals(DSN)
    for _ in range(2):
        run(g.ensure_schema())
    with psycopg.connect(DSN) as c:
        c.execute("DELETE FROM finance.goal WHERE id IN ('g-a', 'g-b')")
        c.execute("DELETE FROM finance.debt_terms WHERE person IN ('alice', 'bob')")
        c.execute("INSERT INTO finance.goal (id, scope, person, name, target_amount) VALUES ('g-a', 'x', 'alice', 'Trip', 1000), ('g-b', 'x', 'bob', 'Bike', 500)")
    assert run(g.goals("alice")) == [] and run(g.goal("alice", "g-a")).contribution_cents == 0 and run(g.goal("alice", "g-b")) is None
    assert run(g.set_contribution("alice", "g-a", 15000, "per_payday", "aaaaaaaaaaaa")) is True
    assert run(g.set_contribution("alice", "g-b", 15000, "per_month", "")) is False                                   # another person's goal is never touched
    [got] = run(g.goals("alice"))
    assert (got.goal_id, got.name, got.contribution_cents, got.kind, got.recurring_sid) == ("g-a", "Trip", 15000, "per_payday", "aaaaaaaaaaaa") and run(g.goals("bob")) == []
    with pytest.raises(Exception):
        with psycopg.connect(DSN) as c:
            c.execute("UPDATE finance.goal SET contribution_kind = 'weekly' WHERE id = 'g-a'")
    with pytest.raises(Exception):
        with psycopg.connect(DSN) as c:
            c.execute("UPDATE finance.goal SET contribution_cents = -1 WHERE id = 'g-a'")
    i = run(g.put_debt("alice", DebtTerm("", "Car loan", 12000, "loan", 450, 5, 800000)))
    run(g.put_debt("alice", DebtTerm(i, "Car loan", 11000, "loan", 450, 5, 790000)))
    [d] = run(g.debts("alice"))
    assert (d.id, d.min_payment_cents, d.due_day, d.balance_cents, d.source) == (i, 11000, 5, 790000, "manual") and run(g.debts("bob")) == []
    with psycopg.connect(DSN) as c:                                                                                   # §922's table: absent, the debts are the manual ones; present, a loan is a debt once
        made_here = c.execute("SELECT to_regclass('finance.liability_terms')").fetchone()[0] is None                    # the real one exists when the assets schema ran first (CI runs every file on one database)
        c.execute("CREATE TABLE IF NOT EXISTS finance.liability_terms (account_id text PRIMARY KEY, person text NOT NULL, principal_residual numeric(16, 2), rate_annual numeric(7, 4), "
                  "instalment numeric(16, 2), instalment_every text, next_due date)")
        c.execute("DELETE FROM finance.liability_terms")
        c.execute("INSERT INTO finance.liability_terms (account_id, person, principal_residual, rate_annual, instalment, instalment_every, next_due) "
                  "VALUES ('mort', 'alice', 90000, 3.0, 850.00, 'month', '2027-01-22')")
    both = run(g.debts("alice"))
    assert [(x.source, x.min_payment_cents) for x in both] == [("manual", 11000), ("liability", 85000)]
    assert run(g.close_debt("alice", i)) is True and run(g.close_debt("bob", i)) is False and [x.source for x in run(g.debts("alice"))] == ["liability"]
    back = (Path(__file__).resolve().parents[1] / "finance_agent" / "native" / "schema_plan_cf5_rollback.sql").read_text()
    with psycopg.connect(DSN) as c:
        c.execute("DROP TABLE finance.liability_terms" if made_here else "DELETE FROM finance.liability_terms")
        for _ in range(2):
            c.execute(back)
        assert c.execute("SELECT to_regclass('finance.debt_terms')").fetchone()[0] is None
        cols = {r[0] for r in c.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'finance' AND table_name = 'goal'")}
        assert not cols & {"contribution_cents", "contribution_kind", "recurring_sid", "linked_envelope_id"} and {"id", "name", "target_amount"} <= cols
        assert c.execute("SELECT count(*) FROM finance.goal WHERE id = 'g-a'").fetchone()[0] == 1                      # the goal survived, only its contribution went
        c.execute("DELETE FROM finance.goal WHERE id IN ('g-a', 'g-b')")
    run(g.ensure_schema())
    assert run(g.goal("alice", "g-a")) is None
