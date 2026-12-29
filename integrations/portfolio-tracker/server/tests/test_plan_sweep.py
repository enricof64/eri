# SPDX-License-Identifier: MPL-2.0
"""The expected inflow of a side activity (a rental) learned from its past sweeps to the personal pool: the mean of the months that had a sweep, robust to a gap, replaced by
the real sweep as soon as it lands, and a flag that leaves every number untouched while it is off. Invented data only."""
from datetime import date

import pytest

import test_plan_cf6 as t6
from finance_agent.plan import cashflow_spendable_read as CSR, cashflow_sweep as SW, flags

TODAY = t6.TODAY                                  # 2027-01-10
POOLS = {"act": {"pool": "activity"}, "cur": {"pool": "personal"}, "hh": {"pool": "household"}}


def sw(day, cents, out="act", into="cur"):
    return {"out_account": out, "in_account": into, "amount_cents": cents, "out_day": day}


HIST = [sw("2026-09-12", 100000), sw("2026-10-12", 110000), sw("2026-12-12", 90000)]      # November is a gap


def test_the_mean_is_over_the_months_that_had_a_sweep_and_a_gap_does_not_drag_it_down():
    s = SW.learn(HIST, POOLS, TODAY, 6)
    assert s.monthly_cents == 100000 and s.months_seen == 3 and s.day == 12 and s.booked_this_month == 0 and s.last_cents == 90000


def test_two_sweeps_in_one_month_are_one_month():
    s = SW.learn(HIST + [sw("2026-12-20", 10000)], POOLS, TODAY, 6)
    assert s.months_seen == 3 and s.monthly_cents == 103333


def test_a_single_month_is_not_a_pattern():
    assert SW.learn([sw("2026-12-12", 90000)], POOLS, TODAY, 6) is None
    assert SW.learn([], POOLS, TODAY, 6) is None


def test_only_transfers_from_an_activity_account_to_the_personal_pool_count():
    other = [sw("2026-11-03", 50000, out="hh"), sw("2026-12-03", 50000, out="cur", into="act"), sw("2026-12-04", 50000, out="act", into="hh")]
    assert SW.learn(other, POOLS, TODAY, 6) is None


def test_the_window_is_configurable_and_older_sweeps_fall_out():
    old = [sw("2026-03-12", 500000), sw("2026-04-12", 500000)] + HIST
    assert SW.learn(old, POOLS, TODAY, 6).monthly_cents == 100000
    assert SW.learn(old, POOLS, TODAY, 12).monthly_cents == 260000
    assert SW.learn(HIST, POOLS, TODAY, 1) is None and SW.learn(HIST, POOLS, TODAY, 4).months_seen == 3      # a window under two months is two: only December is in it


def test_a_real_sweep_this_month_is_not_projected_again_and_the_next_month_follows_it():
    s = SW.learn(HIST + [sw("2027-01-05", 130000)], POOLS, TODAY, 6)
    assert s.booked_this_month == 130000 and s.monthly_cents == 107500 and s.months_seen == 4
    assert SW.next_due(s, TODAY) == date(2027, 2, 12)


def test_a_sweep_not_landed_yet_is_projected_on_its_usual_day_this_month():
    s = SW.learn(HIST, POOLS, TODAY, 6)
    assert SW.next_due(s, TODAY) == date(2027, 1, 12)


def test_a_late_sweep_is_not_counted_until_it_lands_and_the_note_says_so():
    s = SW.learn([sw("2026-10-03", 100000), sw("2026-11-03", 100000), sw("2026-12-03", 100000)], POOLS, TODAY, 6)
    assert SW.next_due(s, TODAY) == date(2027, 2, 3)
    assert any("has not landed" in n for n in SW.notes_for(s, TODAY))


def test_the_day_is_clamped_in_a_short_month():
    s = SW.learn([sw("2026-11-30", 100000), sw("2026-12-30", 100000), sw("2027-01-30", 1)], POOLS, date(2027, 1, 31), 6)
    assert SW.next_due(s, date(2027, 1, 31)) == date(2027, 2, 28)


def test_the_flag_is_off_by_default_and_the_window_is_clamped():
    assert flags.cashflow_part("SWEEP", {}) is False
    env = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_SWEEP": "1"}
    assert flags.cashflow_part("SWEEP", env) is True
    assert flags.sweep_months({}) == 6 and flags.sweep_months({"FINANCE_PLAN_SWEEP_MONTHS": "99"}) == 24
    assert flags.sweep_months({"FINANCE_PLAN_SWEEP_MONTHS": "x"}) == 6 and flags.sweep_months({"FINANCE_PLAN_SWEEP_MONTHS": "1"}) == 2


# ── the forecast and the month plan ─────────────────────────────────────────

def test_off_the_forecast_is_unchanged_and_on_it_gains_one_estimated_line():
    base = t6.assemble(*t6.stores(), pairs=HIST)
    off = t6.assemble(*t6.stores(), pairs=HIST, sweep_months=0)
    assert base["params"] == off["params"] and base["notes"] == off["notes"]
    on = t6.assemble(*t6.stores(), pairs=HIST, sweep_months=6)
    tr = {t["id"]: t for t in on["params"]["transfers"]}
    assert tr["sweep:activity"]["from"] == "activity" and tr["sweep:activity"]["to"] == "personal" and tr["sweep:activity"]["expected_cents"] == 100000
    assert tr["sweep:activity"]["window"] == ["2027-01-12"] * 2 and tr["sweep:activity"]["repeat"] == {"every_months": 1}
    assert {k: v for k, v in on["params"].items() if k != "transfers"} == {k: v for k, v in base["params"].items() if k != "transfers"}
    assert [x["_label"] for x in on["listed"] if x.get("_source") == "sweep"] == ["rental and side-activity sweep (estimated)"]


def test_without_an_activity_pool_the_sweep_is_an_income_of_the_personal_pool():
    roles = [r for r in t6.ROLES if r[0] != "act"]
    accts = {a: v for a, v in t6.accounts().items() if a != "act"}
    pairs = [sw(p["out_day"], p["amount_cents"]) for p in HIST]
    got = t6.assemble(*t6.stores(), roles=roles, accts=accts, pairs=pairs, sweep_months=6)
    assert not any(t["id"] == "sweep:activity" for t in got["params"]["transfers"])      # no activity pool and no activity account: nothing pairs, nothing is learned
    assert any("no regular sweep" in n for n in got["notes"])


def test_a_real_sweep_this_month_removes_this_months_projection():
    got = t6.assemble(*t6.stores(), pairs=HIST + [sw("2027-01-05", 100000)], sweep_months=6)
    tr = {t["id"]: t for t in got["params"]["transfers"]}
    assert tr["sweep:activity"]["window"] == ["2027-02-12"] * 2


def test_the_month_plan_uses_the_learned_amount_only_when_none_is_configured():
    pools = CSR.pools_of(t6.accounts(), t6.ROLES)
    s = SW.learn(HIST, pools, TODAY, 6)
    assert s.monthly_cents == 100000
    assert CSR._sweep(s.monthly_cents, pools, HIST, date(2027, 1, 1), date(2027, 1, 31), []) == (100000, 0)
    assert CSR._sweep(s.monthly_cents, pools, HIST + [sw("2027-01-05", 70000)], date(2027, 1, 1), date(2027, 1, 31), []) == (100000, 70000)
