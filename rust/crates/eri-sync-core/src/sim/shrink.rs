// SPDX-License-Identifier: MPL-2.0
//! Schedule shrinker and signature clustering.
//!
//! A failing seed is replayed from its recorded [`Schedule`] (no random stream: removing a step does not change the others)
//! and reduced by delta debugging to a schedule that still violates the SAME invariant tag: steps are removed in chunks and
//! then one by one, faults and crashes of sync rounds are dropped, the third client, the case-folding and no-file-id flags
//! are turned off. The result is a 1-minimal schedule (every remaining step is needed) in the text form of `schedule.rs`,
//! which is what a regression test embeds.
//!
//! The *signature* of a minimal schedule is the shape of what is left: the kinds of steps in order, clients relabelled by
//! first appearance, the client flags and which sync rounds carry a fault. Seeds with one signature share a root cause
//! far more often than seeds with one violation message.

use super::scenario::{ModelSim, Opts, SimServer, run_schedule};
use super::schedule::{Schedule, Step};
use std::collections::BTreeSet;

/// The invariant a violation message belongs to (what the shrinker must preserve).
pub fn tag(msg: &str) -> &'static str {
    if msg.starts_with("I3 server") {
        "I3-server"
    } else if msg.starts_with("I3") && msg.contains("view") {
        "I3-view"
    } else if msg.starts_with("I3") && msg.contains("ghost") {
        "I3-ghost"
    } else if msg.starts_with("I1") {
        "I1"
    } else if msg.starts_with("I2") {
        "I2"
    } else if msg.starts_with("I4") {
        "I4"
    } else if msg.starts_with("I5") {
        "I5"
    } else if msg.starts_with("I7") {
        "I7"
    } else if msg.starts_with("no convergence") {
        "NOCONV"
    } else if msg.starts_with("stuck") {
        "STUCK"
    } else if msg.starts_with("engine fatal") {
        "FATAL"
    } else {
        "OTHER"
    }
}

pub fn tags(bad: &[String]) -> BTreeSet<&'static str> {
    bad.iter().map(|m| tag(m)).collect()
}

/// The violations a schedule produces on the model server.
pub fn violations(sch: &Schedule, opts: &Opts) -> Vec<String> {
    let mut srv = ModelSim::new();
    run_schedule(sch, &mut srv, opts).bad
}

fn still_fails(sch: &Schedule, target: &str, opts: &Opts) -> bool {
    tags(&violations(sch, opts)).contains(target)
}

/// Delta-debug `sch` down to a minimal schedule that still shows `target` (a [`tag`]).
pub fn shrink(sch: &Schedule, target: &str, opts: &Opts) -> Schedule {
    let mut cur = sch.clone();
    if !still_fails(&cur, target, opts) {
        return cur;
    }
    loop {
        let before = cur.clone();
        cur = remove_chunks(cur, target, opts);
        cur = simplify(cur, target, opts);
        if cur == before {
            return cur;
        }
    }
}

fn remove_chunks(mut cur: Schedule, target: &str, opts: &Opts) -> Schedule {
    let mut n = 2usize;
    while cur.steps.len() >= 1 {
        let len = cur.steps.len();
        let chunk = len.div_ceil(n).max(1);
        let mut removed = false;
        let mut i = 0;
        while i < cur.steps.len() {
            let mut cand = cur.clone();
            let end = (i + chunk).min(cand.steps.len());
            cand.steps.drain(i..end);
            if still_fails(&cand, target, opts) {
                cur = cand;
                removed = true;
            } else {
                i += chunk;
            }
        }
        if removed {
            n = 2.max(n - 1);
        } else if chunk == 1 {
            break;
        } else {
            n = (n * 2).min(len);
        }
    }
    cur
}

