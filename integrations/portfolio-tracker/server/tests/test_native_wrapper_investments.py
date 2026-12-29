# SPDX-License-Identifier: MPL-2.0
"""Wrapper period: a native person whose investments are still in the wrapper (no portfolio switch) must see them in the
overview, the accounts and the history, counted once; all people and amounts are invented."""
import asyncio
from datetime import date, timedelta

import pytest
from native_fixtures import TODAY, seed

from finance_agent.native.adapter import NativeAdapter
from finance_agent.native.feedstore import MemoryAliases
from finance_agent.native.store import MemoryStore
from finance_agent.view.adapters import AdapterError


class FakeWf:
    """Two investment accounts (50 000 and 30 000) and a cash account the native side already has; history 60 days."""

    def __init__(self, fail=False, extras=False):
        self.fail, self.extras = fail, extras

    async def net_worth(self):
        if self.fail:
            raise RuntimeError("down")
        assets = [{"category": "investments", "name": "Investments", "value": 80000.0}, {"category": "cash", "name": "Cash", "value": 999.0}]
        liab = []
        if self.extras:
            assets.append({"category": "properties", "name": "Flat", "value": 200000.0})
            liab.append({"name": "Home loan", "value": 120000.0})
        return {"assets": {"breakdown": assets}, "liabilities": {"breakdown": liab}}

    async def accounts(self):
        if self.fail:
            raise RuntimeError("down")
        return [{"id": "w-a", "name": "Broker A", "accountType": "SECURITIES", "currency": "EUR", "group": "Broker", "isActive": True},
                {"id": "w-b", "name": "Broker B", "accountType": "SECURITIES", "currency": "EUR", "group": "Broker", "isActive": True},
                {"id": "w-c", "name": "Cash", "accountType": "CASH", "currency": "EUR", "isActive": True}]

    async def current(self, account=""):
        return {"accounts": [{"accountId": "w-a", "totalValueBase": 50000.0}, {"accountId": "w-b", "totalValueBase": 30000.0},
                             {"accountId": "w-c", "totalValueBase": 999.0}]}

    async def net_worth_history(self, start, end):
        return [{"date": (TODAY - timedelta(days=i)).isoformat(), "netWorth": 80000.0 - i * 10 + (80000 if self.extras else 0),
                 "totalLiabilities": 120000.0 if self.extras else 0.0, "portfolioValue": 80000.0 - i * 10} for i in range(60, -1, -1)]


def run(c):
    return asyncio.run(c)


def adapter(wf, aliases=None):
    store = run(seed(MemoryStore()))
    return NativeAdapter(store, "carol", wrapper=wf, aliases=aliases)


def test_without_a_wrapper_nothing_changes():
    nw = run(adapter(None).net_worth("1M", TODAY))
    assert {t.view: t.value for t in nw.totals}["total"] == 17500 and nw.totals[0].basis.source == "ERI accounts"


def test_the_wrapper_investments_are_in_totals_history_accounts_and_say_so(monkeypatch):
    ad = adapter(FakeWf())
    nw = run(ad.net_worth("1M", TODAY))
    by = {t.view: t for t in nw.totals}
    assert by["total"].value == 17500 + 80000 and by["financial"].value == 10500 + 80000
    assert by["net"].value == 17500 + 80000 - 90000
    assert by["total"].basis.source == "ERI accounts + Wealthfolio investments" and "Broker A" in by["total"].basis.includes
    assert any(s.label == "Investments (Wealthfolio)" for s in nw.meta.sources)
    assert nw.history[-1].net == by["net"].value and nw.history[-1].portfolio == pytest.approx(80000 - 0, abs=1)
    # the cash account of the wrapper is NOT added (the native side already has the bank accounts)
    assert "Cash" not in by["total"].basis.includes
    acc = run(ad.accounts(TODAY))
    assert {a.id for a in acc.accounts} >= {"w-a", "w-b", "acc-main"} and "w-c" not in {a.id for a in acc.accounts}
    assert acc.basis.source == "ERI accounts + Wealthfolio investments"
    al = run(ad.allocation("class", TODAY))
    assert al.total == 17500 + 80000 and {s.label: s.value for s in al.slices}["Investments"] == 90500
    from finance_agent.view import adapters as wa

    async def fake_inv(self, account_id, period, today):
        return account_id
    monkeypatch.setattr(wa.WealthfolioAdapter, "investment_account", fake_inv)
    assert run(ad.investment_account("w-a", "ALL", TODAY)) == "w-a"          # an account only the wrapper knows goes to the wrapper


