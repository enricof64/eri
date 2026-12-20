// SPDX-License-Identifier: MPL-2.0
//! The isolation boundary (spec 992.5): every path is resolved by ONE `openat2` from an approved root
//! descriptor with `RESOLVE_BENEATH | NO_SYMLINKS | NO_MAGICLINKS | NO_XDEV`. A path string is never kept
//! between calls, so a directory swapped for a symlink after a listing makes the next open fail (`ELOOP`)
//! instead of following it. Nothing in this file writes: no call here takes a write flag.

use rustix::fs::{
    AtFlags, Dir, FileType, Mode, OFlags, ResolveFlags, Stat, fstat, openat2, statat,
};
use rustix::io::Errno;
use std::ffi::CString;
use std::fs::File;
use std::os::fd::OwnedFd;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

pub const MAX_DEPTH: usize = 64;
pub const MAX_COMPONENT: usize = 255;
pub const MAX_PATH: usize = 4096;

/// What the kernel must enforce on every component of every open.
pub fn resolve_flags() -> ResolveFlags {
    ResolveFlags::BENEATH
        | ResolveFlags::NO_SYMLINKS
        | ResolveFlags::NO_MAGICLINKS
        | ResolveFlags::NO_XDEV
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FsErr {
    /// The path is not acceptable before any syscall (`..`, NUL, too long).
    BadPath,
    NotFound,
    /// The kernel refused (permissions): the helper never widens its own rights.
    Denied,
    /// A symlink was met (`ELOOP` under `NO_SYMLINKS`).
    Symlink,
    /// A mount point or another filesystem (`EXDEV` under `NO_XDEV`).
    Mount,
    NotDir,
    NotRegular,
    TooManyOpen,
    Other(i32),
}

impl FsErr {
    pub fn from_errno(e: Errno) -> FsErr {
        match e {
            Errno::NOENT => FsErr::NotFound,
            Errno::ACCESS | Errno::PERM => FsErr::Denied,
            Errno::LOOP => FsErr::Symlink,
            Errno::XDEV => FsErr::Mount,
            Errno::NOTDIR => FsErr::NotDir,
            Errno::MFILE | Errno::NFILE => FsErr::TooManyOpen,
            // a path that is too long or an unknown name is not a different answer from "no such file"
            Errno::NAMETOOLONG => FsErr::BadPath,
            o => FsErr::Other(o.raw_os_error()),
        }
    }
}

/// An approved root: its descriptor (opened once at start) and its device.
pub struct RootFd {
    pub fd: OwnedFd,
    pub dev: u64,
    pub readonly: bool,
}

fn num<T: TryInto<u64>>(v: T) -> u64 {
    v.try_into().unwrap_or(0)
}

impl RootFd {
    pub fn open(path: &Path) -> std::io::Result<RootFd> {
        let fd = rustix::fs::open(
            path,
            OFlags::RDONLY
                | OFlags::DIRECTORY
                | OFlags::NOFOLLOW
                | OFlags::CLOEXEC
                | OFlags::NOCTTY,
            Mode::empty(),
        )?;
        let st = fstat(&fd)?;
        let vfs = rustix::fs::fstatvfs(&fd)?;
        let readonly = vfs.f_flag.contains(rustix::fs::StatVfsMountFlags::RDONLY);
        Ok(RootFd {
            fd,
            dev: num(st.st_dev),
            readonly,
        })
    }

    pub fn try_clone(&self) -> std::io::Result<RootFd> {
        Ok(RootFd {
            fd: self.fd.try_clone()?,
            dev: self.dev,
            readonly: self.readonly,
        })
    }

    /// Fail closed at start: the kernel must have `openat2` (Linux 5.6) and honour our flags.
    pub fn probe_openat2(&self) -> Result<(), String> {
        openat2(
            &self.fd,
            ".",
            OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
            Mode::empty(),
            resolve_flags(),
        )
        .map(|_| ())
        .map_err(|e| {
            format!("openat2 is not usable here ({e}); refusing to fall back to string paths")
        })
    }
}

/// Split a request path into safe components (spec 992.5): nothing is resolved here, this only refuses what must
/// never reach a syscall. A leading or trailing or doubled `/` is tolerated (the UI sends `a/b/`).
pub fn parse_rel(path: &str) -> Result<Vec<&str>, FsErr> {
    if path.len() > MAX_PATH || path.contains('\0') {
        return Err(FsErr::BadPath);
    }
    let mut out = Vec::new();
    for c in path.split('/') {
        if c.is_empty() {
            continue;
        }
        if c == "." || c == ".." || c.len() > MAX_COMPONENT {
            return Err(FsErr::BadPath);
        }
        out.push(c);
    }
    if out.len() > MAX_DEPTH {
        return Err(FsErr::BadPath);
    }
    Ok(out)
}

fn rel_string(comps: &[&str]) -> String {
    if comps.is_empty() {
        ".".to_owned()
    } else {
        comps.join("/")
    }
}

/// Open a directory below the root.
pub fn open_dir(root: &RootFd, comps: &[&str]) -> Result<OwnedFd, FsErr> {
    openat2(
        &root.fd,
        rel_string(comps),
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC | OFlags::NOCTTY,
        Mode::empty(),
        resolve_flags(),
    )
    .map_err(FsErr::from_errno)
}

/// Open a REGULAR file below the root. `O_NONBLOCK` so a FIFO that won, in a race, the swap of a file
/// never blocks us; the `fstat` after the open decides, and anything but a regular file is closed unread.
pub fn open_file(root: &RootFd, comps: &[&str]) -> Result<File, FsErr> {
    if comps.is_empty() {
        return Err(FsErr::NotRegular);
    }
    let fd = openat2(
        &root.fd,
        rel_string(comps),
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::NOCTTY | OFlags::CLOEXEC,
        Mode::empty(),
        resolve_flags(),
    )
    .map_err(FsErr::from_errno)?;
    let st = fstat(&fd).map_err(FsErr::from_errno)?;
    if FileType::from_raw_mode(st.st_mode) != FileType::RegularFile {
        return Err(FsErr::NotRegular);
    }
    Ok(File::from(fd))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    File,
    Dir,
    Symlink,
    Fifo,
    Socket,
    CharDevice,
    BlockDevice,
    /// A directory on another device than its root: never entered.
    Mount,
    Unknown,
}

impl Kind {
    pub fn as_str(self) -> &'static str {
        match self {
            Kind::File => "file",
            Kind::Dir => "dir",
            Kind::Symlink => "symlink",
            Kind::Fifo => "fifo",
            Kind::Socket => "socket",
            Kind::CharDevice => "chardev",
            Kind::BlockDevice => "blockdev",
            Kind::Mount => "mount",
            Kind::Unknown => "unknown",
        }
    }
}

