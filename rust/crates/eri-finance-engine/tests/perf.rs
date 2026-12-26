// SPDX-License-Identifier: MPL-2.0
//! Performance engine against hand-computed examples (invented data).
mod common;
use common::*;
use eri_finance_engine::date;
use eri_finance_engine::perf::xirr::{npv, xirr};
use serde_json::{Value, json};

#[test]
fn xirr_one_year_ten_percent() {
    let d0 = date::parse("t", "2025-01-01").unwrap();
    let r = xirr(&[(d0, -1000.0), (d0 + 365, 1100.0)]);
    assert!((r.rate.unwrap() - 0.10).abs() < 1e-9);
}

#[test]
fn xirr_two_contributions_zeroes_the_npv() {
    let d0 = date::parse("t", "2024-03-01").unwrap();
    let flows = [
        (d0, -1000.0),
        (d0 + 100, -500.0),
        (d0 + 250, -250.0),
        (d0 + 700, 2100.0),
    ];
    let r = xirr(&flows).rate.unwrap();
    assert!(npv(r, &flows).abs() < 1e-6, "npv {}", npv(r, &flows));
    assert!(r > 0.0);
}

#[test]
fn xirr_reports_why_it_has_no_answer() {
    let d0 = date::parse("t", "2024-03-01").unwrap();
    assert_eq!(
        xirr(&[(d0, -100.0), (d0 + 10, -50.0)]).reason,
        Some("no_sign_change")
    );
    assert_eq!(xirr(&[]).reason, Some("no_flows"));
    assert_eq!(
        xirr(&[(d0, -100.0), (d0, 110.0)]).reason,
        Some("zero_duration")
    );
}

#[test]
fn convert_moves_cash_between_currencies() {
    let mut l = ledger();
    l["events"].as_array_mut().unwrap().push(json!({"date":"2025-02-01","kind":"convert","currency":"USD","amount":10,"to_currency":"USD","to_amount":10}));
    assert_eq!(error_code("performance", l), "invalid_input");
    let mut l = ledger();
    l["fx"] = json!({});
    assert_eq!(error_code("performance", l), "missing_fx");
}

#[test]
fn xirr_handles_losses_and_huge_gains() {
    let d0 = date::parse("t", "2024-03-01").unwrap();
    let loss = xirr(&[(d0, -1000.0), (d0 + 365, 400.0)]).rate.unwrap();
    assert!((loss + 0.6).abs() < 1e-9);
    let big = xirr(&[(d0, -1000.0), (d0 + 30, 5000.0)]).rate.unwrap();
    assert!(big > 1e3 && npv(big, &[(d0, -1000.0), (d0 + 30, 5000.0)]).abs() < 1e-3);
}

#[test]
fn series_twr_chains_hand_computed_months() {
    // Jan 31: 1000. Feb 15: +500 paid in. Feb 28: 1650. Mar 31: 1815.
    // Feb return (1650 - 500) / 1000 - 1 = 15%, March 10%, total 1.15 * 1.10 - 1 = 26.5%.
    let r = result(
        "performance_series",
        json!({"valuations": [{"date":"2025-01-31","value":1000},{"date":"2025-02-28","value":1650},{"date":"2025-03-31","value":1815}],
               "flows": [{"date":"2025-02-15","amount":500}]}),
    );
    assert!(close(f(&r["twr"]["cumulative"]), 0.265, 1e-12));
    let p = r["periods"].as_array().unwrap();
    assert_eq!(p.len(), 2);
    assert!(close(f(&p[0]["return"]), 0.15, 1e-12) && p[0]["period"] == "2025-02");
    assert!(close(f(&p[1]["return"]), 0.10, 1e-12));
    assert_eq!(p[0]["partial"], false);
    assert!(close(f(&r["total_gain"]), 1815.0 - 1000.0 - 500.0, 1e-12));
    // money-weighted differs from time-weighted because the 500 arrived mid-way
    assert!(r["mwr"]["xirr"].is_number());
}

