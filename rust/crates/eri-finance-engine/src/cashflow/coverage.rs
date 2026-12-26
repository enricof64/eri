// SPDX-License-Identifier: MPL-2.0
//! The year view and the trend alerts (`docs/dev/eri-finance-cashflow.md` 9.4, 9.5, 10.7, 10.9, slice CF7): the `cf_coverage` op.
//!
//! For each **big expense** of the next months it answers: how much cash the paying pool has on the day before the expense (the person's spendable cash, plus the
//! funds earmarked for THAT expense, minus the bills due earlier, minus the pool's buffer), projected with the **observed trend** of the variable spend; the margin
//! against the expense's high amount; a status (`covered`, `watch`, `short`); why (the drivers, each with its effect in cents); and the three levers with their
//! arithmetic. Everything is **integer cents**; `f64` is used only for the triangular draws and the percentiles of a sampled series, and what leaves is rounded
//! half away from zero. The words are the caller's: this op never recommends anything.
//!
//! * The items are those of `cf_forecast` (the forecast machinery compiles them, over a horizon of up to 18 months): `incomes[]`, `fixed[]` (the bills of the
//!   monthly buckets, repeating) and `big[]`; the pools, buffers and transfers are the ones of 10.9, and the margin of a big expense is computed on ITS paying pool.
//! * The variable spend is the median of the last three full months of `variable.monthly_history_cents`, plus the linear trend of those three months (the slope is
//!   `(c - a) / 2` per month, `trend: "linear_damped"`), **damped by half beyond three months** so the line does not run away; `trend: "flat"` has no slope. The
//!   month's amount is spread over its days by cumulative rounding (exact to the cent); the current month counts from tomorrow.
//! * `paths = 0` is the **deterministic line** (an item counts when `p >= 0.5`, on the middle day of its window, at its expected amount): the golden-testable core,
//!   answered to the cent by the Python reference (`plan/cashflow_coverage.py`, golden kind `cf_coverage`). `paths > 0` draws `paths` worlds like `cf_forecast`
//!   (an item present with its probability, on a triangular day and amount; each month's variable spend scaled by the ratio of a month drawn from the history to
//!   its median); same request, same bytes, whatever the number of threads. The levers and the drivers are always computed on the deterministic line.
//! * A reserve earmark pays for ITS expense: `earmarks[{reserve, funded_cents}]` (the reserve is the id of a big expense) is added to that expense's own cash, and
//!   an earlier funded expense takes only `amount - funded` from the pool.
//!
//! Timing is that of `cf_forecast`: a flow lands at the END of its day; the cash before an expense is the balance at the end of the day before its window starts.

use serde::{Deserialize, Serialize};

use super::*;

pub const MAX_COVERAGE_MONTHS: u32 = 18;
const MAX_COVERAGE_HORIZON: u32 = 600;
const MAX_SHIFT_DAYS: i32 = 180;
const MAX_HIST_MONTHS: usize = 60;
const COVERAGE_STREAM: u64 = 0x434F_5645_5241_4745;
const COVERED_BP: i64 = 20; // `watch` below 20% of the high amount

