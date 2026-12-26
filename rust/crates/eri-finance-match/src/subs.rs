// SPDX-License-Identifier: MPL-2.0
//! Recurring payments and subscriptions (SPEC 943.8.2, 943.8.3): merchant key + amount clustering +
//! cadence detection with jitter tolerance, confidence, next due date, price changes, late and
//! stopped payments, duplicate charges, overlaps and trial-to-paid transitions. A port of
//! `plan.subscriptions` held to `shared/finance-match-golden`; the clock is `today`.
//! ERI only reports facts with their basis: it never says "cancel" and never assumes a payment
//! is cancelled.

use crate::date::{Date, days_in_month};
use crate::model::{Tx, round_n};
use crate::sha1::sha1_hex12;
use crate::text::Normaliser;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::HashMap;

/// name, nominal days, tolerance, payments per year.
const CADENCES: [(&str, f64, f64, i64); 6] = [
    ("weekly", 7.0, 2.0, 52),
    ("monthly", 30.0, 4.0, 12),
    ("bimonthly", 61.0, 5.0, 6),
    ("quarterly", 91.0, 8.0, 4),
    ("semiannual", 182.0, 12.0, 2),
    ("annual", 365.0, 15.0, 1),
];
const ANCHOR_TOL: i64 = 3;
const CLUSTER_BAND: f64 = 0.08;
const TIER_ACTIVE: f64 = 0.75;
const TIER_MAYBE: f64 = 0.5;
const TRIAL_MAX_CENTS: i64 = 100;
const TRIAL_WINDOW: (i64, i64) = (7, 35);
const RENEWAL_DAYS: i64 = 14;

/// What the detector may know about a merchant key (from the person's profiles).
#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct MerchantInfo {
    pub id: i64,
    pub name: String,
    pub kind: String,
    pub service_group: String,
    pub category: String,
    pub person_defined: bool,
}

#[derive(Clone, Debug, Deserialize, Default)]
#[serde(default)]
pub struct Request {
    pub today: Option<Date>,
    pub txs: Vec<Tx>,
    /// Merchant key -> profile.
    pub merchants: HashMap<String, MerchantInfo>,
    /// Installer-extendable processor-prefix shapes (regexes anchored with `^`).
    pub processor_shapes: Vec<String>,
    /// `annual_mode` (`strict` = today's answer, byte for byte; `drift` adds the `annual` block) and its knobs (cash-flow layer, CF2).
    #[serde(flatten)]
    pub annual: crate::annual::Params,
}

#[derive(Clone, Debug, Serialize)]
pub struct Stream {
    pub sid: String,
    pub key: String,
    pub display: String,
    pub account: String,
    pub currency: String,
    pub direction: String,
    pub cadence: String,
    pub cadence_days: i64,
    pub n: usize,
    pub first_seen: Date,
    pub last_seen: Date,
    pub last_amount_cents: i64,
    pub median_amount_cents: i64,
    pub next_due: Option<Date>,
    pub confidence: f64,
    pub tier: String,
    pub origin: String,
    /// `(date, absolute cents)` of every charge, oldest first.
    pub price_history: Vec<(Date, i64)>,
    pub yearly_cents: i64,
    pub monthly_cents: i64,
    /// `active | late | stopped`: derived from `today`, never a statement that it was cancelled.
    pub status: String,
    pub kind: String,
    pub service_group: String,
    pub merchant_id: i64,
    pub category: String,
    pub trial_from: Option<Date>,
    pub tx_ids: Vec<String>,
}

#[derive(Clone, Debug, Serialize)]
pub struct Event {
    /// `price_up | price_down | late | ended_candidate | overlap | trial_to_paid | renewal | duplicate_charge`.
    pub kind: String,
    pub sid: String,
    pub key: String,
    pub basis: String,
    pub data: Value,
}

#[derive(Clone, Debug, Serialize)]
pub struct Totals {
    pub monthly_cents: i64,
    pub yearly_cents: i64,
    pub active_streams: usize,
    pub income_monthly_cents: i64,
}

#[derive(Clone, Debug, Serialize)]
pub struct Response {
    pub streams: Vec<Stream>,
    pub events: Vec<Event>,
    pub totals: Totals,
    /// Only in `drift` mode: annual and irregular candidates and the regularity profiles (`annual.rs`).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub annual: Option<Value>,
}

