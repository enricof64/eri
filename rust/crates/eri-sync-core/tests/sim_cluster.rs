// SPDX-License-Identifier: MPL-2.0
//! Shrinks every failing seed to a minimal schedule and clusters them by (first violated invariant, shape).
//!
//!     ERI_SIM_SEEDS=1000000 ERI_CLUSTER_OUT=/tmp/clusters cargo test --release -p eri-sync-core --test sim_cluster cluster -- --ignored --nocapture
//!
//! Writes `table.txt` (cluster, count, example) and one `<n>.sched` per cluster (the example's minimal schedule, the text
//! form a regression test embeds). `replay_matches_live` is the self-check the shrinker depends on: replaying a recorded
//! schedule must give exactly the violations of the live run.

use eri_sync_core::sim::scenario::{ModelSim, Opts, drive, run_schedule};
use eri_sync_core::sim::schedule::Schedule;
use eri_sync_core::sim::shrink::{cluster_key, minimise_seed, signature};
use std::collections::BTreeMap;
use std::sync::Mutex;
use std::sync::atomic::{AtomicU64, Ordering};

fn env_u64(k: &str, d: u64) -> u64 {
    std::env::var(k)
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(d)
}

#[test]
fn replay_matches_live() {
    let n = env_u64("ERI_SIM_SEEDS", 300);
    let from = env_u64("ERI_SIM_FROM", 0);
    let opts = Opts::default();
    for seed in from..from + n {
        let mut a = ModelSim::new();
        let live = drive(seed, &mut a, &opts, None);
        // through the text form too: what a regression test would embed
        let text = live.schedule.to_text();
        let parsed = Schedule::from_text(&text).expect("parse");
        assert_eq!(parsed, live.schedule, "seed {seed}: text round trip");
        let mut b = ModelSim::new();
        let rep = run_schedule(&parsed, &mut b, &opts);
        assert_eq!(
            live.bad, rep.bad,
            "seed {seed}: replay differs from the live run"
        );
    }
}

#[derive(Default)]
struct Cluster {
    seeds: Vec<u64>,
    example: Option<(u64, Schedule, Vec<String>)>,
}

