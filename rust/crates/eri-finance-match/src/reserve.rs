// SPDX-License-Identifier: MPL-2.0
//! The reserve plan (`docs/dev/eri-finance-cashflow.md` 6, 10.4, slice CF4): the `cf_reserve_plan` op. A port of `plan/cashflow_reserve.py`, held to
//! it by `shared/finance-match-golden` (kind `reserve_plan`). Integer cents only, deterministic, no clock: `today` and the paydays are inputs, so the
//! answer is an estimate. A dated reserve needing `max(0, planned - funded)` is set aside on the paydays from today up to the last one before the due
//! date (at least one) by largest remainder; an irregular bucket sets aside `ceil(annualised / 12)` a month and the total of the buckets never exceeds
//! `irregular_cap_bp` of the person's average monthly discretionary spend (the largest are shown `over_cap`; no figure, no cap).
//!
//! Placement: `docs/dev/eri-finance-cashflow.md` 10.1 puts the future in `eri-finance-engine`; this op is deterministic arithmetic on facts the caller
//! supplies (no randomness, no clock) and is held to the same golden file as the other cash-flow facts, so it lives here and keeps the match contract
//! `eri.finance.match/v1` (additive op). It can move to the engine contract unchanged if 10.1 is applied to the letter.

use crate::date::Date;
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::HashSet;

const DEFAULT_RUNWAY: i64 = 3;
const DEFAULT_CAP_BP: i64 = 1500;
const MAX_ITEMS: usize = 2000;
const MAX_PAYDAYS: usize = 400;
const MAX_CENTS: i64 = 1_000_000_000_000;

fn runway() -> i64 {
    DEFAULT_RUNWAY
}

fn cap_bp() -> i64 {
    DEFAULT_CAP_BP
}

