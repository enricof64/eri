// SPDX-License-Identifier: MPL-2.0
//! Hard caps. They are constants on purpose: a request cannot ask for more,
//! and a caller that needs a smaller bound passes an `ExecCtx` deadline.

use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use crate::error::{EngineError, Result};

pub const MIN_PATHS: u32 = 100;
pub const MAX_PATHS: u32 = 100_000;
/// 60 years, the same ceiling as the finance agent's `monte_carlo` tool.
pub const MAX_MONTHS: u32 = 720;
/// paths x (months + 1) of one scenario: 24 M cells = 192 MiB of f64. A what-if
/// simulates its two scenarios one after the other, so this is also the peak.
pub const MAX_CELLS: u64 = 24_000_000;
pub const MAX_ASSETS: usize = 16;
pub const MAX_EVENTS: usize = 1_000;
/// Rows of the bootstrap history (monthly returns): 100 years.
pub const MAX_HISTORY_ROWS: usize = 1_200;
pub const MAX_SERIES_POINTS: usize = 600_000;
pub const MAX_PERF_ASSETS: usize = 500;
pub const MAX_PERF_EVENTS: usize = 200_000;
/// Calendar days a performance run walks (120 years).
pub const MAX_PERF_DAYS: i32 = 44_000;

/// Run-time context of one request: an optional deadline checked inside the
/// simulation loops (a timeout around a rayon job would not stop it).
#[derive(Debug)]
pub struct ExecCtx {
    pub deadline: Option<Instant>,
    cancelled: AtomicBool,
}

impl ExecCtx {
    pub fn new(deadline: Option<Instant>) -> Self {
        Self {
            deadline,
            cancelled: AtomicBool::new(false),
        }
    }
    pub fn unlimited() -> Self {
        Self::new(None)
    }
    /// True once the deadline passed (sticky, so every worker agrees).
    pub fn expired(&self) -> bool {
        if self.cancelled.load(Ordering::Relaxed) {
            return true;
        }
        if let Some(d) = self.deadline
            && Instant::now() >= d
        {
            self.cancelled.store(true, Ordering::Relaxed);
            return true;
        }
        false
    }
    pub fn check(&self) -> Result<()> {
        if self.expired() {
            Err(EngineError::new(
                "timeout",
                "the computation exceeded its time budget and was stopped",
            ))
        } else {
            Ok(())
        }
    }
}
