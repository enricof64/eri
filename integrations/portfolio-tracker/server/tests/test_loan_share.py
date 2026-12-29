# SPDX-License-Identifier: MPL-2.0
"""Operator `loan create` and the optional loan insurance (dated monthly steps, apart from principal + interest). Everything invented."""
import asyncio
import json
from datetime import date

import pytest
from assets_support import LOAN, TODAY, apply, make_ctx, run  # noqa: F401

from finance_agent.assets import model as M
from finance_agent.assets import service
from finance_agent.assets.store import MemoryAssets
from finance_agent.native import accounts_cli as C
from finance_agent.native.budget import MemoryLedger
from finance_agent.native.store import MemoryStore
from finance_agent.plan import cashflow_spendable as CS
from finance_agent.plan.opsbase import OpError
from finance_agent.plan.store_goal import DebtTerm

d = date.fromisoformat


def go(c):
    return asyncio.run(c)


def test_loan_create_dry_run_applies_is_idempotent_and_audits_without_an_amount():
    st, led, out = MemoryStore(), MemoryLedger(), []
    args = ["loan", "create", "--person", "Luna", "--name", "Example Home Loan", "--opening-balance", "1200.50"]
    assert go(C.run(args + ["--dry-run"], store=st, ledger=led, out=out.append)) == 0
    assert go(st.accounts("luna")) == [] and "dry run" in out[-1] and led.audits == []
    assert go(C.run(args, store=st, ledger=led, out=out.append)) == 0
    acc = go(st.accounts("luna"))
    assert len(acc) == 1 and acc[0].kind == "loan" and acc[0].balance == -1200.5 and acc[0].person == "luna" and acc[0].titolari == ("luna",)
    assert "1200" not in " ".join(out)                                   # ids and counts only
    assert go(C.run(args, store=st, ledger=led, out=out.append)) == 0
    assert len(go(st.accounts("luna"))) == 1 and "already there" in out[-1]
    assert len(led.audits) == 1 and led.audits[0][2].startswith("accounts.loan_create account=") and "1200" not in led.audits[0][2]
    # a positive or negative typed balance gives the same stored debt
    go(C.run(["loan", "create", "--person", "luna", "--name", "Other", "--opening-balance", "-50"], store=st, out=out.append))
    assert {a.balance for a in go(st.accounts("luna")) if a.name == "Other"} == {-50.0}


def test_loan_create_refuses_what_the_app_refuses():
    st, out = MemoryStore(), []
    for bad in (["--name", "", "--opening-balance", "1"], ["--name", "x" * 61, "--opening-balance", "1"], ["--name", "A", "--opening-balance", "abc"],
                ["--name", "A", "--opening-balance", "1", "--currency", "EU"], ["--name", "A"]):
        assert go(C.run(["loan", "create", "--person", "nova"] + bad, store=st, out=out.append)) == 2
    assert go(st.accounts("nova")) == []


def test_insurance_steps_are_validated_sorted_and_looked_up_by_date():
    steps = M.clean_insurance([{"from": "2026-03-21", "monthly": "20"}, {"from": "2020-01-01", "monthly": 15.5}])
    assert steps == ((d("2020-01-01"), 15.5), (d("2026-03-21"), 20.0))
    assert M.insurance_at(steps, d("2019-12-31")) == 0 and M.insurance_at(steps, d("2026-03-20")) == 15.5 and M.insurance_at(steps, d("2030-01-01")) == 20.0
    for bad in ("x", [{"from": "2026-01-01"}], [{"from": "2026-01-01", "monthly": -1}], [{"from": "2026-01-01", "monthly": 1}] * 2, [{"from": "nope", "monthly": 1}],
                [{"from": "2026-01-01", "monthly": 1, "x": 2}], [{"from": f"2026-01-{i + 1:02d}", "monthly": 1} for i in range(9)]):
        with pytest.raises(ValueError):
            M.clean_insurance(bad)
    assert M.clean_insurance([]) == ()


