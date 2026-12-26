# SPDX-License-Identifier: MPL-2.0
"""SPEC 942, slice P4: the native read contract with a portfolio behind it. Invented tickers (TST1..) and amounts; every
figure below is worked by hand in the comment next to it. Base EUR, FIFO, today 2026-10-12, USD at 1 EUR = 1.25 USD."""
import asyncio
from datetime import date

import pytest
from native_fixtures import CAROL, seed
from portfolio_view_support import ACC, D, PREFIX, activities, data, source

from finance_agent.native.model import StoredAccount
from finance_agent.native.store import MemoryStore
from finance_agent.view import contract as C

ERIN = {"X-Brain-User": "erin", "X-Brain-Connectors": ""}
MODEL = {"net-worth": C.NetWorth, "accounts": C.Accounts, "allocation": C.Allocation, "movers": C.Movers,
         "attention": C.Attention, "overview": C.Overview}


@pytest.fixture
def pf(client, monkeypatch):
    from finance_agent import app as appmod
    from finance_agent import scopes
    store = asyncio.run(seed(MemoryStore()))
    asyncio.run(store.save_account(StoredAccount(id="acc-erin-inv", person="erin", name="Erin broker", kind="investment",
                                                 titolari=("erin",), balance=1.0, balance_at=date(2026, 10, 12), manual=True)))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    src = source(carol=data())
    appmod.app.state.native_store = store
    appmod.app.state.portfolio_source = src
    yield client, src, store, appmod
    appmod.app.state.native_store = None
    appmod.app.state.portfolio_source = None
    scopes.bind({})


def get(c, path, model=None, headers=CAROL, status=200):
    r = c.get(PREFIX + path, headers=headers)
    assert r.status_code == status, (path, r.status_code, r.text[:300])
    if model is not None and status == 200:
        model.model_validate(r.json())
    return r.json()


def by(rows, key, value):
    return next(r for r in rows if r[key] == value)


# ── capabilities flip with data, per person ─────────────────────────────────

def test_capabilities_flip_only_for_a_person_with_data(pf):
    c, src, *_ = pf
    caps = get(c, "/status")["capabilities"]
    assert all(caps[k] for k in ("positions", "lots", "movers", "movers_period", "dividends", "allocation_region",
                                 "allocation_sector"))
    assert caps["net_worth"] and caps["bank_feed"]
    other = get(c, "/status", headers=ERIN)["capabilities"]
    assert not any(other.get(k) for k in ("positions", "lots", "movers_period", "allocation_region"))
    assert get(c, "/net-worth")["meta"]["capabilities"]["lots"] is True


def test_region_and_sector_flip_only_when_a_classification_exists(pf):
    c, src, *_ = pf
    src.data["carol"] = data(classes=[])
    caps = get(c, "/status")["capabilities"]
    assert caps["positions"] and caps["lots"] and not caps["allocation_region"] and not caps["allocation_sector"]
    get(c, "/allocation?dimension=region", status=400)
    get(c, "/allocation?dimension=sector", status=400)


# ── the investment account ───────────────────────────────────────────────────

