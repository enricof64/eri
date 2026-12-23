// SPDX-License-Identifier: MPL-2.0
//! Timing check on a large invented ledger. Run it in release mode:
//! `cargo test --release -p eri-finance-match --test bench -- --ignored --nocapture`.

use eri_finance_match::contract::{Limits, handle};
use eri_finance_match::{subs, transfers};
use serde_json::{Value, json};
use std::time::Instant;

struct Lcg(u64);
impl Lcg {
    fn next(&mut self, n: u64) -> u64 {
        self.0 = self
            .0
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1_442_695_040_888_963_407);
        (self.0 >> 33) % n
    }
}

fn ledger(n: usize) -> Vec<Value> {
    let mut g = Lcg(7);
    let mut txs = Vec::with_capacity(n);
    let day = |d: u64| {
        let (y, m, dd) = (2024 + d / 365, 1 + (d % 365) / 31, 1 + (d % 365) % 28);
        format!("{y}-{:02}-{dd:02}", m.min(12))
    };
    let shops = [
        "EXAMPLEMART",
        "SAMPLE MARKET",
        "DEMO PHARMACY",
        "TESTBAKERY",
        "ACME FUEL",
        "FICTIVE BOOKS",
    ];
    // 400 monthly subscriptions over 36 months: one charge a month, a day that wobbles by a day or two.
    for m in 0..400u64 {
        for month in 0..36u64 {
            let i = txs.len();
            let dom = 2 + m % 24 + g.next(3);
            let (y, mo) = (2024 + month / 12, 1 + month % 12);
            txs.push(json!({"id": format!("t{i}"), "date": format!("{y}-{mo:02}-{dom:02}"), "cents": -(499 + (m as i64 % 20) * 100), "account": "cur",
                            "desc": format!("PRLV SEPA SUB{}{}DEMO", (b'A' + (m / 26) as u8) as char, (b'A' + (m % 26) as u8) as char), "tipo": "uscita"}));
        }
    }
    while txs.len() < n {
        let i = txs.len();
        let d = g.next(1095);
        match g.next(20) {
            0 => {
                // a transfer between own accounts (both legs, a small lag)
                let amt = (1 + g.next(400)) as i64 * 500;
                txs.push(json!({"id": format!("t{i}"), "date": day(d), "cents": -amt, "account": "cur", "desc": "VIR VERS 2222"}));
                txs.push(json!({"id": format!("t{}", i + 1), "date": day(d + g.next(3)), "cents": amt, "account": "sav", "desc": "VIR DE 1111"}));
            }
            _ => txs.push(json!({"id": format!("t{i}"), "date": day(d), "cents": -(100 + g.next(20_000) as i64), "account": if g.next(3) == 0 { "sav" } else { "cur" },
                                  "desc": format!("FACTURE CARTE DU 010126 {} PARIS 99 CARTE 4000XXXX", shops[g.next(6) as usize]), "tipo": "uscita"})),
        }
    }
    txs
}

fn best_of_two<T>(mut f: impl FnMut() -> T) -> (std::time::Duration, T) {
    let t = Instant::now();
    let r = f();
    let first = t.elapsed();
    let t = Instant::now();
    let r2 = f();
    drop(r);
    (first.min(t.elapsed()), r2)
}

#[test]
#[ignore = "timing run, needs --release"]
fn two_hundred_thousand_transactions() {
    let txs = ledger(200_000);
    println!("ledger: {} transactions", txs.len());
    let acc = json!([{"id": "cur", "mask": "1111"}, {"id": "sav", "mask": "2222"}]);
    let rec = json!({"v": 1, "op": "reconcile", "accounts": acc, "txs": txs}).to_string();
    let sub = json!({"v": 1, "op": "subscriptions", "today": "2026-12-22", "txs": txs}).to_string();
    println!(
        "request bodies: {} MB and {} MB",
        rec.len() / 1_000_000,
        sub.len() / 1_000_000
    );

    let (t_parse, req): (_, transfers::Request) =
        best_of_two(|| serde_json::from_str(&rec).unwrap());
    let (t_compute, out) = best_of_two(|| transfers::reconcile(&req).unwrap());
    let (t_render, _) = best_of_two(|| serde_json::to_vec(&out).unwrap());
    println!(
        "reconcile: parse {t_parse:?}, compute {t_compute:?}, render {t_render:?}; candidate pairs {}, review {}",
        out.stats.candidate_pairs,
        out.review.len()
    );

    let (t_parse, sreq): (_, subs::Request) = best_of_two(|| serde_json::from_str(&sub).unwrap());
    let (t_compute, sout) = best_of_two(|| subs::detect(&sreq).unwrap());
    println!(
        "subscriptions: parse {t_parse:?}, compute {t_compute:?}; streams {}",
        sout.streams.len()
    );
    assert!(
        sout.streams.len() >= 300,
        "the ledger must contain real streams"
    );

    let (ok, bytes) = handle(rec.as_bytes(), &Limits::default());
    assert!(ok);
    println!(
        "end to end reconcile (parse + compute + render): {} bytes answered",
        bytes.len()
    );
}
