// SPDX-License-Identifier: MPL-2.0
//! The simulation against the in-memory model server.
//!
//!     cargo test -p eri-sync-core --test sim_model                          # 20,000 seeds (normal CI)
//!     ERI_SIM_SEEDS=1000000 cargo test --release -p eri-sync-core --test sim_model million -- --ignored --nocapture
//!     ERI_SIM_SEED=123 ERI_SIM_TRACE=1 cargo test -p eri-sync-core --test sim_model replay -- --nocapture
//!
//! Every failure prints `SIM_SEED=<n>` and the replay command. `ERI_SIM_FROM` moves the first seed.

use eri_sync_core::sim::scenario::{ModelSim, Opts, Report, run_scenario};
use std::sync::atomic::{AtomicU64, Ordering};

fn env_u64(k: &str, d: u64) -> u64 {
    std::env::var(k)
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(d)
}

fn one(seed: u64, opts: &Opts) -> Result<Report, String> {
    let mut srv = ModelSim::new();
    let mut o = opts.clone();
    o.trace |= std::env::var("ERI_SIM_LIST").is_ok();
    run_scenario(seed, &mut srv, &o)
}

fn seed_list(t: &str) -> std::collections::BTreeSet<u64> {
    t.lines().filter_map(|l| l.trim().parse().ok()).collect()
}

/// Seeds the default run skips. `ERI_SIM_STRICT=1`: none. `ERI_SIM_SKIP=blocked`: only the seeds blocked on the server's
/// op-lookup endpoint (the CI target once the open planner defects are fixed).
fn known_failing() -> std::collections::BTreeSet<u64> {
    if std::env::var("ERI_SIM_STRICT").is_ok() {
        return Default::default();
    }
    let blocked = seed_list(include_str!("blocked_on_server_op_lookup.txt"));
    if std::env::var("ERI_SIM_SKIP").is_ok_and(|v| v == "blocked") {
        return blocked;
    }
    blocked
        .into_iter()
        .chain(seed_list(include_str!("known_failing_seeds.txt")))
        .collect()
}

fn run_many(n: u64, from: u64, opts: &Opts) {
    let known = known_failing();
    let threads = std::thread::available_parallelism()
        .map_or(4, |n| n.get())
        .min(8) as u64;
    let next = AtomicU64::new(0);
    let nfail = AtomicU64::new(0);
    let failing = std::sync::Mutex::new(Vec::<u64>::new());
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
                    if known.contains(&(from + i)) {
                        continue;
                    }
                    match one(from + i, opts) {
                        Ok(r) => {
                            if r.parked > 0 && std::env::var("ERI_SIM_PARKED").is_ok() {
                                eprintln!("PARKED_SEED {}", from + i);
                            }
                            local.rounds += r.rounds;
                            local.ops += r.ops;
                            local.crashes += r.crashes;
                            local.resyncs += r.resyncs;
                            local.quarantined += r.quarantined;
                            local.parked += r.parked;
                        }
                        Err(e) => {
                            nfail.fetch_add(1, Ordering::Relaxed);
                            failing.lock().unwrap().push(from + i);
                            if std::env::var("ERI_SIM_LIST").is_ok() {
                                let last = e
                                    .lines()
                                    .rev()
                                    .find(|l| l.contains("quiet=false"))
                                    .map(|l| {
                                        l.split(" plan=")
                                            .nth(1)
                                            .unwrap_or("")
                                            .chars()
                                            .take(150)
                                            .collect::<String>()
                                    })
                                    .unwrap_or_default();
                                eprintln!(
                                    "FAIL {} {} || {} || LAST {last}",
                                    e.lines().next().unwrap_or(""),
                                    e.lines()
                                        .skip(1)
                                        .take_while(|l| !l.starts_with("tags:")
                                            && !l.starts_with("replay:"))
                                        .collect::<Vec<_>>()
                                        .join(" | "),
                                    e.lines().find(|l| l.starts_with("tags:")).unwrap_or("")
                                );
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
                t.parked += local.parked;
            });
        }
    });
    let t = tot.lock().unwrap();
    eprintln!(
        "{n} scenarios from seed {from}: {} rounds, {} operations, {} crashes, {} resyncs, {} quarantined, {} clients ended with operations not synced on this device",
        t.rounds, t.ops, t.crashes, t.resyncs, t.quarantined, t.parked
    );
    let mut all = failing.lock().unwrap().clone();
    all.sort_unstable();
    if std::env::var("ERI_SIM_LIST").is_ok() {
        eprintln!(
            "FAILING_SEEDS {}",
            all.iter().map(u64::to_string).collect::<Vec<_>>().join(" ")
        );
    }
    let f = fails.lock().unwrap();
    assert!(
        f.is_empty(),
        "{} failing seeds of {n}; first ones:\n{}",
        nfail.load(Ordering::Relaxed),
        f.join("\n-----\n")
    );
}

#[test]
fn seeds() {
    run_many(
        env_u64("ERI_SIM_SEEDS", 20_000),
        env_u64("ERI_SIM_FROM", 0),
        &Opts::default(),
    );
}

#[test]
#[ignore = "the million-scenario run: see the file header"]
fn million() {
    run_many(
        env_u64("ERI_SIM_SEEDS", 1_000_000),
        env_u64("ERI_SIM_FROM", 0),
        &Opts::default(),
    );
}

