// SPDX-License-Identifier: MPL-2.0
//! Reconciliation of transfers between a person's own accounts (SPEC 943.5).
//!
//! Hard rule -> soft score in [0, 1] -> one-to-one optimal assignment per connected component
//! (Hungarian, on integer values) -> tiers. Both transactions of a pair stay untouched: the result
//! is a proposed LINK. Deterministic: the output does not depend on the order of the input.
//!
//! Beyond the Python matcher this port adds: an exact assignment on components of any size (the
//! `max_component` of the spec is kept as the default review threshold), an optional many-to-one
//! mode (one movement against two), per-person guard (`cross_person`), pending legs as "waiting
//! for the other side" and a correct weekend test for the FX tolerance.

use crate::date::{Date, business_days_between};
use crate::hungarian::max_assignment;
use crate::model::{Account, Tx, round_n};
use crate::text::fold;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap, HashSet};

pub const AUTO_AT: f64 = 0.90;
pub const REVIEW_AT: f64 = 0.60;
const TIE_GAP_MILLI: i64 = 50;
const D_TABLE: [f64; 6] = [1.0, 0.8, 0.55, 0.3, 0.15, 0.15];
const DEFAULT_WORDS: [&str; 9] = [
    "transfer",
    "own account",
    "savings",
    "sweep",
    "virement",
    "giroconto",
    "bonifico interno",
    "trasferimento",
    "ahorro",
];

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(default)]
pub struct Params {
    /// Weights of A (amount), D (date), T (text), P (prior), U (uniqueness).
    pub weights: [f64; 5],
    /// Business days, counted from the EARLIER booking.
    pub window: i64,
    pub window_by_pair: Vec<PairWindow>,
    pub holidays: Vec<Date>,
    pub horizon_days: i64,
    pub fee_abs_cents: i64,
    pub fee_ratio: f64,
    pub fx_tol: f64,
    pub fx_tol_weekend: f64,
    pub words: Vec<String>,
    pub base: String,
    /// Components with more movements than this per side go to review whole (0 = never).
    pub max_component: usize,
    /// Allow a pair across two different persons.
    pub cross_person: bool,
    /// Also propose one movement against two (never auto).
    pub many_to_one: bool,
    /// Offer pending legs as "waiting for the other side to be booked" (never auto).
    pub include_pending: bool,
    /// The person opted in to automatic linking of clear pairs.
    pub auto: bool,
    /// Needed for the horizon; without it no horizon is applied.
    pub today: Option<Date>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct PairWindow {
    pub a: String,
    pub b: String,
    pub days: i64,
}

impl Default for Params {
    fn default() -> Self {
        Params {
            weights: [0.30, 0.15, 0.25, 0.20, 0.10],
            window: 3,
            window_by_pair: Vec::new(),
            holidays: Vec::new(),
            horizon_days: 60,
            fee_abs_cents: 500,
            fee_ratio: 0.02,
            fx_tol: 0.015,
            fx_tol_weekend: 0.03,
            words: DEFAULT_WORDS.iter().map(|s| (*s).to_string()).collect(),
            base: "EUR".into(),
            max_component: 12,
            cross_person: false,
            many_to_one: false,
            include_pending: false,
            auto: false,
            today: None,
        }
    }
}

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct TransferRule {
    pub id: i64,
    pub account_a: String,
    pub account_b: String,
    #[serde(default)]
    pub text_pattern: String,
    #[serde(default)]
    pub amount_cents: Option<i64>,
    #[serde(default)]
    pub cadence: String,
    #[serde(default = "internal")]
    pub kind: String,
    #[serde(default)]
    pub review_only: bool,
}

fn internal() -> String {
    "internal".into()
}

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Confirmed {
    pub out_account: String,
    pub in_account: String,
    pub n: u32,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Rate {
    pub currency: String,
    /// Base units per one unit of `currency`.
    pub rate: f64,
    /// Valid from this day on (absent: always).
    #[serde(default)]
    pub from: Option<Date>,
}

#[derive(Clone, Debug, Deserialize, Default)]
#[serde(default)]
pub struct Request {
    pub accounts: Vec<Account>,
    pub txs: Vec<Tx>,
    pub params: Params,
    /// Ids already in a live link.
    pub skip: Vec<String>,
    /// Remembered (outflow id, inflow id) pairs: rejected or undone, never re-proposed.
    pub rejected: Vec<(String, String)>,
    pub rules: Vec<TransferRule>,
    pub confirmed: Vec<Confirmed>,
    pub rates: Vec<Rate>,
}

#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct PairOut {
    pub out: String,
    #[serde(rename = "in")]
    pub inn: String,
    pub score: f64,
    pub reason: Vec<String>,
    pub kind: String,
    pub fee_cents: i64,
    pub fx_rate: Option<f64>,
    pub fx_cost_cents: i64,
    pub rule_id: Option<i64>,
    pub wait_for_booking: bool,
    pub days_apart: i64,
}

#[derive(Clone, Debug, Serialize)]
pub struct ComponentOut {
    /// `""` (a single proposal), `tie` or `large`.
    pub why: String,
    pub pairs: Vec<PairOut>,
    pub options: Vec<Vec<PairOut>>,
}

#[derive(Clone, Debug, Serialize)]
pub struct SplitOut {
    /// `out`: one outflow against several inflows; `in`: one inflow against several outflows.
    pub side: String,
    pub one: String,
    pub many: Vec<String>,
    pub score: f64,
    pub reason: Vec<String>,
}

#[derive(Clone, Debug, Serialize, Default)]
pub struct Stats {
    pub considered: usize,
    pub candidate_pairs: usize,
    pub components: usize,
    pub auto: usize,
    pub review: usize,
}

#[derive(Clone, Debug, Serialize)]
pub struct Response {
    pub auto: Vec<PairOut>,
    pub review: Vec<ComponentOut>,
    pub splits: Vec<SplitOut>,
    pub unmatched_out: Vec<String>,
    pub unmatched_in: Vec<String>,
    pub stats: Stats,
}

/// (outflow, inflow, A, fee cents, fx rate, fx cost cents)
type Raw = (usize, usize, f64, i64, Option<f64>, i64);

#[derive(Clone)]
struct Pair {
    o: usize,
    i: usize,
    score: f64,
    milli: i64,
    reason: Vec<String>,
    kind: String,
    fee: i64,
    fx_rate: Option<f64>,
    fx_cost: i64,
    rule_id: Option<i64>,
    wait: bool,
    dist: i64,
}

struct Ctx<'a> {
    p: &'a Params,
    txs: &'a [Tx],
    acc: HashMap<&'a str, &'a Account>,
    hol: HashSet<Date>,
    words: Vec<String>,
    rates: HashMap<&'a str, Vec<&'a Rate>>,
    pair_window: HashMap<(String, String), i64>,
    folded: Vec<String>,
}

