# SPDX-License-Identifier: MPL-2.0
"""ERI Fiscale on a REAL Postgres: the schema applies twice, every store method round-trips and is person-scoped, the table itself refuses a confirmed item with nobody
who confirmed it, and the rollback drops only what the tax file created. Skipped unless `FINANCE_PLAN_PG_TEST_DSN` points at a throw-away database (never a real one).
No CI job provides a database: NOT repeated in CI."""
import asyncio
import os
from datetime import date

import pytest

DSN = os.environ.get("FINANCE_PLAN_PG_TEST_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="FINANCE_PLAN_PG_TEST_DSN is not set (a throw-away Postgres)")
psycopg = pytest.importorskip("psycopg") if DSN else None


def run(c):
    return asyncio.run(c)


def test_round_trip_person_scope_the_check_and_the_rollback():
    from pathlib import Path
    from finance_agent.tax import model as M
    from finance_agent.tax.store import PgTax
    st = PgTax(DSN)
    for _ in range(2):
        run(st.ensure_schema())
    with psycopg.connect(DSN) as c:
        for t in ("tax_profile", "tax_income", "tax_payment", "tax_declared_item", "tax_override"):
            c.execute(f"TRUNCATE finance.{t}")
    run(st.set_profile(M.Profile("alice", "IT", "individual", "couple", 2, region="r1")))
    run(st.set_profile(M.Profile("alice", "FR", "joint", "couple", 4)))
    assert run(st.profile("alice")).country == "FR" and run(st.profile("bob")) is None
    run(st.put_income("alice", M.Income("i1", 2026, "employment", 100, 50, 150, 0, 7, "")))
    run(st.put_payment("alice", M.Payment("p1", 2026, date(2026, 6, 30), "instalment", 5)))
    it = M.Item("t1", 2026, "k", 10, date(2026, 3, 1), "proposed", "agent", "r", 1, "2026-12-23", "doc", "tx")
    run(st.put_item("alice", it))
    run(st.put_item("alice", M.Item(**{**it.__dict__, "state": "confirmed", "confirmed_by": "alice", "confirmed_on": date(2026, 4, 1)})))
    run(st.put_override("alice", M.Override("IT", 2026, "r1", "rate_bp", 5)))
    run(st.put_override("alice", M.Override("XB", 2026, M.FLAT_KEY, "rate_bp", 2000, "XTS")))
    assert run(st.incomes("alice", 2026))[0].gross_low_cents == 50 and run(st.payments("alice", 2026))[0].paid_on == date(2026, 6, 30)
    got = run(st.item("alice", "t1"))
    assert (got.state, got.confirmed_by, got.confirmed_on, got.evidence_ref, got.proposed_by) == ("confirmed", "alice", date(2026, 4, 1), "doc", "agent")
    assert run(st.items("bob")) == [] and run(st.incomes("bob", 2026)) == [] and run(st.overrides("bob", "IT", 2026)) == [] and run(st.overrides("alice", "XB", 2026))[0].text == "XTS"
    assert run(st.drop_item("bob", "t1")) == 0 and run(st.drop_item("alice", "t1")) == 1 and run(st.drop_overrides("alice", "IT", 2026, "r1", "rate_bp")) == 1
    with pytest.raises(Exception), psycopg.connect(DSN) as c:                      # confirmed by nobody: the table refuses it, whatever the code does
        c.execute("INSERT INTO finance.tax_declared_item (person, id, tax_year, kind, base_cents, paid_on, state) VALUES ('alice', 'x', 2026, 'k', 1, '2026-01-01', 'confirmed')")
    down = (Path(__file__).resolve().parents[1] / "finance_agent" / "native" / "schema_plan_tax_rollback.sql").read_text()
    with psycopg.connect(DSN) as c:
        for _ in range(2):
            c.execute(down)
        assert c.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'finance' AND table_name LIKE 'tax\\_%'").fetchone()[0] == 0
