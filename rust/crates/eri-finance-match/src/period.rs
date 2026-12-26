// SPDX-License-Identifier: MPL-2.0
//! The pay period derived from the income account, and the account-role suggestions
//! (docs/dev/eri-finance-cashflow.md 3.1, 3.9, 4). A port of `plan/cashflow_period.py` held to
//! `shared/finance-match-golden`; the clock is `today`, money is integer cents, confidences are
//! integer basis points, so the two sides agree to the digit.
//!
//! Inflows of the income accounts (transfers, investments, pending movements and refunds left out)
//! are grouped by merchant key and account. Of each group the last 12 booked days are fitted, in this
//! order, to the first rule that explains at least 80% of them: `last_business_day`, `nth_weekday`,
//! `every_n_weeks`, `shifted`, `day_of_month`; none fits: `irregular` (a window from the observed
//! gaps). Only a regular primary of confidence 0.60 or more defines the period (`schedule`); anything
//! else is the declared `fallback`. Suggestions never apply themselves.

use crate::date::{Date, business_days_between, days_in_month};
use crate::model::{Account, Tx};
use crate::sha1::sha1_hex12;
use crate::text::Normaliser;
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

const MIN_CONF_BP: i64 = 6000;
const MAX_LATE_DAYS: i64 = 14;
const FALLBACK_DAYS: i64 = 31;
const EXPLAIN_PCT: i64 = 80;
const MAX_OCCURRENCES: usize = 12;
const MIN_OCCURRENCES: usize = 3;
const REFUND_DAYS: i64 = 30;
const SMALL_DEBIT_CENTS: i64 = 20_000;
const SMALL_DEBIT_DAYS: i64 = 90;
const SMALL_DEBIT_MIN: i64 = 5;
const RULES: [&str; 5] = [
    "last_business_day",
    "nth_weekday",
    "every_n_weeks",
    "shifted",
    "day_of_month",
];

type Hol = HashSet<Date>;

#[derive(Deserialize)]
#[serde(default)]
pub struct Params {
    pub holidays: Vec<Date>,
    pub mode: String,
    pub day: Option<i64>,
    pub primary: String,
    pub income_accounts: Vec<String>,
    pub side_activity: Vec<String>,
    pub joint: Vec<String>,
}

impl Default for Params {
    fn default() -> Self {
        Params {
            holidays: Vec::new(),
            mode: "auto".into(),
            day: None,
            primary: String::new(),
            income_accounts: Vec::new(),
            side_activity: Vec::new(),
            joint: Vec::new(),
        }
    }
}

#[derive(Deserialize)]
pub struct PayRequest {
    pub today: Date,
    #[serde(default)]
    pub txs: Vec<Tx>,
    #[serde(default)]
    pub accounts: Vec<Account>,
    #[serde(default)]
    pub params: Params,
}

#[derive(Deserialize)]
pub struct StreamIn {
    pub account: String,
    pub rule: String,
    pub confidence_bp: i64,
}

#[derive(Deserialize)]
pub struct RolesRequest {
    pub today: Date,
    #[serde(default)]
    pub txs: Vec<Tx>,
    #[serde(default)]
    pub accounts: Vec<Account>,
    #[serde(default)]
    pub streams: Vec<StreamIn>,
    #[serde(default)]
    pub params: Params,
}

fn dim(y: i64, m: i64) -> i64 {
    days_in_month(y, m)
}

fn clamp(y: i64, m: i64, day: i64) -> Date {
    Date::from_ymd(y, m, day.min(dim(y, m))).unwrap_or(Date(0))
}

fn month_add(y: i64, m: i64, k: i64) -> (i64, i64) {
    let n = y * 12 + (m - 1) + k;
    (n.div_euclid(12), n.rem_euclid(12) + 1)
}

fn is_business(d: Date, hol: &Hol) -> bool {
    d.weekday() < 5 && !hol.contains(&d)
}

fn prev_business(mut d: Date, hol: &Hol) -> Date {
    while !is_business(d, hol) {
        d = d.add_days(-1);
    }
    d
}

fn last_business_day(y: i64, m: i64, hol: &Hol) -> Date {
    prev_business(clamp(y, m, dim(y, m)), hol)
}

fn nth_weekday(y: i64, m: i64, wd: i64, n: i64) -> Option<Date> {
    let first = clamp(y, m, 1);
    let d = first.add_days((wd - first.weekday()).rem_euclid(7) + 7 * (n - 1));
    (d.month() == m).then_some(d)
}

