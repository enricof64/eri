# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF16, first slice (docs/dev/eri-finance-cashflow.md 25, 27.4): the income model, behind `FINANCE_PLAN_CASHFLOW_INCOME` (off). Roles, sources and
versions, pair and shared income, the validators, the expected credits, the interim tax reserve that feeds the forecast. Invented people (alice, bob) and invented amounts only:
no value of any tax pack is repeated here, the engine's answer is a canned reply."""
import asyncio
import json
import re
from datetime import date
from pathlib import Path

import httpx
import pytest

from finance_agent import app as appmod
from finance_agent.plan import cashflow_forecast_read as FR, cashflow_income as CI, flags, store_income
from finance_agent.plan.cashflow_income import Component, Source, Version
from finance_agent.plan.store_income import MemoryIncome
from finance_agent.plan.store_roles import MemoryRoles, RoleRow, Schedule
from finance_agent.plan.types import PlanAccount
from finance_agent.tax import model as TM
from finance_agent.tax.store import MemoryTax

import test_plan_cf6 as t6

HERE = Path(__file__).resolve().parents[1]
P = "/app/view/v1"
TODAY = date(2027, 1, 10)
MARK = "ZORBLAX-MARKER-16"


def run(c):
    return asyncio.run(c)


def d(s):
    return date.fromisoformat(s)


def ver(frm="2026-01-01", gross=300000, net=240000, ded=60000, withheld=40000, comps=(), freq="monthly", anchor="2026-01-25", cur="EUR"):
    return Version(d(frm), cur, freq, d(anchor), gross, net, ded, withheld, tuple(comps))


def src(owner="alice", versions=None, shares=(), sid=1, tax_kind="employment", account="cur", state="active"):
    return Source(sid, owner, MARK, "employer", account, tax_kind, state, tuple(versions if versions is not None else [ver()]), tuple(shares))


# ── validators ────────────────────────────────────────────────────────────────

def codes(res, level):
    return {c["code"] for c in res["checks"] if c["level"] == level}


def test_net_must_be_gross_minus_deductions_within_the_tolerance():
    assert CI.check_version(ver())["ok"]
    near = CI.check_version(ver(net=240000 + 1500))                     # tolerance is max(1.00, 0.5%) of 3000.00 = 15.00
    assert near["ok"] and "net" in codes(near, "ok")
    off = CI.check_version(ver(net=240000 + 1501))
    assert not off["ok"] and "net" in codes(off, "fail")
    small = CI.check_version(ver(gross=1000, net=800, ded=100, withheld=0))   # the floor of 1.00 applies to small amounts
    assert small["ok"]
    assert "withheld" in codes(CI.check_version(ver(withheld=70000)), "fail")


def test_currency_frequency_components_duplicates_order_and_plausibility():
    assert "currency" in codes(CI.check_version(ver(cur="eur")), "fail")
    bad = CI.check_version(ver(comps=[Component("extra_month", "fixed", 100, 100, 100, 0)]))
    assert "component" in codes(bad, "fail")                              # an extra month has its month
    bad = CI.check_version(ver(comps=[Component("bonus", "variable", 100, 200, 300, 6)]))
    assert "component" in codes(bad, "fail")                              # low <= expected <= high
    assert CI.check_version(ver(comps=[Component("bonus", "variable", 200, 100, 300, 6, 5000)]))["ok"]
    assert "duplicate" in codes(CI.check_version(ver("2026-06-01"), existing=[d("2026-06-01")]), "fail")
    prev = ver("2026-01-01")
    assert "order" in codes(CI.check_version(ver("2025-12-01"), prev), "fail")
    raised = CI.check_version(ver("2026-07-01", gross=420000, net=336000, ded=84000, withheld=56000), prev)
    assert raised["ok"] and "plausibility" in codes(raised, "warn")        # +40% is flagged, not refused
    assert "plausibility" not in codes(CI.check_version(ver("2026-07-01", gross=320000, net=256000, ded=64000, withheld=42000), prev), "warn")
    assert "amount" in codes(CI.check_version(Version(d("2026-01-01"), "EUR", "monthly", d("2026-01-25"), -1, 0)), "fail")


# ── pairs and shared income ───────────────────────────────────────────────────

def test_shares_are_basis_points_summing_to_ten_thousand_with_the_owner_in():
    assert CI.check_shares("alice", {"alice": 6000, "bob": 4000}) is None
    for bad in ({"alice": 6000, "bob": 3000}, {"bob": 10000}, {"alice": 10001, "bob": -1}, {"alice": 5000.0, "bob": 5000}):
        assert CI.check_shares("alice", bad)