def test_positions_lots_movements_dividends_returns(pf):
    c, *_ = pf
    d = get(c, f"/accounts/{ACC}/investment?period=ALL", C.InvestmentAccount)
    pos = {p["symbol"]: p for p in d["positions"]}
    assert set(pos) == {"TST1", "TST2", "TST3"}                       # TST4 has no price: left out, never zero
    # TST1: 6 left x 130 = 780; FIFO cost 6/10 of 1005 = 603 (fee capitalised); gain 177; 177/603
    assert pos["TST1"]["quantity"] == 6 and pos["TST1"]["value"] == 780 and pos["TST1"]["cost"] == 603
    assert pos["TST1"]["gain"] == 177 and pos["TST1"]["gain_ratio"] == pytest.approx(0.293532, abs=1e-6)
    assert pos["TST1"]["as_of"] == "2026-10-12" and pos["TST1"]["name"] == "Test Fund One" and pos["TST1"]["currency"] == "EUR"
    # TST2: 5 x 220 USD (Fri 10-09 close, carried) = 1100 USD = 880 EUR; cost 5 x 200 x 0.9 = 900 EUR; gain -20
    assert pos["TST2"]["value"] == 880 and pos["TST2"]["cost"] == 900 and pos["TST2"]["gain"] == -20
    assert pos["TST2"]["as_of"] == "2026-10-09" and pos["TST2"]["currency"] == "USD"
    # TST3: 2 x 41 = 82 with a price from 2026-09-30 (stale: it shows its OLD date); cost 100
    assert pos["TST3"]["value"] == 82 and pos["TST3"]["as_of"] == "2026-09-30" and pos["TST3"]["gain"] == -18
    total = 780 + 880 + 82 + 9380                                      # EUR cash 10000-1005+480+15-100-10 = 9380; USD cash 0
    assert sum(p["weight"] for p in d["positions"]) == pytest.approx(1742 / total, abs=1e-5)
    assert pos["TST1"]["weight"] == pytest.approx(780 / total, abs=1e-6)
    assert d["account"]["value"] == total and d["account"]["cash"] == 9380 and d["account"]["invested"] == 1742
    assert d["account"]["as_of"] == "2026-09-30"                        # as fresh as its oldest price
    assert [(x["symbol"], x["opened"], x["quantity"], x["unit_cost"]) for x in d["lots"]] == [
        ("TST1", "2026-01-20", 6.0, 100.5), ("TST2", "2026-02-10", 5.0, 200.0), ("TST3", "2026-07-01", 2.0, 50.0),
        ("TST4", "2026-08-01", 1.0, 10.0)]                      # unit cost in the position currency (USD for TST2); TST4 has a lot but no price
    assert d["dividends"] == [{"date": "2026-06-01", "symbol": "TST1", "amount": 20.0}]       # gross = net 15 + withholding 5
    ids = [m["id"] for m in d["movements"]]
    assert ids[0] == "b4" and ids[-1] == "d1" and len(ids) == 8
    buy = by(d["movements"], "id", "b1")
    assert (buy["type"], buy["symbol"], buy["quantity"], buy["price"], buy["amount"], buy["fee"]) == ("BUY", "TST1", 10, 100, 1005, 5)
    r = d["returns"]
    assert r["source"] == "computed" and r["period"] == "ALL"
    assert r["realised_gain"] == 78 and r["dividends"] == 20 and r["fees"] == 5        # 480 - 402; fee inline on b1
    assert r["unrealised_gain"] == pytest.approx(177 - 20 - 18)
    # the fixture prices are sparse on purpose: the chain stops at the last day with every position priced, and says so
    assert r["twr"] is not None and any("computed up to 2026-01-25" in n for n in r["notes"])
    assert d["meta"]["provider"] == "eri-native"
    assert any("TST4" in w and "left out" in w for w in d["meta"]["warnings"])
    assert any("TST3" in w for w in d["meta"]["warnings"])
    assert "TST4 (no price)" in d["basis"]["excludes"]
    assert any(s["id"] == "price:fake-quotes" and s["as_of"] == "2026-10-12" for s in d["meta"]["sources"])
    assert any("FIFO".lower() in a.lower() for a in d["meta"]["assumptions"])


def test_the_returns_of_a_period_use_the_period(pf):
    c, *_ = pf
    r = get(c, f"/accounts/{ACC}/investment?period=1M")["returns"]
    assert r["period"] == "1M" and r["realised_gain"] == 0 and r["dividends"] == 0 and r["fees"] == 0
    assert r["unrealised_gain"] == pytest.approx(139)
    ytd = get(c, f"/accounts/{ACC}/investment?period=1Y")["returns"]
    assert ytd["realised_gain"] == 78


def test_the_missing_price_is_in_the_warnings_and_the_attention_strip_not_in_the_totals(pf):
    c, *_ = pf
    cards = get(c, "/attention", C.Attention)["cards"]
    miss = by(cards, "kind", "missing_price")
    assert "TST4" in miss["detail"] and miss["account_id"] == ACC
    old = by(cards, "kind", "stale_prices")
    assert "TST3" in old["detail"] and old["since"] == "2026-09-30"
    assert not any(k["kind"] == "negative_cash" for k in cards)


