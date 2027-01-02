// SPDX-License-Identifier: MPL-2.0
//! A real directory as the folder being synced.
//!
//! * the sentinel `.eri-root` must exist, or `scan` says `RootMissing` and the engine does nothing
//!   (an unmounted volume, a moved or emptied folder never turns into deletions);
//! * new content is written to `name.eri-part` next to its destination, hashed while it is written,
//!   fsynced, and installed with one atomic `rename`; whatever it replaces is first hard-linked into
//!   the sync trash (`.eri-sync/trash`), so a download never destroys a local byte;
//! * `trash` moves into the same trash; nothing here ever unlinks user content;
//! * a file is read only when it has settled: its mtime is older than `settle_secs` AND (size, mtime, inode) are the same as
//!   the last time a scan saw it, in this process or an earlier one (`.eri-sync/seen.json`), so a download that stalls, or a
//!   file copied in with an old preserved mtime that is still growing, is not read half-written;
//! * names that match the ignore rules are listed (so the planner can tell an ignored file from a deleted one) but never
//!   hashed;
//! * a periodic scan is the truth; file system events (FSEvents, inotify) are only ever a hint that a
//!   scan is due and are not used here at all;
//! * what the scan sees and cannot read (a permission refused, an I/O error, a listing cut short, a symlink, a pipe or a
//!   socket, a name that is not UTF-8, a placeholder of a cloud provider) is reported as an unreadable entry, never left
//!   out: an entry left out would look deleted;
//! * symlinks are never followed below the folder: every path is opened one component at a time from the folder with
//!   `O_NOFOLLOW` (`openat`), and every write (`mkdir`, a staged download, a rename, the trash) goes through the
//!   descriptor of its parent folder, so a link that stands where a folder was never makes a write land outside.

use eri_sync_core::ignore::IgnoreRules;
use eri_sync_core::names::is_hidden;
use eri_sync_core::transport::{FResult, FsErr, LocalFs, Staged};
use eri_sync_core::types::{Hash, LocalEntry, Unreadable};
use rustix::fs::{AtFlags, CWD, Dir, FileType, Mode, OFlags, Stat};
use rustix::io::Errno;
use std::collections::{BTreeMap, BTreeSet};
use std::ffi::CStr;
use std::fs::{self, File};
use std::io::{Read, Write};
use std::os::fd::OwnedFd;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

pub const SENTINEL: &str = ".eri-root";
pub const AREA: &str = ".eri-sync";
/// The identity record of a folder whose state lives outside it (`[volume, inode]`).
pub const IDENTITY: &str = "identity.json";

/// Record which folder `area` belongs to. Called when a folder is set up (`init`) and when a person says "this is the folder
/// again" (`rebind`): a folder that was deleted and made again, or a volume mounted under the same name, is another folder
/// until then, and the sync does nothing (`root_missing`) instead of deleting or re-uploading on a guess.
pub fn write_identity(root: &Path, area: &Path) -> Result<(), String> {
    let md = fs::metadata(root).map_err(|e| format!("{}: {e}", root.display()))?;
    if !md.is_dir() {
        return Err(format!("{} is not a folder", root.display()));
    }
    fs::create_dir_all(area).map_err(|e| e.to_string())?;
    let p = area.join(IDENTITY);
    let tmp = p.with_extension("json.tmp");
    fs::write(&tmp, format!("[{},{}]\n", md.dev(), md.ino())).map_err(|e| e.to_string())?;
    fs::rename(tmp, p).map_err(|e| e.to_string())
}
/// How long a file must have been quiet before it is read (see the module comment).
pub const DEFAULT_SETTLE_SECS: i64 = 10;

/// What a scan saw of a file: (size, mtime in ns, inode).
type Seen = (u64, i64, u64);

/// How a folder is held (see [`DirFs::held_state`]).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum HeldState {
    NotHeld,
    /// A volume is mounted there right now: releasing would change nothing (it is never synced into).
    MountedNow,
    Held(Unreadable),
}

/// The version of `Held` this scanner writes. A state without it was scanned by a client that did not know mount points.
const HELD_V: u32 = 2;

/// Folders the scan holds whatever they contain (`.eri-sync/mounts.json`), until a person releases them (`eri-sync release`).
#[derive(Clone, Default, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
struct Held {
    #[serde(default)]
    v: u32,
    /// Folders seen on another volume than the root (path -> the volume's device): a placeholder left by an unmount, with
    /// or without content of its own, is never taken for the volume's content.
    #[serde(default)]
    mounts: BTreeMap<String, u64>,
    /// Folders found emptied of everything they held by the first scan after an older client (a volume unmounted before
    /// the upgrade looks like that): path -> some of the files it held. Cleared when one of those files is back.
    #[serde(default)]
    suspect: BTreeMap<String, Vec<String>>,
}