impl Ctx<'_> {
    fn window_for(&self, a: &str, b: &str) -> i64 {
        let k = if a <= b {
            (a.to_string(), b.to_string())
        } else {
            (b.to_string(), a.to_string())
        };
        self.pair_window
            .get(&k)
            .copied()
            .unwrap_or(self.p.window)
            .clamp(0, 5)
    }

    fn rate(&self, day: Date, ccy: &str) -> Option<f64> {
        if ccy == self.p.base {
            return Some(1.0);
        }
        let rows = self.rates.get(ccy)?;
        let mut best: Option<&Rate> = None;
        for r in rows {
            match r.from {
                None => {
                    if best.is_none() {
                        best = Some(r);
                    }
                }
                Some(f) if f <= day && best.is_none_or(|b| b.from.is_none_or(|bf| bf <= f)) => {
                    best = Some(r);
                }
                _ => {}
            }
        }
        best.map(|r| r.rate).filter(|r| *r > 0.0)
    }
}

/// (A, fee cents, fx rate, fx cost cents) or None when the amounts cannot be the same money.
fn amount_case(c: &Ctx, o: &Tx, i: &Tx) -> Option<(f64, i64, Option<f64>, i64)> {
    let (ao, ai) = (-o.cents, i.cents);
    if o.currency == i.currency {
        if ao == ai {
            return Some((1.0, 0, None, 0));
        }
        let delta = ao - ai;
        let cap =
            c.p.fee_abs_cents
                .min((c.p.fee_ratio * ao as f64).round_ties_even() as i64);
        if delta > 0 && delta <= cap {
            return Some((0.7, delta, None, 0));
        }
        return None;
    }
    let day = o.date.min(i.date);
    let (ro, ri) = (c.rate(day, &o.currency)?, c.rate(day, &i.currency)?);
    let (bo, bi) = (ao as f64 * ro, ai as f64 * ri);
    if bo <= 0.0 {
        return None;
    }
    // A Saturday or a Sunday inside the range loosens the tolerance.
    let span = (o.date.0 - i.date.0).abs();
    let weekend = (0..=span).any(|k| day.add_days(i64::from(k)).weekday() >= 5);
    let tol = if weekend {
        c.p.fx_tol_weekend
    } else {
        c.p.fx_tol
    };
    if (bo - bi).abs() / bo > tol {
        return None;
    }
    Some((
        0.7,
        0,
        Some(round_n(ro / ri, 8)),
        (bo - bi).round_ties_even() as i64,
    ))
}