def test_unconvertible_currency_keeps_the_position_out_instead_of_guessing(pf):
    c, src, *_ = pf
    from finance_agent.native.portfolio.valuation import InMemoryFx
    src.data["carol"] = data()
    object.__setattr__(src.data["carol"].config, "fx", InMemoryFx([]))        # no rate at all
    d = get(c, f"/accounts/{ACC}/investment?period=ALL", C.InvestmentAccount)
    assert "TST2" not in {p["symbol"] for p in d["positions"]}
    assert any("TST2" in w for w in d["meta"]["warnings"])


# ── net worth, accounts, history ─────────────────────────────────────────────

def test_the_account_value_is_the_same_everywhere(pf):
    c, *_ = pf
    total = 780 + 880 + 82 + 9380
    accs = get(c, "/accounts", C.Accounts)
    inv = by(accs["accounts"], "id", ACC)
    assert inv["value"] == total and inv["cash"] == 9380 and inv["invested"] == 1742
    assert by(accs["accounts"], "id", "acc-main")["value"] == 2000                        # other accounts untouched
    nw = get(c, "/net-worth?period=3M", C.NetWorth)
    assert by(nw["components"], "label", "Index fund")["value"] == total and by(nw["components"], "label", "Index fund")["manual"] is False
    fin = by(nw["totals"], "view", "financial")
    assert fin["value"] == total
    h = nw["history"]
    assert h[-1]["portfolio"] == total and h[-1]["net_contribution"] == 10900   # 10000 EUR + 1000 USD at 0.9
    assert h[0]["portfolio"] is not None
    assert nw["contributions_in_period"] == 0.0


def test_all_history_starts_at_the_first_activity_with_its_deposit(pf):
    c, *_ = pf
    nw = get(c, "/net-worth?period=ALL", C.NetWorth)
    first = nw["history"][0]
    assert first["date"] == "2026-01-15" and first["portfolio"] == 10000 and first["net_contribution"] == 10000
    assert nw["contributions_in_period"] == 900                               # the USD deposit of 2026-02-01


# ── allocation ───────────────────────────────────────────────────────────────

def test_allocation_by_asset_class_type_currency(pf):
    c, *_ = pf
    a = get(c, "/allocation?dimension=asset", C.Allocation)
    sl = {s["label"]: s["value"] for s in a["slices"]}
    assert sl["Test Fund One"] == 780 and sl["Test Stock Two"] == 880 and sl["Test Bond Three"] == 82 and sl["Cash EUR"] == 9380
    assert sl["Main account"] == 2000 and "Index fund" not in sl                       # the account is expanded into positions
    assert a["total"] == pytest.approx(sum(sl.values()))
    cl = get(c, "/allocation?dimension=class", C.Allocation)
    k = {s["key"]: s["value"] for s in cl["slices"]}
    assert k["equity"] == 1660 and k["bond"] == 82 and k["cash"] == 9380 + 0           # 780 + 880
    assert cl["coverage_ratio"] == 1.0
    cur = {s["key"]: s["value"] for s in get(c, "/allocation?dimension=currency", C.Allocation)["slices"]}
    assert cur == {"EUR": 780 + 82 + 9380 + 2000 + 5000, "USD": 880}          # positions by listing currency, in EUR; USD cash is 0


def test_region_and_sector_use_the_classification_and_report_coverage(pf):
    c, *_ = pf
    r = get(c, "/allocation?dimension=region", C.Allocation)
    k = {s["key"]: s["value"] for s in r["slices"]}
    # TST1 780 = 60 % Europe + 40 % North America; TST2 880 North America; TST3 82 unclassified
    assert k["Europe"] == 468 and k["North America"] == pytest.approx(312 + 880) and k["unclassified"] == 82
    assert r["total"] == 1742 and r["coverage_ratio"] == pytest.approx((780 + 880) / 1742, abs=1e-5)
    assert "region" in r["basis"]["note"] or "classification" in r["basis"]["note"].lower()
    assert not any("classification covers" in w for w in r["meta"]["warnings"])        # 95.3 %: above the 95 % line
    s = get(c, "/allocation?dimension=sector", C.Allocation)
    sk = {x["key"]: x["value"] for x in s["slices"]}
    assert sk["Tech"] == 780 and sk["unclassified"] == pytest.approx(880 + 82)


