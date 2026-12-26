// SPDX-License-Identifier: MPL-2.0
//! Bookkeeping of open resumable uploads: what they have promised (quota and disk), how many one person or the server
//! may hold open, which ones are busy right now, and when one has expired.
//!
//! The state lives in the files themselves: `tmp/upl-<id>.json` (the declaration, with the space and the owner) and
//! `tmp/upl-<id>` (the bytes so far). Nothing here is a second source of truth that a restart could lose.

use eri_files_core::Store;
use std::collections::HashSet;
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime};

/// An upload with no activity (no PATCH, no open) for this long is abandoned: both of its files go together.
pub const UPLOAD_TTL: Duration = Duration::from_secs(86_400);

/// One open upload, as read back from its declaration.
#[derive(Debug, Clone)]
pub struct OpenUpload {
    pub id: String,
    pub volume: String,
    pub space: Option<i64>,
    pub owner: String,
    pub size: u64,
    /// Bytes already written to the staging file (they are in the disk's used space already).
    pub written: u64,
}

impl OpenUpload {
    /// Bytes still to come: what this upload has promised and not yet written.
    pub fn remaining(&self) -> u64 {
        self.size.saturating_sub(self.written)
    }
}

#[derive(Default)]
pub struct UploadGate {
    /// Held across the check-and-create of `upload_open`: two opens can never both pass on the same headroom.
    pub open_lock: Mutex<()>,
    busy: Mutex<HashSet<String>>,
}

/// Held while one request works on an upload (PATCH, commit, abort): a second one for the same id is refused, not interleaved.
pub struct BusyGuard {
    gate: Arc<UploadGate>,
    id: String,
}

impl Drop for BusyGuard {
    fn drop(&mut self) {
        if let Ok(mut b) = self.gate.busy.lock() {
            b.remove(&self.id);
        }
    }
}

impl UploadGate {
    pub fn try_busy(self: &Arc<Self>, id: &str) -> Option<BusyGuard> {
        let mut b = self.busy.lock().ok()?;
        if !b.insert(id.to_owned()) {
            return None;
        }
        Some(BusyGuard {
            gate: self.clone(),
            id: id.to_owned(),
        })
    }

    pub fn is_busy(&self, id: &str) -> bool {
        self.busy.lock().map_or(true, |b| b.contains(id))
    }
}

fn newest(paths: &[&Path]) -> Option<SystemTime> {
    paths
        .iter()
        .filter_map(|p| std::fs::metadata(p).and_then(|m| m.modified()).ok())
        .max()
}

/// Has this upload had no activity for [`UPLOAD_TTL`]? Activity is the NEWEST time of the declaration and the data, so a
/// transfer that goes on for days (each PATCH touches the data) never loses its declaration.
pub fn is_stale(data: &Path, meta: &Path) -> bool {
    newest(&[data, meta])
        .and_then(|t| t.elapsed().ok())
        .is_some_and(|d| d > UPLOAD_TTL)
}

/// Remove both files of an upload.
pub fn remove_both(data: &Path, meta: &Path) {
    let _ = std::fs::remove_file(data);
    let _ = std::fs::remove_file(meta);
}

/// The live (not expired) uploads of every volume. Declarations that cannot be read are ignored.
pub fn open_uploads(store: &Store) -> Vec<OpenUpload> {
    let mut out = Vec::new();
    for (volume, _) in store.volumes() {
        let Some(tmp) = store.meta_dir(&volume).map(|m| m.join("tmp")) else {
            continue;
        };
        let Ok(rd) = std::fs::read_dir(&tmp) else {
            continue;
        };
        for e in rd.flatten() {
            let name = e.file_name().to_string_lossy().into_owned();
            let Some(id) = name
                .strip_prefix("upl-")
                .and_then(|n| n.strip_suffix(".json"))
            else {
                continue;
            };
            let (data, meta) = (tmp.join(format!("upl-{id}")), e.path());
            if is_stale(&data, &meta) {
                continue;
            }
            let Some(doc) = std::fs::read(&meta)
                .ok()
                .and_then(|b| serde_json::from_slice::<serde_json::Value>(&b).ok())
            else {
                continue;
            };
            out.push(OpenUpload {
                id: id.to_owned(),
                volume: volume.clone(),
                space: doc["space"].as_i64(),
                owner: doc["owner"].as_str().unwrap_or("").to_owned(),
                size: doc["size"].as_u64().unwrap_or(0),
                written: std::fs::metadata(&data).map_or(0, |m| m.len()),
            });
        }
    }
    out
}

/// Bytes that the open uploads have promised and not yet written: (against the space's quota, against the volume's free space).
/// `except` leaves one upload out (the one that is asking).
pub fn pending(store: &Store, sp: &eri_files_core::SpaceInfo, except: Option<&str>) -> (u64, u64) {
    let (mut ps, mut pv) = (0_u64, 0_u64);
    for u in open_uploads(store)
        .iter()
        .filter(|u| Some(u.id.as_str()) != except)
    {
        if u.volume == sp.volume {
            pv = pv.saturating_add(u.remaining());
        }
        if u.space == Some(sp.id) {
            ps = ps.saturating_add(u.remaining());
        }
    }
    (ps, pv)
}

/// The expiry sweep: an upload whose newest file is older than [`UPLOAD_TTL`] loses both files together, and a stray
/// data file or declaration without its twin (older than the same time) goes too. Busy uploads are never touched.
pub fn sweep(store: &Store, gate: &UploadGate) -> usize {
    let mut removed = 0;
    for (volume, _) in store.volumes() {
        let Some(tmp) = store.meta_dir(&volume).map(|m| m.join("tmp")) else {
            continue;
        };
        let Ok(rd) = std::fs::read_dir(&tmp) else {
            continue;
        };
        let mut ids = HashSet::new();
        for e in rd.flatten() {
            let name = e.file_name().to_string_lossy().into_owned();
            if let Some(rest) = name.strip_prefix("upl-") {
                ids.insert(rest.strip_suffix(".json").unwrap_or(rest).to_owned());
            }
        }
        for id in ids {
            let (data, meta) = (
                tmp.join(format!("upl-{id}")),
                tmp.join(format!("upl-{id}.json")),
            );
            if gate.is_busy(&id) || !is_stale(&data, &meta) {
                continue;
            }
            remove_both(&data, &meta);
            removed += 1;
        }
    }
    removed
}