/// (T, mask match): 1.0 when one side names the OTHER account's mask or the person's own holder
/// name with a transfer word; 0.6 for a transfer word alone.
fn text_signal(c: &Ctx, o: usize, i: usize) -> (f64, bool) {
    let (do_, di) = (&c.folded[o], &c.folded[i]);
    let (ao, ai) = (
        c.acc[c.txs[o].account.as_str()],
        c.acc[c.txs[i].account.as_str()],
    );
    let mask = |a: &Account| -> String {
        let m: Vec<char> = fold(&a.mask).chars().collect();
        if m.len() >= 4 {
            m[m.len() - 4..].iter().collect()
        } else {
            String::new()
        }
    };
    let (mi, mo) = (mask(ai), mask(ao));
    if (!mi.is_empty() && do_.contains(&mi)) || (!mo.is_empty() && di.contains(&mo)) {
        return (1.0, true);
    }
    let word = c
        .words
        .iter()
        .any(|w| do_.contains(w.as_str()) || di.contains(w.as_str()));
    let holder = ao
        .holders
        .iter()
        .chain(ai.holders.iter())
        .filter(|h| h.chars().count() >= 3)
        .map(|h| fold(h))
        .any(|h| do_.contains(&h) || di.contains(&h));
    if word && holder {
        return (1.0, false);
    }
    (if word { 0.6 } else { 0.0 }, false)
}

fn kind_of(ao: &Account, ai: &Account, rule: Option<&TransferRule>) -> String {
    if ao.kind == "investment" || ai.kind == "investment" {
        "investment".into()
    } else if ao.is_card || ai.is_card {
        "card_payment".into()
    } else if rule.is_some_and(|r| r.kind == "sweep") {
        "sweep".into()
    } else {
        "internal".into()
    }
}

fn find_rule<'a>(
    c: &Ctx,
    rules: &'a [TransferRule],
    o: usize,
    i: usize,
) -> Option<&'a TransferRule> {
    let (to, ti) = (&c.txs[o], &c.txs[i]);
    rules.iter().find(|r| {
        r.account_a == to.account
            && r.account_b == ti.account
            && (r.text_pattern.is_empty()
                || format!("{} {}", c.folded[o], c.folded[i]).contains(&fold(&r.text_pattern)))
            && r.amount_cents.is_none_or(|a| a == -to.cents)
    })
}

fn milli(score: f64) -> i64 {
    (score * 1000.0).round() as i64
}

