# SPDX-License-Identifier: MPL-2.0
"""Numbers checked by hand."""
import math

import pytest

from finance_agent.market import analytics as an


def test_basic_stats():
    r = an.returns([100, 110, 99])
    assert r == pytest.approx([0.1, -0.1])
    assert an.stdev([1, 2, 3, 4]) == pytest.approx(math.sqrt(5 / 3))
    assert an.total_return([100, 150]) == pytest.approx(0.5)
    # 100 -> 121 in exactly two (365.25-day) years = 10%/yr
    assert an.cagr([100, 121], "2024-01-01", "2026-01-01") == pytest.approx(0.1, abs=1e-3)
    assert an.ann_vol([0.01, -0.01, 0.01, -0.01], 252) == pytest.approx(an.stdev([0.01, -0.01, 0.01, -0.01]) * math.sqrt(252))


def test_max_drawdown_and_recovery():
    d = an.max_drawdown([100, 120, 90, 100, 130], list("abcde"))
    assert d["drawdown"] == pytest.approx(-0.25) and (d["peak"], d["trough"], d["recovered"]) == ("b", "c", "e")
    d = an.max_drawdown([100, 120, 90, 100], list("abcd"))
    assert d["recovered"] is None
    assert an.max_drawdown([1, 2, 3], list("abc"))["drawdown"] == 0


def test_beta_correlation_covariance():
    b = [0.01, -0.02, 0.03, -0.01, 0.02]
    assert an.beta([2 * x for x in b], b) == pytest.approx(2.0)
    assert an.correlation([2 * x for x in b], b) == pytest.approx(1.0)
    assert an.correlation([-x for x in b], b) == pytest.approx(-1.0)
    assert an.correlation([0, 0, 0], [1, 2, 3]) is None
    assert an.beta([1, 2, 3], [0, 0, 0]) is None


def test_quantile_var_cvar():
    rets = [i / 100 for i in range(-10, 10)]            # -10% .. +9%
    assert an.quantile([1, 2, 3, 4], 0.5) == pytest.approx(2.5)
    # 5% quantile of 20 evenly spaced points: position 0.95 -> -0.10 + 0.95*0.01
    assert an.hist_var(rets, 0.95) == pytest.approx(0.0905)
    assert an.hist_cvar(rets, 0.95) == pytest.approx(0.10)            # tail = only the worst point
    assert an.hist_var([0.01, 0.02], 0.95) == 0.0                     # no loss in sample
    assert an.rolling_sum_returns([0.1, 0.1, -0.5], 2) == pytest.approx([0.21, -0.45])


def test_sharpe_and_sortino():
    r = [0.01, 0.03, -0.01, 0.02]
    s = an.sharpe(r, 0.0, 12)
    assert s == pytest.approx(an.mean(r) / an.stdev(r) * math.sqrt(12))
    assert an.sharpe([0.01] * 5, 0, 12) is None                         # zero vol
    so = an.sortino(r, 0.0, 12)
    assert so == pytest.approx(an.mean(r) / math.sqrt(0.01 ** 2 / 4) * math.sqrt(12))
    assert an.sortino([0.01, 0.02], 0, 12) is None                      # no downside


def test_align_convert_window():
    d, a = an.align({"x": {"2026-01-01": 1, "2026-01-02": 2, "2026-01-03": 3}, "y": {"2026-01-02": 5, "2026-01-03": 6, "2026-01-04": 7}})
    assert d == ["2026-01-02", "2026-01-03"] and a["x"] == [2, 3] and a["y"] == [5, 6]
    assert an.align({}) == ([], {})
    out = an.convert({"2026-01-05": 100, "2026-01-01": 10}, {"2026-01-03": 0.5, "2026-01-06": 1.0})
    assert out == {"2026-01-05": 50.0}                                 # 01-01 has no fx yet: dropped
    s = {"2008-09-15": 100.0, "2008-12-01": 70.0, "2009-03-09": 60.0, "2009-04-01": 80.0}
    assert an.window(s, "2008-09-12", "2009-03-09") == (100.0, 60.0, "2008-09-15", "2009-03-09")
    assert an.window({"2010-01-04": 1.0, "2010-02-01": 2.0}, "2008-09-12", "2009-03-09") is None   # does not cover


