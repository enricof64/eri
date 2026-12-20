// SPDX-License-Identifier: MPL-2.0
//! Size jobs (spec 992.8): explicit, one at a time, capped, cancellable, kept in memory only. A cache of sizes on
//! disk keyed by path would be a persistent filename index of the server, which this binary must never have.

use crate::fsx::{self, RootFd, WalkEnd, WalkOpts, WalkTotals};
use crate::policy::{Mode, Policy};
use serde_json::{Value, json};
use std::collections::{HashMap, VecDeque};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const KEEP_FOR: Duration = Duration::from_secs(3600);
const KEEP_MAX: usize = 256;

#[derive(Clone)]
struct Job {
    root: String,
    path: String,
    state: &'static str,
    totals: Option<WalkTotals>,
    error: Option<String>,
    started: Instant,
    seconds: Option<f64>,
    cancel: Arc<AtomicBool>,
}

#[derive(Default)]
struct Inner {
    map: HashMap<String, Job>,
    order: VecDeque<String>,
    running: Option<String>,
}

#[derive(Default)]
pub struct Jobs {
    inner: Arc<Mutex<Inner>>,
}

pub enum Start {
    Started(String),
    /// Another walk is running: its id.
    Busy(String),
}

impl Jobs {
    pub fn start(&self, policy: &Arc<Policy>, rootname: &str, root: RootFd, comps: Vec<String>) -> Result<Start, String> {
        let id = crate::authn::random_hex().map_err(|e| e.to_string())?[..16].to_owned();
        let cancel = Arc::new(AtomicBool::new(false));
        {
            let mut g = self.inner.lock().map_err(|_| "lock")?;
            if let Some(r) = g.running.clone() {
                return Ok(Start::Busy(r));
            }
            let expired: Vec<String> = g
                .map
                .iter()
                .filter(|(_, j)| j.state != "running" && j.started.elapsed() > KEEP_FOR)
                .map(|(k, _)| k.clone())
                .collect();
            for k in expired {
                g.map.remove(&k);
                g.order.retain(|x| *x != k);
            }
            while g.order.len() >= KEEP_MAX {
                match g.order.pop_front() {
                    Some(old) => {
                        g.map.remove(&old);
                    }
                    None => break,
                }
            }
            g.running = Some(id.clone());
            g.order.push_back(id.clone());
            g.map.insert(
                id.clone(),
                Job {
                    root: rootname.to_owned(),
                    path: comps.join("/"),
                    state: "running",
                    totals: None,
                    error: None,
                    started: Instant::now(),
                    seconds: None,
                    cancel: cancel.clone(),
                },
            );
        }
        let inner = self.inner.clone();
        let (pol, rn, jid) = (policy.clone(), rootname.to_owned(), id.clone());
        let spawned = std::thread::Builder::new().name("hostro-size".into()).spawn(move || {
            let refs: Vec<&str> = comps.iter().map(String::as_str).collect();
            let deadline = Instant::now() + Duration::from_secs(pol.limits.size_max_seconds);
            let skip = |c: &[&str]| pol.effective(&rn, c) == Mode::Deny;
            let o = WalkOpts {
                max_entries: pol.limits.size_max_entries,
                deadline,
                cancel: &cancel,
                skip_dir: &skip,
            };
            let res = fsx::walk_size(&root, &refs, &o);
            if let Ok(mut g) = inner.lock() {
                g.running = None;
                if let Some(j) = g.map.get_mut(&jid) {
                    j.seconds = Some(j.started.elapsed().as_secs_f64());
                    match res {
                        Ok((t, end)) => {
                            j.totals = Some(t);
                            j.state = match end {
                                WalkEnd::Complete => "done",
                                WalkEnd::Partial => "partial",
                                WalkEnd::Cancelled => "cancelled",
                            };
                        }
                        Err(e) => {
                            j.state = "failed";
                            j.error = Some(format!("{e:?}"));
                        }
                    }
                }
            }
        });
        if let Err(e) = spawned {
            if let Ok(mut g) = self.inner.lock() {
                g.running = None;
                g.map.remove(&id);
                g.order.retain(|x| *x != id);
            }
            return Err(e.to_string());
        }
        Ok(Start::Started(id))
    }

    pub fn get(&self, id: &str) -> Option<Value> {
        let g = self.inner.lock().ok()?;
        let j = g.map.get(id)?;
        let t = j.totals.clone().unwrap_or_default();
        Some(json!({"id": id, "root": j.root, "path": j.path, "state": j.state, "error": j.error,
            "seconds": j.seconds.unwrap_or_else(|| j.started.elapsed().as_secs_f64()),
            "files": t.files, "dirs": t.dirs, "bytes": t.bytes, "allocated": t.allocated,
            "skipped": t.skipped, "mounts": t.mounts, "errors": t.errors, "entries": t.entries}))
    }

    pub fn cancel(&self, id: &str) -> bool {
        let Ok(g) = self.inner.lock() else { return false };
        match g.map.get(id) {
            Some(j) => {
                j.cancel.store(true, Ordering::Relaxed);
                true
            }
            None => false,
        }
    }

    pub fn running(&self) -> Option<String> {
        self.inner.lock().ok().and_then(|g| g.running.clone())
    }
}