def test_stale_classification_is_reported(pf):
    c, src, *_ = pf
    from finance_agent.native.portfolio.classify import ClassRecord
    from decimal import Decimal
    src.data["carol"] = data(classes=[ClassRecord("i-tst1", "justetf", D("2026-09-01"), regions={"Europe": Decimal(1)})])
    r = get(c, "/allocation?dimension=region", C.Allocation)
    assert any("older than 7 days" in w and "TST1" in w for w in r["meta"]["warnings"])


# ── movers ───────────────────────────────────────────────────────────────────

def test_movers_per_period(pf):
    c, *_ = pf
    m = get(c, "/movers?period=1M", C.Movers)
    assert m["period"] == "1M"
    # start 2026-09-12: TST1 6 x 120 = 720 -> 780 (+60, 60/720); TST2 5 x 200 USD = 800 EUR -> 880 (+80, 0.1);
    # TST3 2 x 45 = 90 -> 82 (-8); no flow in the month; TST4 has no price and is left out
    assert [(x["symbol"], x["change_abs"], x["value"]) for x in m["best"]] == [("TST2", 80, 880), ("TST1", 60, 780)]
    assert m["best"][0]["change_ratio"] == pytest.approx(0.1) and m["best"][1]["change_ratio"] == pytest.approx(60 / 720, abs=1e-6)
    assert [(x["symbol"], x["change_abs"]) for x in m["worst"]] == [("TST3", -8)]
    assert m["worst"][0]["change_ratio"] == pytest.approx(-8 / 90, abs=1e-6)
    assert any("TST4" in w for w in m["meta"]["warnings"])
    allm = get(c, "/movers?period=ALL", C.Movers)
    assert allm["period"] == "ALL"
    # since the first day a purchase is a flow: TST1 780 - (1005 - 480) = 255; TST2 880 - 900 = -20; TST3 82 - 100 = -18
    assert {x["symbol"]: x["change_abs"] for x in allm["best"] + allm["worst"]} == {"TST1": 255, "TST2": -20, "TST3": -18}


def test_the_overview_carries_the_movers_and_the_cards(pf):
    c, *_ = pf
    o = get(c, "/overview?period=1M", C.Overview)
    assert o["movers"]["best"] and o["meta"]["capabilities"]["movers_period"] is True
    assert any(k["kind"] == "missing_price" for k in o["attention"])


# ── isolation and failure ────────────────────────────────────────────────────

def test_people_never_see_each_others_portfolio(pf):
    c, src, *_ = pf
    from portfolio_view_support import activities as acts
    src.data["erin"] = data(acts=acts(account="acc-erin-inv", prefix="e-"))
    erin = get(c, "/accounts/acc-erin-inv/investment?period=ALL", C.InvestmentAccount, headers=ERIN)
    assert erin["account"]["id"] == "acc-erin-inv" and erin["positions"]
    get(c, "/accounts/acc-erin-inv/investment", headers=CAROL, status=404)           # carol cannot open erin's account
    get(c, f"/accounts/{ACC}/investment", headers=ERIN, status=404)
    carol = get(c, f"/accounts/{ACC}/investment?period=ALL")
    assert {m["id"] for m in carol["movements"]}.isdisjoint({m["id"] for m in erin["movements"]})
    assert all(not m["id"].startswith("e-") for m in carol["movements"])


def test_a_source_that_returns_another_persons_rows_cannot_leak_them(pf):
    c, src, *_ = pf
    from portfolio_view_support import activities as acts
    src.data["carol"] = data(acts=activities() + acts(account="acc-erin-inv", prefix="x-"))
    d = get(c, f"/accounts/{ACC}/investment?period=ALL")
    assert all(not m["id"].startswith("x-") for m in d["movements"])
    assert get(c, "/accounts", C.Accounts)["accounts"]
    get(c, "/accounts/acc-erin-inv/investment", status=404)


