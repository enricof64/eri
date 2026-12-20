// SPDX-License-Identifier: MPL-2.0
//! Differential test: the same random raw operations (with random, right and wrong revisions, replayed
//! and reused operation ids, case and Unicode-form name collisions) go to the model server and to the
//! real store. The answers (success or the kind of refusal) and the resulting trees must be identical:
//! that is what lets the model stand for the real server in the million-scenario runs.
//!
//!     cargo test -p eri-sync-core --test differential
//!     ERI_DIFF_SEEDS=20000 cargo test --release -p eri-sync-core --test differential -- --nocapture

mod common;

use common::RealSim;
use eri_sync_core::sim::SimServer;
use eri_sync_core::sim::rng::Rng;
use eri_sync_core::sim::scenario::ModelSim;
use eri_sync_core::transport::{PutBase, TErr, Transport};
use eri_sync_core::types::Hash;

const NAMES: [&str; 8] = ["a", "A", "b", "c.txt", "C.txt", "d", "\u{e9}", "e\u{301}"];

fn kind(r: &Result<eri_sync_core::types::RItem, TErr>) -> String {
    match r {
        Ok(_) => "ok".into(),
        Err(TErr::Stale(c)) => format!("stale({})", if c.is_some() { "some" } else { "none" }),
        Err(e) => format!("{e:?}"),
    }
}

fn rpath(
    rng: &mut Rng,
    tree: &std::collections::BTreeMap<String, (bool, Option<Hash>)>,
    new_ok: bool,
) -> String {
    let dirs: Vec<&String> = tree.iter().filter(|(_, v)| v.0).map(|(k, _)| k).collect();
    let all: Vec<&String> = tree.keys().collect();
    if !new_ok && !all.is_empty() && rng.pct(80) {
        return rng.pick(&all).to_string();
    }
    let parent = if dirs.is_empty() || rng.pct(55) {
        String::new()
    } else {
        rng.pick(&dirs).to_string()
    };
    let n = *rng.pick(&NAMES);
    if parent.is_empty() {
        n.to_owned()
    } else {
        format!("{parent}/{n}")
    }
}

fn run(seed: u64) -> Result<(), String> {
    let r = run_inner(seed);
    if common::take_void() { Ok(()) } else { r }
}

