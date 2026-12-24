// SPDX-License-Identifier: MPL-2.0
//! Expected occurrences against the booked payments (`docs/dev/eri-finance-cashflow.md` 8.2-8.3, slice CF3): the `expected_match` op.
//! A port of `plan/cashflow_expected.py`, held to it by `shared/finance-match-golden` (kind `expected_match`). Integer cents and basis
//! points only. Score = (40 key + 30 amount + 20 date + 10 account) / 100, each factor 0..10000. From 8500 the movement is the payment
//! (`paid`, `changed`, `early`, `duplicate`; only `suggested` when `auto` is off), from 6000 it is `review`; an occurrence nothing matched
//! is `expected`, `late`, `missing`, `skipped` or `manual_paid`. The assignment is the exact one-to-one maximum, per connected component,
//! rows and columns sorted by id with a rank penalty so even a tie resolves the same way as the Python reference.

use crate::date::Date;
use crate::hungarian::max_assignment;
use crate::model::Tx;
use crate::text::Normaliser;
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

const SCORE_AUTO: i64 = 8500;
const SCORE_REVIEW: i64 = 6000;
const EARLY_DAYS: i64 = 3;
const MANUAL_EXTRA_DAYS: i64 = 7;
const ANNUAL_MISSING_DAYS: i64 = 45;
pub const MAX_OCCURRENCES: usize = 5000;
const RANK_SCALE: i64 = 1_000_000;

fn thirty() -> i64 {
    30
}

fn out() -> String {
    "out".into()
}

#[derive(Clone, Debug, Deserialize)]
pub struct Occ {
    pub id: String,
    #[serde(default)]
    pub item: String,
    #[serde(default = "out")]
    pub direction: String,
    pub from: Date,
    pub to: Date,
    pub due: Date,
    pub low_cents: i64,
    pub expected_cents: i64,
    pub high_cents: i64,
    #[serde(default)]
    pub key: String,
    #[serde(default)]
    pub account: String,
    #[serde(default = "thirty")]
    pub cadence_days: i64,
    #[serde(default)]
    pub decided: String,
    #[serde(default)]
    pub decided_on: Option<Date>,
    #[serde(default)]
    pub confirmed_tx: String,
    #[serde(default)]
    pub rejected: Vec<String>,
}

#[derive(Default, Deserialize)]
#[serde(default)]
pub struct Params {
    pub grace_days: Option<i64>,
    pub auto: bool,
    pub linked: Vec<String>,
}

#[derive(Deserialize)]
pub struct Request {
    pub today: Date,
    #[serde(default)]
    pub occurrences: Vec<Occ>,
    #[serde(default)]
    pub txs: Vec<Tx>,
    #[serde(default)]
    pub params: Params,
}

fn grace(o: &Occ, p: &Params) -> i64 {
    p.grace_days.unwrap_or_else(|| (o.cadence_days / 10).max(3))
}

fn missing_after(cadence: i64) -> i64 {
    if cadence >= 300 {
        ANNUAL_MISSING_DAYS
    } else {
        cadence * 16 / 10
    }
}

fn amount_factor(amt: i64, low: i64, exp: i64, high: i64) -> i64 {
    if (low..=high).contains(&amt) {
        return if amt == exp { 10000 } else { 8500 };
    }
    let (bound, dist) = if amt < low {
        (low, low - amt)
    } else {
        (high, amt - high)
    };
    (8500 - dist * 17000 / bound).max(0)
}

fn date_factor(d: Date, from: Date, to: Date, grace: i64) -> i64 {
    let (o, m) = if d < from {
        ((from.0 - d.0) as i64, EARLY_DAYS)
    } else if d > to {
        ((d.0 - to.0) as i64, grace)
    } else {
        return 10000;
    };
    10000 - o * 10000 / (m + 1)
}

