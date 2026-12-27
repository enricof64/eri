# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF4 (docs/dev/eri-finance-cashflow.md 5.5, 6, 14.2, 19): the recurring-item columns, the reserve plan (set-aside schedule by largest remainder,
catch-up, funded and earmarked reserves), the cap on the irregular costs against discretionary spending, and the approved writes. Invented data only; the shared golden file
(`reserve_plan` cases) holds the Rust port to the same answers."""
import asyncio
import json
import re
from datetime import date
from pathlib import Path

import httpx
import pytest

from finance_agent import app as appmod, cashflow
from finance_agent.native import store as nstore
from finance_agent.plan import cashflow_match, cashflow_occurrence as CO, cashflow_recurring as CR, cashflow_reserve as CRV, cashflow_reserves as CRes, flags, ops_cashflow, read_subs, subscriptions as S  # noqa: F401
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan.registry import OPS
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_reserve import Earmark, MemoryReserve
from finance_agent.plan.store_roles import MemoryRoles, RoleRow
from finance_agent.plan.store_subs import Item, MemorySubsStore
from finance_agent.plan.types import PlanAccount, PlanTx

HERE = Path(__file__).resolve().parents[1]
GOLDEN = Path(__file__).resolve().parents[4] / "shared" / "finance-match-golden" / "cases.jsonl"
P = "/app/view/v1"
TODAY = date(2027, 1, 10)
CASES = {c["name"]: c for c in map(json.loads, GOLDEN.read_text().splitlines()) if c["kind"] == "reserve_plan"}


def run(c):
    return asyncio.run(c)


def plan(name):
    return CASES[name]["expect"]


def sched(r):
    return [s["set_aside_cents"] for s in r["schedule"]]


# ── the reserve plan: spec 6.2 on the golden cases ──────────────────────────

def test_the_schedule_sums_to_the_need_to_the_cent_by_largest_remainder():
    for name, c in CASES.items():
        for r in c["expect"]["reserves"]:
            assert sum(sched(r)) == r["need_cents"], name
            assert max(sched(r)) - min(sched(r)) <= 1                                       # the cents are spread, never piled on one payday
            assert r["accrued_target_by_period"][-1]["accrued_target_cents"] == min(r["funded_cents"], r["planned_cents"]) + r["need_cents"]
    assert sched(plan("hundred-over-three")["reserves"][0]) == [34, 33, 33]


def test_a_payday_today_counts_the_due_day_does_not_and_a_short_runway_is_catch_up():
    one = plan("a-payday-today-counts-and-the-due-day-does-not")["reserves"][0]
    assert (one["runway_periods"], one["schedule"][0]["payday"], one["catch_up"], one["status"]) == (1, "2027-01-25", True, "behind")
    nxt, soon = plan("catch-up-behind-the-runway")["reserves"]                                   # sorted by id: next, soon
    assert (nxt["id"], nxt["catch_up"], nxt["status"], soon["id"], soon["catch_up"], soon["status"], sched(soon)) == ("next", False, "on_track", "soon", True, "behind", [15000, 15000])
    assert plan("runway-parameter")["reserves"][0]["catch_up"] is True                     # the runway is a parameter: 5 paydays are enough for 3 but not for 6
    late, nopay = plan("past-due-and-no-paydays")["reserves"]
    assert (late["runway_periods"], sched(late), nopay["runway_periods"], sched(nopay)) == (0, [9000], 0, [9000])


def test_funded_reserves_need_less_and_a_fully_funded_one_is_ahead_with_nothing_to_set_aside():
    a, b, c = plan("partly-funded-and-fully-funded")["reserves"]
    assert (a["need_cents"], a["status"]) == (35000, "on_track") and sum(sched(a)) == 35000
    assert (b["need_cents"], b["status"], sched(b)) == (0, "ahead", [0] * 5) and c["need_cents"] == 0 and c["accrued_target_by_period"][0]["accrued_target_cents"] == 40000


def test_the_cap_on_irregular_costs_is_exact_the_largest_goes_first_and_ties_go_by_id():
    at = plan("buckets-exactly-at-the-cap")["irregular"]
    over = plan("buckets-one-cent-over-the-cap")
    assert (at["over_cap"], at["total_cents"], at["cap_cents"]) == (False, 10000, 10000)       # at the cap: nothing is dropped
    assert [(b["id"], b["reserved"], b["reason"]) for b in over["buckets"]] == [("a", False, "over_cap"), ("b", True, "")] and over["irregular"]["total_cents"] == 4000
    tie = plan("buckets-drop-largest-first-ties-by-id")
    assert [(b["id"], b["reserved"]) for b in tie["buckets"]] == [("a", False), ("b", True), ("c", True), ("d", True)]      # three equal: the first id goes, then the total fits
    assert plan("buckets-no-figure-no-cap")["irregular"]["cap_applied"] is False and plan("buckets-no-figure-no-cap")["irregular"]["cap_cents"] is None
    zero = plan("buckets-zero-cap")
    assert [b["reserved"] for b in zero["buckets"]] == [False, True] and zero["irregular"]["total_cents"] == 0       # a bucket of nothing costs nothing and stays


def test_bad_input_is_a_value_error_and_the_door_uses_rust_when_it_answers():
    for bad in ({"paydays": ["2027-02-01", "2027-01-01"]}, {"paydays": ["nope"]}, {"min_runway_periods": 0}, {"irregular_cap_bp": 10001}, {"discretionary_monthly_cents": -1},
                {"reserves": [{"id": "a", "planned_cents": -1, "due": "2027-02-01"}]}, {"reserves": [{"id": "a", "planned_cents": 1, "due": "x"}]},
                {"reserves": [{"id": "a", "planned_cents": 1, "due": "2027-02-01"}], "buckets": [{"id": "a", "annualised_cents": 1}]}):
        with pytest.raises(ValueError):
            CRV.clean(bad)
        with pytest.raises(ValueError):
            run(cashflow_match.reserve_plan(TODAY, bad, env={}))
    p = CASES["hundred-over-three"]["request"]["params"]
    seen = []

    def ok(r):
        seen.append(json.loads(r.content))
        return httpx.Response(200, json={"v": 1, "op": "cf_reserve_plan", "result": {"reserves": [], "buckets": [], "irregular": {}, "estimate": True}})
    env = {"FINANCE_MATCH_URL": "http://127.0.0.1:8798"}
    assert run(cashflow_match.reserve_plan(TODAY, p, env=env, transport=httpx.MockTransport(ok)))["engine"] == "rust" and seen[0]["op"] == "cf_reserve_plan"
    down = run(cashflow_match.reserve_plan(TODAY, p, env=env, transport=httpx.MockTransport(lambda r: httpx.Response(500, json={}))))
    assert down["engine"] == "python" and down["reserves"][0]["need_cents"] == 100


# ── the orchestration: items, paydays, discretionary spending ───────────────

def tx(i, day, cents, desc="SHOPDEMO PARIS", acc="cur", **k):
    return PlanTx(i, date.fromisoformat(day), cents, acc, desc, **k)


def item(sid="aaaaaaaaaaaa", cadence="annual", **k):
    d = dict(sid=sid, person="alice", key="INSURANC", account="cur", cadence=cadence, direction="out", state="active", user_label="Car insurance", last_amount=584.93,
             first_seen="2025-04-14", last_seen="2026-04-14", next_due="2027-04-14", flags={"planned_cents": 61418})
    d.update(k)
    return Item(**d)


PAY = {"period": {"start": "2026-12-26", "end": "2027-01-25"}, "streams": [{"primary": True, "rule": "day_of_month", "anchor": {"day": 25}}]}


def test_the_next_paydays_follow_the_primary_income_rule_and_fall_back_to_thirty_days():
    d = CRes.upcoming_paydays(PAY, TODAY, count=4)
    assert [x.isoformat() for x in d] == ["2027-01-25", "2027-02-25", "2027-03-25", "2027-04-25"]
    weekly = {"period": {"end": "2027-01-15"}, "streams": [{"primary": True, "rule": "every_n_weeks", "anchor": {"days": 14}}]}
    assert [x.isoformat() for x in CRes.upcoming_paydays(weekly, TODAY, count=3)] == ["2027-01-15", "2027-01-29", "2027-02-12"]
    none = {"period": {"end": "2027-01-20"}, "streams": []}
    assert [x.isoformat() for x in CRes.upcoming_paydays(none, TODAY, count=3)] == ["2027-01-20", "2027-02-19", "2027-03-21"]
    assert CRes.upcoming_paydays({"period": {"end": "2027-01-05"}, "streams": []}, TODAY, count=2)[0] > TODAY            # a boundary already passed is not a payday to come


def test_discretionary_spending_leaves_out_transfers_pending_rows_investments_and_the_fixed_recurring_payments():
    rows = []
    for m in (10, 11, 12):                                                                              # three full months of history
        rows += [tx(f"s{m}", f"2026-{m}-01", -30000), tx(f"f{m}", f"2026-{m}-06", -9000, "STREAMCO PARIS"),
                 tx(f"t{m}", f"2026-{m}-07", -50000, "VIR TO OWN", tipo="trasferimento"), tx(f"i{m}", f"2026-{m}-08", -70000, "BROKER", tipo="investimento"),
                 tx(f"p{m}", f"2026-{m}-09", -80000, "PENDING SHOP", pending=True), tx(f"c{m}", f"2026-{m}-10", 250000, "SALARY EXAMPLE")]
    fixed = item("bbbbbbbbbbbb", "monthly", key="STREAMCO")
    assert CRes.discretionary_monthly_cents(rows, [fixed], TODAY) == 30000                              # only the shopping; the subscription is a fixed cost
    assert CRes.discretionary_monthly_cents(rows, [], TODAY) == 39000                                   # without it the subscription counts as spending
    assert CRes.discretionary_monthly_cents([tx("a", "2026-12-20", -5000)], [], TODAY) is None          # no full month is covered: no cap rather than a made-up one
    two = [r for r in rows if r.day >= date(2026, 11, 1)]
    assert CRes.discretionary_monthly_cents(two, [], TODAY) == 39000                                    # a shorter history averages the months it covers


def make(items=None, rows=None):
    s, r = MemorySubsStore(), MemoryReserve()
    for it in items if items is not None else [item()]:
        run(s.put_item("alice", it))
    return s, r


def read(items=None, rows=None, earmarks=(), pay=PAY, **k):
    s, r = make(items)
    for e in earmarks:
        run(r.set_earmark("alice", e))
    return run(CRes.read(s, r, "alice", rows or [], TODAY, pay, **k))


def test_only_switched_on_active_items_have_a_reserve_and_funding_is_virtual_until_an_earmark():
    off = read([item(), item("bbbbbbbbbbbb", reserve_mode="none", key="X")])
    assert off["reserves"] == [] and off["totals"]["set_aside_this_payday"] == 0
    cand = read([item(state="candidate", reserve_mode="sinking")])
    assert cand["reserves"] == []                                                                      # a candidate never has a reserve (principle 6)
    got = read([item(reserve_mode="sinking")])
    r = got["reserves"][0]
    assert (r["due"], r["planned"], r["funded"], r["need"], r["runway_periods"], r["status"]) == ("2027-04-14", 614.18, 0.0, 614.18, 3, "on_track")
    assert r["set_aside_this_payday"] == 55.84 and r["next_payday"] == "2027-01-25" and got["estimate"] is True and got["engine"] == "python"
    assert got["totals"]["set_aside_this_payday"] == 55.84 and "moved" in got["basis"]
    pay = read([item(reserve_mode="sinking")], earmarks=[Earmark("aaaaaaaaaaaa", "sav", 20000)])["reserves"][0]
    assert (pay["funded"], pay["need"]) == (200.0, 414.18) and pay["earmarked_so_far"] == 302.51


def test_irregular_items_are_capped_against_the_discretionary_spending_through_the_whole_path():
    rows = []
    for m in (10, 11, 12):
        rows.append(tx(f"s{m}", f"2026-{m}-01", -100000))                                                # 1000.00 a month
    a = item("aaaaaaaaaaaa", "irregular", key="GARAGEDE", reserve_mode="smoothed", annualised=72000, flags={})      # 60.00 a month
    b = item("bbbbbbbbbbbb", "irregular", key="VETDEMO", reserve_mode="smoothed", annualised=48000, flags={})       # 40.00 a month
    at = read([a, b], rows, cap_bp=1000)
    assert at["totals"]["irregular_per_month"] == 100.0 and at["totals"]["irregular_cap"] == 100.0 and at["totals"]["over_cap"] is False      # 10% of 1000.00: exactly at the cap
    over = read([a, b], rows[:2] + [tx("s12", "2026-12-01", -99990)], cap_bp=1000)
    assert over["totals"]["discretionary_monthly"] == 999.96 and over["totals"]["irregular_cap"] == 99.99
    assert [(x["sid"], x["reserved"], x["reason"]) for x in over["buckets"]] == [("aaaaaaaaaaaa", False, "over_cap"), ("bbbbbbbbbbbb", True, "")] and over["totals"]["over_cap"] is True
    assert read([a, b], [], cap_bp=1000)["totals"]["irregular_cap"] is None                              # no history, no cap


def test_internal_transfers_are_in_no_total():
    rows = [tx(f"t{m}", f"2026-{m}-07", -50000, "VIR TO OWN", tipo="trasferimento") for m in (10, 11, 12)] + [tx(f"s{m}", f"2026-{m}-01", -100000) for m in (10, 11, 12)]
    got = read([item("aaaaaaaaaaaa", "irregular", key="GARAGEDE", reserve_mode="smoothed", annualised=72000, flags={})], rows, cap_bp=1000)
    assert got["totals"]["discretionary_monthly"] == 1000.0                                              # the paired legs never inflate the base of the cap


# ── the columns and the approved writes ─────────────────────────────────────

def make_ctx(items=None, roles=None):
    s, r = make(items)
    rs = MemoryRoles()
    for acc, role in roles or []:
        run(rs.set_role("alice", RoleRow(acc, role)))

    async def accts(person):
        return {"cur": PlanAccount("cur", "Current"), "sav": PlanAccount("sav", "Reserve savings")} if person == "alice" else {}

    async def loader(person, days=400):
        return []
    ctx = Ctx({"subs": s, "reserve": r, "roles": rs, "settings": MemorySettings()}, tx_loader=loader, accounts_loader=accts)
    ctx.today = TODAY
    return ctx, s, r


async def apply(ctx, name, args):
    op = OPS[name]
    a = op.validate(args)
    p = await op.prepare(ctx, "alice", a)
    return p.preview, await op.execute(ctx, "alice", {**a, "rev": p.rev})


def test_a_reserve_is_switched_on_for_an_accepted_item_only_and_the_mode_follows_the_cadence():
    ctx, s, _ = make_ctx([item(), item("bbbbbbbbbbbb", "irregular", key="GARAGEDE", annualised=72000, flags={}), item("cccccccccccc", "monthly", key="STREAMCO"),
                          item("dddddddddddd", state="candidate")])
    prev, done = run(apply(ctx, "reserve_set", {"sid": "aaaaaaaaaaaa", "action": "set"}))
    assert "Plan a reserve" in prev and "no number you see changes" in prev and "614.18" in prev and "2027-04-14" in prev and "Done" in done
    assert run(apply(ctx, "reserve_set", {"sid": "bbbbbbbbbbbb", "action": "set"}))[1].startswith("Done")
    modes = {i.sid: i.reserve_mode for i in run(s.items("alice"))}
    assert modes == {"aaaaaaaaaaaa": "sinking", "bbbbbbbbbbbb": "smoothed", "cccccccccccc": "none", "dddddddddddd": "none"}
    assert "already" in run(apply(ctx, "reserve_set", {"sid": "aaaaaaaaaaaa", "action": "set"}))[1]
    for sid, why in (("cccccccccccc", "quarterly"), ("dddddddddddd", "accept")):                          # a monthly cost has no reserve; a candidate never does
        with pytest.raises(OpError, match=why):
            run(OPS["reserve_set"].prepare(ctx, "alice", OPS["reserve_set"].validate({"sid": sid, "action": "set"})))
    for bad in ({}, {"sid": "aaaaaaaaaaaa"}, {"sid": "aaaaaaaaaaaa", "action": "x"}, {"sid": "nope", "action": "set"}, {"sid": "aaaaaaaaaaaa", "action": "set", "mode": "sinking"}):
        with pytest.raises(OpError):
            OPS["reserve_set"].validate(bad)
    a = OPS["reserve_set"].validate({"sid": "aaaaaaaaaaaa", "action": "clear"})
    p = run(OPS["reserve_set"].prepare(ctx, "alice", a))
    run(apply(ctx, "reserve_set", {"sid": "aaaaaaaaaaaa", "action": "clear"}))
    with pytest.raises(StaleRequest):
        run(OPS["reserve_set"].execute(ctx, "alice", {**a, "rev": p.rev}))
    assert "reserve_set:set" in [x[2] for x in run(ctx.get("settings")).audits]


def test_an_earmark_needs_a_dated_reserve_and_a_savings_account_and_clearing_the_reserve_forgets_it():
    ctx, s, r = make_ctx([item(reserve_mode="sinking")], roles=[("sav", "savings"), ("cur", "spending")])
    prev, done = run(apply(ctx, "earmark_set", {"sid": "aaaaaaaaaaaa", "account": "sav", "amount_cents": 25000}))
    assert "250.00" in prev and "Reserve savings" in prev and "moves no money" in prev and "Done" in done
    assert run(r.earmarks("alice")) == [Earmark("aaaaaaaaaaaa", "sav", 25000)]
    assert "already" in run(apply(ctx, "earmark_set", {"sid": "aaaaaaaaaaaa", "account": "sav", "amount_cents": 25000}))[1]
    for acc, why in (("cur", "savings"), ("zz", "yours")):
        with pytest.raises(OpError, match=why):
            run(OPS["earmark_set"].prepare(ctx, "alice", OPS["earmark_set"].validate({"sid": "aaaaaaaaaaaa", "account": acc, "amount_cents": 1})))
    for bad in ({}, {"sid": "aaaaaaaaaaaa", "account": "sav"}, {"sid": "aaaaaaaaaaaa", "account": "sav", "amount_cents": -1}, {"sid": "aaaaaaaaaaaa", "account": "sav", "amount_cents": True}):
        with pytest.raises(OpError):
            OPS["earmark_set"].validate(bad)
    run(apply(ctx, "reserve_set", {"sid": "aaaaaaaaaaaa", "action": "clear"}))
    assert run(r.earmarks("alice")) == []
    with pytest.raises(OpError, match="dated reserve"):
        run(OPS["earmark_set"].prepare(ctx, "alice", OPS["earmark_set"].validate({"sid": "aaaaaaaaaaaa", "account": "sav", "amount_cents": 100})))
    ctx2, _, r2 = make_ctx([item(reserve_mode="sinking")], roles=[("sav", "savings")])
    run(apply(ctx2, "earmark_set", {"sid": "aaaaaaaaaaaa", "account": "sav", "amount_cents": 25000}))
    assert "Done: the earmark is removed" in run(apply(ctx2, "earmark_set", {"sid": "aaaaaaaaaaaa", "account": "sav", "amount_cents": 0}))[1] and run(r2.earmarks("alice")) == []


def test_accepting_a_detected_cost_fills_the_columns_and_keeps_the_flags_and_the_reserve_stays_off(monkeypatch):
    from finance_agent.plan.cashflow_annual import annual_block
    cases = {c["name"]: c for c in map(json.loads, GOLDEN.read_text().splitlines()) if c["kind"] == "subs_drift"}
    r = cases["real-and-decoys"]["request"]
    rows = [PlanTx(t["id"], date.fromisoformat(t["date"]), t["cents"], t["account"], t["desc"], tipo=t.get("tipo", "")) for t in r["txs"]]
    store = MemorySubsStore()
    for k, v in r["merchants"].items():
        pid = run(store.add_profile("alice", {"name": v.get("name", k), "kind": v.get("kind", "other"), "service_group": v.get("service_group", "")}))
        run(store.add_alias("alice", k, {}, pid))

    async def loader(person, days=400):
        return [cashflow.Tx(t.day, t.cents / 100, t.account, t.desc, "src", cashflow.merchant(t.desc), "", "uscita" if t.cents < 0 else "entrata") for t in rows]
    ctx = Ctx({"subs": store, "settings": MemorySettings()}, tx_loader=loader)
    ctx.today = date.fromisoformat(r["today"])
    monkeypatch.setattr(ops_cashflow, "_today", lambda c: date.fromisoformat(r["today"]))
    run(apply(ctx, "recurring_set", {"sid": S.sid_of("INSURANC", "cur", "out", "annual"), "action": "accept"}))
    run(apply(ctx, "recurring_set", {"sid": S.sid_of("GARAGEDE", "cur", "out", "irregular"), "action": "accept"}))
    ins = next(i for i in run(store.items("alice")) if i.key == "INSURANC")
    assert (ins.amount_low, ins.amount_high, ins.season_month, ins.season_day, ins.drift_bp, ins.reserve_mode, ins.kind_signal) == (51376, 64342, 4, 14, 400, "none", "insurance")
    assert ins.flags["range"] == {"low": 51376, "expected": 58493, "high": 64342} and ins.flags["planned_cents"] == 61418                 # the flags keep the same facts: a rollback loses nothing
    g = next(i for i in run(store.items("alice")) if i.key == "GARAGEDE")
    assert (g.annualised, g.reserve_mode, g.amount_low) == (60250, "none", None)
    assert read([ins, g])["reserves"] == []                                                                                              # accepting never creates a reserve


def test_switching_a_reserve_on_or_earmarking_moves_no_number_of_the_subscriptions_view():
    ctx, s, _ = make_ctx([item(), item("cccccccccccc", "monthly", key="STREAMCO", last_amount=9.0, next_due="2027-01-20", last_seen="2026-12-20", flags={})], roles=[("sav", "savings")])
    rows = [tx("p1", "2026-12-20", -900, "STREAMCO PARIS")]
    before = run(read_subs.subscriptions_view(s, "alice", rows, TODAY))
    run(apply(ctx, "reserve_set", {"sid": "aaaaaaaaaaaa", "action": "set"}))
    run(apply(ctx, "earmark_set", {"sid": "aaaaaaaaaaaa", "account": "sav", "amount_cents": 10000}))
    assert run(read_subs.subscriptions_view(s, "alice", rows, TODAY)) == before


def test_occurrence_ranges_use_the_stored_detector_range():
    it = item(amount_low=51376, amount_high=64342, last_amount=584.93)
    got = CO.derive([it], [], TODAY)
    assert (got[0]["low_cents"], got[0]["expected_cents"], got[0]["high_cents"]) == (51376, 58493, 64342)
    assert CO.next_due(item(), TODAY).isoformat() == "2027-04-14" and CO.next_due(item(cadence="irregular"), TODAY) is None
    assert CO.next_due(item(next_due="2026-04-14"), TODAY).isoformat() == "2027-04-14"                    # a stale anchor rolls to the next cycle


# ── the schema, the settings, the route and the flags ───────────────────────

def code(name):
    return re.sub(r"--[^\n]*", "", (HERE / "finance_agent" / "native" / name).read_text())


def test_the_schema_is_additive_cadence_stays_free_text_and_the_rollback_drops_only_its_own():
    up, down = code("schema_plan_cf4.sql"), code("schema_plan_cf4_rollback.sql")
    for col in ("amount_low", "amount_high", "season_month", "season_day", "drift_bp", "annualised", "reserve_mode", "kind_signal"):
        assert f"ADD COLUMN IF NOT EXISTS {col} " in up and f"DROP COLUMN IF EXISTS {col};" in down
    assert "cadence" not in up.replace("CADENCE", "")                                                    # the free-text cadence is left alone: nothing to migrate
    for f in ("schema.sql", "schema_plan_b4.sql"):
        assert not re.search(r"cadence[^\n]*CHECK|CHECK[^\n]*cadence", code(f), re.I)
    assert "CREATE TABLE IF NOT EXISTS finance.reserve_earmark" in up and "DROP TABLE IF EXISTS finance.reserve_earmark" in down
    assert "schema_plan_cf4.sql" in (HERE / "finance_agent" / "native" / "store.py").read_text()
    assert nstore.plan_schema_files.__doc__ is not None


def test_the_plan_setting_carries_the_runway_and_the_cap_with_their_ranges():
    from finance_agent.plan import settings as ST
    assert ST.PlanSetting().min_runway_periods == 3 and ST.PlanSetting().irregular_cap_bp == 1500
    assert ST.clean({"min_runway_periods": 5, "irregular_cap_bp": 2000}) == {"min_runway_periods": 5, "irregular_cap_bp": 2000}
    for bad in ({"min_runway_periods": 0}, {"min_runway_periods": 25}, {"irregular_cap_bp": 10001}, {"irregular_cap_bp": -1}, {"irregular_cap_bp": True}, {"irregular_cap_bp": "5"}):
        with pytest.raises(ValueError):
            ST.clean(bad)


ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_RESERVES": "1"}


@pytest.fixture
def cf(client, monkeypatch):
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    from finance_agent.view import cashflow_routes
    st.native_store, st.plan_settings, st.plan_subs, st.plan_reserve, st.plan_roles = MemoryStore(), MemorySettings(), MemorySubsStore(), MemoryReserve(), MemoryRoles()
    st.plan_settings_ready = st.plan_subs_ready = st.plan_reserve_ready = st.plan_roles_ready = True
    run(st.plan_subs.put_item("alice", item(reserve_mode="sinking")))
    run(st.plan_subs.put_item("bob", item("bbbbbbbbbbbb", key="MARKERBOB", reserve_mode="sinking")))

    async def facts(request, who):
        return TODAY, [], PAY, await cashflow_routes.runtime.person_setting(request, who.user)
    monkeypatch.setattr(cashflow_routes, "_reserve_facts", facts)
    yield client, st
    for k in ("native_store", "plan_settings", "plan_subs", "plan_reserve", "plan_roles", "plan_settings_ready", "plan_subs_ready", "plan_reserve_ready", "plan_roles_ready"):
        setattr(st, k, None)


def test_the_route_is_hidden_until_the_reserves_part_the_person_and_the_cash_flow_switch_are_on(cf, monkeypatch):
    c, _ = cf
    assert c.get(P + "/cashflow/reserves").status_code == 404
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert c.get(P + "/cashflow/reserves").status_code == 404
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True})
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_RESERVES")
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_ROLES", "1")
    body = {"operation": "reserve_set", "args": {"sid": "aaaaaaaaaaaa", "action": "clear"}}
    assert c.get(P + "/cashflow/reserves").status_code == 404 and c.post(P + "/native/plan/prepare", json=body).status_code == 404
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_RESERVES", "1")
    assert c.get(P + "/cashflow/reserves").status_code == 200
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "cashflow" in p]


def test_the_route_end_to_end_one_person_never_sees_another_and_the_cap_comes_from_the_plan_setting(cf):
    c, st = cf
    for h in ({}, {"X-Brain-User": "bob"}):
        assert c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True, "irregular_cap_bp": 500}, headers=h).status_code == 200
    d = c.get(P + "/cashflow/reserves").json()
    assert d["capability"] == "cashflow" and d["estimate"] is True and [r["sid"] for r in d["reserves"]] == ["aaaaaaaaaaaa"] and "MARKERBO" not in json.dumps(d)
    assert d["reserves"][0]["set_aside_this_payday"] == 55.84
    assert "MARKERBO" not in c.get(P + "/cashflow/reserves").text
    body = {"operation": "reserve_set", "args": {"sid": "aaaaaaaaaaaa", "action": "clear"}}
    p = c.post(P + "/native/plan/prepare", json=body)
    assert p.status_code == 200 and "Stop setting money aside" in p.json()["preview"]
    assert c.post(P + "/native/plan/write", json={"operation": "reserve_set", "args": {**body["args"], "rev": p.json()["rev"]}}).status_code == 200
    assert c.get(P + "/cashflow/reserves").json()["reserves"] == []
    assert c.post(P + "/native/plan/write", json={"operation": "earmark_set", "args": {"sid": "ffffffffffff", "account": "sav", "amount_cents": 5}}).status_code == 422


def test_an_edit_overrides_the_detector_in_the_ranges_the_reserve_and_the_columns(monkeypatch):
    ctx, s, r = make_ctx([item(amount_low=51376, amount_high=64342, last_amount=584.93, flags={"planned_cents": 61418, "edit": {"amount_cents": 20000, "month": 7}}, season_month=4),
                          item("bbbbbbbbbbbb", "irregular", key="GARAGEDE", annualised=60250, flags={"edit": {"amount_cents": 30000}}, reserve_mode="smoothed")])
    got = CO.derive(run(s.items("alice")), [], date(2027, 7, 1))[0]
    assert (got["due"], got["low_cents"], got["expected_cents"], got["high_cents"]) == ("2027-07-14", 17000, 20000, 23000)     # the edited month and +-15% around the EDITED amount
    edited = item(flags={"edit": {"amount_cents": 20000}, "planned_cents": 61418}, amount_low=51376, amount_high=64342, next_due="2027-07-14")
    assert by_state(edited, [tx("p1", "2027-07-14", -25000, "INSURANC PARIS")], date(2027, 7, 20)) == "changed"     # 250.00 is outside 170 to 230 (inside the detector's 513 to 643 it would be «paid»)
    assert by_state(edited, [tx("p1", "2027-07-14", -22000, "INSURANC PARIS")], date(2027, 7, 20)) == "paid"
    assert by_state(edited, [tx("p1", "2027-07-14", -58000, "INSURANC PARIS")], date(2027, 7, 20)) == "review"      # 580.00 is far off the person's 200.00: never a quiet payment
    irr = read([i for i in run(s.items("alice")) if i.sid == "bbbbbbbbbbbb"])
    assert irr["buckets"][0]["annualised"] == 300.0 and irr["buckets"][0]["per_month"] == 25.0               # the edited amount of an irregular cost is the yearly one
    assert "300.00 a year" in run(OPS["reserve_set"].prepare(ctx, "alice", OPS["reserve_set"].validate({"sid": "bbbbbbbbbbbb", "action": "set"}))).preview


def by_state(it, rows, today):
    s = MemorySubsStore()
    run(s.put_item("alice", it))
    got = run(CO.read(s, __import__("finance_agent.plan.store_occ", fromlist=["MemoryOcc"]).MemoryOcc(), "alice", rows, today, auto=True))
    return next(o["state"] for o in got["occurrences"] if o["due"] == "2027-07-14")


def test_recurring_set_edit_writes_the_edited_values_into_the_columns(monkeypatch):
    from finance_agent.plan.cashflow_annual import annual_block  # noqa: F401
    cases = {c["name"]: c for c in map(json.loads, GOLDEN.read_text().splitlines()) if c["kind"] == "subs_drift"}
    r = cases["real-and-decoys"]["request"]
    rows = [PlanTx(t["id"], date.fromisoformat(t["date"]), t["cents"], t["account"], t["desc"], tipo=t.get("tipo", "")) for t in r["txs"]]
    store = MemorySubsStore()
    for k, v in r["merchants"].items():
        pid = run(store.add_profile("alice", {"name": v.get("name", k), "kind": v.get("kind", "other"), "service_group": v.get("service_group", "")}))
        run(store.add_alias("alice", k, {}, pid))

    async def loader(person, days=400):
        return [cashflow.Tx(t.day, t.cents / 100, t.account, t.desc, "src", cashflow.merchant(t.desc), "", "uscita" if t.cents < 0 else "entrata") for t in rows]
    ctx = Ctx({"subs": store, "settings": MemorySettings()}, tx_loader=loader)
    monkeypatch.setattr(ops_cashflow, "_today", lambda c: date.fromisoformat(r["today"]))
    run(apply(ctx, "recurring_set", {"sid": S.sid_of("INSURANC", "cur", "out", "annual"), "action": "edit", "amount_cents": 20000, "month": 7, "day": 3}))
    run(apply(ctx, "recurring_set", {"sid": S.sid_of("GARAGEDE", "cur", "out", "irregular"), "action": "edit", "amount_cents": 30000}))
    run(apply(ctx, "recurring_set", {"sid": S.sid_of("INSURANC", "cur", "out", "annual"), "action": "accept"}))          # a later accept keeps what the person edited
    by = {i.key: i for i in run(store.items("alice"))}
    ins, g = by["INSURANC"], by["GARAGEDE"]
    assert (ins.amount_low, ins.amount_high, ins.season_month, ins.season_day, ins.drift_bp) == (17000, 23000, 7, 3, 400)
    assert (g.annualised, g.amount_low) == (30000, None)


def test_with_only_the_reserves_part_on_internal_transfers_are_left_out_of_the_occurrences_and_the_reserves_base(client, monkeypatch):
    """The pairing hook of `_load_txs` is the ROLES part's: the CF3 and CF4 routes must not depend on it. Everything real but the bank source."""
    import types
    from finance_agent.native.store import MemoryStore
    from finance_agent.plan import loaders
    from finance_agent.plan.store_links import MemoryLinks
    from finance_agent.plan.store_occ import MemoryOcc
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_ROLES", raising=False)
    st = appmod.app.state
    st.native_store, st.plan_settings, st.plan_subs, st.plan_occ, st.plan_reserve, st.plan_roles, st.plan_links = (MemoryStore(), MemorySettings(), MemorySubsStore(), MemoryOcc(),
                                                                                                                MemoryReserve(), MemoryRoles(), MemoryLinks())
    for n in ("settings", "subs", "occ", "reserve", "roles", "links"):
        setattr(st, f"plan_{n}_ready", True)
    run(st.plan_subs.put_item("alice", item("aaaaaaaaaaaa", "monthly", key="", last_amount=42.0, flags={}, first_seen="2026-10-12", last_seen="2026-11-12", next_due="2026-12-12")))
    run(st.plan_subs.put_item("alice", item("bbbbbbbbbbbb", "irregular", key="GARAGEDE", reserve_mode="smoothed", annualised=120000, flags={})))
    raw = []
    for m in (10, 11, 12):
        raw += [cashflow.Tx(date(2026, m, 1), -1000.0, "spend", "SHOPDEMO PARIS", "src", "", "", "uscita"),
                cashflow.Tx(date(2026, m, 20), -500.0, "cur", "VIR TO OWN", "src", "", "", "uscita"), cashflow.Tx(date(2026, m, 20), 500.0, "spend", "VIR FROM OWN", "src", "", "", "entrata")]
    raw += [cashflow.Tx(date(2026, 12, 12), -42.0, "cur", "VIR TO OWN B", "src", "", "", "uscita"), cashflow.Tx(date(2026, 12, 12), 42.0, "spend", "VIR FROM OWN B", "src", "", "", "entrata")]
    accts = {"cur": PlanAccount("cur", "Current"), "spend": PlanAccount("spend", "Everyday")}

    async def accounts_of(request, person):
        return dict(accts)

    class Src:
        async def transactions(self, ids, a, b):
            return []
    monkeypatch.setattr(loaders, "accounts_of", accounts_of)
    monkeypatch.setattr(appmod, "oggi", lambda: TODAY, raising=False)
    monkeypatch.setattr(appmod, "_conti", lambda who: (types.SimpleNamespace(nomi_di=lambda u: []), [types.SimpleNamespace(id="cur"), types.SimpleNamespace(id="spend")]))
    monkeypatch.setattr(appmod, "_source", lambda request: Src())
    monkeypatch.setattr(cashflow, "normalize", lambda rows, conti, rules, names, sec, pair=True: (list(raw), {}))
    assert client.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True, "irregular_cap_bp": 500}).status_code == 200
    occ = {o["due"]: o for o in client.get(P + "/cashflow/occurrences").json()["occurrences"]}
    assert occ["2026-12-12"]["state"] == "late"                                    # without the pairing the own transfer on the standing order's account would have paid it
    d = client.get(P + "/cashflow/reserves").json()
    t = d["totals"]
    assert t["discretionary_monthly"] == 1000.0                                    # the 500.00 top-ups of three months are not spending
    assert (t["irregular_cap"], t["irregular_per_month"], t["over_cap"]) == (50.0, 0.0, True)   # 5% from the plan setting; the 100.00 bucket does not fit and is not reserved
    assert d["buckets"][0]["reserved"] is False and d["buckets"][0]["reason"] == "over_cap"
    for n in ("native_store", "plan_settings", "plan_subs", "plan_occ", "plan_reserve", "plan_roles", "plan_links"):
        setattr(st, n, None)
        setattr(st, f"{n}_ready" if n.startswith("plan_") else n, False if n.startswith("plan_") else None)