fn median(v: &[i64]) -> i64 {
    let mut s = v.to_vec();
    s.sort_unstable();
    let n = s.len();
    if n % 2 == 1 {
        s[n / 2]
    } else {
        (s[n / 2 - 1] + s[n / 2]).div_euclid(2)
    }
}

#[derive(Clone, Copy, Default)]
struct Anchor {
    day: i64,
    n: i64,
    weekday: i64,
    days: i64,
    gap_median: i64,
    gap_p10: i64,
    gap_p90: i64,
}

fn expected(rule: &str, a: &Anchor, y: i64, m: i64, hol: &Hol) -> Option<Date> {
    match rule {
        "last_business_day" => Some(last_business_day(y, m, hol)),
        "nth_weekday" => nth_weekday(y, m, a.weekday, a.n),
        "shifted" => Some(prev_business(clamp(y, m, a.day), hol)),
        "day_of_month" => Some(clamp(y, m, a.day)),
        _ => None,
    }
}

fn tolerance(rule: &str) -> i64 {
    i64::from(rule == "day_of_month")
}

/// `shifted`: did the pay of this month (or, moved back over a weekend or a holiday, of the NEXT month) land on `d`?
/// Whether the date was really moved off its nominal day, or `None` when it does not explain `d`.
fn shift_hit(a: &Anchor, d: Date, hol: &Hol) -> Option<bool> {
    for k in 0..2 {
        let (y, m) = month_add(d.year(), d.month(), k);
        let nominal = clamp(y, m, a.day);
        if prev_business(nominal, hol) == d {
            return Some(nominal != d);
        }
    }
    None
}

fn explains(rule: &str, a: &Anchor, d: Date, hol: &Hol) -> bool {
    if rule == "shifted" {
        return shift_hit(a, d, hol).is_some();
    }
    match expected(rule, a, d.year(), d.month(), hol) {
        None => false,
        Some(e) => {
            if tolerance(rule) > 0 {
                business_days_between(d, e, hol) <= tolerance(rule)
            } else {
                d == e
            }
        }
    }
}

fn fit_monthly(rule: &str, days: &[Date], hol: &Hol) -> Option<(Anchor, usize)> {
    let cands: Vec<Anchor> = match rule {
        "last_business_day" => vec![Anchor::default()],
        "nth_weekday" => days
            .iter()
            .map(|d| ((d.day() - 1) / 7 + 1, d.weekday()))
            .filter(|(n, _)| *n <= 4)
            .collect::<BTreeSet<_>>()
            .into_iter()
            .map(|(n, w)| Anchor {
                n,
                weekday: w,
                ..Anchor::default()
            })
            .collect(),
        "shifted" => days
            .iter()
            .flat_map(|d| (0..=2).map(move |k| (d.day() + k).min(31)))
            .collect::<BTreeSet<_>>()
            .into_iter()
            .map(|day| Anchor {
                day,
                ..Anchor::default()
            })
            .collect(),
        "day_of_month" => days
            .iter()
            .map(|d| d.day())
            .collect::<BTreeSet<_>>()
            .into_iter()
            .map(|day| Anchor {
                day,
                ..Anchor::default()
            })
            .collect(),
        _ => Vec::new(),
    };
    let mut best: Option<(Anchor, usize)> = None;
    for a in cands {
        let hit = days.iter().filter(|d| explains(rule, &a, **d, hol)).count();
        if rule == "shifted" {
            let moved = days.iter().any(|d| shift_hit(&a, *d, hol) == Some(true));
            if !moved {
                continue;
            }
        }
        if best.as_ref().is_none_or(|b| hit > b.1) {
            best = Some((a, hit));
        }
    }
    best
}

fn next_monthly(rule: &str, a: &Anchor, last: Date, hol: &Hol) -> Date {
    for k in 0..4 {
        let (yy, mm) = month_add(last.year(), last.month(), k);
        if let Some(e) = expected(rule, a, yy, mm, hol)
            && e > last
        {
            return e;
        }
    }
    last.add_days(30)
}

struct Stream {
    id: String,
    key: String,
    account: String,
    rule: &'static str,
    anchor: Anchor,
    jitter: i64,
    conf: i64,
    n: usize,
    last: Date,
    next: Date,
    median: i64,
    primary: bool,
}

