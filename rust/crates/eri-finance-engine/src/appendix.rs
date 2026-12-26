// SPDX-License-Identifier: MPL-2.0
//! Goal and debt what-ifs (`docs/dev/eri-finance-cashflow.md` Appendix A, slice CF13): the `cf_goal_eta` and `cf_debt_payoff` ops.
//!
//! Both are **deterministic and integer**: every figure is a whole number of cents, every division rounds half away from zero (the amounts are never negative,
//! so half up) and no `f64` is involved. The Python reference (`plan/cashflow_appendix.py`) answers the same cases to the cent
//! (`shared/finance-match-golden`, kinds `cf_goal_eta` and `cf_debt_payoff`).
//!
//! * `cf_goal_eta`: a balance earns, each calendar day from `today`, `round(balance * annual_rate_bp / 3_650_000)` on the balance at the start of the day; a
//!   contribution lands at the END of each payday. The ETA is the first day the balance reaches the target; `required_per_payday_cents` is the least
//!   contribution per payday that reaches it on `target_date`, searched on the same integer simulation.
//! * `cf_debt_payoff`: monthly interest `round(balance * apr_bp / 120_000)` on the opening balance, every minimum first (capped at balance plus interest), then the
//!   extra and the freed minimums on the first open debt of the strategy (what it cannot use cascades), ties by the smaller id; plus the baseline (no extra, no
//!   rolling) and the deltas. Never advice, never a write.

use std::collections::{BTreeSet, HashSet};

use serde::{Deserialize, Serialize};

use crate::date;
use crate::error::{EngineError, Result};

pub const MAX_CENTS: i64 = 1_000_000_000_000;
const MAX_BALANCE: i128 = 1_000_000_000_000_000;
pub const MAX_PAYDAYS: usize = 2000;
pub const MAX_SPAN_DAYS: i32 = 7305;
pub const MAX_WHAT_IF: usize = 20;
pub const MAX_DEBTS: usize = 50;
pub const MAX_MONTHS: u32 = 1200;
pub const SCHEDULE_ROWS: usize = 600;
const RATE_MAX_BP: i64 = 10_000;
const APR_MAX_BP: i64 = 100_000;
const DAY_DEN: i128 = 3_650_000;
const MONTH_DEN: i128 = 120_000;

fn half_up(num: i128, den: i128) -> i128 {
    (num + den / 2) / den
}

fn money(path: &str, v: i64) -> Result<i64> {
    if (0..=MAX_CENTS).contains(&v) {
        Ok(v)
    } else {
        Err(EngineError::invalid(
            path,
            format!("is a whole number from 0 to {MAX_CENTS}"),
        ))
    }
}

fn grows() -> EngineError {
    EngineError::invalid(
        "params",
        "the balance grows past what this calculation holds",
    )
}