/// Every pair that satisfies the HARD rule, scored (>= REVIEW_AT only).
fn candidate_pairs(c: &Ctx, req: &Request, pool: &[usize]) -> (Vec<Pair>, usize) {
    let rejected: HashSet<(&str, &str)> = req
        .rejected
        .iter()
        .map(|(a, b)| (a.as_str(), b.as_str()))
        .collect();
    let outs: Vec<usize> = pool
        .iter()
        .copied()
        .filter(|&k| c.txs[k].cents < 0)
        .collect();
    let mut by_ccy: HashMap<&str, Vec<usize>> = HashMap::new();
    let mut foreign: Vec<usize> = Vec::new();
    for &k in pool.iter().filter(|&&k| c.txs[k].cents > 0) {
        by_ccy
            .entry(c.txs[k].currency.as_str())
            .or_default()
            .push(k);
        foreign.push(k);
    }
    for v in by_ccy.values_mut() {
        v.sort_by(|&a, &b| (c.txs[a].cents, &c.txs[a].id).cmp(&(c.txs[b].cents, &c.txs[b].id)));
    }
    foreign.sort_by(|&a, &b| (c.txs[a].date, &c.txs[a].id).cmp(&(c.txs[b].date, &c.txs[b].id)));
    let max_cal = max_calendar_span(c);
    let mut raw: Vec<Raw> = Vec::new();
    let try_pair = |o: usize, i: usize, raw: &mut Vec<Raw>| {
        let (to, ti) = (&c.txs[o], &c.txs[i]);
        if to.account == ti.account || rejected.contains(&(to.id.as_str(), ti.id.as_str())) {
            return;
        }
        let (ao, ai) = (c.acc[to.account.as_str()], c.acc[ti.account.as_str()]);
        if !c.p.cross_person
            && !ao.person.is_empty()
            && !ai.person.is_empty()
            && ao.person != ai.person
        {
            return;
        }
        let Some(case) = amount_case(c, to, ti) else {
            return;
        };
        if business_days_between(to.date, ti.date, &c.hol) > c.window_for(&to.account, &ti.account)
        {
            return;
        }
        raw.push((o, i, case.0, case.1, case.2, case.3));
    };
    for &o in &outs {
        let to = &c.txs[o];
        let ao = -to.cents;
        let cap =
            c.p.fee_abs_cents
                .min((c.p.fee_ratio * ao as f64).round_ties_even() as i64)
                .max(0);
        if let Some(v) = by_ccy.get(to.currency.as_str()) {
            let lo = v.partition_point(|&k| c.txs[k].cents < ao - cap);
            for &i in v[lo..].iter().take_while(|&&k| c.txs[k].cents <= ao) {
                try_pair(o, i, &mut raw);
            }
        }
        if !req.rates.is_empty() {
            let lo = foreign.partition_point(|&k| c.txs[k].date < to.date.add_days(-max_cal));
            for &i in foreign[lo..]
                .iter()
                .take_while(|&&k| c.txs[k].date <= to.date.add_days(max_cal))
            {
                if c.txs[i].currency != to.currency {
                    try_pair(o, i, &mut raw);
                }
            }
        }
    }
    let mut n_out = vec![0u32; c.txs.len()];
    let mut n_in = vec![0u32; c.txs.len()];
    for r in &raw {
        n_out[r.0] += 1;
        n_in[r.1] += 1;
    }
    let [wa, wd, wt, wp, wu] = c.p.weights;
    let mut confirmed: HashMap<(&str, &str), u32> = HashMap::new();
    for cf in &req.confirmed {
        *confirmed
            .entry((cf.out_account.as_str(), cf.in_account.as_str()))
            .or_default() += cf.n;
    }
    let mut pairs = Vec::new();
    let n_raw = raw.len();
    for (o, i, a, fee, fxr, fxc) in raw {
        let (to, ti) = (&c.txs[o], &c.txs[i]);
        let bd = business_days_between(to.date, ti.date, &c.hol);
        let d = D_TABLE.get(bd as usize).copied().unwrap_or(0.15);
        let (t, mask) = text_signal(c, o, i);
        let rule = find_rule(c, &req.rules, o, i);
        let nconf = confirmed
            .get(&(to.account.as_str(), ti.account.as_str()))
            .copied()
            .unwrap_or(0);
        let pr = if rule.is_some() || nconf >= 3 {
            1.0
        } else if nconf >= 1 {
            0.5
        } else {
            0.0
        };
        let u = if n_out[o] == 1 && n_in[i] == 1 {
            1.0
        } else if n_out[o] == 1 || n_in[i] == 1 {
            0.5
        } else {
            0.0
        };
        let mut s = wa * a + wd * d + wt * t + wp * pr + wu * u;
        let mut why = vec![
            format!(
                "amount:{}",
                if a == 1.0 {
                    "exact"
                } else if fee != 0 {
                    "fee"
                } else {
                    "fx"
                }
            ),
            format!("days:{bd}"),
        ];
        if t > 0.0 {
            why.push(if mask {
                "text:mask".into()
            } else {
                "text:word".into()
            });
        }
        if pr > 0.0 {
            why.push("prior".into());
        }
        if mask && a == 1.0 && bd <= 1 && u == 1.0 {
            s = s.max(0.92);
            why.push("evidence".into());
        }
        if t == 0.0 && pr == 0.0 {
            s = s.min(0.80);
        }
        if rule.is_some_and(|r| r.review_only) {
            s = s.min(AUTO_AT - 0.01);
            why.push("review_only".into());
        }
        let wait = to.pending || ti.pending;
        if wait {
            s = s.min(AUTO_AT - 0.01);
            why.push("waiting_for_booking".into());
        }
        let s = round_n(s.min(1.0), 3);
        if s >= REVIEW_AT {
            pairs.push(Pair {
                o,
                i,
                score: s,
                milli: milli(s),
                reason: why,
                kind: kind_of(c.acc[to.account.as_str()], c.acc[ti.account.as_str()], rule),
                fee,
                fx_rate: fxr,
                fx_cost: fxc,
                rule_id: rule.map(|r| r.id),
                wait,
                dist: i64::from((to.date.0 - ti.date.0).abs()),
            });
        }
    }
    (pairs, n_raw)
}

fn components(pairs: &[Pair]) -> Vec<Vec<usize>> {
    // Union-find over "o<k>" and "i<k>" nodes: index o as o, in as n+i.
    let n = pairs
        .iter()
        .map(|p| p.o.max(p.i))
        .max()
        .map_or(0, |m| m + 1);
    let mut parent: Vec<usize> = (0..2 * n).collect();
    fn find(p: &mut [usize], mut x: usize) -> usize {
        while p[x] != x {
            p[x] = p[p[x]];
            x = p[x];
        }
        x
    }
    for pr in pairs {
        let (a, b) = (find(&mut parent, pr.o), find(&mut parent, n + pr.i));
        if a != b {
            parent[a] = b;
        }
    }
    let mut groups: BTreeMap<usize, Vec<usize>> = BTreeMap::new();
    for (k, pr) in pairs.iter().enumerate() {
        groups.entry(find(&mut parent, pr.o)).or_default().push(k);
    }
    groups.into_values().collect()
}

