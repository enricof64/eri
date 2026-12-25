// SPDX-License-Identifier: MPL-2.0
//! The access events (the gateway's only output): one append-only file per share, named by a hash of the id, in the gateway's own
//! state directory. The producer's server reads them read-only, as hostile input. Bounded per share and in total.

use eri_share_core::event::{self, Event};
use eri_share_core::ids;
use std::io::Write;
use std::net::IpAddr;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};

pub struct Events {
    dir: PathBuf,
    counters: PathBuf,
    holds: PathBuf,
    share_max: u64,
    full: AtomicBool,
}

impl Events {
    pub fn new(state: &Path, share_max: u64) -> std::io::Result<Events> {
        let dir = state.join("events");
        std::fs::DirBuilder::new()
            .recursive(true)
            .mode(0o750)
            .create(&dir)?;
        let counters = state.join("counters");
        std::fs::DirBuilder::new()
            .recursive(true)
            .mode(0o750)
            .create(&counters)?;
        let holds = state.join("holds");
        std::fs::DirBuilder::new()
            .recursive(true)
            .mode(0o750)
            .create(&holds)?;
        Ok(Events {
            dir,
            counters,
            holds,
            share_max,
            full: AtomicBool::new(false),
        })
    }

    pub fn log(&self, id: &str, kind: &str, n: Option<u32>, client: IpAddr, now: i64) {
        let important = matches!(kind, "download" | "zip" | "unlock_fail" | "report");
        let path = self.dir.join(event::file_name(id));
        let len = std::fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
        // page views stop first; downloads are kept up to twice the cap; nothing stops serving
        if (len >= self.share_max && !important)
            || len >= self.share_max * 2
            || (self.full.load(Ordering::Relaxed) && !important)
        {
            return;
        }
        let line = Event {
            ts: now,
            kind: kind.to_owned(),
            n,
            client: event::client_prefix(client),
        }
        .line();
        if let Ok(mut f) = std::fs::OpenOptions::new()
            .append(true)
            .create(true)
            .mode(0o640)
            .open(&path)
        {
            let _ = f.write_all(line.as_bytes());
        }
    }

    /// The persisted download counter of a share. It is NOT the event log: the log is capped and best effort, the counter is what the
    /// limit stands on, so it has a file of its own, written before the first byte is served.
    pub fn counter_load(&self, id: &str) -> u32 {
        std::fs::read_to_string(self.counters.join(ids::short(id)))
            .ok()
            .and_then(|t| t.trim().parse().ok())
            .unwrap_or(0)
    }

    pub fn counter_store(&self, id: &str, used: u32) {
        let p = self.counters.join(ids::short(id));
        let tmp = self.counters.join(format!("{}.new", ids::short(id)));
        if std::fs::write(&tmp, used.to_string()).is_ok() {
            let _ = std::fs::rename(&tmp, &p);
        }
    }

    /// When the link was last reported (the gateway's own record: the event log is capped and best effort, this file is not).
    pub fn hold_load(&self, id: &str) -> Option<i64> {
        let raw = std::fs::read(self.holds.join(ids::short(id))).ok()?;
        eri_share_core::hold::parse_stamp(&raw)
    }

    /// Record a report. `Err` when it could not be written: the caller must not claim the link is held.
    pub fn hold_store(&self, id: &str, now: i64) -> std::io::Result<()> {
        let p = self.holds.join(ids::short(id));
        let tmp = self.holds.join(format!("{}.new", ids::short(id)));
        std::fs::write(&tmp, now.to_string())?;
        std::fs::rename(&tmp, &p)
    }

    /// Housekeeping: files of bundles that are gone for 30 days are removed; the total size decides `full`.
    pub fn sweep(&self, bundles: &Path, total_max: u64) {
        let live: std::collections::HashSet<String> = crate::bundle::present(bundles)
            .iter()
            .map(|i| ids::short(i))
            .collect();
        let mut total = 0_u64;
        let Ok(rd) = std::fs::read_dir(&self.dir) else {
            return;
        };
        for e in rd.flatten() {
            let Ok(md) = e.metadata() else { continue };
            let name = e.file_name().to_string_lossy().into_owned();
            let stem = name.strip_suffix(".jsonl").unwrap_or("");
            let old = md
                .modified()
                .ok()
                .and_then(|t| t.elapsed().ok())
                .is_some_and(|d| d > std::time::Duration::from_secs(30 * 86_400));
            if md.is_file() && !live.contains(stem) && old {
                let _ = std::fs::remove_file(e.path());
            } else {
                total += md.len();
            }
        }
        self.full.store(total >= total_max, Ordering::Relaxed);
        for d in [&self.counters, &self.holds] {
            let Ok(rd) = std::fs::read_dir(d) else {
                continue;
            };
            for e in rd.flatten() {
                let name = e.file_name().to_string_lossy().into_owned();
                let stem = name.strip_suffix(".new").unwrap_or(&name);
                let old = e
                    .metadata()
                    .and_then(|m| m.modified())
                    .ok()
                    .and_then(|t| t.elapsed().ok())
                    .is_some_and(|d| d > std::time::Duration::from_secs(30 * 86_400));
                if old && !live.contains(stem) {
                    let _ = std::fs::remove_file(e.path());
                }
            }
        }
    }
}