impl Stream {
    fn window_end(&self) -> Date {
        self.next.add_days(self.jitter)
    }

    fn anchor_json(&self) -> Value {
        match self.rule {
            "shifted" | "day_of_month" => json!({"day": self.anchor.day}),
            "nth_weekday" => json!({"n": self.anchor.n, "weekday": self.anchor.weekday}),
            "every_n_weeks" => json!({"days": self.anchor.days}),
            "irregular" => {
                json!({"gap_median": self.anchor.gap_median, "gap_p10": self.anchor.gap_p10, "gap_p90": self.anchor.gap_p90})
            }
            _ => json!({}),
        }
    }

    fn out(&self) -> Value {
        json!({"id": self.id, "key": self.key, "account": self.account, "rule": self.rule, "anchor": self.anchor_json(),
               "jitter_days": self.jitter, "confidence_bp": self.conf, "confidence": self.conf as f64 / 10000.0, "primary": self.primary,
               "n": self.n, "last_date": self.last.to_string(), "next_date": self.next.to_string(), "median_cents": self.median})
    }
}

fn fit(days: &[Date], hol: &Hol) -> (&'static str, Anchor, i64, i64, Date) {
    let n = days.len() as i64;
    let gaps: Vec<i64> = days
        .windows(2)
        .map(|w| i64::from(w[1].0) - i64::from(w[0].0))
        .collect();
    for rule in RULES {
        if rule == "every_n_weeks" {
            let mut best: Option<(i64, i64)> = None;
            for w in [7, 14, 28] {
                let hit = gaps.iter().filter(|g| (**g - w).abs() <= 1).count() as i64;
                if best.is_none_or(|b| hit > b.1) {
                    best = Some((w, hit));
                }
            }
            if let Some((w, hit)) = best
                && hit * 100 >= EXPLAIN_PCT * gaps.len() as i64
            {
                let a = Anchor {
                    days: w,
                    ..Anchor::default()
                };
                return (
                    rule,
                    a,
                    1,
                    hit * 10000 / gaps.len() as i64,
                    days[days.len() - 1].add_days(w),
                );
            }
            continue;
        }
        let Some((a, hit)) = fit_monthly(rule, days, hol) else {
            continue;
        };
        if hit as i64 * 100 >= EXPLAIN_PCT * n {
            let nxt = next_monthly(rule, &a, days[days.len() - 1], hol);
            return (rule, a, tolerance(rule), hit as i64 * 10000 / n, nxt);
        }
    }
    let mut s = gaps.clone();
    s.sort_unstable();
    let len = s.len() as i64;
    let at = |p: i64| s[(((p * len + 99) / 100) - 1).max(0) as usize];
    let (lo, hi, mid) = (at(10), at(90), median(&gaps));
    let a = Anchor {
        gap_median: mid,
        gap_p10: lo,
        gap_p90: hi,
        ..Anchor::default()
    };
    (
        "irregular",
        a,
        (hi - lo + 1) / 2,
        0,
        days[days.len() - 1].add_days(mid),
    )
}

fn stability_bp(a: &[i64]) -> i64 {
    let med = median(a);
    if med <= 0 {
        return 0;
    }
    let ok = a
        .iter()
        .filter(|x| (**x - med).abs() * 100 <= 8 * med)
        .count() as i64;
    ok * 10000 / a.len() as i64
}

fn allowed_accounts(accounts: &[Account], explicit: &[String]) -> Option<HashSet<String>> {
    if !explicit.is_empty() {
        return Some(explicit.iter().cloned().collect());
    }
    if accounts.is_empty() {
        return None;
    }
    Some(
        accounts
            .iter()
            .filter(|a| !a.is_card && matches!(a.kind.as_str(), "bank" | "cash" | "other"))
            .map(|a| a.id.clone())
            .collect(),
    )
}

fn moves_no_money(t: &Tx) -> bool {
    matches!(t.tipo.as_str(), "trasferimento" | "investimento")
}

