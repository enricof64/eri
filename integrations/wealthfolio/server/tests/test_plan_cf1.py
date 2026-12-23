# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF1 (docs/dev/eri-finance-cashflow.md 3.1, 3.9, 4): the pay period derived from the income account and the account-role
suggestions. Invented data only; the shared golden file holds the Rust port to the same cases."""
import asyncio
import re
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

from finance_agent import app as appmod
from finance_agent.native import store as nstore
from finance_agent.plan import cashflow_match, cashflow_period as CP, flags, ops_cashflow  # noqa: F401
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan.registry import OPS
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_roles import MemoryRoles
from finance_agent.plan.types import PlanAccount, PlanTx

NATIVE = Path(nstore.__file__).parent
P = "/app/view/v1"
PAY = "VIR SEPA RECU /DE EXAMPLE EMPLOYER /MOTIF salary"
RENT = "VIR SEPA RECU /DE SAMPLE TENANT /MOTIF rent"
SHOP = "FACTURE CARTE DU 010126 EXAMPLEMART PARIS 99 CARTE 4000XXXX"
DIM = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
HOL = (date(2026, 5, 1), date(2026, 12, 25))


def run(c):
    return asyncio.run(c)


def credit(i, day, cents=200000, desc=PAY, account="cur", **kw):
    return PlanTx(f"t{i}", day, cents, account, desc, **kw)


def series(desc, days, cents=200000, account="cur"):
    return [credit(f"{desc[-4:]}{i}", d, cents, desc, account) for i, d in enumerate(days)]


def shifted(y, m, day, hol=()):
    x = date(y, m, min(day, DIM[m - 1]))
    while x.weekday() >= 5 or x in hol:
        x -= timedelta(days=1)
    return x


def months(fn, n=11):
    return [fn(2026, m) for m in range(1, n + 1)]


ACCTS = [PlanAccount("cur", "Salary"), PlanAccount("spend", "Everyday")]


def period(txs, today, **kw):
    return CP.pay_period(txs, ACCTS, today, **kw)


# ── the pay period (spec 19: month-end clamp, weekend shift, holiday, 14-day cycle, irregular, two incomes, late payday) ──────────────

def test_a_paid_on_the_27th_off_the_weekend_is_a_shifted_schedule_and_the_period_runs_to_the_next_payday():
    r = period(series(PAY, months(lambda y, m: shifted(y, m, 27))), date(2026, 12, 10))
    s = r["streams"][0]
    assert (s["rule"], s["anchor"], s["primary"]) == ("shifted", {"day": 27}, True)
    p = r["period"]
    assert (p["start"], p["end"], p["basis"], p["days_left"], p["days_total"], p["days_elapsed"]) == ("2026-11-27", "2026-12-25", "schedule", 15, 28, 13)
    assert p["note"] == "" and p["late_days"] == 0


def test_month_end_clamp_last_business_day_and_nth_weekday():
    r = period(series(PAY, months(lambda y, m: date(y, m, DIM[m - 1]))), date(2026, 12, 3))
    assert (r["streams"][0]["rule"], r["period"]["end"]) == ("day_of_month", "2026-12-30")          # 31 -> 30 in November: the day clamps, not a skip

    def lbd(y, m):
        x = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
        while x.weekday() >= 5:
            x -= timedelta(days=1)
        return x
    r = period(series(PAY, months(lbd)), date(2026, 12, 3))
    assert (r["streams"][0]["rule"], r["period"]["end"]) == ("last_business_day", "2026-12-31")

    def second_friday(y, m):
        x = date(y, m, 1)
        return x + timedelta(days=(4 - x.weekday()) % 7 + 7)
    r = period(series(PAY, months(second_friday)), date(2026, 12, 3))
    assert (r["streams"][0]["rule"], r["streams"][0]["anchor"], r["period"]["end"]) == ("nth_weekday", {"n": 2, "weekday": 4}, "2026-12-11")


def test_a_listed_holiday_moves_the_payday_back_even_over_the_month_boundary():
    days = months(lambda y, m: shifted(y, m, 1, HOL))                  # the 1st, or the business day before it
    r = period(series(PAY, days), date(2026, 12, 3), holidays=HOL)
    assert r["streams"][0]["rule"] == "shifted" and r["streams"][0]["anchor"] == {"day": 1}
    r2 = period(series(PAY, [date(2026, 11, 27)]), date(2026, 12, 3))
    assert r2["period"]["basis"] == "fallback"                           # one payment is not a schedule


def test_every_14_days_and_an_irregular_income_with_a_declared_fallback():
    base = date(2026, 6, 5)
    r = period(series(PAY, [base + timedelta(days=14 * k) for k in range(14)], 85000), date(2026, 12, 3))
    s = r["streams"][0]
    assert (s["rule"], s["anchor"], s["confidence_bp"]) == ("every_n_weeks", {"days": 14}, 10000)
    assert r["period"]["end"] == "2026-12-04" and r["period"]["days_left"] == 1
    xs, cur = [], date(2026, 1, 9)
    for g in (12, 41, 19, 33, 8, 27, 52, 15):
        cur += timedelta(days=g)
        xs.append(cur)
    r = period(series("VIR SEPA RECU /DE FICTIVE CLIENT /MOTIF invoice", xs, 120000), date(2026, 11, 10))
    assert r["streams"][0]["rule"] == "irregular" and not r["streams"][0]["primary"]
    p = r["period"]
    assert p["basis"] == "fallback" and p["note"] == "no_regular_payday" and p["end"] == "2026-12-11"        # today + 31 days, said out loud


def test_two_incomes_only_the_primary_moves_the_period_and_the_person_can_pick():
    sal = series(PAY, months(lambda y, m: shifted(y, m, 27)))
    rent = series(RENT, months(lambda y, m: date(y, m, 5)), 62000)
    r = period(sal + rent, date(2026, 12, 10))
    prim = [s for s in r["streams"] if s["primary"]]
    assert len(prim) == 1 and prim[0]["median_cents"] > 100000 and r["period"]["end"] == "2026-12-25"
    other = next(s for s in r["streams"] if not s["primary"])
    r2 = period(sal + rent, date(2026, 12, 3), primary=other["id"])
    assert [s["id"] for s in r2["streams"] if s["primary"]] == [other["id"]]
    assert r2["period"]["end"] == "2026-12-05"


def test_a_late_payday_extends_day_by_day_up_to_14_days_then_falls_back():
    sal = series(PAY, months(lambda y, m: shifted(y, m, 27)))
    on_time = period(sal, date(2026, 12, 25))
    assert on_time["period"]["note"] == "" and on_time["period"]["end"] == "2026-12-25"
    late = period(sal, date(2027, 1, 6))
    assert (late["period"]["note"], late["period"]["late_days"], late["period"]["end"], late["period"]["basis"]) == ("payday_not_seen", 12, "2027-01-06", "schedule")
    assert late["period"]["days_left"] == 1
    gone = period(sal, date(2027, 1, 25))
    assert (gone["period"]["basis"], gone["period"]["note"], gone["period"]["end"]) == ("fallback", "no_regular_payday", "2027-01-27")


def test_manual_day_and_calendar_month_win_over_detection_and_are_validated():
    sal = series(PAY, months(lambda y, m: shifted(y, m, 27)))
    p = period(sal, date(2027, 2, 10), mode="manual_day", day=31)["period"]
    assert (p["start"], p["end"], p["basis"], p["confidence_bp"]) == ("2027-01-31", "2027-02-28", "manual", 10000)
    p = period(sal, date(2026, 12, 10), mode="calendar_month")["period"]
    assert (p["start"], p["end"]) == ("2026-12-01", "2027-01-01")
    for bad in ({"mode": "weekly"}, {"mode": "manual_day"}, {"mode": "manual_day", "day": 32}):
        with pytest.raises(ValueError):
            period(sal, date(2026, 12, 10), **bad)


def test_refunds_own_transfers_pending_and_cards_are_not_income():
    dec = [PlanTx(f"s{k}", date(2026, 1 + k, 8), -4500, "cur", SHOP) for k in range(6)] + [PlanTx(f"r{k}", date(2026, 1 + k, 20), 4500, "cur", SHOP) for k in range(6)]
    dec += [PlanTx(f"x{k}", date(2026, 1 + k, 12), 30000, "cur", "VIR CPTE A CPTE EMIS /DE OWN ACCOUNT", tipo="trasferimento") for k in range(6)]
    dec += [PlanTx(f"p{k}", date(2026, 1 + k, 14), 20000, "cur", PAY, pending=True) for k in range(6)]
    assert period(dec, date(2026, 7, 1))["streams"] == []
    assert period([], date(2026, 12, 10))["period"]["basis"] == "fallback"
    cards = [PlanAccount("cur", "Salary", is_card=True)]
    assert CP.pay_period(series(PAY, months(lambda y, m: date(y, m, 15))), cards, date(2026, 12, 3))["streams"] == []     # a card is not an income account
    assert [s["id"] for s in period(series(PAY, months(lambda y, m: date(y, m, 15))), date(2026, 12, 3), income=["spend"])["streams"]] == []   # the person's pick


def test_the_answer_does_not_depend_on_the_order_of_the_movements():
    txs = series(PAY, months(lambda y, m: shifted(y, m, 27))) + series(RENT, months(lambda y, m: date(y, m, 5)), 62000)
    assert period(txs, date(2026, 12, 10)) == period(list(reversed(txs)), date(2026, 12, 10))


def test_no_amount_description_or_account_number_is_left_in_a_stream_but_its_label():
    s = period(series(PAY, months(lambda y, m: date(y, m, 15))), date(2026, 12, 3))["streams"][0]
    assert set(s) == {"id", "key", "account", "rule", "anchor", "jitter_days", "confidence_bp", "confidence", "primary", "n", "last_date", "next_date", "median_cents"}
    assert "MOTIF" not in str(s) and re.fullmatch(r"[0-9a-f]{12}", s["id"])


# ── account roles: suggestions only ─────────────────────────────────────────

def test_role_suggestions_come_with_reasons_and_a_card_or_investment_gets_none():
    sal = series(PAY, months(lambda y, m: shifted(y, m, 27)))
    spend = [PlanTx(f"e{i}", date(2026, 11, 1) + timedelta(days=i), -500 - 37 * i, "spend", "CARTE 4000XXXX TESTBAKERY") for i in range(40)]
    accts = [PlanAccount("cur", "Salary"), PlanAccount("spend", "Everyday"), PlanAccount("joint", "Home", holders=("ALICE EXAMPLE", "BOB EXAMPLE")),
             PlanAccount("sav", "Reserve", kind="savings"), PlanAccount("card", "Card", is_card=True), PlanAccount("brk", "Broker", kind="investment")]
    today = date(2026, 12, 10)
    streams = CP.pay_period(sal + spend, accts, today)["streams"]
    got = {x["account"]: x for x in CP.account_roles(accts, sal + spend, streams, today)}
    assert {k: v["role"] for k, v in got.items()} == {"cur": "income", "spend": "spending", "joint": "shared_household", "sav": "savings"}
    assert all(v["reasons"] and 0 < v["confidence_bp"] <= 10000 for v in got.values())
    flagged = {x["account"]: x["role"] for x in CP.account_roles(accts + [PlanAccount("flat", "Let flat")], sal + spend, streams, today, flagged=["flat"])}
    assert flagged["flat"] == "side_activity"


def test_one_account_that_is_paid_and_spent_from_is_an_income_account_not_two_roles():
    sal = series(PAY, months(lambda y, m: shifted(y, m, 27)))
    spend = [PlanTx(f"e{i}", date(2026, 11, 1) + timedelta(days=i), -900, "cur", "CARTE 4000XXXX TESTBAKERY") for i in range(30)]
    accts = [PlanAccount("cur", "Main")]
    s = CP.account_roles(accts, sal + spend, CP.pay_period(sal + spend, accts, date(2026, 12, 10))["streams"], date(2026, 12, 10))
    assert [(x["account"], x["role"]) for x in s] == [("cur", "income")] and "also carries everyday spending" in s[0]["reasons"]


# ── the door to the Rust crate, with the Python reference as the fallback ───────────────────────────────────────

def test_the_match_door_uses_rust_when_it_answers_and_python_when_it_does_not():
    sal = series(PAY, months(lambda y, m: shifted(y, m, 27)))
    calls = []

    def ok(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"v": 1, "op": "pay_period", "result": {"streams": [], "period": {"basis": "x"}}})
    env = {"FINANCE_MATCH_URL": "http://127.0.0.1:8798"}
    got = run(cashflow_match.pay_period(sal, ACCTS, date(2026, 12, 10), env=env, transport=httpx.MockTransport(ok)))
    assert got["engine"] == "rust" and calls == ["/v1/match"]
    down = run(cashflow_match.pay_period(sal, ACCTS, date(2026, 12, 10), env=env, transport=httpx.MockTransport(lambda r: httpx.Response(500, json={}))))
    assert down["engine"] == "python" and down["period"]["end"] == "2026-12-25"
    refused = run(cashflow_match.pay_period(sal, ACCTS, date(2026, 12, 10), env=env, transport=httpx.MockTransport(lambda r: httpx.Response(
        400, json={"v": 1, "error": {"code": "bad_request", "message": "x"}}))))
    assert refused["engine"] == "python"
    assert run(cashflow_match.pay_period(sal, ACCTS, date(2026, 12, 10), env={"FINANCE_MATCH_URL": "http://match.example.com:1"}))["engine"] == "python"   # not local: ignored
    assert run(cashflow_match.pay_period(sal, ACCTS, date(2026, 12, 10), env={}))["engine"] == "python"


# ── the approved writes: confirm, never auto-apply ──────────────────────────────────────────────────────────────

def make_ctx(actor="person"):
    sal = series(PAY, months(lambda y, m: shifted(y, m, 27)))
    from finance_agent import cashflow
    rows = [cashflow.Tx(t.day, t.cents / 100, t.account, t.desc, "src", cashflow.merchant(t.desc), "", "entrata") for t in sal]

    async def txs(person, days=400):
        return rows if person == "alice" else []

    async def accts(person):
        return {"cur": PlanAccount("cur", "Salary"), "spend": PlanAccount("spend", "Everyday")} if person == "alice" else {"zz": PlanAccount("zz", "Other person's account")}
    ctx = Ctx({"roles": MemoryRoles(), "settings": MemorySettings()}, actor=actor, tx_loader=txs, accounts_loader=accts)
    ctx.today = date(2026, 12, 10)
    return ctx


async def apply(name, ctx, person, args):
    op = OPS[name]
    a = op.validate(args)
    p = await op.prepare(ctx, person, a)
    return p.preview, await op.execute(ctx, person, {**a, "rev": p.rev})


def test_role_set_confirms_one_role_per_account_audits_and_is_idempotent_and_reversible():
    ctx = make_ctx()
    prev, done = run(apply("role_set", ctx, "alice", {"account": "cur", "role": "income"}))
    assert "none -> income" in prev and "no transaction and no balance is touched" in prev and "Done" in done
    st = run(ctx.get("roles"))
    assert [(r.account_id, r.role, r.origin) for r in run(st.roles("alice"))] == [("cur", "income", "person")]
    assert "already" in run(apply("role_set", ctx, "alice", {"account": "cur", "role": "income"}))[1]
    run(apply("role_set", ctx, "alice", {"account": "cur", "role": "spending"}))
    assert [r.role for r in run(st.roles("alice"))] == ["spending"]                       # one role per account
    assert "removed" in run(apply("role_clear", ctx, "alice", {"account": "cur"}))[1]
    assert run(st.roles("alice")) == []
    assert "no role" in run(apply("role_clear", ctx, "alice", {"account": "cur"}))[1]
    audits = [a[2] for a in run(ctx.get("settings")).audits]
    assert audits == ["role_set:income", "role_set:spending", "role_clear"] and {a[0] for a in run(ctx.get("settings")).audits} == {"person"}


def test_role_writes_are_validated_scoped_and_refuse_stale_arguments():
    ctx = make_ctx()
    for bad in ({}, {"account": "cur"}, {"account": "cur", "role": "boss"}, {"account": "cur", "role": "income", "x": 1}, {"account": "a b", "role": "income"}):
        with pytest.raises(OpError):
            OPS["role_set"].validate(bad)
    with pytest.raises(OpError):                                              # somebody else's account is «not yours», not a leak
        run(OPS["role_set"].prepare(ctx, "alice", OPS["role_set"].validate({"account": "zz", "role": "income"})))
    a = OPS["role_set"].validate({"account": "cur", "role": "income"})
    p = run(OPS["role_set"].prepare(ctx, "alice", a))
    run(run(ctx.get("roles")).set_role("alice", ops_cashflow.RoleRow("cur", "savings", "person", None)))       # the data moved
    with pytest.raises(StaleRequest):
        run(OPS["role_set"].execute(ctx, "alice", {**a, "rev": p.rev}))
    assert [r.role for r in run(run(ctx.get("roles")).roles("alice"))] == ["savings"]


def test_a_suggestion_alone_never_writes_a_role():
    ctx = make_ctx()
    sug = run(cashflow_match.account_roles([], [PlanAccount("cur", "Salary")], [], date(2026, 12, 10)))
    assert sug["engine"] == "python" and sug["suggestions"] == []
    assert run(run(ctx.get("roles")).roles("alice")) == []


def test_income_confirm_pins_the_stream_that_defines_the_period_and_demotes_the_previous_one():
    ctx = make_ctx()
    sid = period(series(PAY, months(lambda y, m: shifted(y, m, 27))), date(2026, 12, 10))["streams"][0]["id"]
    prev, done = run(apply("income_confirm", ctx, "alice", {"stream": sid}))
    assert "shifted credits arriving on Salary" in prev and "Done" in done and "EMPLOYER" not in prev
    st = run(ctx.get("roles"))
    row = run(st.schedules("alice"))[0]
    assert (row.stream_id, row.account_id, row.rule_kind, row.is_primary, row.origin, row.anchor) == (sid, "cur", "shifted", True, "person", {"day": 27})
    assert "already" in run(apply("income_confirm", ctx, "alice", {"stream": sid}))[1]
    run(st.set_schedule("alice", ops_cashflow.Schedule("0123456789ab", "cur", "day_of_month", {"day": 5}, 1, 9000, True, "person")))
    assert [(s.stream_id, s.is_primary) for s in run(st.schedules("alice"))] == [("0123456789ab", True), (sid, False)]
    assert "forgotten" in run(apply("income_clear", ctx, "alice", {"stream": "0123456789ab"}))[1]
    with pytest.raises(OpError):
        run(OPS["income_confirm"].prepare(ctx, "alice", OPS["income_confirm"].validate({"stream": "ffffffffffff"})))     # a stream that is gone
    with pytest.raises(OpError):
        OPS["income_confirm"].validate({"stream": "not-a-hash"})


# ── the files and the routes ────────────────────────────────────────────────

def test_the_cf1_file_is_additive_idempotent_has_a_rollback_and_stores_no_text():
    up = re.sub(r"--[^\n]*", "", (NATIVE / "schema_plan_cf1.sql").read_text())
    down = re.sub(r"--[^\n]*", "", (NATIVE / "schema_plan_cf1_rollback.sql").read_text())
    assert up.count("CREATE TABLE") == up.count("CREATE TABLE IF NOT EXISTS") == 1
    assert not re.search(r"\bDROP\b|\bTRUNCATE\b|\bDELETE FROM\b|\bUPDATE finance\.", up)
    assert "WHERE is_primary" in up and "UNIQUE (person, stream_id)" in up           # one primary per person, one row per stream
    assert not re.search(r"\b(description|desc|merchant|label|name|iban|amount\w*)\b", up)
    assert "DROP TABLE IF EXISTS finance.income_schedule" in down
    assert "schema_plan_cf1.sql" in (NATIVE / "store.py").read_text()


ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_ROLES": "1"}


@pytest.fixture
def cf(client, monkeypatch):
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    from finance_agent.view import cashflow_routes
    st.native_store, st.plan_settings, st.plan_roles = MemoryStore(), MemorySettings(), MemoryRoles()
    st.plan_settings_ready = st.plan_roles_ready = True
    sal = series(PAY, months(lambda y, m: shifted(y, m, 27)))
    # another person's movements in the same feed: a planted marker that must never appear
    other = [PlanTx(f"o{k}", date(2026, 8 + k, 3), 99900, "cur", "VIR SEPA RECU /DE MARKERBOB /MOTIF salary") for k in range(4)]

    async def facts(request, who):
        accts = {"cur": PlanAccount("cur", "Salary"), "spend": PlanAccount("spend", "Everyday")}
        return date(2026, 12, 10), sal + (other if who.user == "bob" else []), accts
    monkeypatch.setattr(cashflow_routes, "_facts", facts)

    async def accounts_of(request, person):
        return {"cur": PlanAccount("cur", "Salary"), "spend": PlanAccount("spend", "Everyday")}
    from finance_agent.plan import loaders
    monkeypatch.setattr(loaders, "accounts_of", accounts_of)
    yield client, st
    for k in ("native_store", "plan_settings", "plan_roles", "plan_settings_ready", "plan_roles_ready"):
        setattr(st, k, None)


def test_the_cf1_routes_are_hidden_and_404_while_any_flag_or_switch_is_off(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    assert not [p for p in client.get("/openapi.json").json()["paths"] if "cashflow" in p]
    for path in ("/cashflow/period", "/cashflow/roles"):
        assert client.get(P + path).status_code == 404
    assert client.post(P + "/native/plan/prepare", json={"operation": "role_set", "args": {"account": "cur", "role": "income"}}).status_code == 404


def test_every_switch_is_needed_the_part_flag_the_person_and_the_cash_flow_switch(cf, monkeypatch):
    c, st = cf
    body = {"operation": "role_set", "args": {"account": "cur", "role": "income"}}
    assert c.get(P + "/cashflow/period").status_code == 404                                  # the person's plan switch is off
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert c.get(P + "/cashflow/period").status_code == 404 and c.post(P + "/native/plan/prepare", json=body).status_code == 404
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True})
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_ROLES")
    assert c.get(P + "/cashflow/roles").status_code == 404 and c.post(P + "/native/plan/prepare", json=body).status_code == 404   # the ROLES part is off
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_ROLES", "1")
    assert c.get(P + "/cashflow/roles").status_code == 200 and c.post(P + "/native/plan/prepare", json=body).status_code == 200


def test_period_and_roles_end_to_end_with_a_confirmation_that_changes_the_answer(cf):
    c, st = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    d = c.get(P + "/cashflow/period").json()
    assert d["capability"] == "cashflow" and d["engine"] == "python" and d["estimate"] is False
    assert (d["period"]["basis"], d["period"]["end"], d["period"]["days_left"]) == ("schedule", "2026-12-25", 15)
    assert d["streams"][0]["primary"] and d["streams"][0]["typical"] == 2000.0 and "median_cents" not in d["streams"][0]
    r = c.get(P + "/cashflow/roles").json()
    assert r["roles"] == [] and {s["account"]: s["role"] for s in r["suggestions"]} == {"cur": "income"} and r["unassigned"] == ["spend"]
    assert "Nothing is applied" in r["note"]
    w = c.post(P + "/native/plan/write", json={"operation": "role_set", "args": {"account": "spend", "role": "income"}})
    assert w.status_code == 200
    r = c.get(P + "/cashflow/roles").json()
    assert [(x["account"], x["role"], x["origin"]) for x in r["roles"]] == [("spend", "income", "person")]
    assert "spend" not in [s["account"] for s in r["suggestions"]]                                       # a confirmed account is not suggested again
    assert c.get(P + "/cashflow/period").json()["period"]["basis"] == "fallback"                         # the person said the income account is another one
    assert c.post(P + "/native/plan/write", json={"operation": "role_set", "args": {"account": "nope", "role": "income"}}).status_code == 422
    c.put(P + "/native/plan/setting", json={"period_mode": "manual_day", "period_day": 15})
    p = c.get(P + "/cashflow/period").json()["period"]
    assert (p["basis"], p["start"], p["end"]) == ("manual", "2026-11-15", "2026-12-15")
    assert c.put(P + "/native/plan/setting", json={"period_day": 40}).status_code == 422


def test_one_person_never_sees_another_persons_roles_streams_or_a_planted_marker(cf):
    c, st = cf
    bob = {"X-Brain-User": "bob"}
    for h in ({}, bob):
        assert c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True}, headers=h).status_code == 200
    assert c.post(P + "/native/plan/write", json={"operation": "role_set", "args": {"account": "spend", "role": "savings"}}, headers=bob).status_code == 200
    mine = [c.get(P + "/cashflow/period").text, c.get(P + "/cashflow/roles").text]
    assert not any("MARKERBO" in t or "savings" in t for t in mine)                         # alice sees neither bob's income nor his role
    theirs = c.get(P + "/cashflow/period", headers=bob).text + c.get(P + "/cashflow/roles", headers=bob).text
    assert "MARKERBO" in theirs and "savings" in theirs                                       # they are bob's own


def test_the_status_of_the_service_is_unchanged_by_cf1_while_the_layer_is_off(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    assert "cashflow" not in client.get(P + "/status").json()["capabilities"]


@pytest.mark.skipif(not __import__("os").environ.get("FINANCE_PLAN_PG_TEST_DSN"), reason="FINANCE_PLAN_PG_TEST_DSN (a throw-away Postgres) is not set")
def test_live_the_role_and_schedule_statements_run():
    from finance_agent.plan.store_roles import PgRoles, RoleRow, Schedule
    dsn = __import__("os").environ["FINANCE_PLAN_PG_TEST_DSN"]

    async def go():
        s = PgRoles(dsn)
        await s.ensure_schema()
        await s.set_role("alice", RoleRow("cur", "income", "person", 9800))
        await s.set_role("alice", RoleRow("cur", "spending", "person", None))
        assert [(r.account_id, r.role) for r in await s.roles("alice")] == [("cur", "income"), ("cur", "spending")] and await s.roles("bob") == []     # CF1b: one row per tag
        await s.replace_roles("alice", "cur", [RoleRow("cur", "spending", "person", None, 3), RoleRow("cur", "savings")])
        assert [(r.role, r.activity_id) for r in await s.roles("alice")] == [("savings", None), ("spending", 3)]
        assert await s.clear_role("alice", "cur", "savings") and [r.role for r in await s.roles("alice")] == ["spending"]
        await s.set_schedule("alice", Schedule("aaaaaaaaaaaa", "cur", "shifted", {"day": 27}, 0, 9800, True, "person"))
        await s.set_schedule("alice", Schedule("bbbbbbbbbbbb", "cur", "day_of_month", {"day": 5}, 1, 9000, True, "person"))
        assert [(x.stream_id, x.is_primary) for x in await s.schedules("alice")] == [("aaaaaaaaaaaa", False), ("bbbbbbbbbbbb", True)]
        assert await s.clear_schedule("alice", "aaaaaaaaaaaa") and await s.clear_role("alice", "cur")
        # §24.5a: the rollback of CF1b restores one role per account (the FIRST tag set survives) and the narrower unique constraint
        await s.set_role("alice", RoleRow("two", "income"))
        await s.set_role("alice", RoleRow("two", "spending"))
        conn = await s._connect(True)
        try:
            async with conn.cursor() as cur:
                await cur.execute((NATIVE / "schema_plan_cf1b_rollback.sql").read_text())
                await cur.execute("SELECT role FROM finance.account_role WHERE person = 'alice' AND account_id = 'two'")
                assert [r["role"] for r in await cur.fetchall()] == ["income"]
                await cur.execute("INSERT INTO finance.account_role (person, account_id, role) VALUES ('alice', 'two', 'savings')")
        except Exception as e:  # noqa: BLE001
            assert "unique" in str(e).lower() or "duplicate" in str(e).lower()          # the two-column unique is back: a second tag is refused
        else:
            raise AssertionError("the rollback must bring UNIQUE (person, account_id) back")
        finally:
            await conn.rollback()
            await conn.close()
        await s.ensure_schema()                                                           # and the migration applies again
        await s.set_role("alice", RoleRow("two", "spending"))
        assert await s.clear_role("alice", "two")
    asyncio.run(go())