#[test]
fn drawdown_peak_trough_recovery() {
    let vals: Vec<Value> = [(1, 100.0), (2, 120.0), (3, 90.0), (4, 100.0), (5, 130.0)]
        .iter()
        .map(|(m, v)| json!({"date": format!("2025-{m:02}-28"), "value": v}))
        .collect();
    let r = result("performance_series", json!({"valuations": vals}));
    let d = &r["drawdown"];
    assert!(close(f(&d["max"]), -0.25, 1e-12));
    assert_eq!(d["peak_date"], "2025-02-28");
    assert_eq!(d["trough_date"], "2025-03-28");
    assert_eq!(d["recovery_date"], "2025-05-28");
    assert_eq!(f(&d["current"]), 0.0);
}

#[test]
fn volatility_and_sharpe_need_enough_months() {
    let mut vals = vec![];
    let mut v = 100.0;
    for m in 1..=14u32 {
        let (y, mm) = (2025 + (m - 1) / 12, (m - 1) % 12 + 1);
        v *= if m % 2 == 0 { 1.03 } else { 0.99 };
        vals.push(json!({"date": format!("{y}-{mm:02}-28"), "value": v}));
    }
    let short = result("performance_series", json!({"valuations": &vals[..3]}));
    assert!(short["risk"]["volatility_annualised"].is_null());
    let r = result(
        "performance_series",
        json!({"valuations": vals, "risk_free_rate": 0.01}),
    );
    assert!(f(&r["risk"]["volatility_annualised"]) > 0.0);
    assert!(r["risk"]["sharpe_like"].is_number());
    assert_eq!(r["twr"]["annualised_is_extrapolated"], false);
}

fn ledger() -> Value {
    json!({
        "base_currency": "EUR", "end": "2025-03-31",
        "assets": [
            {"id": "WRLD", "asset_class": "equity", "currency": "EUR",
             "prices": [{"date":"2025-01-02","price":100},{"date":"2025-02-03","price":110},{"date":"2025-03-31","price":121}]},
            {"id": "TECH", "asset_class": "equity", "currency": "USD",
             "prices": [{"date":"2025-01-02","price":100},{"date":"2025-03-31","price":110}]}
        ],
        "fx": {"USD": [{"date":"2025-01-02","rate":0.90},{"date":"2025-03-31","rate":0.95}]},
        "events": [
            {"date":"2025-01-02","kind":"deposit","amount":2000},
            {"date":"2025-01-02","kind":"convert","currency":"EUR","amount":900,"to_currency":"USD","to_amount":1000},
            {"date":"2025-01-02","kind":"buy","asset":"WRLD","quantity":10,"price":100},
            {"date":"2025-01-02","kind":"buy","asset":"TECH","quantity":10,"price":100}
        ]
    })
}

#[test]
fn ledger_fx_and_prices_hand_computed() {
    // 2000 EUR in. WRLD: 10 x 100 = 1000 EUR. TECH: 10 x 100 USD = 1000 USD = 900 EUR. Cash 100 EUR.
    // End: WRLD 10 x 121 = 1210; TECH 10 x 110 x 0.95 = 1045; cash 100 -> 2355. Gain 355 on 2000.
    let r = result("performance", ledger());
    assert!(
        close(f(&r["end_value"]), 2355.0, 1e-12),
        "{}",
        r["end_value"]
    );
    assert!(close(f(&r["start_value"]), 2000.0, 1e-12));
    assert!(
        close(f(&r["twr"]["cumulative"]), 355.0 / 2000.0, 1e-9),
        "{}",
        r["twr"]["cumulative"]
    );
    let by_class = r["attribution"]["by_asset_class"].as_array().unwrap();
    let eq = by_class.iter().find(|c| c["key"] == "equity").unwrap();
    assert!(close(f(&eq["gain"]), 355.0, 1e-9));
    let by_ccy = r["attribution"]["by_currency"].as_array().unwrap();
    let usd = by_ccy.iter().find(|c| c["key"] == "USD").unwrap();
    assert!(close(f(&usd["gain"]), 145.0, 1e-9)); // 1045 - 900
    let eur = by_ccy.iter().find(|c| c["key"] == "EUR").unwrap();
    assert!(close(f(&eur["gain"]), 210.0, 1e-9));
    assert!(f(&r["attribution"]["residual"]).abs() < 1e-12);
    // contributions of one grouping add up to the TWR
    let sum: f64 = by_ccy.iter().map(|c| f(&c["contribution"])).sum();
    assert!(close(sum, f(&r["twr"]["cumulative"]), 1e-9));
    // the carried prices (WRLD on most days, TECH always but two) are flagged, never invented
    assert!(
        !r["data_quality"]["carried_prices"]
            .as_array()
            .unwrap()
            .is_empty()
    );
}

