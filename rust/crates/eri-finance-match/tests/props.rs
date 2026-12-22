// SPDX-License-Identifier: MPL-2.0
//! Property tests: matching is a valid, deterministic assignment that does not depend on the
//! order of the input, and running it again changes nothing.

use eri_finance_match::contract::{Limits, handle};
use proptest::prelude::*;
use serde_json::{Value, json};
use std::collections::HashSet;

fn call(v: Value) -> Value {
    let (ok, out) = handle(v.to_string().as_bytes(), &Limits::default());
    let r: Value = serde_json::from_slice(&out).unwrap();
    assert!(ok, "{r}");
    r["result"].clone()
}

fn scenario() -> impl Strategy<Value = Vec<(i64, u8, u8, u8)>> {
    // (amount in cents, sign/account selector, day offset, description selector)
    proptest::collection::vec(
        (
            prop::sample::select(vec![1000i64, 1000, 2500, 5000, 5000, 9999, 10_000]),
            0u8..6,
            0u8..12,
            0u8..3,
        ),
        0..24,
    )
}

fn build(rows: &[(i64, u8, u8, u8)]) -> Vec<Value> {
    rows.iter()
        .enumerate()
        .map(|(i, (amt, sel, day, d))| {
            let account = ["cur", "sav", "cc"][(*sel % 3) as usize];
            let sign = if *sel < 3 { -1 } else { 1 };
            let desc = ["transfer", "virement 1111", "coffee"][*d as usize];
            json!({"id": format!("t{i:03}"), "date": format!("2026-11-{:02}", 2 + *day as u32), "cents": sign * amt, "account": account,
                    "desc": desc})
        })
        .collect()
}

fn accounts() -> Value {
    json!([{"id": "cur", "mask": "1111"}, {"id": "sav", "mask": "2222"}, {"id": "cc", "mask": "3333", "is_card": true}])
}

