// SPDX-License-Identifier: MPL-2.0
//! The deterministic simulation: model server, in-memory folder, scenario generator, invariants.
//! Everything is driven by one seed; a failure prints `SIM_SEED=<n>` and the command that replays it.

pub mod memfs;
pub mod model;
pub mod rng;
pub mod scenario;
pub mod schedule;
pub mod shrink;

pub use scenario::{
    ModelSim, Opts, Outcome, Report, Scenario, SimServer, drive, run_scenario, run_schedule,
};