def test_a_split_conserves_every_cent_whoever_asks_and_a_tie_goes_to_the_owner():
    s = src(shares=(("alice", 3333), ("bob", 3333), ("carol", 3334)))
    for cents in (0, 1, 2, 100, 100001, 240000):
        parts = [CI.person_cents(s, cents, p) for p in ("alice", "bob", "carol")]
        assert sum(parts) == cents and CI.person_cents(s, cents, "dave") == 0
    even = src(shares=(("alice", 5000), ("bob", 5000)))
    assert (CI.person_cents(even, 101, "alice"), CI.person_cents(even, 101, "bob")) == (51, 50)
    assert CI.person_cents(src(), 777, "alice") == 777 and CI.person_cents(src(), 777, "bob") == 0


def test_a_person_the_source_is_shared_with_sees_only_their_part():
    s = src(shares=(("alice", 6000), ("bob", 4000)))
    v = CI.view(s, "bob")
    assert v == {"id": 1, "owner": False, "kind": "employer", "state": "active", "share_bp": 4000, "net_cents": 96000, "currency": "EUR", "pay_frequency": "monthly"}
    assert MARK not in json.dumps(v) and "gross" not in json.dumps(v) and "alice" not in json.dumps(v)
    assert CI.view(s, "alice")["owner"] is True and CI.view(s, "alice")["label"] == MARK
    assert CI.view(src(), "bob")["share_bp"] == 0


def test_the_store_scopes_everything_to_the_person_and_a_sharer_never_writes():
    st = MemoryIncome()
    sid = run(st.create("alice", MARK, "employer", "cur", "employment"))
    assert run(st.add_version("alice", sid, ver()))
    assert not run(st.add_version("alice", sid, ver()))                   # history is never edited: the same start date is refused
    assert not run(st.add_version("bob", sid, ver("2026-06-01")))         # not bob's: «unknown»
    assert run(st.sources("bob")) == [] and not run(st.set_shares("bob", sid, {"bob": 10000}))
    assert not run(st.set_shares("alice", sid, {"alice": 6000, "bob": 3000}))
    assert run(st.set_shares("alice", sid, {"alice": 6000, "bob": 4000}))
    assert [s.id for s in run(st.sources("bob"))] == [sid]
    assert not run(st.add_version("bob", sid, ver("2026-06-01"))) and not run(st.close("bob", sid))
    assert run(st.add_version("alice", sid, ver("2026-07-01", gross=320000, net=256000)))
    assert [v.valid_from.isoformat() for v in run(st.sources("alice"))[0].versions] == ["2026-01-01", "2026-07-01"]
    assert run(st.close("alice", sid)) and run(st.sources("alice"))[0].state == "closed"


# ── the calendar ──────────────────────────────────────────────────────────────

def test_monthly_pay_dates_follow_the_anchor_day_and_a_short_month_takes_its_last_day():
    s = src(versions=[ver(anchor="2026-01-31", frm="2026-01-01")])
    got = [x.isoformat() for x, _ in CI.pay_dates(s, d("2027-01-01"), d("2027-04-30"))]
    assert got == ["2027-01-31", "2027-02-28", "2027-03-31", "2027-04-30"]


def test_weekly_and_biweekly_cycles_run_from_the_anchor_in_both_directions():
    w = src(versions=[ver(freq="weekly", anchor="2027-01-15", frm="2026-01-01")])
    assert [x.isoformat() for x, _ in CI.pay_dates(w, d("2027-01-01"), d("2027-01-31"))] == ["2027-01-01", "2027-01-08", "2027-01-15", "2027-01-22", "2027-01-29"]
    b = src(versions=[ver(freq="biweekly", anchor="2026-12-18", frm="2026-01-01")])
    assert [x.isoformat() for x, _ in CI.pay_dates(b, d("2027-01-01"), d("2027-02-10"))] == ["2027-01-01", "2027-01-15", "2027-01-29", "2027-02-12"][:3]


