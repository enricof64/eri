# SPDX-License-Identifier: MPL-2.0
"""SPEC 1010.1: ONE quota for a loan instalment on every screen. The recurring rows already cut a loan at the person's quota; the cash forecast and the
spendable month used to read the full instalment, so the same payment showed 900.00 in one place and 450.00 in another. Invented data only.

Rule when both exist: the explicit per-loan quota (asset owner share x the loan's allocation) overrides the joint-account split (50% by default)."""
import asyncio
from datetime import date
from fractions import Fraction

import test_plan_cf5 as T5
import test_plan_cf6 as T6
from finance_agent.books.attribution import Resolver
from finance_agent.books.ctx import Joint
from finance_agent.plan import cashflow_forecast_read as FR, cashflow_spendable_read as CSR, recurring_share as RS
from finance_agent.plan.store_goal import DebtTerm
from finance_agent.plan.store_roles import Schedule

TODAY = date(2027, 1, 10)
RENT = RS.LoanShare("ln_rent", 900.0, 0.0, 67.97)       # the explicit quota of the loan whose instalment is the 900.00 "RENTLAND" payment
HALF = {"resolver": Resolver("alice", {"hh": Joint(("alice", "bob"))}, []), "loans": []}      # the joint account hh: equal split by default


def run(c):
    return asyncio.run(c)


def forecast(shares=None, debt=None):
    s, o, r, g = T6.stores(debt=False)
    if debt is not None:
        run(g.put_debt("alice", debt))
    return T6.assemble(s, o, r, g, shares=shares)


def rent_cents(built):
    return next(i["expected_cents"] for i in built["params"]["items"] if i["id"].startswith("eeeeeeeeeeee:"))


def test_the_forecast_reads_the_same_quota_as_the_recurring_rows():
    assert rent_cents(forecast()) == 90000                                            # no shares loaded: the whole payment, as before
    assert rent_cents(forecast(HALF)) == 45000                                        # joint account, no explicit quota: the default 50%
    both = {**HALF, "loans": [RENT]}
    assert rent_cents(forecast(both)) == RS._cut(90000, Fraction("67.97")) == 61173    # an explicit loan quota overrides the 50%
    # the same decision the recurring row takes for that payment
    row = {"amount": 900.0, "yearly": 10800.0, "cadence": "monthly", "direction": "out", "account_id": "hh"}
    assert RS.decide(row, TODAY, both["resolver"], both["loans"]) == (Fraction("67.97"), "loan_asset")
    assert RS.decide(row, TODAY, HALF["resolver"], ()) == (Fraction(50), "joint_default")


def test_low_and_high_follow_the_expected_amount_and_other_payments_are_untouched():
    b = forecast({**HALF, "loans": [RENT]})
    rent = next(i for i in b["params"]["items"] if i["id"].startswith("eeeeeeeeeeee:"))
    assert rent["low_cents"] <= rent["expected_cents"] <= rent["high_cents"]
    phone = next(i for i in b["params"]["items"] if i["id"].startswith("cccccccccccc:"))          # an own account: 100%
    assert phone["expected_cents"] == 3000


def test_a_loan_debt_of_the_cash_plan_is_at_the_quota_but_a_manual_debt_is_whole():
    loan = DebtTerm("liability:ln_rent", "Flat loan", 90000, "loan", 300, 5, liability_id="ln_rent", source="liability", insurance=((date(2026, 1, 1), 2000),))
    assert [(d.min_payment_cents, d.insurance) for d in RS.scale_debts([loan], [RENT])] == [(61173, ((date(2026, 1, 1), 1359),))]
    manual = DebtTerm("7", "Car loan", 5000, "loan", 400, 20)
    assert RS.scale_debts([manual, loan], [RENT])[0] is manual and RS.scale_debts([loan], []) == [loan]       # no quota known: whole, never guessed


def test_the_spendable_month_cuts_the_same_payment_the_same_way():
    def month(shares=None):
        s, o, r, g = T5.stores(debt=False)
        got = run(CSR.assemble(person="alice", today=TODAY, pay=T5.PAY, txs=T5.history(), accounts=T5.accounts(), balances=T5.BAL, last_booked=T5.LAST, roles=[("cur", "income", None), ("cur", "spending", None), ("hh", "spending", None)],
                               schedules=[Schedule("s1", "cur", "day_of_month", {"day": 25}, 1, 9500, True)], items_store=s, occ_store=o, reserve_store=r, goal_store=g,
                               pairs=[], shares=shares))
        return {b.id.split(":")[0]: b.amount_cents for b in got["inputs"].bills}
    # the rent account is a spending account here, so the payment is a bill of the personal pool
    whole, half, loan = month(), month(HALF), month({**HALF, "loans": [RENT]})
    assert whole["eeeeeeeeeeee"] == 90000 and half["eeeeeeeeeeee"] == 45000 and loan["eeeeeeeeeeee"] == 61173
    assert whole["cccccccccccc"] == half["cccccccccccc"] == 3000