def test_a_failing_source_keeps_the_balances_and_says_so(pf):
    c, src, *_ = pf

    class Broken:
        async def load(self, person, today):
            raise RuntimeError("boom with a secret-looking detail")

    from finance_agent import app as appmod
    appmod.app.state.portfolio_source = Broken()
    d = get(c, f"/accounts/{ACC}/investment", C.InvestmentAccount)
    assert d["positions"] == [] and d["account"]["value"] == 10500
    assert any("unavailable" in w for w in d["meta"]["warnings"]) and "secret" not in str(d)
    assert get(c, "/status")["capabilities"]["lots"] is False


def test_a_base_currency_mismatch_is_not_shown(pf):
    c, src, *_ = pf
    src.data["carol"] = data(base="USD")
    assert get(c, f"/accounts/{ACC}/investment")["positions"] == []


def test_the_source_is_loaded_once_per_request(pf):
    c, src, *_ = pf
    get(c, "/overview?period=1M")
    assert src.calls == 1


def test_returns_over_a_complete_price_history_match_the_closed_forms(pf):
    c, src, *_ = pf
    from datetime import timedelta
    from decimal import Decimal

    from finance_agent.native.portfolio.lots import EngineConfig
    from finance_agent.native.portfolio.source import PortfolioData
    from finance_agent.native.portfolio.types import CostMethod
    from finance_agent.native.portfolio.valuation import InMemoryPrices
    from portfolio_view_support import act, px
    pts, day = [], D("2026-01-15")
    while day <= D("2026-10-12"):
        pts.append(px("i-one", day.isoformat(), 100 if day < D("2026-07-01") else 110))
        day += timedelta(days=1)
    acts = [act("d", "2026-01-15", "DEPOSIT", amount=1000, currency="EUR"),
            act("b", "2026-01-15", "BUY", instrument="i-one", quantity=10, unit_price=100, amount=1000, currency="EUR")]
    src.data["carol"] = PortfolioData(acts, EngineConfig("EUR", CostMethod.FIFO), InMemoryPrices(pts))
    d = get(c, f"/accounts/{ACC}/investment?period=ALL", C.InvestmentAccount)
    r = d["returns"]
    days = (D("2026-10-12") - D("2026-01-15")).days
    assert r["twr"] == pytest.approx(0.1, abs=1e-6) and r["source"] == "computed" and r["notes"] == []
    assert r["mwr_annualised"] == pytest.approx(1.1 ** (365 / days) - 1, abs=1e-5)
    assert r["twr_annualised"] == pytest.approx(1.1 ** (365 / days) - 1, abs=1e-5)
    assert d["positions"][0]["symbol"] == "i-one" and d["positions"][0]["value"] == 1100 and d["positions"][0]["gain"] == 100
    one_m = get(c, f"/accounts/{ACC}/investment?period=1M")["returns"]
    assert one_m["twr"] == pytest.approx(0.0, abs=1e-9)


def test_every_payload_validates_against_the_json_schema_of_the_contract(pf):
    jsonschema = pytest.importorskip("jsonschema")
    import json
    import os
    sch = json.load(open(os.path.join(os.path.dirname(__file__), "..", "..", "contract", "finance-read-v1", "schema.json"),
                         encoding="utf-8"))

    def check(name, body):
        jsonschema.validate(body, {"$defs": sch["$defs"], **sch["responses"][name]})

    c, *_ = pf
    for dim in ("asset", "type", "class", "currency", "region", "sector"):
        check("Allocation", get(c, f"/allocation?dimension={dim}"))
    for period in ("1D", "7D", "1M", "3M", "6M", "YTD", "1Y", "ALL"):
        check("InvestmentAccount", get(c, f"/accounts/{ACC}/investment?period={period}"))
        check("Movers", get(c, f"/movers?period={period}"))
        check("NetWorth", get(c, f"/net-worth?period={period}"))
    check("Accounts", get(c, "/accounts"))
    check("Attention", get(c, "/attention"))
    check("Overview", get(c, "/overview?period=1M"))
    check("Goals", get(c, "/goals"))