def test_an_account_aliased_to_a_native_one_is_counted_once():
    ad = adapter(FakeWf(), MemoryAliases({"w-b": "acc-inv"}))
    by = {t.view: t.value for t in run(ad.net_worth("1M", TODAY)).totals}
    assert by["total"] == 17500 + 50000
    nw = run(adapter(FakeWf(), MemoryAliases({"w-b": "acc-inv"})).net_worth("1M", TODAY))
    assert any("counted once" in w for w in nw.meta.warnings)
    with pytest.raises(AdapterError):
        run(adapter(FakeWf(), MemoryAliases({"w-b": "acc-inv"})).investment_account("w-b", "ALL", TODAY))


def test_an_unreadable_wrapper_is_a_warning_never_a_silent_zero():
    ad = adapter(FakeWf(fail=True))
    nw = run(ad.net_worth("1M", TODAY))
    assert {t.view: t.value for t in nw.totals}["total"] == 17500
    assert any("NOT include" in w for w in nw.meta.warnings)
    assert any("NOT include" in w for w in run(ad.accounts(TODAY)).meta.warnings)


async def _seed_unvalued(store, with_own_balance=False):
    """A native person whose investment accounts are ALIASED to wrapper accounts but hold no balance of their own."""
    from finance_agent.native.model import StoredAccount
    accs = {a.id: a for a in await store.accounts("carol")}
    inv = accs["acc-inv"]
    inv.balance, inv.balance_at = (10500.0 if with_own_balance else None), None
    await store.save_account(inv)
    await store.save_account(StoredAccount(id="acc-inv2", person="carol", name="Second fund", kind="investment", titolari=("carol",), manual=True))
    return store


def unvalued_adapter(wf, aliases):
    store = run(_seed_unvalued(run(seed(MemoryStore()))))
    return NativeAdapter(store, "carol", wrapper=wf, aliases=aliases)


def test_aliased_native_investments_without_a_value_take_the_wrapper_value():
    """Regression: aliased native investment accounts with no balance were skipped as 'already in ERI' AND valued zero,
    so the investments vanished from the net worth, the accounts, the allocation and the history."""
    ad = unvalued_adapter(FakeWf(), MemoryAliases({"w-a": "acc-inv", "w-b": "acc-inv2"}))
    nw = run(ad.net_worth("1M", TODAY))
    by = {t.view: t for t in nw.totals}
    cash = 2000 + 5000                                                          # the native bank and savings accounts
    assert by["total"].value == cash + 80000 and by["financial"].value == 80000      # once: no double count with the native side
    assert by["net"].value == cash + 80000 - 90000
    assert by["total"].basis.source == "ERI accounts + Wealthfolio investments"
    assert any(s.id == "wealthfolio" for s in nw.meta.sources)
    assert not any("no balance yet" in w and ("Index" in w or "Second" in w) for w in nw.meta.warnings)
    assert any("valued from Wealthfolio" in w for w in nw.meta.warnings)
    # the history reaches today's net and does not jump when the perimeter is joined (the wrapper series is added day by day)
    assert nw.history[-1].net == by["net"].value
    nets = [h.net for h in nw.history]
    assert max(abs(b - a) for a, b in zip(nets, nets[1:])) < 0.05 * 80000       # no step the size of the investments
    acc = {a.id: a for a in run(ad.accounts(TODAY)).accounts}
    assert acc["acc-inv"].value == 50000 and acc["acc-inv2"].value == 30000 and "w-a" not in acc
    al = run(ad.allocation("class", TODAY))
    assert al.total == cash + 80000 and {s.label: s.value for s in al.slices}["Investments"] == 80000


def test_an_aliased_account_with_its_own_native_balance_is_not_counted_twice():
    store = run(seed(MemoryStore()))                                            # acc-inv carries 10 500 of its own
    ad = NativeAdapter(store, "carol", wrapper=FakeWf(), aliases=MemoryAliases({"w-a": "acc-inv", "w-b": "acc-gone"}))
    by = {t.view: t.value for t in run(ad.net_worth("1M", TODAY)).totals}
    assert by["total"] == 17500                                                 # nothing added: both are 'already in ERI'


def test_investments_nobody_can_value_are_a_warning_not_a_silent_zero():
    ad = unvalued_adapter(None, None)                                           # no wrapper, no balance: not in the totals, and it says so
    nw = run(ad.net_worth("1M", TODAY))
    assert any("NOT in these totals" in w for w in nw.meta.warnings)
    ad = unvalued_adapter(FakeWf(fail=True), MemoryAliases({"w-a": "acc-inv"}))
    nw = run(ad.net_worth("1M", TODAY))
    assert any("NOT include" in w for w in nw.meta.warnings) and any("NOT in these totals" in w for w in nw.meta.warnings)