def test_a_raise_is_a_new_version_the_old_one_keeps_its_past():
    s = src(versions=[ver("2026-01-01"), ver("2027-02-01", gross=330000, net=264000, ded=66000, withheld=44000)])
    items, _ = CI.forecast_items([s], "alice", TODAY, 80)
    net = {i["window"][0]: i["expected_cents"] for i in items if i["id"].split(":")[2] == "net"}
    assert net == {"2027-01-25": 240000, "2027-02-25": 264000, "2027-03-25": 264000}
    assert CI.version_at(s, d("2027-01-31")).net_cents == 240000 and CI.version_at(s, d("2025-01-01")) is None


# ── the forecast items ────────────────────────────────────────────────────────

def test_components_are_their_own_items_a_variable_one_with_its_band_and_an_extra_month_once():
    comps = [Component("bonus", "variable", 50000, 0, 120000, 3, 6000), Component("extra_month", "fixed", 240000, 240000, 240000, 12), Component("allowance", "fixed", 5000, 5000, 5000, 0)]
    s = src(versions=[ver(comps=comps)])
    items, notes = CI.forecast_items([s], "alice", d("2027-01-10"), 90)
    by = {i["id"]: i for i in items}
    assert by["income_model:1:net:2027-02-25"]["p"] == 1.0 and by["income_model:1:c2:2027-03-25"]["expected_cents"] == 5000
    bonus = [i for i in items if ":c0:" in i["id"]]
    assert [(i["window"][0], i["low_cents"], i["expected_cents"], i["high_cents"], i["p"]) for i in bonus] == [("2027-03-25", 0, 50000, 120000, 0.6)]
    assert not [i for i in items if ":c1:" in i["id"]]                      # December is out of this 90-day window
    dec, _ = CI.forecast_items([s], "alice", d("2026-11-01"), 60)
    assert [i["window"][0] for i in dec if ":c1:" in i["id"]] == ["2026-12-25"]
    assert all(i["kind"] == "income" and i["low_cents"] <= i["expected_cents"] <= i["high_cents"] for i in items) and notes == ["income model: 1 source(s) from confirmed versions"]


def test_a_pair_each_sees_their_share_of_the_same_pay_date_and_the_parts_add_up():
    s = src(shares=(("alice", 5000), ("bob", 5000)), versions=[ver(net=240001)])
    a, _ = CI.forecast_items([s], "alice", TODAY, 30)
    b, _ = CI.forecast_items([s], "bob", TODAY, 30)
    c, _ = CI.forecast_items([s], "carol", TODAY, 30)
    assert a[0]["expected_cents"] + b[0]["expected_cents"] == 240001 and a[0]["expected_cents"] == 120001 and not c
    assert a[0]["_label"] == MARK and b[0]["_label"] == "income" and MARK not in json.dumps(b)          # the other person never reads the owner's label


def test_a_closed_source_or_one_with_no_version_adds_nothing_and_the_forecast_stays_on_the_transactions():
    for s in (src(state="closed"), src(versions=[])):
        items, notes = CI.forecast_items([s], "alice", TODAY, 60)
        assert items == [] and "guessed from the transactions" in notes[0]


def test_the_integer_arithmetic_is_deterministic():
    s = src(versions=[ver(comps=[Component("bonus", "variable", 33333, 0, 99999, 0, 3333)])], shares=(("alice", 3333), ("bob", 6667)))
    a = CI.forecast_items([s], "alice", TODAY, 90)
    assert a == CI.forecast_items([s], "alice", TODAY, 90) and all(type(v) is int for i in a[0] for k, v in i.items() if k.endswith("_cents"))


# ── the tax reserve ───────────────────────────────────────────────────────────

def test_annual_incomes_group_by_tax_kind_and_carry_the_persons_share_the_withholding_and_the_band():
    comps = [Component("bonus", "variable", 50000, 0, 100000, 6, 5000), Component("extra_month", "fixed", 240000, 240000, 240000, 12)]
    s = src(versions=[ver(comps=comps)])
    inc, notes, net = CI.annual_incomes([s], "alice", 2027)
    assert len(inc) == 1 and inc[0]["kind"] == "employment" and inc[0]["withheld_cents"] == 12 * 40000
    base = 12 * 300000
    assert inc[0]["gross_cents"] == base + 300000 + CI._div_round(CI._gross_equiv(50000, ver()) * 5000, 10000)       # an extra month is a full pay, a bonus counts p-weighted
    assert inc[0]["gross_low_cents"] == base + 300000 and inc[0]["gross_high_cents"] == base + 300000 + CI._gross_equiv(100000, ver())
    assert net == 12 * 240000 + 240000 + 25000 and notes == []
    half, _, _ = CI.annual_incomes([src(shares=(("alice", 5000), ("bob", 5000)))], "bob", 2027)
    assert half[0]["gross_cents"] == 6 * 300000 and half[0]["withheld_cents"] == 6 * 40000
    none, notes, _ = CI.annual_incomes([src(tax_kind="")], "alice", 2027)
    assert none == [] and "no tax kind" in notes[0]
    assert CI.annual_incomes([s], "bob", 2027)[0] == []


