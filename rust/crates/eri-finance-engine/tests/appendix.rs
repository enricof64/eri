// SPDX-License-Identifier: MPL-2.0
//! The goal ETA and the debt payoff of the cash-flow appendix (docs/dev/eri-finance-cashflow.md A.1, A.2): both ops held to the Python reference through the shared
//! golden file (every field, to the cent, and the requests both sides must refuse), plus the figures of the reference calculation of A.2 and the invariants
//! (a zero rate is the sum of the contributions, the baseline is independent of the extra). Invented data only.
mod common;
use common::*;
use serde_json::{Value, json};

fn golden(kind: &str) -> Vec<Value> {
    let p = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../../shared/finance-match-golden/cases.jsonl"
    );
    std::fs::read_to_string(p)
        .expect("golden file")
        .lines()
        .map(|l| serde_json::from_str::<Value>(l).unwrap())
        .filter(|c| c["kind"] == kind)
        .collect()
}

fn held(kind: &str, at_least: usize) {
    let cases = golden(kind);
    assert!(cases.len() >= at_least, "the {kind} golden cases are there");
    for c in cases {
        let params = c["request"]["params"].clone();
        if c["expect"]["error"] == true {
            let (ok, v) = call(kind, params);
            assert!(!ok, "{} should be refused: {v}", c["name"]);
            continue;
        }
        assert_eq!(result(kind, params), c["expect"], "{}", c["name"]);
    }
}

#[test]
fn the_goal_eta_matches_the_python_reference_to_the_cent() {
    held("cf_goal_eta", 20);
}

#[test]
fn the_debt_payoff_matches_the_python_reference_to_the_cent() {
    held("cf_debt_payoff", 25);
}

fn three() -> Value {
    json!([{"id": "shop", "balance_cents": 80000, "apr_bp": 600, "min_payment_cents": 2500},
           {"id": "card", "balance_cents": 250000, "apr_bp": 2200, "min_payment_cents": 6000},
           {"id": "loan", "balance_cents": 600000, "apr_bp": 400, "min_payment_cents": 12000}])
}

#[test]
fn the_reference_calculation_of_the_spec_comes_out() {
    let run = |strategy: &str| {
        result(
            "cf_debt_payoff",
            json!({"start": "2027-01", "debts": three(), "strategy": strategy, "extra_cents": 10000}),
        )
    };
    let s = run("snowball");
    assert_eq!(s["totals"]["months"], 35);
    assert_eq!(s["totals"]["interest_cents"], 111_729);
    let a = run("avalanche");
    assert_eq!(a["totals"]["months"], 34);
    assert_eq!(a["totals"]["interest_cents"], 96_779);
    assert_eq!(a["baseline"]["months"], 80);
    assert_eq!(a["baseline"]["interest_cents"], 291_582);
    assert_eq!(a["months_saved"], 46);
}

#[test]
fn the_baseline_does_not_depend_on_the_extra() {
    let one = result(
        "cf_debt_payoff",
        json!({"start": "2027-01", "debts": three(), "extra_cents": 0}),
    );
    let two = result(
        "cf_debt_payoff",
        json!({"start": "2027-01", "debts": three(), "extra_cents": 50000}),
    );
    assert_eq!(one["baseline"], two["baseline"]);
}

#[test]
fn a_zero_rate_goal_is_the_sum_of_the_contributions() {
    let r = result(
        "cf_goal_eta",
        json!({"today": "2027-01-10", "target_cents": 999_999_999, "current_cents": 1234, "contribution_cents": 777,
               "paydays": ["2027-01-10", "2027-02-10", "2027-03-10"]}),
    );
    assert_eq!(r["final_cents"], 1234 + 3 * 777);
    assert!(r["eta"].is_null());
}

#[test]
fn limits_and_codes() {
    let many: Vec<String> = (0..2001).map(|_| "2027-02-01".to_string()).collect();
    assert_eq!(
        error_code(
            "cf_goal_eta",
            json!({"today": "2027-01-10", "target_cents": 5, "paydays": many})
        ),
        "limit_exceeded"
    );
    assert_eq!(
        error_code(
            "cf_goal_eta",
            json!({"today": "2027-01-10", "target_cents": 0})
        ),
        "invalid_input"
    );
    assert_eq!(
        error_code("cf_debt_payoff", json!({"start": "2027-01", "debts": []})),
        "invalid_input"
    );
    assert!(eri_finance_engine::api::OPS.contains(&"cf_goal_eta"));
    assert!(eri_finance_engine::api::OPS.contains(&"cf_debt_payoff"));
}
