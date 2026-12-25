// SPDX-License-Identifier: MPL-2.0
//! The short-term cash forecast (`docs/dev/eri-finance-cashflow.md` 9, 10.3, 10.9, slice CF6): the `cf_forecast` op.
//!
//! The daily balance of the person's cash pools from today to the end of the horizon, with three series: `p10`, `p50`, `p90`. Everything is **integer cents**
//! (`*_cents`, `i64`); `f64` appears only inside the triangular draws and the percentiles of a sampled series, and what leaves is rounded half away from zero.
//!
//! * `paths = 0` is the **deterministic line**: an item counts when its probability is at least one half, on the middle day of its window, at its expected
//!   amount; the variable spend is the (weekday-class) mean of the history. `p10 = p50 = p90`. This is the golden-testable core: the Python reference
//!   (`plan/cashflow_forecast.py`) answers the same cases to the cent (`shared/finance-match-golden`, kind `cf_forecast`).
//! * `paths > 0` simulates `paths` independent worlds from the streams `(seed, path, stream)`: an item is present with its probability, lands on a day drawn
//!   triangularly over its window (mode: the middle), for an amount drawn triangularly over `low, expected, high`; the variable spend of each day is a
//!   bootstrap draw from the history of the same weekday. The percentiles per day over the paths are the bands. It is NOT the portfolio Monte Carlo: no returns,
//!   no correlation. Same request, same bytes, whatever the number of threads. With degenerate ranges, probabilities 0 or 1 and a flat history the bands collapse
//!   to the deterministic line (a test holds it).
//!
//! Timing: a flow lands at the END of its day (the engine's own convention); `start_balance_cents` is the balance at the start of `today`; the series has
//! `horizon_days + 1` rows, day 0 being today; items dated before today are past and ignored (a window that straddles today is cut at today); the variable spend
//! counts from tomorrow. Roles are pools (10.9): `pools[{id, kind, start_balance_cents, buffer_cents}]`, every item carries `pool`, and `transfers[]` move cash
//! between pools (a transfer inside one pool is neutral); without `pools` there is one implicit pool and the answer is the flat shape of 10.3.
//! Reserve set-asides are earmarks, not outflows: the caller shows them as a separate line.

use serde::{Deserialize, Serialize};

use crate::date;
use crate::error::{EngineError, Result};
use crate::limits::ExecCtx;
use crate::rng::Xoshiro256pp;
use crate::stats::{quantile_sorted, sort_f64};

pub mod coverage;

pub const MAX_ITEMS: usize = 2000;
pub const MAX_HORIZON: u32 = 120;
pub const MAX_PATHS: u32 = 20_000;
/// paths x (horizon + 1) x pools.
pub const MAX_CELLS: u64 = 2_000_000;
pub const MAX_HISTORY: usize = 800;
pub const MAX_POOLS: usize = 8;
pub const MAX_OCCURRENCES: usize = 20_000;
const MAX_CENTS: i64 = 1_000_000_000_000;
const VARIABLE_STREAM: u64 = 0x5641_5249_4142_4C45;

