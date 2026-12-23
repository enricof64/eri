// SPDX-License-Identifier: MPL-2.0
//! Linux filesystem primitives of the commit path, all through safe `rustix` calls:
//! FICLONE (reflink) with a full-copy fallback, `renameat2(RENAME_NOREPLACE)`, `statvfs`
//! and the start-up probe that refuses a volume which cannot do them (shfs, for one).

use rustix::fs::{CWD, RenameFlags, renameat_with};
use rustix::io::Errno;
use std::fs::File;
use std::io;
use std::path::Path;

/// How a version copy was made.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CloneKind {
    Reflink,
    Copy,
}

/// Reflink `src` to a NEW file `dst` (an independent inode, copy-on-write); falls back to a
/// full copy when the filesystem refuses (ext4, shfs, another device).
pub fn reflink_or_copy(src: &Path, dst: &Path) -> io::Result<CloneKind> {
    let s = File::open(src)?;
    let d = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(dst)?;
    match ficlone(&d, &s) {
        Ok(()) => {
            d.sync_all()?;
            Ok(CloneKind::Reflink)
        }
        Err(e) if is_unsupported(e) => {
            drop(d);
            let mut s = File::open(src)?;
            let mut d = std::fs::OpenOptions::new()
                .write(true)
                .truncate(true)
                .open(dst)?;
            io::copy(&mut s, &mut d)?;
            d.sync_all()?;
            Ok(CloneKind::Copy)
        }
        Err(e) => {
            let _ = std::fs::remove_file(dst);
            Err(e.into())
        }
    }
}

/// FICLONE exists on Linux only. Elsewhere (the server is built on a Mac for the sync tests) a clone is "not supported"
/// and every caller already has the full-copy fallback.
#[cfg(target_os = "linux")]
fn ficlone(d: &File, s: &File) -> Result<(), Errno> {
    rustix::fs::ioctl_ficlone(d, s)
}

#[cfg(not(target_os = "linux"))]
fn ficlone(_d: &File, _s: &File) -> Result<(), Errno> {
    Err(Errno::OPNOTSUPP)
}

fn is_unsupported(e: Errno) -> bool {
    e == Errno::OPNOTSUPP
        || e == Errno::XDEV
        || e == Errno::INVAL
        || e == Errno::NOTTY
        || e == Errno::NOSYS
        || e == Errno::PERM
}

/// rename that never replaces an existing target (`EEXIST` instead).
pub fn rename_noreplace(from: &Path, to: &Path) -> io::Result<()> {
    renameat_with(CWD, from, CWD, to, RenameFlags::NOREPLACE).map_err(io::Error::from)
}

/// Make the directory entry changes durable.
pub fn fsync_dir(dir: &Path) -> io::Result<()> {
    File::open(dir)?.sync_all()
}

/// Make the bytes of a file durable (open, `fsync`).
pub fn sync_file(p: &Path) -> io::Result<()> {
    File::open(p)?.sync_all()
}

/// `create_dir_all` for `dir` below `root` where every directory entry it adds is made durable:
/// each new directory is created, then its PARENT is fsynced (the parent holds the new entry).
/// `root` itself must exist. A `dir` outside `root` is an error.
pub fn create_dir_all_durable(root: &Path, dir: &Path) -> io::Result<()> {
    let rel = dir
        .strip_prefix(root)
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidInput, "directory outside its root"))?;
    let mut cur = root.to_path_buf();
    for c in rel.components() {
        cur.push(c);
        match std::fs::create_dir(&cur) {
            Ok(()) => {
                if let Some(parent) = cur.parent() {
                    fsync_dir(parent)?;
                }
            }
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
            Err(e) => return Err(e),
        }
    }
    Ok(())
}

/// Free and total bytes of the filesystem holding `path` (unprivileged view).
pub fn space(path: &Path) -> io::Result<(u64, u64)> {
    let v = rustix::fs::statvfs(path).map_err(io::Error::from)?;
    let frsize = if v.f_frsize == 0 {
        v.f_bsize
    } else {
        v.f_frsize
    };
    Ok((
        v.f_bavail.saturating_mul(frsize),
        v.f_blocks.saturating_mul(frsize),
    ))
}

/// What a volume can do, found by trying in `<dir>` (a scratch directory on that volume).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct VolumeCaps {
    /// `rename_noreplace` works. Without it a commit could clobber a file nobody tracks: the
    /// server refuses to start.
    pub noreplace: bool,
    /// Versions are reflinks (cheap). Otherwise they are full copies.
    pub reflink: bool,
}

/// Probe `dir` (created if missing; the probe files are removed).
pub fn probe(dir: &Path) -> io::Result<VolumeCaps> {
    std::fs::create_dir_all(dir)?;
    let tag = format!("probe-{}-{}", std::process::id(), crate::time::now_ns());
    let (a, b, c) = (
        dir.join(format!("{tag}.a")),
        dir.join(format!("{tag}.b")),
        dir.join(format!("{tag}.c")),
    );
    std::fs::write(&a, b"probe")?;
    std::fs::write(&c, b"other")?;
    let noreplace = match rename_noreplace(&a, &b) {
        Ok(()) => rename_noreplace(&c, &b).is_err_and(|e| e.kind() == io::ErrorKind::AlreadyExists),
        Err(_) => false,
    };
    let _ = std::fs::remove_file(&b);
    let src = if a.exists() { a.clone() } else { b.clone() };
    let reflink = std::fs::write(&src, b"probe")
        .and_then(|()| {
            let d = std::fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(c.with_extension("clone"))?;
            let s = File::open(&src)?;
            Ok(ficlone(&d, &s).is_ok())
        })
        .unwrap_or(false);
    for p in [&a, &b, &c, &c.with_extension("clone")] {
        let _ = std::fs::remove_file(p);
    }
    Ok(VolumeCaps { noreplace, reflink })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn probe_and_clone_on_a_scratch_dir() {
        let d = crate::testutil::tmpdir("fsops");
        let caps = probe(&d).unwrap();
        assert!(
            caps.noreplace,
            "the test filesystem must support RENAME_NOREPLACE"
        );
        let (s, t) = (d.join("s"), d.join("t"));
        std::fs::write(&s, b"hello").unwrap();
        let kind = reflink_or_copy(&s, &t).unwrap();
        assert!(matches!(kind, CloneKind::Reflink | CloneKind::Copy));
        assert_eq!(std::fs::read(&t).unwrap(), b"hello");
        // an in-place write to the source never reaches the clone (independent inode)
        std::fs::write(&s, b"HELLO!").unwrap();
        assert_eq!(std::fs::read(&t).unwrap(), b"hello");
        assert!(rename_noreplace(&s, &t).is_err());
        assert!(space(&d).unwrap().0 > 0);
    }
}
