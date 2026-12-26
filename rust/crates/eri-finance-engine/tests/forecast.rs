// SPDX-License-Identifier: MPL-2.0
mod common;
use common::*;
use eri_finance_engine::ExecCtx;
use eri_finance_engine::forecast::{self, ForecastParams};
use serde_json::{Value, json};

fn base() -> Value {
    json!({"seed": 3, "paths": 2000, "horizon_months": 120, "initial": 10000, "inflation": 0.02,
           "assets": single(0.06, 0.15), "contributions": {"monthly": 300}})
}

#[test]
fn same_seed_same_answer_other_seed_other_answer() {
    let a = result("forecast", base());
    let b = result("forecast", base());
    assert_eq!(a, b);
    let mut p = base();
    p["seed"] = json!(4);
    assert_ne!(a["terminal_real"], result("forecast", p)["terminal_real"]);
}

#[test]
fn thread_count_does_not_change_a_single_bit() {
    let p: ForecastParams = serde_json::from_value(base()).unwrap();
    let run = |threads: usize| {
        let pool = rayon::ThreadPoolBuilder::new()
            .num_threads(threads)
            .build()
            .unwrap();
        pool.install(|| {
            serde_json::to_string(&forecast::run(&p, &ExecCtx::unlimited()).unwrap()).unwrap()
        })
    };
    let one = run(1);
    assert_eq!(one, run(3));
    assert_eq!(one, run(8));
}

#[test]
fn zero_volatility_collapses_to_the_deterministic_projection() {
    let mut p = base();
    p["assets"] = single(0.06, 0.0);
    let mc = result("forecast", p.clone());
    let det = result("projection", p);
    let last = det["nominal"].as_array().unwrap().last().unwrap().clone();
    assert!(close(f(&mc["terminal_nominal"]["p50"]), f(&last), 2e-9));
    assert_eq!(mc["terminal_nominal"]["p5"], mc["terminal_nominal"]["p95"]);
}

#[test]
fn bands_start_at_the_initial_capital_and_widen() {
    let r = result("forecast", base());
    assert_eq!(f(&r["nominal"]["p5"][0]), 10000.0);
    assert_eq!(f(&r["nominal"]["p95"][0]), 10000.0);
    let w = |m: usize| f(&r["nominal"]["p95"][m]) - f(&r["nominal"]["p5"][m]);
    assert!(w(120) > w(60) && w(60) > w(12));
    assert!(
        f(&r["real"]["p50"][120]) < f(&r["nominal"]["p50"][120]),
        "inflation deflates"
    );
    assert_eq!(r["estimate"], true);
    assert!(
        r["disclaimer"]
            .as_str()
            .unwrap()
            .contains("not financial advice")
    );
}

#[test]
fn contributions_events_and_paid_in_are_consistent() {
    let mut p = base();
    p["contributions"] = json!({"monthly": 100, "growth_per_year": 0.1, "last_month": 24});
    p["events"] = json!([{"month": 6, "amount": 5000, "real": false}, {"month": 12, "amount": -1000, "real": false}]);
    let r = result("forecast", p);
    let paid = &r["cumulative_paid_in"];
    assert_eq!(f(&paid[0]), 10000.0);
    // 12 months of 100, then +5000
    assert!(close(f(&paid[12]), 10000.0 + 1200.0 + 5000.0, 1e-12));
    // year 2: 110 a month; none after month 24
    assert!(close(
        f(&paid[24]),
        10000.0 + 1200.0 + 1320.0 + 5000.0,
        1e-12
    ));
    assert_eq!(paid[120], paid[24]);
    assert!(close(f(&r["cumulative_withdrawals"][120]), 1000.0, 1e-12));
}

#[test]
fn ruin_probability_follows_the_withdrawals() {
    let mk = |monthly: f64| {
        let mut p = base();
        p["contributions"] = json!({"monthly": 0});
        p["withdrawals"] = json!({"monthly": monthly, "indexed": false});
        p["assets"] = single(0.05, 0.12);
        p["horizon_months"] = json!(240);
        result("forecast", p)
    };
    let none = mk(0.0);
    assert!(none["ruin"].is_null() || f(&none["ruin"]["probability"]) == 0.0);
    let safe = mk(20.0);
    assert!(f(&safe["ruin"]["probability"]) == 0.0);
    let hard = mk(2000.0);
    assert!(f(&hard["ruin"]["probability"]) > 0.99);
    let by_year = hard["ruin"]["cumulative_by_year"].as_array().unwrap();
    assert!(by_year.windows(2).all(|w| f(&w[0]) <= f(&w[1])));
    assert_eq!(by_year.len(), 20);
    let mid = mk(55.0);
    let p = f(&mid["ruin"]["probability"]);
    assert!(p > 0.0 && p < 1.0, "{p}");
}