def test_terms_op_saves_insurance_apart_and_clearing_it_keeps_the_terms():
    ctx = make_ctx(store=MemoryAssets(), loans={"loan-1": LOAN})        # in memory on purpose: a real-Postgres run must not leave terms behind for other files
    run(apply("asset_liability_terms", ctx, "alice", {"liability": "loan-1", "instalment": 700, "instalment_every": "month",
                                                       "insurance": [{"from": "2026-03-21", "monthly": 18}]}))
    s = run(ctx.get("assets"))
    t = run(s.terms("alice"))["loan-1"]
    assert t.instalment == 700 and t.insurance == ((d("2026-03-21"), 18.0),)
    run(apply("asset_liability_terms", ctx, "alice", {"liability": "loan-1", "rate_annual": 2}))          # no `insurance` key: untouched
    assert run(s.terms("alice"))["loan-1"].insurance == ((d("2026-03-21"), 18.0),)
    lv = service.liabilities({"loan-1": LOAN}, run(s.terms("alice")), [], date(2026, 6, 1))[0]
    assert lv.instalment == 700 and lv.insurance_monthly == 18 and [x.monthly for x in lv.insurance_steps] == [18]
    assert service.liabilities({"loan-1": LOAN}, run(s.terms("alice")), [], date(2026, 1, 1))[0].insurance_monthly == 0
    run(apply("asset_liability_terms", ctx, "alice", {"liability": "loan-1", "insurance": []}))
    t = run(s.terms("alice"))["loan-1"]
    assert t.instalment == 700 and t.insurance == ()
    with pytest.raises(OpError):
        run(apply("asset_liability_terms", ctx, "alice", {"liability": "loan-1", "insurance": [{"from": "2026-01-01", "monthly": -3}]}))


def test_terms_cli_fills_insurance_once_and_a_second_person_does_not_see_it(tmp_path):
    st, au, out = MemoryStore(), MemoryAssets(), []
    go(C.run(["loan", "create", "--person", "nova", "--name", "Example Loan", "--opening-balance", "100"], store=st, out=out.append))
    lid = go(st.accounts("nova"))[0].id
    f = tmp_path / "t.json"
    f.write_text(json.dumps({"instalment": 400, "instalment_every": "month", "insurance": [{"from": "2026-03-21", "monthly": 9}]}))
    base = ["terms", "--person", "nova", "--account", lid, "--plan-file", str(f)]
    go(C.run(base, store=st, assets=au, out=out.append))
    assert "insurance" in out[-1] and "dry run" in out[-1] and go(au.terms("nova")) == {}
    go(C.run(base + ["--apply"], store=st, assets=au, out=out.append))
    t = go(au.terms("nova"))[lid]
    assert t.instalment == 400 and t.insurance == ((d("2026-03-21"), 9.0),)
    f.write_text(json.dumps({"insurance": [{"from": "2027-01-01", "monthly": 99}]}))
    go(C.run(base + ["--apply"], store=st, assets=au, out=out.append))
    assert go(au.terms("nova"))[lid].insurance == ((d("2026-03-21"), 9.0),) and "nothing to fill" in out[-1]
    assert go(au.terms("luna")) == {}


def test_debt_term_insurance_is_in_the_outflow_and_shown_apart():
    t = DebtTerm("liability:x", "", 79018, "loan", insurance=((d("2020-01-01"), 1500), (d("2026-03-21"), 1800)))
    assert t.insurance_cents(d("2026-03-20")) == 1500 and t.insurance_cents(d("2026-03-21")) == 1800 and DebtTerm("a", "", 1).insurance_cents(d("2026-01-01")) == 0
    deb = CS.DebtIn("x", "Loan", 79018, d("2027-01-20"), insurance_cents=1800)
    assert CS._debt_period(deb, d("2027-01-10"), d("2027-01-25"), 15) == 80818 and CS._debt_period(deb, d("2027-01-21"), d("2027-01-25"), 5) == 0
    plain = CS.DebtIn("y", "Plain", 5000, d("2027-01-20"))
    assert CS._debt_period(plain, d("2027-01-10"), d("2027-01-25"), 15) == 5000


def test_schema_file_is_additive_has_a_rollback_and_both_stores_apply_it():
    import re
    from pathlib import Path

    from finance_agent.assets.store import PgAssets
    from finance_agent.plan.store_goal import PgGoals
    here = Path(PgAssets.__module__.replace(".", "/")).parent
    native = Path(__file__).resolve().parent.parent / "finance_agent" / "native"
    up = re.sub(r"--[^\n]*", "", (native / "schema_liability_insurance.sql").read_text())
    assert up.count("CREATE TABLE") == up.count("CREATE TABLE IF NOT EXISTS") == 1
    assert not re.search(r"\bDROP\b|\bTRUNCATE\b|\bDELETE\b|\bUPDATE\b|\bALTER\b", up) and "REFERENCES" not in up
    assert "DROP TABLE IF EXISTS finance.liability_insurance;" in (native / "schema_liability_insurance_rollback.sql").read_text()
    assert "schema_liability_insurance.sql" in PgAssets.schema_files and "schema_liability_insurance.sql" in PgGoals.schema_files
