// SPDX-License-Identifier: MPL-2.0
//! ERI Finance numeric engine.
//!
//! Pure and deterministic: no I/O, no clock in the maths, no network, no
//! global state. The caller supplies prices, FX series, history and
//! assumptions; the engine answers with numbers.
//!
//! - [`perf`]: time-weighted and money-weighted returns, drawdown, volatility,
//!   attribution by asset class and currency, fees and income.
//! - [`forecast`]: seeded Monte Carlo, deterministic projection, FIRE, what-if.
//! - [`api`]: the versioned JSON envelope used by the wrapper binary.
//! - [`cashflow`]: the short-term cash forecast with bands per pool (`cf_forecast`, cash-flow layer).
//! - [`appendix`]: the goal ETA and debt payoff what-ifs (`cf_goal_eta`, `cf_debt_payoff`, cash-flow appendix).
//! - [`tax`]: ERI Fiscale parameter packs, loaded and validated as data (no calculation yet).
//!
//! Contract and invariants: `docs/dev/eri-finance-engine.md`.
//!
//! Features: `parallel` (default) runs the simulation on a rayon pool. The
//! results are bit-identical without it.

pub mod api;
pub mod appendix;
pub mod cashflow;
pub mod date;
pub mod error;
pub mod forecast;
pub mod limits;
pub mod perf;
pub mod rng;
pub mod stats;
pub mod tax;

pub use error::{EngineError, Result};
pub use limits::ExecCtx;