fn median(v: &[f64]) -> f64 {
    let mut s = v.to_vec();
    s.sort_by(f64::total_cmp);
    let n = s.len();
    if n == 0 {
        0.0
    } else if n % 2 == 1 {
        s[n / 2]
    } else {
        (s[n / 2 - 1] + s[n / 2]) / 2.0
    }
}

type Row = (Date, i64, String);

fn cluster_amounts(rows: Vec<Row>) -> Vec<Vec<Row>> {
    let mut sorted = rows;
    sorted.sort_by_key(|r| r.1.abs());
    let mut cl: Vec<Vec<Row>> = Vec::new();
    'row: for r in sorted {
        for c in cl.iter_mut() {
            // Rows arrive in ascending absolute amount, so a cluster is already sorted.
            let n = c.len();
            let a = |k: usize| c[k].1.abs() as f64;
            let med = if n % 2 == 1 {
                a(n / 2)
            } else {
                (a(n / 2 - 1) + a(n / 2)) / 2.0
            };
            if (r.1.abs() as f64 - med).abs() <= CLUSTER_BAND * med {
                c.push(r);
                continue 'row;
            }
        }
        cl.push(vec![r]);
    }
    // Clusters whose date ranges do not overlap (a price step) are one stream.
    let range = |c: &Vec<Row>| {
        (
            c.iter().map(|x| x.0).min().unwrap_or(Date(0)),
            c.iter().map(|x| x.0).max().unwrap_or(Date(0)),
        )
    };
    loop {
        let mut merged = false;
        'outer: for i in 0..cl.len() {
            for j in i + 1..cl.len() {
                let ((alo, ahi), (blo, bhi)) = (range(&cl[i]), range(&cl[j]));
                if ahi < blo || bhi < alo {
                    let b = cl.remove(j);
                    cl[i].extend(b);
                    merged = true;
                    break 'outer;
                }
            }
        }
        if !merged || cl.len() <= 1 {
            break;
        }
    }
    cl
}

