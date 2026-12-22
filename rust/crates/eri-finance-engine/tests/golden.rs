// SPDX-License-Identifier: MPL-2.0
//! Numbers produced by the finance agent's Python `pac`, `fire` and
//! `monte_carlo` (shared/finance-engine-golden/gen.py), held against the engine.
mod common;
use common::*;
use serde_json::{Value, json};

fn cases() -> Value {
    let p = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../../shared/finance-engine-golden/cases.json"
    );
    serde_json::from_str(&std::fs::read_to_string(p).expect("golden file")).unwrap()
}

#[test]
fn pac_matches_python_exactly() {
    for case in cases()["pac"].as_array().unwrap() {
        let i = &case["in"];
        let years = i["years"].as_u64().unwrap();
        let r = result(
            "projection",
            json!({
                "horizon_months": years * 12, "initial": i["capital"], "inflation": i["inflation"],
                "assets": [{"name": "x", "expected_return": i["rate"], "volatility": 0.0, "cost": i["cost"]}],
                "contributions": {"monthly": i["monthly"], "growth_per_year": i["growth"], "timing": "end"}
            }),
        );
        let rows = case["rows"].as_array().unwrap();
        let mine = r["years"].as_array().unwrap();
        assert_eq!(rows.len(), mine.len());
        for (a, b) in rows.iter().zip(mine) {
            assert!(
                close(f(&a["versato"]), f(&b["paid_in"]), 1e-9),
                "paid_in {a} {b}"
            );
            assert!(
                close(f(&a["valore"]), f(&b["nominal"]), 1e-9),
                "nominal {a} {b}"
            );
            assert!(close(f(&a["reale"]), f(&b["real"]), 1e-9), "real {a} {b}");
            assert!(
                close(f(&a["guadagno"]), f(&b["gain"]), 1e-8),
                "gain {a} {b}"
            );
            assert!(close(f(&a["rata"]), f(&b["monthly_contribution"]), 1e-12));
        }
    }
}

#[test]
fn fire_matches_python_exactly() {
    for case in cases()["fire"].as_array().unwrap() {
        let i = &case["in"];
        let r = result(
            "fire",
            json!({"portfolio": i["portfolio"], "annual_savings": i["savings"], "annual_spend": i["spend"],
                   "real_return": i["real_return"], "withdrawal_rate": i["rate"]}),
        );
        let d = &r["deterministic"];
        assert!(close(f(&case["target"]), f(&d["target"]), 1e-12));
        assert_eq!(case["years"], d["years"], "years for {i}");
        assert!(close(f(&case["final"]), f(&d["final_value"]), 1e-9));
        let (pa, pb) = (
            case["path"].as_array().unwrap(),
            d["path"].as_array().unwrap(),
        );
        assert_eq!(pa.len(), pb.len());
        for (a, b) in pa.iter().zip(pb) {
            assert!(close(f(a), f(b), 1e-9));
        }
    }
}

fn mc_params(i: &Value, paths: u64, seed: u64) -> Value {
    json!({
        "seed": seed, "paths": paths, "horizon_months": i["years"].as_u64().unwrap() * 12,
        "initial": i["initial"], "inflation": i["inflation"], "target": i["goal"],
        "assets": [{"name": "x", "expected_return": i["mu"], "volatility": i["sigma"], "cost": i["cost"]}],
        "contributions": {"monthly": i["monthly"], "growth_per_year": i["contribution_growth"], "timing": "start"}
    })
}

#[test]
fn monte_carlo_zero_volatility_matches_python_exactly() {
    for case in cases()["mc_zero_vol"].as_array().unwrap() {
        let i = &case["in"];
        let r = result("forecast", mc_params(i, 200, 1));
        assert!(
            close(
                f(&case["probability"]),
                f(&r["target"]["probability_at_end"]),
                1e-12
            ),
            "probability"
        );
        for (k, v) in case["percentiles"].as_object().unwrap() {
            let mine = f(&r["terminal_real"][format!("p{k}")]);
            assert!(close(f(v), mine, 1e-9), "p{k}: python {v} rust {mine}");
        }
        // every path is identical: all percentiles collapse
        assert_eq!(r["terminal_real"]["p5"], r["terminal_real"]["p95"]);
        let mine = r["yearly_real"].as_array().unwrap();
        for (y, v) in case["yearly"].as_object().unwrap() {
            let row = &mine[y.parse::<usize>().unwrap() - 1];
            for (k, key) in ["p10", "p50", "p90"].iter().enumerate() {
                assert!(close(f(&v[k]), f(&row[*key]), 1e-9), "year {y} {key}");
            }
        }
    }
}

#[test]
fn monte_carlo_with_volatility_agrees_within_stated_tolerance() {
    for case in cases()["mc_stat"].as_array().unwrap() {
        let i = &case["in"];
        let n = f(&case["paths"]);
        let r = result(
            "forecast",
            mc_params(i, case["paths"].as_u64().unwrap(), 11),
        );
        let (p_py, p_rs) = (
            f(&case["probability"]),
            f(&r["target"]["probability_at_end"]),
        );
        let se = (2.0 * p_py * (1.0 - p_py) / n).sqrt();
        assert!(
            (p_py - p_rs).abs() <= f(&case["prob_se_mult"]) * se,
            "probability python {p_py} rust {p_rs} (se {se})"
        );
        for (k, tol) in case["rel_tol"].as_object().unwrap() {
            let (a, b) = (
                f(&case["percentiles"][k]),
                f(&r["terminal_real"][format!("p{k}")]),
            );
            assert!(
                close(a, b, f(tol)),
                "p{k}: python {a} rust {b} tolerance {tol}"
            );
        }
    }
}

/// Closed form, no sampling: with one log-normal asset and no flows the median
/// of the terminal value is `initial * exp(N * m_log)`.
#[test]
fn median_matches_the_closed_form() {
    let (mu, sigma, years) = (0.07, 0.18, 10u64);
    let r = result(
        "forecast",
        json!({"seed": 5, "paths": 40000, "horizon_months": years * 12, "initial": 1000, "assets": single(mu, sigma)}),
    );
    let m_log = ((1.0f64 + mu).ln() - 0.5 * sigma * sigma) / 12.0;
    let median = 1000.0 * (m_log * (years * 12) as f64).exp();
    assert!(
        close(f(&r["terminal_nominal"]["p50"]), median, 0.02),
        "{} vs {median}",
        r["terminal_nominal"]["p50"]
    );
    // and the mean is the arithmetic expectation (1 + mu)^years
    let mean = 1000.0 * (1.0f64 + mu).powi(years as i32);
    assert!(close(f(&r["terminal_nominal"]["mean"]), mean, 0.02));
}
