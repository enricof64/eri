// SPDX-License-Identifier: MPL-2.0
//! The documented differences from the Python reference (docs/dev/eri-finance-match.md, "Held to Python"), one explicit test each.
//! The Python side of each is in `test_finance_match_divergences.py`; the FX weekend rule is no longer a difference (golden
//! `fx_transfers` cases).

use eri_finance_match::contract::{Limits, handle};
use serde_json::{Value, json};

fn call(v: Value) -> Value {
    let (ok, out) = handle(v.to_string().as_bytes(), &Limits::default());
    let r: Value = serde_json::from_slice(&out).unwrap();
    assert!(ok, "{r}");
    r["result"].clone()
}

#[test]
fn a_component_over_twelve_is_solved_exactly_when_the_limit_is_raised() {
    let accounts = json!([
        {"id": "cur", "name": "Current", "kind": "bank", "mask": "1111", "currency": "EUR", "is_card": false},
        {"id": "sav", "name": "Savings", "kind": "savings", "mask": "2222", "currency": "EUR", "is_card": false}]);
    let mut txs = Vec::new();
    for k in 0..13 {
        txs.push(json!({"id": format!("o{k:02}"), "date": "2026-12-03", "cents": -5000, "account": "cur", "desc": "VIR VERS 2222 TRANSFER"}));
        txs.push(json!({"id": format!("i{k:02}"), "date": "2026-12-03", "cents": 5000, "account": "sav", "desc": "VIR DE 1111 TRANSFER"}));
    }
    let ask = |max: u32| {
        call(
            json!({"v": 1, "op": "reconcile", "accounts": accounts, "txs": txs,
                    "params": {"auto": true, "today": "2026-12-10", "max_component": max}}),
        )
    };
    let at_default = ask(12);
    assert_eq!(
        at_default["review"][0]["why"], "large",
        "the spec's 12 stays the default"
    );
    let raised = ask(20);
    assert_ne!(raised["review"][0]["why"], "large", "{raised}");
}

#[test]
fn a_merchant_leaf_falls_back_to_the_merchant_of_the_description() {
    let desc = "FACTURE CARTE DU 010126 EXAMPLEMART PARIS 99 CARTE 4000XXXX";
    let m = eri_finance_match::text::merchant(desc);
    let rule = json!({"id": 1, "person": "p", "category": "Groceries", "conditions": {"merchant": m}, "priority": 100,
                      "origin": "person", "mode": "apply", "enabled": true});
    let tx = |id: &str, merchant: &str| json!({"id": id, "date": "2026-11-03", "cents": -1000, "account": "cur", "desc": desc, "merchant": merchant});
    let r = call(
        json!({"v": 1, "op": "classify", "rules": [rule], "txs": [tx("a", &m), tx("b", "")], "own": {}, "linked": []}),
    );
    let res = r["results"].as_array().unwrap();
    assert_eq!(res[0]["category"], "Groceries");
    assert_eq!(
        res[1]["category"], "Groceries",
        "no merchant on the movement: the description is used (Python leaves it uncategorised)"
    );
}

#[test]
fn subscription_money_is_integer_cents_and_agrees_with_the_float_reference() {
    let txs: Vec<Value> = (0..8)
        .map(|k| json!({"id": format!("s{k}"), "date": format!("2026-{:02}-05", 1 + k), "cents": -1999, "account": "cur",
                        "desc": "PRLV SEPA STREAMCO MDT/ABC ECH/010226", "tipo": "uscita"}))
        .collect();
    let r = call(json!({"v": 1, "op": "subscriptions", "today": "2026-09-06", "txs": txs}));
    let s = r["streams"].as_array().unwrap();
    assert_eq!(s.len(), 1);
    assert_eq!(s[0]["last_amount_cents"], 1999);
    let yearly = s[0]["yearly_cents"].as_i64().unwrap();
    assert!((yearly - 1999 * 12).abs() <= 1, "{yearly}");
}