type Cad = (&'static str, f64, f64, i64);

fn classify(days: &[Date]) -> (Option<Cad>, f64, Option<i64>) {
    let gaps: Vec<f64> = days
        .windows(2)
        .map(|w| f64::from(w[1].0 - w[0].0))
        .collect();
    if gaps.is_empty() {
        return (None, 0.0, None);
    }
    let med = median(&gaps);
    let Some(cad) = CADENCES.iter().find(|c| (med - c.1).abs() <= c.2).copied() else {
        return (None, 0.0, None);
    };
    let mut reg =
        gaps.iter().filter(|g| (**g - cad.1).abs() <= cad.2).count() as f64 / gaps.len() as f64;
    let mut anchor = None;
    if cad.0 == "monthly" {
        let dom = median(&days.iter().map(|d| d.day() as f64).collect::<Vec<_>>()) as i64;
        let ok = days
            .iter()
            .filter(|d| (dom.min(days_in_month(d.year(), d.month())) - d.day()).abs() <= ANCHOR_TOL)
            .count() as f64
            / days.len() as f64;
        if ok > reg {
            reg = ok;
            anchor = Some(dom);
        } else if ok >= 0.6 {
            anchor = Some(dom);
        }
    }
    (Some(cad), reg, anchor)
}

/// First payment <= 1.00 followed 7-35 days later by a full charge: a trial. Returns the rows
/// without it and the trial's day.
fn drop_trial(mut rows: Vec<&Tx>) -> (Vec<&Tx>, Option<Date>) {
    rows.sort_by_key(|t| t.date);
    if rows.len() >= 2
        && rows[0].cents.abs() <= TRIAL_MAX_CENTS
        && let Some(nxt) = rows[1..].iter().find(|t| t.cents.abs() > TRIAL_MAX_CENTS)
    {
        let gap = i64::from(nxt.date.0 - rows[0].date.0);
        if (TRIAL_WINDOW.0..=TRIAL_WINDOW.1).contains(&gap) {
            let d = rows[0].date;
            return (rows[1..].to_vec(), Some(d));
        }
    }
    (rows, None)
}

pub fn detect(req: &Request) -> Result<Response, String> {
    let norm = Normaliser::new(&req.processor_shapes)?;
    let today = req
        .today
        .unwrap_or_else(|| req.txs.iter().map(|t| t.date).max().unwrap_or(Date(0)));
    let mut cache: HashMap<&str, crate::text::Merchant> = HashMap::new();
    let mut order: Vec<(String, String, String, String)> = Vec::new();
    let mut groups: HashMap<(String, String, String, String), Vec<&Tx>> = HashMap::new();
    let mut disp: HashMap<String, String> = HashMap::new();
    for t in &req.txs {
        if t.tipo == "trasferimento" || t.tipo == "investimento" || t.pending {
            continue;
        }
        let text = if t.desc.is_empty() {
            &t.merchant
        } else {
            &t.desc
        };
        let m = cache
            .entry(text.as_str())
            .or_insert_with(|| norm.normalise(text))
            .clone();
        if m.key.is_empty() {
            continue;
        }
        disp.entry(m.key.clone()).or_insert_with(|| {
            if m.display.is_empty() {
                m.key.clone()
            } else {
                m.display.clone()
            }
        });
        let k = (
            m.key.clone(),
            t.account.clone(),
            t.currency.clone(),
            if t.cents > 0 { "in" } else { "out" }.to_string(),
        );
        if !groups.contains_key(&k) {
            order.push(k.clone());
        }
        groups.entry(k).or_default().push(t);
    }
    let mut streams: Vec<Stream> = Vec::new();
    let mut dups: HashMap<String, Vec<Date>> = HashMap::new();
    for k in order {
        let rows = groups.remove(&k).unwrap_or_default();
        let (key, acc, ccy, direction) = k;
        let (rows, trial) = drop_trial(rows);
        if rows.len() < 2 {
            continue;
        }
        let mut by_day: Vec<Row> = Vec::new();
        let mut at: HashMap<Date, usize> = HashMap::new();
        let mut seen_amount: HashMap<(Date, i64), u32> = HashMap::new();
        let mut same_day: Vec<Date> = Vec::new();
        for t in &rows {
            let n = seen_amount.entry((t.date, t.cents)).or_default();
            *n += 1;
            if *n == 2 {
                same_day.push(t.date);
            }
            match at.get(&t.date) {
                Some(&i) => by_day[i].1 += t.cents,
                None => {
                    at.insert(t.date, by_day.len());
                    by_day.push((t.date, t.cents, t.id.clone()));
                }
            }
        }
        for c in cluster_amounts(by_day) {
            let mut c = c;
            c.sort_by_key(|r| r.0);
            let days: Vec<Date> = c.iter().map(|r| r.0).collect();
            let cents: Vec<i64> = c.iter().map(|r| r.1.abs()).collect();
            let amounts: Vec<f64> = cents.iter().map(|x| *x as f64 / 100.0).collect();
            let mi = req.merchants.get(&key).cloned().unwrap_or_default();
            let (cad, reg, anchor) = classify(&days);
            let person = mi.person_defined;
            let Some(cad) = cad else { continue };
            if reg < 0.6 {
                continue;
            }
            let semi = cad.0 == "semiannual" || cad.0 == "annual";
            let need = if semi || person { 2 } else { 3 };
            if days.len() < need {
                continue;
            }
            let med = median(&amounts);
            let spread = amounts.iter().cloned().fold(f64::MIN, f64::max)
                - amounts.iter().cloned().fold(f64::MAX, f64::min);
            if semi && spread > 0.08 * med && !person {
                continue;
            }
            let stab = if med > 0.0 {
                (1.0 - spread / med / 0.16).max(0.0)
            } else {
                0.0
            };
            let signal = if mi.kind == "subscription" {
                1.0
            } else if mi.id != 0 || !mi.name.is_empty() {
                0.5
            } else {
                0.0
            };
            let mut conf = round_n(
                0.35 * reg
                    + 0.25 * stab
                    + 0.20 * (days.len() as f64 / 6.0).min(1.0)
                    + 0.20 * signal,
                3,
            );
            if person {
                conf = 1.0;
            }
            let tier = if conf >= TIER_ACTIVE {
                "active"
            } else if conf >= TIER_MAYBE {
                "maybe"
            } else {
                continue;
            };
            let last = days[days.len() - 1];
            let gaps: Vec<f64> = days
                .windows(2)
                .map(|w| f64::from(w[1].0 - w[0].0))
                .collect();
            let next = match (cad.0, anchor) {
                ("monthly", Some(a)) => last.add_months(1, a),
                _ => last.add_days(median(&gaps).round_ties_even() as i64),
            };
            let last_amt = cents[cents.len() - 1];
            let yearly =
                ((last_amt as f64 / 100.0) * cad.3 as f64 * 100.0).round_ties_even() as i64;
            let sid = sha1_hex12(format!("{key}|{acc}|{direction}|{}", cad.0).as_bytes());
            let since = i64::from(today.0 - last.0);
            let status = if (since as f64) > 1.6 * cad.1 {
                "stopped"
            } else if i64::from(today.0 - next.0) > 3.max((0.1 * cad.1) as i64) {
                "late"
            } else {
                "active"
            };
            if !same_day.is_empty() {
                dups.entry(sid.clone())
                    .or_default()
                    .extend(same_day.iter().copied());
            }
            streams.push(Stream {
                sid,
                display: if mi.name.is_empty() {
                    disp.get(&key).cloned().unwrap_or_else(|| key.clone())
                } else {
                    mi.name.clone()
                },
                key: key.clone(),
                account: acc.clone(),
                currency: ccy.clone(),
                direction: direction.clone(),
                cadence: cad.0.into(),
                cadence_days: cad.1 as i64,
                n: days.len(),
                first_seen: days[0],
                last_seen: last,
                last_amount_cents: last_amt,
                median_amount_cents: (med * 100.0).round_ties_even() as i64,
                next_due: Some(next),
                confidence: conf,
                tier: tier.into(),
                origin: if person { "person" } else { "detected" }.into(),
                price_history: days.iter().copied().zip(cents.iter().copied()).collect(),
                yearly_cents: yearly,
                monthly_cents: (yearly as f64 / 12.0).round_ties_even() as i64,
                status: status.into(),
                kind: mi.kind.clone(),
                service_group: mi.service_group.clone(),
                merchant_id: mi.id,
                category: mi.category.clone(),
                trial_from: trial,
                tx_ids: c.iter().map(|r| r.2.clone()).collect(),
            });
        }
    }
    streams.sort_by(|a, b| {
        (&a.direction, a.tier != "active", -a.yearly_cents, &a.key).cmp(&(
            &b.direction,
            b.tier != "active",
            -b.yearly_cents,
            &b.key,
        ))
    });
    let events = events(&streams, today, &dups);
    let out_active: Vec<&Stream> = streams
        .iter()
        .filter(|s| s.direction == "out" && s.tier == "active" && s.status != "stopped")
        .collect();
    let totals = Totals {
        yearly_cents: out_active.iter().map(|s| s.yearly_cents).sum(),
        monthly_cents: (out_active.iter().map(|s| s.yearly_cents).sum::<i64>() as f64 / 12.0)
            .round_ties_even() as i64,
        active_streams: out_active.len(),
        income_monthly_cents: (streams
            .iter()
            .filter(|s| s.direction == "in" && s.tier == "active" && s.status != "stopped")
            .map(|s| s.yearly_cents)
            .sum::<i64>() as f64
            / 12.0)
            .round_ties_even() as i64,
    };
    let cl = crate::annual::clean(&req.annual)?;
    let annual = cl
        .drift
        .then(|| crate::annual::block(&cl, &req.txs, today, &req.merchants, &norm, &streams));
    Ok(Response {
        streams,
        events,
        totals,
        annual,
    })
}

fn per_year(c: &str) -> i64 {
    CADENCES.iter().find(|x| x.0 == c).map_or(1, |x| x.3)
}

fn events(streams: &[Stream], today: Date, dups: &HashMap<String, Vec<Date>>) -> Vec<Event> {
    let mut ev = Vec::new();
    let subs: Vec<&Stream> = streams.iter().filter(|s| s.direction == "out").collect();
    for s in &subs {
        let amounts: Vec<f64> = s.price_history.iter().map(|x| x.1 as f64 / 100.0).collect();
        if amounts.len() >= 3
            || (amounts.len() == 2 && (s.cadence == "semiannual" || s.cadence == "annual"))
        {
            let lo = amounts.len().saturating_sub(4);
            let prev = median(&amounts[lo..amounts.len() - 1]);
            let last = amounts[amounts.len() - 1];
            let ch = last - prev;
            if prev != 0.0 && ch.abs() >= 0.5 && ch.abs() / prev >= 0.02 {
                ev.push(Event {
                    kind: if ch > 0.0 { "price_up" } else { "price_down" }.into(),
                    sid: s.sid.clone(),
                    key: s.key.clone(),
                    basis: format!("{}: last charge differs from the median of the previous ones", s.display),
                    data: json!({"from": round_n(prev, 2), "to": round_n(last, 2), "pct": round_n(ch / prev * 100.0, 1),
                                  "per_year": round_n(ch * per_year(&s.cadence) as f64, 2)}),
                });
            }
        }
        let since = i64::from(today.0 - s.last_seen.0);
        if since as f64 > 1.6 * s.cadence_days as f64 {
            ev.push(Event {
                kind: "ended_candidate".into(),
                sid: s.sid.clone(),
                key: s.key.clone(),
                basis: format!("{}: seems stopped (no charge for {since} days). ERI does not assume it is cancelled: confirm", s.display),
                data: json!({"days_since": since}),
            });
        } else if let Some(nd) = s.next_due
            && i64::from(today.0 - nd.0) > 3.max((0.1 * s.cadence_days as f64) as i64)
        {
            ev.push(Event {
                kind: "late".into(),
                sid: s.sid.clone(),
                key: s.key.clone(),
                basis: format!("{}: expected on {nd}, not seen", s.display),
                data: json!({"expected": nd.to_string()}),
            });
        }
        if s.tier == "active"
            && (s.cadence == "annual" || s.cadence == "semiannual")
            && let Some(nd) = s.next_due
        {
            let left = i64::from(nd.0 - today.0);
            if left > 0 && left <= RENEWAL_DAYS {
                ev.push(Event {
                    kind: "renewal".into(),
                    sid: s.sid.clone(),
                    key: s.key.clone(),
                    basis: format!("{}: renewal in {left} days", s.display),
                    data: json!({"days_left": left, "due": nd.to_string()}),
                });
            }
        }
        if let Some(t) = s.trial_from {
            ev.push(Event {
                kind: "trial_to_paid".into(),
                sid: s.sid.clone(),
                key: s.key.clone(),
                basis: format!(
                    "{}: a trial seems to have turned into a paid subscription (from {})",
                    s.display, s.first_seen
                ),
                data: json!({"trial_on": t.to_string(), "paid_from": s.first_seen.to_string()}),
            });
        }
        // A duplicate charge: two equal debits on one day, or two charges a few days apart on a
        // monthly-or-slower stream.
        let mut dd: Vec<String> = dups
            .get(&s.sid)
            .map(|v| v.iter().map(ToString::to_string).collect())
            .unwrap_or_default();
        if s.cadence_days >= 28 {
            for w in s.price_history.windows(2) {
                if i64::from(w[1].0.0 - w[0].0.0) <= 3 {
                    dd.push(w[1].0.to_string());
                }
            }
        }
        if !dd.is_empty() {
            dd.sort();
            dd.dedup();
            ev.push(Event {
                kind: "duplicate_charge".into(),
                sid: s.sid.clone(),
                key: s.key.clone(),
                basis: format!("{}: charged twice within a few days", s.display),
                data: json!({"days": dd}),
            });
        }
    }
    let act: Vec<&&Stream> = subs.iter().filter(|s| s.tier == "active").collect();
    let mut by_group: Vec<(String, Vec<&Stream>)> = Vec::new();
    for s in &act {
        if !s.service_group.is_empty() {
            let g = s.service_group.to_lowercase();
            match by_group.iter_mut().find(|x| x.0 == g) {
                Some(x) => x.1.push(s),
                None => by_group.push((g, vec![s])),
            }
        }
    }
    for (g, ss) in by_group {
        if ss.len() >= 2 {
            ev.push(Event {
                kind: "overlap".into(),
                sid: ss[0].sid.clone(),
                key: ss[0].key.clone(),
                basis: format!("{} active payments are in the same service group \u{ab}{g}\u{bb}", ss.len()),
                data: json!({"group": g, "yearly_total_cents": ss.iter().map(|x| x.yearly_cents).sum::<i64>(),
                              "members": ss.iter().map(|x| x.display.clone()).collect::<Vec<_>>()}),
            });
        }
    }
    let mut by_key: Vec<(String, Vec<&Stream>)> = Vec::new();
    for s in &act {
        match by_key.iter_mut().find(|x| x.0 == s.key) {
            Some(x) => x.1.push(s),
            None => by_key.push((s.key.clone(), vec![s])),
        }
    }
    for (k, ss) in by_key {
        let mut accs: Vec<&str> = ss.iter().map(|x| x.account.as_str()).collect();
        accs.sort_unstable();
        accs.dedup();
        if accs.len() >= 2 {
            ev.push(Event {
                kind: "overlap".into(),
                sid: ss[0].sid.clone(),
                key: k,
                basis: format!("{} is billed from {} accounts", ss[0].display, accs.len()),
                data: json!({"group": ss[0].display, "yearly_total_cents": ss.iter().map(|x| x.yearly_cents).sum::<i64>(),
                              "members": ss.iter().map(|x| x.display.clone()).collect::<Vec<_>>()}),
            });
        }
    }
    ev
}

#[cfg(test)]
mod tests {
    use super::*;

    fn t(id: &str, date: &str, cents: i64, desc: &str) -> Tx {
        Tx {
            id: id.into(),
            date: Date::parse(date).unwrap(),
            cents,
            account: "cur".into(),
            desc: desc.into(),
            merchant: String::new(),
            category: String::new(),
            currency: "EUR".into(),
            pending: false,
            manual_spend: false,
            kind: String::new(),
            tipo: String::new(),
        }
    }

    fn monthly(name: &str, amounts: &[i64]) -> Vec<Tx> {
        amounts
            .iter()
            .enumerate()
            .map(|(i, a)| {
                let d = Date::parse("2026-01-05").unwrap().add_months(i as i64, 5);
                t(
                    &format!("{name}{i}"),
                    &d.to_string(),
                    -a,
                    &format!("PRLV SEPA {name}"),
                )
            })
            .collect()
    }

    #[test]
    fn monthly_stream_with_price_change_and_next_due() {
        let mut txs = monthly("STREAMCO", &[999, 999, 999, 999, 1299]);
        txs.extend(monthly("NOISEONLY", &[1000]));
        let r = detect(&Request {
            today: Date::parse("2026-05-20"),
            txs,
            ..Request::default()
        })
        .unwrap();
        assert_eq!(r.streams.len(), 1);
        let s = &r.streams[0];
        assert_eq!(s.cadence, "monthly");
        assert_eq!(s.next_due.unwrap().to_string(), "2026-06-05");
        assert!(r.events.iter().any(|e| e.kind == "price_up"));
        assert_eq!(s.status, "active");
    }

    #[test]
    fn stopped_after_missing_charges() {
        let txs = monthly("STREAMCO", &[999, 999, 999, 999]);
        let r = detect(&Request {
            today: Date::parse("2026-09-01"),
            txs,
            ..Request::default()
        })
        .unwrap();
        assert_eq!(r.streams[0].status, "stopped");
        assert!(r.events.iter().any(|e| e.kind == "ended_candidate"));
        assert_eq!(r.totals.active_streams, 0);
    }

    #[test]
    fn trial_to_paid_and_person_transfers_ignored() {
        let mut txs = vec![t("t0", "2026-01-02", -100, "PRLV SEPA TRIALCO")];
        txs.extend((0..4).map(|i| {
            let d = Date::parse("2026-01-20").unwrap().add_months(i, 20);
            t(&format!("p{i}"), &d.to_string(), -899, "PRLV SEPA TRIALCO")
        }));
        txs.extend((0..4).map(|i| {
            let d = Date::parse("2026-01-10").unwrap().add_months(i, 10);
            t(
                &format!("v{i}"),
                &d.to_string(),
                -5000,
                "VIR SEPA INST EMIS /MOTIF loyer",
            )
        }));
        let r = detect(&Request {
            today: Date::parse("2026-04-25"),
            txs,
            ..Request::default()
        })
        .unwrap();
        assert_eq!(r.streams.len(), 1);
        assert!(r.events.iter().any(|e| e.kind == "trial_to_paid"));
    }

    #[test]
    fn annual_needs_two_equal_amounts() {
        let txs = vec![
            t("a", "2025-03-01", -5900, "PRLV SEPA YEARLYCO"),
            t("b", "2026-03-02", -5900, "PRLV SEPA YEARLYCO"),
        ];
        let r = detect(&Request {
            today: Date::parse("2026-03-10"),
            txs,
            ..Request::default()
        })
        .unwrap();
        assert_eq!(r.streams[0].cadence, "annual");
        let txs = vec![
            t("a", "2025-03-01", -5900, "PRLV SEPA YEARLYCO"),
            t("b", "2026-03-02", -9900, "PRLV SEPA YEARLYCO"),
        ];
        assert!(
            detect(&Request {
                today: Date::parse("2026-03-10"),
                txs,
                ..Request::default()
            })
            .unwrap()
            .streams
            .is_empty()
        );
    }
}