#[test]
fn withdrawals_are_indexed_to_inflation_by_default() {
    let mut p = base();
    p["contributions"] = json!({"monthly": 0});
    p["assets"] = single(0.0, 0.0);
    p["inflation"] = json!(0.1);
    p["initial"] = json!(1_000_000);
    p["withdrawals"] = json!({"monthly": 1000});
    let r = result("projection", p);
    // year 12 withdrawal is 1000 * 1.1^(119/12)
    let spent = 1_000_000.0 - f(r["nominal"].as_array().unwrap().last().unwrap());
    assert!(
        spent > 120.0 * 1000.0 * 1.5,
        "indexed spending grows: {spent}"
    );
}

#[test]
fn bootstrap_of_a_constant_history_is_deterministic() {
    let p = json!({"seed": 1, "paths": 200, "horizon_months": 36, "initial": 1000,
        "assets": single(0.0, 0.0),
        "returns": {"kind": "bootstrap", "history": [[0.01], [0.01], [0.01]], "block_months": 3}});
    let r = result("forecast", p);
    let want = 1000.0 * 1.01f64.powi(36);
    assert!(close(f(&r["terminal_nominal"]["p5"]), want, 1e-12));
    assert_eq!(r["assumptions"]["model"], "bootstrap");
}

#[test]
fn bootstrap_resamples_whole_months_so_correlation_survives() {
    // history: asset a and b always move together (up 5% or down 5%)
    let hist: Vec<Value> = (0..24)
        .map(|i| {
            if i % 2 == 0 {
                json!([0.05, 0.05])
            } else {
                json!([-0.05, -0.05])
            }
        })
        .collect();
    let p = json!({"seed": 9, "paths": 400, "horizon_months": 12, "initial": 1000, "rebalance": "none",
        "assets": [{"name":"a","expected_return":0.0,"volatility":0.0,"weight":0.5},{"name":"b","expected_return":0.0,"volatility":0.0,"weight":0.5}],
        "returns": {"kind":"bootstrap","history":hist}});
    let r = result("forecast", p);
    // perfectly co-moving halves: the portfolio swings like one asset, so the spread is that of a single asset
    let single_p = json!({"seed": 9, "paths": 400, "horizon_months": 12, "initial": 1000, "assets": single(0.0, 0.0),
        "returns": {"kind":"bootstrap","history": (0..24).map(|i| if i % 2 == 0 { json!([0.05]) } else { json!([-0.05]) }).collect::<Vec<_>>()}});
    let s = result("forecast", single_p);
    assert!(close(
        f(&r["terminal_nominal"]["p95"]),
        f(&s["terminal_nominal"]["p95"]),
        1e-12
    ));
}

#[test]
fn correlation_widens_the_spread_and_bad_matrices_are_refused() {
    let mk = |rho: f64| {
        json!({"seed": 5, "paths": 4000, "horizon_months": 120, "initial": 10000, "rebalance": "monthly",
            "assets": [{"name":"a","expected_return":0.07,"volatility":0.2,"weight":0.5},{"name":"b","expected_return":0.07,"volatility":0.2,"weight":0.5}],
            "correlation": [[1.0, rho],[rho, 1.0]]})
    };
    let spread = |rho: f64| {
        let r = result("forecast", mk(rho));
        f(&r["terminal_real"]["p95"]) - f(&r["terminal_real"]["p5"])
    };
    assert!(spread(0.95) > spread(0.0) * 1.2);
    assert!(spread(0.0) > spread(-0.9));
    // not positive semi-definite
    let bad = json!({"seed": 5, "paths": 200, "horizon_months": 12, "initial": 1,
        "assets": [{"name":"a","expected_return":0.0,"volatility":0.1,"weight":1},{"name":"b","expected_return":0.0,"volatility":0.1,"weight":1},{"name":"c","expected_return":0.0,"volatility":0.1,"weight":1}],
        "correlation": [[1,0.9,-0.9],[0.9,1,0.9],[-0.9,0.9,1]]});
    assert_eq!(error_code("forecast", bad), "bad_correlation");
    let mut asym = mk(0.3);
    asym["correlation"] = json!([[1.0, 0.3], [0.2, 1.0]]);
    assert_eq!(error_code("forecast", asym), "invalid_input");
    let mut diag = mk(0.3);
    diag["correlation"] = json!([[1.1, 0.3], [0.3, 1.0]]);
    assert_eq!(error_code("forecast", diag), "invalid_input");
}