def test_portfolio_returns_constant_weights():
    r = an.portfolio_returns({"a": [0.10, 0.0], "b": [-0.10, 0.2]}, {"a": 0.5, "b": 0.5})
    assert r == pytest.approx([0.0, 0.1])
    # unknown symbols ignored, remaining weights renormalised
    assert an.portfolio_returns({"a": [0.1]}, {"a": 0.2, "zz": 0.8}) == pytest.approx([0.1])
    assert an.series_from_returns([0.1, -0.1], 100) == pytest.approx([100, 110, 99])


def test_stress_scenario_uses_the_stand_in_of_the_holdings_own_class_and_never_an_equity_index_for_bonds():
    prices = {"A": {"2020-02-19": 100.0, "2020-03-23": 70.0},
              "B": {"2021-01-04": 10.0, "2021-02-01": 11.0},          # B did not exist in 2020
              "C": {"2021-01-04": 50.0, "2021-02-01": 51.0}}          # neither did C
    equity = {"2020-02-19": 3000.0, "2020-03-23": 2250.0}               # -25%
    bond = {"2020-02-19": 100.0, "2020-03-23": 98.0}                    # -2%
    proxies = {"equity": equity, "bond": bond}
    w = {"A": 0.5, "B": 0.3, "C": 0.2}
    r = an.stress_scenario(prices, w, "2020-02-19", "2020-03-23", proxies, {"A": "equity", "B": "equity", "C": "bond"})
    assert r["return"] == pytest.approx(0.5 * -0.30 + 0.3 * -0.25 + 0.2 * -0.02)
    assert r["proxied"] == ["B", "C"] and r["proxy_class"] == {"B": "equity", "C": "bond"} and r["coverage"] == pytest.approx(1.0)
    # an unclassified holding, or a class with no stand-in, is NOT stressed (and not given an equity number); weights renormalise over the rest
    r = an.stress_scenario(prices, w, "2020-02-19", "2020-03-23", proxies, {"A": "equity", "B": None, "C": "crypto"})
    assert r["missing"] == ["B", "C"] and r["return"] == pytest.approx(-0.30) and r["coverage"] == pytest.approx(0.5)
    r = an.stress_scenario(prices, w, "2020-02-19", "2020-03-23", None, None)
    assert r["missing"] == ["B", "C"] and r["return"] == pytest.approx(-0.30)
    # money market: assumed unchanged
    r = an.stress_scenario(prices, {"A": 0.5, "B": 0.5}, "2020-02-19", "2020-03-23", {"money_market": an.FLAT}, {"A": "equity", "B": "money_market"})
    assert r["return"] == pytest.approx(0.5 * -0.30) and r["proxied"] == ["B"]
    r = an.stress_scenario({}, {"A": 1.0}, "2020-02-19", "2020-03-23", None)
    assert r["return"] is None


def test_asset_class_comes_from_the_labels_and_the_first_specific_label_wins():
    assert an.classify_asset("", "", "Euro Government Bond 1-3y UCITS ETF") == "bond"
    assert an.classify_asset("Equity", "", "Global Aggregate Bond") == "equity"     # an explicit class beats the name
    assert an.classify_asset("", "", "Euro Money Market Fund") == "money_market"
    assert an.classify_asset("", "", "MSCI World UCITS ETF") == "equity"
    assert an.classify_asset("", "", "Physical Gold ETC") == "commodity"
    assert an.classify_asset("", "", "Bitcoin ETP") == "crypto"
    assert an.classify_asset("", "", "Listed Real Estate Index Fund") == "real_estate"
    assert an.classify_asset("", "", "Mystery Fund") is None
    assert set(an.STAND_INS) == {"equity", "bond", "money_market", "real_estate", "commodity", "crypto"}


