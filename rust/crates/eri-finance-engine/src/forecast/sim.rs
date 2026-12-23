// SPDX-License-Identifier: MPL-2.0
//! The Monte Carlo core. Paths are filled into a flat matrix, one row each, so
//! the answer is the same for any thread count.
//!
//! Randomness: every `(path, asset name)` pair owns a stream derived from
//! `(seed, path, hash of the name)`, plus one stream per path for bootstrap row
//! choices. A scenario therefore draws the same shocks for an asset of a given
//! name whatever else it contains, and two scenarios share their random numbers
//! (what-if) without any coordination. Every month draws exactly one normal per
//! asset and one uniform, whatever the return model is.

use super::params::{Compiled, ReturnModel};
use crate::error::{EngineError, Result};
use crate::limits::{ExecCtx, MAX_ASSETS};
use crate::rng::{BOOTSTRAP_STREAM, Xoshiro256pp, stream_id};
use crate::stats::{mean, quantile_sorted, sort_f64};

/// All simulated nominal balances: `paths` rows of `months + 1` values (month 0 = start).
pub struct SimOut {
    pub width: usize,
    pub data: Vec<f64>,
    /// First month in which a scheduled outflow could not be paid in full (0 = never).
    pub ruin_month: Vec<u32>,
}

struct Monthly {
    m_log: [f64; MAX_ASSETS],
    s: [f64; MAX_ASSETS],
}

fn monthly_params(c: &Compiled) -> Monthly {
    let mut m = Monthly {
        m_log: [0.0; MAX_ASSETS],
        s: [0.0; MAX_ASSETS],
    };
    for i in 0..c.n_assets() {
        let net = (c.mu[i] - c.cost[i]).max(-0.99);
        let m_log = (1.0 + net).ln() - 0.5 * c.sigma[i] * c.sigma[i];
        m.m_log[i] = m_log / 12.0;
        m.s[i] = c.sigma[i] / 12.0_f64.sqrt();
    }
    m
}

fn run_path(c: &Compiled, mp: &Monthly, ids: &[u64], path: usize, row: &mut [f64]) -> u32 {
    let n = c.n_assets();
    let mut rngs: [Xoshiro256pp; MAX_ASSETS] = std::array::from_fn(|i| {
        Xoshiro256pp::for_stream(c.seed, path as u64, ids.get(i).copied().unwrap_or(0))
    });
    let mut boot = Xoshiro256pp::for_stream(c.seed, path as u64, BOOTSTRAP_STREAM);
    let mut bal = [0.0_f64; MAX_ASSETS];
    for i in 0..n {
        bal[i] = c.initial * c.weights[i];
    }
    row[0] = c.initial;
    let mut eps = [0.0_f64; MAX_ASSETS];
    let mut ruin = 0u32;
    let (rows, block) = match &c.returns {
        ReturnModel::Bootstrap {
            history,
            block_months,
        } => (history.len(), *block_months as usize),
        ReturnModel::Normal => (0, 1),
    };
    let mut cur_row = 0usize;
    for m0 in 0..c.months {
        // draws first: the count never depends on the model
        for (e, r) in eps.iter_mut().zip(rngs.iter_mut()).take(n) {
            *e = r.normal();
        }
        let u = boot.open01();
        // start-of-month flow
        let f = c.start_flow[m0];
        if f >= 0.0 {
            for i in 0..n {
                bal[i] += f * c.weights[i];
            }
        } else {
            let need = -f;
            let total: f64 = bal[..n].iter().sum();
            if total >= need {
                let k = 1.0 - need / total;
                for b in bal.iter_mut().take(n) {
                    *b *= k;
                }
            } else {
                for b in bal.iter_mut().take(n) {
                    *b = 0.0;
                }
                if ruin == 0 {
                    ruin = m0 as u32 + 1;
                }
            }
        }
        // growth
        match &c.returns {
            ReturnModel::Normal => {
                for i in 0..n {
                    let mut z = 0.0;
                    for j in 0..=i {
                        z += c.chol[i * n + j] * eps[j];
                    }
                    bal[i] *= (mp.m_log[i] + mp.s[i] * z).exp();
                }
            }
            ReturnModel::Bootstrap { history, .. } => {
                if m0 % block == 0 {
                    cur_row = ((u * rows as f64) as usize).min(rows - 1);
                } else {
                    cur_row = (cur_row + 1) % rows;
                }
                for i in 0..n {
                    let g = (1.0 + history[cur_row][i] - c.cost[i] / 12.0).max(0.0);
                    bal[i] *= g;
                }
            }
        }
        let e = c.end_flow[m0];
        if e != 0.0 {
            for i in 0..n {
                bal[i] += e * c.weights[i];
            }
        }
        let mut total: f64 = bal[..n].iter().sum();
        if let Some(per) = c.rebalance
            && n > 1
            && (m0 as u32 + 1).is_multiple_of(per)
        {
            for i in 0..n {
                bal[i] = total * c.weights[i];
            }
            total = bal[..n].iter().sum();
        }
        row[m0 + 1] = total;
    }
    ruin
}

