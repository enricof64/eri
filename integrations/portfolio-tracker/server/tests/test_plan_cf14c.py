# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF14c (docs/dev/eri-finance-cashflow.md 23): the activity's own reserves, its forecast pool and the per-role report. Pure functions and the two hidden read routes.
Invented data only; the personal spendable amount is never an input (23.2)."""
import asyncio
import re
from datetime import date
from pathlib import Path

import pytest

from finance_agent import app as appmod
from finance_agent.plan import cashflow_activity as CA, cashflow_activity_plan as CP
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_activity import Activity, Book, MemoryActivity, TaxRule
from finance_agent.plan.store_roles import MemoryRoles, RoleRow
from finance_agent.plan.types import PlanTx

HERE = Path(__file__).resolve().parents[1]
P = "/app/view/v1"
TODAY = date(2027, 6, 15)


def run(c):
    return asyncio.run(c)


def tx(i, day, cents, account="let", tipo="", pending=False):
    return PlanTx(i, day, cents, account, tipo=tipo, pending=pending)


def book(tax=TaxRule()):
    return Book(Activity(1, "Flat", "rental"), {"rent": "income", "tax": "cost", "fix": "cost"}, {f"t{i}": "tax" if i == 0 else "fix" for i in range(40)}, tax)


def history():
    out = []
    for k in range(1, 13):                                     # twelve months of rent, ending 2027-06 .. starting 2026-07
        y, m = (2026, 6 + k) if 6 + k <= 12 else (2027, 6 + k - 12)
        out.append(tx(f"r{k}", date(y, m, 5), 100000))
    out.append(tx("t0", date(2026, 10, 10), -120000))                                   # the yearly property tax: one month in twelve -> lumpy
    for k in range(1, 9):                                                               # a monthly fee in 8 of the 12 months: regular
        out.append(tx(f"f{k}", date(2026, 7 + (k - 1) % 6, 20) if k <= 6 else date(2027, k - 6, 21), -5000))
    return out


ASSIGN = {"t0": "tax", **{f"f{k}": "fix" for k in range(1, 9)}}


def led(tax=TaxRule()):
    b = Book(Activity(1, "Flat", "rental"), {"rent": "income", "tax": "cost", "fix": "cost"}, ASSIGN, tax)
    return CA.ledger(b, history(), ["let"], date(2026, 7, 1), TODAY)


def test_a_lumpy_cost_gets_a_reserve_and_a_regular_one_does_not():
    out = CP.reserves(led(), TODAY, {"method": "none"})
    by = {c["key"]: c for c in out["categories"]}
    assert by["tax"]["lumpy"] and by["tax"]["per_month_cents"] == 10000 and by["tax"]["months_with_cost"] == 1
    assert not by["fix"]["lumpy"] and by["fix"]["per_month_cents"] == 0 and out["set_aside_per_month_cents"] == 10000
    assert out["history_months"] == 12 and out["tax"]["ytd_cents"] == 0


def test_the_forecast_carries_the_averages_and_holds_back_the_tax():
    t = TaxRule("percent_of_net", 2000)
    out = CP.forecast(led(t), TODAY, {"method": "percent_of_net", "rate_bp": 2000, "amount_cents": 0}, 500000, 6)
    income, cost = 1200000, 120000 + 8 * 5000
    net = (income - cost + 6) // 12                                                      # half up
    assert out["avg_net_cents"] == net == 86667 and out["tax_per_month_cents"] == (net * 2000 + 5000) // 10000 == 17333
    first, last = out["months"][0], out["months"][-1]
    assert first["month"] == "2027-07" and last["month"] == "2027-12" and first["cash_cents"] == 500000 + net and last["cash_cents"] == 500000 + 6 * net
    assert all(isinstance(v, int) for m in out["months"] for v in (m["net_cents"], m["cash_cents"], m["held_cents"], m["free_cents"]))
    assert out["sweepable_per_month_cents"] == net - 17333 and out["reserves_per_month_cents"] == 10000 and out["notes"] == []


def test_the_held_tax_resets_at_the_new_year_and_unknowns_are_said():
    out = CP.forecast(led(TaxRule("fixed_per_period", 0, 10000)), TODAY, {"method": "fixed_per_period", "amount_cents": 10000}, None, 8)
    held = {m["month"]: m["held_cents"] for m in out["months"]}
    assert held["2027-07"] > 0 and held["2028-01"] == 10000 and out["months"][0]["cash_cents"] is None and any("unknown" in n for n in out["notes"])
    comp = CP.forecast(led(TaxRule("computed")), TODAY, {"method": "computed"}, 0, 2)
    assert comp["tax_per_month_cents"] is None and comp["months"][0]["tax_reserve_cents"] is None and any("tax module" in n for n in comp["notes"])
    thin = CP.forecast(CA.ledger(book(), [tx("a", date(2027, 6, 2), 1000)], ["let"], date(2027, 6, 1), TODAY), TODAY, {"method": "none"}, 0, 1)
    assert any("three months" in n for n in thin["notes"])
    with pytest.raises(ValueError):
        CP.forecast(led(), TODAY, {"method": "none"}, 0, 0)


def test_a_loss_sets_nothing_aside_and_sweeps_nothing():
    b = Book(Activity(1, "Flat", "rental"), {}, {}, TaxRule("percent_of_net", 3000))
    out = CP.forecast(CA.ledger(b, [tx("c", date(2027, 5, 3), -90000)], ["let"], date(2027, 5, 1), TODAY), TODAY, {"method": "percent_of_net", "rate_bp": 3000}, 0, 1)
    assert out["avg_net_cents"] < 0 and out["tax_per_month_cents"] == 0 and out["sweepable_per_month_cents"] == 0


def test_the_role_report_separates_roles_and_never_counts_own_transfers_as_flows():
    rows = [("pay", "income"), ("main", "spending"), ("let", "side_activity"), ("main", "savings")]
    xs = [tx("1", date(2027, 6, 1), 300000, "pay"), tx("2", date(2027, 6, 2), -80000, "main"), tx("3", date(2027, 6, 3), -50000, "pay", "trasferimento"),
          tx("4", date(2027, 6, 3), 50000, "main", "trasferimento"), tx("5", date(2027, 6, 5), 90000, "let"), tx("6", date(2027, 5, 31), 1, "let"), tx("7", date(2027, 6, 6), -5, "let", pending=True)]
    got = CP.role_report(rows, xs, "2027-06")
    by = {r["role"]: r for r in got["roles"]}
    assert [r["role"] for r in got["roles"]] == ["income", "spending", "side_activity", "savings"]
    assert by["income"]["in_cents"] == 300000 and by["income"]["transfers_cents"] == 50000 and by["income"]["out_cents"] == 0
    assert by["spending"]["out_cents"] == 80000 and by["spending"]["net_cents"] == -80000 and by["savings"]["out_cents"] == 80000 and any("several roles" in n for n in got["notes"])
    assert by["side_activity"]["in_cents"] == 90000 and by["side_activity"]["movements"] == 1


def test_nothing_in_the_personal_numbers_reads_the_activity_plan():
    srcs = [p for p in (HERE / "finance_agent" / "plan").glob("cashflow_*.py") if p.name not in ("cashflow_activity.py", "cashflow_activity_plan.py")]
    for p in srcs:
        assert not re.search(r"import[^\n]*cashflow_activity|from \.cashflow_activity", p.read_text()), p.name                # 23.2: the activity feeds no personal number


ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_ACTIVITY": "1"}
PAY = {"period": {"start": "2027-05-26", "end": "2027-06-25", "basis": "schedule", "days_total": 31, "days_elapsed": 20, "days_left": 11}, "streams": []}


@pytest.fixture
def cf(client, monkeypatch):
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    from finance_agent.plan import loaders
    from finance_agent.view import cashflow_routes, plan_env_routes
    act, roles = MemoryActivity(), MemoryRoles()
    aid = run(act.create("alice", "Flat", "rental"))
    run(act.set_category("alice", aid, "tax", "cost"))
    for ref, key in ASSIGN.items():
        run(act.assign("alice", aid, ref, key))
    run(act.set_tax_rule("alice", aid, TaxRule("percent_of_net", 2000)))
    run(roles.set_role("alice", RoleRow("let", "side_activity", activity_id=aid)))
    run(roles.set_role("alice", RoleRow("main", "spending")))
    for n, v in (("native_store", MemoryStore()), ("plan_settings", MemorySettings()), ("plan_activity", act), ("plan_roles", roles)):
        setattr(st, n, v)
        setattr(st, n + "_ready", True)

    async def facts(request, who):
        return TODAY, history(), PAY, await cashflow_routes.runtime.person_setting(request, who.user)

    async def accts(request, person):
        return {"let": object(), "main": object()}

    async def accounts(request, who):
        return [], {"let": 500000, "main": 70000}, {}
    monkeypatch.setattr(loaders, "accounts_of", accts)
    monkeypatch.setattr(cashflow_routes, "_reserve_facts", facts)
    monkeypatch.setattr(plan_env_routes, "_accounts", accounts)
    monkeypatch.setattr(appmod, "oggi", lambda: TODAY)
    yield client, st, aid
    for k in ("native_store", "plan_settings", "plan_activity", "plan_roles"):
        setattr(st, k, None)
        setattr(st, k + "_ready", None)


def test_the_new_routes_are_hidden_until_everything_is_on(cf, monkeypatch):
    c, _, aid = cf
    urls = (P + f"/cashflow/activities/{aid}/plan", P + "/cashflow/role-report")
    assert all(c.get(u).status_code == 404 for u in urls)
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_ACTIVITY")
    assert all(c.get(u).status_code == 404 for u in urls)
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_ACTIVITY", "1")
    assert all(c.get(u).status_code == 200 for u in urls)
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "activit" in p or "role-report" in p]


def test_the_plan_route_end_to_end_and_person_scope(cf):
    c, _, aid = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    r = c.get(P + f"/cashflow/activities/{aid}/plan?months=3")
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["unit"] == "cents" and got["estimate"] is True and got["accounts"] == 1 and len(got["forecast"]["months"]) == 3
    assert got["forecast"]["months"][0]["cash_cents"] == 500000 + got["forecast"]["avg_net_cents"]                    # the activity account only: not the spending one
    assert got["reserves"]["set_aside_per_month_cents"] == 10000
    assert c.get(P + f"/cashflow/activities/{aid + 1}/plan").status_code == 404
    assert c.get(P + f"/cashflow/activities/{aid}/plan?months=25").status_code == 422
    assert c.get(P + f"/cashflow/activities/{aid}/plan", headers={"X-Brain-User": "bob"}).status_code == 404


def test_the_role_report_route(cf):
    c, _, aid = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    got = c.get(P + "/cashflow/role-report?month=2027-06").json()
    assert got["month"] == "2027-06" and {r["role"] for r in got["roles"]} == {"side_activity", "spending"}
    assert got["activities"][0]["label"] == "Flat" and got["activities"][0]["income_cents"] == 100000
    assert c.get(P + "/cashflow/role-report?month=2027-13").status_code == 422
    assert "role" in c.get(P + "/cashflow/role-report").json()["roles"][0]


def test_the_list_carries_categories_rules_and_the_tax_rule_of_this_persons_activities_only(cf):
    c, st, aid = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    run(st.plan_activity.add_rule("alice", aid, "tax", {"merchant": "town hall"}, 7))
    run(st.plan_activity.create("bob", "Bob's flat"))
    got = c.get(P + "/cashflow/activities").json()["activities"]
    assert [a["label"] for a in got] == ["Flat"]
    assert got[0]["categories"] == [{"key": "tax", "kind": "cost"}] and got[0]["tax"] == {"method": "percent_of_net", "rate_bp": 2000, "amount_cents": 0}
    assert [(r["category_key"], r["priority"], r["conditions"]) for r in got[0]["rules"]] == [("tax", 7, {"merchant": "town hall"})]