fn one() -> f64 {
    1.0
}
fn paths_default() -> u32 {
    2000
}
fn yes() -> bool {
    true
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Repeat {
    pub every_months: u32,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Item {
    pub id: String,
    /// `income` or `bill`.
    pub kind: String,
    pub window: [String; 2],
    pub low_cents: i64,
    pub expected_cents: i64,
    pub high_cents: i64,
    #[serde(default = "one")]
    pub p: f64,
    #[serde(default)]
    pub repeat: Option<Repeat>,
    #[serde(default)]
    pub pool: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Transfer {
    pub id: String,
    pub from: String,
    pub to: String,
    pub window: [String; 2],
    pub expected_cents: i64,
    #[serde(default = "one")]
    pub p: f64,
    #[serde(default)]
    pub repeat: Option<Repeat>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PoolIn {
    pub id: String,
    pub kind: String,
    pub start_balance_cents: i64,
    #[serde(default)]
    pub buffer_cents: i64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Variable {
    pub daily_history_cents: Vec<i64>,
    #[serde(default = "yes")]
    pub weekday_aware: bool,
    /// The date of the first value of `daily_history_cents`.
    pub dates_from: String,
    #[serde(default)]
    pub pool: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Params {
    pub today: String,
    pub horizon_days: u32,
    #[serde(default)]
    pub seed: u64,
    #[serde(default = "paths_default")]
    pub paths: u32,
    #[serde(default)]
    pub start_balance_cents: Option<i64>,
    #[serde(default)]
    pub buffer_cents: Option<i64>,
    #[serde(default)]
    pub items: Vec<Item>,
    #[serde(default)]
    pub variable: Option<Variable>,
    #[serde(default)]
    pub pools: Vec<PoolIn>,
    #[serde(default)]
    pub transfers: Vec<Transfer>,
    /// The pay period in days: adds `lowest_day_period` (3.5: the lowest day inside `min(period, 90 days)`).
    #[serde(default)]
    pub period_days: Option<u32>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Row {
    pub date: String,
    pub p10_cents: i64,
    pub p50_cents: i64,
    pub p90_cents: i64,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Lowest {
    pub date: String,
    pub p50_cents: i64,
    pub p10_cents: i64,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct BelowBuffer {
    pub date: String,
    /// Share of the paths below the buffer on that day, in basis points (the deterministic line has one path: 10000).
    pub probability_bp: i64,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct PoolResult {
    pub id: String,
    pub kind: String,
    pub series: Vec<Row>,
    pub lowest_day: Lowest,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub lowest_day_period: Option<Lowest>,
    pub first_below_buffer: Option<BelowBuffer>,
    pub end: Row,
}

#[derive(Debug, Clone, Serialize)]
pub struct Assumptions {
    pub paths: u32,
    pub seed: u64,
    pub horizon_days: u32,
    pub weekday_aware: bool,
    pub variable_history_days: usize,
    pub income_items: usize,
    pub bill_items: usize,
    pub transfers: usize,
    pub occurrences: usize,
    pub timing: &'static str,
}

#[derive(Debug, Clone, Serialize)]
pub struct Output {
    pub as_of: String,
    pub estimate: bool,
    pub assumptions: Assumptions,
    /// Without `pools`: the flat shape of 10.3.
    #[serde(flatten)]
    pub flat: Option<FlatResult>,
    /// With `pools`: the result of every pool (10.9).
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub pools: Vec<PoolResult>,
}

#[derive(Debug, Clone, Serialize)]
pub struct FlatResult {
    pub series: Vec<Row>,
    pub lowest_day: Lowest,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub lowest_day_period: Option<Lowest>,
    pub first_below_buffer: Option<BelowBuffer>,
    pub end: Row,
}

// ── validation and compilation ─────────────────────────────────────────────

struct Occ {
    /// Index of the request item it comes from (`usize::MAX` for a transfer): `cf_coverage` finds the occurrence of a big expense by it.
    item: usize,
    stream: u64,
    pool: usize,
    to_pool: Option<usize>,
    lo: i32,
    hi: i32,
    mid: i32,
    low: i64,
    exp: i64,
    high: i64,
    p: f64,
    sign: i64,
}

struct Compiled {
    today: i32,
    horizon: i32,
    pools: Vec<(String, String, i64, i64)>,
    occs: Vec<Occ>,
    hist: Vec<i64>,
    hist_class: Vec<Vec<i64>>,
    weekday_aware: bool,
    var_pool: usize,
    income: usize,
    bills: usize,
    transfers: usize,
}

fn fnv(s: &str) -> u64 {
    let mut h: u64 = 0xcbf2_9ce4_8422_2325;
    for b in s.bytes() {
        h ^= u64::from(b);
        h = h.wrapping_mul(0x0100_0000_01b3);
    }
    h
}

fn money(path: &str, v: i64) -> Result<i64> {
    if (0..=MAX_CENTS).contains(&v) {
        Ok(v)
    } else {
        Err(EngineError::invalid(
            path,
            format!("a whole number of cents from 0 to {MAX_CENTS}"),
        ))
    }
}

fn balance(path: &str, v: i64) -> Result<i64> {
    if (-MAX_CENTS..=MAX_CENTS).contains(&v) {
        Ok(v)
    } else {
        Err(EngineError::invalid(
            path,
            format!("a whole number of cents within +-{MAX_CENTS}"),
        ))
    }
}

fn prob(path: &str, p: f64) -> Result<f64> {
    if p.is_finite() && (0.0..=1.0).contains(&p) {
        Ok(p)
    } else {
        Err(EngineError::invalid(path, "p is a number from 0 to 1"))
    }
}

fn add_months(z: i32, k: i32) -> i32 {
    let (y, m, d) = date::civil_from_days(z);
    let idx = y * 12 + m as i32 - 1 + k;
    let (ny, nm) = (idx.div_euclid(12), (idx.rem_euclid(12) + 1) as u32);
    date::days_from_civil(ny, nm, d.min(date::days_in_month(ny, nm)))
}

fn weekday(z: i32) -> usize {
    // 1970-01-01 was a Thursday; Monday = 0.
    (z + 3).rem_euclid(7) as usize
}

fn window(path: &str, w: &[String; 2]) -> Result<(i32, i32)> {
    let a = date::parse(&format!("{path}[0]"), &w[0])?;
    let b = date::parse(&format!("{path}[1]"), &w[1])?;
    if b < a {
        return Err(EngineError::invalid(path, "a window ends before it starts"));
    }
    Ok((a, b))
}

#[allow(clippy::too_many_arguments)]
fn expand(
    out: &mut Vec<Occ>,
    id: &str,
    (a, b): (i32, i32),
    repeat: &Option<Repeat>,
    today: i32,
    last: i32,
    mk: &dyn Fn(u64, i32, i32, i32) -> Occ,
    path: &str,
) -> Result<()> {
    let every = match repeat {
        Some(r) if (1..=24).contains(&r.every_months) => r.every_months as i32,
        Some(_) => {
            return Err(EngineError::invalid(
                &format!("{path}.repeat.every_months"),
                "every_months is 1 to 24",
            ));
        }
        None => 0,
    };
    let base = fnv(id);
    let mut k = 0i32;
    loop {
        let (wa, wb) = if every == 0 {
            (a, b)
        } else {
            (add_months(a, k * every), add_months(b, k * every))
        };
        if wa > last {
            break;
        }
        if wb >= today {
            let mid = wa + (wb - wa) / 2;
            let lo = wa.max(today);
            let stream = base ^ (k as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15);
            out.push(mk(stream, lo, wb, mid.max(today)));
            if out.len() > MAX_OCCURRENCES {
                return Err(EngineError::too_large(
                    path,
                    format!("more than {MAX_OCCURRENCES} occurrences"),
                ));
            }
        }
        if every == 0 {
            break;
        }
        k += 1;
    }
    Ok(())
}

fn compile(p: &Params) -> Result<Compiled> {
    compile_h(p, MAX_HORIZON)
}

/// `compile` with its own horizon ceiling: `cf_coverage` (slice CF7) looks up to 18 months ahead on the same items.
fn compile_h(p: &Params, max_horizon: u32) -> Result<Compiled> {
    let today = date::parse("today", &p.today)?;
    if !(1..=max_horizon).contains(&p.horizon_days) {
        return Err(EngineError::too_large(
            "horizon_days",
            format!("horizon_days is 1 to {max_horizon}"),
        ));
    }
    if p.paths > MAX_PATHS {
        return Err(EngineError::too_large(
            "paths",
            format!("at most {MAX_PATHS} paths"),
        ));
    }
    if p.items.len() + p.transfers.len() > MAX_ITEMS {
        return Err(EngineError::too_large(
            "items",
            format!("at most {MAX_ITEMS} items and transfers"),
        ));
    }
    if p.pools.len() > MAX_POOLS {
        return Err(EngineError::too_large(
            "pools",
            format!("at most {MAX_POOLS} pools"),
        ));
    }
    let horizon = p.horizon_days as i32;
    let last = today + horizon;
    let mut pools: Vec<(String, String, i64, i64)> = Vec::new();
    if p.pools.is_empty() {
        pools.push((
            "personal".into(),
            "personal".into(),
            balance("start_balance_cents", p.start_balance_cents.unwrap_or(0))?,
            money("buffer_cents", p.buffer_cents.unwrap_or(0))?,
        ));
    } else {
        if p.start_balance_cents.is_some() || p.buffer_cents.is_some() {
            return Err(EngineError::invalid(
                "pools",
                "give the balances in the pools, not at the top level",
            ));
        }
        for (i, q) in p.pools.iter().enumerate() {
            if q.id.is_empty() || pools.iter().any(|x| x.0 == q.id) {
                return Err(EngineError::invalid(
                    &format!("pools[{i}].id"),
                    "every pool has its own id",
                ));
            }
            if !["personal", "household", "activity", "savings"].contains(&q.kind.as_str()) {
                return Err(EngineError::invalid(
                    &format!("pools[{i}].kind"),
                    "kind is personal, household, activity or savings",
                ));
            }
            pools.push((
                q.id.clone(),
                q.kind.clone(),
                balance(
                    &format!("pools[{i}].start_balance_cents"),
                    q.start_balance_cents,
                )?,
                money(&format!("pools[{i}].buffer_cents"), q.buffer_cents)?,
            ));
        }
    }
    let pool_of = |path: &str, name: &Option<String>| -> Result<usize> {
        match name {
            None => Ok(0),
            Some(n) => pools
                .iter()
                .position(|x| &x.0 == n)
                .ok_or_else(|| EngineError::invalid(path, "no pool has this id")),
        }
    };
    let mut occs: Vec<Occ> = Vec::new();
    let (mut income, mut bills) = (0usize, 0usize);
    let mut seen: Vec<&str> = Vec::new();
    for (i, it) in p.items.iter().enumerate() {
        let at = format!("items[{i}]");
        if it.id.is_empty() || seen.contains(&it.id.as_str()) {
            return Err(EngineError::invalid(
                &format!("{at}.id"),
                "every item has its own id",
            ));
        }
        seen.push(&it.id);
        let sign = match it.kind.as_str() {
            "income" => {
                income += 1;
                1
            }
            "bill" => {
                bills += 1;
                -1
            }
            _ => {
                return Err(EngineError::invalid(
                    &format!("{at}.kind"),
                    "kind is income or bill",
                ));
            }
        };
        let (low, exp, high) = (
            money(&format!("{at}.low_cents"), it.low_cents)?,
            money(&format!("{at}.expected_cents"), it.expected_cents)?,
            money(&format!("{at}.high_cents"), it.high_cents)?,
        );
        if !(low <= exp && exp <= high) {
            return Err(EngineError::invalid(
                &at,
                "low_cents <= expected_cents <= high_cents",
            ));
        }
        let pr = prob(&format!("{at}.p"), it.p)?;
        let pool = pool_of(&format!("{at}.pool"), &it.pool)?;
        let w = window(&format!("{at}.window"), &it.window)?;
        let mk = |stream, lo, hi, mid| Occ {
            item: i,
            stream,
            pool,
            to_pool: None,
            lo,
            hi,
            mid,
            low,
            exp,
            high,
            p: pr,
            sign,
        };
        expand(&mut occs, &it.id, w, &it.repeat, today, last, &mk, &at)?;
    }
    let mut tseen: Vec<&str> = Vec::new();
    for (i, t) in p.transfers.iter().enumerate() {
        let at = format!("transfers[{i}]");
        if t.id.is_empty() || tseen.contains(&t.id.as_str()) {
            return Err(EngineError::invalid(
                &format!("{at}.id"),
                "every transfer has its own id",
            ));
        }
        tseen.push(&t.id);
        let from = pool_of(&format!("{at}.from"), &Some(t.from.clone()))?;
        let to = pool_of(&format!("{at}.to"), &Some(t.to.clone()))?;
        let amt = money(&format!("{at}.expected_cents"), t.expected_cents)?;
        let pr = prob(&format!("{at}.p"), t.p)?;
        let w = window(&format!("{at}.window"), &t.window)?;
        let mk = |stream, lo, hi, mid| Occ {
            item: usize::MAX,
            stream,
            pool: from,
            to_pool: Some(to),
            lo,
            hi,
            mid,
            low: amt,
            exp: amt,
            high: amt,
            p: pr,
            sign: 0,
        };
        expand(
            &mut occs,
            &format!("transfer:{}", t.id),
            w,
            &t.repeat,
            today,
            last,
            &mk,
            &at,
        )?;
    }
    let cells = u64::from(p.paths) * (u64::from(p.horizon_days) + 1) * pools.len() as u64;
    if cells > MAX_CELLS {
        return Err(EngineError::too_large(
            "paths",
            format!("paths x (horizon_days + 1) x pools is at most {MAX_CELLS}"),
        ));
    }
    let (mut hist, mut hist_class, mut weekday_aware, mut var_pool) =
        (Vec::new(), vec![Vec::new(); 7], true, 0usize);
    if let Some(v) = &p.variable {
        if v.daily_history_cents.len() > MAX_HISTORY {
            return Err(EngineError::too_large(
                "variable.daily_history_cents",
                format!("at most {MAX_HISTORY} days of history"),
            ));
        }
        let from = date::parse("variable.dates_from", &v.dates_from)?;
        for (i, c) in v.daily_history_cents.iter().enumerate() {
            let c = money(&format!("variable.daily_history_cents[{i}]"), *c)?;
            hist.push(c);
            hist_class[weekday(from + i as i32)].push(c);
        }
        weekday_aware = v.weekday_aware;
        var_pool = pool_of("variable.pool", &v.pool)?;
    }
    Ok(Compiled {
        today,
        horizon,
        pools,
        occs,
        hist,
        hist_class,
        weekday_aware,
        var_pool,
        income,
        bills,
        transfers: p.transfers.len(),
    })
}

// ── the draws ──────────────────────────────────────────────────────────────

fn div_round(a: i64, n: i64) -> i64 {
    if a >= 0 {
        (a + n / 2) / n
    } else {
        -((-a + n / 2) / n)
    }
}

/// Inverse CDF of the triangular distribution on [a, b] with mode c.
fn triangular(u: f64, a: f64, c: f64, b: f64) -> f64 {
    if b <= a {
        return a;
    }
    let fc = (c - a) / (b - a);
    if u < fc {
        a + (u * (b - a) * (c - a)).sqrt()
    } else {
        b - ((1.0 - u) * (b - a) * (b - c)).sqrt()
    }
}

fn pick_amount(o: &Occ, u: f64) -> i64 {
    if o.low == o.high {
        return o.exp;
    }
    (triangular(u, o.low as f64, o.exp as f64, o.high as f64).round() as i64).clamp(o.low, o.high)
}

fn pick_day(o: &Occ, u: f64) -> i32 {
    if o.lo >= o.hi {
        return o.lo;
    }
    let mode = o.mid.clamp(o.lo, o.hi);
    (triangular(u, f64::from(o.lo), f64::from(mode), f64::from(o.hi)).round() as i32)
        .clamp(o.lo, o.hi)
}

fn apply(delta: &mut [Vec<i64>], c: &Compiled, o: &Occ, day: i32, amount: i64) {
    let d = (day - c.today) as usize;
    match o.to_pool {
        Some(to) => {
            if to != o.pool {
                delta[o.pool][d] -= amount;
                delta[to][d] += amount;
            }
        }
        None => delta[o.pool][d] += o.sign * amount,
    }
}

fn cumulative(c: &Compiled, delta: &[Vec<i64>]) -> Vec<Vec<i64>> {
    c.pools
        .iter()
        .enumerate()
        .map(|(k, p)| {
            let mut bal = p.2;
            delta[k]
                .iter()
                .map(|d| {
                    bal += d;
                    bal
                })
                .collect()
        })
        .collect()
}

fn deterministic(c: &Compiled) -> Vec<Vec<i64>> {
    let days = c.horizon as usize + 1;
    let mut delta = vec![vec![0i64; days]; c.pools.len()];
    for o in &c.occs {
        if o.p >= 0.5 && o.mid <= c.today + c.horizon {
            apply(&mut delta, c, o, o.mid, o.exp);
        }
    }
    if !c.hist.is_empty() {
        let all = div_round(c.hist.iter().sum(), c.hist.len() as i64);
        let means: Vec<i64> = c
            .hist_class
            .iter()
            .map(|v| {
                if v.is_empty() {
                    all
                } else {
                    div_round(v.iter().sum(), v.len() as i64)
                }
            })
            .collect();
        for d in 1..=c.horizon {
            delta[c.var_pool][d as usize] -= if c.weekday_aware {
                means[weekday(c.today + d)]
            } else {
                all
            };
        }
    }
    cumulative(c, &delta)
}

fn path_run(c: &Compiled, seed: u64, path: u64) -> Vec<Vec<i64>> {
    let days = c.horizon as usize + 1;
    let mut delta = vec![vec![0i64; days]; c.pools.len()];
    let last = c.today + c.horizon;
    for o in &c.occs {
        let mut r = Xoshiro256pp::for_stream(seed, path, o.stream);
        let (up, ud, ua) = (r.open01(), r.open01(), r.open01());
        if up >= o.p {
            continue;
        }
        let day = pick_day(o, ud);
        if day > last {
            continue;
        }
        apply(&mut delta, c, o, day, pick_amount(o, ua));
    }
    if !c.hist.is_empty() {
        let mut r = Xoshiro256pp::for_stream(seed, path, VARIABLE_STREAM);
        for d in 1..=c.horizon {
            let class = &c.hist_class[weekday(c.today + d)];
            let from: &[i64] = if c.weekday_aware && !class.is_empty() {
                class
            } else {
                &c.hist
            };
            let k = ((r.open01() * from.len() as f64) as usize).min(from.len() - 1);
            delta[c.var_pool][d as usize] -= from[k];
        }
    }
    cumulative(c, &delta)
}

// ── the result ─────────────────────────────────────────────────────────────

fn round_cents(x: f64) -> i64 {
    x.round() as i64
}

fn pool_result(
    c: &Compiled,
    k: usize,
    worlds: &[Vec<Vec<i64>>],
    period_days: Option<u32>,
) -> PoolResult {
    let days = c.horizon as usize + 1;
    let buffer = c.pools[k].3;
    let n = worlds.len() as i64;
    let mut series: Vec<Row> = Vec::with_capacity(days);
    let mut below: Option<BelowBuffer> = None;
    let mut col: Vec<f64> = Vec::with_capacity(worlds.len());
    for d in 0..days {
        col.clear();
        col.extend(worlds.iter().map(|w| w[k][d] as f64));
        sort_f64(&mut col);
        let row = Row {
            date: date::format(c.today + d as i32),
            p10_cents: round_cents(quantile_sorted(&col, 0.10)),
            p50_cents: round_cents(quantile_sorted(&col, 0.50)),
            p90_cents: round_cents(quantile_sorted(&col, 0.90)),
        };
        if below.is_none() && row.p10_cents < buffer {
            let count = worlds.iter().filter(|w| w[k][d] < buffer).count() as i64;
            below = Some(BelowBuffer {
                date: row.date.clone(),
                probability_bp: count * 10_000 / n,
            });
        }
        series.push(row);
    }
    let low = |upto: usize| -> Lowest {
        let (mut best, mut at) = (i64::MAX, 0usize);
        for (d, r) in series.iter().enumerate().take(upto + 1) {
            if r.p50_cents < best {
                best = r.p50_cents;
                at = d;
            }
        }
        Lowest {
            date: series[at].date.clone(),
            p50_cents: series[at].p50_cents,
            p10_cents: series[at].p10_cents,
        }
    };
    PoolResult {
        id: c.pools[k].0.clone(),
        kind: c.pools[k].1.clone(),
        lowest_day: low(days - 1),
        lowest_day_period: period_days.map(|p| low((p.min(90) as usize).min(days - 1))),
        first_below_buffer: below,
        end: series[days - 1].clone(),
        series,
    }
}

pub fn run(p: &Params, ctx: &ExecCtx) -> Result<Output> {
    let c = compile(p)?;
    let worlds: Vec<Vec<Vec<i64>>> = if p.paths == 0 {
        vec![deterministic(&c)]
    } else {
        let one = |i: u32| path_run(&c, p.seed, u64::from(i));
        #[cfg(feature = "parallel")]
        let w: Vec<Vec<Vec<i64>>> = {
            use rayon::prelude::*;
            (0..p.paths).into_par_iter().map(one).collect()
        };
        #[cfg(not(feature = "parallel"))]
        let w: Vec<Vec<Vec<i64>>> = (0..p.paths).map(one).collect();
        w
    };
    ctx.check()?;
    let mut results: Vec<PoolResult> = (0..c.pools.len())
        .map(|k| pool_result(&c, k, &worlds, p.period_days))
        .collect();
    let assumptions = Assumptions {
        paths: p.paths,
        seed: p.seed,
        horizon_days: p.horizon_days,
        weekday_aware: c.weekday_aware,
        variable_history_days: c.hist.len(),
        income_items: c.income,
        bill_items: c.bills,
        transfers: c.transfers,
        occurrences: c.occs.len(),
        timing: "a flow lands at the end of its day; the start balance is the balance at the start of today; the variable spend counts from tomorrow",
    };
    let as_of = date::format(c.today);
    if p.pools.is_empty() {
        let r = results.remove(0);
        return Ok(Output {
            as_of,
            estimate: true,
            assumptions,
            flat: Some(FlatResult {
                series: r.series,
                lowest_day: r.lowest_day,
                lowest_day_period: r.lowest_day_period,
                first_below_buffer: r.first_below_buffer,
                end: r.end,
            }),
            pools: Vec::new(),
        });
    }
    Ok(Output {
        as_of,
        estimate: true,
        assumptions,
        flat: None,
        pools: results,
    })
}