/// Best assignment of one component with the edge `ban` removed: (pair indexes, total milli, total distance).
fn solve(
    comp: &[usize],
    pairs: &[Pair],
    ids: &[&str],
    ban: Option<usize>,
) -> (Vec<usize>, i64, i64) {
    let mut outs: Vec<usize> = comp.iter().map(|&k| pairs[k].o).collect();
    outs.sort_by(|&a, &b| ids[a].cmp(ids[b]));
    outs.dedup();
    let mut ins: Vec<usize> = comp.iter().map(|&k| pairs[k].i).collect();
    ins.sort_by(|&a, &b| ids[a].cmp(ids[b]));
    ins.dedup();
    let (n_o, n_i) = (outs.len(), ins.len());
    let mut value = vec![vec![0i64; n_i]; n_o];
    let mut edge = vec![vec![usize::MAX; n_i]; n_o];
    for &k in comp {
        if Some(k) == ban {
            continue;
        }
        let r = outs
            .binary_search_by(|&x| ids[x].cmp(ids[pairs[k].o]))
            .unwrap_or(0);
        let c = ins
            .binary_search_by(|&x| ids[x].cmp(ids[pairs[k].i]))
            .unwrap_or(0);
        let tie = ((r * n_i + c) as i64).min(9_999_999);
        let v = pairs[k].milli * 10_000_000_000 - pairs[k].dist.min(999) * 10_000_000 - tie;
        if v > value[r][c] {
            value[r][c] = v;
            edge[r][c] = k;
        }
    }
    let asg = max_assignment(&value);
    let mut chosen = Vec::new();
    let (mut m, mut d) = (0, 0);
    for (r, c) in asg.iter().enumerate() {
        if let Some(c) = c {
            let k = edge[r][*c];
            chosen.push(k);
            m += pairs[k].milli;
            d += pairs[k].dist;
        }
    }
    chosen.sort_by(|&a, &b| {
        (ids[pairs[a].o], ids[pairs[a].i]).cmp(&(ids[pairs[b].o], ids[pairs[b].i]))
    });
    (chosen, m, d)
}

fn render(c: &Ctx, p: &Pair) -> PairOut {
    PairOut {
        out: c.txs[p.o].id.clone(),
        inn: c.txs[p.i].id.clone(),
        score: p.score,
        reason: p.reason.clone(),
        kind: p.kind.clone(),
        fee_cents: p.fee,
        fx_rate: p.fx_rate,
        fx_cost_cents: p.fx_cost,
        rule_id: p.rule_id,
        wait_for_booking: p.wait,
        days_apart: p.dist,
    }
}

