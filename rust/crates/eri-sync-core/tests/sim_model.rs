// SPDX-License-Identifier: MPL-2.0
//! The simulation against the in-memory model server.
//!
//!     cargo test -p eri-sync-core --test sim_model                          # 20,000 seeds (normal CI)
//!     ERI_SIM_SEEDS=1000000 cargo test --release -p eri-sync-core --test sim_model million -- --ignored --nocapture
//!     ERI_SIM_SEED=123 ERI_SIM_TRACE=1 cargo test -p eri-sync-core --test sim_model replay -- --nocapture
//!
//! Every failure prints `SIM_SEED=<n>` and the replay command. `ERI_SIM_FROM` moves the first seed.

use eri_sync_core::sim::scenario::{Opts, ModelSim, Report, run_scenario};
use std::sync::atomic::{AtomicU64, Ordering};

fn env_u64(k: &str, d: u64) -> u64 {
    std::env::var(k).ok().and_then(|v| v.parse().ok()).unwrap_or(d)
}

fn one(seed: u64, opts: &Opts) -> Result<Report, String> {
    let mut srv = ModelSim::new();
    let mut o = opts.clone();
    o.trace |= std::env::var("ERI_SIM_LIST").is_ok();
    run_scenario(seed, &mut srv, &o)
}

fn run_many(n: u64, from: u64, opts: &Opts) {
    let threads = std::thread::available_parallelism().map_or(4, |n| n.get()).min(8) as u64;
    let next = AtomicU64::new(0);
    let nfail = AtomicU64::new(0);
    let fails = std::sync::Mutex::new(Vec::<String>::new());
    let tot = std::sync::Mutex::new(Report::default());
    std::thread::scope(|s| {
        for _ in 0..threads {
            s.spawn(|| {
                let mut local = Report::default();
                loop {
                    let i = next.fetch_add(1, Ordering::Relaxed);
                    if i >= n {
                        break;
                    }
                    match one(from + i, opts) {
                        Ok(r) => {
                            local.rounds += r.rounds;
                            local.ops += r.ops;
                            local.crashes += r.crashes;
                            local.resyncs += r.resyncs;
                            local.quarantined += r.quarantined;
                        }
                        Err(e) => {
                            nfail.fetch_add(1, Ordering::Relaxed);
                            if std::env::var("ERI_SIM_LIST").is_ok() {
                                let last = e.lines().rev().find(|l| l.contains("quiet=false")).map(|l| l.split(" plan=").nth(1).unwrap_or("").chars().take(150).collect::<String>()).unwrap_or_default();
                                eprintln!("FAIL {} {} || LAST {last}", e.lines().next().unwrap_or(""), e.lines().skip(1).take(1).collect::<Vec<_>>().join(" | "));
                            }
                            let mut f = fails.lock().unwrap();
                            if f.len() < 3 {
                                f.push(e);
                            }
                            if std::env::var("ERI_SIM_KEEP_GOING").is_err() {
                                next.store(n, Ordering::Relaxed);
                            }
                        }
                    }
                }
                let mut t = tot.lock().unwrap();
                t.rounds += local.rounds;
                t.ops += local.ops;
                t.crashes += local.crashes;
                t.resyncs += local.resyncs;
                t.quarantined += local.quarantined;
            });
        }
    });
    let t = tot.lock().unwrap();
    eprintln!("{n} scenarios from seed {from}: {} rounds, {} operations, {} crashes, {} resyncs, {} quarantined", t.rounds, t.ops, t.crashes, t.resyncs, t.quarantined);
    let f = fails.lock().unwrap();
    assert!(f.is_empty(), "{} failing seeds of {n}; first ones:\n{}", nfail.load(Ordering::Relaxed), f.join("\n-----\n"));
}

#[test]
fn seeds() {
    run_many(env_u64("ERI_SIM_SEEDS", 20_000), env_u64("ERI_SIM_FROM", 0), &Opts::default());
}

#[test]
#[ignore = "the million-scenario run: see the file header"]
fn million() {
    run_many(env_u64("ERI_SIM_SEEDS", 1_000_000), env_u64("ERI_SIM_FROM", 0), &Opts::default());
}

#[test]
fn replay() {
    let Some(seed) = std::env::var("ERI_SIM_SEED").ok().and_then(|v| v.parse::<u64>().ok()) else { return };
    let opts = Opts { trace: std::env::var("ERI_SIM_TRACE").is_ok(), ..Opts::default() };
    if let Err(e) = one(seed, &opts) {
        panic!("{e}");
    }
}