pub struct DirFs {
    pub root: PathBuf,
    /// Where the sync keeps its own files (state, trash, uploads, observations). By default `<root>/.eri-sync`.
    area: PathBuf,
    /// The state lives outside the folder: the folder is recognised by its identity record (`identity.json`: volume and
    /// inode) in the area instead of a sentinel file inside it, so nothing of ours sits among the user's files.
    external: bool,
    /// A file whose mtime is newer than this many seconds is "still being written": not read yet.
    pub settle_secs: i64,
    /// Names the sync never reads, uploads or deletes.
    pub ignore: IgnoreRules,
    /// What the previous scan saw (loaded from `.eri-sync/seen.json` by the first one).
    seen: Option<BTreeMap<String, Seen>>,
    /// Files the engine installed itself, as they were then (also across processes: `.eri-sync/seen.json`): not "being
    /// written" by anybody else, so a download is not waited for as if somebody were still writing it.
    own: BTreeSet<Seen>,
    /// `own` as last saved.
    own_saved: BTreeSet<Seen>,
    /// (path, size, mtime_ns, inode) -> hash, so a rescan of 10,000 unchanged files reads none of them.
    cache: BTreeMap<String, (u64, i64, u64, Hash)>,
    trash_n: u64,
    /// Folders held because of what they were (`.eri-sync/mounts.json`), as last saved.
    held: Option<Held>,
}

pub fn map_io(e: &std::io::Error) -> FsErr {
    match e.raw_os_error() {
        Some(28 | 122) => FsErr::NoSpace, // ENOSPC, EDQUOT
        Some(2) => FsErr::NotFound,
        Some(17) => FsErr::Exists,
        Some(39) => FsErr::NotEmpty,
        _ => FsErr::Io(e.to_string()),
    }
}

/// A system call below the folder failed. A link (or a file) met where a folder was expected, or a link at the final name
/// of an open that does not follow links, is "not what the operation expected": re-scan and re-plan.
fn map_errno(e: Errno) -> FsErr {
    match e {
        Errno::LOOP | Errno::NOTDIR => FsErr::Changed,
        e => map_io(&std::io::Error::from(e)),
    }
}

/// Why an entry could not be read, from the error that stopped the read.
pub fn why_unreadable(e: &std::io::Error) -> Unreadable {
    match e.raw_os_error().map(Errno::from_raw_os_error) {
        Some(Errno::ACCESS | Errno::PERM) => Unreadable::Permission,
        Some(Errno::LOOP) => Unreadable::Symlink,
        _ => Unreadable::Io,
    }
}

fn why_errno(e: Errno) -> Unreadable {
    why_unreadable(&std::io::Error::from(e))
}

fn now_ns() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| i64::try_from(d.as_nanos()).unwrap_or(i64::MAX))
}

pub fn hash_file(p: &Path) -> std::io::Result<Hash> {
    hash_reader(File::open(p)?)
}

fn hash_reader(mut f: impl Read) -> std::io::Result<Hash> {
    let mut h = blake3::Hasher::new();
    let mut buf = vec![0u8; 256 * 1024];
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            break;
        }
        h.update(&buf[..n]);
    }
    Ok(Hash(*h.finalize().as_bytes()))
}

/// What the scan and the applier need of an entry's own metadata (never of what a link points to).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Kind {
    File,
    Dir,
    Link,
    Special,
}

#[derive(Clone, Copy, Debug)]
struct Meta {
    kind: Kind,
    len: u64,
    mtime_ns: i64,
    ino: u64,
    dev: u64,
    /// Creation time in nanoseconds, where the system gives one (see `birth_of`); never read on Android.
    born: Option<i64>,
    /// The bytes are not on this disk (a cloud provider's placeholder): reading would fetch them, or fail offline.
    dataless: bool,
}

fn int<T: TryInto<i64>>(v: T) -> i64 {
    v.try_into().unwrap_or(0)
}

fn uint<T: TryInto<u64>>(v: T) -> u64 {
    v.try_into().unwrap_or(0)
}

impl Meta {
    fn of(st: &Stat) -> Meta {
        let kind = match FileType::from_raw_mode(st.st_mode) {
            FileType::RegularFile => Kind::File,
            FileType::Directory => Kind::Dir,
            FileType::Symlink => Kind::Link,
            _ => Kind::Special,
        };
        #[cfg(any(target_os = "macos", target_os = "ios"))]
        let dataless = st.st_flags & SF_DATALESS != 0;
        #[cfg(not(any(target_os = "macos", target_os = "ios")))]
        let dataless = false;
        Meta {
            kind,
            len: uint(st.st_size),
            mtime_ns: int(st.st_mtime)
                .saturating_mul(1_000_000_000)
                .saturating_add(int(st.st_mtime_nsec)),
            ino: uint(st.st_ino),
            dev: uint(st.st_dev),
            born: birth_of_stat(st),
            dataless,
        }
    }
    fn is_dir(&self) -> bool {
        self.kind == Kind::Dir
    }
    fn seen(&self) -> Seen {
        (self.len, self.mtime_ns, self.ino)
    }
}

/// `SF_DATALESS` of `<sys/stat.h>`: a file whose content lives elsewhere (iCloud Drive with "optimise storage").
#[cfg(any(target_os = "macos", target_os = "ios"))]
const SF_DATALESS: u32 = 0x4000_0000;