/// Simulates one scenario.
pub fn simulate(c: &Compiled, ctx: &ExecCtx) -> Result<SimOut> {
    let ids: Vec<u64> = c.names.iter().map(|n| stream_id(n)).collect();
    let mp = monthly_params(c);
    let width = c.months + 1;
    let mut data = vec![0.0_f64; c.paths * width];
    let mut ruin = vec![0u32; c.paths];
    let body = |(path, (row, r)): (usize, (&mut [f64], &mut u32))| {
        if path % 64 == 0 && ctx.expired() {
            return;
        }
        *r = run_path(c, &mp, &ids, path, row);
    };
    #[cfg(feature = "parallel")]
    {
        use rayon::prelude::*;
        data.par_chunks_mut(width)
            .zip(ruin.par_iter_mut())
            .enumerate()
            .for_each(body);
    }
    #[cfg(not(feature = "parallel"))]
    {
        data.chunks_mut(width)
            .zip(ruin.iter_mut())
            .enumerate()
            .for_each(body);
    }
    ctx.check()?;
    if data.iter().any(|v| !v.is_finite()) {
        return Err(EngineError::new(
            "numeric_overflow",
            "a simulated value overflowed; check the return and volatility inputs",
        ));
    }
    Ok(SimOut {
        width,
        data,
        ruin_month: ruin,
    })
}

/// Percentiles reported for every month.
pub const BAND_PCTS: [f64; 5] = [0.05, 0.25, 0.50, 0.75, 0.95];
const ALL_PCTS: [f64; 7] = [0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95];

#[derive(Debug, Clone, serde::Serialize)]
pub struct Bands {
    pub p5: Vec<f64>,
    pub p25: Vec<f64>,
    pub p50: Vec<f64>,
    pub p75: Vec<f64>,
    pub p95: Vec<f64>,
}

#[derive(Debug, Clone, serde::Serialize)]
pub struct Terminal {
    pub p5: f64,
    pub p10: f64,
    pub p25: f64,
    pub p50: f64,
    pub p75: f64,
    pub p90: f64,
    pub p95: f64,
    pub mean: f64,
}

pub struct Summarised {
    pub nominal: Bands,
    pub real: Bands,
    pub terminal_nominal: Terminal,
    pub terminal_real: Terminal,
    /// (year, p10, p50, p90) of the REAL value at each year end.
    pub yearly_real: Vec<(u32, f64, f64, f64)>,
}

fn column(sim: &SimOut, m: usize) -> Vec<f64> {
    let paths = sim.data.len() / sim.width;
    let mut col: Vec<f64> = (0..paths).map(|p| sim.data[p * sim.width + m]).collect();
    sort_f64(&mut col);
    col
}

pub fn summarise(c: &Compiled, sim: &SimOut) -> Summarised {
    let cols = c.months + 1;
    let one = |m: usize| -> ([f64; 7], f64) {
        let col = column(sim, m);
        let mut q = [0.0; 7];
        for (k, p) in ALL_PCTS.iter().enumerate() {
            q[k] = quantile_sorted(&col, *p);
        }
        (q, mean(&col))
    };
    #[cfg(feature = "parallel")]
    let per_month: Vec<([f64; 7], f64)> = {
        use rayon::prelude::*;
        (0..cols).into_par_iter().map(one).collect()
    };
    #[cfg(not(feature = "parallel"))]
    let per_month: Vec<([f64; 7], f64)> = (0..cols).map(one).collect();
    // indices into ALL_PCTS of the five band percentiles
    let pick = |k: usize, real: bool| -> Vec<f64> {
        per_month
            .iter()
            .enumerate()
            .map(|(m, (q, _))| if real { q[k] / c.deflator[m] } else { q[k] })
            .collect()
    };
    let bands = |real: bool| Bands {
        p5: pick(0, real),
        p25: pick(2, real),
        p50: pick(3, real),
        p75: pick(4, real),
        p95: pick(6, real),
    };
    let last = c.months;
    let term = |real: bool| {
        let (q, mean) = &per_month[last];
        let d = if real { c.deflator[last] } else { 1.0 };
        Terminal {
            p5: q[0] / d,
            p10: q[1] / d,
            p25: q[2] / d,
            p50: q[3] / d,
            p75: q[4] / d,
            p90: q[5] / d,
            p95: q[6] / d,
            mean: mean / d,
        }
    };
    let yearly_real = (12..=c.months)
        .step_by(12)
        .map(|m| {
            let q = &per_month[m].0;
            let d = c.deflator[m];
            ((m / 12) as u32, q[1] / d, q[3] / d, q[5] / d)
        })
        .collect();
    Summarised {
        nominal: bands(false),
        real: bands(true),
        terminal_nominal: term(false),
        terminal_real: term(true),
        yearly_real,
    }
}

/// Terminal REAL value of every path.
pub fn terminal_real(c: &Compiled, sim: &SimOut) -> Vec<f64> {
    let paths = sim.data.len() / sim.width;
    (0..paths)
        .map(|p| sim.data[p * sim.width + c.months] / c.deflator[c.months])
        .collect()
}

/// Fraction of paths whose real value is at or above `target` in the last month,
/// and at any month.
pub fn target_probabilities(c: &Compiled, sim: &SimOut, target: f64) -> (f64, f64) {
    let paths = sim.data.len() / sim.width;
    let mut at_end = 0usize;
    let mut ever = 0usize;
    for p in 0..paths {
        let row = &sim.data[p * sim.width..(p + 1) * sim.width];
        if row[c.months] / c.deflator[c.months] >= target {
            at_end += 1;
        }
        if row.iter().zip(&c.deflator).any(|(v, d)| v / d >= target) {
            ever += 1;
        }
    }
    (at_end as f64 / paths as f64, ever as f64 / paths as f64)
}
