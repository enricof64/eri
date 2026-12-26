// SPDX-License-Identifier: MPL-2.0
//! Annual and irregular recurring costs and the regularity profile (`docs/dev/eri-finance-cashflow.md` 5.3-5.8, slice CF2): the `drift`
//! mode of the `subscriptions` op. A port of `plan/cashflow_annual.py`, held to it by `shared/finance-match-golden` (kind `subs_drift`).
//! It extends `subs::detect` without touching it: the strict streams are an input, and in strict mode nothing is added to the answer.
//! Everything is integer (cents, basis points, days) so the two languages cannot disagree by a rounding.

use crate::date::Date;
use crate::model::Tx;
use crate::sha1::sha1_hex12;
use crate::subs::{MerchantInfo, Stream};
use crate::text::Normaliser;
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet, HashMap};

const ANNUAL_TOL: i64 = 21;
const MIN_HISTORY_DAYS: i64 = 395;
const REFUND_DAYS: i64 = 45;
const REFUND_BAND_PCT: i64 = 8;
const CAP_BP: i64 = 6000;
const TIER_ACTIVE_BP: i64 = 7500;
const TIER_MAYBE_BP: i64 = 5000;
const CV_VARIABLE_BP: i128 = 6000;
const IRREGULAR_GAP_CV_BP: i128 = 5000;
const IRREGULAR_MAX_OCC: usize = 12;
const ANNUAL_KINDS: [&str; 9] = [
    "insurance",
    "finance",
    "vehicle_tax",
    "membership",
    "licence",
    "license",
    "property_tax",
    "local_tax",
    "tax",
];
const CONFIRM_KINDS: [&str; 7] = [
    "retail",
    "food",
    "transport",
    "travel",
    "grocery",
    "restaurant",
    "shopping",
];
/// name, nominal days, months, per year.
const CLASSES: [(&str, i64, i64, i64); 2] = [("annual", 365, 12, 1), ("semiannual", 182, 6, 2)];

/// The extra parameters of the `subscriptions` op (top level of the request, like the others).
#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default)]
pub struct Params {
    pub annual_mode: Option<String>,
    pub history_months: Option<i64>,
    pub drift_band_bp: Option<i64>,
    pub anchor_days: Option<i64>,
    pub irregular: Option<bool>,
}

pub struct Clean {
    pub drift: bool,
    pub history_months: i64,
    pub drift_band_bp: i64,
    pub anchor_days: i64,
    pub irregular: bool,
}

/// Validated parameters; an error is a `bad_request`.
pub fn clean(p: &Params) -> Result<Clean, String> {
    let drift = match p.annual_mode.as_deref().unwrap_or("strict") {
        "strict" => false,
        "drift" => true,
        _ => return Err("annual_mode is strict or drift".into()),
    };
    let num = |v: Option<i64>, d: i64, lo: i64, hi: i64, name: &str| -> Result<i64, String> {
        let v = v.unwrap_or(d);
        if !(lo..=hi).contains(&v) {
            return Err(format!("{name} is a whole number from {lo} to {hi}"));
        }
        Ok(v)
    };
    Ok(Clean {
        drift,
        history_months: num(p.history_months, 36, 13, 60, "history_months")?,
        drift_band_bp: num(p.drift_band_bp, 3500, 501, 10000, "drift_band_bp")?,
        anchor_days: num(p.anchor_days, 10, 0, 30, "anchor_days")?,
        irregular: p.irregular.unwrap_or(false),
    })
}

// ── integer helpers ──────────────────────────────────────────────────────────

/// Median of integers: the middle one, or for an even count the mean of the two truncated toward zero.
fn median(v: &[i64]) -> i64 {
    let mut s = v.to_vec();
    s.sort_unstable();
    let n = s.len();
    if n % 2 == 1 {
        s[n / 2]
    } else {
        (s[n / 2 - 1] + s[n / 2]) / 2
    }
}

/// `num / den` rounded half away from zero, `den > 0`.
fn half_away(num: i64, den: i64) -> i64 {
    let q = (2 * i128::from(num).abs() + i128::from(den)) / (2 * i128::from(den));
    (if num < 0 { -q } else { q }) as i64
}

