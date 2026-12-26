// SPDX-License-Identifier: MPL-2.0
//! Attribution of joint-account spending to the people behind it.
//!
//! Each person's share is a PARAMETER the person edits (default: an equal split), expressed in
//! integer basis points (10000 = 100%). Precedence per movement: its own override, then the
//! override of the rule that classified it, then the category share, then the default share, all
//! as in force on the movement's date (an effective-dated history). Whole cents are split with
//! the largest-remainder method, so the parts ALWAYS add up to the movement, to the cent, for
//! any number of people.
//!
//! Privacy rules that travel with the numbers: a person flagged `external` is a label-only record
//! of someone outside the household: they receive a part (so the sums close) but are never
//! contacted, never listed in the family block and always flagged `third_party`. The family
//! consolidated view lists only members who switched `family_view` ON (default OFF, reversible,
//! audited): the others have no figure (`null`, not zero). A `viewer` sees other people's
//! per-category rows as totals only, and with no `viewer` at all no per-category cell is returned
//! (`"*"` asks for every person's cells: a trusted server-side use, never a screen).

use crate::date::Date;
use crate::model::{Account, Tx};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{BTreeMap, HashMap, HashSet};

pub const FULL: u32 = 10_000;
pub type Shares = BTreeMap<String, u32>;

#[derive(Clone, Debug, Deserialize)]
pub struct Person {
    pub id: String,
    #[serde(default)]
    pub label: String,
    /// A label-only record of someone outside the household.
    #[serde(default)]
    pub external: bool,
    /// Include this person's figures in the family consolidated view. Default OFF.
    #[serde(default)]
    pub family_view: bool,
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default)]
pub struct ShareSet {
    /// Effective from this day on (absent on the base set: always).
    pub from: Option<Date>,
    pub default: Option<Shares>,
    pub by_category: BTreeMap<String, Shares>,
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default)]
pub struct Config {
    #[serde(flatten)]
    pub base: ShareSet,
    pub history: Vec<ShareSet>,
    pub tx_overrides: BTreeMap<String, Shares>,
    /// `largest` (default): leftover cents go to the largest fractional remainders; `people_order`: to the first people.
    pub remainder: String,
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default)]
pub struct Request {
    pub people: Vec<Person>,
    pub accounts: Vec<Account>,
    pub txs: Vec<Tx>,
    pub config: Config,
    /// Transaction id -> shares imposed by the rule that classified it.
    pub rule_overrides: BTreeMap<String, Shares>,
    /// Transaction id -> category (from classification); else the transaction's own `category`.
    pub categories: BTreeMap<String, String>,
    /// Ids not to attribute (linked transfers).
    pub skip: Vec<String>,
    pub viewer: Option<String>,
}

#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct TxOut {
    pub id: String,
    pub source: String,
    pub shares_bp: BTreeMap<String, u32>,
    pub parts_cents: BTreeMap<String, i64>,
}

fn check_people(people: &[Person]) -> Result<Vec<String>, String> {
    if people.is_empty() {
        return Err("at least one person is needed".into());
    }
    let mut seen = HashSet::new();
    for p in people {
        if p.id.is_empty() || !seen.insert(p.id.as_str()) {
            return Err("people have unique, non-empty ids".into());
        }
    }
    Ok(people.iter().map(|p| p.id.clone()).collect())
}

/// Complete a (possibly partial) share map to basis points per person, in `people` order.
/// Unspecified people share the rest equally; explicit shares must not exceed 10000, and when
/// everybody is explicit they must sum to exactly 10000.
pub fn normalise_shares(people: &[String], s: &Shares) -> Result<Vec<u32>, String> {
    for k in s.keys() {
        if !people.contains(k) {
            return Err("a share names someone who is not in the list of people".into());
        }
    }
    let given: u64 = s.values().map(|v| u64::from(*v)).sum();
    if given > u64::from(FULL) {
        return Err("shares add up to more than 100%".into());
    }
    let free: Vec<usize> = people
        .iter()
        .enumerate()
        .filter(|(_, p)| !s.contains_key(*p))
        .map(|(i, _)| i)
        .collect();
    let mut out: Vec<u32> = people
        .iter()
        .map(|p| s.get(p).copied().unwrap_or(0))
        .collect();
    let rest = FULL - given as u32;
    if free.is_empty() {
        if rest != 0 {
            return Err("shares must add up to exactly 100%".into());
        }
    } else {
        let n = free.len() as u32;
        let (q, r) = (rest / n, rest % n);
        for (k, i) in free.iter().enumerate() {
            out[*i] = q + u32::from((k as u32) < r);
        }
    }
    Ok(out)
}

