# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF13 (docs/dev/eri-finance-cashflow.md Appendix A, 19.x): the goal ETA and the debt payoff held to the engine's golden cases and to the figures of the
spec, the refusals, the assembly from the person's own facts (paydays of the income schedule, debts with a balance), the saved plan (`debt_plan_set`: preview, idempotent,
stale-safe, audited), the schema and the hidden routes. Invented data only; the Rust ops are held by `cargo test -p eri-finance-engine --test appendix`."""
import asyncio
import json
from datetime import date
from pathlib import Path

import pytest

from finance_agent import app as appmod
from finance_agent.plan import cashflow_appendix as AP, cashflow_appendix_read as AR, flags, ops_goals  # noqa: F401
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan.registry import OPS
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_goal import DebtPlan, DebtTerm, GoalTerm, MemoryGoals
from finance_agent.plan.store_roles import MemoryRoles, RoleRow, Schedule

HERE = Path(__file__).resolve().parents[1]
GOLDEN = HERE.parents[2] / "shared" / "finance-match-golden" / "cases.jsonl"
CASES = [c for c in map(json.loads, GOLDEN.read_text().splitlines()) if c["kind"] in ("cf_goal_eta", "cf_debt_payoff")]
P = "/app/view/v1"
TODAY = date(2027, 1, 10)


def run(c):
    return asyncio.run(c)


@pytest.mark.parametrize("case", CASES, ids=[c["kind"] + ":" + c["name"] for c in CASES])
def test_the_reference_answers_the_golden_cases(case):
    fn = AP.goal_eta if case["kind"] == "cf_goal_eta" else AP.debt_payoff
    p = case["request"]["params"]
    if case["expect"].get("error"):
        with pytest.raises(ValueError):
            fn(p)
    else:
        assert json.loads(json.dumps(fn(p))) == case["expect"]


THREE = [{"id": "shop", "balance_cents": 80000, "apr_bp": 600, "min_payment_cents": 2500}, {"id": "card", "balance_cents": 250000, "apr_bp": 2200, "min_payment_cents": 6000},
         {"id": "loan", "balance_cents": 600000, "apr_bp": 400, "min_payment_cents": 12000}]


def test_the_figures_of_the_spec_come_out_and_no_float_is_involved():
    a = AP.debt_payoff({"start": "2027-01", "debts": THREE, "strategy": "avalanche", "extra_cents": 10000})
    s = AP.debt_payoff({"start": "2027-01", "debts": THREE, "strategy": "snowball", "extra_cents": 10000})
    assert (a["totals"]["months"], a["totals"]["interest_cents"], a["baseline"]["months"], a["baseline"]["interest_cents"]) == (34, 96779, 80, 291582)
    assert (s["totals"]["months"], s["totals"]["interest_cents"]) == (35, 111729)
    assert a["closure_order"] == ["card", "shop", "loan"] and a["months_saved"] == 46 and a["interest_saved_cents"] == 291582 - 96779
    assert a["debts"][0]["payoff_month"] == "2028-09" and a["estimate"] is True and len(a["schedule"]) == 34
    assert "float(" not in open(AP.__file__).read() and " / " not in open(AP.__file__).read().split('"""', 2)[2]                       # integer arithmetic only