CANNED = {"schema": "eri.finance.engine/1", "ok": True, "op": "tax_estimate", "meta": {}, "result": {
    "estimate": True, "disclaimer": "estimate, not tax advice", "proposals_only": True, "currency": "EUR",
    "pack": {"country": "IT", "tax_year": 2027, "version": 1, "as_of": "2026-12-23", "origin": "pack", "used": "pack"},
    "liability_cents": {"low": 1000, "expected": 2000, "high": 3000}, "balance_cents": {"low": 100, "expected": 600, "high": 900},
    "advance_vs_due": {"informational": True, "withheld_cents": 0, "paid_cents": 0, "advanced_cents": 0, "due_cents": 2000, "difference_cents": 600, "direction": "owed"},
    "reserve": {"planned_cents": 750, "due_by": "2028-06-30", "months_left": 3, "monthly_cents": 250},
    "breakdown": [], "deductions_applied": [], "credits": [], "regimes": [], "schedule": [
        {"kind": "instalment", "from": "2027-06-30", "to": "2027-06-30", "estimated": True},
        {"kind": "balance", "from": "2027-02-20", "to": "2027-02-28", "estimated": True, "cents": {"low": 100, "expected": 600, "high": 900}}],
    "carry_forward": [], "at_risk_rules": [], "skipped_unknown": [], "not_modelled": [], "proposals_ignored": [], "warnings": []}}
ENV = {"FINANCE_ENGINE_URL": "http://127.0.0.1:8802"}


class Seen:
    def __init__(self, reply=None):
        self.reqs, self.reply = [], CANNED if reply is None else reply

    def __call__(self, req):
        self.reqs.append(json.loads(req.content))
        return httpx.Response(200, json=self.reply)

    @property
    def transport(self):
        return httpx.MockTransport(self)


def tax_store(country="IT"):
    t = MemoryTax()
    run(t.set_profile(TM.Profile("alice", country)))
    return t


def test_the_reserve_is_the_engines_figure_from_the_incomes_of_the_model_and_nothing_else():
    seen = Seen()
    got = run(CI.tax_reserve(tax_store(), [src()], "alice", 2027, TODAY, env=ENV, transport=seen.transport))
    assert got["state"] == "ok" and got["source"] == "engine" and got["monthly_cents"] == 250 and got["planned_cents"] == 750 and got["due_by"] == "2028-06-30"
    assert got["estimate"] is True and got["disclaimer"] == "estimate, not tax advice"
    sent = seen.reqs[0]["params"]
    assert seen.reqs[0]["op"] == "tax_estimate" and sent["incomes"] == [{"kind": "employment", "gross_cents": 12 * 300000, "withheld_cents": 12 * 40000}]
    assert MARK not in json.dumps(seen.reqs) and sent["country"] == "IT" and sent["tax_year"] == 2027


def test_no_engine_no_profile_or_no_income_is_no_figure_never_a_guess():
    none = run(CI.tax_reserve(tax_store(), [src()], "alice", 2027, TODAY, env={}))
    assert none["state"] == "unavailable" and none["monthly_cents"] is None and none["source"] is None
    assert run(CI.tax_reserve(MemoryTax(), [src()], "alice", 2027, TODAY, env=ENV, transport=Seen().transport))["state"] == "needs_profile"
    assert run(CI.tax_reserve(tax_store(), [src(tax_kind="")], "alice", 2027, TODAY, env=ENV, transport=Seen().transport))["state"] == "no_income"


def test_the_stop_gap_percentage_is_used_only_when_the_person_set_it_and_the_engine_could_not_answer():
    got = run(CI.tax_reserve(tax_store(), [src()], "alice", 2027, TODAY, env={}, interim_rate_bp=1500))
    assert got["state"] == "interim" and got["source"] == "interim_percent" and got["reason"] == "unavailable"
    assert got["monthly_cents"] == CI._div_round(240000 * 1500, 10000) and "stop-gap" in got["notes"][-1]
    ok = run(CI.tax_reserve(tax_store(), [src()], "alice", 2027, TODAY, env=ENV, transport=Seen().transport, interim_rate_bp=1500))
    assert ok["source"] == "engine"                                       # the engine wins whenever it answers
    assert run(CI.tax_reserve(tax_store(), [src()], "alice", 2027, TODAY, env={}, interim_rate_bp=10001))["monthly_cents"] is None


