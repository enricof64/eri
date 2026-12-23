// SPDX-License-Identifier: MPL-2.0
//! The envelope, the limits and fuzz-style malformed input: whatever comes in,
//! the engine answers with a well-formed JSON envelope and never panics.
mod common;
use common::*;
use eri_finance_engine::{ExecCtx, api};
use serde_json::{Value, json};

fn raw(bytes: &[u8]) -> (Value, bool) {
    let (out, ok) = api::handle(bytes, &ExecCtx::unlimited());
    (
        serde_json::from_slice(&out).expect("the answer is always JSON"),
        ok,
    )
}

fn good() -> Value {
    json!({"schema": api::SCHEMA, "op": "forecast", "id": "t1", "params":
        {"paths": 200, "horizon_months": 24, "initial": 100, "assets": single(0.05, 0.1)}})
}

#[test]
fn envelope_echoes_op_and_id_and_names_the_version() {
    let (v, ok) = raw(good().to_string().as_bytes());
    assert!(ok);
    assert_eq!(
        (v["schema"].as_str(), v["op"].as_str(), v["id"].as_str()),
        (Some(api::SCHEMA), Some("forecast"), Some("t1"))
    );
    assert!(v["meta"]["engine_version"].is_string());
}

#[test]
fn unknown_schema_op_and_fields_are_refused() {
    let mut r = good();
    r["schema"] = json!("eri.finance.engine/2");
    assert_eq!(
        raw(r.to_string().as_bytes()).0["error"]["code"],
        "unsupported_schema"
    );
    let mut r = good();
    r["op"] = json!("transfer_money");
    assert_eq!(
        raw(r.to_string().as_bytes()).0["error"]["code"],
        "unknown_op"
    );
    let mut r = good();
    r["extra"] = json!(1);
    assert_eq!(
        raw(r.to_string().as_bytes()).0["error"]["code"],
        "bad_request"
    );
    let mut r = good();
    r["params"]["surprise"] = json!(1);
    assert_eq!(
        raw(r.to_string().as_bytes()).0["error"]["code"],
        "invalid_input"
    );
}

#[test]
fn hard_limits_reject_oversized_work() {
    let mk = |paths: u64, months: u64| json!({"paths": paths, "horizon_months": months, "initial": 1, "assets": single(0.05, 0.1)});
    assert_eq!(error_code("forecast", mk(100_001, 12)), "limit_exceeded");
    assert_eq!(error_code("forecast", mk(99, 12)), "limit_exceeded");
    assert_eq!(error_code("forecast", mk(1000, 721)), "invalid_input");
    assert_eq!(error_code("forecast", mk(1000, 0)), "invalid_input");
    // 100_000 x 721 cells exceeds the memory cap even though each bound is legal alone
    assert_eq!(error_code("forecast", mk(100_000, 720)), "limit_exceeded");
}

