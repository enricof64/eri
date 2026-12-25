# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF14, first slice (docs/dev/eri-finance-cashflow.md 23): the activity ledger. The store (person scope, one activity per transaction), the pure ledger
(what belongs to the activity, internal transfers left out, the interim tax reserve, integer cents), the schema and the hidden read routes (off by default). Invented data only."""
import asyncio
import re
from datetime import date
from pathlib import Path

import pytest

from finance_agent import app as appmod
from finance_agent.plan import cashflow_activity as CA, flags
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_activity import Activity, Book, MemoryActivity, TaxRule
from finance_agent.plan.store_roles import MemoryRoles, RoleRow
from finance_agent.plan.types import PlanTx

HERE = Path(__file__).resolve().parents[1]
P = "/app/view/v1"
TODAY = date(2027, 3, 20)


def run(c):
    return asyncio.run(c)


def tx(i, day, cents, account="let", tipo="", pending=False):
    return PlanTx(i, day, cents, account, tipo=tipo, pending=pending)


def book(tax=TaxRule(), assigned=None):
    return Book(Activity(1, "Flat", "rental"), {"rent": "income", "repairs": "cost", "sofa": "capital", "setaside": "tax_reserve"}, assigned or {}, tax)


TXS = [tx("a", date(2027, 1, 5), 90000), tx("b", date(2027, 1, 9), -15000), tx("c", date(2027, 2, 5), 90000), tx("d", date(2027, 2, 12), -4000, "main"),
       tx("e", date(2027, 2, 20), -50000, "let", "trasferimento"), tx("f", date(2027, 3, 5), 90000, pending=True), tx("g", date(2027, 3, 8), -60000, "main"),
       tx("h", date(2027, 1, 30), -7000, "main"), tx("o", date(2026, 12, 31), 5000)]
ASSIGNED = {"d": "repairs", "g": "sofa", "x1": "rent"}


def test_what_belongs_to_the_activity_and_what_does_not():
    out = CA.ledger(book(assigned=ASSIGNED), TXS, ["let"], date(2027, 1, 1), date(2027, 3, 31))
    by = {m["month"]: m for m in out["months"]}
    assert by["2027-01"]["income_cents"] == 90000 and by["2027-01"]["cost_cents"] == 15000 and by["2027-01"]["net_cents"] == 75000      # h is on the spending account, not assigned
    assert by["2027-02"]["cost_cents"] == 4000 and by["2027-02"]["income_cents"] == 90000                                             # d assigned; e is an own transfer
    assert "2027-03" in by and by["2027-03"]["capital_cents"] == 60000 and by["2027-03"]["income_cents"] == 0 and by["2027-03"]["net_cents"] == 0   # f pending, g capital
    assert "2026-12" not in by                                                                                                          # outside the window


def test_the_year_adds_up_and_the_figures_are_integers():
    out = CA.ledger(book(assigned=ASSIGNED), TXS, ["let"], date(2027, 1, 1), date(2027, 3, 31))
    y = out["years"][0]
    assert y["year"] == "2027" and y["income_cents"] == 180000 and y["cost_cents"] == 19000 and y["net_cents"] == 161000 and y["capital_cents"] == 60000
    assert all(isinstance(m[k], int) for m in out["months"] for k in ("income_cents", "cost_cents", "net_cents", "tax_reserve_cents"))


def test_the_interim_tax_reserve_methods():
    pct = CA.ledger(book(TaxRule("percent_of_net", 1550), ASSIGNED), TXS, ["let"], date(2027, 1, 1), date(2027, 2, 28))
    assert [m["tax_reserve_cents"] for m in pct["months"]] == [(75000 * 1550 + 5000) // 10000, (86000 * 1550 + 5000) // 10000] == [11625, 13330]
    assert any("stop-gap" in n for n in pct["notes"])
    loss = CA.ledger(book(TaxRule("percent_of_net", 3000)), [tx("z", date(2027, 1, 2), -20000)], ["let"], date(2027, 1, 1), date(2027, 1, 31))
    assert loss["months"][0]["net_cents"] == -20000 and loss["months"][0]["tax_reserve_cents"] == 0            # a loss sets nothing aside
    fixed = CA.ledger(book(TaxRule("fixed_per_period", 0, 12000), ASSIGNED), TXS, ["let"], date(2027, 1, 1), date(2027, 2, 28))
    assert [m["tax_reserve_cents"] for m in fixed["months"]] == [12000, 12000] and fixed["years"][0]["tax_reserve_cents"] == 24000
    computed = CA.ledger(book(TaxRule("computed")), TXS, ["let"], date(2027, 1, 1), date(2027, 2, 28))
    assert all(m["tax_reserve_cents"] is None for m in computed["months"]) and computed["years"][0]["tax_reserve_cents"] is None and any("tax module" in n for n in computed["notes"])


def test_an_empty_period_says_so():
    out = CA.ledger(book(), [], ["let"], date(2027, 1, 1), date(2027, 1, 31))
    assert out["months"] == [] and out["years"] == [] and "no movement" in out["notes"][0]


def test_the_store_is_person_scoped_and_a_transaction_has_one_activity():
    s = MemoryActivity()
    a, b = run(s.create("alice", "Flat", "rental")), run(s.create("alice", "Gig", "self_employed"))
    z = run(s.create("bob", "Bob's"))
    assert run(s.book("bob", a)) is None and run(s.book("alice", z)) is None and [x.id for x in run(s.activities("alice"))] == [a, b]
    assert run(s.set_category("alice", a, "rent", "income")) and not run(s.set_category("bob", a, "rent", "income"))
    assert run(s.assign("alice", a, "t1", "rent")) and run(s.assign("alice", b, "t1", "")) and not run(s.assign("bob", a, "t2"))
    assert run(s.book("alice", a)).assigned == {} and run(s.book("alice", b)).assigned == {"t1": ""}
    assert run(s.set_tax_rule("alice", a, TaxRule("percent_of_net", 1000))) and run(s.book("alice", a)).tax.rate_bp == 1000


def test_the_schema_is_additive_and_the_rollback_drops_only_its_own():
    code = lambda n: re.sub(r"--[^\n]*", "", (HERE / "finance_agent" / "native" / n).read_text())  # noqa: E731
    up, down = code("schema_plan_cf14.sql"), code("schema_plan_cf14_rollback.sql")
    for t in ("side_activity", "side_activity_category", "side_activity_assign", "side_activity_tax_rule"):
        assert f"CREATE TABLE IF NOT EXISTS finance.{t} " in up and f"DROP TABLE IF EXISTS finance.{t};" in down
    assert not re.search(r"finance\.activity\b", up + down)                              # finance.activity is the portfolio journal: never touched
    assert "ALTER" not in up and "finance.account_role" not in up + down and "schema_plan_cf14.sql" in (HERE / "finance_agent" / "native" / "store.py").read_text()


def test_the_part_is_off_by_default(monkeypatch):
    for k in ("FINANCE_PLAN_ENABLED", "FINANCE_PLAN_CASHFLOW", "FINANCE_PLAN_CASHFLOW_ACTIVITY"):
        monkeypatch.delenv(k, raising=False)
    assert flags.cashflow_part("ACTIVITY") is False
    monkeypatch.setenv("FINANCE_PLAN_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW", "1")
    assert flags.cashflow_part("ACTIVITY") is False


# ── the routes ──────────────────────────────────────────────────────────────

ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_ACTIVITY": "1"}
PAY = {"period": {"start": "2027-02-26", "end": "2027-03-25", "basis": "schedule", "days_total": 28, "days_elapsed": 22, "days_left": 6}, "streams": []}


@pytest.fixture
def cf(client, monkeypatch):
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    from finance_agent.view import cashflow_routes
    act, roles = MemoryActivity(), MemoryRoles()
    aid = run(act.create("alice", "Flat", "rental"))
    run(act.set_category("alice", aid, "repairs", "cost"))
    run(act.assign("alice", aid, "d", "repairs"))
    run(act.set_tax_rule("alice", aid, TaxRule("percent_of_net", 1000)))
    run(act.create("bob", "Bob's flat"))
    for n, v in (("native_store", MemoryStore()), ("plan_settings", MemorySettings()), ("plan_activity", act), ("plan_roles", roles)):
        setattr(st, n, v)
        setattr(st, n + "_ready", True)

    async def facts(request, who):
        return TODAY, TXS, PAY, await cashflow_routes.runtime.person_setting(request, who.user)
    from finance_agent.plan import loaders

    async def accts(request, person):
        return {"let": object(), "main": object()}
    monkeypatch.setattr(loaders, "accounts_of", accts)
    monkeypatch.setattr(cashflow_routes, "_reserve_facts", facts)
    monkeypatch.setattr(appmod, "oggi", lambda: TODAY)
    yield client, st, aid
    for k in ("native_store", "plan_settings", "plan_activity", "plan_roles"):
        setattr(st, k, None)
        setattr(st, k + "_ready", None)


def test_the_routes_are_hidden_until_the_part_the_person_and_the_switch_are_on(cf, monkeypatch):
    c, _, aid = cf
    urls = (P + "/cashflow/activities", P + f"/cashflow/activities/{aid}/ledger")
    assert all(c.get(u).status_code == 404 for u in urls)
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert all(c.get(u).status_code == 404 for u in urls)
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True})
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_ACTIVITY")
    assert all(c.get(u).status_code == 404 for u in urls)
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_ACTIVITY", "1")
    assert all(c.get(u).status_code == 200 for u in urls)
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "activit" in p]


def test_the_ledger_route_end_to_end_and_person_scope(cf, monkeypatch):
    c, st, aid = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    assert [a["label"] for a in c.get(P + "/cashflow/activities").json()["activities"]] == ["Flat"]                  # never Bob's
    run(st.plan_roles.set_role("alice", RoleRow("let", "side_activity", activity_id=aid)))
    r = c.get(P + f"/cashflow/activities/{aid}/ledger?months=3")
    assert r.status_code == 200, r.text
    got = r.json()
    by = {m["month"]: m for m in got["months"]}
    assert got["unit"] == "cents" and got["estimate"] is True and got["accounts"] == 1 and got["from"] == "2027-01-01" and got["to"] == "2027-03-20"
    assert by["2027-01"]["net_cents"] == 75000 and by["2027-01"]["tax_reserve_cents"] == 7500 and by["2027-02"]["cost_cents"] == 4000
    assert c.get(P + f"/cashflow/activities/{aid + 1}/ledger").status_code == 404                                       # Bob's, not Alice's
    assert c.get(P + f"/cashflow/activities/{aid}/ledger?months=0").status_code == 422
    assert c.get(P + f"/cashflow/activities/{aid}/ledger", headers={"X-Brain-User": "bob"}).status_code == 404       # bob never switched it on