/// Creation time from the metadata already read: macOS and iOS give it with the rest.
#[cfg(any(target_os = "macos", target_os = "ios"))]
fn birth_of_stat(st: &Stat) -> Option<i64> {
    Some(
        int(st.st_birthtime)
            .saturating_mul(1_000_000_000)
            .saturating_add(int(st.st_birthtime_nsec)),
    )
}

#[cfg(not(any(target_os = "macos", target_os = "ios")))]
fn birth_of_stat(_st: &Stat) -> Option<i64> {
    None
}

/// Creation time on Linux: one more `statx` on the same folder handle and name, and only when the system says it filled the
/// field (a file system without it, or a kernel that does not know the call, gives `None`). Deliberately NOT on Android: there
/// a call the app's filter does not allow can end the process with a signal instead of returning an error, and the shared
/// storage (a FUSE layer) rarely has the field anyway. The file's bytes are the second proof there.
#[cfg(target_os = "linux")]
fn birth_of(dir: &OwnedFd, name: &str, ino: u64) -> Option<i64> {
    let x = rustix::fs::statx(
        dir,
        name,
        AtFlags::SYMLINK_NOFOLLOW,
        rustix::fs::StatxFlags::BTIME,
    )
    .ok()?;
    // (another file may have taken the name between the two calls: then the time is not this inode's)
    if x.stx_mask & rustix::fs::StatxFlags::BTIME.bits() == 0 || x.stx_ino != ino {
        return None;
    }
    Some(
        x.stx_btime
            .tv_sec
            .saturating_mul(1_000_000_000)
            .saturating_add(i64::from(x.stx_btime.tv_nsec)),
    )
}

#[cfg(not(target_os = "linux"))]
fn birth_of(_dir: &OwnedFd, _name: &str, _ino: u64) -> Option<i64> {
    None
}

fn lstat_at(dir: &OwnedFd, name: &str) -> Result<Meta, Errno> {
    let mut md =
        rustix::fs::statat(dir, name, AtFlags::SYMLINK_NOFOLLOW).map(|st| Meta::of(&st))?;
    if md.born.is_none() && matches!(md.kind, Kind::File | Kind::Dir) {
        md.born = birth_of(dir, name, md.ino);
    }
    Ok(md)
}

/// Open the file `name` of `dir` for reading, never through a link, and only if it is a regular file (`O_NONBLOCK`: a pipe
/// that won a race for the name never blocks the scan).
fn open_file_at(dir: &OwnedFd, name: &str) -> Result<File, Errno> {
    let fd = rustix::fs::openat(
        dir,
        name,
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC | OFlags::NOCTTY,
        Mode::empty(),
    )?;
    let st = rustix::fs::fstat(&fd)?;
    if FileType::from_raw_mode(st.st_mode) != FileType::RegularFile {
        return Err(Errno::LOOP);
    }
    Ok(File::from(fd))
}

fn open_dir_at(dir: &OwnedFd, name: &str) -> Result<OwnedFd, Errno> {
    rustix::fs::openat(
        dir,
        name,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::CLOEXEC,
        Mode::empty(),
    )
}

/// The names of a folder (without `.` and `..`). `Err` when the listing could not be read to its end: a partial listing
/// must never be taken for the folder's content.
fn list_at(dir: &OwnedFd) -> Result<Vec<Vec<u8>>, Errno> {
    let mut out = Vec::new();
    for ent in Dir::read_from(dir)? {
        let ent = ent?;
        let n: &CStr = ent.file_name();
        let n = n.to_bytes();
        if n != b"." && n != b".." {
            out.push(n.to_vec());
        }
    }
    Ok(out)
}

fn fsync_fd(d: &OwnedFd) {
    let _ = rustix::fs::fsync(d);
}

/// The plain names of `rel`: `""` is the folder itself; an empty, `.` or `..` component is refused, so that no caller can
/// reach outside the folder even if it forgot to check the name (the planner does check, see `local_name_ok`).
fn components(rel: &str) -> FResult<Vec<&str>> {
    if rel.is_empty() {
        return Ok(vec![]);
    }
    let v: Vec<&str> = rel.split('/').collect();
    if v.iter()
        .any(|c| c.is_empty() || *c == "." || *c == ".." || c.contains('\0'))
    {
        return Err(FsErr::Io(format!("refused path component in {rel:?}")));
    }
    Ok(v)
}

impl DirFs {
    pub fn new(root: &Path) -> DirFs {
        DirFs {
            root: root.to_owned(),
            area: root.join(AREA),
            external: false,
            settle_secs: DEFAULT_SETTLE_SECS,
            ignore: IgnoreRules::default(),
            seen: None,
            own: BTreeSet::new(),
            own_saved: BTreeSet::new(),
            cache: BTreeMap::new(),
            trash_n: 0,
            held: None,
        }
    }

    /// A folder whose sync state lives in `area` (outside the folder): see [`DirFs::external`] field and
    /// [`write_identity`].
    pub fn with_external_area(root: &Path, area: &Path) -> DirFs {
        let mut d = DirFs::new(root);
        d.area = area.to_owned();
        d.external = true;
        d
    }