def test_a_zero_rate_goal_is_the_sum_of_the_contributions_and_the_closed_form_rounds_up():
    p = {"today": "2027-01-10", "target_cents": 999999, "current_cents": 1234, "contribution_cents": 777, "paydays": ["2027-01-10", "2027-02-10", "2027-03-10"]}
    assert AP.goal_eta(p)["final_cents"] == 1234 + 3 * 777
    q = AP.goal_eta({**p, "target_cents": 10000, "target_date": "2027-03-10", "paydays": p["paydays"]})
    assert q["required_per_payday_cents"] == -(-(10000 - 1234) // 3)
    r = AP.goal_eta({**p, "target_cents": 10000, "target_date": "2027-03-10", "annual_rate_bp": 800})["required_per_payday_cents"]
    assert r <= q["required_per_payday_cents"]
    assert AP.goal_eta({**p, "target_cents": 10000, "target_date": "2027-03-10", "annual_rate_bp": 800, "contribution_cents": r})["final_cents"] >= 10000    # the least that reaches it
    assert AP.goal_eta({**p, "target_cents": 10000, "target_date": "2027-03-10", "annual_rate_bp": 800, "contribution_cents": r - 1})["final_cents"] < 10000


# ── the assembly ────────────────────────────────────────────────────────────

SCH = [Schedule("s1", "cur", "day_of_month", {"day": 25}, 0, None, True)]
STREAMS = [{"id": "s1", "key": "SALARY", "primary": True, "rule": "day_of_month", "anchor": {"day": 25}, "last_date": "2026-12-25", "next_date": "2027-01-25", "median_cents": 240000}]


def test_the_paydays_follow_the_confirmed_schedule_and_fall_back_with_a_note():
    days, notes = AR.paydays(SCH, STREAMS, TODAY, 3, "per_payday", None)
    assert [d.isoformat() for d in days] == ["2027-01-25", "2027-02-25", "2027-03-25"] and notes == []
    fb, n2 = AR.paydays([], [], TODAY, 3, "per_month", date(2027, 1, 31))
    assert [d.isoformat() for d in fb] == ["2027-01-31", "2027-02-28", "2027-03-31"] and "no income schedule" in n2[0]
    biweekly = [Schedule("s2", "cur", "every_n_weeks", {"days": 14}, 0, None, True)]
    st = [{"id": "s2", "key": "PAY", "primary": True, "rule": "every_n_weeks", "anchor": {"days": 14}, "last_date": "2027-01-08", "next_date": "2027-01-22", "median_cents": 100000}]
    each, _ = AR.paydays(biweekly, st, TODAY, 2, "per_payday", None)
    first, _ = AR.paydays(biweekly, st, TODAY, 2, "per_month", None)
    assert [d.isoformat() for d in each] == ["2027-01-22", "2027-02-05", "2027-02-19"] and len(first) == 2 and first[0].month == 1 and first[1].month == 2


def test_the_debts_without_a_balance_are_named_and_a_quarterly_loan_is_monthly():
    debts = [DebtTerm("1", "Card", 5000, "card", 2000, 5, 200000), DebtTerm("2", "Old", 100, "other", 0, None, None),
             DebtTerm("liability:x", "", 30000, "loan", 300, None, 900000, "x", "", "quarter")]
    p, skipped, notes = AR.debt_params(debts, DebtPlan("snowball", 2500, False), {}, TODAY)
    assert [d["id"] for d in p["debts"]] == ["1", "liability:x"] and p["debts"][1]["min_payment_cents"] == 10000 and skipped == [{"id": "2", "label": "Old", "why": "no balance is known"}]
    assert (p["strategy"], p["extra_cents"], p["roll_freed_minimums"], p["start"]) == ("snowball", 2500, False, "2027-01") and any("every quarter" in n for n in notes)
    q, _, _ = AR.debt_params(debts, DebtPlan("snowball", 2500, False), {"strategy": "custom", "extra_cents": 0, "roll": True, "order": ["liability:x", "ghost"]}, TODAY)
    assert (q["strategy"], q["extra_cents"], q["roll_freed_minimums"], q["order"]) == ("custom", 0, True, ["liability:x"])
    assert AP.debt_payoff(q)["strategy"] == "custom"


# ── the saved plan ──────────────────────────────────────────────────────────

class _Ctx(Ctx):
    def __init__(self, g, s):
        self._g, self._s = g, s
        self.actor = "person"

    async def get(self, name):
        return {"goalsrc": self._g, "settings": self._s}[name]


def test_the_plan_is_previewed_saved_once_stale_safe_and_audited():
    g, s = MemoryGoals(), MemorySettings()
    ctx, op = _Ctx(g, s), OPS["debt_plan_set"]
    a = op.validate({"strategy": "snowball", "extra_cents": 10000})
    assert a == {"action": "set", "strategy": "snowball", "extra_cents": 10000, "roll_freed_minimums": True, "order": []}
    prep = run(op.prepare(ctx, "alice", a))
    assert "pays nothing" in prep.preview and "snowball" in prep.preview and run(g.debt_plan("alice")) is None                  # a preview writes nothing
    assert run(op.execute(ctx, "alice", {**a, "rev": prep.rev})).startswith("Done")
    assert run(g.debt_plan("alice")) == DebtPlan("snowball", 10000, True, ())
    assert run(op.execute(ctx, "alice", a)) == "It was already like that."
    assert run(g.debt_plan("bob")) is None and [x[2] for x in s.audits] == ["debt_plan_set"]
    with pytest.raises(StaleRequest):
        run(op.execute(ctx, "alice", {**a, "extra_cents": 5, "rev": prep.rev}))
    run(op.execute(ctx, "alice", op.validate({"action": "clear"})))
    assert run(g.debt_plan("alice")) is None and [x[2] for x in s.audits][-1] == "debt_plan_clear"
    for bad in ({"strategy": "random"}, {"extra_cents": -1}, {"extra_cents": 1.5}, {"roll_freed_minimums": "yes"}, {"strategy": "snowball", "order": ["a"]}, {"strategy": "custom", "order": ["a", "a"]},
                {"action": "wipe"}, {"surprise": 1}):
        with pytest.raises(OpError):
            op.validate(bad)
    assert op.validate({"strategy": "custom", "order": ["2", "liability:x"]})["order"] == ["2", "liability:x"]


def test_the_schema_is_additive_and_the_rollback_drops_only_its_own():
    import re
    code = lambda n: re.sub(r"--[^\n]*", "", (HERE / "finance_agent" / "native" / n).read_text())  # noqa: E731
    up, down = code("schema_plan_cf13.sql"), code("schema_plan_cf13_rollback.sql")
    assert "CREATE TABLE IF NOT EXISTS finance.debt_plan" in up and "DROP TABLE IF EXISTS finance.debt_plan" in down and "finance.debt_terms" not in up + down
    assert "schema_plan_cf13.sql" in (HERE / "finance_agent" / "native" / "store.py").read_text()


# ── the routes and the flags ────────────────────────────────────────────────

ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_APPENDIX": "1",
       "FINANCE_PLAN_CASHFLOW_ROLES": "1"}
