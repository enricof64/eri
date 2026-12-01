# SPDX-License-Identifier: AGPL-3.0-only
from datetime import date

from finance_agent import portfolio, scenari


def test_pac_zero_return_is_just_the_sum():
    rows = scenari.pac(1000, 100, 2, 0.0)
    assert round(rows[-1]["valore"], 6) == 1000 + 100 * 24
    assert rows[-1]["versato"] == 3400


def test_pac_costs_and_inflation_reduce_value():
    a = scenari.pac(0, 500, 20, 0.06)[-1]
    b = scenari.pac(0, 500, 20, 0.06, costi=0.01)[-1]
    c = scenari.pac(0, 500, 20, 0.06, inflazione=0.02)[-1]
    assert b["valore"] < a["valore"] and c["reale"] < c["valore"]
    assert 220000 < a["valore"] < 235000                   # ≈ 500 €/m, 6%, 20y


def test_fire_years():
    r = scenari.fire(100000, 20000, 30000, 0.04, 0.04)
    assert r["obiettivo"] == 750000 and 15 <= r["anni"] <= 20
    assert scenari.fire(0, 0, 30000, 0.0)["anni"] is None


def test_rebalance_with_and_without_sales():
    rows = {r["classe"]: r for r in scenari.ribilancia({"Equity": 80, "Bond": 20}, {"Equity": 60, "Bond": 40})}
    assert round(rows["Equity"]["operazione"]) == -20 and round(rows["Bond"]["operazione"]) == 20
    rows = {r["classe"]: r for r in scenari.ribilancia({"Equity": 80, "Bond": 20}, {"Equity": 60, "Bond": 40},
                                                       nuovo=10, solo_acquisti=True)}
    assert rows["Equity"]["operazione"] == 0 and rows["Bond"]["operazione"] == 10


def test_xirr_matches_a_known_case():
    r = portfolio.xirr([(date(2020, 1, 1), -1000), (date(2021, 1, 1), 1100)])
    assert abs(r - 0.0997) < 0.002                          # 366-day year
    assert portfolio.xirr([(date(2020, 1, 1), -1000)]) is None
    assert portfolio.xirr([(date(2020, 1, 1), 1000), (date(2021, 1, 1), 1000)]) is None


def test_concentration_and_wrappers():
    c = portfolio.concentration([50, 30, 20])
    assert round(c["top1"], 2) == 0.5 and round(c["hhi"], 2) == 0.38
    assert portfolio.wrapper({"name": "Broker PEA", "accountType": "SECURITIES"}) == "PEA"
    assert portfolio.wrapper({"name": "Assurance Vie X"}) == "Assurance-vie"
    assert portfolio.wrapper({"name": "Conto", "accountType": "CASH"}) == "Conto corrente / liquidità"
