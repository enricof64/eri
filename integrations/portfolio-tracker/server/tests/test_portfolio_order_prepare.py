# SPDX-License-Identifier: MPL-2.0
"""An order read from an e-mail, prepared for the native ledger WITHOUT writing: account and instrument resolution, the unknown-instrument
proposal, the bond rule, duplicates by the ledger's own fingerprint, and the one-card record. Synthetic data only."""
import pytest
from native_fixtures import CAROL as H_CAROL
from portfolio_store_support import make_backend
from portfolio_switch_support import ACC, CAROL, TODAY, on, run, seed

from finance_agent.native.portfolio import entry as E
from finance_agent.native.portfolio import switch as SW
from finance_agent.native.portfolio.store import PortfolioError
from finance_agent.native.portfolio.store_source import StorePortfolioSource

P = "/app/view/v1/native/portfolio/screen/order/prepare"
H_DAVE = {"X-Brain-User": "dave", "X-Brain-Connectors": ""}
ORDER = {"account_hint": "Brokerage", "type": "BUY", "day": "2026-12-10", "ticker": "ATLW", "quantity": "2", "unit_price": "130.5"}


@pytest.fixture
def w(client, monkeypatch):
    from finance_agent import app as appmod
    from finance_agent import scopes
    on(monkeypatch)
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_SCREEN_WRITES", "1")
    monkeypatch.setenv("FINANCE_TODAY", TODAY.isoformat())
    be = make_backend("memory", monkeypatch)
    run(seed(be))
    ss = SW.MemorySwitchStore()
    run(ss.put(CAROL, "native", None, "active", False, "", ("switch", "wrapper", "native")))
    appmod.app.state.native_store = be.native
    appmod.app.state.portfolio_store = be.store
    appmod.app.state.portfolio_switch = ss
    appmod.app.state.portfolio_source = StorePortfolioSource(be.store)
    appmod.app.state.portfolio_schema_ready = False
    scopes.bind({})
    yield client, be
    for k in ("native_store", "portfolio_store", "portfolio_switch", "portfolio_source", "portfolio_schema_ready"):
        setattr(appmod.app.state, k, None)
    scopes.bind({})


def prep(c, who=H_CAROL, **kw):
    return c.post(P, headers=who, json={**ORDER, **kw})


def n_acts(be):
    return len(run(be.store.activities(CAROL, [ACC])))


def test_known_instrument_is_ready_and_nothing_is_written(w):
    c, be = w
    before = n_acts(be)
    r = prep(c)
    assert r.status_code == 200
    b = r.json()
    assert b["status"] == "ready" and b["create_instrument"] is None
    assert b["activity"]["instrument"] == "ins-atlw" and b["activity"]["currency"] == "EUR"
    assert b["activity"]["quantity"] == "2" and b["activity"]["unit_price"] == "130.5" and "amount" not in b["activity"]
    assert n_acts(be) == before


def test_instrument_is_found_by_isin_ticker_or_exact_name_and_never_fuzzily(w):
    c, be = w
    run(be.store.add_alias(CAROL, "ins-atlw", "isin", "GB00B03MLX29"))
    assert prep(c, ticker="", isin="GB00B03MLX29").json()["activity"]["instrument"] == "ins-atlw"
    assert prep(c, isin="", ticker="ATLW").json()["activity"]["instrument"] == "ins-atlw"
    assert prep(c, ticker="", isin="", name="atlas world equity etf").json()["activity"]["instrument"] == "ins-atlw"
    r = prep(c, ticker="", isin="", name="Atlas World").json()          # partial name: not a match, so the instrument is unknown
    assert r["status"] == "needs" and "instrument kind (stock, bond, ETF or fund)" in r["missing"]


def test_an_isin_with_a_wrong_check_digit_is_refused_and_nothing_is_created(w):
    c, be = w
    n = len(run(be.store.instruments(CAROL)))
    r = prep(c, ticker="", isin="GB00B03MLX20", name="Harbour 3% 2031", kind="bond", currency="EUR", amount="9900", quantity="10000").json()
    assert r == {"status": "invalid", "fields": ["isin"]}
    assert len(run(be.store.instruments(CAROL))) == n


def test_unknown_instrument_with_a_valid_isin(w):
    c, be = w
    r = prep(c, ticker="", isin="US0378331005", name="Orchard Corp", kind="equity", currency="USD").json()
    assert r["status"] == "ready"
    spec = r["create_instrument"]
    assert spec["kind"] == "equity" and spec["isin"] == "US0378331005" and spec["currency"] == "USD"
    assert r["activity"]["instrument"].startswith("ins-") and r["activity"]["currency"] == "USD"
    assert all(i.isin != "US0378331005" for i in run(be.store.instruments(CAROL)))