fn canon(mut r: Value) -> Value {
    // Order of review components is by id; compare as sorted JSON strings.
    let mut v: Vec<String> = r["review"]
        .as_array()
        .unwrap()
        .iter()
        .map(Value::to_string)
        .collect();
    v.sort();
    r["review"] = json!(v);
    r
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(200))]

    #[test]
    fn valid_assignment_deterministic_and_order_free(rows in scenario(), auto in any::<bool>(), many in any::<bool>(), rot in 0usize..24) {
        let txs = build(&rows);
        let req = |t: &Vec<Value>| json!({"v": 1, "op": "reconcile", "accounts": accounts(), "txs": t, "params": {"auto": auto, "many_to_one": many}});
        let r1 = call(req(&txs));
        // idempotent: the same request again, the same answer
        prop_assert_eq!(&r1, &call(req(&txs)));
        // order-free: a rotated and reversed input gives the same proposals
        let mut shuffled = txs.clone();
        if !shuffled.is_empty() { let k = rot % shuffled.len(); shuffled.rotate_left(k); }
        shuffled.reverse();
        prop_assert_eq!(canon(r1.clone()), canon(call(req(&shuffled))));
        // a valid assignment: every movement is used at most once by the chosen proposals
        let by_id: std::collections::HashMap<String, &Value> = txs.iter().map(|t| (t["id"].as_str().unwrap().to_string(), t)).collect();
        let mut used = HashSet::new();
        let mut chosen: Vec<Value> = r1["auto"].as_array().unwrap().clone();
        for c in r1["review"].as_array().unwrap() {
            if c["why"] == "" { chosen.extend(c["pairs"].as_array().unwrap().iter().cloned()); }
        }
        for p in &chosen {
            let (o, i) = (by_id[p["out"].as_str().unwrap()], by_id[p["in"].as_str().unwrap()]);
            prop_assert!(used.insert(p["out"].as_str().unwrap().to_string()));
            prop_assert!(used.insert(p["in"].as_str().unwrap().to_string()));
            prop_assert!(o["cents"].as_i64().unwrap() < 0 && i["cents"].as_i64().unwrap() > 0);
            prop_assert_ne!(&o["account"], &i["account"]);
            let (a, b) = (-o["cents"].as_i64().unwrap(), i["cents"].as_i64().unwrap());
            prop_assert!(a >= b && a - b <= 500);
            prop_assert!(p["score"].as_f64().unwrap() >= 0.6 && p["score"].as_f64().unwrap() <= 1.0);
        }
        for s in r1["splits"].as_array().unwrap() {
            for id in std::iter::once(&s["one"]).chain(s["many"].as_array().unwrap()) {
                prop_assert!(used.insert(id.as_str().unwrap().to_string()), "a split reuses a movement");
            }
        }
        // coverage: every movement is in exactly one place (a chosen pair, the options of a tie or
        // large component, a split, or the unmatched lists)
        let mut shown: Vec<String> = used.iter().cloned().collect();
        for c in r1["review"].as_array().unwrap() {
            if c["why"] != "" {
                for o in c["options"].as_array().unwrap() {
                    for p in o.as_array().unwrap() {
                        shown.push(p["out"].as_str().unwrap().to_string());
                        shown.push(p["in"].as_str().unwrap().to_string());
                    }
                }
            }
        }
        let mut all: HashSet<String> = shown.into_iter().collect();
        for u in r1["unmatched_out"].as_array().unwrap().iter().chain(r1["unmatched_in"].as_array().unwrap()) {
            prop_assert!(all.insert(u.as_str().unwrap().to_string()), "an unmatched movement is also shown elsewhere");
        }
        prop_assert_eq!(all.len(), txs.len(), "a movement vanished from the answer");
        // unmatched are disjoint from the used ones
        for u in r1["unmatched_out"].as_array().unwrap().iter().chain(r1["unmatched_in"].as_array().unwrap()) {
            prop_assert!(!used.contains(u.as_str().unwrap()));
        }
    }

    #[test]
    fn auto_never_exceeds_review_rules(rows in scenario()) {
        let txs = build(&rows);
        let r = call(json!({"v": 1, "op": "reconcile", "accounts": accounts(), "txs": txs}));
        prop_assert!(r["auto"].as_array().unwrap().is_empty(), "no auto link without the person's opt-in");
    }

    #[test]
    fn classify_and_subscriptions_are_order_free(n in 3usize..9, rot in 0usize..9) {
        let txs: Vec<Value> = (0..n).map(|i| json!({"id": format!("s{i}"), "date": format!("2026-{:02}-05", i + 1), "cents": -999, "account": "cur",
                                                      "desc": "PRLV SEPA STREAMCO", "tipo": "uscita"})).collect();
        let mut sh = txs.clone();
        sh.rotate_left(rot % n);
        sh.reverse();
        let a = call(json!({"v": 1, "op": "subscriptions", "today": "2026-12-20", "txs": txs}));
        let b = call(json!({"v": 1, "op": "subscriptions", "today": "2026-12-20", "txs": sh}));
        prop_assert_eq!(&a["streams"][0]["sid"], &b["streams"][0]["sid"]);
        prop_assert_eq!(&a["streams"][0]["next_due"], &b["streams"][0]["next_due"]);
        prop_assert_eq!(&a["streams"][0]["confidence"], &b["streams"][0]["confidence"]);
        let rules = json!([{"id": 1, "category": "A", "conditions": {"text": {"contains": "STREAM"}}}]);
        let c1 = call(json!({"v": 1, "op": "classify", "rules": rules, "txs": txs}));
        let mut c2 = call(json!({"v": 1, "op": "classify", "rules": rules, "txs": sh}))["results"].as_array().unwrap().clone();
        c2.sort_by_key(|r| r["id"].as_str().unwrap().to_string());
        let mut c1: Vec<Value> = c1["results"].as_array().unwrap().clone();
        c1.sort_by_key(|r| r["id"].as_str().unwrap().to_string());
        prop_assert_eq!(c1, c2);
    }

    #[test]
    fn attribution_always_closes(amounts in proptest::collection::vec(-5_000_000i64..5_000_000, 1..30), a in 0u32..=10_000, n in 2usize..5) {
        let people: Vec<Value> = (0..n).map(|i| json!({"id": format!("p{i}")})).collect();
        let txs: Vec<Value> = amounts.iter().enumerate().map(|(i, c)| { let cat = ["Home", "Food"][i % 2]; json!({"id": format!("t{i}"), "date": format!("2026-{:02}-10", 1 + i % 12), "cents": c, "account": "j", "category": cat}) }).collect();
        let req = json!({"v": 1, "op": "attribute", "people": people, "accounts": [{"id": "j", "joint": true}], "txs": txs,
                          "default": {"p0": a}, "by_category": {"Food": {"p1": a}},
                          "history": [{"from": "2026-06-01", "default": {"p0": 10_000 - a}}]});
        let r = call(req.clone());
        prop_assert_eq!(&r["totals"]["closes"], &json!(true));
        for row in r["rows"].as_array().unwrap() {
            let total: i64 = row["parts_cents"].as_object().unwrap().values().map(|v| v.as_i64().unwrap()).sum();
            let tx = txs.iter().find(|t| t["id"] == row["id"]).unwrap();
            prop_assert_eq!(total, tx["cents"].as_i64().unwrap());
            prop_assert_eq!(row["shares_bp"].as_object().unwrap().values().map(|v| v.as_u64().unwrap()).sum::<u64>(), 10_000);
        }
        prop_assert_eq!(&r, &call(req));
    }
}

#[test]
fn a_movement_that_loses_the_assignment_is_listed_unmatched() {
    // o1 and o2 both fit i1 only: one pair is proposed, the other outflow must be listed.
    let txs = vec![
        json!({"id": "o1", "date": "2026-11-05", "cents": -5000, "account": "cur", "desc": "VIR 2222"}),
        json!({"id": "o2", "date": "2026-11-09", "cents": -5000, "account": "cur", "desc": "transfer"}),
        json!({"id": "i1", "date": "2026-11-05", "cents": 5000, "account": "sav", "desc": "VIR 1111 transfer"}),
    ];
    let r = call(
        json!({"v": 1, "op": "reconcile", "accounts": accounts(), "txs": txs, "params": {"many_to_one": true}}),
    );
    let listed: Vec<&str> = r["unmatched_out"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap())
        .collect();
    assert_eq!(r["review"].as_array().unwrap().len(), 1, "{r}");
    assert_eq!(listed.len(), 1, "{r}");
}