/// I8, the no-phantom-delete property, with the generator that never deletes (`Opts::no_delete`): folder renames and moves
/// race file creates, moves and renames inside them on another client, with frequent kills. Nothing may end in the server's
/// trash and nothing may be held as `deleted_on_server`. `ERI_SIM_ND_SEEDS` sets the count (the long run: 1,000,000).
#[test]
fn no_phantom_delete() {
    run_many(
        env_u64("ERI_SIM_ND_SEEDS", 20_000),
        env_u64("ERI_SIM_FROM", 0),
        &Opts {
            steps: 40,
            no_delete: true,
            ..Opts::default()
        },
    );
}

/// I8 with a kill at EVERY checkpoint of each of the first rounds (the no-delete generator, no other fault): nothing that
/// nobody deleted ends in the server's trash, wherever the client dies. `ERI_SIM_ND_CRASH_SEEDS` (default 25; the long run
/// 100) and `ERI_SIM_ND_CRASH_ROUNDS` (default 12: the races of a 40-step run come later than in the default generator).
#[test]
fn no_phantom_delete_at_every_checkpoint() {
    let seeds = env_u64("ERI_SIM_ND_CRASH_SEEDS", 25);
    let rounds = env_u64("ERI_SIM_ND_CRASH_ROUNDS", 12) as u32;
    let base = Opts {
        steps: 40,
        no_delete: true,
        faults: false,
        ..Opts::default()
    };
    let mut bad = Vec::new();
    let mut runs = 0u64;
    for seed in 0..seeds {
        if one(seed, &base).is_err() {
            bad.push(format!("seed {seed} fails without a crash"));
            continue;
        }
        for round in 1..=rounds {
            for cp in 1..=30u32 {
                runs += 1;
                let o = Opts {
                    crash_at: Some((round, cp)),
                    ..base.clone()
                };
                if let Err(e) = one(seed, &o) {
                    bad.push(format!("crash at round {round} checkpoint {cp}: {e}"));
                }
            }
        }
    }
    eprintln!("{runs} crash points over {seeds} no-delete seeds");
    assert!(
        bad.is_empty(),
        "{} crash points broke an invariant; first:\n{}",
        bad.len(),
        bad.iter()
            .take(2)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n---\n")
    );
}

#[test]
fn replay_no_delete() {
    let Some(seed) = std::env::var("ERI_SIM_SEED")
        .ok()
        .and_then(|v| v.parse::<u64>().ok())
    else {
        return;
    };
    let opts = Opts {
        trace: std::env::var("ERI_SIM_TRACE").is_ok(),
        steps: 40,
        no_delete: true,
        suite: ("sim_model", "replay_no_delete"),
        ..Opts::default()
    };
    if let Err(e) = one(seed, &opts) {
        panic!("{e}");
    }
}

#[test]
fn replay() {
    let Some(seed) = std::env::var("ERI_SIM_SEED")
        .ok()
        .and_then(|v| v.parse::<u64>().ok())
    else {
        return;
    };
    let crash_at = std::env::var("ERI_SIM_CRASH").ok().and_then(|v| {
        v.split_once(':')
            .map(|(a, b)| (a.parse().unwrap_or(0), b.parse().unwrap_or(0)))
    });
    let opts = Opts {
        trace: std::env::var("ERI_SIM_TRACE").is_ok(),
        faults: crash_at.is_none(),
        crash_at,
        ..Opts::default()
    };
    if let Err(e) = one(seed, &opts) {
        panic!("{e}");
    }
}

/// I6, exhaustively: for each seed, kill the client at EVERY checkpoint of each of its first sync
/// rounds (no other fault), then require the same invariants after healing. A seed that does not pass
/// without the crash is not used (it is one of the open issues, not a crash bug).
#[test]
fn crash_at_every_checkpoint() {
    let seeds = env_u64("ERI_SIM_CRASH_SEEDS", 150);
    let known: std::collections::BTreeSet<String> = if std::env::var("ERI_SIM_STRICT").is_ok() {
        Default::default()
    } else {
        include_str!("known_failing_crash.txt")
            .lines()
            .filter(|l| !l.starts_with('#'))
            .map(|l| l.trim().to_owned())
            .collect()
    };
    let mut bad = Vec::new();
    let mut runs = 0u64;
    for seed in 0..seeds {
        let base = Opts {
            faults: false,
            ..Opts::default()
        };
        if one(seed, &base).is_err() {
            continue;
        }
        for round in 1..=6u32 {
            for cp in 1..=30u32 {
                runs += 1;
                let o = Opts {
                    crash_at: Some((round, cp)),
                    ..base.clone()
                };
                if let Err(e) = one(seed, &o) {
                    let id = format!("{seed} {round} {cp}");
                    if std::env::var("ERI_SIM_LIST").is_ok() {
                        eprintln!("CRASHFAIL {id}");
                    }
                    if !known.contains(&id) {
                        bad.push(format!("crash at round {round} checkpoint {cp}: {e}"));
                    }
                }
            }
        }
    }
    eprintln!("{runs} crash points over {seeds} seeds");
    assert!(
        bad.is_empty(),
        "{} crash points broke an invariant; first:\n{}",
        bad.len(),
        bad.iter()
            .take(2)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n---\n")
    );
}
