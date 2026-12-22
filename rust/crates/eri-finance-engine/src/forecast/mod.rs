// SPDX-License-Identifier: MPL-2.0
//! Forecasting: Monte Carlo bands, a deterministic projection, the
//! financial-independence scenario and the what-if comparison.
//!
//! EVERYTHING here is an estimate built on the assumptions the caller supplies.
//! It is not a prediction and not advice, and results say so (`estimate: true`).

pub mod fire;
pub mod params;
pub mod projection;
pub mod sim;
pub mod whatif;

use serde::Serialize;

use crate::error::Result;
use crate::limits::ExecCtx;
pub use params::{Compiled, ForecastParams};
use sim::{Bands, Terminal, simulate};

pub const DISCLAIMER: &str = "Estimate from the stated assumptions, not a prediction and not financial advice. Real markets can do worse than any simulated path. Taxes are not included.";

#[derive(Debug, Clone, Serialize)]
pub struct TargetResult {
    pub target: f64,
    /// Share of paths at or above the target (today's money) at the end of the horizon.
    pub probability_at_end: f64,
    /// Share of paths that touch the target in any month.
    pub probability_ever: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Ruin {
    /// Share of paths in which a scheduled outflow could not be paid in full.
    pub probability: f64,
    /// Cumulative share at the end of each year of the horizon.
    pub cumulative_by_year: Vec<f64>,
    pub median_month_of_ruin: Option<u32>,
}

#[derive(Debug, Clone, Serialize)]
pub struct YearReal {
    pub year: u32,
    pub p10: f64,
    pub p50: f64,
    pub p90: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Assumptions {
    pub model: &'static str,
    pub names: Vec<String>,
    pub weights: Vec<f64>,
    pub expected_net_return: f64,
    pub inflation: f64,
    pub rebalance: Option<u32>,
    pub seed: u64,
    pub paths: usize,
    pub horizon_months: usize,
}

#[derive(Debug, Clone, Serialize)]
pub struct ForecastResult {
    pub estimate: bool,
    pub disclaimer: &'static str,
    pub assumptions: Assumptions,
    /// Percentiles of every month, month 0 (the start) to `horizon_months`.
    pub percentiles: [u32; 5],
    pub nominal: Bands,
    pub real: Bands,
    pub terminal_nominal: Terminal,
    pub terminal_real: Terminal,
    pub yearly_real: Vec<YearReal>,
    /// Initial capital plus contributions and one-off events paid in so far, nominal.
    pub cumulative_paid_in: Vec<f64>,
    pub cumulative_withdrawals: Vec<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub target: Option<TargetResult>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub ruin: Option<Ruin>,
}

pub fn cumulative(c: &Compiled) -> (Vec<f64>, Vec<f64>) {
    let mut paid = Vec::with_capacity(c.months + 1);
    let mut wd = Vec::with_capacity(c.months + 1);
    let (mut p, mut w) = (c.initial, 0.0);
    paid.push(p);
    wd.push(w);
    for m0 in 0..c.months {
        p += c.contribution[m0] + c.event_sum[m0].max(0.0);
        w += c.withdrawal[m0] + (-c.event_sum[m0]).max(0.0);
        paid.push(p);
        wd.push(w);
    }
    (paid, wd)
}

pub fn assumptions(c: &Compiled) -> Assumptions {
    Assumptions {
        model: match c.returns {
            params::ReturnModel::Normal => "normal_log_returns",
            params::ReturnModel::Bootstrap { .. } => "bootstrap",
        },
        names: c.names.clone(),
        weights: c.weights.clone(),
        expected_net_return: c.expected_net(),
        inflation: c.inflation,
        rebalance: c.rebalance,
        seed: c.seed,
        paths: c.paths,
        horizon_months: c.months,
    }
}

pub fn ruin_stats(c: &Compiled, ruin_month: &[u32]) -> Option<Ruin> {
    let has_outflow = c.start_flow.iter().any(|f| *f < 0.0);
    if !has_outflow {
        return None;
    }
    let n = ruin_month.len() as f64;
    let years = c.months.div_ceil(12);
    let mut by_year = vec![0usize; years];
    let mut months: Vec<u32> = Vec::new();
    for &m in ruin_month {
        if m > 0 {
            by_year[(m as usize - 1) / 12] += 1;
            months.push(m);
        }
    }
    let mut acc = 0usize;
    let cumulative_by_year: Vec<f64> = by_year
        .iter()
        .map(|c| {
            acc += c;
            acc as f64 / n
        })
        .collect();
    months.sort_unstable();
    let median = (!months.is_empty()).then(|| months[months.len() / 2]);
    Some(Ruin {
        probability: months.len() as f64 / n,
        cumulative_by_year,
        median_month_of_ruin: median,
    })
}

/// Seeded Monte Carlo of one scenario.
pub fn run(p: &ForecastParams, ctx: &ExecCtx) -> Result<ForecastResult> {
    let c = p.compile()?;
    let out = simulate(&c, ctx)?;
    Ok(result_of(&c, &out))
}

pub fn result_of(c: &Compiled, out: &sim::SimOut) -> ForecastResult {
    let s = sim::summarise(c, out);
    let (paid, wd) = cumulative(c);
    let target = c.target.map(|t| {
        let (end, ever) = sim::target_probabilities(c, out, t);
        TargetResult {
            target: t,
            probability_at_end: end,
            probability_ever: ever,
        }
    });
    ForecastResult {
        estimate: true,
        disclaimer: DISCLAIMER,
        assumptions: assumptions(c),
        percentiles: [5, 25, 50, 75, 95],
        nominal: s.nominal,
        real: s.real,
        terminal_nominal: s.terminal_nominal,
        terminal_real: s.terminal_real,
        yearly_real: s
            .yearly_real
            .into_iter()
            .map(|(year, p10, p50, p90)| YearReal {
                year,
                p10,
                p50,
                p90,
            })
            .collect(),
        cumulative_paid_in: paid,
        cumulative_withdrawals: wd,
        target,
        ruin: ruin_stats(c, &out.ruin_month),
    }
}
