// SPDX-License-Identifier: MPL-2.0
//! The cash forecast `cf_forecast` (docs/dev/eri-finance-cashflow.md 9, 10.3, 10.9, 19): the deterministic core held to the Python reference through the shared
//! golden file, and the seeded bands held to the invariants of the spec (same seed same bytes at any thread count, ordered percentiles, a collapse to the
//! deterministic line when nothing is uncertain, limits, per-pool results). Invented data only.
mod common;
use common::*;
use eri_finance_engine::ExecCtx;
use eri_finance_engine::cashflow::{self, Params};
use serde_json::{Value, json};

fn golden() -> Vec<Value> {
    let p = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../../shared/finance-match-golden/cases.jsonl"
    );
    std::fs::read_to_string(p)
        .expect("golden file")
        .lines()
        .map(|l| serde_json::from_str::<Value>(l).unwrap())
        .filter(|c| c["kind"] == "cf_forecast")
        .collect()
}

#[test]
fn the_deterministic_line_matches_the_python_reference_to_the_cent() {
    let cases = golden();
    assert!(cases.len() >= 15, "the golden cases are there");
    for c in cases {
        let params = c["request"]["params"].clone();
        if c["expect"]["error"] == true {
            let (ok, v) = call("cf_forecast", params);
            assert!(!ok, "{} should be refused: {v}", c["name"]);
            continue;
        }
        let got = result("cf_forecast", params);
        assert_eq!(got, c["expect"], "{}", c["name"]);
    }
}

#[allow(clippy::too_many_arguments)]
fn item(id: &str, kind: &str, a: &str, b: &str, low: i64, exp: i64, high: i64, p: f64) -> Value {
    json!({"id": id, "kind": kind, "window": [a, b], "low_cents": low, "expected_cents": exp, "high_cents": high, "p": p})
}

fn noisy() -> Value {
    json!({"today": "2027-01-10", "horizon_days": 60, "seed": 11, "paths": 1500, "start_balance_cents": 150000, "buffer_cents": 60000,
           "items": [item("salary", "income", "2027-01-25", "2027-01-29", 230000, 240000, 245000, 0.95),
                     item("rent", "bill", "2027-02-01", "2027-02-03", 90000, 90000, 90000, 1.0),
                     item("insurance", "bill", "2027-02-10", "2027-02-28", 40000, 52000, 66000, 0.7)],
           "variable": {"daily_history_cents": [0, 1200, 300, 4500, 800, 0, 6000, 0, 900, 2500, 100, 0, 7000, 400], "dates_from": "2026-12-20"}})
}

#[test]
fn same_seed_same_bytes_whatever_the_threads_and_another_seed_differs() {
    let p: Params = serde_json::from_value(noisy()).unwrap();
    let run = |threads: usize| {
        let pool = rayon::ThreadPoolBuilder::new()
            .num_threads(threads)
            .build()
            .unwrap();
        pool.install(|| {
            serde_json::to_string(&cashflow::run(&p, &ExecCtx::unlimited()).unwrap()).unwrap()
        })
    };
    let one = run(1);
    assert_eq!(one, run(3));
    assert_eq!(one, run(8));
    let mut other = noisy();
    other["seed"] = json!(12);
    assert_ne!(
        result("cf_forecast", noisy())["series"],
        result("cf_forecast", other)["series"]
    );
}

#[test]
fn the_bands_are_ordered_and_widen_with_uncertainty() {
    let r = result("cf_forecast", noisy());
    let rows = r["series"].as_array().unwrap();
    assert_eq!(rows.len(), 61);
    assert_eq!(rows[0]["date"], "2027-01-10");
    let mut widest = 0;
    for row in rows {
        let (a, b, c) = (
            row["p10_cents"].as_i64().unwrap(),
            row["p50_cents"].as_i64().unwrap(),
            row["p90_cents"].as_i64().unwrap(),
        );
        assert!(a <= b && b <= c, "{row}");
        widest = widest.max(c - a);
    }
    assert!(widest > 0, "an uncertain request has a band");
    assert_eq!(rows[0]["p10_cents"], rows[0]["p90_cents"], "today is known");
    assert_eq!(r["estimate"], true);
    assert_eq!(r["assumptions"]["paths"], 1500);
}