/// Credits of the income accounts with their merchant key; a refund (same payee spent within 30 days)
/// and a movement with no key carry the empty key.
fn inflows<'a>(
    txs: &'a [Tx],
    today: Date,
    allowed: &Option<HashSet<String>>,
    n: &Normaliser,
) -> Vec<(&'a Tx, String)> {
    let mut spend: HashMap<(String, String), Vec<Date>> = HashMap::new();
    let mut keyed: Vec<(&Tx, String)> = Vec::new();
    for t in txs {
        if moves_no_money(t) || t.pending || t.date > today {
            continue;
        }
        let src = if t.desc.is_empty() {
            &t.merchant
        } else {
            &t.desc
        };
        let key = n.normalise(src).key;
        if t.cents < 0 && !key.is_empty() {
            spend
                .entry((key.clone(), t.account.clone()))
                .or_default()
                .push(t.date);
        }
        if t.cents > 0 && allowed.as_ref().is_none_or(|s| s.contains(&t.account)) {
            keyed.push((t, key));
        }
    }
    keyed
        .into_iter()
        .map(|(t, key)| {
            let refund = spend
                .get(&(key.clone(), t.account.clone()))
                .is_some_and(|v| {
                    v.iter().any(|d| {
                        (0..=REFUND_DAYS).contains(&(i64::from(t.date.0) - i64::from(d.0)))
                    })
                });
            (t, if refund { String::new() } else { key })
        })
        .collect()
}

fn detect_streams(
    txs: &[Tx],
    today: Date,
    allowed: &Option<HashSet<String>>,
    hol: &Hol,
    pick: &str,
    n: &Normaliser,
) -> Vec<Stream> {
    let mut groups: BTreeMap<(String, String), BTreeMap<Date, i64>> = BTreeMap::new();
    for (t, key) in inflows(txs, today, allowed, n) {
        if !key.is_empty() {
            *groups
                .entry((key, t.account.clone()))
                .or_default()
                .entry(t.date)
                .or_insert(0) += t.cents;
        }
    }
    let mut out: Vec<Stream> = Vec::new();
    for ((key, acc), by_day) in groups {
        let all: Vec<Date> = by_day.keys().copied().collect();
        let days: Vec<Date> = all[all.len().saturating_sub(MAX_OCCURRENCES)..].to_vec();
        if days.len() < MIN_OCCURRENCES {
            continue;
        }
        let amounts: Vec<i64> = days.iter().map(|d| by_day[d]).collect();
        let (rule, anchor, jitter, share, nxt) = fit(&days, hol);
        let count_bp = days.len().min(MAX_OCCURRENCES) as i64 * 10000 / MAX_OCCURRENCES as i64;
        let conf = (5000 * share + 2000 * count_bp + 3000 * stability_bp(&amounts)) / 10000;
        out.push(Stream {
            id: sha1_hex12(format!("{key}|{acc}|in|pay").as_bytes()),
            key,
            account: acc,
            rule,
            anchor,
            jitter,
            conf,
            n: days.len(),
            last: days[days.len() - 1],
            next: nxt,
            median: median(&amounts),
            primary: false,
        });
    }
    let regular = |s: &&Stream| s.rule != "irregular" && s.conf >= MIN_CONF_BP;
    let chosen: Option<String> = out
        .iter()
        .filter(regular)
        .find(|s| s.id == pick)
        .or_else(|| {
            out.iter()
                .filter(regular)
                .min_by(|a, b| (-a.median * a.conf, &a.id).cmp(&(-b.median * b.conf, &b.id)))
        })
        .map(|s| s.id.clone());
    for s in &mut out {
        s.primary = chosen.as_deref() == Some(s.id.as_str());
    }
    out.sort_by(|a, b| {
        (!a.primary, -a.median * a.conf, &a.id).cmp(&(!b.primary, -b.median * b.conf, &b.id))
    });
    out
}

fn following(s: &Stream, after: Date, hol: &Hol) -> Date {
    match s.rule {
        "every_n_weeks" => after.add_days(s.anchor.days),
        "irregular" => after.add_days(s.anchor.gap_median),
        r => next_monthly(r, &s.anchor, after, hol),
    }
}

fn boundaries(day: i64, today: Date) -> (Date, Date) {
    let here = clamp(today.year(), today.month(), day);
    if here <= today {
        let (ny, nm) = month_add(today.year(), today.month(), 1);
        (here, clamp(ny, nm, day))
    } else {
        let (py, pm) = month_add(today.year(), today.month(), -1);
        (clamp(py, pm, day), here)
    }
}

fn span(a: Date, b: Date) -> i64 {
    i64::from(b.0) - i64::from(a.0)
}