PAY = {"period": {"start": "2026-12-26", "end": "2027-01-25", "basis": "schedule", "days_total": 30, "days_elapsed": 15, "days_left": 15}, "streams": STREAMS}


@pytest.fixture
def cf(client, monkeypatch):
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    from finance_agent.view import cashflow_routes
    g = MemoryGoals()
    g.known["alice"] = {"g1": GoalTerm("g1", "Trip", 20000, "per_month", "", False, date(2027, 6, 30))}
    run(g.put_debt("alice", DebtTerm("", "Card", 5000, "card", 2000, 5, 200000)))
    run(g.put_debt("alice", DebtTerm("", "Unknown balance", 100, "other", 0, None, None)))
    for n, v in (("native_store", MemoryStore()), ("plan_settings", MemorySettings()), ("plan_goalsrc", g), ("plan_roles", MemoryRoles())):
        setattr(st, n, v)
        setattr(st, n + "_ready", True)
    run(st.plan_roles.replace_roles("alice", "cur", [RoleRow("cur", "income")]))
    run(st.plan_roles.set_schedule("alice", SCH[0]))

    async def facts(request, who):
        return TODAY, [], PAY, await cashflow_routes.runtime.person_setting(request, who.user)
    monkeypatch.setattr(cashflow_routes, "_reserve_facts", facts)
    monkeypatch.setattr(appmod, "oggi", lambda: TODAY)
    yield client, st
    for k in ("native_store", "plan_settings", "plan_goalsrc", "plan_roles"):
        setattr(st, k, None)
        setattr(st, k + "_ready", None)


