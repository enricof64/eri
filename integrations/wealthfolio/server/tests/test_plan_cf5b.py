# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF5b (docs/dev/eri-finance-cashflow.md 3.8, 3.9, 14.2, 23.5): the leftovers of CF5 and CF6 that need nothing else: the person's own forecast horizon
(`plan_setting.forecast_horizon_days`, read), the pay-aligned month, the expected sweep from a side activity («from the activity») and the split of the personal pool in the
forecast (`split_personal`). Each is off or at its old value by default and the output is byte-identical then. Invented data only."""
import asyncio
import json
from datetime import date
from pathlib import Path

import pytest

from finance_agent import app as appmod
from finance_agent.plan import cashflow_forecast_read as FR, cashflow_spendable as CS, cashflow_spendable_read as CSR
from finance_agent.plan.settings import MemorySettings, PlanSetting, clean
from finance_agent.plan.store_roles import MemoryRoles, RoleRow, Schedule
from finance_agent.plan.types import PlanAccount
import test_plan_cf5 as T5
import test_plan_cf6 as T6

HERE = Path(__file__).resolve().parents[1]
P = "/app/view/v1"
TODAY = date(2027, 1, 10)


def run(c):
    return asyncio.run(c)


def d(s):
    return date.fromisoformat(s)


# ── the settings ────────────────────────────────────────────────────────────

def test_the_new_settings_have_the_old_behaviour_as_default_and_refuse_nonsense():
    s = PlanSetting()
    assert (s.forecast_horizon_days, s.month_mode, s.split_personal, s.activity_sweep_cents) == (90, "calendar", False, 0)
    assert clean({"forecast_horizon_days": 30, "month_mode": "pay_aligned", "split_personal": True, "activity_sweep_cents": 25000}) == \
        {"forecast_horizon_days": 30, "month_mode": "pay_aligned", "split_personal": True, "activity_sweep_cents": 25000}
    for bad in ({"forecast_horizon_days": 6}, {"forecast_horizon_days": 121}, {"forecast_horizon_days": True}, {"month_mode": "weekly"}, {"split_personal": 1}, {"activity_sweep_cents": -1},
                {"activity_sweep_cents": 1.5}, {"activity_sweep_cents": True}):
        with pytest.raises(ValueError):
            clean(bad)
    st = MemorySettings()
    assert run(st.put("alice", {"month_mode": "pay_aligned"})).month_mode == "pay_aligned" and run(st.get("bob")).month_mode == "calendar"


def test_the_schema_is_additive_and_the_rollback_drops_only_its_own():
    import re
    code = lambda n: re.sub(r"--[^\n]*", "", (HERE / "finance_agent" / "native" / n).read_text())  # noqa: E731
    up, down = code("schema_plan_cf5b.sql"), code("schema_plan_cf5b_rollback.sql")
    for col in ("month_mode", "split_personal", "activity_sweep_cents"):
        assert f"ADD COLUMN IF NOT EXISTS {col} " in up and f"DROP COLUMN IF EXISTS {col};" in down
    assert "forecast_horizon_days" not in down                                                           # CF0 created it: its rollback drops it
    assert "schema_plan_cf5b.sql" in (HERE / "finance_agent" / "native" / "store.py").read_text()
    assert "schema_plan_cf5b.sql" in (HERE / "finance_agent" / "plan" / "settings.py").read_text()


# ── the pay-aligned month and the sweep ─────────────────────────────────────

PAYDAY_PAY = {**T5.PAY, "period": {**T5.PAY["period"], "start": "2026-12-25"}}       # the period starts ON the payday (cashflow_period.pay_period)


def month(**k):
    got = run(CSR.assemble(person="alice", today=TODAY, pay=PAYDAY_PAY, txs=T5.history(), accounts=T5.accounts(), balances=T5.BAL, last_booked=T5.LAST, roles=k.pop("roles", T5.ROLES),
                           schedules=[Schedule("s1", "cur", "day_of_month", {"day": 25}, 0, None, True)], items_store=T5.stores()[0], occ_store=T5.stores()[1], reserve_store=T5.stores()[2],
                           goal_store=T5.stores()[3], pairs=k.pop("pairs", []), **k))
    return CS.spendable(got["inputs"]), got


def test_the_default_is_the_calendar_month_and_the_output_is_unchanged():
    base, _ = month()
    assert base["month"]["month"] == "2027-01" and "window" not in base["month"] and "activity_sweep_landed" not in base["month"]["lines"]
    again, _ = month(month_mode="calendar", activity_sweep_cents=0)
    assert json.dumps(again, sort_keys=True) == json.dumps(base, sort_keys=True)


def test_a_pay_aligned_month_runs_from_one_payday_to_the_day_before_the_next():
    cal, _ = month()
    al, _ = month(month_mode="pay_aligned")
    m = al["month"]
    assert m["window"] == {"mode": "pay_aligned", "from": "2026-12-25", "to": "2027-01-24"} and m["month"] == "2026-12"
    assert m["lines"]["income_expected"] == 240000 and m["paydays"] == 1                                    # the payday that opens the period funds it (25 Dec), not the one that closes it
    assert cal["month"]["lines"]["income_expected"] == 240000 and al["until_payday"] == cal["until_payday"]  # the cash-based headline never moves
    assert [b["label"] for b in al["lines"]["R"]["bills"]] == [b["label"] for b in cal["lines"]["R"]["bills"]]


def test_a_period_with_no_day_in_it_falls_back_to_the_calendar_month():
    first, last, label, aligned = CS.month_window(TODAY, d("2027-01-10"), d("2027-01-10"), "pay_aligned")
    assert (first, last, label, aligned) == (d("2027-01-01"), d("2027-01-31"), "2027-01", False)
    assert CS.month_window(TODAY, d("2026-12-25"), d("2027-01-25"), "pay_aligned") == (d("2026-12-25"), d("2027-01-24"), "2026-12", True)
    assert CS.month_window(TODAY, d("2026-12-25"), d("2027-01-25"), "calendar")[2:] == ("2027-01", False)


def test_the_income_dates_of_a_window_can_span_two_months():
    sch = Schedule("s1", "cur", "day_of_month", {"day": 3}, 0, None, True)
    got = CSR._income_dates(sch, {"last_date": "2026-12-03"}, d("2026-12-20"), d("2027-01-10"), frozenset())
    assert got == [d("2027-01-03")]
    one = CSR._income_dates(sch, {"last_date": "2026-12-03"}, d("2027-01-01"), d("2027-01-31"), frozenset())
    assert one == [d("2027-01-03")]


def test_the_expected_sweep_is_its_own_line_counts_when_landed_and_needs_an_activity_account():
    off, _ = month()
    on, got = month(activity_sweep_cents=30000)
    assert on["month"]["lines"]["activity_sweep"] == 30000 and on["month"]["lines"]["activity_sweep_landed"] == 0
    assert on["month"]["spendable_month_cents"] == off["month"]["spendable_month_cents"] + 30000 and on["until_payday"] == off["until_payday"]
    pairs = [{"out_account": "act", "in_account": "cur", "amount_cents": 30000, "out_day": "2027-01-05"}, {"out_account": "act", "in_account": "cur", "amount_cents": 99, "out_day": "2026-11-05"}]
    landed, _ = month(activity_sweep_cents=30000, pairs=pairs)
    assert landed["month"]["lines"]["activity_sweep_landed"] == 30000                                         # only this window's transfer
    none, g2 = month(activity_sweep_cents=30000, roles=[r for r in T5.ROLES if r[0] != "act"])
    assert none["month"]["lines"]["activity_sweep"] == 0 and any("no account has the side-activity role" in n for n in none["notes"] + g2["notes"])


# ── the split of the personal pool in the forecast ──────────────────────────

ACC = {**T6.accounts(), "inc": PlanAccount("inc", "Salary account", "bank")}
ROLES = [("inc", "income", None), ("cur", "spending", None), ("hh", "shared_household", None), ("sav", "savings", None), ("act", "side_activity", None)]
BAL = {**T6.BAL, "inc": 150000, "cur": 40000}
LAST = {a: TODAY for a in BAL}


def fc(split, pairs=(), **k):
    s, o, r, g = T6.stores()
    sch = [Schedule("s1", "inc", "day_of_month", {"day": 25}, 1, 9500, True)]
    return run(FR.assemble(person="alice", today=TODAY, days=60, paths=0, pay=T6.PAY, txs=T6.history(), accounts=ACC, balances=BAL, last_booked=LAST, roles=ROLES, schedules=sch,
                           items_store=s, occ_store=o, reserve_store=r, goal_store=g, pairs=list(pairs), buffer_cents=60000, split_personal=split, **k))


def test_the_default_keeps_one_merged_personal_pool():
    b = fc(False)
    assert [(p["id"], p["start_balance_cents"]) for p in b["params"]["pools"]][:1] == [("personal", 190000)] and "personal_income" not in {p["id"] for p in b["params"]["pools"]}
    assert not any(t["id"] == "top_up" for t in b["params"]["transfers"])


def test_split_personal_makes_two_pools_of_kind_personal_joined_by_the_standing_top_up():
    pairs = [{"out_account": "inc", "in_account": "cur", "amount_cents": 100000, "out_day": f"{m}-12"} for m in ("2026-10", "2026-11", "2026-12")]
    b = fc(True, pairs)
    rows = {p["id"]: p for p in b["params"]["pools"]}
    assert [(p["id"], p["kind"], p["start_balance_cents"], p["buffer_cents"]) for p in b["params"]["pools"]][:2] == [("personal", "personal", 40000, 60000), ("personal_income", "personal", 150000, 0)]
    tr = {t["id"]: t for t in b["params"]["transfers"]}
    assert (tr["top_up"]["from"], tr["top_up"]["to"], tr["top_up"]["expected_cents"], tr["top_up"]["window"], tr["top_up"]["repeat"]) == ("personal_income", "personal", 100000, ["2027-01-12"] * 2, {"every_months": 1})
    items = {i["id"]: i for i in b["params"]["items"]}
    assert items["income:s1:0"]["pool"] == "personal_income" and items["cccccccccccc:2027-01-15"]["pool"] == "personal"          # salary lands in the income pool, the phone is paid from spending
    assert b["params"]["variable"]["pool"] == "personal" and rows["personal"]["start_balance_cents"] + rows["personal_income"]["start_balance_cents"] == 190000
    res = run(T6.CE.forecast(b["params"], env={}))
    out = FR.present(res, b, 60000, TODAY)
    assert [p["id"] for p in out["pools"]][:2] == ["personal", "personal_income"] and not [n for n in b["notes"] if "split but no standing" in n]
    merged = fc(False, pairs)
    mres = run(T6.CE.forecast(merged["params"], env={}))
    total = lambda r, day: sum(p["series"][day]["p50_cents"] for p in r["pools"] if p["kind"] == "personal")   # noqa: E731
    assert all(total(res, k) == total(mres, k) for k in (0, 5, 20, 40, 60))                                  # the split moves cash between the two pools, never creates or loses any


def test_without_a_top_up_the_split_says_so():
    b = fc(True)
    assert any("no standing top-up" in n for n in b["notes"]) and not any(t["id"] == "top_up" for t in b["params"]["transfers"])
    one = fc(True, [{"out_account": "inc", "in_account": "cur", "amount_cents": 5000, "out_day": "2027-01-05"}])
    assert any("no standing top-up" in n for n in one["notes"])                                              # this month's one only: no full month seen


# ── the route: the horizon ──────────────────────────────────────────────────

ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_FORECAST": "1",
       "FINANCE_PLAN_CASHFLOW_ROLES": "1", "FINANCE_PLAN_CASHFLOW_PLAN": "1"}


@pytest.fixture
def cf(client, monkeypatch):
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    from finance_agent.plan.store_env import MemoryEnvelopeStore
    from finance_agent.plan.store_links import MemoryLinks
    from finance_agent.view import cashflow_routes, plan_env_routes as PE
    s, o, r, g = T6.stores()
    for n, v in (("native_store", MemoryStore()), ("plan_settings", MemorySettings()), ("plan_subs", s), ("plan_occ", o), ("plan_reserve", r), ("plan_goalsrc", g), ("plan_roles", MemoryRoles()),
                 ("plan_links", MemoryLinks()), ("plan_env", MemoryEnvelopeStore())):
        setattr(st, n, v)
        setattr(st, n + "_ready", True)
    for acc, roles in (("cur", ["income", "spending"]), ("hh", ["shared_household"]), ("sav", ["savings"]), ("act", ["side_activity"])):
        run(st.plan_roles.replace_roles("alice", acc, [RoleRow(acc, x) for x in roles]))
    run(st.plan_roles.set_schedule("alice", Schedule("s1", "cur", "day_of_month", {"day": 25}, 1, 9500, True)))

    async def facts(request, who):
        return TODAY, T6.history(), T6.PAY, await cashflow_routes.runtime.person_setting(request, who.user)

    async def accts(request, person):
        return T6.accounts()

    async def pe_accounts(request, who):
        return list(T6.accounts().values()), dict(T6.BAL), dict(T6.LAST)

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


def test_the_forecast_default_horizon_is_the_persons_own_setting_and_90_when_unset(cf):
    c, st = cf
    assert c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True}).status_code == 200
    default = c.get(P + "/cashflow/forecast")
    assert default.status_code == 200 and default.json()["assumptions"]["horizon_days"] == 90
    assert default.json() == c.get(P + "/cashflow/forecast?days=90").json()                                  # unset = the old default, byte for byte
    r = c.put(P + "/native/plan/setting", json={"forecast_horizon_days": 30, "month_mode": "pay_aligned", "split_personal": True, "activity_sweep_cents": 1000})
    assert r.status_code == 200 and r.json()["forecast_horizon_days"] == 30
    assert c.get(P + "/cashflow/forecast").json()["assumptions"]["horizon_days"] == 30
    assert c.get(P + "/cashflow/forecast?days=45").json()["assumptions"]["horizon_days"] == 45               # an explicit `days` always wins
    assert c.put(P + "/native/plan/setting", json={"forecast_horizon_days": 500}).status_code == 422
    got = c.get(P + "/native/plan/setting").json()
    assert (got["month_mode"], got["split_personal"], got["activity_sweep_cents"]) == ("pay_aligned", True, 1000)


def test_the_spendable_route_reads_the_month_mode_and_the_sweep(cf):
    c, st = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    base = c.get(P + "/cashflow/spendable").json()
    assert "window" not in base["month"] and base["month"]["month"] == "2027-01"
    c.put(P + "/native/plan/setting", json={"month_mode": "pay_aligned", "activity_sweep_cents": 20000})
    got = c.get(P + "/cashflow/spendable").json()
    assert got["month"]["window"]["mode"] == "pay_aligned" and got["month"]["lines"]["activity_sweep"] == 20000 and got["until_payday"] == base["until_payday"]