#[test]
fn nothing_uncertain_collapses_to_the_deterministic_line() {
    let mut p = json!({"today": "2027-01-10", "horizon_days": 40, "seed": 5, "paths": 200, "start_balance_cents": 100000, "buffer_cents": 0,
                       "items": [item("a", "income", "2027-01-22", "2027-01-22", 50000, 50000, 50000, 1.0), item("b", "bill", "2027-01-12", "2027-01-12", 7000, 7000, 7000, 1.0)],
                       "variable": {"daily_history_cents": json!(vec![250; 21]), "dates_from": "2026-12-20"}});
    let sampled = result("cf_forecast", p.clone());
    p["paths"] = json!(0);
    let line = result("cf_forecast", p);
    for (a, b) in sampled["series"]
        .as_array()
        .unwrap()
        .iter()
        .zip(line["series"].as_array().unwrap())
    {
        assert_eq!(a["p10_cents"], a["p90_cents"]);
        assert_eq!(a["p50_cents"], b["p50_cents"], "{a} {b}");
    }
    assert_eq!(sampled["lowest_day"], line["lowest_day"]);
}

#[test]
fn a_known_hand_line_and_the_lowest_day_and_the_first_day_under_the_buffer() {
    let r = result(
        "cf_forecast",
        json!({"today": "2027-01-10", "horizon_days": 10, "paths": 0, "start_balance_cents": 10000, "buffer_cents": 6000,
               "items": [item("x", "bill", "2027-01-12", "2027-01-12", 3000, 3000, 3000, 1.0), item("y", "bill", "2027-01-14", "2027-01-14", 2000, 2000, 2000, 1.0),
                         item("z", "income", "2027-01-18", "2027-01-18", 9000, 9000, 9000, 1.0)], "period_days": 6}),
    );
    let at = |d: usize| r["series"][d]["p50_cents"].as_i64().unwrap();
    assert_eq!((at(0), at(2), at(4), at(8)), (10000, 7000, 5000, 14000));
    assert_eq!(
        r["lowest_day"],
        json!({"date": "2027-01-14", "p50_cents": 5000, "p10_cents": 5000})
    );
    assert_eq!(r["lowest_day_period"], r["lowest_day"]);
    assert_eq!(
        r["first_below_buffer"],
        json!({"date": "2027-01-14", "probability_bp": 10000})
    );
}

#[test]
fn the_share_of_paths_under_the_buffer_is_reported_in_basis_points() {
    let r = result(
        "cf_forecast",
        json!({"today": "2027-01-10", "horizon_days": 8, "seed": 3, "paths": 2000, "start_balance_cents": 10000, "buffer_cents": 6000,
               "items": [item("x", "bill", "2027-01-12", "2027-01-12", 5000, 5000, 5000, 0.5)]}),
    );
    // present in about half of the worlds: p10 is under the buffer, p50 is close to it
    let b = &r["first_below_buffer"];
    assert_eq!(b["date"], "2027-01-12");
    let bp = b["probability_bp"].as_i64().unwrap();
    assert!((4500..=5500).contains(&bp), "{bp}");
}

#[test]
fn pools_keep_their_own_cash_and_a_transfer_between_them_conserves_the_total() {
    let r = result(
        "cf_forecast",
        json!({"today": "2027-01-10", "horizon_days": 10, "paths": 0,
               "pools": [{"id": "a", "kind": "personal", "start_balance_cents": 100000, "buffer_cents": 1000}, {"id": "h", "kind": "household", "start_balance_cents": 5000}],
               "items": [item("rent", "bill", "2027-01-15", "2027-01-15", 60000, 60000, 60000, 1.0)],
               "transfers": [{"id": "t", "from": "a", "to": "h", "window": ["2027-01-12", "2027-01-12"], "expected_cents": 70000},
                             {"id": "n", "from": "a", "to": "a", "window": ["2027-01-13", "2027-01-13"], "expected_cents": 12345}]}),
    );
    assert!(
        r.get("series").is_none(),
        "with pools the answer is per pool"
    );
    let pools = r["pools"].as_array().unwrap();
    assert_eq!(pools.len(), 2);
    let last = |i: usize| pools[i]["end"]["p50_cents"].as_i64().unwrap();
    assert_eq!((last(0), last(1)), (-30000, 75000)); // the rent is paid from the first pool, which also sent 700.00 to the household
    assert_eq!(last(0) + last(1) + 60000, 100000 + 5000); // the rent is the only cash that left
    assert_eq!(pools[0]["id"], "a");
    assert_eq!(pools[1]["kind"], "household");
}

#[test]
fn a_repeat_follows_the_calendar_and_clamps_the_end_of_the_month() {
    let r = result(
        "cf_forecast",
        json!({"today": "2027-01-30", "horizon_days": 70, "paths": 0, "start_balance_cents": 0,
               "items": [{"id": "e", "kind": "bill", "window": ["2027-01-31", "2027-01-31"], "low_cents": 100, "expected_cents": 100, "high_cents": 100, "repeat": {"every_months": 1}}]}),
    );
    let day = |d: &str| {
        r["series"]
            .as_array()
            .unwrap()
            .iter()
            .find(|x| x["date"] == d)
            .unwrap()["p50_cents"]
            .as_i64()
            .unwrap()
    };
    assert_eq!(
        (
            day("2027-01-30"),
            day("2027-01-31"),
            day("2027-02-27"),
            day("2027-02-28"),
            day("2027-03-31")
        ),
        (0, -100, -100, -200, -300)
    );
}