pub fn reconcile(req: &Request) -> Result<Response, String> {
    let p = &req.params;
    let mut seen = HashSet::new();
    for t in &req.txs {
        if !seen.insert(t.id.as_str()) {
            return Err(format!("duplicate transaction id {}", crate::clip(&t.id)));
        }
    }
    let mut pair_window = HashMap::new();
    for w in &p.window_by_pair {
        let k = if w.a <= w.b {
            (w.a.clone(), w.b.clone())
        } else {
            (w.b.clone(), w.a.clone())
        };
        pair_window.insert(k, w.days);
    }
    let mut rates: HashMap<&str, Vec<&Rate>> = HashMap::new();
    for r in &req.rates {
        rates.entry(r.currency.as_str()).or_default().push(r);
    }
    let c = Ctx {
        p,
        txs: &req.txs,
        acc: req.accounts.iter().map(|a| (a.id.as_str(), a)).collect(),
        hol: p.holidays.iter().copied().collect(),
        words: p
            .words
            .iter()
            .map(|w| fold(w))
            .filter(|w| !w.is_empty())
            .collect(),
        rates,
        pair_window,
        folded: req.txs.iter().map(|t| fold(&t.desc)).collect(),
    };
    let skip: HashSet<&str> = req.skip.iter().map(String::as_str).collect();
    let pool: Vec<usize> = (0..req.txs.len())
        .filter(|&k| {
            let t = &req.txs[k];
            !skip.contains(t.id.as_str())
                && (p.include_pending || !t.pending)
                && !t.manual_spend
                && t.tipo != "investimento"
                && c.acc.contains_key(t.account.as_str())
                && t.cents != 0
                && p.today
                    .is_none_or(|today| i64::from(today.0 - t.date.0) <= p.horizon_days)
        })
        .collect();
    let ids: Vec<&str> = req.txs.iter().map(|t| t.id.as_str()).collect();
    let (pairs, n_raw) = candidate_pairs(&c, req, &pool);
    let comps = components(&pairs);
    let mut stats = Stats {
        considered: pool.len(),
        candidate_pairs: n_raw,
        components: comps.len(),
        ..Stats::default()
    };
    let mut auto: Vec<PairOut> = Vec::new();
    let mut review: Vec<ComponentOut> = Vec::new();
    let mut used: HashSet<usize> = HashSet::new();
    let mut ordered: Vec<(String, Vec<usize>)> = comps
        .into_iter()
        .map(|g| {
            (
                g.iter()
                    .map(|&k| ids[pairs[k].o])
                    .min()
                    .unwrap_or("")
                    .to_string(),
                g,
            )
        })
        .collect();
    ordered.sort();
    for (_, comp) in &ordered {
        let n_o = comp
            .iter()
            .map(|&k| pairs[k].o)
            .collect::<HashSet<_>>()
            .len();
        let n_i = comp
            .iter()
            .map(|&k| pairs[k].i)
            .collect::<HashSet<_>>()
            .len();
        let show_all = |used: &mut HashSet<usize>| {
            for &k in comp {
                used.insert(pairs[k].o);
                used.insert(pairs[k].i);
            }
        };
        if p.max_component > 0 && n_o.max(n_i) > p.max_component {
            show_all(&mut used);
            let mut all: Vec<&Pair> = comp.iter().map(|&k| &pairs[k]).collect();
            all.sort_by(|a, b| (-a.milli, ids[a.o], ids[a.i]).cmp(&(-b.milli, ids[b.o], ids[b.i])));
            review.push(ComponentOut {
                why: "large".into(),
                pairs: Vec::new(),
                options: vec![all.iter().map(|x| render(&c, x)).collect()],
            });
            continue;
        }
        let (best, bm, _) = solve(comp, &pairs, &ids, None);
        // Second best: the best assignment that drops one edge of the best one.
        let mut second: Option<(Vec<usize>, i64, i64)> = None;
        for &banned in &best {
            let cand = solve(comp, &pairs, &ids, Some(banned));
            if second
                .as_ref()
                .is_none_or(|s| (-cand.1, cand.2) < (-s.1, s.2))
            {
                second = Some(cand);
            }
        }
        if let Some((s2, sm, _)) = &second
            && !s2.is_empty()
            && bm - sm < TIE_GAP_MILLI
        {
            // Only the movements the two options show are "shown"; the others stay unmatched.
            for &k in best.iter().chain(s2.iter()) {
                used.insert(pairs[k].o);
                used.insert(pairs[k].i);
            }
            review.push(ComponentOut {
                why: "tie".into(),
                pairs: Vec::new(),
                options: vec![
                    best.iter().map(|&k| render(&c, &pairs[k])).collect(),
                    s2.iter().map(|&k| render(&c, &pairs[k])).collect(),
                ],
            });
            continue;
        }
        for &k in &best {
            let pr = &pairs[k];
            used.insert(pr.o);
            used.insert(pr.i);
            if pr.score >= AUTO_AT && p.auto && !pr.wait {
                auto.push(render(&c, pr));
            } else {
                review.push(ComponentOut {
                    why: String::new(),
                    pairs: vec![render(&c, pr)],
                    options: Vec::new(),
                });
            }
        }
    }
    auto.sort_by(|a, b| (&a.out, &a.inn).cmp(&(&b.out, &b.inn)));
    let mut splits = Vec::new();
    if p.many_to_one {
        splits = find_splits(&c, &pool, &used);
        for s in &splits {
            for id in std::iter::once(&s.one).chain(s.many.iter()) {
                if let Some(k) = req.txs.iter().position(|t| &t.id == id) {
                    used.insert(k);
                }
            }
        }
    }
    let mut unmatched_out: Vec<String> = pool
        .iter()
        .filter(|&&k| c.txs[k].cents < 0 && !used.contains(&k))
        .map(|&k| c.txs[k].id.clone())
        .collect();
    let mut unmatched_in: Vec<String> = pool
        .iter()
        .filter(|&&k| c.txs[k].cents > 0 && !used.contains(&k))
        .map(|&k| c.txs[k].id.clone())
        .collect();
    unmatched_out.sort();
    unmatched_in.sort();
    stats.auto = auto.len();
    stats.review = review.len();
    Ok(Response {
        auto,
        review,
        splits,
        unmatched_out,
        unmatched_in,
        stats,
    })
}

/// One movement against two on other accounts of the same person: the two amounts add up to the
/// one to the cent, all within the window. Greedy by score then ids (each movement used once);
/// never auto, always for review.
/// The most calendar days a window of business days can span (weekends and listed holidays).
fn max_calendar_span(c: &Ctx) -> i64 {
    let w = c.p.window.clamp(0, 5).max(
        c.pair_window
            .values()
            .copied()
            .max()
            .unwrap_or(0)
            .clamp(0, 5),
    );
    2 * w + 4 + c.hol.len() as i64
}