/// Split `amount` cents by basis points; the parts add up to `amount`. Sign-preserving.
pub fn split_cents(amount: i64, bp: &[u32], largest: bool) -> Vec<i64> {
    let abs = i128::from(amount).abs();
    let mut parts: Vec<i128> = bp
        .iter()
        .map(|b| abs * i128::from(*b) / i128::from(FULL))
        .collect();
    let rems: Vec<i128> = bp
        .iter()
        .map(|b| abs * i128::from(*b) % i128::from(FULL))
        .collect();
    let mut left = abs - parts.iter().sum::<i128>();
    let mut order: Vec<usize> = (0..bp.len()).collect();
    if largest {
        order.sort_by(|&a, &b| rems[b].cmp(&rems[a]).then(a.cmp(&b)));
    }
    for &i in order.iter().cycle().take(bp.len().max(1) * 2) {
        if left == 0 {
            break;
        }
        if bp[i] > 0 || bp.iter().all(|b| *b == 0) {
            parts[i] += 1;
            left -= 1;
        }
    }
    let sign = if amount < 0 { -1 } else { 1 };
    parts.into_iter().map(|p| (p as i64) * sign).collect()
}

fn effective<'a>(cfg: &'a Config, day: Date, category: &str) -> (Option<&'a Shares>, bool) {
    // Overlay of the base set and every history entry in force on `day`, oldest first.
    let mut hist: Vec<&ShareSet> = cfg
        .history
        .iter()
        .filter(|h| h.from.is_none_or(|f| f <= day))
        .collect();
    hist.sort_by_key(|h| h.from);
    let mut default = cfg.base.default.as_ref();
    let mut cat = cfg.base.by_category.get(category);
    for h in hist {
        if let Some(d) = &h.default {
            default = Some(d);
        }
        if let Some(c) = h.by_category.get(category) {
            cat = Some(c);
        }
    }
    match cat {
        Some(c) => (Some(c), true),
        None => (default, false),
    }
}