def test_the_balance_is_a_bill_on_its_window_a_refund_and_an_interim_figure_are_not():
    res = run(CI.tax_reserve(tax_store(), [src()], "alice", 2027, TODAY, env=ENV, transport=Seen().transport))
    bills = CI.tax_items(res, TODAY, 90)
    assert [(b["kind"], b["window"], b["low_cents"], b["expected_cents"], b["high_cents"], b["_driver"]) for b in bills] == [("bill", ["2027-02-20", "2027-02-28"], 100, 600, 900, "tax")]
    assert CI.tax_items(res, TODAY, 30) == []                              # outside the horizon
    refund = {**res, "schedule": [{"kind": "balance", "from": "2027-02-20", "to": "2027-02-28", "cents": {"low": -900, "expected": -600, "high": -100}}]}
    assert CI.tax_items(refund, TODAY, 90) == []
    assert CI.tax_items({"source": "interim_percent", "schedule": res["schedule"]}, TODAY, 90) == []


# ── the forecast takes the model ──────────────────────────────────────────────

def model(items=None):
    inc = CI.forecast_items([src()], "alice", t6.TODAY, 60)
    return {"income": inc[0], "bills": CI.tax_items(run(CI.tax_reserve(tax_store(), [src()], "alice", 2027, TODAY, env=ENV, transport=Seen().transport)), t6.TODAY, 60), "notes": inc[1]}


def test_confirmed_versions_replace_the_income_guessed_from_the_transactions_and_the_tax_is_a_bill():
    s, o, r, g = t6.stores()
    base = t6.assemble(s, o, r, g)
    with_model = t6.assemble(s, o, r, g, income_model=model())
    kinds = lambda b: sorted(i["id"].split(":")[0] for i in b["params"]["items"] if i["kind"] == "income")   # noqa: E731
    assert kinds(base) == ["income"] * len(kinds(base)) and kinds(base)
    assert set(kinds(with_model)) == {"income_model"}
    tax = [i for i in with_model["params"]["items"] if i["id"].startswith("income_model:tax:")]
    assert len(tax) == 1 and tax[0]["kind"] == "bill" and tax[0]["pool"] == "personal" and not any(k.startswith("_") for k in tax[0])
    assert all(i["pool"] in {p["id"] for p in with_model["params"]["pools"]} for i in with_model["params"]["items"])
    assert t6.assemble(s, o, r, g, income_model=None)["params"] == base["params"]
    assert t6.assemble(s, o, r, g, income_model={"income": [], "bills": [], "notes": []})["params"] == base["params"]


def test_the_engine_request_of_the_forecast_never_carries_a_label_or_a_private_key():
    s, o, r, g = t6.stores()
    b = t6.assemble(s, o, r, g, income_model=model())
    assert MARK not in json.dumps(b["params"]) and not [k for i in b["params"]["items"] for k in i if k.startswith("_")]


# ── flag, schema, route ───────────────────────────────────────────────────────

def test_the_flag_is_off_by_default_and_needs_the_cashflow_layer():
    assert not flags.cashflow_part("INCOME", {})
    on = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1"}
    assert not flags.cashflow_part("INCOME", on) and flags.cashflow_part("INCOME", {**on, "FINANCE_PLAN_CASHFLOW_INCOME": "1"})
    assert not flags.cashflow_part("INCOME", {"FINANCE_PLAN_CASHFLOW_INCOME": "1"})


def test_the_schema_is_additive_person_scoped_and_holds_no_document_text():
    sql = (HERE / "finance_agent" / "native" / "schema_plan_cf16.sql").read_text()
    code = re.sub(r"--[^\n]*", "", sql)
    for t in ("income_source", "income_version", "income_component", "income_share"):
        assert f"finance.{t}" in code
    assert "person" in code and not re.search(r"\b(doc_ref|extracted|payslip_text|iban|description)\b", code)
    down = (HERE / "finance_agent" / "native" / "schema_plan_cf16_rollback.sql").read_text()
    assert down.count("DROP TABLE IF EXISTS") == 4


