# SPDX-License-Identifier: MPL-2.0
"""SPEC 942, slice P4: with the flag off, with no data and with an empty portfolio the native view is BYTE-IDENTICAL to the
one recorded before the portfolio existed (`fixtures/portfolio_view_baseline.json`, dumped from the commit before the hook)."""
import asyncio

import pytest
from native_fixtures import CAROL, seed
from portfolio_view_support import BASELINE, canon, data, dump, source

from finance_agent.native.store import MemoryStore


@pytest.fixture
def native(client, monkeypatch):
    from finance_agent import app as appmod
    from finance_agent import scopes
    store = asyncio.run(seed(MemoryStore()))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    appmod.app.state.native_store = store
    yield client, appmod
    appmod.app.state.native_store = None
    appmod.app.state.portfolio_source = None
    scopes.bind({})


def test_the_baseline_matches_the_code_without_any_portfolio(native, monkeypatch):
    c, appmod = native
    monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED", raising=False)
    assert canon(dump(c, CAROL)) == BASELINE.read_text(encoding="utf-8")


def test_flag_off_ignores_a_source_full_of_data(native, monkeypatch):
    c, appmod = native
    monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED", raising=False)
    src = source(carol=data())
    appmod.app.state.portfolio_source = src
    assert canon(dump(c, CAROL)) == BASELINE.read_text(encoding="utf-8")
    assert src.calls == 0                                       # the source is never even asked


def test_flag_off_values_that_are_not_true_are_off(native, monkeypatch):
    c, appmod = native
    for v in ("0", "", "no", "off", "false"):
        monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", v)
        appmod.app.state.portfolio_source = source(carol=data())
        assert canon(dump(c, CAROL)) == BASELINE.read_text(encoding="utf-8"), v


def test_flag_on_but_native_off_changes_nothing(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.delenv("FINANCE_NATIVE_ENABLED", raising=False)
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    assert client.get("/app/view/v1/status").json()["mode"] == "wrapper"


def test_flag_on_without_a_source_or_without_data_is_the_same_view(native, monkeypatch):
    c, appmod = native
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    appmod.app.state.portfolio_source = None                    # nothing wired yet (before slice P3)
    assert canon(dump(c, CAROL)) == BASELINE.read_text(encoding="utf-8")
    appmod.app.state.portfolio_source = source()                # a source that has nothing for this person
    assert canon(dump(c, CAROL)) == BASELINE.read_text(encoding="utf-8")


def test_an_empty_portfolio_is_the_same_view(native, monkeypatch):
    c, appmod = native
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    appmod.app.state.portfolio_source = source(carol=data(acts=[]))
    assert canon(dump(c, CAROL)) == BASELINE.read_text(encoding="utf-8")


def test_activities_of_another_persons_account_do_not_make_a_portfolio(native, monkeypatch):
    from portfolio_view_support import activities
    c, appmod = native
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    appmod.app.state.portfolio_source = source(carol=data(acts=activities(account="acc-of-somebody-else")))
    assert canon(dump(c, CAROL)) == BASELINE.read_text(encoding="utf-8")
