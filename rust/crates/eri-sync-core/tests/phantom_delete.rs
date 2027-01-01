// SPDX-License-Identifier: MPL-2.0
//! I8, no phantom delete: a file that nobody deleted never ends in the server's trash and is never held back as
//! `deleted_on_server`. These are the two traces a two-client run on a real folder produced (a folder renamed on one client
//! while the other creates, moves or renames a file inside it, with a process killed nearby), replayed in the real planner
//! and engine against the model server, with the client killed at every checkpoint of the rounds around the race.
//!
//!     cargo test -p eri-sync-core --test phantom_delete

use eri_sync_core::sim::scenario::{ModelSim, Opts, run_schedule};
use eri_sync_core::sim::schedule::{Schedule, Step};

fn sync(c: usize, crash: Option<u32>) -> Step {
    Step::Sync {
        c,
        net: (0, 0, 0),
        crash,
        fseed: 0,
    }
}

fn lossy(c: usize, fseed: u64) -> Step {
    Step::Sync {
        c,
        net: (6, 8, 12),
        crash: None,
        fseed,
    }
}

fn create(c: usize, path: &str, data: &str) -> Step {
    Step::Create {
        c,
        path: path.into(),
        data: data.as_bytes().to_vec(),
    }
}

fn rename(c: usize, from: &str, to: &str) -> Step {
    Step::Rename {
        c,
        from: from.into(),
        to: to.into(),
    }
}

fn mkdir(c: usize, path: &str) -> Step {
    Step::Mkdir {
        c,
        path: path.into(),
    }
}

/// Run one schedule (two clients on a case-folding volume with file ids, like the Mac) and return its violations.
fn run(steps: Vec<Step>) -> Vec<String> {
    let sch = Schedule {
        seed: 0,
        clients: vec![(true, false), (true, false)],
        steps,
        i5: false,
    };
    let mut srv = ModelSim::new();
    let opts = Opts {
        no_delete: true,
        ..Opts::default()
    };
    run_schedule(&sch, &mut srv, &opts).bad
}

/// Checkpoints tried per killed round (a round of these scenarios has fewer; a crash point past the end is a clean round).
const CPS: u32 = 24;

fn sweep(name: &str, build: impl Fn(Option<u32>, Option<u32>, usize) -> Vec<Step>) {
    let mut bad = Vec::new();
    let mut runs = 0;
    for order in 0..4 {
        for k1 in std::iter::once(None).chain((1..=CPS).map(Some)) {
            for k2 in std::iter::once(None).chain((1..=CPS).map(Some)) {
                runs += 1;
                let v = run(build(k1, k2, order));
                if !v.is_empty() && bad.len() < 3 {
                    bad.push(format!("order={order} kill1={k1:?} kill2={k2:?}: {v:#?}"));
                }
            }
        }
    }
    assert!(
        bad.is_empty(),
        "{name}: {runs} runs, failures:\n{}",
        bad.join("\n")
    );
}

/// Trace (a): B creates a file; A renames a folder; B moves the file into that folder under its old name; B's process is
/// killed; later everything heals. The file must stay on the server and never be held as deleted.
#[test]
fn a_file_moved_into_a_folder_the_other_client_renames_is_never_deleted() {
    sweep("trace a", |k1, k2, order| {
        let mut s = vec![
            mkdir(0, "dir106"),
            sync(0, None),
            sync(1, None),
            create(1, "n124.txt", "v1-124"),
            sync(1, None),
        ];
        // the folder reads a new file as settled only on its second scan: with one round it was never uploaded under
        // its first name (the real trace: moved 9.5 s after it was written), with two it was
        if order >= 2 {
            s.push(sync(1, None));
        }
        s.extend([
            sync(0, None),
            rename(0, "dir106", "mv186"),
            rename(1, "n124.txt", "dir106/m188.txt"),
        ]);
        if order % 2 == 0 {
            s.extend([sync(0, None), sync(1, k1), sync(1, k2), sync(0, None)]);
        } else {
            s.extend([sync(1, k1), sync(0, None), sync(1, k2), sync(0, None)]);
        }
        s.extend([lossy(1, 7), lossy(0, 9)]);
        s
    });
}

/// Trace (b): B creates a file in a folder and renames it; A's process is killed; A renames the folder. The file must
/// stay on the server and never be held as deleted.
#[test]
fn a_file_renamed_in_a_folder_the_other_client_renames_after_a_kill_is_never_deleted() {
    sweep("trace b", |k1, k2, order| {
        let mut s = vec![
            mkdir(0, "mv18"),
            sync(0, None),
            sync(1, None),
            create(1, "mv18/n22.txt", "v1-22"),
            sync(1, None),
        ];
        if order >= 2 {
            s.push(sync(1, None));
        }
        s.extend([sync(0, k1), rename(1, "mv18/n22.txt", "mv18/m40.txt")]);
        if order % 2 == 0 {
            s.extend([sync(1, None), rename(0, "mv18", "mv56"), sync(0, k2)]);
        } else {
            s.extend([rename(0, "mv18", "mv56"), sync(0, k2), sync(1, None)]);
        }
        s.extend([sync(0, None), sync(1, None), lossy(0, 3), lossy(1, 5)]);
        s
    });
}

