// SPDX-License-Identifier: MPL-2.0
//! Reading a bundle from the read-only area. The manifest is read on EVERY request (a small file in the page cache), so a revoked
//! or expired bundle is gone at once. Nothing is followed through a link, and only regular files are opened.

use eri_share_core::ids;
use eri_share_core::manifest::{Entry, MAX_JSON, Manifest};
use std::io::Read;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

pub struct Bundle {
    pub m: Manifest,
    pub policy: crate::policy::Policy,
    /// Set by the caller after loading: the link was reported and its owner has not released it.
    pub held: bool,
    dir: PathBuf,
}

fn plain_dir(p: &Path) -> bool {
    std::fs::symlink_metadata(p).is_ok_and(|m| m.is_dir())
}

/// The sentinel the operator (or the producer) creates in the bundle area to stop serving everything at once, without deleting anything.
pub const KILL_SWITCH: &str = ".disabled";

pub fn killed(root: &Path) -> bool {
    std::fs::symlink_metadata(root.join(KILL_SWITCH)).is_ok()
}

/// `None` for an id that is malformed, unknown, expired, or whose bundle is not exactly what the contract says.
pub fn load(root: &Path, producer: &str, id: &str, now: i64) -> Option<Bundle> {
    if !ids::valid_id(id) || killed(root) {
        return None;
    }
    let dir = root.join(id);
    if !plain_dir(&dir) {
        return None;
    }
    let mp = dir.join("manifest.json");
    let md = std::fs::symlink_metadata(&mp).ok()?;
    if !md.is_file() || md.len() > MAX_JSON as u64 {
        return None;
    }
    let mut buf = Vec::new();
    open_nofollow(&mp)
        .ok()?
        .take(MAX_JSON as u64 + 1)
        .read_to_end(&mut buf)
        .ok()?;
    let m = Manifest::parse(&buf).ok()?;
    if m.id != id || m.expired(now) {
        return None;
    }
    // the prefix of the URL is the producer, and the producer's policy is enforced here, not trusted from the manifest
    let policy = crate::policy::admits(producer, &m)?;
    Some(Bundle {
        m,
        dir,
        policy,
        held: false,
    })
}

fn open_nofollow(p: &Path) -> std::io::Result<std::fs::File> {
    std::fs::OpenOptions::new()
        .read(true)
        .custom_flags((rustix::fs::OFlags::NOFOLLOW | rustix::fs::OFlags::NONBLOCK).bits() as i32)
        .open(p)
}

impl Bundle {
    pub fn entry(&self, n: u32) -> Option<&Entry> {
        self.m.entries.get(n as usize)
    }

    /// The blob of entry `n`: a regular file of exactly the size the manifest says.
    pub fn open_blob(&self, e: &Entry) -> std::io::Result<std::fs::File> {
        // O_NOFOLLOW protects the last component only: the blob directory must not be a link either
        let fd = self.dir.join("f");
        if !plain_dir(&fd) {
            return Err(std::io::Error::other(
                "the blob directory is not a directory",
            ));
        }
        let p = fd.join(e.n.to_string());
        let f = open_nofollow(&p)?;
        let md = f.metadata()?;
        // one link: a second name for the same inode would be a live view of some other file (a snapshot never has one)
        if !md.is_file() || md.len() != e.size || md.nlink() != 1 {
            return Err(std::io::Error::other("blob does not match the manifest"));
        }
        Ok(f)
    }
}

/// The time of the owner's last release of this bundle (`released` in the bundle, written by the producer), if any.
pub fn released(root: &Path, id: &str) -> Option<i64> {
    if !ids::valid_id(id) {
        return None;
    }
    let p = root.join(id).join(eri_share_core::hold::RELEASED_FILE);
    let md = std::fs::symlink_metadata(&p).ok()?;
    if !md.is_file() || md.len() > 20 {
        return None;
    }
    let mut buf = Vec::new();
    open_nofollow(&p)
        .ok()?
        .take(21)
        .read_to_end(&mut buf)
        .ok()?;
    eri_share_core::hold::parse_stamp(&buf)
}

/// Ids of the bundles present (for the housekeeping of the events directory).
pub fn present(root: &Path) -> Vec<String> {
    std::fs::read_dir(root)
        .map(|rd| {
            rd.flatten()
                .filter_map(|e| e.file_name().into_string().ok())
                .filter(|n| ids::valid_id(n))
                .collect()
        })
        .unwrap_or_default()
}

/// The area must be read-only for this process: a gateway that could write into it would be able to publish.
pub fn writable(root: &Path) -> bool {
    let p = root.join(".rwtest");
    let ok = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&p)
        .is_ok();
    if ok {
        let _ = std::fs::remove_file(&p);
    }
    ok
}
