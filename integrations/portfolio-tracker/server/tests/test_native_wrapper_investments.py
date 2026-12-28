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

    def __init__(self, fail=False):
        self.fail = fail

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
        return [{"date": (TODAY - timedelta(days=i)).isoformat(), "netWorth": 1.0, "portfolioValue": 80000.0 - i * 10} for i in range(60, -1, -1)]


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
