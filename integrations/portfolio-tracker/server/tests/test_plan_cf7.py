# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF7 (docs/dev/eri-finance-cashflow.md 6.5, 9.4, 9.5, 10.7, 19): the year view held to the engine's golden cases (`cf_coverage`), the door to the engine
and its degradation, the assembly of the request from the person's own facts, the alert rules (thresholds 180/90/30/3, repeat, back on track, quiet hours with the merged digest, the
daily cap, snooze, off by default, nothing stored unless delivered), the snooze op and the hidden routes. Invented data only; the seeded percentiles are the engine's
(`cargo test -p eri-finance-engine --test cashflow`)."""
import asyncio
import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from finance_agent.plan import cashflow_alerts as AL, cashflow_coverage as CV, cashflow_engine as CEN, cashflow_year as CY, flags  # noqa: F401
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan.registry import OPS
from finance_agent.plan.settings import MemorySettings, PlanSetting, clean
from finance_agent.plan.store_alert import AlertRow, MemoryAlerts
from finance_agent.plan.store_reserve import Earmark
from finance_agent.plan.store_roles import Schedule
import test_plan_cf6 as t6
from test_plan_cf6 import LAST, PAY, ROLES, TODAY, accounts, history, item, run, stores  # the same invented person

GOLDEN = Path(__file__).resolve().parents[4] / "shared" / "finance-match-golden" / "cases.jsonl"
CASES = [c for c in map(json.loads, GOLDEN.read_text().splitlines()) if c["kind"] == "cf_coverage"]
P = "/app/view/v1"
UTC = timezone.utc
cf = t6.cf                                                                                                           # the route fixture of CF6, as it is


def d(s):
    return date.fromisoformat(s)


def at(day, hhmm="12:00"):
    return datetime.fromisoformat(f"{day}T{hhmm}:00").replace(tzinfo=UTC)


# ── the reference against the golden cases ──────────────────────────────────

@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_deterministic_answer_is_what_the_golden_file_says(case):
    p = case["request"]["params"]
    if case["expect"].get("error"):
        with pytest.raises(ValueError):
            CV.coverage(p)
        return
    assert CV.coverage(p) == case["expect"]


def test_a_hand_checked_short_expense_and_its_levers():
    got = CV.coverage({"today": "2027-01-10", "months": 2, "paths": 0, "start_balance_cents": 10000, "buffer_cents": 1000, "paydays": ["2027-01-20", "2027-02-05"],
                       "incomes": [{"id": "pay", "window": ["2027-01-20"] * 2, "expected_cents": 5000}, {"id": "bonus", "window": ["2027-02-05"] * 2, "expected_cents": 30000}],
                       "fixed": [{"id": "phone", "window": ["2027-01-15"] * 2, "expected_cents": 2000}],
                       "big": [{"id": "roof", "window": ["2027-01-25", "2027-01-28"], "low_cents": 18000, "expected_cents": 20000, "high_cents": 22000}]})
    b = got["big"][0]
    assert b["cash_before_p50_cents"] == 10000 + 5000 - 2000 - 1000 and b["margin_p50_cents"] == 12000 - 22000 and b["status"] == "short"
    assert b["levers"] == {"need_cents": 4400 + 10000, "extra_per_payday_cents": 14400, "max_variable_per_day_cents": None, "shift_days": 12}      # 20% of 22000 plus the gap; ONE payday (the 20th) before the 25th
    assert got["estimate"] is True and got["assumptions"]["paths"] == 0


def test_the_trend_is_the_median_plus_the_slope_damped_beyond_three_months():
    var = {"base": 100000, "ca": 20000, "linear": True}
    assert [CV._projected(var, n) for n in (1, 2, 3, 4, 5)] == [110000, 120000, 130000, 135000, 140000]       # slope 10000 a month from the last full month; half of it after the third month
    assert CV._projected({**var, "linear": False}, 4) == 100000 and CV._projected({"base": 1000, "ca": -29000, "linear": True}, 1) == 0
    line = CV._var_line(d("2027-01-10"), 21, lambda j: 31000)                                                  # a month's amount is spread to the cent, from tomorrow
    assert sum(line) == 21000 and line[0] == 0 and max(line) - min(line[1:]) <= 1


def test_monthly_history_is_the_full_months_without_fixed_costs_transfers_and_other_pools():
    rows = [(d("2026-11-03"), -1000, "SHOP", "cur"), (d("2026-12-03"), -2000, "SHOP", "cur"), (d("2026-12-04"), -9000, "PHONECO", "cur"), (d("2026-12-05"), -777, "SHOP", "hh"),
            (d("2026-10-01"), -500, "SHOP", "cur"), (d("2027-01-04"), -100, "SHOP", "cur")]
    assert CY.monthly_history(rows, [("PHONECO", "cur")], {"cur"}, TODAY) == [500, 1000, 2000]               # October to December; January is not a full month
    assert CY.monthly_history(rows[:2], [], {"cur"}, TODAY) == []                                          # fewer than three full months: none
    assert CY.monthly_history([], [], {"cur"}, TODAY) == []


# ── the door ────────────────────────────────────────────────────────────────

BASE = {"today": "2027-01-10", "months": 3, "paths": 200, "seed": 1, "start_balance_cents": 5000,
        "big": [{"id": "x", "window": ["2027-02-10"] * 2, "low_cents": 1, "expected_cents": 1, "high_cents": 1}]}


def test_the_engine_answers_with_percentiles_else_the_reference_says_so():
    seen = []

    def ok(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"schema": "eri.finance.engine/1", "ok": True, "op": "cf_coverage", "result": {"assumptions": {"paths": 200}, "pools": [], "big": [], "skipped": [], "as_of": "2027-01-10"}})
    env = {"FINANCE_ENGINE_URL": "http://127.0.0.1:8802"}
    got = run(CEN.coverage(BASE, env=env, transport=httpx.MockTransport(ok)))
    assert (got["engine"], got["bands"], seen[0]["op"], seen[0]["params"]["paths"]) == ("rust", True, "cf_coverage", 200)
    old = httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": False, "error": {"code": "unknown_op", "message": "operations: forecast"}}))
    line = run(CEN.coverage(BASE, env=env, transport=old))
    assert (line["engine"], line["bands"], line["assumptions"]["paths"]) == ("python", False, 0)             # an older engine: the single line, labelled
    assert run(CEN.coverage(BASE, env={}))["engine"] == "python" and run(CEN.coverage(BASE, env={"FINANCE_ENGINE_URL": "http://engine.example.com"}))["engine"] == "python"
    assert run(CEN.coverage({**BASE, "paths": 0}, env=env, transport=httpx.MockTransport(ok)))["engine"] == "python" and len(seen) == 1
    for bad in ({**BASE, "months": 0}, {**BASE, "months": 19}, {**BASE, "oops": 1}):
        with pytest.raises(ValueError):
            run(CEN.coverage(bad, env=env, transport=httpx.MockTransport(ok)))
    assert len(seen) == 1


# ── the assembly ────────────────────────────────────────────────────────────

def build(s, o, r, g, ref=200000, months=12, roles=ROLES, **k):
    sch = [Schedule("s1", "cur", "day_of_month", {"day": 25}, 1, 9500, True)]
    return run(CY.assemble(person="alice", today=TODAY, months=months, pay=PAY, txs=history(), accounts=accounts(), balances=t6.BAL, last_booked=LAST, roles=roles, schedules=sch,
                           items_store=s, occ_store=o, reserve_store=r, goal_store=g, pairs=[], buffer_cents=60000, monthly_ref_cents=ref, **k))


def test_a_reserve_is_a_big_expense_with_its_earmark_and_the_other_bills_repeat():
    s, o, r, g = stores()
    run(r.set_earmark("alice", Earmark("aaaaaaaaaaaa", "sav", 30000)))
    b = build(s, o, r, g)
    p = b["params"]
    assert [x["id"] for x in p["big"]] == ["aaaaaaaaaaaa"] and p["earmarks"] == [{"reserve": "aaaaaaaaaaaa", "funded_cents": 30000}] and b["meta"]["aaaaaaaaaaaa"]["reserve"] is True
    ins = p["big"][0]
    assert ins["window"] == ["2027-04-04", "2027-04-24"] and ins["expected_cents"] == 61418 and ins["high_cents"] >= 61418 and ins["pool"] == "personal"
    fixed = {f["id"]: f for f in p["fixed"]}
    assert fixed["item:cccccccccccc"]["repeat"] == {"every_months": 1} and fixed["item:eeeeeeeeeeee"]["pool"] == "household" and fixed["debt:debt:1"]["expected_cents"] == 5000
    assert len(p["incomes"]) == 12 and p["pools"][0]["buffer_cents"] == 60000 and len(p["paydays"]) == 18 and p["months"] == 12
    assert p["variable"] == {"monthly_history_cents": [6000, 6000, 6000], "trend": "linear_damped", "pool": "personal"}
    CV._compile(p)                                                                                                    # what is built is what the engine accepts


def test_a_semiannual_reserve_comes_twice_in_a_year_and_only_the_first_is_funded():
    s, o, r, g = stores()
    run(s.put_item("alice", item("ffffffffffff", "TAXOFFICE", "cur", "semiannual", "2027-03-01", "2026-09-01", 300.0, user_label="Property tax", reserve_mode="sinking")))
    run(r.set_earmark("alice", Earmark("ffffffffffff", "sav", 10000)))
    p = build(s, o, r, g)["params"]
    tax = [x for x in p["big"] if x["id"].startswith("ffffffffffff")]
    assert [x["id"] for x in tax] == ["ffffffffffff", "ffffffffffff@2"] and tax[0]["window"][0] < tax[1]["window"][0]
    assert p["earmarks"] == [{"reserve": "ffffffffffff", "funded_cents": 10000}]


def test_a_big_recurring_item_without_a_reserve_needs_the_ratio_and_an_irregular_bucket_is_its_monthly_set_aside():
    s, o, r, g = stores()
    run(s.put_item("alice", item("ffffffffffff", "TAXOFFICE", "cur", "annual", "2027-09-01", "2026-09-01", 900.0, user_label="Property tax")))
    assert "ffffffffffff" not in {x["id"] for x in build(s, o, r, g, ref=None)["params"]["big"]}                       # no monthly spendable known: only reserves are big
    assert "ffffffffffff" in {x["id"] for x in build(s, o, r, g, ref=100000)["params"]["big"]}                         # 900.00 is above half of 1,000.00
    assert "ffffffffffff" not in {x["id"] for x in build(s, o, r, g, ref=4000000)["params"]["big"]}
    run(s.put_item("alice", item("999999999999", "SERVICES", "cur", "irregular", "", "2026-12-01", 100.0, user_label="Services", reserve_mode="smoothed", annualised=240000)))
    b = build(s, o, r, g)
    bucket = next(f for f in b["params"]["fixed"] if f["id"] == "bucket:999999999999")
    assert bucket["expected_cents"] == 20000 and bucket["repeat"] == {"every_months": 1} and b["buckets"][0]["yearly_cents"] == 240000


def test_the_year_view_says_why_how_much_short_and_the_levers_and_never_recommends():
    s, o, r, g = stores()
    b = build(s, o, r, g)
    p = dict(b["params"])
    p["incomes"] = []
    p["pools"] = [{**q, "start_balance_cents": 1000 if q["id"] == "personal" else q["start_balance_cents"]} for q in p["pools"]]
    b["params"] = p
    y = CY.present(run(CEN.coverage(p, env={})), b, TODAY)
    row = y["big"][0]
    assert row["status"] == "short" and row["margin_p50_cents"] < 0 and row["explanation"]["options"] and row["monthly_set_aside_needed_cents"] > 0
    assert {o_["kind"] for o_ in row["explanation"]["options"]} <= {"set_aside_more", "hold_variable_spending", "move_the_date"}
    assert "recommend" not in json.dumps(row["explanation"]).lower() and row["explanation"]["short_by"]["p50_cents"] == -row["margin_p50_cents"]
    assert y["month_strip"] == [{"month": "2027-04", "big_total_cents": 61418, "count": 1}] and y["estimate"] is True and y["bands"] is False


# ── the alert rules ─────────────────────────────────────────────────────────

def it(ref="trend:a", status="short", days=100, kind="trend", **k):
    return {"ref": ref, "kind": kind, "label": "Car insurance", "date": "2027-04-14", "days": days, "status": status, "margin_p50_cents": -5000, "cash_p50_cents": 55000,
            "high_cents": 60000, "behind_cents": 9000, **k}


ON = AL.Knobs(trend=True, reserve=True)


def test_the_thresholds_are_180_90_30_and_3_days():
    k = AL.Knobs()
    assert [AL.level("short", n, k) for n in (200, 180, 91, 90, 31, 30, 4, 3, 0, -1)] == [0, 1, 1, 2, 2, 3, 3, 4, 4, 0]
    assert [AL.level("watch", n, k) for n in (200, 180, 91, 90, 31, 30, 3)] == [0, 0, 0, 2, 2, 3, 3] and AL.level("covered", 5, k) == 0


def test_nothing_is_sent_until_the_person_turns_it_on_but_the_cards_are_always_there():
    out = AL.decide([it()], [], AL.Knobs(), at("2027-01-10"), TODAY)
    assert out["send"] is None and out["due"] == [] and len(out["cards"]) == 1 and out["cards"][0]["level"] == 1 and "estimate" in out["cards"][0]["text"]


def test_a_notice_repeats_only_when_it_worsens_a_threshold_is_crossed_or_14_days_pass():
    now = at("2027-01-10")
    first = AL.decide([it(days=170)], [], ON, now, TODAY)
    assert first["due"] == ["trend:a"] and first["send"]["title"] == "Cash flow: heads up"
    row = first["updates"][0]
    assert (row.last_status, row.last_threshold, row.last_sent_at) == ("short", 1, now)
    again = lambda item_, when: AL.decide([item_], [row], ON, when, TODAY)["due"]   # noqa: E731
    assert again(it(days=169), at("2027-01-11")) == [] and again(it(days=160), at("2027-01-23")) == []              # the same status, the same threshold, under 14 days
    assert again(it(days=156), at("2027-01-24")) == ["trend:a"]                                                       # 14 days with the item still not covered
    assert again(it(days=85), at("2027-01-12")) == ["trend:a"]                                                        # the 90-day threshold is crossed
    assert again(it(status="short", days=170), at("2027-01-11")) == [] and again(it(status="watch", days=170), at("2027-01-11")) == []
    worse = AL.decide([it(status="short", days=88)], [replace(row, last_status="watch", last_threshold=2)], ON, at("2027-01-11"), TODAY)
    assert worse["due"] == ["trend:a"]                                                                                # watch -> short at the same threshold
    assert AL.decide([it(status="short", days=2)], [replace(row, last_threshold=3)], ON, at("2027-01-11"), TODAY)["due"] == ["trend:a"]      # the last-3-days notice


def test_a_recovered_item_sends_one_back_on_track_and_only_if_a_notice_was_sent():
    row = AlertRow("trend:a", "short", at("2027-01-10"), -5000, 2)
    out = AL.decide([it(status="covered", days=80)], [row], ON, at("2027-01-12"), TODAY)
    assert out["back"] == ["trend:a"] and out["send"]["title"] == "Cash flow: back on track" and out["updates"][0].last_status == "covered" and out["updates"][0].last_threshold is None
    assert AL.decide([it(status="covered", days=80)], out["updates"], ON, at("2027-01-13"), TODAY)["send"] is None             # once
    assert AL.decide([it(status="covered", days=80)], [], ON, at("2027-01-12"), TODAY)["send"] is None                       # nothing was sent before
    assert AL.decide([it(status="short", days=80)], out["updates"], ON, at("2027-01-14"), TODAY)["due"] == ["trend:a"]        # a new problem is a first notice again


def test_quiet_hours_hold_everything_even_the_three_day_notice_and_the_digest_goes_out_merged_after():
    k = replace(ON, tz="Europe/Paris")
    last = it(ref="trend:z", status="short", days=3)
    items = [it(days=20, status="watch"), last, it(ref="reserve:r", kind="reserve", status="watch", days=40)]
    night = datetime(2027, 1, 10, 21, 30, tzinfo=timezone(timedelta(hours=1)))                          # 21:30 in Paris
    held = AL.decide(items, [], k, night, TODAY)
    assert held["send"] is None and held["deferred"]["reason"] == "quiet_hours" and held["deferred"]["until"] == "2027-01-11T07:00:00+00:00" and len(held["cards"]) == 3     # still shown on screen
    morning = datetime(2027, 1, 11, 8, 0, tzinfo=timezone(timedelta(hours=1)))
    out = AL.decide(items, [], k, morning, TODAY)
    assert out["send"] is not None and len(out["updates"]) == 3 and out["send"]["body"] == "3 planned expenses may need attention. Details are in your year view."   # ONE digest, counts only
    assert not AL.in_quiet(at("2027-01-10", "12:00"), AL.Knobs()) and AL.in_quiet(at("2027-01-10", "03:00"), AL.Knobs()) and AL.in_quiet(at("2027-01-10", "21:00"), AL.Knobs())
    assert not AL.in_quiet(at("2027-01-10", "08:00"), AL.Knobs()) and not AL.in_quiet(at("2027-01-10", "03:00"), AL.Knobs(quiet_from="08:00", quiet_to="08:00"))
    assert AL.in_quiet(at("2027-01-10", "12:30"), AL.Knobs(quiet_from="12:00", quiet_to="13:00"))


def test_a_daily_cap_of_two_snoozes_and_the_reserve_switch():
    now = at("2027-01-10", "12:00")
    sent = [AlertRow("trend:x", "short", at("2027-01-10", "09:00")), AlertRow("trend:y", "short", at("2027-01-10", "10:00"))]
    capped = AL.decide([it()], sent, ON, now, TODAY)
    assert capped["send"] is None and capped["deferred"]["reason"] == "daily_cap" and AL.decide([it()], sent[:1], ON, now, TODAY)["send"] is not None
    same_digest = [AlertRow("trend:x", "short", at("2027-01-10", "09:00")), AlertRow("trend:y", "short", at("2027-01-10", "09:00"))]
    assert AL.decide([it()], same_digest, ON, now, TODAY)["send"] is not None                                         # two items of ONE digest are one notification
    assert AL.decide([it()], [AlertRow("trend:a", snoozed_until=d("2027-01-10"))], ON, now, TODAY)["send"] is None
    assert AL.decide([it()], [AlertRow("trend:a", snoozed_until=d("2027-01-09"))], ON, now, TODAY)["send"] is not None
    r = it(ref="reserve:r", kind="reserve", status="watch", days=40)
    assert AL.decide([r], [], replace(ON, reserve=False), now, TODAY)["send"] is None and AL.decide([r], [], ON, now, TODAY)["send"] is not None
    assert AL.decide([it(ref="reserve:r", kind="reserve", status="watch", days=61)], [], ON, now, TODAY)["send"] is None      # beyond the lead time
    assert "you are" not in AL.card(r, 1)["text"] and "still to be set aside" in AL.card(r, 1)["text"]


def test_delivery_keeps_the_rows_only_when_it_was_delivered_and_never_repeats():
    store, sent = MemoryAlerts(), []

    async def good(person, title, body):
        sent.append((person, title, body))
        return True

    async def down(person, title, body):
        return False
    now = at("2027-01-10")
    res = run(AL.deliver(store, "alice", [it(days=100)], ON, now, TODAY, down))
    assert res["delivered"] is False and run(store.states("alice")) == []                                             # undelivered: tried again at the next pass
    res = run(AL.deliver(store, "alice", [it(days=100)], ON, now, TODAY, good))
    assert res["delivered"] is True and res["items"] == 1 and len(sent) == 1 and sent[0][0] == "alice" and "Car insurance" not in sent[0][2]
    again = run(AL.deliver(store, "alice", [it(days=99)], ON, at("2027-01-11"), TODAY, good))
    assert again["delivered"] is False and len(sent) == 1                                                             # the same facts, nothing twice
    assert run(AL.deliver(store, "alice", [it(days=100)], AL.Knobs(), now, TODAY, good))["enabled"] is False


# ── settings ────────────────────────────────────────────────────────────────

def test_the_alert_settings_default_off_and_are_validated():
    s = PlanSetting()
    assert (s.notify_trend, s.notify_reserve, s.quiet_from, s.quiet_to, s.alert_short_days, s.alert_watch_days, s.alert_final_days, s.alert_last_days, s.alert_daily_cap) == (False, False, "21:00", "08:00", 180, 90, 30, 3, 2)
    assert clean({"tz": "Europe/Paris", "alert_daily_cap": 1, "notify_reserve": True, "alert_short_days": 200}) == {"tz": "Europe/Paris", "alert_daily_cap": 1, "notify_reserve": True, "alert_short_days": 200}
    assert clean({"tz": ""}) == {"tz": None}
    for bad in ({"tz": "Nowhere/Land"}, {"alert_daily_cap": 0}, {"alert_daily_cap": 11}, {"alert_short_days": True}, {"notify_reserve": "yes"}, {"alert_repeat_days": 91}, {"big_expense_ratio_bp": 5}):
        with pytest.raises(ValueError):
            clean(bad)
    assert AL.knobs_of(replace(s, notify_trend=True, tz="Europe/Paris")).tz == "Europe/Paris"


# ── the snooze op ───────────────────────────────────────────────────────────

def ctx(store=None):
    c = Ctx(stores={"alert": store or MemoryAlerts(), "settings": MemorySettings()}, actor="person")
    c.today = lambda: TODAY
    return c


def test_the_snooze_is_an_approved_op_with_a_preview_that_says_nothing_else_changes():
    op, c = OPS["alert_snooze"], ctx()
    for bad in ({"item": "nope", "until": "2027-02-01"}, {"item": "trend:a", "until": "soon"}, {"item": "trend:a", "until": "2027-02-01", "x": 1}):
        with pytest.raises(OpError):
            op.validate(bad)
    a = op.validate({"item": "trend:a", "until": "2027-02-01"})
    prep = run(op.prepare(c, "alice", a))
    assert "No number changes" in prep.preview and "2027-02-01" in prep.preview
    assert run(op.execute(c, "alice", {**a, "rev": prep.rev})).startswith("Done")
    assert run(op.execute(c, "alice", a)) == "It was already like that."
    with pytest.raises(StaleRequest):
        run(op.execute(c, "alice", {**a, "rev": prep.rev}))                                                           # the silence moved since the preview
    assert run(c.get("alert")).rows["alice"]["trend:a"].snoozed_until == d("2027-02-01")
    off = op.validate({"item": "trend:a", "until": None})
    assert run(op.execute(c, "alice", off)).startswith("Done") and run(c.get("alert")).rows["alice"]["trend:a"].snoozed_until is None
    with pytest.raises(OpError):
        run(op.prepare(c, "alice", op.validate({"item": "trend:a", "until": "2030-01-01"})))
    assert run(c.get("settings")).audits[-1][2] == "alert_unsnooze"


# ── the routes ──────────────────────────────────────────────────────────────

ENV = {"FINANCE_PLAN_CASHFLOW_YEAR": "1", "FINANCE_PLAN_CASHFLOW_ALERTS": "1", "FINANCE_PLAN_CASHFLOW_RESERVES": "1"}


@pytest.fixture
def c7(cf, monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    from finance_agent import app as appmod
    st = appmod.app.state
    st.plan_alert, st.plan_alert_ready = MemoryAlerts(), True
    st.cf_now = lambda: at("2027-01-10", "12:00")
    st.cf_notifier = None
    c, _ = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    yield c, st
    st.plan_alert = st.plan_alert_ready = st.cf_now = st.cf_notifier = None


def test_the_routes_are_hidden_until_their_part_the_person_and_the_switch_are_on(cf, monkeypatch):
    c, _ = cf
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    assert c.get(P + "/cashflow/year").status_code == 404 and c.get(P + "/cashflow/alerts").status_code == 404                  # the person's plan is not on yet
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    assert c.get(P + "/cashflow/year").status_code == 200
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_YEAR")
    assert c.get(P + "/cashflow/year").status_code == 404 and c.get(P + "/cashflow/alerts").status_code == 404 and c.post(P + "/cashflow/alerts/run").status_code == 404
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_YEAR", "1")
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_ALERTS")
    assert c.get(P + "/cashflow/year").status_code == 200 and c.get(P + "/cashflow/alerts").status_code == 404
    assert c.get(P + "/cashflow/year?months=19").status_code == 422 and c.get(P + "/cashflow/year?months=0").status_code == 422
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "cashflow" in p]


def test_the_year_route_end_to_end(c7):
    c, st = c7
    got = c.get(P + "/cashflow/year").json()
    assert got["capability"] == "cashflow" and got["unit"] == "cents" and got["estimate"] is True and (got["engine"], got["bands"]) == ("python", False) and got["months"] == 12
    assert [b["label"] for b in got["big"]] == ["Car insurance"] and got["big"][0]["status"] in ("covered", "watch", "short") and got["big"][0]["window"] == ["2027-04-04", "2027-04-24"]
    assert got["pools"][0]["months"][0]["month"] == "2027-01" and len(got["pools"][0]["months"]) == 12 and "recommend" in got["basis"] and not any(k.startswith("_") for k in got)
    assert len(c.get(P + "/cashflow/year?months=3").json()["pools"][0]["months"]) == 3
    assert c.get(P + "/cashflow/year", headers={"X-Brain-User": "bob"}).status_code == 404


def short(monkeypatch, st):
    """The insurance is planned at 30,000.00 and the current account holds 10.00: short, and 84 days away."""
    monkeypatch.setitem(t6.BAL, "cur", 1000)
    cur = next(i for i in run(st.plan_subs.items("alice")) if i.sid == "aaaaaaaaaaaa")
    run(st.plan_subs.put_item("alice", replace(cur, flags={"planned_cents": 3000000})))


def test_the_alerts_route_shows_cards_always_and_what_would_be_sent(c7, monkeypatch):
    c, st = c7
    short(monkeypatch, st)
    got = c.get(P + "/cashflow/alerts").json()
    assert got["setting"]["notify_trend"] is False and got["setting"]["quiet_from"] == "21:00" and got["quiet_now"] is False
    assert [x["status"] for x in got["cards"]] == ["short"] and got["cards"][0]["ref"] == "trend:aaaaaaaaaaaa" and got["due"] == [] and got["state"] == []              # off: shown, not due
    c.put(P + "/native/plan/setting", json={"notify_trend": True})
    assert c.get(P + "/cashflow/alerts").json()["due"] == ["trend:aaaaaaaaaaaa"]


def test_the_run_sends_one_digest_through_notify_only_when_turned_on_and_never_twice(c7, monkeypatch):
    c, st = c7
    short(monkeypatch, st)
    sent = []

    async def notifier(person, title, body):
        sent.append((person, title, body))
        return True
    st.cf_notifier = notifier
    assert c.post(P + "/cashflow/alerts/run").json() == {"capability": "cashflow", "enabled": False, "delivered": False, "items": 0, "back_on_track": 0, "deferred": None, "cards": 0}
    assert sent == []                                                                                                     # off by default
    c.put(P + "/native/plan/setting", json={"notify_trend": True, "tz": "Europe/Paris"})
    st.cf_now = lambda: at("2027-01-10", "22:30")                                                                         # 23:30 in Paris
    held = c.post(P + "/cashflow/alerts/run").json()
    assert held["delivered"] is False and held["deferred"]["reason"] == "quiet_hours" and sent == [] and run(st.plan_alert.states("alice")) == []
    st.cf_now = lambda: at("2027-01-11", "09:00")
    done = c.post(P + "/cashflow/alerts/run").json()
    assert done["delivered"] is True and done["items"] == 1 and len(sent) == 1 and sent[0][0] == "alice" and "Car insurance" not in sent[0][2] and "year view" in sent[0][2]
    assert "Current" not in sent[0][2] and "cur" not in sent[0][2].split()                                                  # the item and the numbers, never the account
    assert c.post(P + "/cashflow/alerts/run").json()["delivered"] is False and len(sent) == 1
    state = c.get(P + "/cashflow/alerts").json()["state"]
    assert state[0]["item"] == "trend:aaaaaaaaaaaa" and state[0]["last_status"] == "short" and state[0]["threshold"] == 2


def test_an_undelivered_digest_is_retried_and_the_snooze_op_silences_it(c7, monkeypatch):
    c, st = c7
    short(monkeypatch, st)
    c.put(P + "/native/plan/setting", json={"notify_trend": True})
    calls = []

    async def down(person, title, body):
        calls.append(1)
        return False
    st.cf_notifier = down
    assert c.post(P + "/cashflow/alerts/run").json()["delivered"] is False and run(st.plan_alert.states("alice")) == []
    sargs = {"item": "trend:aaaaaaaaaaaa", "until": "2027-02-01"}
    rev = c.post(P + "/native/plan/prepare", json={"operation": "alert_snooze", "args": sargs}).json()["rev"]                  # a write needs the revision of its prepare
    r = c.post(P + "/native/plan/write", json={"operation": "alert_snooze", "args": {**sargs, "rev": rev}, "via": "screen"})
    assert r.status_code == 200, r.text
    assert c.post(P + "/cashflow/alerts/run").json()["items"] == 0 and len(calls) == 1                                   # silenced: not even tried


def test_another_person_never_sees_the_marker_of_this_one(c7, monkeypatch):
    c, st = c7
    c.put(P + "/native/plan/setting", json={"notify_trend": True})
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True}, headers={"X-Brain-User": "bob"})
    bob = c.get(P + "/cashflow/year", headers={"X-Brain-User": "bob"})
    assert "Car insurance" not in bob.text and "aaaaaaaaaaaa" not in bob.text


def test_the_pushed_digest_never_carries_an_amount_or_a_label():
    import re
    items = [it(days=20, status="watch"), it(ref="trend:b", status="short", days=10)]
    send = AL.decide(items, [], ON, at("2027-01-11", "10:00"), TODAY)["send"]
    assert send is not None and not re.search(r"\d[\d,.]*\d{2}|\d{3}", send["body"] + send["title"])
    assert all(i["label"] not in send["body"] for i in items) and send["body"].startswith("2 planned expenses")
    assert AL.notice_body(1, 0) == "1 planned expense may need attention. Details are in your year view."
    assert AL.notice_body(0, 2) == "2 are back on track. Details are in your year view."
    assert AL.card(items[0], 2)["text"].count("estimate")          # the on-screen card keeps its figures
