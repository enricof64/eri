// SPDX-License-Identifier: MPL-2.0
//! What-if: two scenarios on the SAME random numbers (common random numbers).
//!
//! Both scenarios draw, month by month, the same shocks for the same asset
//! names (every `(path, name)` has its own stream) and the same bootstrap rows,
//! so the difference between them measures the change of assumptions and not
//! simulation noise. A scenario inside a what-if gives the numbers it gives alone. The paired difference of
//! the terminal real values is reported with its standard error.

use serde::{Deserialize, Serialize};

use super::params::ForecastParams;
use super::sim::{Terminal, simulate, terminal_real};
use super::{DISCLAIMER, ForecastResult, result_of};
use crate::error::{EngineError, Result};
use crate::limits::ExecCtx;
use crate::stats::{mean, quantile_sorted, sort_f64, std_dev};

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WhatIfParams {
    pub base: ForecastParams,
    pub variant: ForecastParams,
}

#[derive(Debug, Clone, Serialize)]
pub struct Paired {
    /// Terminal real value of the variant minus the base, path by path.
    pub mean_difference: f64,
    pub standard_error: f64,
    pub p5: f64,
    pub p50: f64,
    pub p95: f64,
    pub probability_variant_better: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Delta {
    /// Variant minus base, percentiles of the terminal real value.
    pub terminal_real: Terminal,
    /// Variant minus base, median real value of every month.
    pub p50_real_by_month: Vec<f64>,
    pub target_probability_at_end: Option<f64>,
    pub ruin_probability: Option<f64>,
    pub paired: Paired,
}

#[derive(Debug, Clone, Serialize)]
pub struct WhatIfResult {
    pub estimate: bool,
    pub disclaimer: &'static str,
    pub common_random_numbers: bool,
    pub base: ForecastResult,
    pub variant: ForecastResult,
    pub delta: Delta,
}

pub fn run(p: &WhatIfParams, ctx: &ExecCtx) -> Result<WhatIfResult> {
    let (b, v) = (&p.base, &p.variant);
    if b.seed != v.seed || b.paths != v.paths || b.horizon_months != v.horizon_months {
        return Err(EngineError::new(
            "whatif_mismatch",
            "base and variant must share `seed`, `paths` and `horizon_months`",
        )
        .at("variant"));
    }
    let cb = b.compile().map_err(|e| prefix("base", e))?;
    let cv = v.compile().map_err(|e| prefix("variant", e))?;
    let sb = simulate(&cb, ctx)?;
    let rb = result_of(&cb, &sb);
    let tb = terminal_real(&cb, &sb);
    drop(sb);
    let sv = simulate(&cv, ctx)?;
    let rv = result_of(&cv, &sv);
    let tv = terminal_real(&cv, &sv);
    drop(sv);

    let mut diff: Vec<f64> = tv.iter().zip(&tb).map(|(a, b)| a - b).collect();
    let n = diff.len() as f64;
    let better = diff.iter().filter(|d| **d > 0.0).count() as f64 / n;
    let paired_mean = mean(&diff);
    let se = std_dev(&diff) / n.sqrt();
    sort_f64(&mut diff);
    let paired = Paired {
        mean_difference: paired_mean,
        standard_error: se,
        p5: quantile_sorted(&diff, 0.05),
        p50: quantile_sorted(&diff, 0.50),
        p95: quantile_sorted(&diff, 0.95),
        probability_variant_better: better,
    };
    let (a, c) = (&rv.terminal_real, &rb.terminal_real);
    let terminal_real = Terminal {
        p5: a.p5 - c.p5,
        p10: a.p10 - c.p10,
        p25: a.p25 - c.p25,
        p50: a.p50 - c.p50,
        p75: a.p75 - c.p75,
        p90: a.p90 - c.p90,
        p95: a.p95 - c.p95,
        mean: a.mean - c.mean,
    };
    let delta = Delta {
        terminal_real,
        p50_real_by_month: rv
            .real
            .p50
            .iter()
            .zip(&rb.real.p50)
            .map(|(a, b)| a - b)
            .collect(),
        target_probability_at_end: match (&rv.target, &rb.target) {
            (Some(x), Some(y)) => Some(x.probability_at_end - y.probability_at_end),
            _ => None,
        },
        ruin_probability: match (&rv.ruin, &rb.ruin) {
            (Some(x), Some(y)) => Some(x.probability - y.probability),
            (Some(x), None) => Some(x.probability),
            (None, Some(y)) => Some(-y.probability),
            _ => None,
        },
        paired,
    };
    Ok(WhatIfResult {
        estimate: true,
        disclaimer: DISCLAIMER,
        common_random_numbers: true,
        base: rb,
        variant: rv,
        delta,
    })
}

fn prefix(which: &str, mut e: EngineError) -> EngineError {
    e.path = Some(match e.path {
        Some(p) => format!("{which}.{p}"),
        None => which.to_string(),
    });
    e
}