#[test]
fn bad_input_is_refused_with_the_path_and_the_limits_are_hard() {
    let ok = |v: Value| {
        let mut p = json!({"today": "2027-01-10", "horizon_days": 10, "paths": 0});
        for (k, x) in v.as_object().unwrap() {
            p[k] = x.clone();
        }
        p
    };
    let err = |p: Value| {
        let (good, v) = call("cf_forecast", p);
        assert!(!good, "{v}");
        v["error"].clone()
    };
    let e = err(ok(
        json!({"items": [item("a", "bill", "2027-01-15", "2027-01-14", 1, 1, 1, 1.0)]}),
    ));
    assert_eq!(
        (e["code"].as_str(), e["path"].as_str()),
        (Some("invalid_input"), Some("items[0].window"))
    );
    assert_eq!(
        err(ok(
            json!({"items": [item("a", "bill", "2027-01-15", "2027-01-15", 5, 1, 9, 1.0)]})
        ))["path"],
        "items[0]"
    );
    assert_eq!(
        err(ok(
            json!({"items": [item("a", "bill", "2027-01-15", "2027-01-15", 1, 1, 1, -0.1)]})
        ))["path"],
        "items[0].p"
    );
    assert_eq!(
        err(ok(
            json!({"items": [item("a", "gift", "2027-01-15", "2027-01-15", 1, 1, 1, 1.0)]})
        ))["path"],
        "items[0].kind"
    );
    assert_eq!(
        err(ok(
            json!({"items": [item("a", "bill", "2027-01-15", "2027-01-15", -1, 1, 1, 1.0)]})
        ))["path"],
        "items[0].low_cents"
    );
    assert_eq!(
        err(ok(
            json!({"pools": [{"id": "a", "kind": "x", "start_balance_cents": 0}]})
        ))["path"],
        "pools[0].kind"
    );
    assert_eq!(err(ok(json!({"typo": 1})))["code"], "invalid_input");
    let big = err(ok(json!({"horizon_days": 121})));
    assert_eq!(big["code"], "limit_exceeded");
    assert_eq!(
        err(ok(json!({"horizon_days": 120, "paths": 20000})))["code"],
        "limit_exceeded"
    );
    assert_eq!(err(ok(json!({"paths": 20001})))["code"], "limit_exceeded");
    let many: Vec<Value> = (0..2001)
        .map(|i| {
            item(
                &format!("i{i}"),
                "bill",
                "2027-01-15",
                "2027-01-15",
                1,
                1,
                1,
                1.0,
            )
        })
        .collect();
    assert_eq!(err(ok(json!({"items": many})))["code"], "limit_exceeded");
}

#[test]
fn the_op_is_listed() {
    assert!(eri_finance_engine::api::OPS.contains(&"cf_forecast"));
    let (ok, v) = call("cf_nope", json!({}));
    assert!(
        !ok && v["error"]["message"]
            .as_str()
            .unwrap()
            .contains("cf_forecast")
    );
}

// ── cf_coverage (slice CF7): the year view and the trend alerts ─────────────

use eri_finance_engine::cashflow::coverage;

fn coverage_golden() -> Vec<Value> {
    let p = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../../shared/finance-match-golden/cases.jsonl"
    );
    std::fs::read_to_string(p)
        .expect("golden file")
        .lines()
        .map(|l| serde_json::from_str::<Value>(l).unwrap())
        .filter(|c| c["kind"] == "cf_coverage")
        .collect()
}

#[test]
fn coverage_deterministic_line_matches_the_python_reference_to_the_cent() {
    let cases = coverage_golden();
    assert!(cases.len() >= 20, "the golden cases are there");
    for c in cases {
        let params = c["request"]["params"].clone();
        if c["expect"]["error"] == true {
            let (ok, v) = call("cf_coverage", params);
            assert!(!ok, "{} should be refused: {v}", c["name"]);
            continue;
        }
        assert_eq!(result("cf_coverage", params), c["expect"], "{}", c["name"]);
    }
}

fn year() -> Value {
    json!({"today": "2027-01-10", "months": 12, "seed": 21, "paths": 600, "start_balance_cents": 184000, "buffer_cents": 60000,
           "paydays": ["2027-01-26", "2027-02-26"],
           "incomes": [{"id": "salary", "window": ["2027-01-26", "2027-01-28"], "expected_cents": 240000, "p": 0.95, "repeat": {"every_months": 1}}],
           "fixed": [{"id": "rent", "window": ["2027-02-01", "2027-02-01"], "expected_cents": 90000, "repeat": {"every_months": 1}}],
           "big": [{"id": "insurance", "window": ["2027-10-01", "2027-10-20"], "low_cents": 56000, "expected_cents": 61000, "high_cents": 66000, "p": 0.97},
                   {"id": "holiday", "window": ["2027-07-10", "2027-07-20"], "low_cents": 90000, "expected_cents": 120000, "high_cents": 150000}],
           "variable": {"monthly_history_cents": [58000, 59000, 61000, 60000, 62000, 63000, 62000, 64000, 66000, 67000, 70000, 74000]}})
}