pub fn attribute(req: &Request) -> Result<Value, String> {
    let ids = check_people(&req.people)?;
    let largest = match req.config.remainder.as_str() {
        "" | "largest" => true,
        "people_order" => false,
        _ => return Err("remainder is largest or people_order".into()),
    };
    let external: HashSet<&str> = req
        .people
        .iter()
        .filter(|p| p.external)
        .map(|p| p.id.as_str())
        .collect();
    // Validate every parameter up front: a bad share set is refused, never silently skipped.
    let mut all_sets: Vec<&Shares> = Vec::new();
    for s in std::iter::once(&req.config.base).chain(req.config.history.iter()) {
        all_sets.extend(s.default.iter());
        all_sets.extend(s.by_category.values());
    }
    all_sets.extend(req.config.tx_overrides.values());
    all_sets.extend(req.rule_overrides.values());
    for s in all_sets {
        normalise_shares(&ids, s)?;
    }
    let acc: HashMap<&str, &Account> = req.accounts.iter().map(|a| (a.id.as_str(), a)).collect();
    let skip: HashSet<&str> = req.skip.iter().map(String::as_str).collect();
    let equal: Vec<u32> = normalise_shares(&ids, &Shares::new())?;
    let mut rows: Vec<TxOut> = Vec::new();
    let mut seen = HashSet::new();
    let mut by_person: BTreeMap<String, (i64, i64, u64)> = BTreeMap::new(); // out, in, count
    let mut matrix: BTreeMap<(String, String, String), i64> = BTreeMap::new();
    let (mut total, mut unattributed) = (0i64, 0i64);
    let mut skipped = 0usize;
    for t in &req.txs {
        if !seen.insert(t.id.as_str()) {
            return Err("duplicate transaction id".into());
        }
        if skip.contains(t.id.as_str()) {
            skipped += 1;
            continue;
        }
        let Some(a) = acc.get(t.account.as_str()) else {
            return Err("a transaction names an unknown account".into());
        };
        let category = req
            .categories
            .get(&t.id)
            .cloned()
            .unwrap_or_else(|| t.category.clone());
        let (source, bp): (String, Option<Vec<u32>>) = if !a.joint {
            if a.person.is_empty() || !ids.contains(&a.person) {
                ("unassigned".into(), None)
            } else {
                let v = ids
                    .iter()
                    .map(|p| if *p == a.person { FULL } else { 0 })
                    .collect();
                ("owner".into(), Some(v))
            }
        } else if let Some(s) = req.config.tx_overrides.get(&t.id) {
            ("tx_override".into(), Some(normalise_shares(&ids, s)?))
        } else if let Some(s) = req.rule_overrides.get(&t.id) {
            ("rule".into(), Some(normalise_shares(&ids, s)?))
        } else {
            match effective(&req.config, t.date, &category) {
                (Some(s), true) => ("category".into(), Some(normalise_shares(&ids, s)?)),
                (Some(s), false) => ("default".into(), Some(normalise_shares(&ids, s)?)),
                (None, _) => ("equal".into(), Some(equal.clone())),
            }
        };
        total += t.cents;
        let Some(bp) = bp else {
            unattributed += t.cents;
            rows.push(TxOut {
                id: t.id.clone(),
                source,
                shares_bp: BTreeMap::new(),
                parts_cents: BTreeMap::new(),
            });
            continue;
        };
        let parts = split_cents(t.cents, &bp, largest);
        let month = t.date.month_key();
        for (i, p) in ids.iter().enumerate() {
            let e = by_person.entry(p.clone()).or_default();
            if parts[i] < 0 {
                e.0 += -parts[i];
            } else {
                e.1 += parts[i];
            }
            if bp[i] > 0 {
                e.2 += 1;
            }
            *matrix
                .entry((p.clone(), category.clone(), month.clone()))
                .or_default() += parts[i];
        }
        rows.push(TxOut {
            id: t.id.clone(),
            source,
            shares_bp: ids.iter().cloned().zip(bp.iter().copied()).collect(),
            parts_cents: ids.iter().cloned().zip(parts.iter().copied()).collect(),
        });
    }
    let attributed: i64 = matrix.values().sum();
    let viewer = req.viewer.as_deref();
    let flag = |p: &str| json!(external.contains(p));
    let person_rows: Vec<Value> = ids
        .iter()
        .map(|p| {
            let (o, i, n) = by_person.get(p).copied().unwrap_or_default();
            json!({"person": p, "out_cents": o, "in_cents": i, "net_cents": i - o, "count": n, "third_party": flag(p)})
        })
        .collect();
    let cells: Vec<Value> = matrix
        .iter()
        .filter(|((p, _, _), _)| viewer.is_some_and(|v| v == "*" || v == p))
        .map(|((p, c, m), v)| json!({"person": p, "category": c, "month": m, "cents": v}))
        .collect();
    // The family block: opted-in, non-external members only; the others have no figure (null).
    let family: Vec<Value> = req
        .people
        .iter()
        .filter(|p| !p.external)
        .map(|p| {
            if p.family_view {
                let (o, i, _) = by_person.get(&p.id).copied().unwrap_or_default();
                json!({"person": p.id, "totals": {"out_cents": o, "in_cents": i, "net_cents": i - o}})
            } else {
                json!({"person": p.id, "totals": Value::Null})
            }
        })
        .collect();
    Ok(json!({
        "rows": rows,
        "by_person": person_rows,
        "cells": cells,
        "cells_visible_to": viewer,
        "family": {"members": family, "excludes": req.people.iter().filter(|p| !p.external && !p.family_view).map(|p| p.id.clone()).collect::<Vec<_>>()},
        "totals": {"total_cents": total, "attributed_cents": attributed, "unattributed_cents": unattributed, "skipped": skipped,
                    "closes": total == attributed + unattributed},
    }))
}