pub fn pay_period(r: &PayRequest) -> Result<Value, String> {
    let p = &r.params;
    let hol: Hol = p.holidays.iter().copied().collect();
    let norm = Normaliser::new(&[])?;
    let allowed = allowed_accounts(&r.accounts, &p.income_accounts);
    let streams = detect_streams(&r.txs, r.today, &allowed, &hol, &p.primary, &norm);
    let today = r.today;
    let (mut note, mut late, mut conf) = ("", 0, 0);
    let (start, end, basis);
    match p.mode.as_str() {
        "manual_day" => {
            let d = p
                .day
                .filter(|d| (1..=31).contains(d))
                .ok_or("day is 1 to 31")?;
            (start, end) = boundaries(d, today);
            (basis, conf) = ("manual", 10000);
        }
        "calendar_month" => {
            (start, end) = boundaries(1, today);
            (basis, conf) = ("manual", 10000);
        }
        "auto" => {
            let prim = streams.iter().find(|s| s.primary);
            if let Some(s) = prim {
                start = s.last;
                conf = s.conf;
                let wend = s.window_end();
                if today <= wend {
                    basis = "schedule";
                    end = s.next.max(today);
                } else if span(wend, today) <= MAX_LATE_DAYS {
                    basis = "schedule";
                    end = today;
                    late = span(wend, today);
                    note = "payday_not_seen";
                } else {
                    let fol = following(s, s.next, &hol);
                    let cap = today.add_days(FALLBACK_DAYS);
                    end = if fol > today { fol.min(cap) } else { cap };
                    basis = "fallback";
                    note = "no_regular_payday";
                }
            } else {
                basis = "fallback";
                note = "no_regular_payday";
                let credits = inflows(&r.txs, today, &allowed, &norm)
                    .into_iter()
                    .filter(|(_, k)| !k.is_empty())
                    .map(|(t, _)| t.date)
                    .max();
                start = credits.unwrap_or(today);
                let best = streams
                    .iter()
                    .filter(|s| s.rule == "irregular")
                    .min_by(|a, b| (-a.median * a.conf, &a.id).cmp(&(-b.median * b.conf, &b.id)));
                let cap = today.add_days(FALLBACK_DAYS);
                end = match best {
                    Some(b) if b.window_end() > today => b.window_end().min(cap),
                    _ => cap,
                };
            }
        }
        _ => return Err("mode is auto, manual_day or calendar_month".into()),
    }
    Ok(
        json!({"streams": streams.iter().map(Stream::out).collect::<Vec<_>>(),
        "period": {"start": start.to_string(), "end": end.to_string(), "basis": basis, "confidence_bp": conf,
                   "confidence": conf as f64 / 10000.0, "days_total": span(start, end).max(1), "days_elapsed": span(start, today).max(0),
                   "days_left": span(today, end).max(1), "late_days": late, "note": note}}),
    )
}

fn tag(role: &str, bp: i64, reasons: &[String]) -> Value {
    json!({"role": role, "confidence_bp": bp, "confidence": bp as f64 / 10000.0, "reasons": reasons})
}

/// `role` is the primary tag; `roles` lists every tag of the account (CF1b, 24.5), the primary first.
fn sug(account: &str, role: &str, bp: i64, reasons: Vec<String>) -> Value {
    json!({"account": account, "role": role, "confidence_bp": bp, "confidence": bp as f64 / 10000.0, "reasons": reasons.clone(),
           "roles": [tag(role, bp, &reasons)]})
}