/// Coefficient of variation in basis points (see the Python twin).
fn cv_bp(v: &[i64]) -> i128 {
    let (n, s) = (
        v.len() as i128,
        v.iter().map(|x| i128::from(*x)).sum::<i128>(),
    );
    if n < 2 || s <= 0 {
        return 0;
    }
    let sq: i128 = v.iter().map(|x| i128::from(*x) * i128::from(*x)).sum();
    ((10000 * 10000 * (n * sq - s * s)) / (s * s)).isqrt()
}

/// Population standard deviation in hundredths.
fn spread_cd(d: &[i64]) -> i128 {
    let (m, s) = (
        d.len() as i128,
        d.iter().map(|x| i128::from(*x)).sum::<i128>(),
    );
    if m < 2 {
        return 0;
    }
    let sq: i128 = d.iter().map(|x| i128::from(*x) * i128::from(*x)).sum();
    ((10000 * (m * sq - s * s)) / (m * m)).isqrt()
}

fn clean_desc(s: &str) -> String {
    let t: String = s
        .chars()
        .filter(|c| !c.is_ascii_digit())
        .map(|c| c.to_ascii_uppercase())
        .collect();
    t.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn kind_of(mi: &MerchantInfo) -> String {
    if mi.kind == "other" || (mi.id == 0 && mi.name.is_empty()) {
        String::new()
    } else {
        mi.kind.clone()
    }
}

fn sid_of(key: &str, acc: &str, cad: &str) -> String {
    sha1_hex12(format!("{key}|{acc}|out|{cad}").as_bytes())
}

#[derive(Clone)]
struct Row {
    day: Date,
    cents: i64,
    id: String,
    desc: String,
}

fn diff(a: Date, b: Date) -> i64 {
    i64::from(b.0 - a.0)
}

/// The offset in days of `b` from the schedule after `a` when the pair fits the class, else `None`.
fn pair(cad: &str, a: Date, b: Date, anchor_days: i64) -> Option<i64> {
    let gap = diff(a, b);
    let nominal = if cad == "annual" { 365 } else { 182 };
    if (gap - nominal).abs() <= ANNUAL_TOL {
        return Some((gap - nominal).abs());
    }
    let idx = |d: Date| d.year() * 12 + d.month();
    if cad == "annual"
        && matches!(idx(b) - idx(a), 11..=13)
        && (a.day() - b.day()).abs() <= anchor_days
    {
        return Some(ANNUAL_TOL);
    }
    None
}

fn anchor_bp(off: i64) -> i64 {
    if off <= 3 {
        10000
    } else {
        10000 - (off - 3) * 6000 / 18
    }
}

fn remove_refunds(outs: &[Row], ins: &[Row]) -> Vec<Row> {
    let mut outs = outs.to_vec();
    outs.sort_by(|a, b| (a.day, &a.id).cmp(&(b.day, &b.id)));
    let mut ins = ins.to_vec();
    ins.sort_by(|a, b| (a.day, &a.id).cmp(&(b.day, &b.id)));
    let mut gone: BTreeSet<usize> = BTreeSet::new();
    for i in &ins {
        let mut best: Option<(i64, Date, usize)> = None;
        for (k, o) in outs.iter().enumerate() {
            if gone.contains(&k)
                || diff(o.day, i.day).abs() > REFUND_DAYS
                || (o.cents - i.cents).abs() * 100 > REFUND_BAND_PCT * o.cents
            {
                continue;
            }
            let c = (diff(o.day, i.day).abs(), o.day, k);
            if best.is_none_or(|b| c < b) {
                best = Some(c);
            }
        }
        if let Some(b) = best {
            gone.insert(b.2);
        }
    }
    outs.into_iter()
        .enumerate()
        .filter(|(k, _)| !gone.contains(k))
        .map(|(_, o)| o)
        .collect()
}

fn by_day(rows: Vec<Row>) -> Vec<Row> {
    let mut acc: BTreeMap<Date, Row> = BTreeMap::new();
    for r in rows {
        match acc.get_mut(&r.day) {
            Some(p) => p.cents += r.cents,
            None => {
                acc.insert(r.day, r);
            }
        }
    }
    acc.into_values().collect()
}

/// The maximal suffix of `rows` that is one cycle after another: rows, pair offsets, signed changes (bp), oldest first.
fn run(cad: &str, rows: &[Row], band_bp: i64, anchor_days: i64) -> (Vec<Row>, Vec<i64>, Vec<i64>) {
    let mut out = vec![rows[rows.len() - 1].clone()];
    let (mut offs, mut chg) = (Vec::new(), Vec::new());
    for i in (0..rows.len() - 1).rev() {
        let (a, b) = (&rows[i], &out[0]);
        let Some(off) = pair(cad, a.day, b.day, anchor_days) else {
            break;
        };
        if (b.cents - a.cents).abs() * 10000 > band_bp * a.cents {
            break;
        }
        offs.insert(0, off);
        chg.insert(0, half_away((b.cents - a.cents) * 10000, a.cents));
        out.insert(0, a.clone());
    }
    (out, offs, chg)
}

fn hist(rows: &[Row]) -> Value {
    Value::Array(
        rows.iter()
            .map(|r| json!([r.day.to_string(), r.cents]))
            .collect(),
    )
}

struct Ctx<'a> {
    key: &'a str,
    acc: &'a str,
    ccy: &'a str,
    disp: &'a str,
    mi: &'a MerchantInfo,
}