#[derive(Clone, Debug, Deserialize)]
pub struct Reserve {
    pub id: String,
    pub planned_cents: i64,
    #[serde(default)]
    pub funded_cents: i64,
    pub due: Date,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Bucket {
    pub id: String,
    pub annualised_cents: i64,
}

#[derive(Deserialize)]
#[serde(default)]
pub struct Params {
    pub paydays: Vec<Date>,
    #[serde(default = "runway")]
    pub min_runway_periods: i64,
    #[serde(default = "cap_bp")]
    pub irregular_cap_bp: i64,
    pub discretionary_monthly_cents: Option<i64>,
    pub reserves: Vec<Reserve>,
    pub buckets: Vec<Bucket>,
}

impl Default for Params {
    fn default() -> Self {
        Params {
            paydays: Vec::new(),
            min_runway_periods: DEFAULT_RUNWAY,
            irregular_cap_bp: DEFAULT_CAP_BP,
            discretionary_monthly_cents: None,
            reserves: Vec::new(),
            buckets: Vec::new(),
        }
    }
}

#[derive(Deserialize)]
pub struct Request {
    pub today: Date,
    #[serde(default)]
    pub params: Params,
}

fn cdiv(a: i64, b: i64) -> i64 {
    (a + b - 1).div_euclid(b)
}

/// Whole calendar months from today to the due date, at least 1.
fn months_left(today: Date, due: Date) -> i64 {
    let m = (due.year() - today.year()) * 12 + due.month()
        - today.month()
        - i64::from(due.day() < today.day());
    m.max(1)
}

fn check(p: &Params) -> Result<(), String> {
    let money = |v: i64, what: &str| -> Result<(), String> {
        if (0..=MAX_CENTS).contains(&v) {
            Ok(())
        } else {
            Err(format!("{what} is a whole number from 0 to {MAX_CENTS}"))
        }
    };
    if p.paydays.len() > MAX_PAYDAYS || p.paydays.windows(2).any(|w| w[1] <= w[0]) {
        return Err(format!(
            "paydays are at most {MAX_PAYDAYS} dates in increasing order"
        ));
    }
    if !(1..=24).contains(&p.min_runway_periods) {
        return Err("min_runway_periods is a whole number from 1 to 24".into());
    }
    if !(0..=10000).contains(&p.irregular_cap_bp) {
        return Err("irregular_cap_bp is a whole number from 0 to 10000".into());
    }
    if let Some(d) = p.discretionary_monthly_cents {
        money(d, "discretionary_monthly_cents")?;
    }
    if p.reserves.len() + p.buckets.len() > MAX_ITEMS {
        return Err(format!("at most {MAX_ITEMS} reserves and buckets"));
    }
    let mut seen: HashSet<&str> = HashSet::new();
    for r in &p.reserves {
        if r.id.is_empty() || !seen.insert(&r.id) {
            return Err("every reserve and bucket has its own id".into());
        }
        money(r.planned_cents, "planned_cents")?;
        money(r.funded_cents, "funded_cents")?;
    }
    for b in &p.buckets {
        if b.id.is_empty() || !seen.insert(&b.id) {
            return Err("every reserve and bucket has its own id".into());
        }
        money(b.annualised_cents, "annualised_cents")?;
    }
    Ok(())
}

fn plan_one(r: &Reserve, today: Date, paydays: &[Date], runway: i64) -> Value {
    let (a, f) = (r.planned_cents, r.funded_cents);
    let need = (a - f).max(0);
    let mut days: Vec<Date> = paydays
        .iter()
        .copied()
        .filter(|d| *d >= today && *d < r.due)
        .collect();
    let n_raw = days.len() as i64;
    if days.is_empty() {
        days.push(today);
    }
    let n = days.len() as i64;
    let (base, rem) = (need.div_euclid(n), need.rem_euclid(n));
    let mut cum = f.min(a);
    let mut sched = Vec::new();
    let mut acc = Vec::new();
    for (i, d) in days.iter().enumerate() {
        let s = base + i64::from((i as i64) < rem);
        cum += s;
        sched.push(json!({"payday": d.to_string(), "set_aside_cents": s}));
        acc.push(json!({"payday": d.to_string(), "accrued_target_cents": cum}));
    }
    let catch = need > 0 && n_raw < runway;
    let status = if need == 0 {
        "ahead"
    } else if catch {
        "behind"
    } else {
        "on_track"
    };
    json!({"id": r.id, "planned_cents": a, "funded_cents": f, "need_cents": need, "due": r.due.to_string(), "runway_periods": n_raw,
        "schedule": sched, "accrued_target_by_period": acc,
        "per_month_cents": if need > 0 { cdiv(need, months_left(today, r.due)) } else { 0 },
        "catch_up": catch, "status": status})
}

pub fn reserve_plan(r: &Request) -> Result<Value, String> {
    let p = &r.params;
    check(p)?;
    let mut reserves = p.reserves.clone();
    reserves.sort_by(|a, b| a.id.cmp(&b.id));
    let mut buckets = p.buckets.clone();
    buckets.sort_by(|a, b| a.id.cmp(&b.id));
    let res: Vec<Value> = reserves
        .iter()
        .map(|x| plan_one(x, r.today, &p.paydays, p.min_runway_periods))
        .collect();
    // (id, annualised, per month, reserved)
    let mut rows: Vec<(String, i64, i64, bool)> = buckets
        .iter()
        .map(|b| {
            (
                b.id.clone(),
                b.annualised_cents,
                cdiv(b.annualised_cents, 12),
                true,
            )
        })
        .collect();
    let uncapped: i64 = rows.iter().map(|b| b.2).sum();
    let mut total = uncapped;
    let cap = p
        .discretionary_monthly_cents
        .map(|d| d * p.irregular_cap_bp / 10000);
    if let Some(cap) = cap {
        let mut order: Vec<usize> = (0..rows.len()).collect();
        order.sort_by(|&x, &y| rows[y].2.cmp(&rows[x].2).then(rows[x].0.cmp(&rows[y].0)));
        for i in order {
            if total <= cap {
                break;
            }
            rows[i].3 = false;
            total -= rows[i].2;
        }
    }
    let out: Vec<Value> = rows
        .iter()
        .map(|b| json!({"id": b.0, "annualised_cents": b.1, "per_month_cents": b.2, "reserved": b.3, "reason": if b.3 { "" } else { "over_cap" }}))
        .collect();
    Ok(json!({"reserves": res, "buckets": out,
        "irregular": {"total_cents": total, "uncapped_total_cents": uncapped, "cap_cents": cap, "cap_bp": p.irregular_cap_bp,
            "discretionary_monthly_cents": p.discretionary_monthly_cents, "cap_applied": cap.is_some(), "over_cap": rows.iter().any(|b| !b.3)},
        "estimate": true}))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::contract::{Limits, handle};

    fn call(v: Value) -> Value {
        serde_json::from_slice(&handle(v.to_string().as_bytes(), &Limits::default()).1).unwrap()
    }

    #[test]
    fn the_schedule_sums_to_the_need_by_largest_remainder() {
        let r = call(
            json!({"v": 1, "op": "cf_reserve_plan", "today": "2027-01-10", "params": {
            "paydays": ["2027-01-25", "2027-02-25", "2027-03-25", "2027-04-25"],
            "reserves": [{"id": "ins", "planned_cents": 100, "due": "2027-04-30"}]}}),
        );
        let s = &r["result"]["reserves"][0];
        let v: Vec<i64> = s["schedule"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| x["set_aside_cents"].as_i64().unwrap())
            .collect();
        assert_eq!(v, vec![25, 25, 25, 25]);
        let r = call(
            json!({"v": 1, "op": "cf_reserve_plan", "today": "2027-01-10", "params": {
            "paydays": ["2027-01-25", "2027-02-25", "2027-03-25"],
            "reserves": [{"id": "ins", "planned_cents": 100, "due": "2027-04-30"}]}}),
        );
        let v: Vec<i64> = r["result"]["reserves"][0]["schedule"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| x["set_aside_cents"].as_i64().unwrap())
            .collect();
        assert_eq!(v, vec![34, 33, 33]);
        assert_eq!(r["result"]["reserves"][0]["status"], "on_track");
    }

    #[test]
    fn the_cap_drops_the_largest_and_a_total_exactly_at_the_cap_stays() {
        let mk = |disc: i64| {
            call(
                json!({"v": 1, "op": "cf_reserve_plan", "today": "2027-01-10", "params": {
                "discretionary_monthly_cents": disc, "irregular_cap_bp": 1000,
                "buckets": [{"id": "a", "annualised_cents": 120000}, {"id": "b", "annualised_cents": 60000}]}}),
            )
        };
        let at = mk(150000); // per month 10000 + 5000 = 15000 = 10% of 150000
        assert_eq!(at["result"]["irregular"]["over_cap"], false);
        let over = mk(149999);
        assert_eq!(over["result"]["buckets"][0]["reserved"], false);
        assert_eq!(over["result"]["buckets"][1]["reserved"], true);
        assert_eq!(over["result"]["irregular"]["total_cents"], 5000);
    }

    #[test]
    fn bad_input_is_a_bad_request() {
        let e = call(
            json!({"v": 1, "op": "cf_reserve_plan", "today": "2027-01-10", "params": {"paydays": ["2027-02-01", "2027-01-01"]}}),
        );
        assert_eq!(e["error"]["code"], "bad_request");
    }
}
