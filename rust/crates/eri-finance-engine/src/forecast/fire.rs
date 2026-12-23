// SPDX-License-Identifier: MPL-2.0
//! Financial-independence (FIRE) scenario.
//!
//! 1. Deterministic years to independence, the same arithmetic as the finance
//!    agent's `fire` tool: the target is `annual_spend / withdrawal_rate` and
//!    the capital moves once a year as `v = v * (1 + real_return) + savings`.
//!    Everything is in today's money.
//! 2. Optionally a Monte Carlo of the RETIREMENT phase: the capital supports an
//!    inflation-indexed spend for `years`, and the share of paths that run dry
//!    measures the sequence-of-returns risk that a constant average return hides.
//! 3. Optionally a deterministic stress: a bad run of returns in the first years.

use serde::{Deserialize, Serialize};

use super::params::{
    AssetModel, Contributions, ForecastParams, Rebalance, ReturnModel, Withdrawals,
};
use super::projection::project;
use super::{DISCLAIMER, ForecastResult, run as run_forecast};
use crate::error::{EngineError, Result, in_range};
use crate::limits::ExecCtx;

fn d_rate() -> f64 {
    0.035
}
fn d_max() -> u32 {
    60
}
fn d_years() -> u32 {
    30
}
fn d_seed() -> u64 {
    42
}
fn d_paths() -> u32 {
    5000
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SequenceStress {
    /// Number of years of the bad run at the start of retirement.
    pub years: u32,
    /// Annual NOMINAL return during those years (for example -0.15).
    pub annual_return: f64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Retirement {
    pub assets: Vec<AssetModel>,
    #[serde(default)]
    pub correlation: Option<Vec<Vec<f64>>>,
    #[serde(default)]
    pub rebalance: Rebalance,
    #[serde(default)]
    pub returns: ReturnModel,
    #[serde(default)]
    pub inflation: f64,
    #[serde(default = "d_years")]
    pub years: u32,
    #[serde(default = "d_seed")]
    pub seed: u64,
    #[serde(default = "d_paths")]
    pub paths: u32,
    /// Capital at the start of retirement, today's money (default: the independence target).
    #[serde(default)]
    pub start_value: Option<f64>,
    #[serde(default)]
    pub stress: Option<SequenceStress>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FireParams {
    pub portfolio: f64,
    pub annual_savings: f64,
    /// Yearly spending, today's money.
    pub annual_spend: f64,
    /// Expected return net of inflation.
    pub real_return: f64,
    #[serde(default = "d_rate")]
    pub withdrawal_rate: f64,
    #[serde(default = "d_max")]
    pub max_years: u32,
    #[serde(default)]
    pub retirement: Option<Retirement>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Deterministic {
    pub target: f64,
    /// Whole years until the capital reaches the target (None: not within `max_years`).
    pub years: Option<u32>,
    /// The same, interpolated inside the last year.
    pub years_fractional: Option<f64>,
    pub final_value: f64,
    /// Capital at the start and at the end of every year.
    pub path: Vec<f64>,
}

#[derive(Debug, Clone, Serialize)]
pub struct StressResult {
    pub survives: bool,
    pub first_shortfall_month: Option<u32>,
    pub final_real_value: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct SequenceRisk {
    /// With the constant expected return the capital lasts the whole retirement.
    pub average_path_survives: bool,
    pub monte_carlo_failure_probability: f64,
    pub stress: Option<StressResult>,
}

#[derive(Debug, Clone, Serialize)]
pub struct RetirementResult {
    pub years: u32,
    pub start_value: f64,
    /// Share of paths in which the capital lasts the whole retirement.
    pub success_probability: f64,
    pub sequence_risk: SequenceRisk,
    pub monte_carlo: ForecastResult,
}

#[derive(Debug, Clone, Serialize)]
pub struct FireResult {
    pub estimate: bool,
    pub disclaimer: &'static str,
    pub deterministic: Deterministic,
    pub retirement: Option<RetirementResult>,
}

pub fn deterministic(p: &FireParams) -> Result<Deterministic> {
    in_range("portfolio", p.portfolio, 0.0, 1e15)?;
    in_range("annual_savings", p.annual_savings, 0.0, 1e13)?;
    in_range("annual_spend", p.annual_spend, 0.0, 1e13)?;
    in_range("real_return", p.real_return, -0.5, 1.0)?;
    in_range("withdrawal_rate", p.withdrawal_rate, 0.001, 0.5)?;
    if p.max_years == 0 || p.max_years > 100 {
        return Err(EngineError::invalid("max_years", "between 1 and 100"));
    }
    let target = p.annual_spend / p.withdrawal_rate;
    let mut v = p.portfolio;
    let mut years = 0u32;
    let mut path = vec![v];
    let mut frac = if v >= target { Some(0.0) } else { None };
    while v < target && years < p.max_years {
        let prev = v;
        v = v * (1.0 + p.real_return) + p.annual_savings;
        years += 1;
        path.push(v);
        if v >= target {
            let step = v - prev;
            frac = Some(
                f64::from(years - 1)
                    + if step > 0.0 {
                        (target - prev) / step
                    } else {
                        1.0
                    },
            );
        }
    }
    let reached = v >= target;
    Ok(Deterministic {
        target,
        years: reached.then_some(years),
        years_fractional: if reached { frac } else { None },
        final_value: v,
        path,
    })
}

pub fn run(p: &FireParams, ctx: &ExecCtx) -> Result<FireResult> {
    let det = deterministic(p)?;
    let retirement = match &p.retirement {
        None => None,
        Some(r) => {
            if r.years == 0 || r.years > 60 {
                return Err(EngineError::invalid("retirement.years", "between 1 and 60"));
            }
            let start = r.start_value.unwrap_or(det.target);
            let fp = ForecastParams {
                seed: r.seed,
                paths: r.paths,
                horizon_months: r.years * 12,
                initial: start,
                assets: r.assets.clone(),
                correlation: r.correlation.clone(),
                rebalance: r.rebalance,
                returns: r.returns.clone(),
                inflation: r.inflation,
                contributions: Contributions::default(),
                withdrawals: Some(Withdrawals {
                    monthly: p.annual_spend / 12.0,
                    start_month: 1,
                    end_month: None,
                    indexed: true,
                }),
                events: vec![],
                target: None,
            };
            let mc = run_forecast(&fp, ctx).map_err(|mut e| {
                e.path = Some(format!("retirement.{}", e.path.unwrap_or_default()));
                e
            })?;
            let fail = mc.ruin.as_ref().map_or(0.0, |x| x.probability);
            let c = fp.compile()?;
            let avg = project(&c);
            let stress = match &r.stress {
                None => None,
                Some(s) => {
                    in_range(
                        "retirement.stress.annual_return",
                        s.annual_return,
                        -0.99,
                        5.0,
                    )?;
                    if s.years == 0 || s.years > r.years {
                        return Err(EngineError::invalid(
                            "retirement.stress.years",
                            "inside the retirement",
                        ));
                    }
                    let bad = (1.0 + s.annual_return).powf(1.0 / 12.0) - 1.0;
                    let good = (1.0 + c.expected_net()).powf(1.0 / 12.0) - 1.0;
                    let mut v = c.initial;
                    let mut shortfall = None;
                    for (m0, flow) in c.start_flow.iter().enumerate() {
                        v += flow;
                        if v < 0.0 {
                            v = 0.0;
                            shortfall.get_or_insert(m0 as u32 + 1);
                        }
                        let rate = if m0 < (s.years * 12) as usize {
                            bad
                        } else {
                            good
                        };
                        v *= 1.0 + rate;
                    }
                    Some(StressResult {
                        survives: shortfall.is_none(),
                        first_shortfall_month: shortfall,
                        final_real_value: v / c.deflator[c.months],
                    })
                }
            };
            Some(RetirementResult {
                years: r.years,
                start_value: start,
                success_probability: 1.0 - fail,
                sequence_risk: SequenceRisk {
                    average_path_survives: avg.first_shortfall_month.is_none(),
                    monte_carlo_failure_probability: fail,
                    stress,
                },
                monte_carlo: mc,
            })
        }
    };
    Ok(FireResult {
        estimate: true,
        disclaimer: DISCLAIMER,
        deterministic: det,
        retirement,
    })
}