fn paths_cov() -> u32 {
    1000
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Flow {
    pub id: String,
    pub window: [String; 2],
    pub expected_cents: i64,
    #[serde(default)]
    pub low_cents: Option<i64>,
    #[serde(default)]
    pub high_cents: Option<i64>,
    #[serde(default = "one")]
    pub p: f64,
    #[serde(default)]
    pub repeat: Option<Repeat>,
    #[serde(default)]
    pub pool: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Big {
    pub id: String,
    pub window: [String; 2],
    pub low_cents: i64,
    pub expected_cents: i64,
    pub high_cents: i64,
    #[serde(default = "one")]
    pub p: f64,
    #[serde(default)]
    pub pool: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Earmark {
    pub reserve: String,
    pub funded_cents: i64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MonthlyVariable {
    /// The full calendar months, oldest first; at least three (the last three drive the projection), the others only widen the draws.
    pub monthly_history_cents: Vec<i64>,
    /// `linear_damped` (default) or `flat`.
    #[serde(default)]
    pub trend: Option<String>,
    #[serde(default)]
    pub pool: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Params {
    pub today: String,
    pub months: u32,
    #[serde(default)]
    pub seed: u64,
    #[serde(default = "paths_cov")]
    pub paths: u32,
    #[serde(default)]
    pub start_balance_cents: Option<i64>,
    #[serde(default)]
    pub buffer_cents: Option<i64>,
    #[serde(default)]
    pub pools: Vec<PoolIn>,
    #[serde(default)]
    pub transfers: Vec<Transfer>,
    #[serde(default)]
    pub earmarks: Vec<Earmark>,
    #[serde(default)]
    pub incomes: Vec<Flow>,
    #[serde(default)]
    pub fixed: Vec<Flow>,
    #[serde(default)]
    pub big: Vec<Big>,
    #[serde(default)]
    pub variable: Option<MonthlyVariable>,
    /// The upcoming paydays (ISO days), for the lever «raise the set-aside to X per payday».
    #[serde(default)]
    pub paydays: Vec<String>,
}

// ── the answer ─────────────────────────────────────────────────────────────

#[derive(Debug, Serialize)]
pub struct MonthRow {
    pub month: String,
    pub date: String,
    pub p10_cents: i64,
    pub p50_cents: i64,
    pub p90_cents: i64,
}

#[derive(Debug, Serialize)]
pub struct PoolMonths {
    pub id: String,
    pub kind: String,
    pub months: Vec<MonthRow>,
}

#[derive(Debug, Serialize)]
pub struct Driver {
    pub kind: &'static str,
    pub cents_per_month: i64,
    pub effect_cents: i64,
}

#[derive(Debug, Serialize)]
pub struct Levers {
    pub need_cents: i64,
    pub extra_per_payday_cents: Option<i64>,
    pub max_variable_per_day_cents: Option<i64>,
    pub shift_days: Option<i32>,
}

#[derive(Debug, Serialize)]
pub struct BigResult {
    pub id: String,
    pub pool: String,
    pub window: [String; 2],
    pub high_cents: i64,
    pub funded_cents: i64,
    pub cash_before_p50_cents: i64,
    pub cash_before_p10_cents: i64,
    pub margin_p50_cents: i64,
    pub margin_p10_cents: i64,
    pub status: &'static str,
    pub first_short_month: Option<String>,
    pub drivers: Vec<Driver>,
    pub levers: Option<Levers>,
}

#[derive(Debug, Serialize)]
pub struct Skipped {
    pub id: String,
    pub reason: &'static str,
}

#[derive(Debug, Serialize)]
pub struct Assumptions {
    pub paths: u32,
    pub seed: u64,
    pub months: u32,
    pub horizon_days: u32,
    pub trend: &'static str,
    pub variable_months: usize,
    pub big_items: usize,
    pub occurrences: usize,
    pub timing: &'static str,
}

#[derive(Debug, Serialize)]
pub struct Output {
    pub as_of: String,
    pub estimate: bool,
    pub assumptions: Assumptions,
    pub pools: Vec<PoolMonths>,
    pub big: Vec<BigResult>,
    pub skipped: Vec<Skipped>,
}

// ── the variable spend ─────────────────────────────────────────────────────

struct Var {
    base: i64,
    /// `c - a`: twice the slope per month.
    ca: i64,
    linear: bool,
    hist: Vec<i64>,
    pool: usize,
}

fn median3(a: i64, b: i64, c: i64) -> i64 {
    let mut v = [a, b, c];
    v.sort_unstable();
    v[1]
}

impl Var {
    /// The projected spend of the month `n` months after the last full month (`n = 1` is the current month): the median plus the slope, damped by half beyond
    /// three months; never below zero.
    fn projected(&self, n: i32) -> i64 {
        if !self.linear {
            return self.base;
        }
        let w = if n <= 3 {
            2 * i64::from(n)
        } else {
            i64::from(n) + 3
        };
        (self.base + div_round(self.ca * w, 4)).max(0)
    }
}

/// The daily spend of a variable line (index 0 unused: the spend counts from tomorrow), a month's amount spread by cumulative rounding.
fn var_line(today: i32, horizon: i32, amount: &dyn Fn(i32) -> i64) -> Vec<i64> {
    let mut line = vec![0i64; horizon as usize + 1];
    let m0 = date::month_ord(today);
    for d in 1..=horizon {
        let z = today + d;
        let (y, m, day) = date::civil_from_days(z);
        let a = amount(date::month_ord(z) - m0);
        let dim = i64::from(date::days_in_month(y, m));
        let t = i64::from(day);
        line[d as usize] = a * t / dim - a * (t - 1) / dim;
    }
    line
}

// ── the compiled request ───────────────────────────────────────────────────

struct Cov {
    n_inc: usize,
    big0: usize,
    funded: Vec<i64>,
    var: Option<Var>,
    months: i32,
    paydays: Vec<i32>,
}

fn ceil_div(a: i64, n: i64) -> i64 {
    if a <= 0 { 0 } else { (a + n - 1) / n }
}

fn flow_item(prefix: &str, kind: &str, f: &Flow) -> Item {
    Item {
        id: format!("{prefix}:{}", f.id),
        kind: kind.into(),
        window: f.window.clone(),
        low_cents: f.low_cents.unwrap_or(f.expected_cents),
        expected_cents: f.expected_cents,
        high_cents: f.high_cents.unwrap_or(f.expected_cents),
        p: f.p,
        repeat: f.repeat.clone(),
        pool: f.pool.clone(),
    }
}

fn end_of_month(today: i32, months: u32) -> i32 {
    let (y, m, _) = date::civil_from_days(today);
    let idx = y * 12 + m as i32 - 1 + months as i32 - 1;
    let (ny, nm) = (idx.div_euclid(12), (idx.rem_euclid(12) + 1) as u32);
    date::days_from_civil(ny, nm, date::days_in_month(ny, nm))
}

struct Built {
    c: Compiled,
    cv: Cov,
    big: Vec<Big>,
    linear: bool,
}

fn build(p: &Params) -> Result<Built> {
    if !(1..=MAX_COVERAGE_MONTHS).contains(&p.months) {
        return Err(EngineError::too_large(
            "months",
            format!("months is 1 to {MAX_COVERAGE_MONTHS}"),
        ));
    }
    let today = date::parse("today", &p.today)?;
    let horizon = ((end_of_month(today, p.months) - today).max(1)) as u32;
    let mut items: Vec<Item> = Vec::new();
    for f in &p.incomes {
        items.push(flow_item("inc", "income", f));
    }
    for f in &p.fixed {
        items.push(flow_item("fix", "bill", f));
    }
    let big0 = items.len();
    for b in &p.big {
        items.push(Item {
            id: format!("big:{}", b.id),
            kind: "bill".into(),
            window: b.window.clone(),
            low_cents: b.low_cents,
            expected_cents: b.expected_cents,
            high_cents: b.high_cents,
            p: b.p,
            repeat: None,
            pool: b.pool.clone(),
        });
    }
    let fp = super::Params {
        today: p.today.clone(),
        horizon_days: horizon,
        seed: p.seed,
        paths: p.paths,
        start_balance_cents: p.start_balance_cents,
        buffer_cents: p.buffer_cents,
        items,
        variable: None,
        pools: p.pools.clone(),
        transfers: p.transfers.clone(),
        period_days: None,
    };
    let c = compile_h(&fp, MAX_COVERAGE_HORIZON)?;
    let mut funded = vec![0i64; p.big.len()];
    for (i, e) in p.earmarks.iter().enumerate() {
        let at = format!("earmarks[{i}]");
        let k = p
            .big
            .iter()
            .position(|b| b.id == e.reserve)
            .ok_or_else(|| {
                EngineError::invalid(&format!("{at}.reserve"), "no big expense has this id")
            })?;
        funded[k] += money(&format!("{at}.funded_cents"), e.funded_cents)?;
    }
    let mut paydays = Vec::new();
    for (i, d) in p.paydays.iter().enumerate() {
        paydays.push(date::parse(&format!("paydays[{i}]"), d)?);
    }
    let (mut var, mut linear) = (None, true);
    if let Some(v) = &p.variable {
        if v.monthly_history_cents.len() < 3 || v.monthly_history_cents.len() > MAX_HIST_MONTHS {
            return Err(EngineError::invalid(
                "variable.monthly_history_cents",
                format!("three to {MAX_HIST_MONTHS} full months"),
            ));
        }
        for (i, h) in v.monthly_history_cents.iter().enumerate() {
            money(&format!("variable.monthly_history_cents[{i}]"), *h)?;
        }
        linear = match v.trend.as_deref() {
            None | Some("linear_damped") => true,
            Some("flat") => false,
            Some(_) => {
                return Err(EngineError::invalid(
                    "variable.trend",
                    "trend is linear_damped or flat",
                ));
            }
        };
        let n = v.monthly_history_cents.len();
        let (a, b, cc) = (
            v.monthly_history_cents[n - 3],
            v.monthly_history_cents[n - 2],
            v.monthly_history_cents[n - 1],
        );
        let pool = match &v.pool {
            None => 0,
            Some(name) => c
                .pools
                .iter()
                .position(|x| &x.0 == name)
                .ok_or_else(|| EngineError::invalid("variable.pool", "no pool has this id"))?,
        };
        var = Some(Var {
            base: median3(a, b, cc),
            ca: cc - a,
            linear,
            hist: v.monthly_history_cents.clone(),
            pool,
        });
    }
    Ok(Built {
        c,
        cv: Cov {
            n_inc: p.incomes.len(),
            big0,
            funded,
            var,
            months: p.months as i32,
            paydays,
        },
        big: p.big.clone(),
        linear,
    })
}

// ── the worlds ─────────────────────────────────────────────────────────────

fn offset(delta: &mut [Vec<i64>], c: &Compiled, cv: &Cov, o: &Occ, day: i32, amount: i64) {
    if o.item != usize::MAX && o.item >= cv.big0 && o.sign < 0 {
        let f = cv.funded[o.item - cv.big0];
        if f > 0 {
            delta[o.pool][(day - c.today) as usize] += f.min(amount);
        }
    }
}

fn det_amounts(var: &Var, months: i32, trended: bool) -> Vec<i64> {
    (0..months)
        .map(|j| {
            if trended {
                var.projected(j + 1)
            } else {
                var.base
            }
        })
        .collect()
}

/// One world: the cumulative balance of each pool. `path = None` is the deterministic line.
fn world(c: &Compiled, cv: &Cov, seed: u64, path: Option<u64>) -> Vec<Vec<i64>> {
    let days = c.horizon as usize + 1;
    let mut delta = vec![vec![0i64; days]; c.pools.len()];
    let last = c.today + c.horizon;
    for o in &c.occs {
        match path {
            None => {
                if o.p >= 0.5 && o.mid <= last {
                    apply(&mut delta, c, o, o.mid, o.exp);
                    offset(&mut delta, c, cv, o, o.mid, o.exp);
                }
            }
            Some(pi) => {
                let mut r = Xoshiro256pp::for_stream(seed, pi, o.stream);
                let (up, ud, ua) = (r.open01(), r.open01(), r.open01());
                if up >= o.p {
                    continue;
                }
                let day = pick_day(o, ud);
                if day > last {
                    continue;
                }
                let amount = pick_amount(o, ua);
                apply(&mut delta, c, o, day, amount);
                offset(&mut delta, c, cv, o, day, amount);
            }
        }
    }
    if let Some(v) = &cv.var {
        let amounts: Vec<i64> = match path {
            None => det_amounts(v, cv.months, true),
            Some(pi) => {
                let mut r = Xoshiro256pp::for_stream(seed, pi, COVERAGE_STREAM);
                (0..cv.months)
                    .map(|j| {
                        let k = ((r.open01() * v.hist.len() as f64) as usize).min(v.hist.len() - 1);
                        let ratio = if v.base > 0 {
                            v.hist[k] as f64 / v.base as f64
                        } else {
                            1.0
                        };
                        round_cents(v.projected(j + 1) as f64 * ratio).max(0)
                    })
                    .collect()
            }
        };
        let line = var_line(c.today, c.horizon, &|j| amounts[j as usize]);
        for d in 1..=c.horizon as usize {
            delta[v.pool][d] -= line[d];
        }
    }
    cumulative(c, &delta)
}

fn ordered(col: &mut [f64]) -> (i64, i64, i64) {
    sort_f64(col);
    (
        round_cents(quantile_sorted(col, 0.10)),
        round_cents(quantile_sorted(col, 0.50)),
        round_cents(quantile_sorted(col, 0.90)),
    )
}

pub fn run(p: &Params, ctx: &ExecCtx) -> Result<Output> {
    let b = build(p)?;
    let (c, cv) = (&b.c, &b.cv);
    let det = world(c, cv, p.seed, None);
    let worlds: Vec<Vec<Vec<i64>>> = if p.paths == 0 {
        vec![det.clone()]
    } else {
        let one = |i: u32| world(c, cv, p.seed, Some(u64::from(i)));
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
    let last = c.today + c.horizon;
    // the month strip of every pool
    let mut pools: Vec<PoolMonths> = Vec::new();
    let mut p50_at: Vec<Vec<i64>> = Vec::new();
    for (k, q) in c.pools.iter().enumerate() {
        let mut rows = Vec::new();
        let mut mid = Vec::new();
        for j in 0..cv.months {
            let end = end_of_month(c.today, (j + 1) as u32);
            let idx = (end - c.today) as usize;
            let mut col: Vec<f64> = worlds.iter().map(|w| w[k][idx] as f64).collect();
            let (lo, md, hi) = ordered(&mut col);
            mid.push(md);
            rows.push(MonthRow {
                month: date::month_key(end),
                date: date::format(end),
                p10_cents: lo,
                p50_cents: md,
                p90_cents: hi,
            });
        }
        p50_at.push(mid);
        pools.push(PoolMonths {
            id: q.0.clone(),
            kind: q.1.clone(),
            months: rows,
        });
    }
    // the deterministic variable lines (with and without the trend), for the drivers and the levers
    let (vt, vf) = match &cv.var {
        Some(v) => (
            var_line(c.today, c.horizon, &|j| {
                det_amounts(v, cv.months, true)[j as usize]
            }),
            var_line(c.today, c.horizon, &|j| {
                det_amounts(v, cv.months, false)[j as usize]
            }),
        ),
        None => (Vec::new(), Vec::new()),
    };
    let mut big = Vec::new();
    let mut skipped = Vec::new();
    for (bi, item) in b.big.iter().enumerate() {
        let me = cv.big0 + bi;
        let Some(o) = c.occs.iter().find(|o| o.item == me) else {
            skipped.push(Skipped {
                id: item.id.clone(),
                reason: "outside_the_months_or_past",
            });
            continue;
        };
        let (pool, rf) = (o.pool, o.lo);
        let idx = rf - c.today;
        let buffer = c.pools[pool].3;
        let f = cv.funded[bi];
        let high = item.high_cents;
        let before = |line: &Vec<i64>| -> i64 {
            if idx <= 0 {
                c.pools[pool].2
            } else {
                line[(idx - 1) as usize]
            }
        };
        let mut col: Vec<f64> = worlds
            .iter()
            .map(|w| (before(&w[pool]) - buffer + f) as f64)
            .collect();
        sort_f64(&mut col);
        let p10 = round_cents(quantile_sorted(&col, 0.10));
        let p50 = round_cents(quantile_sorted(&col, 0.50));
        let (m50, m10) = (p50 - high, p10 - high);
        let thr = div_round(high * COVERED_BP, 100);
        let status = if m50 < 0 {
            "short"
        } else if m50 < thr || m10 < 0 {
            "watch"
        } else {
            "covered"
        };
        // first month the paying pool's median cash stops covering it
        let mut first_short = None;
        for j in 0..cv.months {
            let end = end_of_month(c.today, (j + 1) as u32);
            if date::month_ord(end) > date::month_ord(rf) {
                break;
            }
            if p50_at[pool][j as usize] - buffer + f < high {
                first_short = Some(date::month_key(end));
                break;
            }
        }
        // the drivers, on the deterministic line
        let months_to = ceil_div(i64::from(idx.max(0)), 30).max(1);
        let mut drivers: Vec<Driver> = Vec::new();
        if let Some(v) = &cv.var
            && v.pool == pool
            && v.linear
        {
            let eff: i64 = (1..idx.max(1))
                .map(|d| vt[d as usize] - vf[d as usize])
                .sum();
            if eff > 0 {
                drivers.push(Driver {
                    kind: "variable_trend",
                    cents_per_month: div_round(v.ca, 2),
                    effect_cents: eff,
                });
            }
        }
        let earlier: i64 = c
            .occs
            .iter()
            .filter(|q| {
                q.item != usize::MAX
                    && q.item >= cv.big0
                    && q.item != me
                    && q.pool == pool
                    && q.p >= 0.5
                    && q.mid < rf
                    && q.mid <= last
            })
            .map(|q| q.exp - cv.funded[q.item - cv.big0].min(q.exp))
            .sum();
        if earlier > 0 {
            drivers.push(Driver {
                kind: "earlier_big_expense",
                cents_per_month: div_round(earlier, months_to),
                effect_cents: earlier,
            });
        }
        let gap: i64 = c
            .occs
            .iter()
            .filter(|q| q.item < cv.n_inc && q.pool == pool && q.mid < rf && q.p < 1.0)
            .map(|q| div_round(q.exp * (10_000 - (q.p * 10_000.0).round() as i64), 10_000))
            .sum();
        if gap > 0 {
            drivers.push(Driver {
                kind: "income_below_plan",
                cents_per_month: div_round(gap, months_to),
                effect_cents: gap,
            });
        }
        drivers.sort_by(|a, b2| {
            b2.effect_cents
                .cmp(&a.effect_cents)
                .then(a.kind.cmp(b2.kind))
        });
        // the levers (arithmetic, never advice)
        let levers = if status == "covered" {
            None
        } else {
            let need = (thr - m50).max(-m10).max(0);
            let n_pay = cv
                .paydays
                .iter()
                .filter(|d| **d > c.today && **d < rf)
                .count() as i64;
            let n = if n_pay > 0 { n_pay } else { months_to };
            let maxvar = match &cv.var {
                Some(v) if v.pool == pool && idx > 1 => {
                    let total: i64 = (1..idx).map(|d| vt[d as usize]).sum();
                    Some((total - need).max(0) / i64::from(idx - 1))
                }
                _ => None,
            };
            let own_counted = o.p >= 0.5 && o.mid <= last;
            let own_net = o.exp - f.min(o.exp);
            let own_idx = o.mid - c.today;
            let mut shift = None;
            for s in 1..=MAX_SHIFT_DAYS.min(c.horizon - idx) {
                let k = idx + s;
                let bal = det[pool][(k - 1) as usize]
                    + if own_counted && own_idx < k {
                        own_net
                    } else {
                        0
                    };
                if bal - buffer + f - high >= thr {
                    shift = Some(s);
                    break;
                }
            }
            Some(Levers {
                need_cents: need,
                extra_per_payday_cents: Some(ceil_div(need, n)),
                max_variable_per_day_cents: maxvar,
                shift_days: shift,
            })
        };
        big.push(BigResult {
            id: item.id.clone(),
            pool: c.pools[pool].0.clone(),
            window: [date::format(rf), item.window[1].clone()],
            high_cents: high,
            funded_cents: f,
            cash_before_p50_cents: p50,
            cash_before_p10_cents: p10,
            margin_p50_cents: m50,
            margin_p10_cents: m10,
            status,
            first_short_month: first_short,
            drivers,
            levers,
        });
    }
    Ok(Output {
        as_of: date::format(c.today),
        estimate: true,
        assumptions: Assumptions {
            paths: p.paths,
            seed: p.seed,
            months: p.months,
            horizon_days: c.horizon as u32,
            trend: if cv.var.is_none() {
                "none"
            } else if b.linear {
                "linear_damped"
            } else {
                "flat"
            },
            variable_months: cv.var.as_ref().map_or(0, |v| v.hist.len()),
            big_items: b.big.len(),
            occurrences: c.occs.len(),
            timing: "a flow lands at the end of its day; the cash before an expense is the balance at the end of the day before its window starts, minus the pool's buffer, plus the funds earmarked for it",
        },
        pools,
        big,
        skipped,
    })
}