def test_unknown_instrument_without_kind_or_currency_asks(w):
    c, be = w
    r = prep(c, ticker="", isin="US0378331005", name="Orchard Corp").json()
    assert r["status"] == "needs" and len(r["missing"]) == 2
    r = prep(c, ticker="", isin="US0378331005", kind="manual", currency="USD").json()
    assert r["status"] == "needs"


def test_a_bond_needs_the_settled_total_and_no_unit_price_is_stored(w):
    c, be = w
    bond = prep(c, ticker="", isin="US0378331005", name="Harbour 3% 2031", kind="bond", currency="EUR", quantity="10000", unit_price="99.5")
    assert bond.json()["status"] == "needs" and "settled total (a bond price is not guessed)" in bond.json()["missing"][0]
    ok = prep(c, ticker="", isin="US0378331005", name="Harbour 3% 2031", kind="bond", currency="EUR", quantity="10000", unit_price="99.5", amount="9950").json()
    assert ok["status"] == "ready" and ok["activity"]["amount"] == "9950" and "unit_price" not in ok["activity"]


def test_currency_of_a_known_instrument_is_never_converted(w):
    c, be = w
    r = prep(c, currency="USD").json()
    assert r["status"] == "invalid" and r["fields"] == ["currency"]


def test_account_is_one_of_the_persons_own_and_never_guessed(w):
    c, be = w
    r = prep(c, account_hint="Savings elsewhere").json()
    assert r["status"] == "account_unclear" and r["choices"] == ["Brokerage"]
    assert prep(c, account_hint="").json()["status"] == "account_unclear"
    other = prep(c, who=H_DAVE)
    assert other.status_code in (404, 409)                    # dave has no native ledger of his own: nothing about carol's accounts


def test_duplicate_is_known_by_the_ledgers_own_fingerprint(w):
    c, be = w
    first = prep(c).json()
    assert first["status"] == "ready"
    run(E.create_activity(be.store, CAROL, E.ActivityArgs(**first["activity"])))
    again = prep(c).json()
    assert again["status"] == "already_recorded" and again["fingerprint"] == first["fingerprint"]


def test_bad_fields_are_named_never_valued(w):
    c, be = w
    assert prep(c, type="SPLIT").json() == {"status": "invalid", "fields": ["type"]}
    assert prep(c, day="2999-01-01").json()["fields"] == ["day"]
    assert prep(c, quantity="1e400").json()["fields"] == ["number"]
    assert prep(c, isin="GB00B03MLX20").json()["fields"] == ["isin"]
    assert prep(c, unknown_field="x").status_code == 422


def test_cash_movement_needs_no_instrument(w):
    c, be = w
    r = prep(c, type="DEPOSIT", ticker="", isin="", quantity="", unit_price="", amount="500").json()
    assert r["status"] == "ready" and "instrument" not in r["activity"] and r["activity"]["currency"] == "EUR"
    assert prep(c, type="DEPOSIT", ticker="", isin="", quantity="", unit_price="").json()["status"] == "needs"


def test_record_order_creates_the_instrument_then_the_activity_and_is_retry_safe(w):
    c, be = w
    r = prep(c, ticker="", isin="US0378331005", name="Orchard Corp", kind="equity", currency="USD").json()
    args = {"activity": r["activity"], "instrument": r["create_instrument"]}
    out = run(E.execute_approved(be.store, "finance_order_record", CAROL, args))
    assert out["instrument_created"] is True
    inst = run(be.store.instrument(CAROL, r["activity"]["instrument"]))
    assert inst.kind == "equity" and inst.currency == "USD" and inst.isin == "US0378331005"
    with pytest.raises(PortfolioError):                         # the same card run twice: the activity is already recorded
        run(E.execute_approved(be.store, "finance_order_record", CAROL, args))
    assert prep(c, ticker="", isin="US0378331005", name="Orchard Corp", kind="equity", currency="USD").json()["status"] == "already_recorded"


def test_record_order_refuses_a_malformed_or_mismatched_card(w):
    c, be = w
    r = prep(c, ticker="", isin="US0378331005", name="Orchard Corp", kind="equity", currency="USD").json()
    for bad in ({"activity": r["activity"], "instrument": {**r["create_instrument"], "kind": "manual"}},
                {"activity": r["activity"], "instrument": {**r["create_instrument"], "extra": "x"}},
                {"activity": {**r["activity"], "instrument": "ins-someoneelse"}, "instrument": r["create_instrument"]},
                {"activity": r["activity"], "instrument": r["create_instrument"], "extra": 1}):
        with pytest.raises((PortfolioError, ValueError)):
            run(E.execute_approved(be.store, "finance_order_record", CAROL, bad))
    assert all(i.isin != "US0378331005" for i in run(be.store.instruments(CAROL)))


def test_off_without_the_flag(w, monkeypatch):
    c, be = w
    monkeypatch.delenv("FINANCE_PORTFOLIO_SCREEN_WRITES")
    assert prep(c).status_code == 404