pub fn account_roles(r: &RolesRequest) -> Value {
    let p = &r.params;
    let since = r.today.add_days(-SMALL_DEBIT_DAYS);
    let mut small: HashMap<&str, i64> = HashMap::new();
    for t in &r.txs {
        if t.cents < 0
            && -t.cents <= SMALL_DEBIT_CENTS
            && since <= t.date
            && t.date <= r.today
            && !moves_no_money(t)
            && !t.pending
        {
            *small.entry(t.account.as_str()).or_insert(0) += 1;
        }
    }
    let n_small = |id: &str| small.get(id).copied().unwrap_or(0);
    let mut inc: HashMap<&str, (&str, i64)> = HashMap::new();
    for s in &r.streams {
        if s.rule != "irregular" && s.confidence_bp >= MIN_CONF_BP {
            let cur = inc
                .entry(s.account.as_str())
                .or_insert((s.rule.as_str(), s.confidence_bp));
            if s.confidence_bp > cur.1 {
                *cur = (s.rule.as_str(), s.confidence_bp);
            }
        }
    }
    let mut accts: Vec<&Account> = r.accounts.iter().collect();
    accts.sort_by(|a, b| a.id.cmp(&b.id));
    let mut out: BTreeMap<String, Value> = BTreeMap::new();
    for a in &accts {
        if a.is_card {
            continue;
        }
        let id = a.id.as_str();
        if a.kind == "savings" {
            out.insert(
                a.id.clone(),
                sug(id, "savings", 9000, vec!["a savings account".into()]),
            );
        } else if p.side_activity.contains(&a.id) {
            out.insert(
                a.id.clone(),
                sug(
                    id,
                    "side_activity",
                    10000,
                    vec!["flagged by the person".into()],
                ),
            );
        } else if let Some((rule, bp)) = inc.get(id) {
            let mut why = vec![format!("regular credits on a schedule ({rule})")];
            if n_small(id) >= SMALL_DEBIT_MIN {
                why.push("also carries everyday spending".into());
            }
            out.insert(a.id.clone(), sug(id, "income", *bp, why));
        } else if a.joint || p.joint.contains(&a.id) || a.holders.len() > 1 {
            out.insert(
                a.id.clone(),
                sug(
                    id,
                    "shared_household",
                    7000,
                    vec!["more than one holder".into()],
                ),
            );
        }
    }
    let top = accts
        .iter()
        .filter(|a| {
            !a.is_card
                && matches!(a.kind.as_str(), "bank" | "cash")
                && !out.contains_key(&a.id)
                && n_small(&a.id) >= SMALL_DEBIT_MIN
        })
        .min_by(|a, b| (-n_small(&a.id), &a.id).cmp(&(-n_small(&b.id), &b.id)));
    if let Some(a) = top {
        let c = n_small(&a.id);
        out.insert(
            a.id.clone(),
            sug(
                &a.id,
                "spending",
                9000.min(5000 + 100 * c),
                vec![format!(
                    "most everyday debits ({c} in {SMALL_DEBIT_DAYS} days)"
                )],
            ),
        );
    }
    for (id, v) in out.iter_mut() {
        let c = n_small(id);
        if matches!(v["role"].as_str(), Some("income" | "side_activity")) && c >= SMALL_DEBIT_MIN {
            let t = tag(
                "spending",
                9000.min(5000 + 100 * c),
                &[format!(
                    "also carries everyday spending ({c} debits in {SMALL_DEBIT_DAYS} days)"
                )],
            );
            if let Some(a) = v["roles"].as_array_mut() {
                a.push(t);
            }
        }
    }
    json!({"suggestions": out.into_values().collect::<Vec<_>>()})
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::contract::{Limits, handle};

    fn call(v: Value) -> Value {
        serde_json::from_slice(&handle(v.to_string().as_bytes(), &Limits::default()).1).unwrap()
    }

    #[test]
    fn the_new_ops_are_listed_and_refuse_bad_input() {
        let d = call(json!({"v": 1, "op": "describe"}));
        let ops = d["result"]["ops"].as_array().unwrap();
        assert!(ops.contains(&json!("pay_period")) && ops.contains(&json!("account_roles")));
        let e = call(
            json!({"v": 1, "op": "pay_period", "today": "2026-12-10", "params": {"mode": "weekly"}}),
        );
        assert_eq!(e["error"]["code"], "bad_request");
        let e = call(
            json!({"v": 1, "op": "pay_period", "today": "2026-12-10", "params": {"mode": "manual_day", "day": 40}}),
        );
        assert_eq!(e["error"]["code"], "bad_request");
        let e = call(json!({"v": 1, "op": "pay_period"}));
        assert_eq!(e["error"]["code"], "bad_request");
    }

    #[test]
    fn no_history_is_a_declared_fallback_and_no_account_is_invented() {
        let r = call(json!({"v": 1, "op": "pay_period", "today": "2026-12-10"}));
        assert_eq!(r["result"]["period"]["basis"], "fallback");
        assert_eq!(r["result"]["period"]["end"], "2027-01-10");
        assert_eq!(r["result"]["period"]["days_left"], 31);
        let r = call(
            json!({"v": 1, "op": "account_roles", "today": "2026-12-10", "accounts": [{"id": "a"}]}),
        );
        assert_eq!(r["result"]["suggestions"], json!([]));
    }
}