    pub fn area(&self) -> PathBuf {
        self.area.clone()
    }

    /// Is `root` the folder the identity record in `area` was made for (same volume, same inode)?
    fn identity_ok(&self) -> bool {
        let rec = fs::read_to_string(self.area.join(IDENTITY)).unwrap_or_default();
        let md = fs::metadata(&self.root);
        match (md, serde_json::from_str::<(u64, u64)>(&rec)) {
            (Ok(m), Ok((dev, ino))) => m.is_dir() && m.dev() == dev && m.ino() == ino,
            _ => false,
        }
    }

    /// The folder itself (the folder may be reached through a link of its own: only what is below it is never followed).
    fn open_root(&self) -> Result<OwnedFd, Errno> {
        rustix::fs::open(
            &self.root,
            OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
            Mode::empty(),
        )
    }

    /// The folder `comps` below the root, opened one component at a time without following a link.
    fn open_dir(&self, comps: &[&str]) -> Result<OwnedFd, Errno> {
        let mut fd = self.open_root()?;
        for c in comps {
            fd = open_dir_at(&fd, c)?;
        }
        Ok(fd)
    }

    /// The parent folder of `rel` (opened without following any link on the way) and the last name.
    fn parent(&self, rel: &str) -> FResult<(OwnedFd, String)> {
        let comps = components(rel)?;
        let Some((name, dirs)) = comps.split_last() else {
            return Err(FsErr::Io("the folder itself has no parent here".into()));
        };
        let fd = self.open_dir(dirs).map_err(map_errno)?;
        Ok((fd, (*name).to_owned()))
    }

    /// The entry the scan reports for `rel`, whose own metadata is `md`, `name` in the open folder `dir`. Never fails: what
    /// cannot be read is reported as unreadable.
    fn entry(&mut self, rel: &str, md: &Meta, now: i64, dir: &OwnedFd, name: &str) -> LocalEntry {
        match md.kind {
            Kind::Link => {
                return LocalEntry::unreadable(
                    rel.to_owned(),
                    false,
                    Some(md.ino),
                    Unreadable::Symlink,
                );
            }
            Kind::Special => {
                return LocalEntry::unreadable(
                    rel.to_owned(),
                    false,
                    Some(md.ino),
                    Unreadable::Special,
                );
            }
            Kind::File | Kind::Dir => {}
        }
        let is_dir = md.is_dir();
        if !is_dir && self.ignore.matches(rel) {
            // listed, never read: what stalls or churns under an ignored name costs nothing
            return LocalEntry {
                path: rel.to_owned(),
                is_dir,
                hash: None,
                size: md.len,
                mtime_ns: md.mtime_ns,
                fid: Some(md.ino),
                born: md.born,
                stable: true,
                unreadable: None,
            };
        }
        if !is_dir && md.dataless {
            // opening it would download it (or fail offline): never read here
            return LocalEntry::unreadable(
                rel.to_owned(),
                false,
                Some(md.ino),
                Unreadable::Dataless,
            );
        }
        let key = md.seen();
        let (hash, size) = if is_dir {
            (None, 0)
        } else {
            let hit = self
                .cache
                .get(rel)
                .filter(|(s, m, i, _)| (*s, *m, *i) == key)
                .map(|c| c.3);
            let h = match hit {
                Some(h) => h,
                None => {
                    let h = open_file_at(dir, name)
                        .map_err(std::io::Error::from)
                        .and_then(hash_reader);
                    match h {
                        Ok(h) => {
                            self.cache.insert(rel.to_owned(), (key.0, key.1, key.2, h));
                            h
                        }
                        Err(e) => {
                            return LocalEntry::unreadable(
                                rel.to_owned(),
                                false,
                                Some(md.ino),
                                why_unreadable(&e),
                            );
                        }
                    }
                }
            };
            (Some(h), md.len)
        };
        let stable = is_dir || self.settled(rel, key, now);
        LocalEntry {
            path: rel.to_owned(),
            is_dir,
            hash,
            size,
            mtime_ns: md.mtime_ns,
            fid: Some(md.ino),
            born: md.born,
            stable,
            unreadable: None,
        }
    }
    /// Quiet for long enough, and the same as the last scan saw it (or put there by this process).
    fn settled(&self, rel: &str, key: Seen, now: i64) -> bool {
        // (by identity, not by name: a folder renamed after the download does not make its files "being written")
        if self.own.contains(&key) {
            return true;
        }
        now - key.1 > self.settle_secs * 1_000_000_000
            && self.seen.as_ref().is_some_and(|m| m.get(rel) == Some(&key))
    }

    fn mounts_path(&self) -> PathBuf {
        self.area().join("mounts.json")
    }

    fn load_held(&mut self) -> Held {
        if self.held.is_none() {
            self.held = Some(
                fs::read(self.mounts_path())
                    .ok()
                    .and_then(|b| {
                        serde_json::from_slice::<Held>(&b).ok().or_else(|| {
                            // the first format: a plain list of mount points (no devices, no version: the checks of an
                            // older state run once more)
                            serde_json::from_slice::<Vec<String>>(&b)
                                .ok()
                                .map(|v| Held {
                                    v: 0,
                                    mounts: v.into_iter().map(|m| (m, 0)).collect(),
                                    suspect: BTreeMap::new(),
                                })
                        })
                    })
                    .unwrap_or_default(),
            );
        }
        self.held.clone().unwrap_or_default()
    }