#[derive(Debug, Clone)]
pub struct Meta {
    pub kind: Kind,
    pub size: u64,
    pub allocated: u64,
    pub mtime: i64,
    pub mode: u32,
    pub uid: u32,
    pub gid: u32,
    pub nlink: u64,
}

pub fn meta_of(st: &Stat, root_dev: u64) -> Meta {
    let kind = match FileType::from_raw_mode(st.st_mode) {
        FileType::RegularFile => Kind::File,
        FileType::Directory => {
            if num(st.st_dev) == root_dev {
                Kind::Dir
            } else {
                Kind::Mount
            }
        }
        FileType::Symlink => Kind::Symlink,
        FileType::Fifo => Kind::Fifo,
        FileType::Socket => Kind::Socket,
        FileType::CharacterDevice => Kind::CharDevice,
        FileType::BlockDevice => Kind::BlockDevice,
        FileType::Unknown => Kind::Unknown,
    };
    Meta {
        kind,
        size: num(st.st_size),
        allocated: num(st.st_blocks).saturating_mul(512),
        mtime: st.st_mtime,
        mode: st.st_mode & 0o7777,
        uid: st.st_uid,
        gid: st.st_gid,
        nlink: num(st.st_nlink),
    }
}

/// The metadata of `comps` below the root (the root itself when empty). Never follows a symlink: the
/// last component is `lstat`ed from its already resolved parent directory.
pub fn stat_path(root: &RootFd, comps: &[&str]) -> Result<Meta, FsErr> {
    let Some((name, parent)) = comps.split_last() else {
        let st = fstat(&root.fd).map_err(FsErr::from_errno)?;
        return Ok(meta_of(&st, root.dev));
    };
    let dir = open_dir(root, parent)?;
    let cname = CString::new(*name).map_err(|_| FsErr::BadPath)?;
    let st =
        statat(&dir, cname.as_c_str(), AtFlags::SYMLINK_NOFOLLOW).map_err(FsErr::from_errno)?;
    Ok(meta_of(&st, root.dev))
}