/// The audit line of a change of the family-view switch: who, what, when. Never an amount.
pub fn family_view_change(
    people: &mut [Person],
    person: &str,
    include: bool,
    actor: &str,
    at: &str,
) -> Result<Value, String> {
    let p = people
        .iter_mut()
        .find(|p| p.id == person)
        .ok_or("unknown person")?;
    if p.external {
        return Err("a label-only record of an outside person has no settings".into());
    }
    let before = p.family_view;
    p.family_view = include;
    Ok(
        json!({"action": if include { "family_view_on" } else { "family_view_off" }, "person": person,
              "actor": actor, "at": at, "changed": before != include}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;

    fn tx(id: &str, date: &str, cents: i64, account: &str, cat: &str) -> Tx {
        Tx {
            id: id.into(),
            date: Date::parse(date).unwrap(),
            cents,
            account: account.into(),
            desc: String::new(),
            merchant: String::new(),
            category: cat.into(),
            currency: "EUR".into(),
            pending: false,
            manual_spend: false,
            kind: String::new(),
            tipo: String::new(),
        }
    }

    fn pers(id: &str) -> Person {
        Person {
            id: id.into(),
            label: String::new(),
            external: false,
            family_view: false,
        }
    }

    fn joint() -> Account {
        Account {
            id: "j".into(),
            name: "joint".into(),
            kind: "bank".into(),
            mask: String::new(),
            currency: "EUR".into(),
            is_card: false,
            holders: vec![],
            person: String::new(),
            joint: true,
        }
    }

    fn sh(v: &[(&str, u32)]) -> Shares {
        v.iter().map(|(k, x)| ((*k).to_string(), *x)).collect()
    }

    #[test]
    fn equal_default_odd_cent_and_negative_sign() {
        let bp = normalise_shares(&["a".into(), "b".into()], &Shares::new()).unwrap();
        assert_eq!(bp, vec![5000, 5000]);
        let p = split_cents(-101, &bp, true);
        assert_eq!(p.iter().sum::<i64>(), -101);
        assert_eq!(p, vec![-51, -50]);
        let p3 = split_cents(
            100,
            &normalise_shares(&["a".into(), "b".into(), "c".into()], &Shares::new()).unwrap(),
            true,
        );
        assert_eq!(p3, vec![34, 33, 33]);
    }

    #[test]
    fn partial_share_gives_the_rest_to_the_others() {
        let ppl: Vec<String> = ["a", "b", "c"].iter().map(|s| s.to_string()).collect();
        assert_eq!(
            normalise_shares(&ppl, &sh(&[("a", 6000)])).unwrap(),
            vec![6000, 2000, 2000]
        );
        assert!(normalise_shares(&ppl, &sh(&[("a", 6000), ("b", 3000), ("c", 500)])).is_err());
        assert!(normalise_shares(&ppl, &sh(&[("a", 6000), ("b", 5000)])).is_err());
        assert!(normalise_shares(&ppl, &sh(&[("z", 100)])).is_err());
    }

    #[test]
    fn precedence_history_and_family_block() {
        let mut req = Request {
            people: vec![
                pers("a"),
                pers("b"),
                Person {
                    external: true,
                    ..pers("x")
                },
            ],
            accounts: vec![joint()],
            txs: vec![
                tx("t1", "2026-01-10", -10_000, "j", "Groceries"),
                tx("t2", "2026-07-10", -10_000, "j", "Groceries"),
                tx("t3", "2026-07-10", -10_000, "j", "Home"),
                tx("t4", "2026-07-10", -10_000, "j", "Home"),
            ],
            ..Request::default()
        };
        req.people[2].family_view = true; // an external record can never enter the family view
        req.config.base.default = Some(sh(&[("a", 5000), ("b", 5000)]));
        req.config.history.push(ShareSet {
            from: Date::parse("2026-06-01"),
            default: Some(sh(&[("a", 7000), ("b", 3000)])),
            ..ShareSet::default()
        });
        req.config
            .base
            .by_category
            .insert("Home".into(), sh(&[("a", 2000), ("b", 8000)]));
        req.config
            .tx_overrides
            .insert("t4".into(), sh(&[("a", 10_000), ("b", 0)]));
        let r = attribute(&req).unwrap();
        let row = |i: usize| r["rows"][i].clone();
        assert_eq!(row(0)["parts_cents"]["a"], -5000);
        assert_eq!(row(1)["parts_cents"]["a"], -7000);
        assert_eq!(row(2)["source"], "category");
        assert_eq!(row(3)["source"], "tx_override");
        assert_eq!(r["totals"]["closes"], true);
        assert_eq!(r["totals"]["total_cents"], -40_000);
        // Family: everybody OFF by default; the external label is never listed.
        assert_eq!(r["family"]["members"].as_array().unwrap().len(), 2);
        assert!(r["family"]["members"][0]["totals"].is_null());
        assert_eq!(r["by_person"][2]["third_party"], true);
    }

    #[test]
    fn viewer_sees_others_as_totals_only() {
        let req = Request {
            people: vec![pers("a"), pers("b")],
            accounts: vec![joint()],
            txs: vec![tx("t1", "2026-01-10", -10_000, "j", "Health")],
            viewer: Some("a".into()),
            ..Request::default()
        };
        let r = attribute(&req).unwrap();
        assert!(
            r["cells"]
                .as_array()
                .unwrap()
                .iter()
                .all(|c| c["person"] == "a")
        );
        assert_eq!(r["by_person"][1]["out_cents"], 5000);
    }

    #[test]
    fn family_view_switch_is_audited_and_reversible() {
        let mut ppl = vec![
            pers("a"),
            Person {
                external: true,
                ..pers("x")
            },
        ];
        let l = family_view_change(&mut ppl, "a", true, "a", "2026-12-22T10:00:00Z").unwrap();
        assert_eq!(l["action"], "family_view_on");
        assert!(ppl[0].family_view);
        let l = family_view_change(&mut ppl, "a", false, "a", "2026-12-22T10:01:00Z").unwrap();
        assert_eq!(l["action"], "family_view_off");
        assert!(family_view_change(&mut ppl, "x", true, "a", "t").is_err());
        assert!(!l.to_string().contains("cents"));
    }

    proptest! {
        #[test]
        fn parts_always_sum_to_the_total(amount in -10_000_000_000i64..10_000_000_000, n in 1usize..7, seed in proptest::collection::vec(0u32..10_000, 6)) {
            let ppl: Vec<String> = (0..n).map(|i| format!("p{i}")).collect();
            let given: Shares = ppl.iter().take(n.saturating_sub(1)).enumerate()
                .map(|(i, p)| (p.clone(), seed[i] / n as u32)).collect();
            let bp = normalise_shares(&ppl, &given).unwrap();
            prop_assert_eq!(bp.iter().sum::<u32>(), FULL);
            for largest in [true, false] {
                let parts = split_cents(amount, &bp, largest);
                prop_assert_eq!(parts.iter().sum::<i64>(), amount);
                prop_assert!(parts.iter().all(|p| (*p >= 0) == (amount >= 0) || *p == 0));
                // idempotent
                prop_assert_eq!(&parts, &split_cents(amount, &bp, largest));
            }
        }

        #[test]
        fn a_zero_share_never_receives_a_cent(amount in 1i64..1_000_000, a in 1u32..10_000) {
            let ppl: Vec<String> = vec!["a".into(), "b".into(), "c".into()];
            let s = sh(&[("a", a), ("b", FULL - a), ("c", 0)]);
            let parts = split_cents(amount, &normalise_shares(&ppl, &s).unwrap(), true);
            prop_assert_eq!(parts[2], 0);
        }
    }
}
