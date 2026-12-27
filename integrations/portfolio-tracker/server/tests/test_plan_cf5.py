# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF5 (docs/dev/eri-finance-cashflow.md 3.2, 3.3, 3.4, 3.8, 3.9, 19.4): the spendable amount computed once on the cash side by role, the terms
G and D from the goal contribution and the debt minimum, the approved writes, the budget consuming it and the flags. Invented data only."""
import asyncio
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finance_agent import app as appmod
from finance_agent.identity import Caller
from finance_agent.native import store as nstore
from finance_agent.plan import afford as af, cashflow_spendable as CS, cashflow_spendable_read as CSR, ops_goals, flags  # noqa: F401
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan.registry import OPS
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_goal import DebtTerm, GoalTerm, MemoryGoals
from finance_agent.plan.store_occ import MemoryOcc
from finance_agent.plan.store_reserve import Earmark, MemoryReserve
from finance_agent.plan.store_roles import MemoryRoles, RoleRow, Schedule
from finance_agent.plan.store_subs import Item, MemorySubsStore
from finance_agent.plan.types import PlanAccount, PlanTx

HERE = Path(__file__).resolve().parents[1]
P = "/app/view/v1"
TODAY = date(2027, 1, 10)


def run(c):
    return asyncio.run(c)


def d(s):
    return date.fromisoformat(s)


PERIOD = CS.Period(d("2026-12-26"), d("2027-01-25"), 30, 15, 15)


def x(**k):
    base = dict(today=TODAY, period=PERIOD, liquidity=200000)
    base.update(k)
    return CS.Inputs(**base)


def safe(**k):
    return CS.spendable(x(**k))["until_payday"]["safe_to_spend_cents"]


# ── the arithmetic: 3.2, 3.3, 3.4 ───────────────────────────────────────────

def test_every_term_alone_moves_the_headline_by_exactly_its_amount():
    assert safe() == 200000
    assert safe(bills=[CS.Bill("b:1", "Phone", d("2027-01-15"), 3000)]) == 197000                                   # R
    assert safe(envelopes_cents=7000) == 193000                                                                      # E
    assert safe(pending_cards=2500) == 197500                                                                        # C
    assert safe(manual_paid=[("b:0", 1200)]) == 198800                                                               # P
    assert safe(goals=[CS.GoalIn("g", "Trip", 10000, "per_month")]) == 190000                                        # G
    assert safe(debts=[CS.DebtIn("1", "Loan", 5000, d("2027-01-20"))]) == 195000                                     # D
    assert safe(reserves=[CS.ReserveIn("r", "Car insurance", d("2027-04-14"), 61418, 0, 20473, 20473, 20473)]) == 179527      # S
    assert safe(irregular_cents=4000) == 196000                                                                      # the irregular buckets: one month held per period
    assert CS.spendable(x())["until_payday"]["spend_used_bp"] == 0                                                     # nothing spent yet


def test_a_bill_counts_once_the_stock_moves_to_the_flow_when_it_enters_the_period():
    far = CS.ReserveIn("r", "Car insurance", d("2027-04-14"), 61418, 0, 20473, 20473, 20473)
    got = CS.spendable(x(reserves=[far]))
    assert got["terms"]["S"] == 20473 and got["terms"]["R"] == 0 and got["set_aside_this_payday_cents"] == 20473
    near = CS.ReserveIn("r", "Car insurance", d("2027-01-20"), 61418, 15000, 0, 0, 0)        # due inside the period, 150.00 earmarked: the bill is R minus F, S leaves
    bill = CS.Bill("r:2027-01-20", "Car insurance", d("2027-01-20"), 61418, "expected", "personal", 15000, True)
    got = CS.spendable(x(reserves=[near], bills=[bill]))
    assert (got["terms"]["R"], got["terms"]["S"]) == (46418, 0) and got["until_payday"]["safe_to_spend_cents"] == 200000 - 46418
    late = CS.Bill("r:2026-12-20", "Car insurance", d("2026-12-20"), 61418, "late", "personal", 0, True)                # a late bill is still owed; the reserve never also counts in S
    got = CS.spendable(x(reserves=[far, CS.ReserveIn("r2", "Roof", d("2027-06-01"), 90000, 0, 10000, 10000, 10000)], bills=[CS.Bill("r:2026-12-20", "Car insurance", d("2026-12-20"), 61418, "late", "personal", 0, True)]))
    assert got["terms"]["R"] == 61418 and got["terms"]["S"] == 20473 + 10000 - 20473            # `r` is in R (its bill), only `r2` is in S
    full = CS.Bill("r:x", "Fully funded", d("2027-01-12"), 10000, "expected", "personal", 25000, True)
    assert CS.spendable(x(bills=[full]))["terms"]["R"] == 0                                                          # funded above the bill: never negative


def test_what_is_not_the_personal_poolss_or_already_carried_is_not_in_r():
    rent = CS.Bill("rent:1", "Rent", d("2027-01-12"), 90000, "expected", "household")
    sav = CS.Bill("sav:1", "Standing order", d("2027-01-12"), 10000, "expected", "personal", 0, False, "goal")
    gone = [CS.Bill("p:1", "Paid", d("2027-01-12"), 5000, "paid"), CS.Bill("p:2", "Sugg", d("2027-01-12"), 5000, "suggested"), CS.Bill("p:3", "Skip", d("2027-01-12"), 5000, "skipped"),
            CS.Bill("p:4", "Later", d("2027-02-12"), 5000, "expected"), CS.Bill("p:5", "Inc", d("2027-01-12"), 5000, "expected", direction="in")]
    got = CS.spendable(x(bills=[rent, sav] + gone, goals=[CS.GoalIn("g", "Trip", 10000, "per_month", "sav")]))
    assert (got["terms"]["R"], got["terms"]["G"]) == (0, 10000)                                                      # the standing order counts once, in G
    due_today = CS.Bill("t:1", "Due today", TODAY, 5000)
    assert CS.spendable(x(bills=[due_today]))["terms"]["R"] == 5000                                                   # not booked yet: still owed


def test_goals_debts_and_the_household_follow_the_period_and_their_dates():
    pay = CS.GoalIn("g1", "Weekly", 2500, "per_payday")
    mon = CS.GoalIn("g2", "Monthly", 9000, "per_month")
    short = CS.Period(d("2027-01-04"), d("2027-01-18"), 14, 6, 8)
    got = CS.spendable(x(period=short, goals=[pay, mon]))
    assert got["terms"]["G"] == 2500 + (9000 * 14 + 15) // 30                                                       # a 14-day period carries 14/30 of a monthly amount (half up)
    assert CS.spendable(x(goals=[pay, mon]))["terms"]["G"] == 2500 + 9000
    dated = CS.spendable(x(debts=[CS.DebtIn("a", "In period", 4000, d("2027-01-25")), CS.DebtIn("b", "After", 7000, d("2027-01-26")), CS.DebtIn("c", "Before", 800, d("2027-01-09")),
                                  CS.DebtIn("d", "No date", 600)]))
    assert dated["terms"]["D"] == 4000 + 600                                                                          # the period end is inside; the day after and the day before are not
    house = CS.Household("transfer", 40000, d("2027-01-20"))
    assert CS.spendable(x(household=house))["terms"]["R"] == 40000
    assert CS.spendable(x(household=CS.Household("transfer", 40000, d("2027-01-20"), True)))["terms"]["R"] == 0     # already left this month
    assert CS.spendable(x(household=CS.Household("transfer", 40000, d("2027-02-05"))))["terms"]["R"] == 0           # next month's date is not in this period
    share = CS.spendable(x(household=CS.Household("share", 45000, None, False, 5000)))
    assert share["terms"]["R"] == 45000 and any("assumed 50%" in n for n in share["notes"])


def test_the_headline_can_go_negative_and_is_never_clamped_but_the_allowance_is():
    got = CS.spendable(x(liquidity=10000, goals=[CS.GoalIn("g", "Trip", 25000, "per_month")]))["until_payday"]
    assert got["safe_to_spend_cents"] == -15000 and got["shortfall"] is True and got["daily_allowance_cents"] == 0
    last = CS.spendable(x(period=CS.Period(d("2026-12-26"), TODAY, 15, 15, 1), liquidity=1234))["until_payday"]
    assert last["daily_allowance_cents"] == 1234 and last["allowance_remainder_cents"] == 0                          # on the last day the allowance is the whole amount
    got = CS.spendable(x(liquidity=100001))["until_payday"]
    assert (got["daily_allowance_cents"], got["allowance_remainder_cents"]) == (6666, 11)                            # floor to the cent, the remainder is shown
    assert CS.spendable(x(liquidity=None))["until_payday"] is None and CS.spendable(x(liquidity=None))["terms"]["L"] is None


def test_the_pace_check_and_the_share_of_the_period_and_of_the_money_used():
    got = CS.spendable(x(spent_variable_cents=30000, median_daily_variable_cents=800))["until_payday"]
    assert got["period_used_bp"] == 5000 and got["spend_used_bp"] == 30000 * 10000 // (30000 + 200000)
    assert got["pace"] == {"median_daily_cents": 800, "usual_until_payday_cents": 12000, "left_or_short_cents": 188000}
    assert CS.spendable(x())["until_payday"]["pace"] is None


def test_the_month_view_is_the_income_plan_with_the_same_terms():
    m = CS.MonthIn("2027-01", [("Salary", 240000)], [("Phone", 3000), ("Gym", 4000)], 1, 12000)
    got = CS.spendable(x(month=m, household=CS.Household("share", 45000, None, False, 5000), goals=[CS.GoalIn("g", "Trip", 10000, "per_month"), CS.GoalIn("w", "Wk", 2000, "per_payday")],
                         debts=[CS.DebtIn("1", "Loan", 5000)], reserves=[CS.ReserveIn("r", "Ins", d("2027-04-14"), 61418, 0, 20473, 20473, 20473)], irregular_cents=1000))["month"]
    assert got["lines"] == {"income_expected": 240000, "activity_sweep": 0, "fixed_recurring": 7000, "household_contribution": 45000, "reserve_set_aside": 21473, "goals": 12000, "debt_minimums": 5000}
    assert got["spendable_month_cents"] == 240000 - 7000 - 45000 - 21473 - 12000 - 5000 and got["month"] == "2027-01"
    two = CS.spendable(x(month=CS.MonthIn("2027-01", [("Salary", 100000)], [], 2), goals=[CS.GoalIn("w", "Wk", 2000, "per_payday")]))["month"]
    assert two["lines"]["goals"] == 4000                                                                              # a per-payday goal is paid at every payday of the month
    assert CS.spendable(x())["month"] is None


def test_parity_with_the_affordability_when_the_two_look_at_the_same_window():
    """3.2: afford(X=0, include_variable=false, buffer=0, G=D=S=0) == safe_to_spend; the window of afford is the next income, so an income item at the period end pins it."""
    rows = [af.DueItem(d("2027-01-15"), 3000, "active", "out", "Phone"), af.DueItem(d("2027-01-22"), 1800, "active", "out", "Gym"), af.DueItem(d("2027-01-25"), 240000, "active", "in", "Salary")]
    env = [af.AfEnvelope("e1", "Rent", "fixed", True, 5000, 0), af.AfEnvelope("e2", "Food", "flexible", False, 9000, 300)]
    a = af.afford(af.AffordInputs(today=TODAY, amount=0, liquidity=200000, buffer=0, due=rows, envelopes=env, pending_cards=700, include_variable=False))
    bills = [CS.Bill("p", "Phone", d("2027-01-15"), 3000), CS.Bill("g", "Gym", d("2027-01-22"), 1800)]
    mine = CS.spendable(x(bills=bills, envelopes_cents=5000, pending_cards=700))["until_payday"]["safe_to_spend_cents"]
    assert a["horizon"] == "2027-01-25" and a["safe_to_spend"] == mine == 200000 - 4800 - 5000 - 700


def test_the_function_is_deterministic():
    k = dict(bills=[CS.Bill("b", "Phone", d("2027-01-15"), 3000)], goals=[CS.GoalIn("g", "Trip", 10000)], month=CS.MonthIn("2027-01", [("S", 1)], [], 1))
    assert CS.spendable(x(**k)) == CS.spendable(x(**k))


# ── the variable spend (9.1) ────────────────────────────────────────────────

def test_the_variable_spend_leaves_out_fixed_payments_other_pools_and_the_unseen_months():
    rows = []
    for m in (10, 11, 12):
        rows += [(date(2026, m, 3), -3000, "SHOP", "cur"), (date(2026, m, 9), -9000, "PHONECO", "cur"), (date(2026, m, 12), -50000, "RENTLAND", "hh")]
    rows += [(d("2027-01-04"), -2500, "SHOP", "cur"), (d("2026-12-30"), -1500, "SHOP", "cur")]
    med, since = CS.daily_variable(rows, [("PHONECO", "cur")], {"cur"}, TODAY, d("2026-12-26"))
    assert since == 4000 and med == 123                                                                               # one shop a month: the median DAY is zero but the usual day is not (7500 over the 61 days of Nov-Dec)
    busy = [(date(2026, m, k), -1000, "SHOP", "cur") for m in (10, 11, 12) for k in range(1, 28)]
    assert CS.daily_variable(busy, [], {"cur"}, TODAY, d("2026-12-26"))[0] == 880                   # 81 000 over the 92 days, the zero days included
    assert CS.daily_variable([(d("2027-01-04"), -2500, "SHOP", "cur")], [], {"cur"}, TODAY, d("2026-12-26")) == (None, 2500)         # no full month covered: no median


def test_lumpy_spending_gives_a_usual_day_from_the_mean_not_a_zero_median():
    lumpy = [(date(2026, m, k), -9000, "SHOP", "cur") for m in (10, 11, 12) for k in range(1, 11)] + [(d("2026-09-15"), -100, "SHOP", "cur")]
    usual, _ = CS.daily_variable(lumpy, [], {"cur"}, TODAY, d("2026-12-26"))
    assert usual == round(270000 / 92) == 2935                                                  # 10 days of 90.00 in every month: the median day is 0, the mean is not
    pace = CS.spendable(x(median_daily_variable_cents=usual))["until_payday"]["pace"]
    assert pace["usual_until_payday_cents"] == 2935 * 15 and pace["left_or_short_cents"] == 200000 - 2935 * 15
    assert CS._usual_daily([0] * 29 + [90000]) == 3000                                           # a single monthly lump of 900.00: 30.00 a day
    assert CS._usual_daily([1000] * 89 + [500000]) == 1000                                       # one exceptional purchase is capped, it does not set the pace
    assert CS._usual_daily([]) == 0 and CS._usual_daily([0] * 30) == 0


# ── the assembler: roles, pools, the household, the income of the month ─────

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
    for m, mm in ((10, "2026-10"), (11, "2026-11"), (12, "2026-12"), (1, "2027-01")):
        rows.append(tx(f"r{m}", f"{mm}-01", -90000, "RENTLAND PARIS", "hh"))
    rows += [tx("ph1", "2026-11-15", -3000, "PHONECO PARIS"), tx("ph2", "2026-12-15", -3000, "PHONECO PARIS"), tx("v1", "2026-12-30", -5000, "SHOPDEMO"), tx("v2", "2027-01-05", -2000, "SHOPDEMO")]
    return rows


def stores(goal=True, debt=True, reserve=True):
    s, o, r, g = MemorySubsStore(), MemoryOcc(), MemoryReserve(), MemoryGoals()
    for it in (item("cccccccccccc", "PHONECO", "cur", "monthly", "2027-01-15", "2026-12-15", 30.0),
               item("eeeeeeeeeeee", "RENTLAND", "hh", "monthly", "2027-02-01", "2027-01-01", 900.0),
               item("aaaaaaaaaaaa", "INSURANC", "cur", "annual", "2027-04-14", "2026-04-14", 584.93, user_label="Car insurance", flags={"planned_cents": 61418},
                    reserve_mode="sinking" if reserve else "none")):
        run(s.put_item("alice", it))
    if goal:
        g.known["alice"] = {"g1": GoalTerm("g1", "Trip", 10000, "per_month")}
    if debt:
        run(g.put_debt("alice", DebtTerm("", "Car loan", 5000, "loan", 400, 20)))
    return s, o, r, g


def assemble(s, o, r, g, roles=ROLES, pairs=(), schedules=None, **k):
    sch = [Schedule("s1", "cur", "day_of_month", {"day": 25}, 0, None, True)] if schedules is None else schedules
    got = run(CSR.assemble(person="alice", today=TODAY, pay=PAY, txs=history(), accounts=accounts(), balances=BAL, last_booked=LAST, roles=roles, schedules=sch, items_store=s,
                           occ_store=o, reserve_store=r, goal_store=g, pairs=list(pairs), **k))
    return got, CS.spendable(got["inputs"])


def test_the_personal_pool_is_the_cash_of_the_income_and_spending_accounts_only():
    got, out = assemble(*stores())
    assert out["terms"]["L"] == 200000                                                                                # the household, savings and rental accounts are not in L
    got, out = assemble(*stores(), roles=[])
    assert out["terms"]["L"] == sum(v for a, v in BAL.items() if accounts()[a].role == "spendable")                  # without roles the stored liquidity role decides, as before
    both = [("cur", "income", None), ("hh", "spending", None), ("hh", "shared_household", None), ("sav", "savings", None), ("act", "side_activity", None)]     # two roles on the household account: the most cautious class wins
    assert assemble(*stores(), roles=both)[1]["terms"]["L"] == 200000


def test_the_full_picture_with_every_term_and_the_pools_left_out():
    got, out = assemble(*stores())
    t = out["terms"]
    assert (t["R"], t["S"], t["G"], t["D"], t["E"], t["C"], t["P"]) == (3000 + 45000, 50251, 10000, 5000, 0, 0, 0)         # the phone, and the assumed share of the household account
    assert out["until_payday"]["safe_to_spend_cents"] == 200000 - 48000 - 50251 - 10000 - 5000 == 86749
    assert (out["until_payday"]["daily_allowance_cents"], out["until_payday"]["allowance_remainder_cents"]) == (5783, 4)
    assert [b["label"] for b in out["lines"]["R"]["bills"]] == ["Phoneco"]
    assert out["set_aside_this_payday_cents"] == 5584 and out["until_payday"]["spend_used_bp"] == 7000 * 10000 // (7000 + 86749)
    m = out["month"]
    assert m["lines"]["income_expected"] == 240000 and m["lines"]["fixed_recurring"] == 3000                           # the rent is the household pool's, the insurance has a reserve
    assert m["lines"]["household_contribution"] == 45000 and m["lines"]["reserve_set_aside"] == 20473
    assert m["spendable_month_cents"] == 240000 - 3000 - 45000 - 20473 - 10000 - 5000 == 156527
    assert out["lines"]["R"]["household_basis"] == "share"


def test_a_bill_paid_from_the_household_pool_is_said_and_not_counted():
    s, o, r, g = stores()
    run(s.put_item("alice", item("ffffffffffff", "WATERCO", "hh", "monthly", "2027-01-20", "2026-12-20", 60.0)))
    got, out = assemble(s, o, r, g)
    assert out["terms"]["R"] == 3000 + 45000 and any("bill(s) paid from another pool" in n for n in out["notes"])           # the rent is the household account's own cost
    assert all(b["label"] != "Waterco" for b in out["lines"]["R"]["bills"])


def test_the_household_counts_the_persons_own_contribution_or_the_assumed_share_never_both():
    pairs = [{"out_account": "cur", "in_account": "hh", "amount_cents": 40000, "out_day": f"{m}-20"} for m in ("2026-10", "2026-11", "2026-12")]
    got, out = assemble(*stores(), pairs=pairs)
    assert out["lines"]["R"]["household_basis"] == "transfer" and out["lines"]["R"]["household"] == 40000 and out["terms"]["R"] == 3000 + 40000
    assert out["month"]["lines"]["household_contribution"] == 40000                                                   # the contribution replaces the share, it does not add to it
    booked = pairs + [{"out_account": "cur", "in_account": "hh", "amount_cents": 40000, "out_day": "2027-01-05"}]
    assert assemble(*stores(), pairs=booked)[1]["lines"]["R"]["household"] == 0                                       # this month's one already left
    same_pool = [{"out_account": "cur", "in_account": "cur", "amount_cents": 40000, "out_day": "2026-12-20"}]
    assert assemble(*stores(), pairs=same_pool)[1]["lines"]["R"]["household_basis"] == "share"                       # a top-up inside the pool is neutral: no contribution
    to_sav = [{"out_account": "cur", "in_account": "sav", "amount_cents": 40000, "out_day": "2026-12-20"}]
    assert assemble(*stores(), pairs=to_sav)[1]["terms"]["R"] == 3000 + 45000                                  # a transfer to savings is a pool flow: not spending, not in R, and not a household contribution
    none = assemble(*stores(), roles=[("cur", "income", None)])[1]
    assert none["lines"]["R"]["household_basis"] == "none"                                                            # no household account at all


def test_a_standing_order_that_is_a_recurring_item_counts_once_in_g_or_d():
    s, o, r, g = stores()
    run(s.put_item("alice", item("bbbbbbbbbbbb", "SAVEORDER", "cur", "monthly", "2027-01-12", "2026-12-12", 100.0)))
    g.known["alice"]["g1"] = GoalTerm("g1", "Trip", 10000, "per_month", "bbbbbbbbbbbb")
    got, out = assemble(s, o, r, g)
    assert out["terms"]["G"] == 10000 and out["terms"]["R"] == 3000 + 45000                                           # the 100.00 order is the goal's: not also a bill
    assert out["month"]["lines"]["fixed_recurring"] == 3000
    s2, o2, r2, g2 = stores()
    run(s2.put_item("alice", item("dddddddddddd", "LOANPAY", "cur", "monthly", "2027-01-20", "2026-12-20", 50.0)))
    run(g2.put_debt("alice", DebtTerm("", "Second loan", 5000, "loan", 400, None, None, "", "dddddddddddd")))
    got, out = assemble(s2, o2, r2, g2)
    assert (out["terms"]["D"], out["terms"]["R"]) == (5000 + 5000, 3000 + 45000)                                       # the manual 50.00 minimum and the linked one are two debts
    run(g2.put_debt("alice", DebtTerm("2", "Second loan", 5000, "loan", 400, None, None, "", "ffffffffffff")))
    assert assemble(s2, o2, r2, g2)[1]["terms"]["D"] == 5000                                                          # linked to an item with nothing due in the period: only the manual one


def test_a_manual_paid_bill_is_in_p_until_the_booked_movement_arrives_and_a_late_one_is_still_owed():
    s, o, r, g = stores()
    from finance_agent.plan.store_occ import Decision
    run(o.put("alice", Decision("cccccccccccc", d("2027-01-15"), "manual_paid", "", 3000, d("2027-01-09"), "person", d("2027-01-09"))))
    got, out = assemble(s, o, r, g)
    assert out["terms"]["P"] == 3000 and out["terms"]["R"] == 45000 and out["until_payday"]["safe_to_spend_cents"] == 200000 - 3000 - 45000 - 50251 - 10000 - 5000


def test_an_earmark_funds_the_reserve_and_lowers_s_the_savings_account_stays_out_of_l():
    s, o, r, g = stores()
    run(r.set_earmark("alice", Earmark("aaaaaaaaaaaa", "sav", 30000)))
    got, out = assemble(s, o, r, g)
    assert out["terms"]["L"] == 200000 and out["terms"]["S"] == 20251          # the sinking fund holds 502.51 by the next payday (9 of 11 pay periods of the annual cycle); 300.00 is funded
    assert out["lines"]["S"]["reserves"][0]["cents"] == out["terms"]["S"]


def test_the_envelopes_term_and_the_cards_come_from_the_budget_and_stale_data_is_said():
    from finance_agent.plan.envelopes import EnvMonth
    rows = [EnvMonth("e1", "Rent", "fixed", "2027-01", 90000, 0, 0, 7000, None, None, 0, "none", (), True, 7000), EnvMonth("e2", "Food", "flexible", "2027-01", 40000, 0, 0, 9000, None, None, 0, "none", (), False, 9000),
            EnvMonth("_u", "uncategorised", "system", "2027-01", 0, 0, 0, 3000, None, None, 0, "none", (), False, 3000)]
    got, out = assemble(*stores(), env_rows=rows, pending_cards=700)
    assert out["terms"]["E"] == 7000 and out["terms"]["C"] == 700
    stale = run(CSR.assemble(person="alice", today=TODAY, pay=PAY, txs=history(), accounts=accounts(), balances=BAL, last_booked={**LAST, "cur": d("2027-01-01")}, roles=ROLES, schedules=[],
                             items_store=stores()[0], occ_store=MemoryOcc(), reserve_store=MemoryReserve(), goal_store=MemoryGoals(), pairs=[], stale_days=3))
    out = CS.spendable(stale["inputs"])
    assert out["stale"] == ["Current"] and any("no income schedule" in m for m in out["missing"]) and out["month"]["lines"]["income_expected"] == 0


def test_a_candidate_income_is_not_counted_and_an_irregular_one_is_said():
    got, out = assemble(*stores(), schedules=[Schedule("s1", "cur", "irregular", {}, 0, None, True)])
    assert out["month"]["lines"]["income_expected"] == 0 and any("irregular" in n for n in got["notes"])
    every = assemble(*stores(), schedules=[Schedule("s1", "cur", "every_n_weeks", {"days": 14}, 0, None, True)])[1]
    assert every["month"]["paydays"] >= 2


# ── the approved writes ─────────────────────────────────────────────────────

def make_ctx():
    s, o, r, g = stores(goal=False, debt=False)
    g.known["alice"] = {"g1": GoalTerm("g1", "Trip")}
    ctx = Ctx({"goalsrc": g, "subs": s, "settings": MemorySettings()})
    return ctx, g


async def apply(ctx, name, args):
    op = OPS[name]
    a = op.validate(args)
    p = await op.prepare(ctx, "alice", a)
    return p.preview, await op.execute(ctx, "alice", {**a, "rev": p.rev})


def test_goal_contribution_set_previews_writes_is_idempotent_and_stale_safe():
    ctx, g = make_ctx()
    prev, done = run(apply(ctx, "goal_contribution_set", {"goal": "g1", "amount_cents": 15000, "kind": "per_payday"}))
    assert "150.00" in prev and "«Trip»" in prev and "each payday" in prev and "moves no money" in prev and done.startswith("Done")
    assert run(g.goals("alice")) == [GoalTerm("g1", "Trip", 15000, "per_payday")]
    assert "already" in run(apply(ctx, "goal_contribution_set", {"goal": "g1", "amount_cents": 15000, "kind": "per_payday"}))[1]
    a = OPS["goal_contribution_set"].validate({"goal": "g1", "amount_cents": 0})
    p = run(OPS["goal_contribution_set"].prepare(ctx, "alice", a))
    assert "Nothing is moved" in p.preview
    run(OPS["goal_contribution_set"].execute(ctx, "alice", {**a, "rev": p.rev}))
    assert run(g.goals("alice")) == []
    with pytest.raises(StaleRequest):
        run(OPS["goal_contribution_set"].execute(ctx, "alice", {**OPS["goal_contribution_set"].validate({"goal": "g1", "amount_cents": 5}), "rev": p.rev}))
    for bad in ({}, {"goal": "g1"}, {"goal": "g1", "amount_cents": -1}, {"goal": "g1", "amount_cents": True}, {"goal": "g1", "amount_cents": 1, "kind": "weekly"},
                {"goal": "g1", "amount_cents": 1, "recurring_sid": "nope"}, {"goal": "g1", "amount_cents": 1, "x": 1}, {"goal": "a b", "amount_cents": 1}):
        with pytest.raises(OpError):
            OPS["goal_contribution_set"].validate(bad)
    with pytest.raises(OpError, match="yours"):
        run(OPS["goal_contribution_set"].prepare(ctx, "alice", OPS["goal_contribution_set"].validate({"goal": "zz", "amount_cents": 1})))
    with pytest.raises(OpError, match="yours"):
        run(OPS["goal_contribution_set"].prepare(ctx, "bob", OPS["goal_contribution_set"].validate({"goal": "g1", "amount_cents": 1})))
    assert "goal_contribution_set" in [x[2] for x in run(ctx.get("settings")).audits]


def test_debt_terms_set_adds_changes_and_closes_only_the_persons_own_entries():
    ctx, g = make_ctx()
    prev, done = run(apply(ctx, "debt_terms_set", {"label": "Car loan", "kind": "loan", "apr_bp": 450, "min_payment_cents": 12000, "due_day": 5}))
    assert "120.00" in prev and "day 5" in prev and "pays nothing" in prev and done.startswith("Done")
    [row] = run(g.debts("alice"))
    assert (row.label, row.min_payment_cents, row.due_day, row.id) == ("Car loan", 12000, 5, "1")
    assert "already" in run(apply(ctx, "debt_terms_set", {"id": "1", "label": "Car loan", "kind": "loan", "apr_bp": 450, "min_payment_cents": 12000, "due_day": 5}))[1]
    run(apply(ctx, "debt_terms_set", {"id": "1", "label": "Car loan", "kind": "loan", "apr_bp": 450, "min_payment_cents": 11000, "due_day": 5}))
    assert run(g.debts("alice"))[0].min_payment_cents == 11000 and len(run(g.debts("alice"))) == 1
    with pytest.raises(OpError, match="entered"):
        run(OPS["debt_terms_set"].prepare(ctx, "bob", OPS["debt_terms_set"].validate({"action": "close", "id": "1"})))
    run(apply(ctx, "debt_terms_set", {"action": "close", "id": "1"}))
    assert run(g.debts("alice")) == []
    for bad in ({}, {"label": "x"}, {"label": "", "min_payment_cents": 1}, {"label": "x", "min_payment_cents": -1}, {"label": "x", "min_payment_cents": 1, "due_day": 32}, {"label": "x", "min_payment_cents": 1, "kind": "bogus"},
                {"action": "close"}, {"action": "drop", "id": "1"}, {"label": "x", "min_payment_cents": 1, "apr_bp": True}, {"label": "x", "min_payment_cents": 1, "id": "a;b"}):
        with pytest.raises(OpError):
            OPS["debt_terms_set"].validate(bad)


def test_a_liability_record_is_a_debt_unless_the_person_entered_it_too():
    ctx, g = make_ctx()
    g.liabilities["alice"] = [DebtTerm("liability:mort", "", 85000, "loan", 300, None, 9000000, "mort", "", "month", d("2027-01-22"), "liability")]
    assert [x.id for x in run(g.debts("alice"))] == ["liability:mort"]
    run(g.put_debt("alice", DebtTerm("", "Mortgage", 85000, "mortgage", 300, 22, None, "mort")))
    assert [x.source for x in run(g.debts("alice"))] == ["manual"]                                                    # one debt, counted once
    with pytest.raises(OpError, match="number"):
        OPS["debt_terms_set"].validate({"action": "close", "id": "liability:mort"})                                  # a loan record is read, never edited here


# ── the schema ──────────────────────────────────────────────────────────────

def code(name):
    return re.sub(r"--[^\n]*", "", (HERE / "finance_agent" / "native" / name).read_text())


def test_the_schema_is_additive_and_the_rollback_drops_only_its_own():
    up, down = code("schema_plan_cf5.sql"), code("schema_plan_cf5_rollback.sql")
    for col in ("contribution_cents", "contribution_kind", "linked_envelope_id", "recurring_sid"):
        assert f"ADD COLUMN IF NOT EXISTS {col} " in up and f"DROP COLUMN IF EXISTS {col};" in down
    assert "CREATE TABLE IF NOT EXISTS finance.debt_terms" in up and "DROP TABLE IF EXISTS finance.debt_terms" in down
    assert "finance.goal_account" not in down and "DROP TABLE IF EXISTS finance.goal;" not in down                    # the goal itself is never dropped
    assert "schema_plan_cf5.sql" in (HERE / "finance_agent" / "native" / "store.py").read_text()
    assert "finance.liability_terms" not in up                                                                          # §922's table is read, never created or altered here


# ── the route, the budget and the flags ─────────────────────────────────────

ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_PLAN": "1",
       "FINANCE_PLAN_CASHFLOW_ROLES": "1", "FINANCE_PLAN_ENVELOPES": "1"}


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
    run(st.plan_roles.replace_roles("alice", "cur", [RoleRow("cur", "income"), RoleRow("cur", "spending")]))
    run(st.plan_roles.replace_roles("alice", "hh", [RoleRow("hh", "shared_household")]))
    run(st.plan_roles.replace_roles("alice", "sav", [RoleRow("sav", "savings")]))
    run(st.plan_roles.replace_roles("alice", "act", [RoleRow("act", "side_activity")]))
    run(st.plan_roles.set_schedule("alice", Schedule("s1", "cur", "day_of_month", {"day": 25}, 0, None, True)))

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
    yield client, st
    for k in ("native_store", "plan_settings", "plan_subs", "plan_occ", "plan_reserve", "plan_goalsrc", "plan_roles", "plan_links", "plan_env"):
        setattr(st, k, None)
        setattr(st, k + "_ready", None)


def test_the_route_is_hidden_until_the_plan_part_the_person_and_the_switch_are_on(cf, monkeypatch):
    c, _ = cf
    assert c.get(P + "/cashflow/spendable").status_code == 404
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert c.get(P + "/cashflow/spendable").status_code == 404
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True})
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_PLAN")
    body = {"operation": "goal_contribution_set", "args": {"goal": "g1", "amount_cents": 1}}
    assert c.get(P + "/cashflow/spendable").status_code == 404 and c.post(P + "/native/plan/prepare", json=body).status_code == 404
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_PLAN", "1")
    r = c.get(P + "/cashflow/spendable")
    assert r.status_code == 200, r.text
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "cashflow" in p]


def test_the_route_end_to_end_and_the_budget_consumes_the_same_pool(cf, monkeypatch):
    c, st = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    got = c.get(P + "/cashflow/spendable").json()
    assert got["capability"] == "cashflow" and got["unit"] == "cents" and got["estimate"] is True
    assert got["terms"]["L"] == 200000 and got["until_payday"]["safe_to_spend_cents"] == 86749 and got["month"]["spendable_month_cents"] == 156527
    assert c.get(P + "/cashflow/spendable", headers={"X-Brain-User": "bob"}).status_code == 404                           # bob never switched it on
    body = {"operation": "goal_contribution_set", "args": {"goal": "g1", "amount_cents": 20000, "kind": "per_month"}}
    p = c.post(P + "/native/plan/prepare", json=body)
    assert p.status_code == 200 and "moves no money" in p.json()["preview"]
    assert c.post(P + "/native/plan/write", json={"operation": body["operation"], "args": {**body["args"], "rev": p.json()["rev"]}}).status_code == 200
    assert c.get(P + "/cashflow/spendable").json()["terms"]["G"] == 20000
    assert c.post(P + "/native/plan/prepare", json={"operation": "debt_terms_set", "args": {"label": "Loan", "min_payment_cents": 100}}).status_code == 200
    assert c.post(P + "/native/plan/write", json={"operation": "goal_contribution_set", "args": {"goal": "nope", "amount_cents": 5}}).status_code == 422




def test_the_budget_status_is_byte_identical_with_the_flags_off_and_gains_one_block_with_them_on(cf, monkeypatch):
    c, _ = cf
    c.put(P + "/native/plan/setting", json={"enabled": True})
    off_person = c.get(P + "/envelopes?month=2027-01")
    assert off_person.status_code == 200 and "spendable" not in off_person.json()
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True})
    on = c.get(P + "/envelopes?month=2027-01").json()
    block = on.pop("spendable")
    assert on == off_person.json()                                                                                    # the rest of the answer is untouched
    assert block == {"spendable_month_cents": 156527, "allocated_flexible_cents": 0, "remainder_cents": 156527, "source": "cashflow/spendable", "estimate": True}
    assert c.get(P + "/cashflow/spendable").json()["month"]["spendable_month_cents"] == block["spendable_month_cents"]      # the budget reads the pool, it does not recompute it
    assert "spendable" not in c.get(P + "/envelopes?month=2026-12").json()                                            # only the current month has a pool
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_PLAN")
    assert c.get(P + "/envelopes?month=2027-01").content == off_person.content                                       # the part off: the very same bytes
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_PLAN", "1")
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW")
    assert c.get(P + "/envelopes?month=2027-01").content == off_person.content
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW", "1")
    from finance_agent.view import cashflow_routes

    async def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(cashflow_routes, "spendable_for", boom)
    assert c.get(P + "/envelopes?month=2027-01").content == off_person.content                                        # a failing cash-flow layer never breaks the envelope screen