    fn save_held(&mut self, h: Held) {
        if self.held.as_ref() == Some(&h) {
            return;
        }
        let p = self.mounts_path();
        let tmp = p.with_extension("json.tmp");
        if let Ok(b) = serde_json::to_vec(&h)
            && fs::create_dir_all(self.area()).is_ok()
            && fs::write(&tmp, b).is_ok()
        {
            let _ = fs::rename(tmp, p);
        }
        self.held = Some(h);
    }

    /// How `rel` is held now, if it is.
    pub fn held_state(&mut self, rel: &str) -> HeldState {
        self.held = None;
        let h = self.load_held();
        let why = if h.mounts.contains_key(rel) {
            Unreadable::Mount
        } else if h.suspect.contains_key(rel) {
            Unreadable::SuspectEmpty
        } else {
            return HeldState::NotHeld;
        };
        let dev = |p: &Path| fs::symlink_metadata(p).ok().map(|m| m.dev());
        match (dev(&self.root), dev(&self.root.join(rel))) {
            (Some(r), Some(d)) if r != d => HeldState::MountedNow,
            _ => HeldState::Held(why),
        }
    }

    /// A person says a folder held as a mount point (or as suspiciously empty) is an ordinary folder now: from the next
    /// scan on what is missing under it counts as deleted. `false`: the folder was not held.
    pub fn release_held(&mut self, rel: &str) -> bool {
        self.held = None; // what is on disk, not what this process remembers
        let mut h = self.load_held();
        let hit = h.mounts.remove(rel).is_some() | h.suspect.remove(rel).is_some();
        if hit {
            self.save_held(h);
        }
        hit
    }

    fn seen_path(&self) -> PathBuf {
        self.area().join("seen.json")
    }

    /// The previous scan's observations: in memory, else the file an earlier process left.
    fn load_seen(&mut self) {
        if self.seen.is_none() {
            type Saved = (BTreeMap<String, Seen>, BTreeSet<Seen>);
            let (seen, own): Saved = fs::read(self.seen_path())
                .ok()
                .and_then(|b| serde_json::from_slice::<Saved>(&b).ok())
                .unwrap_or_default();
            self.seen = Some(seen);
            self.own.extend(own);
            // installs made since the last save (a pass cut short by the network never reached its next scan)
            for line in fs::read_to_string(self.own_log())
                .unwrap_or_default()
                .lines()
            {
                let mut f = line.split(' ').map(str::parse::<i64>);
                if let (Some(Ok(a)), Some(Ok(b)), Some(Ok(c))) = (f.next(), f.next(), f.next()) {
                    self.own.insert((a as u64, b, c as u64));
                }
            }
            self.own_saved = self.own.clone();
        }
    }

    fn own_log(&self) -> PathBuf {
        self.area().join("own.log")
    }

    /// One line per install, appended at once: cheap, and survives a process that ends before its next scan.
    fn note_own(&self, k: Seen) {
        if let Ok(mut f) = fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(self.own_log())
        {
            let _ = writeln!(f, "{} {} {}", k.0, k.1, k.2);
        }
    }

    fn save_seen(&self, now_seen: &BTreeMap<String, Seen>) {
        let p = self.seen_path();
        let tmp = p.with_extension("json.tmp");
        // best effort: a write that fails only costs one more scan before a file counts as settled
        if let Ok(b) = serde_json::to_vec(&(now_seen, &self.own))
            && fs::create_dir_all(self.area()).is_ok()
            && fs::write(&tmp, b).is_ok()
        {
            let _ = fs::rename(tmp, p);
            let _ = fs::remove_file(self.own_log());
        }
    }

    fn trash_slot(&mut self) -> PathBuf {
        self.trash_n += 1;
        let (s, n) = (now_ns() / 1_000_000_000, self.trash_n);
        self.area()
            .join("trash")
            .join(format!("{s}-{}-{n}", std::process::id()))
    }

    /// Hard-link (or, across devices, copy) `name` of the open folder `dir` into the trash under its relative path `rel`.
    fn keep(&mut self, dir: &OwnedFd, name: &str, rel: &str) -> FResult<()> {
        let slot = self.trash_slot().join(rel);
        if let Some(p) = slot.parent() {
            fs::create_dir_all(p).map_err(|e| map_io(&e))?;
        }
        if rustix::fs::linkat(dir, name, CWD, slot.as_path(), AtFlags::empty()).is_err() {
            let mut src = open_file_at(dir, name).map_err(map_errno)?;
            let mut dst = File::create(&slot).map_err(|e| map_io(&e))?;
            std::io::copy(&mut src, &mut dst).map_err(|e| map_io(&e))?;
        }
        Ok(())
    }
}
struct DirStaged<'a> {
    fs: &'a mut DirFs,
    rel: String,
    /// The destination's folder, opened when the write began (a link swapped in for it since is never followed).
    dir: OwnedFd,
    name: String,
    part: String,
    file: Option<HashingFile>,
}

