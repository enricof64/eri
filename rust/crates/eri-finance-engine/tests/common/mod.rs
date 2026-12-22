// SPDX-License-Identifier: MPL-2.0
#![allow(dead_code)]
use eri_finance_engine::ExecCtx;
use eri_finance_engine::api;
use serde_json::{Value, json};

/// Runs one op through the public envelope and returns (ok, parsed response).
pub fn call(op: &str, params: Value) -> (bool, Value) {
    let req = json!({"schema": api::SCHEMA, "op": op, "params": params});
    let (bytes, ok) = api::handle(&serde_json::to_vec(&req).unwrap(), &ExecCtx::unlimited());
    (
        ok,
        serde_json::from_slice(&bytes).expect("response is JSON"),
    )
}

pub fn result(op: &str, params: Value) -> Value {
    let (ok, v) = call(op, params);
    assert!(ok, "{op} failed: {v}");
    v["result"].clone()
}

pub fn error_code(op: &str, params: Value) -> String {
    let (ok, v) = call(op, params);
    assert!(!ok, "{op} should fail: {v}");
    v["error"]["code"].as_str().unwrap().to_string()
}

pub fn f(v: &Value) -> f64 {
    v.as_f64().unwrap_or_else(|| panic!("not a number: {v}"))
}

pub fn close(a: f64, b: f64, rel: f64) -> bool {
    (a - b).abs() <= rel * a.abs().max(b.abs()).max(1e-12)
}

/// One asset, no frills.
pub fn single(mu: f64, sigma: f64) -> Value {
    json!([{"name": "world", "expected_return": mu, "volatility": sigma}])
}