fn shown(c: &Ctx) -> String {
    if c.mi.name.is_empty() {
        c.disp.to_string()
    } else {
        c.mi.name.clone()
    }
}

#[allow(clippy::too_many_arguments)]
fn candidate(
    c: &Ctx,
    cad: &str,
    rows: &[Row],
    offs: &[i64],
    chg: &[i64],
    today: Date,
    band_bp: i64,
) -> Option<Value> {
    let cents: Vec<i64> = rows.iter().map(|r| r.cents).collect();
    if cv_bp(&cents) > CV_VARIABLE_BP {
        return None;
    }
    let n = rows.len();
    let last = &rows[n - 1];
    let drift = if chg.len() < 2 {
        0
    } else {
        median(chg).clamp(-500, 1000)
    };
    let (expected, low, high) = if chg.len() < 2 {
        (
            last.cents,
            (last.cents * 85 + 50) / 100,
            (last.cents * 115 + 50) / 100,
        )
    } else {
        let e = (last.cents * (10000 + drift) + 5000) / 10000;
        let two = &cents[cents.len() - 2..];
        (
            e,
            (two.iter().min().copied().unwrap_or(0) * 95 + 50) / 100,
            (two.iter().max().copied().unwrap_or(0).max(e) * 110 + 50) / 100,
        )
    };
    let planned = (expected + high + 1) / 2;
    let anchor = offs.iter().map(|o| anchor_bp(*o)).sum::<i64>() / offs.len() as i64;
    let worst = chg.iter().map(|c| c.abs()).max().unwrap_or(0);
    let bandf = if worst <= 500 {
        10000
    } else {
        (10000 - (worst - 500) * 10000 / (band_bp - 500)).max(0)
    };
    let kind = kind_of(c.mi);
    let annual_kind = ANNUAL_KINDS.contains(&kind.as_str());
    let kindf = if annual_kind {
        10000
    } else if c.mi.id != 0 || !c.mi.name.is_empty() {
        5000
    } else {
        0
    };
    let countf = match n {
        2 => 5000,
        3 => 8500,
        _ => 10000,
    };
    let descs: Vec<String> = rows.iter().map(|r| clean_desc(&r.desc)).collect();
    let mut count: HashMap<&String, i64> = HashMap::new();
    for d in &descs {
        *count.entry(d).or_default() += 1;
    }
    let stab = count.values().max().copied().unwrap_or(0) * 10000 / n as i64;
    let mut conf = (30 * anchor + 25 * bandf + 20 * kindf + 15 * countf + 10 * stab) / 100;
    let mut reasons: Vec<String> = vec![
        "calendar_anchor".into(),
        "amount_within_band".into(),
        format!("occurrences_{n}"),
    ];
    let confirm = CONFIRM_KINDS.contains(&kind.as_str());
    if annual_kind {
        reasons.push("kind_annual".into());
    }
    if confirm {
        conf = conf.min(CAP_BP);
        reasons.push("needs_confirmation_kind".into());
    }
    if drift != 0 {
        reasons.push("drifting_amount".into());
    }
    if c.mi.person_defined {
        conf = 10000;
        reasons.push("person_defined".into());
    }
    let tier = if conf >= TIER_ACTIVE_BP {
        "active"
    } else if conf >= TIER_MAYBE_BP {
        "maybe"
    } else {
        return None;
    };
    let (nominal, months, per_year) = if cad == "annual" {
        (365, 12, 1)
    } else {
        (182, 6, 2)
    };
    let ended = 2 * diff(last.day, today) > 3 * nominal;
    let nxt = if ended {
        None
    } else {
        Some(last.day.add_months(months, last.day.day()))
    };
    if ended {
        reasons.push("seems_stopped".into());
    }
    Some(json!({
        "sid": sid_of(c.key, c.acc, cad), "key": c.key, "display": shown(c), "account": c.acc, "currency": c.ccy,
        "cadence": cad, "cadence_days": nominal, "n": n, "first_seen": rows[0].day.to_string(),
        "last_seen": last.day.to_string(), "last_amount_cents": last.cents, "next_due": nxt.map(|d| d.to_string()),
        "season": {"month": last.day.month(), "day": last.day.day(), "anchor_bp": anchor, "anchor_confidence": anchor as f64 / 10000.0},
        "drift_bp": drift, "range": {"low_cents": low, "expected_cents": expected, "high_cents": high},
        "planned_cents": planned, "yearly_cents": expected * per_year, "confidence_bp": conf,
        "confidence": conf as f64 / 10000.0, "tier": tier, "state": if ended { "ended" } else { "candidate" },
        "needs_confirmation": confirm, "accept_ready": !ended && tier == "active" && !confirm, "in_strict": false,
        "reasons": reasons, "kind": kind, "merchant_id": c.mi.id, "price_history": hist(rows),
        "tx_ids": rows.iter().map(|r| r.id.clone()).collect::<Vec<_>>(),
    }))
}