#[derive(Debug, Clone)]
pub struct Entry {
    /// Lossy for a name that is not UTF-8.
    pub name: String,
    pub unaddressable: bool,
    pub meta: Option<Meta>,
    /// Set when the entry could not be `lstat`ed (`denied`, ...).
    pub error: Option<FsErr>,
}

#[derive(Debug, Default)]
pub struct Page {
    pub entries: Vec<Entry>,
    /// The cursor for the next page (the last name returned), when there is one.
    pub next: Option<String>,
    /// The directory has more entries than `dir_max_entries`: what is listed is the first part only.
    pub scan_truncated: bool,
    pub total_seen: usize,
}

/// One page of a directory: names are read (not stat-ed), filtered by `keep`, sorted bytewise, cut after the cursor;
/// only the page's entries are `lstat`ed, so a huge directory costs names, not inodes.
pub fn list_dir(
    root: &RootFd,
    comps: &[&str],
    after: Option<&str>,
    limit: usize,
    scan_cap: usize,
    keep: &dyn Fn(&str) -> bool,
) -> Result<Page, FsErr> {
    let dirfd = open_dir(root, comps)?;
    let dir = Dir::read_from(&dirfd).map_err(FsErr::from_errno)?;
    let mut names: Vec<Vec<u8>> = Vec::new();
    let mut page = Page::default();
    for ent in dir {
        let ent = ent.map_err(FsErr::from_errno)?;
        let n = ent.file_name().to_bytes();
        if n == b"." || n == b".." {
            continue;
        }
        page.total_seen += 1;
        if page.total_seen > scan_cap {
            page.scan_truncated = true;
            break;
        }
        let lossy = String::from_utf8_lossy(n);
        if keep(&lossy) {
            names.push(n.to_vec());
        }
    }
    names.sort_unstable();
    let start = after.map_or(0, |a| {
        names.partition_point(|n| n.as_slice() <= a.as_bytes())
    });
    let rest = &names[start.min(names.len())..];
    let take = rest.len().min(limit);
    for n in &rest[..take] {
        let name = String::from_utf8_lossy(n).into_owned();
        let unaddressable = std::str::from_utf8(n).is_err();
        let (meta, error) = match CString::new(n.clone()) {
            Ok(c) => match statat(&dirfd, c.as_c_str(), AtFlags::SYMLINK_NOFOLLOW) {
                Ok(st) => (Some(meta_of(&st, root.dev)), None),
                Err(e) => (None, Some(FsErr::from_errno(e))),
            },
            Err(_) => (None, Some(FsErr::BadPath)),
        };
        page.entries.push(Entry {
            name,
            unaddressable,
            meta,
            error,
        });
    }
    if rest.len() > take {
        page.next = page
            .entries
            .last()
            .filter(|e| !e.unaddressable)
            .map(|e| e.name.clone());
    }
    Ok(page)
}

