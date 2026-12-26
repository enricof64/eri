# SPDX-License-Identifier: MPL-2.0
"""The household share of the spendable amount and the forecast (docs/dev/eri-finance-cashflow.md 3.9) follows the attribution of the household account (books slice C)
where it is on, and falls back to the assumed 50% where it is not. Invented data only."""
import asyncio
from datetime import date

import finance_agent.books.attribution as A
from finance_agent.books.ctx import Joint
from finance_agent.books.store_c import Agreement
from finance_agent.plan import cashflow_spendable as CS, cashflow_spendable_read as CSR
from finance_agent.plan.types import PlanTx

TODAY = date(2027, 1, 15)
POOLS = {"hh": {"pool": "household"}, "me": {"pool": "personal"}}


def bills():
    out = []
    for y, m in ((2026, 12), (2026, 11), (2026, 10)):
        out.append(PlanTx(f"r{m}", date(y, m, 5), -100000, "hh", category="Rent"))
        out.append(PlanTx(f"f{m}", date(y, m, 9), -20000, "hh", category="Food"))
    return out


def resolver(*agreements):
    return A.Resolver("alice", {"hh": Joint(("alice", "bob"))}, list(agreements))


def attr_of(r):
    def f(t):
        j = r.joint.get(t.account)
        return None if j is None or j.n < 2 else (r.mine(t.account, t.category, t.day, t.cents), r.shares(t.account, t.category, t.day)[1])
    return f


def house(attr=None):
    return CSR.household([], POOLS, bills(), TODAY, None, attr)


def test_without_an_attribution_it_is_the_assumed_half():
    h = house()
    assert (h.basis, h.monthly_cents, h.assumed_bp, h.attributed) == ("share", 60000, 5000, False)


def test_an_agreed_split_replaces_the_assumed_half():
    ag = Agreement(1, "hh", "", {"alice": 6000, "bob": 4000}, "alice", "accepted", ("alice", "bob"), date(2026, 1, 1))
    h = house(attr_of(resolver(ag)))
    assert (h.monthly_cents, h.assumed_bp, h.attributed) == (72000, 6000, True)


def test_a_category_agreement_beats_the_account_one_and_the_rest_stays_equal():
    rent = Agreement(1, "hh", "Rent", {"alice": 3000, "bob": 7000}, "bob", "accepted", ("alice", "bob"), date(2026, 1, 1))
    h = house(attr_of(resolver(rent)))
    assert h.monthly_cents == 30000 + 10000 and h.attributed and h.assumed_bp == 3333


def test_the_default_split_of_a_joint_account_is_still_called_assumed():
    h = house(attr_of(resolver()))
    assert (h.monthly_cents, h.assumed_bp, h.attributed) == (60000, 5000, False)


def test_a_three_holder_account_without_an_agreement_is_a_third():
    r = A.Resolver("alice", {"hh": Joint(("alice", "bob", "carol"))})
    h = house(attr_of(r))
    assert h.monthly_cents == 40008 and h.assumed_bp == 3334 and not h.attributed   # the odd basis point goes to the first holder


def test_a_movement_on_a_non_joint_account_keeps_the_assumed_half():
    r = A.Resolver("alice", {"other": Joint(("alice", "bob"))})
    assert house(attr_of(r)).monthly_cents == 60000


def test_the_notes_say_where_the_share_comes_from():
    def notes(h):
        return CS.spendable(CS.Inputs(today=TODAY, period=CS.Period(date(2027, 1, 4), date(2027, 1, 31), 28, 12, 17), liquidity=100000, household=h))["notes"]
    ag = Agreement(1, "hh", "", {"alice": 6000, "bob": 4000}, "alice", "accepted", ("alice", "bob"), date(2026, 1, 1))
    assert any("from your attribution" in n and "60%" in n for n in notes(house(attr_of(resolver(ag)))))
    assert any("assumed 50%" in n for n in notes(house()))


def test_the_hook_is_none_while_the_flag_is_off(monkeypatch):
    monkeypatch.delenv("FINANCE_BOOKS_ATTRIBUTION", raising=False)
    assert asyncio.run(A.household_attr(object(), "alice")) is None
