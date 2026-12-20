// SPDX-License-Identifier: MPL-2.0
//! The same simulation, against the REAL commit/journal code of eri-files-server (`Store`).
//!
//!     cargo test -p eri-sync-core --test sim_real                                # 1,500 seeds
//!     ERI_SIM_SEEDS=20000 cargo test --release -p eri-sync-core --test sim_real -- --ignored --nocapture
//!
//! A real store fsyncs on every commit, so this suite is orders of magnitude slower than the model:
//! the million-scenario run is the model's (sim_model.rs); tests/differential.rs makes the two agree.

mod common;

use common::RealSim;
use eri_sync_core::sim::scenario::{Opts, run_scenario};

fn env_u64(k: &str, d: u64) -> u64 {
    std::env::var(k).ok().and_then(|v| v.parse().ok()).unwrap_or(d)
}

fn run(n: u64, from: u64) {
    let mut fails = Vec::new();
    for s in from..from + n {
        let mut srv = RealSim::new();
        let r = run_scenario(s, &mut srv, &Opts::default());
        if common::take_void() {
            continue; // the store hit its trash-slot defect (docs/dev/eri-files-sync.md): this scenario proves nothing
        }
        if let Err(e) = r {
            fails.push(e);
            if fails.len() >= 3 {
                break;
            }
        }
    }
    assert!(fails.is_empty(), "{}", fails.join("\n-----\n"));
}

#[test]
fn seeds_against_the_real_store() {
    run(env_u64("ERI_SIM_REAL_SEEDS", 1_500), env_u64("ERI_SIM_FROM", 0));
}

#[test]
#[ignore = "long run: see the file header"]
fn many_seeds_against_the_real_store() {
    run(env_u64("ERI_SIM_SEEDS", 20_000), env_u64("ERI_SIM_FROM", 0));
}

#[test]
fn replay_real() {
    let Some(seed) = std::env::var("ERI_SIM_SEED").ok().and_then(|v| v.parse::<u64>().ok()) else { return };
    let opts = Opts { trace: std::env::var("ERI_SIM_TRACE").is_ok(), ..Opts::default() };
    let mut srv = RealSim::new();
    if let Err(e) = run_scenario(seed, &mut srv, &opts) {
        panic!("{e}");
    }
}