fn irregular(c: &Ctx, rows: &[Row], years: i64) -> Option<Value> {
    let n = rows.len();
    let kind = kind_of(c.mi);
    if n > IRREGULAR_MAX_OCC || CONFIRM_KINDS.contains(&kind.as_str()) {
        return None;
    }
    let signal = !kind.is_empty()
        || (!c.mi.service_group.is_empty() && (c.mi.id != 0 || !c.mi.name.is_empty()));
    let gaps: Vec<i64> = rows.windows(2).map(|w| diff(w[0].day, w[1].day)).collect();
    if n >= 3 {
        if cv_bp(&gaps) <= IRREGULAR_GAP_CV_BP {
            return None;
        }
    } else if !(n == 2 && signal) {
        return None;
    }
    let total: i64 = rows.iter().map(|r| r.cents).sum();
    let annualised = total / years;
    let conf = CAP_BP.min(3000 + 500 * n as i64);
    Some(json!({
        "sid": sid_of(c.key, c.acc, "irregular"), "key": c.key, "display": shown(c), "account": c.acc, "currency": c.ccy,
        "cadence": "irregular", "n": n, "first_seen": rows[0].day.to_string(), "last_seen": rows[n - 1].day.to_string(),
        "annualised_cents": annualised, "per_month_cents": (annualised + 11) / 12, "reserve_mode": "smoothed",
        "confidence_bp": conf, "confidence": conf as f64 / 10000.0, "tier": "maybe", "state": "candidate",
        "accept_ready": false, "reasons": [if n >= 3 { "irregular_timing" } else { "kind_signal" }, format!("occurrences_{n}")],
        "kind": kind, "merchant_id": c.mi.id, "price_history": hist(rows),
        "tx_ids": rows.iter().map(|r| r.id.clone()).collect::<Vec<_>>(),
    }))
}

// ── regularity (5.8) ─────────────────────────────────────────────────────────

fn cadence_shape(cad: &str) -> (i64, i64) {
    match cad {
        "weekly" => (7, 0),
        "monthly" => (30, 1),
        "bimonthly" => (61, 2),
        "quarterly" => (91, 3),
        "semiannual" => (182, 6),
        _ => (365, 12),
    }
}

