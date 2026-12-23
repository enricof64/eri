// SPDX-License-Identifier: MPL-2.0
//! The pairing of transfers between the person's OWN accounts (docs/dev/eri-finance-cashflow.md 24.1, slice CF1b).
//! A port of `own_pairs` in `plan/cashflow_period.py`, held to `shared/finance-match-golden`. Integer cents only:
//! the same amount (same currency), opposite signs, booking days at most `window_days` apart, two different own
//! accounts. A pair whose movements have no other candidate is a proposal in `pairs[]` (both legs are neutral);
//! any other candidate set is a connected component in `queue[]` with every option and NOTHING chosen. The crate
//! only proposes: the person confirms through an approved write. Output is built from sorted vectors only.

use crate::date::Date;
use crate::model::{Account, Tx};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

const DEFAULT_WINDOW: i64 = 3;
const MAX_WINDOW: i64 = 10;
const MAX_OPTIONS: usize = 100;

#[derive(Deserialize)]
#[serde(default)]
pub struct Params {
    pub window_days: i64,
    pub own_accounts: Vec<String>,
    pub linked: Vec<String>,
    pub rejected: Vec<(String, String)>,
    pub roles: BTreeMap<String, Vec<String>>,
}

impl Default for Params {
    fn default() -> Self {
        Params {
            window_days: DEFAULT_WINDOW,
            own_accounts: Vec::new(),
            linked: Vec::new(),
            rejected: Vec::new(),
            roles: BTreeMap::new(),
        }
    }
}

#[derive(Deserialize)]
pub struct Request {
    pub today: Date,
    #[serde(default)]
    pub txs: Vec<Tx>,
    #[serde(default)]
    pub accounts: Vec<Account>,
    #[serde(default)]
    pub params: Params,
}

fn pool_of(role: &str) -> Option<&'static str> {
    match role {
        "income" | "spending" => Some("personal"),
        "shared_household" => Some("household"),
        "side_activity" => Some("activity"),
        "savings" => Some("savings"),
        _ => None,
    }
}

fn class(roles: &BTreeMap<String, Vec<String>>, a: &str, b: &str) -> &'static str {
    let pools = |id: &str| -> BTreeSet<&'static str> {
        roles
            .get(id)
            .map(|v| v.iter().filter_map(|r| pool_of(r)).collect())
            .unwrap_or_default()
    };
    let (pa, pb) = (pools(a), pools(b));
    if !pa.is_empty() && !pb.is_empty() && pa.is_disjoint(&pb) {
        "pool_flow"
    } else {
        "internal"
    }
}

fn find(parent: &mut HashMap<String, String>, x: &str) -> String {
    let mut cur = x.to_string();
    parent.entry(cur.clone()).or_insert_with(|| cur.clone());
    loop {
        let p = parent[&cur].clone();
        if p == cur {
            return cur;
        }
        let gp = parent[&p].clone();
        parent.insert(cur.clone(), gp.clone());
        cur = gp;
    }
}