struct HashingFile {
    f: File,
    h: blake3::Hasher,
}

impl Write for HashingFile {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        let n = self.f.write(b)?;
        self.h.update(&b[..n]);
        Ok(n)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.f.flush()
    }
}

impl Staged for DirStaged<'_> {
    fn writer(&mut self) -> &mut dyn Write {
        self.file.as_mut().expect("writer used after finish")
    }

    fn finish(mut self: Box<Self>, expect: &Hash, replace: Option<&Hash>) -> FResult<LocalEntry> {
        let hf = self.file.take().ok_or(FsErr::Changed)?;
        let got = Hash(*hf.h.finalize().as_bytes());
        let ok = (|| -> FResult<()> {
            hf.f.sync_all().map_err(|e| map_io(&e))?;
            if got != *expect {
                return Err(FsErr::Changed);
            }
            match (lstat_at(&self.dir, &self.name), replace) {
                (Err(Errno::NOENT), None) => {}
                (Ok(md), Some(h)) if md.kind == Kind::File => {
                    let cur = open_file_at(&self.dir, &self.name)
                        .map_err(std::io::Error::from)
                        .and_then(hash_reader)
                        .map_err(|e| map_io(&e))?;
                    if cur != *h {
                        return Err(FsErr::Changed);
                    }
                    let (name, rel) = (self.name.clone(), self.rel.clone());
                    self.fs.keep(&self.dir, &name, &rel)?; // the old bytes stay reachable
                }
                _ => return Err(FsErr::Changed),
            }
            rustix::fs::renameat(&self.dir, &self.part, &self.dir, &self.name)
                .map_err(map_errno)?;
            fsync_fd(&self.dir);
            Ok(())
        })();
        if let Err(e) = ok {
            let _ = rustix::fs::unlinkat(&self.dir, &self.part, AtFlags::empty());
            return Err(e);
        }
        let md = lstat_at(&self.dir, &self.name).map_err(map_errno)?;
        let k = md.seen();
        self.fs.own.insert(k);
        self.fs.note_own(k);
        let (rel, name, now) = (self.rel.clone(), self.name.clone(), now_ns());
        Ok(self.fs.entry(&rel, &md, now, &self.dir, &name))
    }

    fn abort(self: Box<Self>) {
        let _ = rustix::fs::unlinkat(&self.dir, &self.part, AtFlags::empty());
    }
}

