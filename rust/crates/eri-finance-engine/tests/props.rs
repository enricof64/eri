// SPDX-License-Identifier: MPL-2.0
//! Property tests: invariants that must hold for any input.
mod common;
use common::*;
use eri_finance_engine::date;
use eri_finance_engine::perf::xirr::{npv, xirr};
use proptest::prelude::*;
use serde_json::{Value, json};

proptest! {
    #![proptest_config(ProptestConfig { cases: 48, failure_persistence: None, ..ProptestConfig::default() })]

    /// XIRR is a root of the NPV whenever it exists.
    #[test]
    fn xirr_is_a_root_of_the_npv(
        out in prop::collection::vec((0i32..2000, 10.0f64..5000.0), 1..6),
        gain in 0.2f64..3.0,
        end in 2001i32..4000,
    ) {
        let d0 = date::parse("t", "2020-01-01").unwrap();
        let mut flows: Vec<(i32, f64)> = out.iter().map(|(d, a)| (d0 + d, -a)).collect();
        let paid: f64 = out.iter().map(|(_, a)| a).sum();
        flows.push((d0 + end, paid * gain));
        let r = xirr(&flows);
        let rate = r.rate.expect("a sign change exists");
        let scale: f64 = flows.iter().map(|f| f.1.abs()).fold(0.0, f64::max);
        prop_assert!(npv(rate, &flows).abs() <= 1e-6 * scale, "npv {} at {}", npv(rate, &flows), rate);
        prop_assert!(rate > -1.0);
    }

    /// Chaining: the return of [0, n] is the product of the returns of [0, k] and [k, n].
    #[test]
    fn twr_chains_across_a_split(
        vals in prop::collection::vec(50.0f64..500.0, 6..14),
        flows in prop::collection::vec(-20.0f64..40.0, 6..14),
        cut in 2usize..5,
    ) {
        let n = vals.len().min(flows.len());
        let d0 = date::parse("t", "2024-01-31").unwrap();
        let day = |i: usize| date::format(d0 + 30 * i as i32);
        let mk = |a: usize, b: usize| -> Value {
            let v: Vec<Value> = (a..b).map(|i| json!({"date": day(i), "value": vals[i]})).collect();
            let fl: Vec<Value> = (a + 1..b).map(|i| json!({"date": day(i), "amount": flows[i]})).collect();
            json!({"valuations": v, "flows": fl})
        };
        let whole = result("performance_series", mk(0, n));
        let left = result("performance_series", mk(0, cut + 1));
        let right = result("performance_series", mk(cut, n));
        let total = (1.0 + f(&left["twr"]["cumulative"])) * (1.0 + f(&right["twr"]["cumulative"]));
        prop_assert!(close(total, 1.0 + f(&whole["twr"]["cumulative"]), 1e-9), "{total} vs {}", whole["twr"]["cumulative"]);
    }

    /// The bands never cross, the same seed gives the same answer.
    #[test]
    fn forecast_percentiles_are_monotone_and_deterministic(
        seed in 0u64..1_000_000,
        mu in -0.05f64..0.12,
        sigma in 0.0f64..0.35,
        monthly in 0.0f64..800.0,
        months in 6u32..120,
        paths in 100u32..400,
    ) {
        let p = json!({"seed": seed, "paths": paths, "horizon_months": months, "initial": 5000, "inflation": 0.02,
                       "assets": single(mu, sigma), "contributions": {"monthly": monthly}, "target": 20000});
        let a = result("forecast", p.clone());
        let b = result("forecast", p);
        prop_assert_eq!(&a["real"], &b["real"]);
        prop_assert_eq!(&a["nominal"], &b["nominal"]);
        for scale in ["nominal", "real"] {
            let keys = ["p5", "p25", "p50", "p75", "p95"];
            let cols: Vec<&Vec<Value>> = keys.iter().map(|k| a[scale][*k].as_array().unwrap()).collect();
            for m in 0..cols[0].len() {
                for w in cols.windows(2) {
                    prop_assert!(f(&w[0][m]) <= f(&w[1][m]) + 1e-9);
                }
            }
        }
        let t = &a["target"];
        prop_assert!(f(&t["probability_ever"]) + 1e-12 >= f(&t["probability_at_end"]));
    }

    /// Attribution adds up, whatever the prices do.
    #[test]
    fn attribution_always_sums_to_the_return(
        pa in prop::collection::vec(0.5f64..2.0, 4),
        pb in prop::collection::vec(0.5f64..2.0, 4),
        fxs in prop::collection::vec(0.7f64..1.4, 4),
        extra in 1.0f64..500.0,
    ) {
        let dates = ["2025-01-02", "2025-02-14", "2025-04-10", "2025-06-30"];
        let series = |m: &[f64], base: f64| -> Vec<Value> {
            dates.iter().zip(m).map(|(d, x)| json!({"date": d, "price": base * x})).collect()
        };
        let fx: Vec<Value> = dates.iter().zip(&fxs).map(|(d, r)| json!({"date": d, "rate": r})).collect();
        let r = result("performance", json!({
            "base_currency": "EUR", "end": "2025-06-30",
            "assets": [{"id":"A","asset_class":"equity","currency":"EUR","prices": series(&pa, 100.0)},
                       {"id":"B","asset_class":"bond","currency":"USD","prices": series(&pb, 50.0)}],
            "fx": {"USD": fx},
            "events": [
                {"date":"2025-01-02","kind":"deposit","amount":5000},
                {"date":"2025-01-02","kind":"buy","asset":"A","quantity":20,"price":100.0*pa[0]},
                {"date":"2025-01-02","kind":"buy","asset":"B","quantity":30,"price":50.0*pb[0]},
                {"date":"2025-02-14","kind":"deposit","amount":1000},
                {"date":"2025-02-14","kind":"dividend","asset":"B","amount":12},
                {"date":"2025-02-14","kind":"fee","amount":3},
                {"date":"2025-04-10","kind":"withdrawal","amount":extra}
            ]}));
        let twr = f(&r["twr"]["cumulative"]);
        for group in ["by_asset_class", "by_currency", "by_asset"] {
            let rows = r["attribution"][group].as_array().unwrap();
            let c: f64 = rows.iter().map(|x| f(&x["contribution"])).sum();
            let g: f64 = rows.iter().map(|x| f(&x["gain"])).sum();
            prop_assert!((c - twr).abs() < 1e-9, "{group}: {c} vs {twr}");
            prop_assert!((g - f(&r["total_gain"])).abs() < 1e-6, "{group} gain {g} vs {}", r["total_gain"]);
        }
    }
}