def test_every_statement_is_vetted_bound_and_filters_on_the_person():
    from finance_agent.plan import pg
    for s in (store_income.SQL_SOURCES, store_income.SQL_VERSIONS, store_income.SQL_COMPONENTS, store_income.SQL_SHARES, store_income.SQL_NEW, store_income.SQL_VERSION_PUT,
              store_income.SQL_COMPONENT_PUT, store_income.SQL_SHARES_DEL, store_income.SQL_SHARE_PUT, store_income.SQL_CLOSE):
        assert s in pg._ALLOWED and "{" not in s and "%s" not in s and "%(person)s" in s


ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_FORECAST": "1",
       "FINANCE_PLAN_CASHFLOW_ROLES": "1"}


@pytest.fixture
def cf(client, monkeypatch):
    from finance_agent.native.store import MemoryStore
    from finance_agent.plan.settings import MemorySettings
    from finance_agent.plan.store_env import MemoryEnvelopeStore
    from finance_agent.plan.store_links import MemoryLinks
    from finance_agent.view import cashflow_routes, plan_env_routes as PE
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    st = appmod.app.state
    s, o, r, g = t6.stores()
    inc, tax = MemoryIncome(), tax_store()
    names = (("native_store", MemoryStore()), ("plan_settings", MemorySettings()), ("plan_subs", s), ("plan_occ", o), ("plan_reserve", r), ("plan_goalsrc", g), ("plan_roles", MemoryRoles()),
             ("plan_links", MemoryLinks()), ("plan_env", MemoryEnvelopeStore()), ("plan_income", inc), ("plan_tax", tax))
    for n, v in names:
        setattr(st, n, v)
        setattr(st, n + "_ready", True)
    for acc, roles in (("cur", ["income", "spending"]), ("hh", ["shared_household"]), ("sav", ["savings"]), ("act", ["side_activity"])):
        run(st.plan_roles.replace_roles("alice", acc, [RoleRow(acc, x) for x in roles]))
    run(st.plan_roles.set_schedule("alice", Schedule("s1", "cur", "day_of_month", {"day": 25}, 1, 9500, True)))
    run(st.plan_settings.put("alice", {"enabled": True, "cashflow_enabled": True, "buffer_mode": "amount", "buffer_value": 600}))
    sid = run(inc.create("alice", MARK, "employer", "cur", "employment"))
    run(inc.add_version("alice", sid, ver(anchor="2026-01-25", gross=312500, net=250000, ded=62500)))

    async def facts(request, who):
        return t6.TODAY, t6.history(), t6.PAY, await cashflow_routes.runtime.person_setting(request, who.user)

    async def accts(request, person):
        return t6.accounts()

    async def pe_accounts(request, who):
        return list(t6.accounts().values()), dict(t6.BAL), dict(t6.LAST)

    async def load(request, who, a, b, **k):
        return [], {}, {}
    monkeypatch.setattr(cashflow_routes, "_reserve_facts", facts)
    monkeypatch.setattr(appmod, "_load_txs", load)
    monkeypatch.setattr(appmod, "oggi", lambda: t6.TODAY)
    monkeypatch.setattr("finance_agent.plan.loaders.accounts_of", accts)
    monkeypatch.setattr(PE, "_accounts", pe_accounts)
    monkeypatch.delenv("FINANCE_ENGINE_URL", raising=False)
    yield client, st
    for n, _ in names:
        setattr(st, n, None)
        setattr(st, n + "_ready", None)


def calendar_ids(got):
    return {r.get("id", "") for w in got["calendar"] for r in w["items"]}


def test_the_route_uses_the_model_only_with_the_income_flag_and_moves_the_cash(cf, monkeypatch):
    c, _ = cf
    off = c.get(P + "/cashflow/forecast?days=60")
    assert off.status_code == 200, off.text
    assert "income_model" not in off.text
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_INCOME", "1")
    on = c.get(P + "/cashflow/forecast?days=60")
    assert on.status_code == 200, on.text
    assert '"source":"income_model"' in on.text and 250000 in [r["expected_cents"] for w in on.json()["calendar"] for r in w["items"]]
    assert on.json()["pools"][0]["series"] != off.json()["pools"][0]["series"]
    monkeypatch.setenv("FINANCE_ENGINE_URL", "http://127.0.0.1:1")                 # an engine that does not answer: no tax bill, the forecast still works
    assert c.get(P + "/cashflow/forecast?days=60").status_code == 200