#[test]
#[ignore]
fn cluster() {
    let n = env_u64("ERI_SIM_SEEDS", 20_000);
    let from = env_u64("ERI_SIM_FROM", 0);
    let opts = Opts::default();
    let threads = std::thread::available_parallelism()
        .map_or(4, |n| n.get())
        .min(8) as u64;
    let next = AtomicU64::new(0);
    let fine: Mutex<BTreeMap<(String, String), Cluster>> = Mutex::default();
    let coarse: Mutex<BTreeMap<(String, String), u64>> = Mutex::default();
    let tags: Mutex<BTreeMap<String, u64>> = Mutex::default();
    let total = AtomicU64::new(0);
    let dump: Mutex<Vec<String>> = Mutex::default();
    std::thread::scope(|s| {
        for _ in 0..threads {
            s.spawn(|| {
                loop {
                    let i = next.fetch_add(1, Ordering::Relaxed);
                    if i >= n {
                        break;
                    }
                    let seed = from + i;
                    let Some((tag, min, bad)) = minimise_seed(seed, &opts) else {
                        continue;
                    };
                    total.fetch_add(1, Ordering::Relaxed);
                    dump.lock()
                        .unwrap()
                        .push(format!("=== seed {seed} {tag}\n{}", min.to_text()));
                    *tags.lock().unwrap().entry(tag.clone()).or_default() += 1;
                    *coarse
                        .lock()
                        .unwrap()
                        .entry((tag.clone(), signature(&min, true)))
                        .or_default() += 1;
                    let mut f = fine.lock().unwrap();
                    let c = f.entry((tag, cluster_key(&min))).or_default();
                    c.seeds.push(seed);
                    let better = c
                        .example
                        .as_ref()
                        .is_none_or(|(_, e, _)| min.steps.len() < e.steps.len());
                    if better {
                        c.example = Some((seed, min, bad));
                    }
                }
            });
        }
    });
    let total = total.load(Ordering::Relaxed);
    if let Ok(path) = std::env::var("ERI_CLUSTER_DUMP") {
        if let Some(d) = std::path::Path::new(&path).parent() {
            std::fs::create_dir_all(d).unwrap();
        }
        let mut d = dump.into_inner().unwrap();
        d.sort();
        std::fs::write(path, d.join("")).unwrap();
    }
    let fine = fine.into_inner().unwrap();
    let coarse = coarse.into_inner().unwrap();
    let mut rows: Vec<_> = fine.iter().collect();
    rows.sort_by_key(|(_, c)| std::cmp::Reverse(c.seeds.len()));
    let mut out = format!(
        "{total} failing seeds of {n} (from {from}); by first violated invariant: {:?}\n{} clusters, {} ordered shapes\n\n",
        tags.into_inner().unwrap(),
        fine.len(),
        coarse.len()
    );
    let dir = std::env::var("ERI_CLUSTER_OUT").ok();
    if let Some(d) = &dir {
        std::fs::create_dir_all(d).unwrap();
    }
    out.push_str(
        "# CLUSTERS (invariant, set of remaining step kinds, flags): id | invariant | seeds | % | cumulative % | key | example seed (minimal steps)\n",
    );
    let mut cum = 0usize;
    for (i, ((tag, sig), c)) in rows.iter().enumerate() {
        let (seed, min, bad) = c.example.as_ref().unwrap();
        cum += c.seeds.len();
        out.push_str(&format!(
            "{i:3} | {tag} | {:6} | {:5.1}% | {:5.1}% | {sig} | seed {seed} ({} steps)\n      first: {}\n",
            c.seeds.len(),
            100.0 * c.seeds.len() as f64 / total.max(1) as f64,
            100.0 * cum as f64 / total.max(1) as f64,
            min.steps.len(),
            bad.first()
                .map_or("", |s| s.as_str())
                .chars()
                .take(160)
                .collect::<String>()
        ));
        if let Some(d) = &dir {
            let mut t = format!(
                "# cluster {i}: {tag} | {sig}\n# seeds: {} (e.g. {:?})\n",
                c.seeds.len(),
                &c.seeds[..c.seeds.len().min(8)]
            );
            for b in bad {
                t.push_str(&format!("# {b}\n"));
            }
            t.push_str(&min.to_text());
            std::fs::write(format!("{d}/{i}.sched"), t).unwrap();
        }
    }
    let mut crow: Vec<_> = coarse.iter().collect();
    crow.sort_by_key(|(_, n)| std::cmp::Reverse(**n));
    out.push_str("\n# the ordered shapes (kinds in order, clients relabelled, flags, faults), for reference: invariant | seeds | % | shape\n");
    for ((tag, sig), c) in crow.iter().take(60) {
        out.push_str(&format!(
            "{tag} | {c:6} | {:5.1}% | {sig}\n",
            100.0 * **c as f64 / total.max(1) as f64
        ));
    }
    if let Some(d) = &dir {
        std::fs::write(format!("{d}/table.txt"), &out).unwrap();
    }
    eprintln!("{out}");
}

/// `ERI_SCHED_FILE=path cargo test ... --test sim_cluster replay_schedule -- --nocapture`: replay one schedule with a trace.
#[test]
fn replay_schedule() {
    let Ok(f) = std::env::var("ERI_SCHED_FILE") else {
        return;
    };
    let sch = Schedule::from_text(&std::fs::read_to_string(f).unwrap()).unwrap();
    let opts = Opts {
        trace: true,
        // a schedule of the no-delete generator replays with its folder model (the settle rule) and I8
        no_delete: std::env::var("ERI_SIM_ND").is_ok(),
        ..Opts::default()
    };
    let mut srv = ModelSim::new();
    let o = run_schedule(&sch, &mut srv, &opts);
    for l in &o.rep.trace {
        eprintln!("{l}");
    }
    eprintln!("VIOLATIONS: {:#?}", o.bad);
}

/// `ERI_SIM_SEED=n`: shrink a seed to a minimal schedule that still ends with operations "not synced on this device" and print it.
#[test]
fn minimal_parked() {
    let Some(seed) = std::env::var("ERI_SIM_SEED")
        .ok()
        .and_then(|v| v.parse::<u64>().ok())
    else {
        return;
    };
    let opts = Opts::default();
    let mut srv = ModelSim::new();
    let o = drive(seed, &mut srv, &opts, None);
    let min = eri_sync_core::sim::shrink::shrink_by(&o.schedule, &|c| {
        let mut s = ModelSim::new();
        let o = run_schedule(c, &mut s, &opts);
        o.bad.is_empty() && o.rep.parked > 0
    });
    eprintln!("{}", min.to_text());
}
