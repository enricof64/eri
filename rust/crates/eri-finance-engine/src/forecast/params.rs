// SPDX-License-Identifier: MPL-2.0
//! Request types of the forecast family and their validation. `Compiled` is the
//! checked, numeric form every engine (Monte Carlo, projection, FIRE) runs on.

use serde::{Deserialize, Serialize};

use crate::error::{EngineError, Result, finite, in_range};
use crate::limits::{
    MAX_ASSETS, MAX_CELLS, MAX_EVENTS, MAX_HISTORY_ROWS, MAX_MONTHS, MAX_PATHS, MIN_PATHS,
};

fn d_seed() -> u64 {
    42
}
fn d_paths() -> u32 {
    5000
}
fn d_true() -> bool {
    true
}
fn d_one() -> u32 {
    1
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct AssetModel {
    pub name: String,
    /// Expected ARITHMETIC annual nominal return (0.06 = 6%).
    pub expected_return: f64,
    /// Annual volatility (standard deviation of the annual return).
    pub volatility: f64,
    /// Annual cost (TER and the like) taken from the return.
    #[serde(default)]
    pub cost: f64,
    /// Target weight. All assets give one or none; one asset needs none.
    #[serde(default)]
    pub weight: Option<f64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Rebalance {
    None,
    Monthly,
    Quarterly,
    #[default]
    Annual,
}

impl Rebalance {
    pub fn period(self) -> Option<u32> {
        match self {
            Rebalance::None => None,
            Rebalance::Monthly => Some(1),
            Rebalance::Quarterly => Some(3),
            Rebalance::Annual => Some(12),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Timing {
    /// Contributions are made at the start of the month, then the month's return applies.
    #[default]
    Start,
    /// The month's return applies, then the contribution is made.
    End,
}

#[derive(Debug, Clone, Default, Deserialize, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum ReturnModel {
    /// Log-normal monthly returns with the assets' mean and volatility,
    /// correlated through the Cholesky factor of `correlation`.
    #[default]
    Normal,
    /// Resample whole months (all assets together, so correlation survives)
    /// from supplied history: rows are monthly SIMPLE returns, one column per asset.
    Bootstrap {
        history: Vec<Vec<f64>>,
        /// Consecutive months copied per draw (1 = independent months).
        #[serde(default = "d_one")]
        block_months: u32,
    },
}

#[derive(Debug, Clone, Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Contributions {
    /// Amount paid in every month, nominal.
    #[serde(default)]
    pub monthly: f64,
    /// The monthly amount grows by this fraction at the start of every year after the first.
    #[serde(default)]
    pub growth_per_year: f64,
    #[serde(default)]
    pub timing: Timing,
    /// Last month with a contribution (default: the whole horizon).
    #[serde(default)]
    pub last_month: Option<u32>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Withdrawals {
    /// Amount taken out every month, positive, in TODAY's money when `indexed`.
    pub monthly: f64,
    #[serde(default = "d_one")]
    pub start_month: u32,
    #[serde(default)]
    pub end_month: Option<u32>,
    /// Grow the withdrawal with inflation (default true).
    #[serde(default = "d_true")]
    pub indexed: bool,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct EventIn {
    /// 1-based month at whose start the event happens.
    pub month: u32,
    /// Positive: money in. Negative: money out.
    pub amount: f64,
    /// Amount in today's money (grown with inflation to its month). Default true.
    #[serde(default = "d_true")]
    pub real: bool,
    #[serde(default)]
    pub label: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct ForecastParams {
    #[serde(default = "d_seed")]
    pub seed: u64,
    #[serde(default = "d_paths")]
    pub paths: u32,
    pub horizon_months: u32,
    /// Starting capital.
    #[serde(default)]
    pub initial: f64,
    pub assets: Vec<AssetModel>,
    /// Correlation matrix in the order of `assets` (default: independent).
    #[serde(default)]
    pub correlation: Option<Vec<Vec<f64>>>,
    #[serde(default)]
    pub rebalance: Rebalance,
    #[serde(default)]
    pub returns: ReturnModel,
    /// Annual inflation, used to deflate outputs and to index withdrawals and real events.
    #[serde(default)]
    pub inflation: f64,
    #[serde(default)]
    pub contributions: Contributions,
    #[serde(default)]
    pub withdrawals: Option<Withdrawals>,
    #[serde(default)]
    pub events: Vec<EventIn>,
    /// A goal in TODAY's money (the terminal real value is compared with it).
    #[serde(default)]
    pub target: Option<f64>,
}

/// Validated, numeric form of `ForecastParams`.
#[derive(Debug, Clone)]
pub struct Compiled {
    pub seed: u64,
    pub paths: usize,
    pub months: usize,
    pub initial: f64,
    pub names: Vec<String>,
    pub weights: Vec<f64>,
    pub mu: Vec<f64>,
    pub sigma: Vec<f64>,
    pub cost: Vec<f64>,
    /// Lower-triangular factor, row-major n x n.
    pub chol: Vec<f64>,
    pub rebalance: Option<u32>,
    pub returns: ReturnModel,
    pub inflation: f64,
    pub timing: Timing,
    /// Net flow at the START of month m (index m-1): contribution (timing start) + events - withdrawal.
    pub start_flow: Vec<f64>,
    /// Contribution paid at the END of month m (timing end).
    pub end_flow: Vec<f64>,
    /// Plain contribution per month (any timing), for reporting.
    pub contribution: Vec<f64>,
    pub withdrawal: Vec<f64>,
    pub event_sum: Vec<f64>,
    /// (1 + inflation)^(m/12), index m = 0..=months.
    pub deflator: Vec<f64>,
    pub target: Option<f64>,
}

/// Cholesky of a correlation matrix, with the checks the contract promises.
pub fn cholesky(n: usize, m: &[Vec<f64>]) -> Result<Vec<f64>> {
    if m.len() != n || m.iter().any(|r| r.len() != n) {
        return Err(EngineError::invalid(
            "correlation",
            "must be a square matrix as large as `assets`",
        ));
    }
    for i in 0..n {
        for j in 0..n {
            in_range(&format!("correlation[{i}][{j}]"), m[i][j], -1.0, 1.0)?;
            if (m[i][j] - m[j][i]).abs() > 1e-9 {
                return Err(EngineError::invalid("correlation", "must be symmetric"));
            }
        }
        if (m[i][i] - 1.0).abs() > 1e-9 {
            return Err(EngineError::invalid(
                "correlation",
                "the diagonal must be 1",
            ));
        }
    }
    let mut l = vec![0.0; n * n];
    for i in 0..n {
        for j in 0..=i {
            let mut s = m[i][j];
            for k in 0..j {
                s -= l[i * n + k] * l[j * n + k];
            }
            if i == j {
                if s < -1e-9 {
                    return Err(EngineError::new(
                        "bad_correlation",
                        "the correlation matrix is not positive semi-definite",
                    )
                    .at("correlation"));
                }
                l[i * n + i] = s.max(0.0).sqrt();
            } else if l[j * n + j] > 1e-12 {
                l[i * n + j] = s / l[j * n + j];
            } else if s.abs() > 1e-9 {
                return Err(EngineError::new(
                    "bad_correlation",
                    "the correlation matrix is not positive semi-definite",
                )
                .at("correlation"));
            }
        }
    }
    Ok(l)
}

impl ForecastParams {
    pub fn compile(&self) -> Result<Compiled> {
        if !(MIN_PATHS..=MAX_PATHS).contains(&self.paths) {
            return Err(EngineError::too_large(
                "paths",
                format!("must be between {MIN_PATHS} and {MAX_PATHS}"),
            ));
        }
        if self.horizon_months == 0 || self.horizon_months > MAX_MONTHS {
            return Err(EngineError::invalid(
                "horizon_months",
                format!("must be between 1 and {MAX_MONTHS}"),
            ));
        }
        let months = self.horizon_months as usize;
        let paths = self.paths as usize;
        if (paths as u64) * (months as u64 + 1) > MAX_CELLS {
            return Err(EngineError::too_large(
                "paths",
                format!("paths x (months + 1) must not exceed {MAX_CELLS}"),
            ));
        }
        in_range("initial", self.initial, 0.0, 1e15)?;
        in_range("inflation", self.inflation, -0.5, 1.0)?;
        let n = self.assets.len();
        if n == 0 || n > MAX_ASSETS {
            return Err(EngineError::invalid(
                "assets",
                format!("between 1 and {MAX_ASSETS} assets"),
            ));
        }
        let mut names = Vec::with_capacity(n);
        let (mut mu, mut sigma, mut cost) = (vec![], vec![], vec![]);
        for (i, a) in self.assets.iter().enumerate() {
            let p = format!("assets[{i}]");
            if a.name.is_empty() || a.name.len() > 64 {
                return Err(EngineError::invalid(
                    &format!("{p}.name"),
                    "1-64 characters",
                ));
            }
            if names.contains(&a.name) {
                return Err(EngineError::invalid(
                    &format!("{p}.name"),
                    "duplicate asset name",
                ));
            }
            names.push(a.name.clone());
            mu.push(in_range(
                &format!("{p}.expected_return"),
                a.expected_return,
                -0.99,
                5.0,
            )?);
            sigma.push(in_range(
                &format!("{p}.volatility"),
                a.volatility,
                0.0,
                5.0,
            )?);
            cost.push(in_range(&format!("{p}.cost"), a.cost, 0.0, 1.0)?);
        }
        let weights = match (n, self.assets.iter().all(|a| a.weight.is_some())) {
            (_, true) => {
                let w: Vec<f64> = self
                    .assets
                    .iter()
                    .map(|a| a.weight.unwrap_or(0.0))
                    .collect();
                for (i, x) in w.iter().enumerate() {
                    in_range(&format!("assets[{i}].weight"), *x, 0.0, 1.0)?;
                }
                let s: f64 = w.iter().sum();
                if s <= 0.0 {
                    return Err(EngineError::invalid(
                        "assets",
                        "weights must sum to a positive number",
                    ));
                }
                w.iter().map(|x| x / s).collect()
            }
            (1, false) if self.assets[0].weight.is_none() => vec![1.0],
            _ => {
                return Err(EngineError::invalid(
                    "assets",
                    "give a `weight` to every asset (one asset needs none)",
                ));
            }
        };
        let chol = match &self.correlation {
            Some(m) => cholesky(n, m)?,
            None => {
                let mut l = vec![0.0; n * n];
                for i in 0..n {
                    l[i * n + i] = 1.0;
                }
                l
            }
        };
        if let ReturnModel::Bootstrap {
            history,
            block_months,
        } = &self.returns
        {
            if history.is_empty() || history.len() > MAX_HISTORY_ROWS {
                return Err(EngineError::too_large(
                    "returns.history",
                    format!("between 1 and {MAX_HISTORY_ROWS} rows"),
                ));
            }
            if *block_months == 0 || *block_months > 60 {
                return Err(EngineError::invalid(
                    "returns.block_months",
                    "between 1 and 60",
                ));
            }
            for (i, row) in history.iter().enumerate() {
                if row.len() != n {
                    return Err(EngineError::invalid(
                        &format!("returns.history[{i}]"),
                        "one monthly return per asset",
                    ));
                }
                for (j, x) in row.iter().enumerate() {
                    in_range(&format!("returns.history[{i}][{j}]"), *x, -0.99, 10.0)?;
                }
            }
        }
        // schedules
        let c = &self.contributions;
        in_range("contributions.monthly", c.monthly, 0.0, 1e12)?;
        in_range(
            "contributions.growth_per_year",
            c.growth_per_year,
            -0.9,
            10.0,
        )?;
        let last_c = c
            .last_month
            .unwrap_or(self.horizon_months)
            .min(self.horizon_months);
        let mut contribution = vec![0.0; months];
        for (m0, slot) in contribution.iter_mut().enumerate() {
            if (m0 as u32) < last_c {
                *slot = c.monthly * (1.0 + c.growth_per_year).powi((m0 / 12) as i32);
            }
        }
        let deflator: Vec<f64> = (0..=months)
            .map(|m| (1.0 + self.inflation).powf(m as f64 / 12.0))
            .collect();
        // exponent for money at the START of month m (m0 = m-1): (m0)/12
        let grow = |m0: usize| (1.0 + self.inflation).powf(m0 as f64 / 12.0);
        let mut withdrawal = vec![0.0; months];
        if let Some(w) = &self.withdrawals {
            in_range("withdrawals.monthly", w.monthly, 0.0, 1e12)?;
            if w.start_month == 0 || w.start_month > self.horizon_months {
                return Err(EngineError::invalid(
                    "withdrawals.start_month",
                    "inside the horizon",
                ));
            }
            let end = w
                .end_month
                .unwrap_or(self.horizon_months)
                .min(self.horizon_months);
            if end < w.start_month {
                return Err(EngineError::invalid(
                    "withdrawals.end_month",
                    "before start_month",
                ));
            }
            for (m0, slot) in withdrawal.iter_mut().enumerate() {
                let m = m0 as u32 + 1;
                if m >= w.start_month && m <= end {
                    *slot = w.monthly * if w.indexed { grow(m0) } else { 1.0 };
                }
            }
        }
        if self.events.len() > MAX_EVENTS {
            return Err(EngineError::too_large("events", "too many events"));
        }
        let mut event_sum = vec![0.0; months];
        for (i, e) in self.events.iter().enumerate() {
            let p = format!("events[{i}]");
            if e.month == 0 || e.month > self.horizon_months {
                return Err(EngineError::invalid(
                    &format!("{p}.month"),
                    "inside the horizon",
                ));
            }
            in_range(&format!("{p}.amount"), e.amount, -1e13, 1e13)?;
            let m0 = e.month as usize - 1;
            event_sum[m0] += e.amount * if e.real { grow(m0) } else { 1.0 };
        }
        let mut start_flow = vec![0.0; months];
        let mut end_flow = vec![0.0; months];
        for m0 in 0..months {
            let mut f = event_sum[m0] - withdrawal[m0];
            match c.timing {
                Timing::Start => f += contribution[m0],
                Timing::End => end_flow[m0] = contribution[m0],
            }
            start_flow[m0] = f;
        }
        if let Some(t) = self.target {
            finite("target", t)?;
            if t <= 0.0 {
                return Err(EngineError::invalid("target", "must be positive"));
            }
        }
        Ok(Compiled {
            seed: self.seed,
            paths,
            months,
            initial: self.initial,
            names,
            weights,
            mu,
            sigma,
            cost,
            chol,
            rebalance: self.rebalance.period(),
            returns: self.returns.clone(),
            inflation: self.inflation,
            timing: c.timing,
            start_flow,
            end_flow,
            contribution,
            withdrawal,
            event_sum,
            deflator,
            target: self.target,
        })
    }
}

impl Compiled {
    pub fn n_assets(&self) -> usize {
        self.names.len()
    }
    /// Expected annual NET return of the mix (arithmetic, weights as targets).
    pub fn expected_net(&self) -> f64 {
        self.weights
            .iter()
            .zip(self.mu.iter().zip(&self.cost))
            .map(|(w, (m, c))| w * (m - c).max(-0.99))
            .sum()
    }
}