impl LocalFs for DirFs {
    fn scan(&mut self) -> FResult<Vec<LocalEntry>> {
        let here = if self.external {
            self.identity_ok()
        } else {
            self.root.join(SENTINEL).is_file()
        };
        if !here {
            return Err(FsErr::RootMissing);
        }
        self.load_seen();
        let mut held = self.load_held();
        // the first scan over a state an older client left: it did not know mount points, so a folder it synced from a
        // volume that is not mounted now is an empty folder here
        let upgrade = held.v < HELD_V;
        let before: BTreeMap<String, Seen> = if upgrade {
            self.seen.clone().unwrap_or_default()
        } else {
            BTreeMap::new()
        };
        let root_dev = self
            .open_root()
            .and_then(|fd| rustix::fs::fstat(&fd))
            .map(|st| uint(st.st_dev))
            .map_err(map_errno)?;
        let now = now_ns();
        let mut out: Vec<LocalEntry> = Vec::new();
        // a folder's own entry, by path: it becomes unreadable if its listing cannot be read
        let mut dir_at: BTreeMap<String, usize> = BTreeMap::new();
        let mut stack = vec![String::new()];
        let mut seen = std::collections::BTreeSet::new();
        let mut observed: BTreeMap<String, Seen> = BTreeMap::new();
        while let Some(dir) = stack.pop() {
            let comps = components(&dir)?;
            let listed = self
                .open_dir(&comps)
                .and_then(|fd| list_at(&fd).map(|n| (fd, n)));
            let (fd, names) = match listed {
                Ok(x) => x,
                Err(e) if dir.is_empty() => return Err(map_errno(e)),
                Err(e) => {
                    // what this folder holds is unknown: it is reported as such, never as empty
                    if let Some(&i) = dir_at.get(&dir) {
                        let fid = out[i].fid;
                        out[i] = LocalEntry::unreadable(dir.clone(), true, fid, why_errno(e));
                    }
                    continue;
                }
            };
            if !dir.is_empty() {
                let why = if held.mounts.contains_key(&dir) {
                    // was a mount point: the volume is away, and whatever the folder holds now is not its content
                    Some(Unreadable::Mount)
                } else if let Some(had) = held.suspect.get(&dir) {
                    let back = had
                        .iter()
                        .any(|f| fs::symlink_metadata(self.root.join(f)).is_ok());
                    if back {
                        held.suspect.remove(&dir);
                        None
                    } else {
                        Some(Unreadable::SuspectEmpty)
                    }
                } else if upgrade {
                    let under = format!("{dir}/");
                    let had: Vec<String> = before
                        .range(under.clone()..)
                        .take_while(|(k, _)| k.starts_with(&under))
                        .map(|(k, _)| k.clone())
                        .collect();
                    let gone = !had.is_empty()
                        && had
                            .iter()
                            .all(|f| fs::symlink_metadata(self.root.join(f)).is_err());
                    if gone {
                        held.suspect
                            .insert(dir.clone(), had.into_iter().take(200).collect());
                        Some(Unreadable::SuspectEmpty)
                    } else {
                        None
                    }
                } else {
                    None
                };
                if let Some(why) = why {
                    if let Some(&i) = dir_at.get(&dir) {
                        let fid = out[i].fid;
                        out[i] = LocalEntry::unreadable(dir.clone(), true, fid, why);
                    }
                    continue;
                }
            }
            for raw in names {
                let lossy = String::from_utf8_lossy(&raw).into_owned();
                if is_hidden(&lossy) {
                    continue;
                }
                let rel = if dir.is_empty() {
                    lossy.clone()
                } else {
                    format!("{dir}/{lossy}")
                };
                let Ok(name) = String::from_utf8(raw) else {
                    // a name that is not UTF-8 cannot be synced; it is reported (under its lossy spelling), not left out
                    out.push(LocalEntry::unreadable(
                        rel,
                        false,
                        None,
                        Unreadable::NotUtf8,
                    ));
                    continue;
                };
                let md = match lstat_at(&fd, &name) {
                    Ok(md) => md,
                    Err(e) => {
                        out.push(LocalEntry::unreadable(rel, false, None, why_errno(e)));
                        continue;
                    }
                };
                if md.is_dir() && md.dev != root_dev {
                    // another volume mounted inside the folder: not the folder's content (it can go away at any moment)
                    held.mounts.insert(rel.clone(), md.dev);
                    out.push(LocalEntry::unreadable(
                        rel,
                        true,
                        Some(md.ino),
                        Unreadable::Mount,
                    ));
                    continue;
                }
                let le = self.entry(&rel, &md, now, &fd, &name);
                if le.unreadable.is_none() {
                    if le.is_dir {
                        stack.push(rel.clone());
                        dir_at.insert(rel.clone(), out.len());
                    } else {
                        observed.insert(rel.clone(), md.seen());
                    }
                    seen.insert(rel);
                }
                out.push(le);
            }
        }
        // a held folder that is not there at all any more (the volume's folder went with it): still not a deletion
        let present: BTreeSet<&str> = out.iter().map(|e| e.path.as_str()).collect();
        let ghosts: Vec<(String, Unreadable)> = held
            .mounts
            .keys()
            .map(|m| (m, Unreadable::Mount))
            .chain(held.suspect.keys().map(|m| (m, Unreadable::SuspectEmpty)))
            .filter(|(m, _)| !present.contains(m.as_str()))
            .filter(|(m, _)| {
                let p = m.rsplit_once('/').map_or("", |x| x.0);
                p.is_empty() || dir_at.contains_key(p) && present.contains(p)
            })
            .map(|(m, w)| (m.clone(), w))
            .collect();
        for (m, w) in ghosts {
            out.push(LocalEntry::unreadable(m, true, None, w));
        }
        held.v = HELD_V;
        self.save_held(held);
        self.cache.retain(|k, _| seen.contains(k));
        let live: BTreeSet<Seen> = observed.values().copied().collect();
        self.own.retain(|k| live.contains(k));
        if self.seen.as_ref() != Some(&observed) || self.own != self.own_saved {
            self.save_seen(&observed);
            self.seen = Some(observed);
            self.own_saved = self.own.clone();
        }
        // a name that is not UTF-8 is reported under its lossy spelling; where a real name (or another such name) has that
        // spelling already, the real one is what the planner sees
        let real: BTreeSet<String> = out
            .iter()
            .filter(|e| e.unreadable != Some(Unreadable::NotUtf8))
            .map(|e| e.path.clone())
            .collect();
        let mut lossy = BTreeSet::new();
        out.retain(|e| {
            e.unreadable != Some(Unreadable::NotUtf8)
                || (!real.contains(&e.path) && lossy.insert(e.path.clone()))
        });
        out.sort_by(|a, b| a.path.cmp(&b.path));
        Ok(out)
    }

    fn stat(&mut self, path: &str) -> FResult<Option<LocalEntry>> {
        let (dir, name) = self.parent(path)?;
        match lstat_at(&dir, &name) {
            Ok(md) => {
                let now = now_ns();
                Ok(Some(self.entry(path, &md, now, &dir, &name)))
            }
            Err(Errno::NOENT) => Ok(None),
            Err(e) => Err(map_errno(e)),
        }
    }

    fn open(&mut self, path: &str) -> FResult<Box<dyn Read>> {
        let (dir, name) = self.parent(path)?;
        Ok(Box::new(open_file_at(&dir, &name).map_err(map_errno)?))
    }