/// The counterexample the no-delete generator found, shrunk to four steps: a new file renamed while its upload is in flight.
#[test]
fn a_file_renamed_while_its_upload_is_in_flight_stays_on_the_server() {
    let sch = Schedule::from_text(include_str!(
        "schedules/renamed_while_its_upload_is_in_flight.sched"
    ))
    .expect("schedule");
    let mut srv = ModelSim::new();
    let opts = Opts {
        no_delete: true,
        ..Opts::default()
    };
    let o = run_schedule(&sch, &mut srv, &opts);
    assert!(o.bad.is_empty(), "{:#?}", o.bad);
}

/// `ERI_SIM_SEEDS=a,b,c`: run those seeds with the no-delete generator, keep the ones whose clients all have file ids (the
/// Mac's case) and print each failure shrunk to a minimal schedule that still breaks I8.
#[test]
#[ignore = "a tool: shrinks failing seeds of the no-delete generator"]
fn shrink_no_delete() {
    use eri_sync_core::sim::scenario::drive;
    use eri_sync_core::sim::shrink::{shrink, violations};
    let opts = Opts {
        steps: 40,
        no_delete: true,
        ..Opts::default()
    };
    let seeds: Vec<u64> = std::env::var("ERI_SIM_SEEDS")
        .unwrap_or_default()
        .split(',')
        .filter_map(|s| s.trim().parse().ok())
        .collect();
    for seed in seeds {
        let mut srv = ModelSim::new();
        let o = drive(seed, &mut srv, &opts, None);
        if o.bad.is_empty() || o.schedule.clients.iter().any(|c| c.1) {
            continue;
        }
        let min = shrink(&o.schedule, "I8", &opts);
        eprintln!(
            "=== seed {seed}: {:?}\n{}",
            violations(&min, &opts),
            min.to_text()
        );
    }
}

fn race(c: usize, at: u32, from: &str, to: &str) -> Step {
    Step::Race {
        c,
        at,
        from: from.into(),
        to: to.into(),
    }
}

/// The person acts WHILE the round runs: the move or rename lands at each call into the folder of the round that uploads
/// the file (so also between the request and the record of its answer), with a kill at each checkpoint of the next round.
fn race_sweep(name: &str, build: impl Fn(u32, Option<u32>, usize) -> Vec<Step>) {
    let mut bad = Vec::new();
    let mut runs = 0;
    for order in 0..2 {
        for at in 1..=12 {
            for k in std::iter::once(None).chain((1..=CPS).map(Some)) {
                runs += 1;
                let v = run(build(at, k, order));
                if !v.is_empty() && bad.len() < 3 {
                    bad.push(format!("order={order} race_at={at} kill={k:?}: {v:#?}"));
                }
            }
        }
    }
    assert!(
        bad.is_empty(),
        "{name}: {runs} runs, failures:\n{}",
        bad.join("\n")
    );
}

/// Trace (a) as it happened on a real folder: the file is uploaded in the very round in which the person moves it into the
/// folder the other client renames. The base must follow the inode that was sent, not whatever stands at the old path when
/// the answer comes back (nothing, here): otherwise the next round reads the file as deleted.
#[test]
fn a_file_moved_while_its_upload_is_in_flight_is_never_deleted() {
    race_sweep("trace a, racing", |at, k, order| {
        let mut s = vec![
            mkdir(0, "dir106"),
            sync(0, None),
            sync(1, None),
            create(1, "n124.txt", "v1-124"),
            sync(1, None),
        ];
        if order == 1 {
            s.extend([rename(0, "dir106", "mv186"), sync(0, None)]);
        }
        s.extend([race(1, at, "n124.txt", "dir106/m188.txt"), sync(1, None)]);
        if order == 0 {
            s.extend([rename(0, "dir106", "mv186"), sync(0, None)]);
        }
        s.extend([
            sync(1, k),
            sync(1, None),
            sync(0, None),
            lossy(1, 7),
            lossy(0, 9),
        ]);
        s
    });
}

/// Trace (b), racing: the file is renamed while its upload is in flight, and the other client, killed and started again,
/// renames the folder.
#[test]
fn a_file_renamed_while_its_upload_is_in_flight_is_never_deleted() {
    race_sweep("trace b, racing", |at, k, order| {
        let mut s = vec![
            mkdir(0, "mv18"),
            sync(0, None),
            sync(1, None),
            create(1, "mv18/n22.txt", "v1-22"),
            sync(1, None),
            race(1, at, "mv18/n22.txt", "mv18/m40.txt"),
            sync(1, None),
        ];
        if order == 0 {
            s.extend([sync(0, k), rename(0, "mv18", "mv56"), sync(0, None)]);
        } else {
            s.extend([rename(0, "mv18", "mv56"), sync(0, k), sync(1, None)]);
        }
        s.extend([sync(0, None), sync(1, None), lossy(0, 3), lossy(1, 5)]);
        s
    });
}