pub fn own_pairs(r: &Request) -> Result<Value, String> {
    let p = &r.params;
    if !(0..=MAX_WINDOW).contains(&p.window_days) {
        return Err(format!("window_days is 0 to {MAX_WINDOW}"));
    }
    // No list at all: every account in the request is the person's own.
    let mine: Option<HashSet<&str>> = if !p.own_accounts.is_empty() {
        Some(p.own_accounts.iter().map(String::as_str).collect())
    } else if !r.accounts.is_empty() {
        Some(r.accounts.iter().map(|a| a.id.as_str()).collect())
    } else {
        None
    };
    let skip: HashSet<&str> = p.linked.iter().map(String::as_str).collect();
    let rej: HashSet<(&str, &str)> = p
        .rejected
        .iter()
        .map(|(o, i)| (o.as_str(), i.as_str()))
        .collect();
    let el: Vec<&Tx> = r
        .txs
        .iter()
        .filter(|t| {
            mine.as_ref().is_none_or(|m| m.contains(t.account.as_str()))
                && !t.pending
                && t.date <= r.today
                && !matches!(t.tipo.as_str(), "trasferimento" | "investimento")
                && !t.manual_spend
                && !skip.contains(t.id.as_str())
                && t.cents != 0
        })
        .collect();
    let byid: HashMap<&str, &Tx> = el.iter().map(|t| (t.id.as_str(), *t)).collect();
    let mut ins: BTreeMap<(&str, i64), Vec<&Tx>> = BTreeMap::new();
    for t in &el {
        if t.cents > 0 {
            ins.entry((t.currency.as_str(), t.cents))
                .or_default()
                .push(t);
        }
    }
    for v in ins.values_mut() {
        v.sort_by(|a, b| a.id.cmp(&b.id));
    }
    let mut outs: Vec<&Tx> = el.iter().copied().filter(|t| t.cents < 0).collect();
    outs.sort_by(|a, b| a.id.cmp(&b.id));
    let mut edges: Vec<(String, String)> = Vec::new();
    for o in &outs {
        if let Some(cands) = ins.get(&(o.currency.as_str(), -o.cents)) {
            for i in cands {
                if i.account != o.account
                    && (i.date.0 - o.date.0).abs() as i64 <= p.window_days
                    && !rej.contains(&(o.id.as_str(), i.id.as_str()))
                {
                    edges.push((o.id.clone(), i.id.clone()));
                }
            }
        }
    }
    let mut parent: HashMap<String, String> = HashMap::new();
    for (o, i) in &edges {
        let (ro, ri) = (find(&mut parent, o), find(&mut parent, i));
        parent.insert(ro, ri);
    }
    let mut comps: BTreeMap<String, Vec<(String, String)>> = BTreeMap::new();
    for e in &edges {
        let root = find(&mut parent, &e.0);
        comps.entry(root).or_default().push(e.clone());
    }
    let mut pairs: Vec<Value> = Vec::new();
    let mut queue: Vec<(String, String, Value)> = Vec::new();
    let mut neutral: BTreeSet<String> = BTreeSet::new();
    let side = |id: &str| {
        p.roles
            .get(id)
            .is_some_and(|v| v.iter().any(|x| x == "side_activity"))
    };
    for es in comps.values() {
        let o_ids: BTreeSet<&String> = es.iter().map(|e| &e.0).collect();
        let i_ids: BTreeSet<&String> = es.iter().map(|e| &e.1).collect();
        if o_ids.len() == 1 && i_ids.len() == 1 {
            let (o, i) = (
                byid[o_ids.iter().next().unwrap().as_str()],
                byid[i_ids.iter().next().unwrap().as_str()],
            );
            let days = (i.date.0 - o.date.0).abs() as i64;
            let sweep = side(&o.account) && !side(&i.account);
            neutral.insert(o.id.clone());
            neutral.insert(i.id.clone());
            pairs.push(json!({"out": o.id, "in": i.id, "amount_cents": -o.cents, "out_account": o.account,
                "in_account": i.account, "out_day": o.date.to_string(), "in_day": i.date.to_string(), "days": days,
                "class": class(&p.roles, &o.account, &i.account), "kind": if sweep { "sweep" } else { "internal" },
                "state": "auto", "reasons": ["same amount, opposite sign", "both your own accounts", format!("{days} day(s) apart")]}));
        } else {
            let mut sorted = es.clone();
            sorted.sort();
            let opts: Vec<Value> = sorted
                .iter()
                .map(|(o, i)| json!({"out": o, "in": i, "days": (byid[i.as_str()].date.0 - byid[o.as_str()].date.0).abs() as i64}))
                .collect();
            let first_out = (*o_ids.iter().next().unwrap()).clone();
            let first_in = (*i_ids.iter().next().unwrap()).clone();
            let amount = -byid[first_out.as_str()].cents;
            queue.push((
                first_out,
                first_in,
                json!({"outs": o_ids, "ins": i_ids, "amount_cents": amount, "truncated": opts.len() > MAX_OPTIONS,
                       "options": opts.iter().take(MAX_OPTIONS).cloned().collect::<Vec<_>>()}),
            ));
        }
    }
    pairs.sort_by(|a, b| {
        (a["out"].as_str(), a["in"].as_str()).cmp(&(b["out"].as_str(), b["in"].as_str()))
    });
    queue.sort_by(|a, b| (&a.0, &a.1).cmp(&(&b.0, &b.1)));
    Ok(
        json!({"pairs": pairs, "queue": queue.into_iter().map(|q| q.2).collect::<Vec<_>>(),
              "neutral": neutral, "window_days": p.window_days}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::contract::{Limits, handle};

    fn call(v: Value) -> Value {
        serde_json::from_slice(&handle(v.to_string().as_bytes(), &Limits::default()).1).unwrap()
    }

    fn tx(id: &str, day: &str, cents: i64, account: &str) -> Value {
        json!({"id": id, "date": day, "cents": cents, "account": account})
    }

    #[test]
    fn a_lone_pair_is_proposed_and_a_decoy_does_not_pair() {
        let r = call(json!({"v": 1, "op": "own_pairs", "today": "2026-12-10",
            "txs": [tx("a", "2026-12-01", -30000, "cur"), tx("b", "2026-12-02", 30000, "spend"), tx("c", "2026-12-02", 30001, "spend")]}));
        let res = &r["result"];
        assert_eq!(res["pairs"].as_array().unwrap().len(), 1);
        assert_eq!(res["pairs"][0]["days"], 1);
        assert_eq!(res["neutral"], json!(["a", "b"]));
        assert_eq!(res["queue"], json!([]));
    }

    #[test]
    fn two_candidates_are_a_queue_with_nothing_chosen() {
        let r = call(json!({"v": 1, "op": "own_pairs", "today": "2026-12-10",
            "txs": [tx("a", "2026-12-01", -5000, "cur"), tx("b", "2026-12-02", 5000, "spend"), tx("c", "2026-12-03", 5000, "sav")]}));
        assert_eq!(r["result"]["pairs"], json!([]));
        assert_eq!(r["result"]["neutral"], json!([]));
        assert_eq!(
            r["result"]["queue"][0]["options"].as_array().unwrap().len(),
            2
        );
    }

    #[test]
    fn same_account_rejected_linked_and_out_of_window_are_left_alone() {
        let txs = json!([
            tx("a", "2026-12-01", -5000, "cur"),
            tx("b", "2026-12-02", 5000, "cur"),
            tx("c", "2026-12-09", 5000, "spend")
        ]);
        let r = call(json!({"v": 1, "op": "own_pairs", "today": "2026-12-10", "txs": txs}));
        assert_eq!(r["result"]["pairs"], json!([]));
        let r = call(
            json!({"v": 1, "op": "own_pairs", "today": "2026-12-10", "txs": [tx("a", "2026-12-01", -5000, "cur"), tx("c", "2026-12-02", 5000, "spend")],
            "params": {"rejected": [["a", "c"]]}}),
        );
        assert_eq!(r["result"]["pairs"], json!([]));
        let r = call(
            json!({"v": 1, "op": "own_pairs", "today": "2026-12-10", "txs": [tx("a", "2026-12-01", -5000, "cur"), tx("c", "2026-12-02", 5000, "spend")],
            "params": {"linked": ["c"]}}),
        );
        assert_eq!(r["result"]["pairs"], json!([]));
        let e = call(
            json!({"v": 1, "op": "own_pairs", "today": "2026-12-10", "params": {"window_days": 11}}),
        );
        assert_eq!(e["error"]["code"], "bad_request");
    }
}