// ── A.1 goals ────────────────────────────────────────────────────────────────

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WhatIf {
    pub extra_cents: i64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GoalParams {
    pub today: String,
    pub target_cents: i64,
    #[serde(default)]
    pub current_cents: i64,
    #[serde(default)]
    pub contribution_cents: i64,
    #[serde(default)]
    pub paydays: Vec<String>,
    #[serde(default)]
    pub annual_rate_bp: i64,
    #[serde(default)]
    pub target_date: Option<String>,
    #[serde(default)]
    pub what_if: Vec<WhatIf>,
}

struct Goal {
    today: i32,
    target: i64,
    cur: i64,
    contrib: i64,
    rate: i64,
    days: Vec<i32>,
    td: Option<i32>,
    extras: Vec<i64>,
}

struct Run {
    eta: Option<i32>,
    periods: Option<u32>,
    fin: i128,
}

fn compile_goal(p: &GoalParams) -> Result<Goal> {
    let today = date::parse("today", &p.today)?;
    if !(1..=MAX_CENTS).contains(&p.target_cents) {
        return Err(EngineError::invalid(
            "target_cents",
            format!("is a whole number from 1 to {MAX_CENTS}"),
        ));
    }
    let cur = money("current_cents", p.current_cents)?;
    let contrib = money("contribution_cents", p.contribution_cents)?;
    if !(0..=RATE_MAX_BP).contains(&p.annual_rate_bp) {
        return Err(EngineError::invalid(
            "annual_rate_bp",
            format!("is a whole number from 0 to {RATE_MAX_BP}"),
        ));
    }
    if p.paydays.len() > MAX_PAYDAYS {
        return Err(EngineError::too_large(
            "paydays",
            format!("at most {MAX_PAYDAYS} dates"),
        ));
    }
    let mut set = BTreeSet::new();
    for s in &p.paydays {
        let d = date::parse("paydays[]", s)?;
        if d >= today {
            set.insert(d);
        }
    }
    let days: Vec<i32> = set.into_iter().collect();
    if days.last().is_some_and(|d| d - today > MAX_SPAN_DAYS) {
        return Err(EngineError::too_large(
            "paydays",
            format!("reach further than {MAX_SPAN_DAYS} days"),
        ));
    }
    let td = match &p.target_date {
        Some(s) => Some(date::parse("target_date", s)?),
        None => None,
    };
    if p.what_if.len() > MAX_WHAT_IF {
        return Err(EngineError::too_large(
            "what_if",
            format!("at most {MAX_WHAT_IF} items"),
        ));
    }
    let mut extras = Vec::new();
    for (i, w) in p.what_if.iter().enumerate() {
        extras.push(money(&format!("what_if[{i}].extra_cents"), w.extra_cents)?);
    }
    Ok(Goal {
        today,
        target: p.target_cents,
        cur,
        contrib,
        rate: p.annual_rate_bp,
        days,
        td,
        extras,
    })
}

fn run_goal(c: &Goal, per: i64, until: Option<i32>) -> Result<Run> {
    let mut bal = c.cur as i128;
    let target = c.target as i128;
    let paid: HashSet<i32> = c.days.iter().copied().collect();
    let last = until.unwrap_or_else(|| c.days.last().copied().unwrap_or(c.today));
    let mut eta = if bal >= target { Some(c.today) } else { None };
    let mut periods = if eta.is_some() { Some(0u32) } else { None };
    let mut n = 0u32;
    let mut d = c.today;
    while d <= last {
        if c.rate != 0 {
            bal += half_up(bal * c.rate as i128, DAY_DEN);
        }
        if paid.contains(&d) {
            bal += per as i128;
            n += 1;
        }
        if bal > MAX_BALANCE {
            return Err(grows());
        }
        if eta.is_none() && bal >= target {
            eta = Some(d);
            periods = Some(n);
        }
        d += 1;
    }
    Ok(Run {
        eta,
        periods,
        fin: bal,
    })
}

fn required(c: &Goal) -> Result<Option<i64>> {
    let Some(td) = c.td else { return Ok(None) };
    if c.cur >= c.target {
        return Ok(Some(0));
    }
    let n = c.days.iter().filter(|d| **d <= td).count() as i64;
    if n == 0 || td < c.today {
        return Ok(None);
    }
    if c.rate == 0 {
        let gap = c.target - c.cur;
        return Ok(Some((gap + n - 1) / n));
    }
    let (mut lo, mut hi) = (0i64, (c.target - c.cur + n - 1) / n);
    while lo < hi {
        let mid = (lo + hi) / 2;
        if run_goal(c, mid, Some(td))?.fin >= c.target as i128 {
            hi = mid;
        } else {
            lo = mid + 1;
        }
    }
    Ok(Some(lo))
}

#[derive(Debug, Serialize)]
pub struct WhatIfOut {
    pub extra_cents: i64,
    pub eta: Option<String>,
    pub periods: Option<u32>,
    pub final_cents: i64,
    pub days_saved: Option<i32>,
    pub required_per_payday_cents: Option<i64>,
    pub gap_per_payday_cents: Option<i64>,
}

#[derive(Debug, Serialize)]
pub struct GoalResult {
    pub estimate: bool,
    pub today: String,
    pub target_cents: i64,
    pub current_cents: i64,
    pub contribution_cents: i64,
    pub annual_rate_bp: i64,
    pub paydays: usize,
    pub eta: Option<String>,
    pub periods: Option<u32>,
    pub final_cents: i64,
    pub target_date: Option<String>,
    pub required_per_payday_cents: Option<i64>,
    pub what_if: Vec<WhatIfOut>,
}

pub fn goal_eta(p: &GoalParams) -> Result<GoalResult> {
    let c = compile_goal(p)?;
    let base = run_goal(&c, c.contrib, None)?;
    let req = required(&c)?;
    let mut what_if = Vec::new();
    for x in &c.extras {
        let r = run_goal(&c, c.contrib + x, None)?;
        let saved = match (base.eta, r.eta) {
            (Some(a), Some(b)) => Some(a - b),
            _ => None,
        };
        what_if.push(WhatIfOut {
            extra_cents: *x,
            eta: r.eta.map(date::format),
            periods: r.periods,
            final_cents: r.fin as i64,
            days_saved: saved,
            required_per_payday_cents: req,
            gap_per_payday_cents: req.map(|q| (q - (c.contrib + x)).max(0)),
        });
    }
    Ok(GoalResult {
        estimate: true,
        today: date::format(c.today),
        target_cents: c.target,
        current_cents: c.cur,
        contribution_cents: c.contrib,
        annual_rate_bp: c.rate,
        paydays: c.days.len(),
        eta: base.eta.map(date::format),
        periods: base.periods,
        final_cents: base.fin as i64,
        target_date: c.td.map(date::format),
        required_per_payday_cents: req,
        what_if,
    })
}

// ── A.2 debts ────────────────────────────────────────────────────────────────

fn avalanche() -> String {
    "avalanche".to_string()
}
fn yes() -> bool {
    true
}
fn six_hundred() -> u32 {
    600
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DebtIn {
    pub id: String,
    pub balance_cents: i64,
    #[serde(default)]
    pub apr_bp: i64,
    #[serde(default)]
    pub min_payment_cents: i64,
    #[serde(default)]
    pub due_day: Option<i64>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DebtParams {
    pub start: String,
    pub debts: Vec<DebtIn>,
    #[serde(default = "avalanche")]
    pub strategy: String,
    #[serde(default)]
    pub order: Option<Vec<String>>,
    #[serde(default)]
    pub extra_cents: i64,
    #[serde(default = "yes")]
    pub roll_freed_minimums: bool,
    #[serde(default = "six_hundred")]
    pub max_months: u32,
}

struct Debt {
    id: String,
    balance: i64,
    apr: i64,
    min: i64,
}

struct Plan {
    y: i32,
    m: u32,
    debts: Vec<Debt>,
    strategy: String,
    order: Vec<String>,
    extra: i64,
    roll: bool,
    max: u32,
}

fn compile_debt(p: &DebtParams) -> Result<Plan> {
    let bad = || EngineError::invalid("start", "is a month, YYYY-MM");
    let b = p.start.as_bytes();
    if b.len() != 7 || b[4] != b'-' || !p.start.is_ascii() {
        return Err(bad());
    }
    let num = |s: &str| -> Option<i32> {
        if s.bytes().all(|c| c.is_ascii_digit()) {
            s.parse().ok()
        } else {
            None
        }
    };
    let (Some(y), Some(m)) = (num(&p.start[..4]), num(&p.start[5..])) else {
        return Err(bad());
    };
    if !(1900..=2200).contains(&y) || !(1..=12).contains(&m) {
        return Err(bad());
    }
    if !["snowball", "avalanche", "custom"].contains(&p.strategy.as_str()) {
        return Err(EngineError::invalid(
            "strategy",
            "is snowball, avalanche or custom",
        ));
    }
    let extra = money("extra_cents", p.extra_cents)?;
    if !(1..=MAX_MONTHS).contains(&p.max_months) {
        return Err(EngineError::invalid(
            "max_months",
            format!("is a whole number from 1 to {MAX_MONTHS}"),
        ));
    }
    if p.debts.is_empty() || p.debts.len() > MAX_DEBTS {
        return Err(EngineError::invalid(
            "debts",
            format!("is a list of 1 to {MAX_DEBTS}"),
        ));
    }
    let mut seen = HashSet::new();
    let mut debts = Vec::new();
    for (i, d) in p.debts.iter().enumerate() {
        if d.id.is_empty() || d.id.chars().count() > 64 || !seen.insert(d.id.clone()) {
            return Err(EngineError::invalid(
                &format!("debts[{i}].id"),
                "is a distinct string of 1 to 64 characters",
            ));
        }
        if let Some(due) = d.due_day
            && !(1..=31).contains(&due)
        {
            return Err(EngineError::invalid(
                &format!("debts[{i}].due_day"),
                "is a whole number from 1 to 31",
            ));
        }
        if !(0..=APR_MAX_BP).contains(&d.apr_bp) {
            return Err(EngineError::invalid(
                &format!("debts[{i}].apr_bp"),
                format!("is a whole number from 0 to {APR_MAX_BP}"),
            ));
        }
        debts.push(Debt {
            id: d.id.clone(),
            balance: money(&format!("debts[{i}].balance_cents"), d.balance_cents)?,
            apr: d.apr_bp,
            min: money(
                &format!("debts[{i}].min_payment_cents"),
                d.min_payment_cents,
            )?,
        });
    }
    let order = p.order.clone().unwrap_or_default();
    if p.strategy == "custom" {
        let uniq: HashSet<&String> = order.iter().collect();
        if order.iter().any(|o| !seen.contains(o)) || uniq.len() != order.len() {
            return Err(EngineError::invalid(
                "order",
                "is a list of distinct debt ids",
            ));
        }
    } else if !order.is_empty() {
        return Err(EngineError::invalid(
            "order",
            "is only for the custom strategy",
        ));
    }
    Ok(Plan {
        y,
        m: m as u32,
        debts,
        strategy: p.strategy.clone(),
        order,
        extra,
        roll: p.roll_freed_minimums,
        max: p.max_months,
    })
}

fn month_label(y: i32, m: u32, k: u32) -> String {
    let idx = y * 12 + (m as i32 - 1) + k as i32;
    format!("{:04}-{:02}", idx / 12, idx % 12 + 1)
}

fn rank(c: &Plan, d: &Debt, bal: &[i128], i: usize) -> (i128, String) {
    match c.strategy.as_str() {
        "snowball" => (bal[i], d.id.clone()),
        "avalanche" => (-(d.apr as i128), d.id.clone()),
        _ => (
            c.order
                .iter()
                .position(|o| *o == d.id)
                .unwrap_or(c.order.len()) as i128,
            d.id.clone(),
        ),
    }
}

#[derive(Debug, Serialize)]
pub struct BalanceOut {
    pub id: String,
    pub balance_cents: i64,
}

#[derive(Debug, Serialize)]
pub struct Row {
    pub month: String,
    pub interest_cents: i64,
    pub paid_cents: i64,
    pub balance_cents: i64,
    pub balances: Vec<BalanceOut>,
}

struct Sim {
    months: Option<u32>,
    done: bool,
    interest: i128,
    per: Vec<(Option<u32>, i128)>,
    schedule: Vec<Row>,
    ran: u32,
}

fn simulate(c: &Plan, extra: i64, roll: bool, rows: bool) -> Result<Sim> {
    let n = c.debts.len();
    let mut bal: Vec<i128> = c.debts.iter().map(|d| d.balance as i128).collect();
    let mut paid_month: Vec<Option<u32>> = vec![None; n];
    let mut interest = vec![0i128; n];
    let mut freed: i128 = 0;
    let mut schedule = Vec::new();
    let mut months = 0u32;
    for k in 1..=c.max {
        let open: Vec<usize> = (0..n).filter(|i| bal[*i] > 0).collect();
        if open.is_empty() {
            break;
        }
        months = k;
        let mut paid_now: i128 = 0;
        let mut interest_now: i128 = 0;
        for &i in &open {
            let x = half_up(bal[i] * c.debts[i].apr as i128, MONTH_DEN);
            bal[i] += x;
            interest[i] += x;
            interest_now += x;
            if bal[i] > MAX_BALANCE {
                return Err(grows());
            }
        }
        for &i in &open {
            let pay = (c.debts[i].min as i128).min(bal[i]);
            bal[i] -= pay;
            paid_now += pay;
        }
        let mut pool: i128 = extra as i128 + if roll { freed } else { 0 };
        let mut order: Vec<usize> = open.iter().copied().filter(|i| bal[*i] > 0).collect();
        order.sort_by_key(|i| rank(c, &c.debts[*i], &bal, *i));
        for i in order {
            if pool <= 0 {
                break;
            }
            let pay = pool.min(bal[i]);
            bal[i] -= pay;
            pool -= pay;
            paid_now += pay;
        }
        for &i in &open {
            if bal[i] == 0 {
                paid_month[i] = Some(k);
                if roll {
                    freed += c.debts[i].min as i128;
                }
            }
        }
        if rows && schedule.len() < SCHEDULE_ROWS {
            schedule.push(Row {
                month: month_label(c.y, c.m, k - 1),
                interest_cents: interest_now as i64,
                paid_cents: paid_now as i64,
                balance_cents: bal.iter().sum::<i128>() as i64,
                balances: c
                    .debts
                    .iter()
                    .enumerate()
                    .map(|(i, d)| BalanceOut {
                        id: d.id.clone(),
                        balance_cents: bal[i] as i64,
                    })
                    .collect(),
            });
        }
    }
    let done = bal.iter().all(|b| *b == 0);
    Ok(Sim {
        months: if done { Some(months) } else { None },
        done,
        interest: interest.iter().sum(),
        per: paid_month.into_iter().zip(interest).collect(),
        schedule,
        ran: months,
    })
}

#[derive(Debug, Serialize)]
pub struct DebtOut {
    pub id: String,
    pub payoff_month: Option<String>,
    pub payoff_months: Option<u32>,
    pub interest_cents: i64,
    pub status: &'static str,
}

#[derive(Debug, Serialize)]
pub struct Totals {
    pub months: Option<u32>,
    pub interest_cents: i64,
    pub all_paid: bool,
}

#[derive(Debug, Serialize)]
pub struct DebtResult {
    pub estimate: bool,
    pub start: String,
    pub strategy: String,
    pub extra_cents: i64,
    pub roll_freed_minimums: bool,
    pub max_months: u32,
    pub debts: Vec<DebtOut>,
    pub closure_order: Vec<String>,
    pub totals: Totals,
    pub baseline: Totals,
    pub months_saved: Option<i64>,
    pub interest_saved_cents: Option<i64>,
    pub schedule: Vec<Row>,
    pub schedule_truncated: bool,
}

pub fn debt_payoff(p: &DebtParams) -> Result<DebtResult> {
    let c = compile_debt(p)?;
    let run = simulate(&c, c.extra, c.roll, true)?;
    let base = simulate(&c, 0, false, false)?;
    let mut rows = Vec::new();
    for (i, d) in c.debts.iter().enumerate() {
        let (month, int) = run.per[i];
        let covers =
            half_up(d.balance as i128 * d.apr as i128, MONTH_DEN) < d.min as i128 || d.balance == 0;
        let status = if month.is_some() || d.balance == 0 {
            "paid"
        } else if covers {
            "beyond_max_months"
        } else {
            "never_amortises"
        };
        rows.push(DebtOut {
            id: d.id.clone(),
            payoff_month: month.map(|k| month_label(c.y, c.m, k - 1)),
            payoff_months: month,
            interest_cents: int as i64,
            status,
        });
    }
    let mut closed: Vec<&DebtOut> = rows.iter().filter(|r| r.payoff_months.is_some()).collect();
    closed.sort_by(|a, b| (a.payoff_months, &a.id).cmp(&(b.payoff_months, &b.id)));
    let closure_order = closed.iter().map(|r| r.id.clone()).collect();
    let both = base.done && run.done;
    let totals = Totals {
        months: run.months,
        interest_cents: run.interest as i64,
        all_paid: run.done,
    };
    let baseline = Totals {
        months: base.months,
        interest_cents: base.interest as i64,
        all_paid: base.done,
    };
    Ok(DebtResult {
        estimate: true,
        start: format!("{:04}-{:02}", c.y, c.m),
        strategy: c.strategy.clone(),
        extra_cents: c.extra,
        roll_freed_minimums: c.roll,
        max_months: c.max,
        debts: rows,
        closure_order,
        totals,
        baseline,
        months_saved: both
            .then(|| base.months.unwrap_or(0) as i64 - run.months.unwrap_or(0) as i64),
        interest_saved_cents: both.then(|| base.interest as i64 - run.interest as i64),
        schedule: run.schedule,
        schedule_truncated: run.ran > SCHEDULE_ROWS as u32,
    })
}