/// The profile of one recurring item over its last 12 occurrences (see the Python twin for the rules).
pub fn regularity(sid: &str, cadence: &str, history: &[(Date, i64)], today: Date) -> Value {
    let (nominal, months) = cadence_shape(cadence);
    let h = &history[history.len().saturating_sub(12)..];
    let n = h.len();
    let cents: Vec<i64> = h.iter().map(|x| x.1).collect();
    let (grace, scale) = (3.max(nominal / 10), 1.max(nominal / 30));
    let (mut offs, mut ks): (Vec<i64>, Vec<i64>) = (Vec::new(), Vec::new());
    if n > 0 {
        let base = h[0].0;
        let anchor = median(&h.iter().map(|x| x.0.day()).collect::<Vec<_>>());
        for (d, _) in h {
            let k = (2 * diff(base, *d) + nominal) / (2 * nominal);
            let exp = if months == 0 {
                base.add_days(7 * k)
            } else {
                base.add_months(months * k, anchor)
            };
            offs.push(diff(exp, *d));
            ks.push(k);
        }
        if months == 0 {
            let mid = median(&offs);
            offs = offs.iter().map(|o| o - mid).collect();
        }
    }
    let late = offs.iter().filter(|o| **o > grace).count() as i64;
    let missing: i64 = ks.windows(2).map(|w| (w[1] - w[0] - 1).max(0)).sum();
    let chg = if n >= 2 && cents[0] > 0 {
        half_away((cents[n - 1] - cents[0]) * 10000, cents[0])
    } else {
        0
    };
    let span = if n >= 2 { diff(h[0].0, h[n - 1].0) } else { 0 };
    let yoy = if span > 0 { chg * 365 / span } else { 0 };
    let (mut rise, mut best) = (0, 0);
    for w in cents.windows(2) {
        rise = if w[1] > w[0] { rise + 1 } else { 0 };
        best = best.max(rise);
    }
    let (spread, cv) = (spread_cd(&offs), cv_bp(&cents));
    let since = if n > 0 { diff(h[n - 1].0, today) } else { 0 };
    let sc = i128::from(scale);
    let cls = if n > 0 && 2 * since > 3 * nominal {
        "stopped"
    } else if n < 3 {
        "new"
    } else if missing >= 1 || offs[n - 1] > grace {
        "at_risk"
    } else if spread > 500 * sc || late >= 3 {
        "irregular_timing"
    } else if yoy.abs() >= 300 || best >= 3 {
        "drifting"
    } else if spread <= 200 * sc && cv <= 200 && late == 0 {
        "regular"
    } else if spread > 200 * sc || late >= 1 {
        "irregular_timing"
    } else {
        "variable_amount"
    };
    json!({"sid": sid, "n": n, "date_spread_cd": spread as i64, "date_spread_days": spread as f64 / 100.0, "amount_cv_bp": cv as i64,
        "amount_cv": cv as f64 / 10000.0, "drift_bp": yoy, "rises": best, "late_n": late, "missing_n": missing, "class": cls})
}

// ── the block of the op in drift mode ────────────────────────────────────────

#[derive(Default)]
struct Dirs {
    outs: Vec<Row>,
    ins: Vec<Row>,
}