def test_property_and_debts_of_the_wrapper_are_added_only_while_the_native_side_has_none():
    from finance_agent.native.model import StoredAccount
    store = run(seed(MemoryStore()))
    run(store.save_account(StoredAccount(id="acc-loan", person="carol", name="Home loan", kind="loan", titolari=("carol",), balance=None)))
    # a native loan account (no balance yet) already stands for the debts: the wrapper's debt is NOT added, its property is
    ad = NativeAdapter(store, "carol", wrapper=FakeWf(extras=True), aliases=MemoryAliases({}))
    nw = run(ad.net_worth("1M", TODAY))
    labels = {c.label: c for c in nw.components}
    assert "Flat" in labels and labels["Flat"].value == 200000 and "Home loan" in labels and labels["Home loan"].kind == "liability"
    assert labels["Home loan"].value != 120000                                  # the native one (no wrapper debt on top)
    assert nw.totals[0].basis.source == "ERI accounts + Wealthfolio (investments, property, debts)"
    # nothing native of that kind: both come from the wrapper, history ends on today's net
    store2 = run(seed(MemoryStore()))
    store2._accounts.pop("acc-loan", None) if hasattr(store2, "_accounts") else None
    ad2 = NativeAdapter(store2, "carol", wrapper=FakeWf(extras=True), aliases=MemoryAliases({}))
    nw2 = run(ad2.net_worth("1M", TODAY))
    assert nw2.history[-1].net == {t.view: t.value for t in nw2.totals}["net"]


def test_switched_off_source_never_leaves_a_silent_zero(monkeypatch):
    """FINANCE_WEALTHFOLIO_ENABLED=0: no wrapper is passed, the accounts it used to fill have no value, and the overview names the
    reason (never a quiet zero, never a request to the wrapper)."""
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "0")
    ad = unvalued_adapter(None, MemoryAliases({"w-a": "acc-inv", "w-b": "acc-inv2"}))
    nw = run(ad.net_worth("1M", TODAY))
    assert any("Wealthfolio source is off" in w and "missing" in w for w in nw.meta.warnings)
    assert any("NOT in these totals" in w for w in nw.meta.warnings)
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "1")
    nw = run(unvalued_adapter(None, MemoryAliases({})).net_worth("1M", TODAY))
    assert not any("source is off" in w for w in nw.meta.warnings)


def test_list_detail_allocation_goals_and_overview_agree_on_aliased_investments_and_name_their_source():
    """The five-zeros report: every view reads the SAME value for an aliased investment account the native ledger cannot value,
    says it comes from Wealthfolio, and an account the wrapper values at zero is called out instead of looking broken."""
    ad = unvalued_adapter(FakeWf(), MemoryAliases({"w-a": "acc-inv", "w-b": "acc-inv2"}))
    lst = run(ad.accounts(TODAY))
    acc = {a.id: a for a in lst.accounts}
    assert any("valued from Wealthfolio" in w for w in lst.meta.warnings) and any(s.id == "wealthfolio" for s in lst.meta.sources)
    nw = run(ad.net_worth("1M", TODAY))
    assert sum(c.value for c in nw.components if c.key == "investment") == acc["acc-inv"].value + acc["acc-inv2"].value == 80000
    assert run(ad.allocation("class", TODAY)).total == nw.totals[0].value
    det = run(ad.investment_account("acc-inv", "ALL", TODAY))                  # the fake has no detail endpoints: the value-only fallback
    assert det.account.value == acc["acc-inv"].value == 50000
    assert any(s.id == "wealthfolio" for s in det.meta.sources) and any("valued from Wealthfolio" in w for w in det.meta.warnings)


def test_an_aliased_account_the_wrapper_values_at_zero_is_called_out():
    class Zero(FakeWf):
        async def current(self, account=""):
            return {"accounts": [{"accountId": "w-a", "totalValueBase": 0.0}, {"accountId": "w-b", "totalValueBase": 30000.0}]}
    ad = unvalued_adapter(Zero(), MemoryAliases({"w-a": "acc-inv", "w-b": "acc-inv2"}))
    lst = run(ad.accounts(TODAY))
    assert {a.id: a.value for a in lst.accounts}["acc-inv"] == 0 and {a.id: a.value for a in lst.accounts}["acc-inv2"] == 30000
    assert any("holds no value" in w for w in lst.meta.warnings)