    fn begin_write(&mut self, path: &str, _size_hint: u64) -> FResult<Box<dyn Staged + '_>> {
        let (dir, name) = self.parent(path)?;
        let part = format!("{name}.eri-part");
        let fd = rustix::fs::openat(
            &dir,
            part.as_str(),
            OFlags::WRONLY | OFlags::CREATE | OFlags::TRUNC | OFlags::NOFOLLOW | OFlags::CLOEXEC,
            Mode::from_raw_mode(0o666),
        )
        .map_err(map_errno)?;
        Ok(Box::new(DirStaged {
            fs: self,
            rel: path.to_owned(),
            dir,
            name,
            part,
            file: Some(HashingFile {
                f: File::from(fd),
                h: blake3::Hasher::new(),
            }),
        }))
    }

    fn mkdir(&mut self, path: &str) -> FResult<()> {
        let (dir, name) = self.parent(path)?;
        match rustix::fs::mkdirat(&dir, name.as_str(), Mode::from_raw_mode(0o777)) {
            Ok(()) => {
                fsync_fd(&dir);
                Ok(())
            }
            // an existing folder is fine; a link or a file under that name is not a folder (a link is never followed)
            Err(Errno::EXIST) => match lstat_at(&dir, &name) {
                Ok(md) if md.is_dir() => Ok(()),
                _ => Err(FsErr::Exists),
            },
            Err(e) => Err(map_errno(e)),
        }
    }

    fn rename(&mut self, from: &str, to: &str) -> FResult<()> {
        let ((da, na), (db, nb)) = (self.parent(from)?, self.parent(to)?);
        // a case-only (or normalization-only) rename of the SAME entry is allowed where the volume folds names
        match (lstat_at(&da, &na), lstat_at(&db, &nb)) {
            (Ok(x), Ok(y)) => {
                let same_dev = rustix::fs::fstat(&da)
                    .ok()
                    .zip(rustix::fs::fstat(&db).ok())
                    .is_some_and(|(a, b)| a.st_dev == b.st_dev);
                if !(same_dev && x.ino == y.ino) {
                    return Err(FsErr::Exists);
                }
            }
            (_, Ok(_)) => return Err(FsErr::Exists),
            (_, Err(Errno::NOENT)) => {}
            (_, Err(e)) => return Err(map_errno(e)),
        }
        rustix::fs::renameat(&da, na.as_str(), &db, nb.as_str()).map_err(map_errno)?;
        fsync_fd(&da);
        fsync_fd(&db);
        Ok(())
    }

    fn trash(&mut self, path: &str, expect: Option<&Hash>) -> FResult<()> {
        let (dir, name) = self.parent(path)?;
        let md = lstat_at(&dir, &name).map_err(map_errno)?;
        match md.kind {
            Kind::Dir => {
                let sub = open_dir_at(&dir, &name).map_err(map_errno)?;
                if list_at(&sub)
                    .map_err(map_errno)?
                    .iter()
                    .any(|n| n.as_slice() != AREA.as_bytes())
                {
                    return Err(FsErr::NotEmpty);
                }
            }
            Kind::File => {
                if let Some(h) = expect {
                    let cur = open_file_at(&dir, &name)
                        .map_err(std::io::Error::from)
                        .and_then(hash_reader)
                        .map_err(|e| map_io(&e))?;
                    if cur != *h {
                        return Err(FsErr::Changed);
                    }
                }
            }
            // a link or a special file is never the sync's to remove
            Kind::Link | Kind::Special => return Err(FsErr::Changed),
        }
        let slot = self.trash_slot().join(path);
        if let Some(d) = slot.parent() {
            fs::create_dir_all(d).map_err(|e| map_io(&e))?;
        }
        match rustix::fs::renameat(&dir, name.as_str(), CWD, slot.as_path()) {
            Ok(()) => {}
            // the state folder is on another volume than the synced one (Android's private storage next to shared storage)
            Err(Errno::XDEV) => {
                if md.is_dir() {
                    fs::create_dir_all(&slot).map_err(|e| map_io(&e))?;
                    rustix::fs::unlinkat(&dir, name.as_str(), AtFlags::REMOVEDIR)
                        .map_err(map_errno)?;
                } else {
                    let mut src = open_file_at(&dir, &name).map_err(map_errno)?;
                    let mut dst = File::create(&slot).map_err(|e| map_io(&e))?;
                    std::io::copy(&mut src, &mut dst).map_err(|e| map_io(&e))?;
                    dst.sync_all().map_err(|e| map_io(&e))?;
                    // the copy is whole before the original goes
                    let (a, b) = (
                        open_file_at(&dir, &name)
                            .map_err(std::io::Error::from)
                            .and_then(hash_reader)
                            .map_err(|e| map_io(&e))?,
                        hash_file(&slot).map_err(|e| map_io(&e))?,
                    );
                    if a != b {
                        let _ = fs::remove_file(&slot);
                        return Err(FsErr::Changed);
                    }
                    rustix::fs::unlinkat(&dir, name.as_str(), AtFlags::empty())
                        .map_err(map_errno)?;
                }
            }
            Err(e) => return Err(map_errno(e)),
        }
        fsync_fd(&dir);
        Ok(())
    }
}
