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
    reflink_or_copy_file(&File::open(src)?, dst)
}

/// Open `rel` (validated components, no `/`) under the directory `root` for reading, **without following a symlink anywhere on the
/// way**: each component is opened relative to the previous directory with `O_NOFOLLOW`, so a link planted in the tree (or swapped in
/// after a check) is refused instead of followed, and the file that is opened is the one that is later read. The result is a
/// descriptor of a regular file (checked with `fstat` on the descriptor itself, so there is no window between check and use).
pub fn open_regular_beneath(root: &Path, rel: &[String]) -> io::Result<File> {
    use rustix::fs::{Mode, OFlags, openat};
    let Some((last, dirs)) = rel.split_last() else {
        return Err(io::Error::other("empty path"));
    };
    let base = OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::CLOEXEC;
    let mut cur: std::os::fd::OwnedFd = rustix::fs::open(
        root,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
    )?;
    for c in dirs {
        if c.is_empty() || c == "." || c == ".." || c.contains('/') || c.contains('\0') {
            return Err(io::Error::other("bad path component"));
        }
        cur = openat(&cur, c.as_str(), base | OFlags::DIRECTORY, Mode::empty())?;
    }
    if last.is_empty() || last == "." || last == ".." || last.contains('/') || last.contains('\0') {
        return Err(io::Error::other("bad path component"));
    }
    // NONBLOCK: opening a FIFO planted in the tree must not hang the server
    let fd = openat(&cur, last.as_str(), base | OFlags::NONBLOCK, Mode::empty())?;
    let f = File::from(fd);
    if !f.metadata()?.is_file() {
        return Err(io::Error::other("not a regular file"));
    }
    Ok(f)
}

/// [`open_regular_beneath`] for a path that `Store::phys` built (`root` + validated components): the part under `root` is
/// split into components and opened without following a link. A path that is not under `root` is refused.
pub fn open_under(root: &Path, path: &Path) -> io::Result<File> {
    let rest = path
        .strip_prefix(root)
        .map_err(|_| io::Error::other("path outside the root"))?;
    let mut rel = Vec::new();
    for c in rest.components() {
        match c {
            std::path::Component::Normal(n) => rel.push(
                n.to_str()
                    .ok_or_else(|| io::Error::other("bad path component"))?
                    .to_owned(),
            ),
            _ => return Err(io::Error::other("bad path component")),
        }
    }
    open_regular_beneath(root, &rel)
}

