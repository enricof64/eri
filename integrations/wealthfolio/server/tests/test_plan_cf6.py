# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF6 (docs/dev/eri-finance-cashflow.md 7, 9, 3.5, 10.3, 10.9, 19.5): the deterministic cash line held to the engine's golden cases, the door to the
engine and its degradation, the assembly of the forecast from the person's own facts (pools, occurrences, income, standing transfers, goals, debts, variable spend), the
calendar that reads the same items, the warnings in words and the hidden route. Invented data only; the seeded bands are the engine's (`cargo test -p eri-finance-engine
--test cashflow`)."""
import asyncio
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from finance_agent import app as appmod
from finance_agent.plan import cashflow_engine as CE, cashflow_forecast as CF, cashflow_forecast_read as FR, cashflow_occurrence as CO, flags  # noqa: F401
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_goal import DebtTerm, GoalTerm, MemoryGoals
from finance_agent.plan.store_occ import Decision, MemoryOcc
from finance_agent.plan.store_reserve import Earmark, MemoryReserve
from finance_agent.plan.store_roles import MemoryRoles, RoleRow, Schedule
from finance_agent.plan.store_subs import Item, MemorySubsStore
from finance_agent.plan.types import PlanAccount, PlanTx

GOLDEN = Path(__file__).resolve().parents[4] / "shared" / "finance-match-golden" / "cases.jsonl"
CASES = [c for c in map(json.loads, GOLDEN.read_text().splitlines()) if c["kind"] == "cf_forecast"]
P = "/app/view/v1"
TODAY = date(2027, 1, 10)


def run(c):
    return asyncio.run(c)


def d(s):
    return date.fromisoformat(s)


# ── the deterministic line against the golden cases ─────────────────────────

@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_deterministic_line_is_what_the_golden_file_says(case):
    p = case["request"]["params"]
    if case["expect"].get("error"):
        with pytest.raises(ValueError):
            CF.forecast(p)
        return
    assert CF.forecast(p) == case["expect"]


def test_a_known_hand_line():
    got = CF.forecast({"today": "2027-01-10", "horizon_days": 10, "paths": 0, "start_balance_cents": 10000, "buffer_cents": 6000, "period_days": 6,
                       "items": [{"id": "x", "kind": "bill", "window": ["2027-01-12"] * 2, "low_cents": 3000, "expected_cents": 3000, "high_cents": 3000},
                                 {"id": "y", "kind": "bill", "window": ["2027-01-14"] * 2, "low_cents": 2000, "expected_cents": 2000, "high_cents": 2000},
                                 {"id": "z", "kind": "income", "window": ["2027-01-18"] * 2, "low_cents": 9000, "expected_cents": 9000, "high_cents": 9000}]})
    assert [r["p50_cents"] for r in got["series"]][:5] == [10000, 10000, 7000, 7000, 5000] and got["series"][8]["p50_cents"] == 14000
    assert got["lowest_day"] == {"date": "2027-01-14", "p50_cents": 5000, "p10_cents": 5000} == got["lowest_day_period"]
    assert got["first_below_buffer"] == {"date": "2027-01-14", "probability_bp": 10000} and got["estimate"] is True
    assert all(r["p10_cents"] == r["p50_cents"] == r["p90_cents"] for r in got["series"])


# ── the door: the engine, and the degradation without it ────────────────────

BASE = {"today": "2027-01-10", "horizon_days": 20, "paths": 500, "seed": 1, "start_balance_cents": 5000}


def test_the_engine_answers_with_bands_else_the_line_says_so():
    seen = []

    def ok(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"schema": "eri.finance.engine/1", "ok": True, "op": "cf_forecast", "result": {"assumptions": {"paths": 500}, "pools": [], "as_of": "2027-01-10"}})
    env = {"FINANCE_ENGINE_URL": "http://127.0.0.1:8802"}
    got = run(CE.forecast(BASE, env=env, transport=httpx.MockTransport(ok)))
    assert got["engine"] == "rust" and got["bands"] is True and seen[0]["op"] == "cf_forecast" and seen[0]["schema"] == "eri.finance.engine/1" and seen[0]["params"]["paths"] == 500
    old = httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": False, "error": {"code": "unknown_op", "message": "operations: forecast"}}))
    line = run(CE.forecast(BASE, env=env, transport=old))
    assert (line["engine"], line["bands"], line["assumptions"]["paths"]) == ("python", False, 0)                          # an older engine: the single line, labelled
    assert run(CE.forecast(BASE, env=env, transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("down")))))["engine"] == "python"
    assert run(CE.forecast(BASE, env={}))["engine"] == "python"
    assert run(CE.forecast(BASE, env={"FINANCE_ENGINE_URL": "http://engine.example.com"}))["engine"] == "python"          # a non-local URL is ignored
    assert run(CE.forecast({**BASE, "paths": 0}, env=env, transport=httpx.MockTransport(ok)))["engine"] == "python" and len(seen) == 1      # asked for the line: no call
    for bad in ({**BASE, "horizon_days": 0}, {**BASE, "paths": -1}, {**BASE, "items": [{"id": "a"}]}, {**BASE, "oops": 1}):
        with pytest.raises(ValueError):
            run(CE.forecast(bad, env=env, transport=httpx.MockTransport(ok)))                                           # refused here, before any call
    assert len(seen) == 1


# ── the assembly ────────────────────────────────────────────────────────────

def accounts():
    return {a: PlanAccount(a, n, k) for a, n, k in (("cur", "Current", "bank"), ("hh", "Home account", "bank"), ("sav", "Savings", "savings"), ("act", "Rental", "bank"))}


def tx(i, day, cents, desc, acc="cur", **k):
    return PlanTx(i, d(day), cents, acc, desc, **k)


def item(sid, key, acc, cad, nxt, last, amount, **k):
    base = dict(sid=sid, person="alice", key=key, account=acc, cadence=cad, direction="out", state="active", user_label=key.title(), last_amount=amount, first_seen="2026-06-01",
                last_seen=last, next_due=nxt, flags={})
    base.update(k)
    return Item(**base)


PAY = {"period": {"start": "2026-12-26", "end": "2027-01-25", "basis": "schedule", "days_total": 30, "days_elapsed": 15, "days_left": 15},
       "streams": [{"id": "s1", "key": "SALARY", "primary": True, "rule": "day_of_month", "anchor": {"day": 25}, "last_date": "2026-12-25", "next_date": "2027-01-25", "median_cents": 240000}]}
ROLES = [("cur", "income", None), ("cur", "spending", None), ("hh", "shared_household", None), ("sav", "savings", None), ("act", "side_activity", None)]
BAL = {"cur": 200000, "hh": 80000, "sav": 500000, "act": 30000}
LAST = {a: TODAY for a in BAL}


def history():
    rows = []
    for mm in ("2026-10", "2026-11", "2026-12", "2027-01"):
        rows.append(tx(f"r{mm}", f"{mm}-01", -90000, "RENTLAND PARIS", "hh"))
    rows += [tx("ph1", "2026-11-15", -3000, "PHONECO PARIS"), tx("ph2", "2026-12-15", -3000, "PHONECO PARIS")]
    rows += [tx(f"v{k}", f"2026-{m:02d}-{k:02d}", -1500, "SHOPDEMO") for m in (10, 11, 12) for k in (3, 8, 17, 25)]
    return rows


def stores(goal=True, debt=True):
    s, o, r, g = MemorySubsStore(), MemoryOcc(), MemoryReserve(), MemoryGoals()
    for it in (item("cccccccccccc", "PHONECO", "cur", "monthly", "2027-01-15", "2026-12-15", 30.0),
               item("eeeeeeeeeeee", "RENTLAND", "hh", "monthly", "2027-02-01", "2027-01-01", 900.0),
               item("aaaaaaaaaaaa", "INSURANC", "cur", "annual", "2027-04-14", "2026-04-14", 584.93, user_label="Car insurance", flags={"planned_cents": 61418}, reserve_mode="sinking")):
        run(s.put_item("alice", it))
    if goal:
        g.known["alice"] = {"g1": GoalTerm("g1", "Trip", 10000, "per_month")}
    if debt:
        run(g.put_debt("alice", DebtTerm("", "Car loan", 5000, "loan", 400, 20)))
    return s, o, r, g


def assemble(s, o, r, g, roles=ROLES, pairs=(), schedules=None, days=60, **k):
    sch = [Schedule("s1", "cur", "day_of_month", {"day": 25}, 1, 9500, True)] if schedules is None else schedules
    return run(FR.assemble(person="alice", today=TODAY, days=days, paths=2000, pay=PAY, txs=history(), accounts=accounts(), balances=BAL, last_booked=LAST, roles=roles, schedules=sch,
                           items_store=s, occ_store=o, reserve_store=r, goal_store=g, pairs=list(pairs), buffer_cents=60000, **k))


def by_id(params):
    return {i["id"]: i for i in params["items"]} | {t["id"]: t for t in params["transfers"]}


def test_roles_are_pools_and_every_bill_is_paid_from_the_pool_of_its_account():
    b = assemble(*stores())
    p = b["params"]
    assert [(x["id"], x["start_balance_cents"], x["buffer_cents"]) for x in p["pools"]] == [("personal", 200000, 60000), ("household", 80000, 0), ("savings", 500000, 0)] \
        and p["horizon_days"] == 60 and p["paths"] == 2000 and p["period_days"] == 15
    items = by_id(p)
    phone = items["cccccccccccc:2027-01-15"]
    assert (phone["kind"], phone["pool"], phone["expected_cents"], phone["window"]) == ("bill", "personal", 3000, ["2027-01-13", "2027-01-17"])
    rent = items["eeeeeeeeeeee:2027-02-01"]
    assert rent["pool"] == "household" and rent["expected_cents"] == 90000                                             # the shared account's own bill: from the household pool
    assert not any("activity" in x["id"] for x in p["pools"])                                                          # the rental account has no pool of its own here
    assert items["income:s1:0"]["window"] == ["2027-01-24", "2027-01-26"] and items["income:s1:0"]["kind"] == "income" and items["income:s1:0"]["p"] == 0.95 and items["income:s1:1"]["expected_cents"] == 240000


def test_the_calendar_and_the_forecast_read_the_same_items():
    b = assemble(*stores())
    listed = {i["id"] for i in b["listed"] if "repeat" not in i}
    sent = {i["id"] for i in b["params"]["items"]} | {t["id"] for t in b["params"]["transfers"]}
    assert listed <= sent and not any(k.startswith("_") for i in b["params"]["items"] for k in i)                    # private markers never reach the engine
    res = CE_forecast(b)
    out = FR.present(res, b, 60000, TODAY)
    shown = {i["label"] for w in out["calendar"] for i in w["items"]}
    assert {"Phoneco", "Rentland", "SALARY"} <= shown and all(w["week_start"] <= max(r["date"] for r in out["pools"][0]["series"]) for w in out["calendar"])
    assert all(w["balance_after_cents"] is not None for w in out["calendar"]) and out["bands"] is False and out["engine"] == "python"


def CE_forecast(b):
    return run(CE.forecast(b["params"], env={}))


def test_standing_transfers_goals_debts_and_the_household():
    pairs = [{"out_account": "cur", "in_account": "hh", "amount_cents": 40000, "out_day": f"{m}-20"} for m in ("2026-10", "2026-11", "2026-12")]
    b = assemble(*stores(), pairs=pairs)
    tr = {t["id"]: t for t in b["params"]["transfers"]}
    assert (tr["household"]["from"], tr["household"]["to"], tr["household"]["expected_cents"], tr["household"]["window"], tr["household"]["repeat"]) == ("personal", "household", 40000, ["2027-01-20"] * 2, {"every_months": 1})
    assert (tr["goal:g1:0"]["to"], tr["goal:g1:0"]["expected_cents"], tr["goal:g1:0"]["window"]) == ("savings", 10000, ["2027-01-25"] * 2)           # the contribution to the savings account, on payday
    debt = by_id(b["params"])["debt:1"]
    assert (debt["kind"], debt["pool"], debt["expected_cents"], debt["window"], debt["repeat"]) == ("bill", "personal", 5000, ["2027-01-20"] * 2, {"every_months": 1})
    share = assemble(*stores())["params"]["transfers"][0]
    assert share["id"] == "household" and share["window"] == ["2027-02-01"] * 2 and share["expected_cents"] == 45000                    # no contribution seen: the assumed share, from the 1st
    done = assemble(*stores(), pairs=pairs + [{"out_account": "cur", "in_account": "hh", "amount_cents": 40000, "out_day": "2027-01-05"}])
    assert done["params"]["transfers"][0]["window"] == ["2027-02-20"] * 2                                              # this month's contribution already left: the next one
    nosav = assemble(*stores(), roles=[r for r in ROLES if r[0] != "sav"])
    assert "goal:g1:0" in {i["id"] for i in nosav["params"]["items"]}                                                  # no savings pool: the contribution leaves the cash as a bill


def test_a_per_payday_goal_follows_every_payday_a_linked_item_is_not_counted_twice_and_a_dateless_debt_is_said():
    s, o, r, g = stores()
    g.known["alice"] = {"g1": GoalTerm("g1", "Weekly", 2000, "per_payday")}
    b = assemble(s, o, r, g, days=70)
    ids = [t["id"] for t in b["params"]["transfers"] if t["id"].startswith("goal:")]
    assert len(ids) == 3 and all("repeat" not in t for t in b["params"]["transfers"] if t["id"].startswith("goal:"))      # 25 Jan, 25 Feb, 25 Mar
    s2, o2, r2, g2 = stores()
    run(s2.put_item("alice", item("bbbbbbbbbbbb", "SAVEORDER", "cur", "monthly", "2027-01-12", "2026-12-12", 100.0)))
    g2.known["alice"] = {"g1": GoalTerm("g1", "Trip", 10000, "per_month", "bbbbbbbbbbbb")}
    b2 = assemble(s2, o2, r2, g2)
    assert not any(t["id"].startswith("goal:") for t in b2["params"]["transfers"]) and "bbbbbbbbbbbb:2027-01-12" in by_id(b2["params"])      # its own bill, once
    run(g2.put_debt("alice", DebtTerm("", "Card", 2000, "card", 0, None, None)))
    assert any("no date" in n for n in assemble(s2, o2, r2, g2)["notes"])


def test_a_manual_paid_bill_leaves_the_cash_today_a_late_one_is_due_today_and_the_rest_is_left_out():
    s, o, r, g = stores(goal=False, debt=False)
    run(o.put("alice", Decision("cccccccccccc", d("2027-01-15"), "manual_paid", "", 3000, d("2027-01-09"), "person", d("2027-01-09"))))
    b = assemble(s, o, r, g)
    it = by_id(b["params"])
    assert it["cccccccccccc:2027-01-15:manual"]["window"] == ["2027-01-10"] * 2 and it["cccccccccccc:2027-01-15:manual"]["expected_cents"] == 3000 and "cccccccccccc:2027-01-15" not in it
    s2, o2, r2, g2 = stores(goal=False, debt=False)
    run(s2.put_item("alice", item("dddddddddddd", "LOANPAY", "cur", "monthly", "2027-01-20", "2026-12-20", 50.0)))
    late = by_id(assemble(s2, o2, r2, g2)["params"])["dddddddddddd:2026-12-20"]
    assert late["window"] == ["2027-01-10"] * 2 and late["expected_cents"] == 5000                                      # overdue: still to leave, today


def test_the_variable_spend_history_is_twelve_months_of_daily_totals_without_fixed_costs_transfers_and_other_pools():
    rows = [(d("2026-12-20"), -1500, "SHOP", "cur"), (d("2026-12-20"), -500, "SHOP", "cur"), (d("2026-12-25"), -9000, "PHONECO", "cur"), (d("2026-12-26"), -777, "SHOP", "hh"),
            (d("2026-12-22"), -4000, "SHOP", "cur"), (d("2026-12-01"), -1, "SHOP", "cur")]
    hist, first = FR.variable_history(rows, [("PHONECO", "cur")], {"cur"}, TODAY)
    assert first == d("2026-12-01") and len(hist) == 40 and hist[19] == 2000 and hist[21] == 4000 and hist[24] == 0 and hist[0] == 1       # 20 Dec: 15.00 + 5.00; the phone and the other pool's day are left out
    assert FR.variable_history([(d("2027-01-05"), -100, "SHOP", "cur")], [], {"cur"}, TODAY) == ([], None)              # less than a week of history: none
    assert FR.variable_history([], [], {"cur"}, TODAY) == ([], None)
    long = [(d("2025-06-01"), -100, "SHOP", "cur")]
    assert len(FR.variable_history(long, [], {"cur"}, TODAY)[0]) == 365


def test_the_seed_is_one_per_person_and_day_and_warnings_are_words():
    assert FR.seed_of("alice", TODAY) == FR.seed_of("alice", TODAY) != FR.seed_of("bob", TODAY) and FR.seed_of("alice", TODAY) != FR.seed_of("alice", d("2027-01-11"))
    low = lambda a, b: {"date": "2027-01-14", "p50_cents": a, "p10_cents": b}   # noqa: E731
    assert FR.warning(low(5000, 4000), 6000)["level"] == "below_buffer" and "below your buffer on 2027-01-14" in FR.warning(low(5000, 4000), 6000)["text"]
    assert FR.warning(low(7000, 4000), 6000)["level"] == "may_dip" and "may dip" in FR.warning(low(7000, 4000), 6000)["text"]
    assert FR.warning(low(-1, -9), 6000)["level"] == "below_zero" and "below zero" in FR.warning(low(-1, -9), 6000)["text"]
    assert FR.warning(low(9000, 8000), 6000) == {"level": "none", "date": "2027-01-14", "text": ""}


def test_earmarks_are_a_line_of_their_own_never_an_outflow():
    s, o, r, g = stores()
    run(r.set_earmark("alice", Earmark("aaaaaaaaaaaa", "sav", 30000)))
    b = assemble(s, o, r, g)
    assert b["earmarked_cents"] == 30000 and not any("aaaaaaaaaaaa" in i["id"] and i["expected_cents"] == 30000 for i in b["params"]["items"])


def test_an_irregular_or_unknown_income_is_said_and_not_in_the_forecast():
    b = assemble(*stores(), schedules=[Schedule("s1", "cur", "irregular", {}, 0, None, True), Schedule("gone", "cur", "day_of_month", {"day": 3})])
    assert not any(i["kind"] == "income" for i in b["params"]["items"]) and any("irregular" in n for n in b["notes"]) and any("no stream" in n for n in b["notes"])


# ── the route and the flags ─────────────────────────────────────────────────

ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_FORECAST": "1",
       "FINANCE_PLAN_CASHFLOW_ROLES": "1"}


@pytest.fixture
def cf(client, monkeypatch):
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    from finance_agent.plan.store_env import MemoryEnvelopeStore
    from finance_agent.plan.store_links import MemoryLinks
    from finance_agent.view import cashflow_routes, plan_env_routes as PE
    s, o, r, g = stores()
    for n, v in (("native_store", MemoryStore()), ("plan_settings", MemorySettings()), ("plan_subs", s), ("plan_occ", o), ("plan_reserve", r), ("plan_goalsrc", g), ("plan_roles", MemoryRoles()),
                 ("plan_links", MemoryLinks()), ("plan_env", MemoryEnvelopeStore())):
        setattr(st, n, v)
        setattr(st, n + "_ready", True)
    for acc, roles in (("cur", ["income", "spending"]), ("hh", ["shared_household"]), ("sav", ["savings"]), ("act", ["side_activity"])):
        run(st.plan_roles.replace_roles("alice", acc, [RoleRow(acc, x) for x in roles]))
    run(st.plan_roles.set_schedule("alice", Schedule("s1", "cur", "day_of_month", {"day": 25}, 1, 9500, True)))

    async def facts(request, who):
        return TODAY, history(), PAY, await cashflow_routes.runtime.person_setting(request, who.user)

    async def accts(request, person):
        return accounts()

    async def pe_accounts(request, who):
        return list(accounts().values()), dict(BAL), dict(LAST)

    async def load(request, who, a, b, **k):
        return [], {}, {}
    monkeypatch.setattr(cashflow_routes, "_reserve_facts", facts)
    monkeypatch.setattr(appmod, "_load_txs", load)
    monkeypatch.setattr(appmod, "oggi", lambda: TODAY)
    monkeypatch.setattr("finance_agent.plan.loaders.accounts_of", accts)
    monkeypatch.setattr(PE, "_accounts", pe_accounts)
    monkeypatch.delenv("FINANCE_ENGINE_URL", raising=False)
    yield client, st
    for k in ("native_store", "plan_settings", "plan_subs", "plan_occ", "plan_reserve", "plan_goalsrc", "plan_roles", "plan_links", "plan_env"):
        setattr(st, k, None)
        setattr(st, k + "_ready", None)


def test_the_route_is_hidden_until_the_forecast_part_the_person_and_the_switch_are_on(cf, monkeypatch):
    c, _ = cf
    assert c.get(P + "/cashflow/forecast").status_code == 404
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert c.get(P + "/cashflow/forecast").status_code == 404
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True})
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_FORECAST")
    assert c.get(P + "/cashflow/forecast").status_code == 404
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_FORECAST", "1")
    r = c.get(P + "/cashflow/forecast")
    assert r.status_code == 200, r.text
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "cashflow" in p]
    assert c.get(P + "/cashflow/forecast?days=6").status_code == 422 and c.get(P + "/cashflow/forecast?days=121").status_code == 422


def test_the_route_end_to_end_without_an_engine_is_the_labelled_line(cf):
    c, _ = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True, "buffer_mode": "amount", "buffer_value": 600})
    got = c.get(P + "/cashflow/forecast?days=60").json()
    assert got["capability"] == "cashflow" and got["unit"] == "cents" and got["estimate"] is True and (got["engine"], got["bands"]) == ("python", False)
    assert got["assumptions"]["paths"] == 0 and got["assumptions"]["horizon_days"] == 60 and [p["id"] for p in got["pools"]] == ["personal", "household", "savings"]
    personal = got["pools"][0]
    assert len(personal["series"]) == 61 and personal["series"][0] == {"date": "2027-01-10", "low_cents": 200000, "expected_cents": 200000, "high_cents": 200000}
    assert all(r["low_cents"] == r["expected_cents"] == r["high_cents"] for r in personal["series"])
    assert personal["lowest_day"]["p50_cents"] == min(r["expected_cents"] for r in personal["series"]) and personal["warning"]["level"] in ("none", "below_buffer", "may_dip", "below_zero")
    assert got["calendar"] and got["data_gaps"] == [] and got["earmarked_cents"] == 0
    assert c.get(P + "/cashflow/forecast", headers={"X-Brain-User": "bob"}).status_code == 404


def test_the_route_uses_the_engine_when_it_answers(cf, monkeypatch):
    c, _ = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    monkeypatch.setenv("FINANCE_ENGINE_URL", "http://127.0.0.1:8802")
    seen = []

    async def fake(url, params, transport):
        seen.append(params)
        row = {"date": "2027-01-10", "p10_cents": 1, "p50_cents": 2, "p90_cents": 3}
        pool = {"id": "personal", "kind": "personal", "series": [row], "lowest_day": {"date": "2027-01-10", "p50_cents": 2, "p10_cents": 1}, "first_below_buffer": None, "end": row}
        return {"as_of": "2027-01-10", "estimate": True, "assumptions": {"paths": params["paths"]}, "pools": [pool]}
    monkeypatch.setattr(CE, "_post", fake)
    got = c.get(P + "/cashflow/forecast").json()
    assert (got["engine"], got["bands"]) == ("rust", True) and got["pools"][0]["series"] == [{"date": "2027-01-10", "low_cents": 1, "expected_cents": 2, "high_cents": 3}]
    assert seen[0]["paths"] == 2000 and seen[0]["horizon_days"] == 90 and seen[0]["seed"] == FR.seed_of("alice", TODAY)