fn simplify(mut cur: Schedule, target: &str, opts: &Opts) -> Schedule {
    // faults and crashes of sync rounds
    for i in 0..cur.steps.len() {
        if let Step::Sync {
            c,
            net,
            crash,
            fseed,
        } = cur.steps[i].clone()
        {
            if crash.is_some() {
                let mut cand = cur.clone();
                cand.steps[i] = Step::Sync {
                    c,
                    net,
                    crash: None,
                    fseed,
                };
                if still_fails(&cand, target, opts) {
                    cur = cand;
                }
            }
            if net != (0, 0, 0) {
                let mut cand = cur.clone();
                cand.steps[i] = Step::Sync {
                    c,
                    net: (0, 0, 0),
                    crash: cur_crash(&cur, i),
                    fseed,
                };
                if still_fails(&cand, target, opts) {
                    cur = cand;
                }
            }
        }
    }
    // the last client, then the flags
    while cur.clients.len() > 2 {
        let last = cur.clients.len() - 1;
        let mut cand = cur.clone();
        cand.clients.truncate(last);
        cand.steps.retain(|s| s.client() != Some(last));
        if still_fails(&cand, target, opts) {
            cur = cand;
        } else {
            break;
        }
    }
    for k in 0..cur.clients.len() {
        for which in 0..2 {
            let on = if which == 0 {
                cur.clients[k].0
            } else {
                cur.clients[k].1
            };
            if on {
                let mut cand = cur.clone();
                if which == 0 {
                    cand.clients[k].0 = false;
                } else {
                    cand.clients[k].1 = false;
                }
                if still_fails(&cand, target, opts) {
                    cur = cand;
                }
            }
        }
    }
    // a safe-save is a plain edit when that is enough
    for i in 0..cur.steps.len() {
        if let Step::Edit {
            c,
            path,
            data,
            safe: true,
        } = cur.steps[i].clone()
        {
            let mut cand = cur.clone();
            cand.steps[i] = Step::Edit {
                c,
                path,
                data,
                safe: false,
            };
            if still_fails(&cand, target, opts) {
                cur = cand;
            }
        }
    }
    cur
}

fn cur_crash(cur: &Schedule, i: usize) -> Option<u32> {
    match cur.steps[i] {
        Step::Sync { crash, .. } => crash,
        _ => None,
    }
}

/// The cluster key: the SET of kinds of step that remain (without the filler that only moves ids around: sync rounds,
/// folder creation), plus whether a client without file ids / a case-folding client takes part. Order, repetition,
/// which client and which faults are dropped: they change the trace, not the cause.
pub fn cluster_key(sch: &Schedule) -> String {
    let mut kinds: BTreeSet<&str> = BTreeSet::new();
    let mut used: BTreeSet<usize> = BTreeSet::new();
    for s in &sch.steps {
        if !matches!(
            s,
            Step::Sync { .. } | Step::Mkdir { .. } | Step::SrvMkdir { .. } | Step::Heal
        ) {
            kinds.insert(s.kind());
            if let Some(c) = s.client() {
                used.insert(c);
            }
        }
    }
    let nofid = used
        .iter()
        .any(|c| sch.clients.get(*c).is_some_and(|f| f.1));
    let ci = used
        .iter()
        .any(|c| sch.clients.get(*c).is_some_and(|f| f.0));
    format!(
        "{}{}{}",
        kinds.into_iter().collect::<Vec<_>>().join(" "),
        if nofid { " | no-file-ids" } else { "" },
        if ci { " | case-folding" } else { "" }
    )
}

/// The shape of a (minimal) schedule. `fine`: clients relabelled by first appearance, their flags, the faults of each sync.
/// Coarse: only the kinds of step in order, consecutive identical ones collapsed.
pub fn signature(sch: &Schedule, fine: bool) -> String {
    let mut label: Vec<usize> = vec![];
    let mut parts: Vec<String> = vec![];
    for s in &sch.steps {
        let mut p = s.kind().to_string();
        if fine {
            if let Some(c) = s.client() {
                let l = label.iter().position(|x| *x == c).unwrap_or_else(|| {
                    label.push(c);
                    label.len() - 1
                });
                p.push_str(&format!("@{l}"));
            }
            if let Step::Sync { net, crash, .. } = s {
                if *net != (0, 0, 0) {
                    p.push_str("+net");
                }
                if crash.is_some() {
                    p.push_str("+crash");
                }
            }
        }
        if !fine && parts.last() == Some(&p) {
            continue;
        }
        parts.push(p);
    }
    let mut out = parts.join(" ");
    if fine {
        let flags: Vec<String> = label
            .iter()
            .enumerate()
            .map(|(l, c)| {
                let (ci, nf) = sch.clients[*c];
                format!(
                    "{l}:{}{}",
                    if ci { "ci" } else { "cs" },
                    if nf { ",nofid" } else { "" }
                )
            })
            .collect();
        out.push_str(&format!(" | {}", flags.join(" ")));
    }
    out
}

/// Run a live seed on the model; when it fails return (first tag, minimal schedule).
pub fn minimise_seed(seed: u64, opts: &Opts) -> Option<(String, Schedule, Vec<String>)> {
    let mut srv = ModelSim::new();
    let o = super::scenario::drive(seed, &mut srv, opts, None);
    let first = tag(o.bad.first()?).to_string();
    let min = shrink(&o.schedule, &first, opts);
    let bad = violations(&min, opts);
    Some((first, min, bad))
}

#[allow(dead_code)]
fn _assert_server<S: SimServer>() {}