/// Like [`reflink_or_copy`], from a file that is already open (so the caller has checked THAT file).
pub fn reflink_or_copy_file(s: &File, dst: &Path) -> io::Result<CloneKind> {
    let d = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(dst)?;
    match ficlone(&d, s) {
        Ok(()) => {
            d.sync_all()?;
            Ok(CloneKind::Reflink)
        }
        Err(e) if is_unsupported(e) => {
            drop(d);
            let mut s = s;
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

/// The directory that holds `path` (every component but the last) opened under `root` without following a link, and the last
/// component. A path that is not under `root`, or has a component that is not a plain name, is refused.
fn parent_beneath(
    root: &Path,
    path: &Path,
) -> io::Result<(std::os::fd::OwnedFd, std::ffi::OsString)> {
    use rustix::fs::{Mode, OFlags, openat};
    let rest = path
        .strip_prefix(root)
        .map_err(|_| io::Error::other("path outside the root"))?;
    let mut names = Vec::new();
    for c in rest.components() {
        match c {
            std::path::Component::Normal(n) => names.push(n.to_owned()),
            _ => return Err(io::Error::other("bad path component")),
        }
    }
    let Some(last) = names.pop() else {
        return Err(io::Error::other("empty path"));
    };
    let mut cur: std::os::fd::OwnedFd = rustix::fs::open(
        root,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
    )?;
    for n in &names {
        cur = openat(
            &cur,
            n.as_os_str(),
            OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::DIRECTORY | OFlags::CLOEXEC,
            Mode::empty(),
        )?;
    }
    Ok((cur, last))
}

/// The directory that holds `path` and its name: opened one component at a time under `root` when there is one, or as it is (a path of
/// the server's own, like its staging and trash folders).
fn parent_of(
    root: Option<&Path>,
    path: &Path,
) -> io::Result<(std::os::fd::OwnedFd, std::ffi::OsString)> {
    use rustix::fs::{Mode, OFlags};
    match root {
        Some(r) => parent_beneath(r, path),
        None => {
            let name = path
                .file_name()
                .ok_or_else(|| io::Error::other("bad path"))?
                .to_owned();
            let dir = path.parent().ok_or_else(|| io::Error::other("bad path"))?;
            let fd = rustix::fs::open(
                dir,
                OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
                Mode::empty(),
            )?;
            Ok((fd, name))
        }
    }
}

/// `rename` from `from` to `to`. A side that has a root (the user's tree) has its directories opened one by one with `O_NOFOLLOW`: a link
/// planted in the tree (a directory replaced by a link to somewhere else) makes the rename fail instead of landing outside. A side
/// without one is a path of the server's own. `noreplace`: never replace an existing target (`EEXIST`).
pub fn rename_beneath(
    from_root: Option<&Path>,
    from: &Path,
    to_root: Option<&Path>,
    to: &Path,
    noreplace: bool,
) -> io::Result<()> {
    let (fd, fname) = parent_of(from_root, from)?;
    let (td, tname) = parent_of(to_root, to)?;
    let flags = if noreplace {
        RenameFlags::NOREPLACE
    } else {
        RenameFlags::empty()
    };
    renameat_with(&fd, fname.as_os_str(), &td, tname.as_os_str(), flags).map_err(io::Error::from)
}

/// `rename_noreplace` where both ends are under `root`, without following a link on the way.
pub fn rename_noreplace_beneath(root: &Path, from: &Path, to: &Path) -> io::Result<()> {
    rename_beneath(Some(root), from, Some(root), to, true)
}

/// Make ONE directory `path` under `root` (its parent must exist; no link on the way is followed) and make the entry durable.
pub fn mkdir_beneath(root: &Path, path: &Path) -> io::Result<()> {
    use rustix::fs::{Mode, mkdirat};
    let (fd, name) = parent_beneath(root, path)?;
    mkdirat(&fd, name.as_os_str(), Mode::from_raw_mode(0o777)).map_err(io::Error::from)?;
    File::from(fd).sync_all()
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
/// `root` itself must exist. A `dir` outside `root` is an error. Every directory is made and entered with `mkdirat` /
/// `openat(O_NOFOLLOW)` from the one before, so a link planted on the way is refused instead of followed.
pub fn create_dir_all_durable(root: &Path, dir: &Path) -> io::Result<()> {
    use rustix::fs::{Mode, OFlags, mkdirat, openat};
    let rel = dir
        .strip_prefix(root)
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidInput, "directory outside its root"))?;
    let mut cur: std::os::fd::OwnedFd = rustix::fs::open(
        root,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
    )?;
    for c in rel.components() {
        let std::path::Component::Normal(n) = c else {
            return Err(io::Error::other("bad path component"));
        };
        match mkdirat(&cur, n, Mode::from_raw_mode(0o777)) {
            Ok(()) => File::from(cur.try_clone()?).sync_all()?,
            Err(Errno::EXIST) => {}
            Err(e) => return Err(e.into()),
        }
        cur = openat(
            &cur,
            n,
            OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::DIRECTORY | OFlags::CLOEXEC,
            Mode::empty(),
        )?;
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
    fn open_under_follows_no_link_and_a_swap_after_the_open_changes_nothing() {
        let d = crate::testutil::tmpdir("fsops-under");
        let root = d.join("root");
        std::fs::create_dir_all(root.join("dir")).unwrap();
        std::fs::create_dir_all(d.join("outside")).unwrap();
        std::fs::write(root.join("dir/f.txt"), b"in").unwrap();
        std::fs::write(d.join("outside/f.txt"), b"out").unwrap();
        let read = |mut f: File| {
            let mut s = String::new();
            io::Read::read_to_string(&mut f, &mut s).unwrap();
            s
        };
        let p = root.join("dir/f.txt");
        // opened first, swapped for a link afterwards: the descriptor still reads the original file
        let f = open_under(&root, &p).unwrap();
        std::fs::remove_file(&p).unwrap();
        std::os::unix::fs::symlink(d.join("outside/f.txt"), &p).unwrap();
        assert_eq!(read(f), "in");
        // opened after the swap: refused, the target is never read
        assert!(open_under(&root, &p).is_err());
        // a directory on the way swapped for a link
        std::fs::remove_file(&p).unwrap();
        std::fs::write(&p, b"in").unwrap();
        std::fs::rename(root.join("dir"), d.join("moved")).unwrap();
        std::os::unix::fs::symlink(d.join("outside"), root.join("dir")).unwrap();
        assert!(open_under(&root, &p).is_err());
        // a path outside the root or with `..`
        assert!(open_under(&root, &d.join("outside/f.txt")).is_err());
        assert!(open_under(&root, &root.join("dir/../x")).is_err());
    }

    #[test]
    fn open_beneath_refuses_links_on_the_way_and_odd_files() {
        let d = crate::testutil::tmpdir("fsops-beneath");
        let rel = |p: &str| p.split('/').map(str::to_owned).collect::<Vec<_>>();
        std::fs::create_dir_all(d.join("root/a/b")).unwrap();
        std::fs::create_dir_all(d.join("outside")).unwrap();
        std::fs::write(d.join("root/a/b/f.txt"), b"in").unwrap();
        std::fs::write(d.join("outside/f.txt"), b"out").unwrap();
        let root = d.join("root");
        let read = |p: &str| -> io::Result<String> {
            let mut s = String::new();
            io::Read::read_to_string(&mut open_regular_beneath(&root, &rel(p))?, &mut s)?;
            Ok(s)
        };
        assert_eq!(read("a/b/f.txt").unwrap(), "in");
        // a link as the last component, and as a directory on the way
        std::os::unix::fs::symlink(d.join("outside/f.txt"), root.join("a/l.txt")).unwrap();
        assert!(read("a/l.txt").is_err());
        std::os::unix::fs::symlink(d.join("outside"), root.join("a/dl")).unwrap();
        assert!(
            read("a/dl/f.txt").is_err(),
            "a link on the way is not followed"
        );
        // a directory, a fifo (must not hang), `..`, an empty path
        assert!(read("a/b").is_err());
        rustix::fs::mknodat(
            rustix::fs::CWD,
            root.join("a/fifo"),
            rustix::fs::FileType::Fifo,
            rustix::fs::Mode::from_raw_mode(0o600),
            0,
        )
        .unwrap();
        assert!(read("a/fifo").is_err());
        assert!(read("a/../../outside/f.txt").is_err());
        assert!(open_regular_beneath(&root, &[]).is_err());
    }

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

    #[test]
    fn the_write_side_refuses_a_link_planted_on_the_way() {
        let d = crate::testutil::tmpdir("fsops-write");
        let root = d.join("root");
        std::fs::create_dir_all(root.join("a/b")).unwrap();
        std::fs::create_dir_all(d.join("outside")).unwrap();
        std::fs::write(root.join("a/b/f.txt"), b"in").unwrap();
        // the ordinary cases still work: mkdir, nested durable mkdir, a rename without and with replacing
        mkdir_beneath(&root, &root.join("a/new")).unwrap();
        assert!(
            mkdir_beneath(&root, &root.join("a/new")).is_err(),
            "it exists"
        );
        create_dir_all_durable(&root, &root.join("a/x/y/z")).unwrap();
        create_dir_all_durable(&root, &root.join("a/x/y/z")).unwrap();
        rename_noreplace_beneath(&root, &root.join("a/b/f.txt"), &root.join("a/x/f.txt")).unwrap();
        std::fs::write(root.join("a/g.txt"), b"g").unwrap();
        let e = rename_noreplace_beneath(&root, &root.join("a/g.txt"), &root.join("a/x/f.txt"))
            .unwrap_err();
        assert_eq!(e.kind(), io::ErrorKind::AlreadyExists);
        rename_beneath(
            Some(&root),
            &root.join("a/g.txt"),
            Some(&root),
            &root.join("a/x/f.txt"),
            false,
        )
        .unwrap();
        assert_eq!(std::fs::read(root.join("a/x/f.txt")).unwrap(), b"g");
        // a directory of the tree replaced by a link to somewhere else: nothing is made, moved or created through it
        std::fs::remove_dir_all(root.join("a/x")).unwrap();
        std::os::unix::fs::symlink(d.join("outside"), root.join("a/x")).unwrap();
        std::fs::write(root.join("a/h.txt"), b"h").unwrap();
        assert!(
            rename_noreplace_beneath(&root, &root.join("a/h.txt"), &root.join("a/x/h.txt"))
                .is_err()
        );
        assert!(
            rename_noreplace_beneath(&root, &root.join("a/x/h.txt"), &root.join("a/h2.txt"))
                .is_err()
        );
        assert!(mkdir_beneath(&root, &root.join("a/x/sub")).is_err());
        assert!(create_dir_all_durable(&root, &root.join("a/x/p/q")).is_err());
        assert_eq!(
            std::fs::read_dir(d.join("outside")).unwrap().count(),
            0,
            "nothing landed outside"
        );
        assert!(root.join("a/h.txt").exists());
        // outside the root, and `..`
        assert!(
            rename_noreplace_beneath(&root, &root.join("a/h.txt"), &d.join("outside/h.txt"))
                .is_err()
        );
        assert!(
            rename_noreplace_beneath(&root, &root.join("a/h.txt"), &root.join("a/../h.txt"))
                .is_err()
        );
    }
}