#[test]
fn rebalancing_changes_the_result_but_not_the_validity() {
    let mk = |rb: &str| {
        let mut p = json!({"seed": 5, "paths": 1000, "horizon_months": 120, "initial": 10000, "rebalance": rb,
            "assets": [{"name":"a","expected_return":0.10,"volatility":0.25,"weight":0.5},{"name":"b","expected_return":0.02,"volatility":0.05,"weight":0.5}]});
        p["contributions"] = json!({"monthly": 200});
        result("forecast", p)
    };
    let (none, ann) = (mk("none"), mk("annual"));
    assert_ne!(
        none["terminal_nominal"]["p50"],
        ann["terminal_nominal"]["p50"]
    );
    assert!(f(&none["terminal_nominal"]["p50"]) > 0.0);
}

#[test]
fn whatif_uses_common_random_numbers() {
    let a = base();
    // identical scenarios: the paired difference is exactly zero
    let same = result("whatif", json!({"base": a, "variant": a}));
    assert_eq!(f(&same["delta"]["paired"]["mean_difference"]), 0.0);
    assert_eq!(f(&same["delta"]["paired"]["standard_error"]), 0.0);
    assert_eq!(f(&same["delta"]["terminal_real"]["p50"]), 0.0);
    // 100 more a month: strictly better on every path, with a tiny standard error
    let mut b = base();
    b["contributions"] = json!({"monthly": 400});
    let r = result("whatif", json!({"base": a, "variant": b}));
    let d = &r["delta"]["paired"];
    assert_eq!(f(&d["probability_variant_better"]), 1.0);
    assert!(f(&d["mean_difference"]) > 10_000.0);
    // the unpaired spread of the terminal value is far larger than the paired standard error
    let unpaired = f(&r["base"]["terminal_real"]["p75"]) - f(&r["base"]["terminal_real"]["p25"]);
    assert!(f(&d["standard_error"]) * 20.0 < unpaired);
    // mismatched seeds are refused
    let mut c = base();
    c["seed"] = json!(99);
    assert_eq!(
        error_code("whatif", json!({"base": a, "variant": c})),
        "whatif_mismatch"
    );
}

#[test]
fn whatif_shares_shocks_by_asset_name_between_different_universes() {
    let a = json!({"seed": 2, "paths": 500, "horizon_months": 60, "initial": 1000,
        "assets": [{"name":"world","expected_return":0.06,"volatility":0.15}]});
    let b = json!({"seed": 2, "paths": 500, "horizon_months": 60, "initial": 1000,
        "assets": [{"name":"bonds","expected_return":0.02,"volatility":0.04,"weight":0.5},{"name":"world","expected_return":0.06,"volatility":0.15,"weight":0.5}],
        "rebalance": "none"});
    let r = result("whatif", json!({"base": a, "variant": b}));
    assert!(f(&r["delta"]["paired"]["standard_error"]).is_finite());
    // the base alone, run by itself, gives the same numbers as inside the what-if
    let alone = result("forecast", a);
    assert_eq!(alone["terminal_real"], r["base"]["terminal_real"]);
}

#[test]
fn fire_scenario_and_sequence_risk() {
    let r = result(
        "fire",
        json!({"portfolio": 100000, "annual_savings": 15000, "annual_spend": 30000, "real_return": 0.04,
            "retirement": {"assets": single(0.06, 0.16), "inflation": 0.02, "years": 30, "paths": 2000, "seed": 3,
                           "stress": {"years": 2, "annual_return": -0.30}}}),
    );
    let d = &r["deterministic"];
    assert!(close(f(&d["target"]), 30000.0 / 0.035, 1e-12));
    let years = d["years"].as_u64().unwrap();
    assert!(years > 5 && years < 40);
    let frac = f(&d["years_fractional"]);
    assert!(frac > (years - 1) as f64 && frac <= years as f64);
    let ret = &r["retirement"];
    let ok = f(&ret["success_probability"]);
    assert!(ok > 0.0 && ok <= 1.0);
    assert!(close(
        ok + f(&ret["sequence_risk"]["monte_carlo_failure_probability"]),
        1.0,
        1e-12
    ));
    // at 3.5% the constant-return path survives while some random paths fail: that gap is the sequence risk
    assert_eq!(ret["sequence_risk"]["average_path_survives"], true);
    let stress = &ret["sequence_risk"]["stress"];
    assert!(stress["survives"].is_boolean());
}

#[test]
fn deadline_stops_a_long_run() {
    let p: ForecastParams =
        serde_json::from_value(json!({"seed": 1, "paths": 90000, "horizon_months": 240,
        "initial": 1, "assets": single(0.05, 0.1)}))
        .unwrap();
    let ctx = ExecCtx::new(Some(std::time::Instant::now()));
    let e = forecast::run(&p, &ctx).unwrap_err();
    assert_eq!(e.code, "timeout");
}