def test_the_routes_are_hidden_until_the_appendix_part_the_person_and_the_switch_are_on(cf, monkeypatch):
    c, _ = cf
    urls = (P + "/cashflow/goals/g1/whatif?target_cents=100000", P + "/cashflow/debts/whatif")
    assert all(c.get(u).status_code == 404 for u in urls)
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert all(c.get(u).status_code == 404 for u in urls)
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True})
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_APPENDIX")
    body = {"operation": "debt_plan_set", "args": {"strategy": "snowball"}}
    assert all(c.get(u).status_code == 404 for u in urls) and c.post(P + "/native/plan/prepare", json=body).status_code == 404
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_APPENDIX", "1")
    assert all(c.get(u).status_code == 200 for u in urls)
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "cashflow" in p]


def test_the_goal_route_end_to_end(cf):
    c, _ = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    r = c.get(P + "/cashflow/goals/g1/whatif?target_cents=100000&current_cents=10000&extra=0,10000&months=12")
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["capability"] == "cashflow" and got["unit"] == "cents" and got["estimate"] is True and got["kind"] == "per_month" and got["goal"] == "g1"
    assert got["contribution_cents"] == 20000 and got["paydays"] == 12 and got["target_date"] == "2027-06-30"                    # the goal's own contribution and date
    assert got["eta"] == "2027-05-25" and got["periods"] == 5 and got["what_if"][1]["eta"] == "2027-03-25" and got["what_if"][1]["days_saved"] == 61
    assert got["required_per_payday_cents"] == 15000 and got["what_if"][0]["gap_per_payday_cents"] == 0                          # 90000 over the 6 paydays to 30 June
    assert c.get(P + "/cashflow/goals/nope/whatif?target_cents=100000").status_code == 404
    assert c.get(P + "/cashflow/goals/g1/whatif?target_cents=0").status_code == 422
    assert c.get(P + "/cashflow/goals/g1/whatif?target_cents=5&extra=1,x").status_code == 422
    assert c.get(P + "/cashflow/goals/g1/whatif?target_cents=5&extra=-1").status_code == 422
    assert c.get(P + "/cashflow/goals/g1/whatif?target_cents=100000", headers={"X-Brain-User": "bob"}).status_code == 404       # bob never switched it on


def test_the_debt_route_the_saved_plan_and_the_write(cf):
    c, st = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    got = c.get(P + "/cashflow/debts/whatif").json()
    assert [d["id"] for d in got["debts"]] == ["1"] and got["skipped"][0]["why"] == "no balance is known" and got["saved_plan"] is None and got["strategy"] == "avalanche"
    body = {"operation": "debt_plan_set", "args": {"strategy": "snowball", "extra_cents": 10000}}
    p = c.post(P + "/native/plan/prepare", json=body)
    assert p.status_code == 200 and "pays nothing" in p.json()["preview"] and run(st.plan_goalsrc.debt_plan("alice")) is None
    assert c.post(P + "/native/plan/write", json={"operation": "debt_plan_set", "args": {**body["args"], "rev": p.json()["rev"]}}).status_code == 200
    saved = c.get(P + "/cashflow/debts/whatif").json()
    assert saved["strategy"] == "snowball" and saved["extra_cents"] == 10000 and saved["saved_plan"]["extra_cents"] == 10000
    assert saved["months_saved"] > 0 and saved["totals"]["months"] < saved["baseline"]["months"]
    q = c.get(P + "/cashflow/debts/whatif?extra_cents=0&roll=false&strategy=avalanche").json()
    assert (q["strategy"], q["extra_cents"], q["roll_freed_minimums"]) == ("avalanche", 0, False)
    assert c.get(P + "/cashflow/debts/whatif?strategy=random").status_code == 422
    # nothing of the spendable amount moves: the debt's minimum is what it was
    assert run(st.plan_goalsrc.debts("alice"))[0].min_payment_cents == 5000
    assert c.post(P + "/native/plan/write", json={"operation": "debt_plan_set", "args": {"strategy": "random"}}).status_code == 422
