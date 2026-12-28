# SPDX-License-Identifier: MPL-2.0
"""The production PortfolioSource over the native portfolio store: what it serves, who it answers for, how it is wired.
Invented people and amounts only (Carol is on the native source, Dave on the wrapper)."""
import pytest
from native_fixtures import CAROL as H_CAROL
from portfolio_store_support import make_backend
from portfolio_view_support import PREFIX
from portfolio_switch_support import ACC, CAROL, DAVE, TODAY, on, run, seed

from finance_agent.native.portfolio import recompute as RC
from finance_agent.native.portfolio import switch as SW
from finance_agent.native.portfolio.readmodel import PortfolioView
from finance_agent.native.portfolio.store_source import StorePortfolioSource, install_from_env

H_DAVE = {"X-Brain-User": "dave", "X-Brain-Connectors": ""}


@pytest.fixture(params=["memory", "pg"])
def be(request, monkeypatch):
    on(monkeypatch)
    b = make_backend(request.param, monkeypatch)
    run(seed(b))
    return b


def test_serves_the_person_and_nobody_else(be):
    src = StorePortfolioSource(be.store)
    d = run(src.load(CAROL, TODAY))
    assert d is not None and d.activities and {a.account_id for a in d.activities} == {ACC}
    assert d.config.method(ACC).value == "average" and d.config.base_currency == "EUR"
    assert {i.symbol for i in d.instruments.values()} >= {"ATLW"}
    assert run(src.load(DAVE, TODAY)) is None                      # no investment account: honest absence


def test_an_account_without_activity_is_absence_not_zeros(be):
    run(be.account(DAVE, "acc-dave", ))
    assert run(StorePortfolioSource(be.store).load(DAVE, TODAY)) is None


def test_the_view_agrees_with_the_stored_recompute(be):
    """The screens (view over this source) and the stored derived rows (recompute) are one engine: the same value for the same day."""
    run(RC.recompute_account(be.store, CAROL, ACC, TODAY, full=True))
    snap = run(be.store.snapshots(CAROL, ACC, start=TODAY, end=TODAY))[-1]
    d = run(StorePortfolioSource(be.store).load(CAROL, TODAY))
    v = PortfolioView(d, [ACC], TODAY)
    assert v.value(ACC) == round(float(snap.total_value), 2) > 0
    assert v.positions(ACC) and v.lots(ACC)


def test_the_gate_keeps_a_wrapper_person_on_the_wrapper(be):
    ss = SW.MemorySwitchStore()
    run(ss.put(CAROL, "native", None, "active", False, "", ("switch", "wrapper", "native")))
    g = SW.GatedPortfolioSource(StorePortfolioSource(be.store), ss)
    assert run(g.load(CAROL, TODAY)) is not None
    assert run(g.load(DAVE, TODAY)) is None
    ss.down = True
    assert run(g.load(CAROL, TODAY)) is None                       # switch store unreachable: the wrapper answers


def test_wiring_follows_the_flag_and_reads_through_the_routes(be, client, monkeypatch):
    from finance_agent import app as appmod
    from finance_agent import scopes
    if be.native is None:
        pytest.skip("the route needs the person's native account: the memory backend has it")
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_TODAY", TODAY.isoformat())
    st = appmod.app.state
    try:
        monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED")
        st.portfolio_source = st.portfolio_switch = None
        assert install_from_env(appmod.app) is False and getattr(st, "portfolio_source", None) is None
        monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
        st.portfolio_store = be.store
        ss = SW.MemorySwitchStore()
        run(ss.put(CAROL, "native", None, "active", False, "", ("switch", "wrapper", "native")))
        assert install_from_env(appmod.app, {"FINANCE_PORTFOLIO_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1"}) is True
        assert isinstance(st.portfolio_source, StorePortfolioSource) and st.portfolio_source.store is be.store
        st.portfolio_switch = ss                                    # the same gate the install put, with Carol on native
        st.native_store = be.native if be.native is not None else __import__("finance_agent.native.store", fromlist=["x"]).MemoryStore()
        scopes.bind({})
        caps = lambda h: client.get(PREFIX + "/status", headers=h).json()["capabilities"]  # noqa: E731
        assert caps(H_CAROL).get("positions") is True
        assert not caps(H_DAVE).get("positions")
    finally:
        for k in ("portfolio_source", "portfolio_switch", "portfolio_store", "native_store"):
            setattr(st, k, None)
        scopes.bind({})