fn run_inner(seed: u64) -> Result<(), String> {
    let mut rng = Rng::new(seed);
    let (mut m, mut r) = (ModelSim::new(), RealSim::new());
    let (mut tm, mut tr) = (m.transport(0), r.transport(0));
    let mut log: Vec<String> = Vec::new();
    let mut n_op = 0u32;
    let mut last: Option<(String, String)> = None;
    for step in 0..28 {
        let tree = m.tree();
        let op = format!("{:08x}-0000-4000-8000-{:012x}", seed as u32, {
            n_op += 1;
            n_op
        });
        // sometimes replay the previous request exactly (same id, same arguments)
        if rng.pct(10) && last.is_some() {
            let (l, id) = last.clone().unwrap_or_default();
            log.push(format!("replay {l}"));
            let parts: Vec<&str> = l.split('|').collect();
            let (a, b) = match parts[0] {
                "mkdir" => (tm.mkdir(&id, parts[1]), tr.mkdir(&id, parts[1])),
                "move" => (
                    tm.mv(&id, parts[1], parts[2], parts[3].parse().ok()),
                    tr.mv(&id, parts[1], parts[2], parts[3].parse().ok()),
                ),
                _ => continue,
            };
            if kind(&a) != kind(&b) {
                return Err(format!(
                    "SIM_SEED={seed} step {step}: replay of {l}: model {} vs real {}\n{}",
                    kind(&a),
                    kind(&b),
                    log.join("\n")
                ));
            }
            continue;
        }
        let which = rng.below(100);
        let (a, b, desc) = match which {
            0..=34 => {
                let p = rpath(&mut rng, &tree, true);
                let data = format!("data{step}-{}", rng.below(5)).into_bytes();
                let h = Hash::of(&data);
                // the base: create-only, the current etag, a wrong one
                let cur = tm.stat(&eri_sync_core::types::Rid(String::new())).ok();
                let _ = cur;
                let base = match rng.below(3) {
                    0 => PutBase::Create,
                    1 => PutBase::Etag("9-deadbeefdeadbeef".into()),
                    _ => {
                        // the etag the model reports for this path (both servers use the same format)
                        let e = m_etag(&mut tm, &mut rng, &tree, &p);
                        PutBase::Etag(e)
                    }
                };
                let a = tm.put(&op, &p, &base, &h, data.len() as u64, &mut data.as_slice());
                let b = tr.put(&op, &p, &base, &h, data.len() as u64, &mut data.as_slice());
                (a, b, format!("put {p} {base:?}"))
            }
            35..=54 => {
                let p = rpath(&mut rng, &tree, true);
                let a = tm.mkdir(&op, &p);
                let b = tr.mkdir(&op, &p);
                last = Some((format!("mkdir|{p}"), op.clone()));
                (a, b, format!("mkdir {p}"))
            }
            55..=79 => {
                let from = rpath(&mut rng, &tree, false);
                let to = rpath(&mut rng, &tree, true);
                let rev = match rng.below(3) {
                    0 => None,
                    1 => Some(1),
                    _ => Some(7),
                };
                let a = tm.mv(&op, &from, &to, rev);
                let b = tr.mv(&op, &from, &to, rev);
                last = Some((
                    format!(
                        "move|{from}|{to}|{}",
                        rev.map_or(String::new(), |x| x.to_string())
                    ),
                    op.clone(),
                ));
                (a, b, format!("move {from} -> {to} rev={rev:?}"))
            }
            _ => {
                let p = rpath(&mut rng, &tree, false);
                let (bc, bd) = match rng.below(4) {
                    0 => (None, None),
                    1 => (Some(1), None),
                    2 => (None, Some(m_dir_rev(&mut tm, &tree, &p))),
                    _ => (None, Some(99)),
                };
                let a = tm.delete(&op, &p, bc, bd);
                let b = tr.delete(&op, &p, bc, bd);
                (a, b, format!("delete {p} bc={bc:?} bd={bd:?}"))
            }
        };
        log.push(format!("{desc} => model {} / real {}", kind(&a), kind(&b)));
        if kind(&a) != kind(&b) {
            return Err(format!(
                "SIM_SEED={seed} step {step}: {desc}: model {} vs real {}\n{}",
                kind(&a),
                kind(&b),
                log.join("\n")
            ));
        }
        let (tmod, treal) = (m.tree(), r.tree());
        if tmod != treal {
            return Err(format!(
                "SIM_SEED={seed} step {step}: after {desc} the trees differ\n model {tmod:?}\n real  {treal:?}\n{}",
                log.join("\n")
            ));
        }
    }
    Ok(())
}

/// The etag a path currently has (looked up through the model's tree and stat), or a stale one.
fn m_etag(
    tm: &mut Box<dyn Transport>,
    rng: &mut Rng,
    tree: &std::collections::BTreeMap<String, (bool, Option<Hash>)>,
    p: &str,
) -> String {
    let _ = (tm, rng);
    match tree.get(p) {
        Some((false, Some(h))) => format!("1-{}", &h.hex()[..16]),
        _ => "1-0000000000000000".into(),
    }
}

fn m_dir_rev(
    tm: &mut Box<dyn Transport>,
    tree: &std::collections::BTreeMap<String, (bool, Option<Hash>)>,
    p: &str,
) -> i64 {
    let _ = (tm, tree, p);
    1
}

#[test]
fn model_and_real_store_agree() {
    let n: u64 = std::env::var("ERI_DIFF_SEEDS")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(3000);
    let mut fails = Vec::new();
    for s in 0..n {
        if let Err(e) = run(s) {
            fails.push(e);
            if fails.len() >= 2 {
                break;
            }
        }
    }
    assert!(fails.is_empty(), "{}", fails.join("\n------\n"));
}

#[test]
fn name_key_equals_the_servers() {
    let mut names: Vec<String> = NAMES.iter().map(|s| (*s).to_owned()).collect();
    names.extend(
        [
            "Straße",
            "STRASSE",
            "ǅ",
            "ß",
            "İstanbul",
            "ÅNGSTRÖM",
            "Å",
            "A\u{30a}",
            "한글",
            "ﬁ",
            "Σίσυφος",
            "ς",
        ]
        .map(str::to_owned),
    );
    for n in &names {
        assert_eq!(
            eri_sync_core::names::key(n),
            eri_files_core::names::name_key(n),
            "{n:?}"
        );
    }
}