#[test]
fn non_finite_and_absurd_numbers_are_rejected() {
    let base = |k: &str, v: Value| {
        let mut p =
            json!({"paths": 200, "horizon_months": 12, "initial": 1, "assets": single(0.05, 0.1)});
        p[k] = v;
        p
    };
    assert_eq!(
        error_code("forecast", base("initial", json!(-1))),
        "invalid_input"
    );
    assert_eq!(
        error_code("forecast", base("initial", json!(1e300))),
        "invalid_input"
    );
    assert_eq!(
        error_code("forecast", base("inflation", json!(9))),
        "invalid_input"
    );
    assert_eq!(
        error_code("forecast", base("horizon_months", json!(-5))),
        "invalid_input"
    );
    assert_eq!(
        error_code("forecast", base("target", json!(0))),
        "invalid_input"
    );
    // NaN and Infinity are not JSON; serde refuses the literals
    let (v, ok) = raw(br#"{"schema":"eri.finance.engine/1","op":"forecast","params":{"paths":200,"horizon_months":12,"initial":NaN,"assets":[]}}"#);
    assert!(!ok && v["error"]["code"] == "bad_request");
}

#[test]
fn oversized_request_is_refused_before_parsing() {
    let big = vec![b' '; api::MAX_REQUEST_BYTES + 1];
    assert_eq!(raw(&big).0["error"]["code"], "limit_exceeded");
}

/// A tiny xorshift so the fuzz corpus is the same on every run.
struct Xs(u64);
impl Xs {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
}

#[test]
fn malformed_input_never_panics() {
    let corpus: Vec<Vec<u8>> = vec![
        b"".to_vec(), b"{".to_vec(), b"null".to_vec(), b"[]".to_vec(), b"\"x\"".to_vec(),
        b"{\"schema\":1}".to_vec(), b"\xff\xfe\x00".to_vec(),
        b"{\"schema\":\"eri.finance.engine/1\",\"op\":\"forecast\"}".to_vec(),
        b"{\"schema\":\"eri.finance.engine/1\",\"op\":\"forecast\",\"params\":[]}".to_vec(),
        b"{\"schema\":\"eri.finance.engine/1\",\"op\":\"performance\",\"params\":{\"base_currency\":\"EUR\",\"end\":\"2025-01-01\",\"events\":[]}}".to_vec(),
        "[".repeat(500).into_bytes(),
        format!("{{\"schema\":\"{}\"}}", "x".repeat(100_000)).into_bytes(),
    ];
    for c in &corpus {
        let (v, ok) = raw(c);
        assert!(!ok && v["ok"] == false && v["error"]["code"].is_string());
    }
    // byte-level mutations of valid requests of every kind
    let seeds: Vec<Value> = vec![
        good(),
        json!({"schema": api::SCHEMA, "op": "performance_series", "params": {"valuations": [{"date":"2025-01-31","value":10},{"date":"2025-02-28","value":12}]}}),
        json!({"schema": api::SCHEMA, "op": "fire", "params": {"portfolio": 1, "annual_savings": 1, "annual_spend": 1, "real_return": 0.03}}),
        json!({"schema": api::SCHEMA, "op": "projection", "params": {"paths": 200, "horizon_months": 24, "assets": single(0.05, 0.1)}}),
        json!({"schema": api::SCHEMA, "op": "performance", "params": {"base_currency":"EUR","end":"2025-02-01",
            "assets":[{"id":"A","asset_class":"equity","currency":"EUR","prices":[{"date":"2025-01-01","price":10}]}],
            "events":[{"date":"2025-01-01","kind":"deposit","amount":100},{"date":"2025-01-01","kind":"buy","asset":"A","quantity":5,"price":10}]}}),
    ];
    let mut rng = Xs(0x1234_5678_9abc_def1);
    for s in &seeds {
        let base = serde_json::to_vec(s).unwrap();
        for _ in 0..400 {
            let mut m = base.clone();
            for _ in 0..(1 + rng.next() % 4) {
                if m.is_empty() {
                    break;
                }
                let i = (rng.next() as usize) % m.len();
                match rng.next() % 4 {
                    0 => m[i] = (rng.next() & 0xff) as u8,
                    1 => {
                        m.remove(i);
                    }
                    2 => m.insert(i, b"{}[]\":,-0123456789e.tfn"[(rng.next() % 23) as usize]),
                    _ => m.truncate(i.max(1)),
                }
            }
            // small paths so a mutated count cannot turn the fuzz into a benchmark
            let (v, _ok) = raw(&m);
            assert!(v["schema"] == api::SCHEMA, "always an envelope");
        }
    }
}

#[test]
fn error_paths_point_at_the_field() {
    let (_, v) = call(
        "forecast",
        json!({"paths": 200, "horizon_months": 12, "initial": 1,
               "assets": [{"name":"a","expected_return": 9.0, "volatility": 0.1}]}),
    );
    assert_eq!(v["error"]["path"], "assets[0].expected_return");
}
