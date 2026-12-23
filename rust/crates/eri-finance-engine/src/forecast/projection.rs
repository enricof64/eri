// SPDX-License-Identifier: MPL-2.0
//! Deterministic projection: the mix grows at its expected NET return, with no
//! randomness. Same cash-flow schedule as the Monte Carlo (contributions,
//! growth of the contribution, withdrawals, events, inflation).
//!
//! Monthly rate: `(1 + net)^(1/12) - 1`, the convention of the finance agent's
//! `pac` tool. Use `contributions.timing = "end"` to reproduce that tool
//! exactly (its contributions are paid at the end of the month).

use serde::Serialize;

use super::params::{Compiled, ForecastParams};
use super::{DISCLAIMER, cumulative};
use crate::error::Result;

#[derive(Debug, Clone, Serialize)]
pub struct YearRow {
    pub year: u32,
    pub paid_in: f64,
    pub nominal: f64,
    pub real: f64,
    pub gain: f64,
    /// Monthly contribution in force during the year.
    pub monthly_contribution: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct ProjectionResult {
    pub estimate: bool,
    pub disclaimer: &'static str,
    pub expected_net_return: f64,
    pub nominal: Vec<f64>,
    pub real: Vec<f64>,
    pub cumulative_paid_in: Vec<f64>,
    pub years: Vec<YearRow>,
    /// First month in which a scheduled outflow could not be paid in full.
    pub first_shortfall_month: Option<u32>,
}

pub fn project(c: &Compiled) -> ProjectionResult {
    let net = c.expected_net();
    let rm = (1.0 + net.max(-0.99)).powf(1.0 / 12.0) - 1.0;
    let mut v = c.initial;
    let mut nominal = vec![v];
    let mut shortfall = None;
    for m0 in 0..c.months {
        v += c.start_flow[m0];
        if v < 0.0 {
            v = 0.0;
            shortfall.get_or_insert(m0 as u32 + 1);
        }
        v = v * (1.0 + rm) + c.end_flow[m0];
        nominal.push(v);
    }
    let real: Vec<f64> = nominal
        .iter()
        .zip(&c.deflator)
        .map(|(v, d)| v / d)
        .collect();
    let (paid, _) = cumulative(c);
    let years = (12..=c.months)
        .step_by(12)
        .map(|m| YearRow {
            year: (m / 12) as u32,
            paid_in: paid[m],
            nominal: nominal[m],
            real: real[m],
            gain: nominal[m] - paid[m],
            monthly_contribution: c.contribution[m - 1],
        })
        .collect();
    ProjectionResult {
        estimate: true,
        disclaimer: DISCLAIMER,
        expected_net_return: net,
        nominal,
        real,
        cumulative_paid_in: paid,
        years,
        first_shortfall_month: shortfall,
    }
}

pub fn run(p: &ForecastParams) -> Result<ProjectionResult> {
    Ok(project(&p.compile()?))
}