def test_shock_grid_by_asset_class():
    g = an.shock_grid({"Equity": 70000, "Fixed Income": 20000, "Cash": 10000}, [-0.3], [1.0], duration=5)
    assert len(g) == 1
    assert g[0]["pnl"] == pytest.approx(70000 * -0.3 + 20000 * -0.05)   # -21000 - 1000
    assert g[0]["pct_of_total"] == pytest.approx(-0.22)
    g = an.shock_grid({"Equity": 100}, [0.0], [-1.0], duration=5)[0]
    assert g["pnl"] == 0


def test_monte_carlo_deterministic_limit_and_seed():
    # sigma 0, no inflation/cost: exact compounding of monthly contributions at start of month
    r = an.monte_carlo(1000, 100, 2, 0.12, 0.0, goal=3000, paths=500)
    g = 1.12 ** (1 / 12)
    v = 1000.0
    for _ in range(24):
        v = (v + 100) * g
    assert r["percentiles"][50] == pytest.approx(v, rel=1e-6) and r["probability"] == 1.0
    assert r["paid_in"] == pytest.approx(1000 + 2400)
    # goal above the certain outcome: never reached
    assert an.monte_carlo(1000, 100, 2, 0.12, 0.0, goal=v * 1.01, paths=500)["probability"] == 0.0
    # same seed same answer; other seed differs
    a = an.monte_carlo(1000, 100, 10, 0.07, 0.15, 5000, paths=1000, seed=7)
    assert a == an.monte_carlo(1000, 100, 10, 0.07, 0.15, 5000, paths=1000, seed=7)
    assert a["percentiles"][50] != an.monte_carlo(1000, 100, 10, 0.07, 0.15, 5000, paths=1000, seed=8)["percentiles"][50]
    # mean of terminal values ~ deterministic expectation (lognormal with E[growth]=1+mu)
    big = an.monte_carlo(1000, 0, 10, 0.07, 0.15, 1, paths=4000, seed=1)
    assert big["percentiles"][50] < 1000 * 1.07 ** 10                # median below mean
    # inflation deflates; costs reduce
    assert an.monte_carlo(1000, 0, 5, 0.05, 0.0, 1, inflation=0.05, paths=500)["percentiles"][50] == pytest.approx(1000, rel=1e-6)
    assert an.monte_carlo(1000, 0, 5, 0.05, 0.0, 1, cost=0.01, paths=500)["percentiles"][50] == pytest.approx(1000 * 1.04 ** 5, rel=1e-6)


def test_overlap_lower_bound():
    a = [{"name": "Apple", "weight_pct": 5.0, "isin": "US0378331005"}, {"name": "X", "weight_pct": 2.0}]
    b = [{"name": "Apple Inc", "weight_pct": 3.0, "isin": "US0378331005"}, {"name": "x", "weight_pct": 4.0}]
    o = an.overlap(a, b)
    assert o["overlap_pct"] == pytest.approx(3.0 + 2.0) and len(o["common"]) == 2


def test_monte_carlo_from_history_matches_the_intended_cagr_not_a_second_drag():
    cagr, sigma, years = 0.058, 0.15, 10
    mu = an.arithmetic_from_cagr(cagr, sigma)
    assert mu == pytest.approx(1.058 * math.exp(0.01125) - 1) and mu > cagr
    # closed form of the model: the median path grows at (1+mu) * exp(-sigma^2/2) = 1 + cagr
    assert (1 + mu) * math.exp(-0.5 * sigma ** 2) == pytest.approx(1 + cagr)
    ok = an.monte_carlo(100000, 0, years, mu, sigma, 1, paths=4000, seed=11)["percentiles"][50]
    assert ok == pytest.approx(100000 * (1 + cagr) ** years, rel=0.05)                        # seeded: the simulated median sits on the intended CAGR
    old = an.monte_carlo(100000, 0, years, cagr, sigma, 1, paths=4000, seed=11)["percentiles"][50]
    assert old / ok == pytest.approx(math.exp(-0.5 * sigma ** 2 * years), rel=0.05)           # feeding the CAGR straight in pays the drag twice (about -11% at 10 years)
    assert an.arithmetic_from_cagr(0.05, 0.0) == pytest.approx(0.05)                          # no volatility: nothing to convert