def test_the_flag_text_names_the_new_pieces_and_nothing_new_is_read_from_the_environment():
    guide = (Path(__file__).resolve().parents[4] / "docs" / "operate" / "finance-plan.md").read_text()
    assert "reserve_set" in guide and "earmark_set" in guide and "schema_plan_cf4" in guide and flags.cashflow_part("RESERVES", {}) is False


# ── the sinking fund accrues evenly from the previous occurrence and carries forward ───────────────────────────────────

def _monthly_paydays(first, n):
    out, y, m = [], first.year, first.month
    for _ in range(n):
        out.append(date(y, m, 27))
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return out


def test_an_annual_reserve_of_1200_due_in_december_holds_about_700_in_july_and_never_drops():
    due = date(2027, 12, 31)
    paydays = _monthly_paydays(date(2027, 1, 27), 12)
    held = []
    for month in range(1, 13):
        today = date(2027, month, 2)
        start = date(2026, 12, 27) if month == 1 else date(2027, month - 1, 27)
        ahead = [p for p in paydays if p >= today]
        held.append(CRes.sinking_accrued_cents(120000, due, "annual", today, start, ahead)[1])
    assert held[0] == 10000 and held[6] == 70000 and held[11] == 120000      # 100 after the January payday, 700 after July, the whole 1 200 for December
    assert held == sorted(held) and all(b - a == 10000 for a, b in zip(held, held[1:]))        # non-decreasing: 100 a month, no cliff at the due date
    before, end = CRes.sinking_accrued_cents(120000, due, "annual", date(2027, 7, 2), date(2027, 6, 27), [p for p in paydays if p >= date(2027, 7, 2)])
    assert (before, end) == (60000, 70000)                                      # this payday sets 100.00 aside, on top of what the earlier ones held
    assert CRes.sinking_accrued_cents(120000, due, "annual", date(2027, 12, 30), date(2027, 11, 27), []) == (120000, 120000)     # nothing left to spread: all due


def test_the_reserve_read_carries_the_accrual_into_earmarked_so_far_and_the_spendable_term():
    pay = {"period": {"start": "2027-06-27", "end": "2027-07-27"}, "streams": [{"primary": True, "rule": "day_of_month", "anchor": {"day": 27}}]}
    it = item(reserve_mode="sinking", flags={"planned_cents": 120000}, next_due="2027-12-31", first_seen="2025-12-31", last_seen="2026-12-31")
    got = run(CRes.read(*make([it]), "alice", [], date(2027, 7, 2), pay))
    r = got["reserves"][0]
    assert (r["earmarked_so_far"], r["set_aside_this_payday"]) == (700.0, 100.0)