fn find_splits(c: &Ctx, pool: &[usize], used: &HashSet<usize>) -> Vec<SplitOut> {
    let free: Vec<usize> = pool.iter().copied().filter(|k| !used.contains(k)).collect();
    let mut found: Vec<(i64, String, SplitOut, [usize; 3])> = Vec::new();
    for side in ["out", "in"] {
        let ones: Vec<usize> = free
            .iter()
            .copied()
            .filter(|&k| (c.txs[k].cents < 0) == (side == "out"))
            .collect();
        let mut others: Vec<usize> = free
            .iter()
            .copied()
            .filter(|&k| (c.txs[k].cents < 0) != (side == "out"))
            .collect();
        others.sort_by(|&a, &b| (c.txs[a].date, &c.txs[a].id).cmp(&(c.txs[b].date, &c.txs[b].id)));
        let cal = max_calendar_span(c);
        for &one in &ones {
            let t1 = &c.txs[one];
            let target = t1.cents.abs();
            let lo = others.partition_point(|&k| c.txs[k].date < t1.date.add_days(-cal));
            let near: Vec<usize> = others[lo..]
                .iter()
                .copied()
                .take_while(|&k| c.txs[k].date <= t1.date.add_days(cal))
                .filter(|&k| {
                    let t = &c.txs[k];
                    t.account != t1.account
                        && t.currency == t1.currency
                        && t.cents.abs() < target
                        && business_days_between(t1.date, t.date, &c.hol)
                            <= c.window_for(&t1.account, &t.account)
                        && (c.p.cross_person
                            || c.acc[t.account.as_str()].person
                                == c.acc[t1.account.as_str()].person
                            || c.acc[t.account.as_str()].person.is_empty()
                            || c.acc[t1.account.as_str()].person.is_empty())
                })
                .take(64)
                .collect();
            let mut by_amt: HashMap<i64, Vec<usize>> = HashMap::new();
            for &k in &near {
                by_amt.entry(c.txs[k].cents.abs()).or_default().push(k);
            }
            for &a in &near {
                let want = target - c.txs[a].cents.abs();
                for &b in by_amt.get(&want).into_iter().flatten() {
                    if c.txs[a].id < c.txs[b].id {
                        let dmax = business_days_between(t1.date, c.txs[a].date, &c.hol)
                            .max(business_days_between(t1.date, c.txs[b].date, &c.hol));
                        let d = D_TABLE.get(dmax as usize).copied().unwrap_or(0.15);
                        let score =
                            round_n((0.30 + 0.15 * d + 0.10 * 1.0).min(0.85) / 0.55 * 0.7, 3);
                        let sc = score.clamp(REVIEW_AT, 0.89);
                        let sp = SplitOut {
                            side: side.into(),
                            one: t1.id.clone(),
                            many: vec![c.txs[a].id.clone(), c.txs[b].id.clone()],
                            score: sc,
                            reason: vec!["amount:sum".into(), format!("days:{dmax}")],
                        };
                        found.push((-milli(sc), t1.id.clone(), sp, [one, a, b]));
                    }
                }
            }
        }
    }
    found.sort_by(|a, b| (a.0, &a.1, &a.2.many).cmp(&(b.0, &b.1, &b.2.many)));
    let mut taken: HashSet<usize> = HashSet::new();
    let mut out = Vec::new();
    for (_, _, sp, idx) in found {
        if idx.iter().any(|k| taken.contains(k)) {
            continue;
        }
        taken.extend(idx);
        out.push(sp);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    pub fn tx(id: &str, date: &str, cents: i64, account: &str, desc: &str) -> Tx {
        Tx {
            id: id.into(),
            date: Date::parse(date).unwrap(),
            cents,
            account: account.into(),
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

    pub fn acct(id: &str, mask: &str) -> Account {
        Account {
            id: id.into(),
            name: id.into(),
            kind: "bank".into(),
            mask: mask.into(),
            currency: "EUR".into(),
            is_card: false,
            holders: vec![],
            person: String::new(),
            joint: false,
        }
    }

    fn req(txs: Vec<Tx>) -> Request {
        Request {
            accounts: vec![acct("cur", "1111"), acct("sav", "2222")],
            txs,
            ..Request::default()
        }
    }

    #[test]
    fn clear_transfer_pairs_and_auto_with_opt_in() {
        let mut r = req(vec![
            tx("o1", "2026-12-10", -50_000, "cur", "VIR VERS LIVRET 2222"),
            tx("i1", "2026-12-11", 50_000, "sav", "VIREMENT RECU DE 1111"),
        ]);
        let out = reconcile(&r).unwrap();
        assert!(out.auto.is_empty());
        assert_eq!(out.review.len(), 1);
        r.params.auto = true;
        let out = reconcile(&r).unwrap();
        assert_eq!(out.auto.len(), 1);
        assert!(out.auto[0].reason.contains(&"evidence".to_string()));
        assert!(out.unmatched_out.is_empty() && out.unmatched_in.is_empty());
    }

    #[test]
    fn weekend_settlement_is_inside_the_window() {
        // Friday to Monday is one business day.
        let r = req(vec![
            tx("o1", "2026-12-18", -12_345, "cur", "transfer to savings"),
            tx("i1", "2026-12-21", 12_345, "sav", "transfer from current"),
        ]);
        let out = reconcile(&r).unwrap();
        assert_eq!(out.review.len(), 1);
        assert_eq!(out.review[0].pairs[0].days_apart, 3);
    }

    #[test]
    fn outside_the_window_or_same_account_never_pairs() {
        let r = req(vec![
            tx("o1", "2026-12-01", -10_000, "cur", "transfer"),
            tx("i1", "2026-12-20", 10_000, "sav", "transfer"),
            tx("o2", "2026-12-05", -7_000, "cur", "x"),
            tx("i2", "2026-12-05", 7_000, "cur", "x"),
        ]);
        let out = reconcile(&r).unwrap();
        assert!(out.review.is_empty() && out.auto.is_empty());
        assert_eq!(out.unmatched_out.len(), 2);
    }

    #[test]
    fn fee_case_emits_the_fee() {
        let r = req(vec![
            tx(
                "o1",
                "2026-12-10",
                -100_000,
                "cur",
                "transfer own account 2222",
            ),
            tx(
                "i1",
                "2026-12-10",
                99_800,
                "sav",
                "transfer own account 1111",
            ),
        ]);
        let out = reconcile(&r).unwrap();
        let p = &out.review[0].pairs[0];
        assert_eq!(p.fee_cents, 200);
        assert!(p.reason.contains(&"amount:fee".to_string()));
    }

    #[test]
    fn optimal_beats_greedy_and_ties_go_to_review() {
        // Two outflows, two equal inflows on the same day: a genuine tie, never auto.
        let mut r = req(vec![
            tx("o1", "2026-12-10", -5_000, "cur", "transfer"),
            tx("o2", "2026-12-10", -5_000, "cur", "transfer"),
            tx("i1", "2026-12-10", 5_000, "sav", "transfer"),
            tx("i2", "2026-12-10", 5_000, "sav", "transfer"),
        ]);
        r.params.auto = true;
        let out = reconcile(&r).unwrap();
        assert!(out.auto.is_empty());
        assert_eq!(out.review.len(), 1);
        assert_eq!(out.review[0].why, "tie");
    }

    #[test]
    fn many_to_one_behind_the_flag() {
        let mut r = req(vec![
            tx("o1", "2026-12-10", -30_000, "cur", "transfer to savings"),
            tx("i1", "2026-12-10", 10_000, "sav", "transfer"),
            tx("i2", "2026-12-11", 20_000, "sav", "transfer"),
        ]);
        r.accounts.push(acct("sav2", ""));
        r.txs[2].account = "sav2".into();
        assert!(reconcile(&r).unwrap().splits.is_empty());
        r.params.many_to_one = true;
        let out = reconcile(&r).unwrap();
        assert_eq!(out.splits.len(), 1);
        assert_eq!(out.splits[0].one, "o1");
        assert!(out.unmatched_out.is_empty());
    }

    #[test]
    fn two_persons_need_the_flag() {
        let mut r = req(vec![
            tx("o1", "2026-12-10", -4_200, "cur", "transfer"),
            tx("i1", "2026-12-10", 4_200, "sav", "transfer"),
        ]);
        r.accounts[0].person = "p1".into();
        r.accounts[1].person = "p2".into();
        assert!(reconcile(&r).unwrap().review.is_empty());
        r.params.cross_person = true;
        assert_eq!(reconcile(&r).unwrap().review.len(), 1);
    }

    #[test]
    fn fx_pair_with_rates() {
        let mut r = req(vec![
            tx("o1", "2026-12-10", -100_000, "cur", "transfer"),
            tx("i1", "2026-12-10", 108_500, "sav", "transfer"),
        ]);
        r.txs[1].currency = "USD".into();
        r.rates = vec![Rate {
            currency: "USD".into(),
            rate: 0.92,
            from: None,
        }];
        let out = reconcile(&r).unwrap();
        let p = &out.review[0].pairs[0];
        assert!(p.fx_rate.is_some());
        assert!(p.reason.contains(&"amount:fx".to_string()));
    }
}