/// `{streams, irregular, regularity}` for the transactions and the strict streams of the same request.
pub fn block(
    p: &Clean,
    txs: &[Tx],
    today: Date,
    merchants: &HashMap<String, MerchantInfo>,
    norm: &Normaliser,
    strict: &[Stream],
) -> Value {
    let valid: Vec<&Tx> = txs
        .iter()
        .filter(|t| {
            t.tipo != "trasferimento" && t.tipo != "investimento" && !t.pending && t.date <= today
        })
        .collect();
    let span = valid
        .iter()
        .map(|t| t.date)
        .min()
        .map_or(0, |m| diff(m, today));
    let cutoff = today.add_days(-(p.history_months * 365 / 12));
    let mut groups: BTreeMap<(String, String, String), Dirs> = BTreeMap::new();
    let mut disp: HashMap<String, String> = HashMap::new();
    for t in &valid {
        let text = if t.desc.is_empty() {
            &t.merchant
        } else {
            &t.desc
        };
        let m = norm.normalise(text);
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
        let g = groups
            .entry((m.key, t.account.clone(), t.currency.clone()))
            .or_default();
        let row = Row {
            day: t.date,
            cents: t.cents.abs(),
            id: t.id.clone(),
            desc: t.desc.clone(),
        };
        if t.cents > 0 { &mut g.ins } else { &mut g.outs }.push(row);
    }
    let have: BTreeSet<&str> = strict.iter().map(|s| s.sid.as_str()).collect();
    let seen: BTreeSet<(&str, &str)> = strict
        .iter()
        .filter(|s| s.direction == "out")
        .map(|s| (s.key.as_str(), s.account.as_str()))
        .collect();
    let claimed: BTreeSet<(&str, &str, Date)> = strict
        .iter()
        .filter(|s| s.direction == "out" && s.cadence_days < 180)
        .flat_map(|s| {
            s.price_history
                .iter()
                .map(move |(d, _)| (s.key.as_str(), s.account.as_str(), *d))
        })
        .collect();
    let none = MerchantInfo::default();
    let (mut cands, mut irr): (Vec<Value>, Vec<Value>) = (Vec::new(), Vec::new());
    for ((key, acc, ccy), g) in &groups {
        let mi = merchants.get(key).unwrap_or(&none);
        let rows: Vec<Row> = by_day(remove_refunds(&g.outs, &g.ins))
            .into_iter()
            .filter(|r| r.day >= cutoff && !claimed.contains(&(key.as_str(), acc.as_str(), r.day)))
            .collect();
        if rows.len() < 2 {
            continue;
        }
        let d = disp.get(key).map_or(key.as_str(), String::as_str);
        let c = Ctx {
            key,
            acc,
            ccy,
            disp: d,
            mi,
        };
        let mut found = false;
        if span >= MIN_HISTORY_DAYS || mi.person_defined {
            for (cad, ..) in CLASSES {
                let (r, offs, chg) = run(cad, &rows, p.drift_band_bp, p.anchor_days);
                if r.len() < 2 {
                    continue;
                }
                if let Some(mut v) = candidate(&c, cad, &r, &offs, &chg, today, p.drift_band_bp) {
                    found = true;
                    v["in_strict"] = json!(have.contains(v["sid"].as_str().unwrap_or("")));
                    cands.push(v);
                    break;
                }
            }
        }
        if p.irregular && !found && span >= 2 * 365 && !seen.contains(&(key.as_str(), acc.as_str()))
        {
            let years = 1.max((p.history_months / 12).min(span / 365));
            if let Some(v) = irregular(&c, &rows, years) {
                irr.push(v);
            }
        }
    }
    let s = |v: &Value, f: &str| v[f].as_str().unwrap_or("").to_string();
    cands.sort_by_key(|c| {
        (
            s(c, "tier") != "active",
            s(c, "key"),
            s(c, "account"),
            s(c, "currency"),
            s(c, "cadence"),
        )
    });
    irr.sort_by_key(|c| (s(c, "key"), s(c, "account"), s(c, "currency")));
    let mut prof: Vec<Value> = Vec::new();
    let mut done: BTreeSet<String> = BTreeSet::new();
    for st in strict.iter().filter(|x| x.direction == "out") {
        prof.push(regularity(&st.sid, &st.cadence, &st.price_history, today));
        done.insert(st.sid.clone());
    }
    for c in &cands {
        let sid = s(c, "sid");
        if c["state"] == "candidate" && !done.contains(&sid) {
            let h: Vec<(Date, i64)> = c["price_history"]
                .as_array()
                .map(|a| {
                    a.iter()
                        .filter_map(|x| Some((Date::parse(x[0].as_str()?)?, x[1].as_i64()?)))
                        .collect()
                })
                .unwrap_or_default();
            prof.push(regularity(&sid, &s(c, "cadence"), &h, today));
        }
    }
    prof.sort_by_key(|r| s(r, "sid"));
    json!({"streams": cands, "irregular": irr, "regularity": prof})
}