#[test]
fn coverage_same_seed_same_bytes_whatever_the_threads_and_another_seed_differs() {
    let p: coverage::Params = serde_json::from_value(year()).unwrap();
    let run = |threads: usize| {
        let pool = rayon::ThreadPoolBuilder::new()
            .num_threads(threads)
            .build()
            .unwrap();
        pool.install(|| {
            serde_json::to_string(&coverage::run(&p, &ExecCtx::unlimited()).unwrap()).unwrap()
        })
    };
    let one = run(1);
    assert_eq!(one, run(3));
    assert_eq!(one, run(8));
    let mut other = year();
    other["seed"] = json!(22);
    assert_ne!(
        result("cf_coverage", year())["big"],
        result("cf_coverage", other)["big"]
    );
}

#[test]
fn coverage_percentiles_are_ordered_and_the_month_strip_covers_the_months() {
    let r = result("cf_coverage", year());
    let rows = r["pools"][0]["months"].as_array().unwrap();
    assert_eq!(rows.len(), 12);
    assert_eq!(rows[0]["month"], "2027-01");
    assert_eq!(rows[11]["date"], "2027-12-31");
    for row in rows {
        let (a, b, c) = (
            row["p10_cents"].as_i64().unwrap(),
            row["p50_cents"].as_i64().unwrap(),
            row["p90_cents"].as_i64().unwrap(),
        );
        assert!(a <= b && b <= c, "{row}");
    }
    for b in r["big"].as_array().unwrap() {
        assert!(b["cash_before_p10_cents"].as_i64() <= b["cash_before_p50_cents"].as_i64());
        assert!(b["margin_p10_cents"].as_i64() <= b["margin_p50_cents"].as_i64());
    }
    assert_eq!(r["estimate"], true);
}

#[test]
fn coverage_nothing_uncertain_collapses_to_the_deterministic_line() {
    let mut p = json!({"today": "2027-01-10", "months": 4, "seed": 5, "paths": 150, "start_balance_cents": 100000,
                       "incomes": [{"id": "pay", "window": ["2027-01-25", "2027-01-25"], "expected_cents": 200000, "repeat": {"every_months": 1}}],
                       "fixed": [{"id": "rent", "window": ["2027-02-01", "2027-02-01"], "expected_cents": 90000, "repeat": {"every_months": 1}}],
                       "big": [{"id": "x", "window": ["2027-04-10", "2027-04-10"], "low_cents": 150000, "expected_cents": 150000, "high_cents": 150000}],
                       "variable": {"monthly_history_cents": [50000, 50000, 50000]}});
    let sampled = result("cf_coverage", p.clone());
    p["paths"] = json!(0);
    let line = result("cf_coverage", p);
    assert_eq!(sampled["big"], line["big"]);
    assert_eq!(sampled["pools"], line["pools"]);
}

#[test]
fn coverage_a_funded_expense_is_covered_by_its_own_earmark() {
    let mut p = json!({"today": "2027-01-10", "months": 3, "paths": 0, "start_balance_cents": 1000,
                       "big": [{"id": "boiler", "window": ["2027-02-10", "2027-02-10"], "low_cents": 30000, "expected_cents": 30000, "high_cents": 30000}]});
    let bare = result("cf_coverage", p.clone());
    assert_eq!(bare["big"][0]["status"], "short");
    p["earmarks"] = json!([{"reserve": "boiler", "funded_cents": 40000}]);
    let funded = result("cf_coverage", p);
    assert_eq!(funded["big"][0]["status"], "covered");
    assert_eq!(funded["big"][0]["cash_before_p50_cents"], 41000);
}

#[test]
fn coverage_limits_and_refusals() {
    let mut p = year();
    p["months"] = json!(19);
    assert_eq!(error_code("cf_coverage", p), "limit_exceeded");
    let mut p = year();
    p["paths"] = json!(20000);
    assert_eq!(error_code("cf_coverage", p), "limit_exceeded");
    let mut p = year();
    p["variable"]["monthly_history_cents"] = json!([1, 2]);
    assert_eq!(error_code("cf_coverage", p), "invalid_input");
    let mut p = year();
    p["earmarks"] = json!([{"reserve": "nope", "funded_cents": 1}]);
    assert_eq!(error_code("cf_coverage", p), "invalid_input");
}