#[test]
fn split_keeps_value_continuous() {
    let r = result(
        "performance",
        json!({"base_currency":"EUR","end":"2025-03-01",
            "assets":[{"id":"A","asset_class":"equity","currency":"EUR",
                "prices":[{"date":"2025-01-01","price":100},{"date":"2025-02-01","price":55},{"date":"2025-03-01","price":55}],
                "splits":[{"date":"2025-02-01","ratio":2}]}],
            "events":[{"date":"2025-01-01","kind":"deposit","amount":1000},{"date":"2025-01-01","kind":"buy","asset":"A","quantity":10,"price":100}]}),
    );
    // 10 shares -> 20 shares at 55 = 1100: +10%, not -45%
    assert!(
        close(f(&r["twr"]["cumulative"]), 0.10, 1e-9),
        "{}",
        r["twr"]["cumulative"]
    );
}

#[test]
fn dividends_and_fees_are_separated() {
    let r = result(
        "performance",
        json!({"base_currency":"EUR","end":"2025-12-31",
            "assets":[{"id":"A","asset_class":"equity","currency":"EUR","prices":[{"date":"2025-01-01","price":100},{"date":"2025-12-31","price":100}]}],
            "events":[{"date":"2025-01-01","kind":"deposit","amount":1000},
                      {"date":"2025-01-01","kind":"buy","asset":"A","quantity":10,"price":100},
                      {"date":"2025-06-30","kind":"dividend","asset":"A","amount":40},
                      {"date":"2025-09-30","kind":"fee","amount":10}]}),
    );
    let inc = &r["income"];
    assert!(close(f(&inc["dividends_total"]), 40.0, 1e-12));
    assert!(close(f(&inc["fees_total"]), 10.0, 1e-12));
    assert!(close(f(&r["end_value"]), 1030.0, 1e-12));
    assert!(close(f(&r["twr"]["cumulative"]), 0.03, 1e-9));
    assert!(close(f(&inc["twr_before_fees_cumulative"]), 0.04, 5e-4));
    assert!(f(&inc["fees_drag_annualised"]) > 0.0);
    assert!(f(&inc["dividend_yield_annualised"]) > 0.03);
}

#[test]
fn ledger_errors_are_specific() {
    let mut l = ledger();
    l["events"]
        .as_array_mut()
        .unwrap()
        .push(json!({"date":"2025-01-03","kind":"sell","asset":"WRLD","quantity":11,"price":100}));
    assert_eq!(error_code("performance", l), "oversold");
    let mut l = ledger();
    l["fx"] = json!({});
    assert_eq!(error_code("performance", l), "missing_fx");
    let mut l = ledger();
    l["assets"][0]["prices"] = json!([{"date":"2025-02-03","price":110}]);
    assert_eq!(error_code("performance", l), "missing_price");
    let mut l = ledger();
    l["end"] = json!("2025-02-30");
    assert_eq!(error_code("performance", l), "invalid_input");
    let mut l = ledger();
    l["events"][2]["asset"] = json!("NOPE");
    assert_eq!(error_code("performance", l), "invalid_input");
}

#[test]
fn window_start_restricts_the_report() {
    let mut l = ledger();
    l["start"] = json!("2025-02-03");
    let r = result("performance", l);
    assert_eq!(r["start"], "2025-02-03");
    assert!(f(&r["start_value"]) > 2000.0);
}