// ---- size walk ----------------------------------------------------------------------------------

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct WalkTotals {
    pub files: u64,
    pub dirs: u64,
    pub bytes: u64,
    pub allocated: u64,
    /// Directories skipped by policy (`deny`).
    pub skipped: u64,
    /// Mount points and other devices: not entered.
    pub mounts: u64,
    pub errors: u64,
    pub entries: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WalkEnd {
    Complete,
    /// Stopped at the entry cap or the time cap: the totals are a lower bound.
    Partial,
    Cancelled,
}

pub struct WalkOpts<'a> {
    pub max_entries: u64,
    pub deadline: Instant,
    pub cancel: &'a AtomicBool,
    /// True when the directory at this relative path must not be entered (policy `deny`).
    pub skip_dir: &'a dyn Fn(&[&str]) -> bool,
}

struct Frame {
    fd: OwnedFd,
    dir: Dir,
    path: Vec<String>,
}

/// Total size below `comps`: depth-first with at most `MAX_DEPTH` open directories, never crossing a device,
/// never following a symlink, stopping at the caps. Reads names and inodes only (no file content).
pub fn walk_size(
    root: &RootFd,
    comps: &[&str],
    o: &WalkOpts<'_>,
) -> Result<(WalkTotals, WalkEnd), FsErr> {
    let mut t = WalkTotals::default();
    let first = open_dir(root, comps)?;
    let dir = Dir::read_from(&first).map_err(FsErr::from_errno)?;
    t.dirs += 1;
    let mut stack = vec![Frame {
        fd: first,
        dir,
        path: comps.iter().map(|c| (*c).to_owned()).collect(),
    }];
    let mut tick = 0_u32;
    loop {
        let depth = stack.len();
        let Some(top) = stack.last_mut() else { break };
        tick = tick.wrapping_add(1);
        if tick.is_multiple_of(256) {
            if o.cancel.load(Ordering::Relaxed) {
                return Ok((t, WalkEnd::Cancelled));
            }
            if Instant::now() >= o.deadline {
                return Ok((t, WalkEnd::Partial));
            }
        }
        let Some(ent) = top.dir.next() else {
            stack.pop();
            continue;
        };
        let Ok(ent) = ent else {
            t.errors += 1;
            continue;
        };
        let n = ent.file_name().to_bytes();
        if n == b"." || n == b".." {
            continue;
        }
        t.entries += 1;
        if t.entries > o.max_entries {
            return Ok((t, WalkEnd::Partial));
        }
        let cname = ent.file_name().to_owned();
        let Ok(st) = statat(&top.fd, cname.as_c_str(), AtFlags::SYMLINK_NOFOLLOW) else {
            t.errors += 1;
            continue;
        };
        let m = meta_of(&st, root.dev);
        match m.kind {
            Kind::File => {
                t.files += 1;
                t.bytes = t.bytes.saturating_add(m.size);
                t.allocated = t.allocated.saturating_add(m.allocated);
            }
            Kind::Dir => {
                let Ok(name) = std::str::from_utf8(n) else {
                    t.errors += 1;
                    continue;
                };
                let mut child_path = top.path.clone();
                child_path.push(name.to_owned());
                let refs: Vec<&str> = child_path.iter().map(String::as_str).collect();
                if (o.skip_dir)(&refs) {
                    t.skipped += 1;
                    continue;
                }
                if depth >= MAX_DEPTH {
                    t.errors += 1;
                    continue;
                }
                let opened = openat2(
                    &top.fd,
                    cname.as_c_str(),
                    OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC | OFlags::NOCTTY,
                    Mode::empty(),
                    resolve_flags(),
                );
                match opened.and_then(|fd| Dir::read_from(&fd).map(|d| (fd, d))) {
                    Ok((fd, dir)) => {
                        t.dirs += 1;
                        stack.push(Frame {
                            fd,
                            dir,
                            path: child_path,
                        });
                    }
                    Err(Errno::XDEV) => t.mounts += 1,
                    Err(_) => t.errors += 1,
                }
            }
            Kind::Mount => t.mounts += 1,
            // symlinks, fifos, sockets, devices: counted nowhere, never opened
            _ => {}
        }
    }
    Ok((t, WalkEnd::Complete))
}