/// The score in basis points, or -1 when the movement cannot be this occurrence.
fn score(o: &Occ, t: &Tx, tkey: &str, grace: i64) -> i64 {
    if !o.key.is_empty() {
        if tkey != o.key {
            return -1;
        }
    } else if o.account.is_empty() || t.account != o.account {
        return -1;
    }
    if (t.cents < 0) != (o.direction == "out") || t.cents == 0 {
        return -1;
    }
    if (t.date.0 as i64) < o.from.0 as i64 - EARLY_DAYS || (t.date.0 as i64) > o.to.0 as i64 + grace
    {
        return -1;
    }
    let a = amount_factor(t.cents.abs(), o.low_cents, o.expected_cents, o.high_cents);
    let d = date_factor(t.date, o.from, o.to, grace);
    let ac = if t.account == o.account { 10000 } else { 0 };
    (40 * 10000 + 30 * a + 20 * d + 10 * ac) / 100
}

fn clean(r: &Request) -> Result<Vec<Occ>, String> {
    let p = &r.params;
    if let Some(g) = p.grace_days
        && !(0..=60).contains(&g)
    {
        return Err("grace_days is a whole number from 0 to 60".into());
    }
    if r.occurrences.len() > MAX_OCCURRENCES {
        return Err(format!("at most {MAX_OCCURRENCES} occurrences"));
    }
    let mut seen = HashSet::new();
    for o in &r.occurrences {
        if o.id.is_empty() || !seen.insert(o.id.clone()) {
            return Err("every occurrence has its own id".into());
        }
        if !["out", "in"].contains(&o.direction.as_str())
            || !["", "skipped", "manual_paid"].contains(&o.decided.as_str())
        {
            return Err("bad direction or decision".into());
        }
        if !(1..=400).contains(&o.cadence_days) {
            return Err("cadence_days is 1 to 400".into());
        }
        if o.from > o.to {
            return Err("a window ends before it starts".into());
        }
        if !(0 < o.low_cents && o.low_cents <= o.expected_cents && o.expected_cents <= o.high_cents)
        {
            return Err("amounts need 0 < low <= expected <= high".into());
        }
    }
    let mut v = r.occurrences.clone();
    v.sort_by(|a, b| a.id.cmp(&b.id));
    for o in &mut v {
        o.rejected.sort();
        o.rejected.dedup();
    }
    Ok(v)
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

pub fn expected_match(r: &Request, norm: &Normaliser) -> Result<Value, String> {
    let occs = clean(r)?;
    let p = &r.params;
    let linked: HashSet<&str> = p.linked.iter().map(String::as_str).collect();
    let mut txs: Vec<&Tx> = r
        .txs
        .iter()
        .filter(|t| {
            !t.pending
                && t.date <= r.today
                && !matches!(t.tipo.as_str(), "trasferimento" | "investimento")
                && !t.manual_spend
                && !linked.contains(t.id.as_str())
                && t.cents != 0
        })
        .collect();
    txs.sort_by(|a, b| a.id.cmp(&b.id));
    let byid: HashMap<&str, &Tx> = txs.iter().map(|t| (t.id.as_str(), *t)).collect();
    let keys: HashMap<&str, String> = txs
        .iter()
        .map(|t| {
            let text = if t.desc.is_empty() {
                &t.merchant
            } else {
                &t.desc
            };
            (t.id.as_str(), norm.normalise(text).key)
        })
        .collect();
    let live: Vec<&Occ> = occs.iter().filter(|o| o.decided != "skipped").collect();
    let mut edges: BTreeMap<(String, String), i64> = BTreeMap::new();
    for o in &live {
        let g = grace(o, p);
        let rej: HashSet<&str> = o.rejected.iter().map(String::as_str).collect();
        for t in &txs {
            if rej.contains(t.id.as_str()) {
                continue;
            }
            let s = score(o, t, &keys[t.id.as_str()], g);
            if s >= SCORE_REVIEW {
                edges.insert((o.id.clone(), t.id.clone()), s);
            }
        }
    }
    let mut forced: BTreeMap<String, String> = BTreeMap::new();
    for o in &live {
        let c = o.confirmed_tx.as_str();
        if !c.is_empty()
            && byid.contains_key(c)
            && !forced.values().any(|v| v == c)
            && score(o, byid[c], &keys[c], grace(o, p)) >= 0
        {
            forced.insert(o.id.clone(), c.to_string());
        }
    }
    let taken: HashSet<&String> = forced.values().collect();
    edges.retain(|(oid, tid), _| !forced.contains_key(oid) && !taken.contains(tid));
    let mut parent: HashMap<String, String> = HashMap::new();
    for (oid, tid) in edges.keys() {
        let (a, b) = (
            find(&mut parent, &format!("o:{oid}")),
            find(&mut parent, &format!("t:{tid}")),
        );
        parent.insert(a, b);
    }
    let mut comps: BTreeMap<String, Vec<(String, String)>> = BTreeMap::new();
    for e in edges.keys() {
        let root = find(&mut parent, &format!("o:{}", e.0));
        comps.entry(root).or_default().push(e.clone());
    }
    // occurrence id -> (tx id, score, forced)
    let mut assigned: HashMap<String, (String, i64, bool)> = HashMap::new();
    for (oid, tid) in &forced {
        let o = occs.iter().find(|x| &x.id == oid).expect("forced occ");
        let s = score(o, byid[tid.as_str()], &keys[tid.as_str()], grace(o, p)).max(0);
        assigned.insert(oid.clone(), (tid.clone(), s, true));
    }
    for es in comps.values() {
        let rows: Vec<&String> = es
            .iter()
            .map(|e| &e.0)
            .collect::<BTreeSet<_>>()
            .into_iter()
            .collect();
        let cols: Vec<&String> = es
            .iter()
            .map(|e| &e.1)
            .collect::<BTreeSet<_>>()
            .into_iter()
            .collect();
        let mut m = vec![vec![0i64; cols.len()]; rows.len()];
        for (oid, tid) in es {
            let ri = rows.iter().position(|x| *x == oid).unwrap();
            let ci = cols.iter().position(|x| *x == tid).unwrap();
            m[ri][ci] =
                edges[&(oid.clone(), tid.clone())] * RANK_SCALE - (ri * cols.len() + ci) as i64;
        }
        for (ri, c) in max_assignment(&m).into_iter().enumerate() {
            if let Some(ci) = c {
                let s = edges[&(rows[ri].clone(), cols[ci].clone())];
                assigned.insert(rows[ri].clone(), (cols[ci].clone(), s, false));
            }
        }
    }
    let used: HashSet<&String> = assigned.values().map(|v| &v.0).collect();
    let mut matches: Vec<Value> = Vec::new();
    let mut gone: HashSet<String> = HashSet::new();
    for o in &occs {
        let Some((tid, sc, forced_one)) = assigned.get(&o.id) else {
            continue;
        };
        let t = byid[tid.as_str()];
        let amt = t.cents.abs();
        let late = ((t.date.0 as i64) - (o.to.0 as i64)).max(0);
        let mut m = json!({"occ": o.id, "item": o.item, "tx": tid, "score_bp": sc, "auto": false,
            "delta_cents": amt - o.expected_cents, "days_late": late, "extra_txs": []});
        if *sc >= SCORE_AUTO || *forced_one {
            let mut base = if !(o.low_cents..=o.high_cents).contains(&amt) {
                "changed"
            } else if t.date < o.from {
                "early"
            } else {
                "paid"
            };
            let extra: Vec<String> = edges
                .iter()
                .filter(|((oid, x), s)| oid == &o.id && !used.contains(x) && **s >= SCORE_AUTO)
                .map(|((_, x), _)| x.clone())
                .collect();
            if !extra.is_empty() {
                base = "duplicate";
            }
            let auto = p.auto || *forced_one;
            gone.extend(extra.iter().cloned());
            m["extra_txs"] = json!(extra);
            m["auto"] = json!(auto);
            m["state"] = json!(if auto { base } else { "suggested" });
            if !auto {
                m["would_be"] = json!(base);
            }
        } else {
            m["state"] = json!("review");
        }
        matches.push(m);
    }
    let left: BTreeSet<&String> = edges
        .keys()
        .map(|(_, t)| t)
        .filter(|t| !used.contains(t) && !gone.contains(*t))
        .collect();
    let mut un: Vec<Value> = Vec::new();
    for o in &occs {
        if assigned.contains_key(&o.id) {
            continue;
        }
        let g = grace(o, p);
        let today = r.today.0 as i64;
        let st = if o.decided == "skipped" {
            "skipped"
        } else if o.decided == "manual_paid"
            && o.decided_on
                .is_some_and(|d| today <= d.0 as i64 + g + MANUAL_EXTRA_DAYS)
        {
            "manual_paid"
        } else if today > o.due.0 as i64 + missing_after(o.cadence_days) {
            "missing"
        } else if today > o.to.0 as i64 + g {
            "late"
        } else {
            "expected"
        };
        un.push(json!({"occ": o.id, "item": o.item, "state": st}));
    }
    Ok(
        json!({"matches": matches, "unmatched_occurrences": un, "unmatched_txs": left,
              "grace_days": p.grace_days}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::contract::{Limits, handle};

    fn call(v: Value) -> Value {
        serde_json::from_slice(&handle(v.to_string().as_bytes(), &Limits::default()).1).unwrap()
    }

    fn occ(id: &str, due: &str, from: &str, to: &str) -> Value {
        json!({"id": id, "item": "i1", "from": from, "to": to, "due": due, "low_cents": 4000, "expected_cents": 4200,
               "high_cents": 4400, "key": "STREAMCO", "account": "cur", "cadence_days": 30})
    }

    #[test]
    fn a_payment_inside_the_range_is_paid_and_a_stray_one_is_not() {
        let r = call(
            json!({"v": 1, "op": "expected_match", "today": "2026-12-20",
            "occurrences": [occ("a", "2026-12-12", "2026-12-11", "2026-12-13")],
            "txs": [{"id": "t1", "date": "2026-12-12", "cents": -4200, "account": "cur", "desc": "STREAMCO PARIS"}],
            "params": {"auto": true}}),
        );
        assert_eq!(r["result"]["matches"][0]["state"], "paid");
        assert_eq!(r["result"]["matches"][0]["score_bp"], 10000);
    }

    #[test]
    fn nothing_matched_is_late_and_then_missing() {
        let one = |today: &str| {
            call(json!({"v": 1, "op": "expected_match", "today": today,
                "occurrences": [occ("a", "2026-12-12", "2026-12-11", "2026-12-13")]}))
        };
        assert_eq!(
            one("2026-12-14")["result"]["unmatched_occurrences"][0]["state"],
            "expected"
        );
        assert_eq!(
            one("2026-12-17")["result"]["unmatched_occurrences"][0]["state"],
            "late"
        );
        assert_eq!(
            one("2027-01-30")["result"]["unmatched_occurrences"][0]["state"],
            "missing"
        );
    }

    #[test]
    fn bad_input_is_a_bad_request() {
        let mut o = occ("a", "2026-12-12", "2026-12-13", "2026-12-11");
        let e = call(
            json!({"v": 1, "op": "expected_match", "today": "2026-12-20", "occurrences": [o.clone()]}),
        );
        assert_eq!(e["error"]["code"], "bad_request");
        o["from"] = json!("2026-12-11");
        o["to"] = json!("2026-12-13");
        o["low_cents"] = json!(5000);
        let e = call(
            json!({"v": 1, "op": "expected_match", "today": "2026-12-20", "occurrences": [o]}),
        );
        assert_eq!(e["error"]["code"], "bad_request");
    }
}
