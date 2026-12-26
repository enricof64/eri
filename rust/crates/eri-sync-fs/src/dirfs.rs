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
//!   scan is due and are not used here at all.

use eri_sync_core::ignore::IgnoreRules;
use eri_sync_core::names::is_hidden;
use eri_sync_core::transport::{FResult, FsErr, LocalFs, Staged};
use eri_sync_core::types::{Hash, LocalEntry};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File};
use std::io::{Read, Write};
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

fn now_ns() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| i64::try_from(d.as_nanos()).unwrap_or(i64::MAX))
}

pub fn hash_file(p: &Path) -> std::io::Result<Hash> {
    let mut f = File::open(p)?;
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

    /// The path of `rel` under the folder. `""` is the folder itself; any other path must be made of
    /// plain names: an empty, `.` or `..` component is refused here, so that no caller can reach
    /// outside the folder even if it forgot to check the name (the planner does check, see `local_name_ok`).
    fn abs(&self, rel: &str) -> FResult<PathBuf> {
        let mut p = self.root.clone();
        if rel.is_empty() {
            return Ok(p);
        }
        for c in rel.split('/') {
            if c.is_empty() || c == "." || c == ".." {
                return Err(FsErr::Io(format!("refused path component in {rel:?}")));
            }
            p.push(c);
        }
        Ok(p)
    }

    fn entry(&mut self, rel: &str, md: &fs::Metadata, now: i64) -> FResult<LocalEntry> {
        let is_dir = md.is_dir();
        let mtime = md.mtime() * 1_000_000_000 + md.mtime_nsec();
        if !is_dir && self.ignore.matches(rel) {
            // listed, never read: what stalls or churns under an ignored name costs nothing
            return Ok(LocalEntry {
                path: rel.to_owned(),
                is_dir,
                hash: None,
                size: md.len(),
                mtime_ns: mtime,
                fid: Some(md.ino()),
                stable: true,
            });
        }
        let key = (md.len(), mtime, md.ino());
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
                    let h = hash_file(&self.abs(rel)?).map_err(|e| map_io(&e))?;
                    self.cache.insert(rel.to_owned(), (key.0, key.1, key.2, h));
                    h
                }
            };
            (Some(h), md.len())
        };
        let stable = is_dir || self.settled(rel, key, now);
        Ok(LocalEntry {
            path: rel.to_owned(),
            is_dir,
            hash,
            size,
            mtime_ns: mtime,
            fid: Some(md.ino()),
            stable,
        })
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

    /// Hard-link (or, across devices, copy) `from` into the trash under its relative path.
    fn keep(&mut self, rel: &str) -> FResult<()> {
        let src = self.abs(rel)?;
        let slot = self.trash_slot().join(rel);
        if let Some(p) = slot.parent() {
            fs::create_dir_all(p).map_err(|e| map_io(&e))?;
        }
        if fs::hard_link(&src, &slot).is_err() {
            fs::copy(&src, &slot).map_err(|e| map_io(&e))?;
        }
        Ok(())
    }
}

fn fsync_dir(p: &Path) {
    if let Ok(d) = File::open(p) {
        let _ = d.sync_all();
    }
}

struct DirStaged<'a> {
    fs: &'a mut DirFs,
    rel: String,
    part: PathBuf,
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
            let dest = self.fs.abs(&self.rel)?;
            match (fs::symlink_metadata(&dest), replace) {
                (Err(_), None) => {}
                (Ok(md), Some(h)) if md.is_file() => {
                    if hash_file(&dest).map_err(|e| map_io(&e))? != *h {
                        return Err(FsErr::Changed);
                    }
                    self.fs.keep(&self.rel)?; // the old bytes stay reachable
                }
                _ => return Err(FsErr::Changed),
            }
            fs::rename(&self.part, &dest).map_err(|e| map_io(&e))?;
            if let Some(p) = dest.parent() {
                fsync_dir(p);
            }
            Ok(())
        })();
        if let Err(e) = ok {
            let _ = fs::remove_file(&self.part);
            return Err(e);
        }
        let md = fs::symlink_metadata(self.fs.abs(&self.rel)?).map_err(|e| map_io(&e))?;
        let (rel, now) = (self.rel.clone(), now_ns());
        let k = (
            md.len(),
            md.mtime() * 1_000_000_000 + md.mtime_nsec(),
            md.ino(),
        );
        self.fs.own.insert(k);
        self.fs.note_own(k);
        self.fs.entry(&rel, &md, now)
    }

    fn abort(self: Box<Self>) {
        let _ = fs::remove_file(&self.part);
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
        let now = now_ns();
        let mut out = Vec::new();
        let mut stack = vec![String::new()];
        let mut seen = std::collections::BTreeSet::new();
        let mut observed: BTreeMap<String, Seen> = BTreeMap::new();
        while let Some(dir) = stack.pop() {
            let Ok(dir_path) = self.abs(&dir) else {
                continue;
            };
            let rd = match fs::read_dir(dir_path) {
                Ok(r) => r,
                Err(e) if dir.is_empty() => return Err(map_io(&e)),
                Err(_) => continue,
            };
            for e in rd.flatten() {
                let Ok(name) = e.file_name().into_string() else {
                    continue;
                }; // a name that is not UTF-8 cannot be synced
                if is_hidden(&name) {
                    continue;
                }
                let rel = if dir.is_empty() {
                    name
                } else {
                    format!("{dir}/{name}")
                };
                let Ok(md) = fs::symlink_metadata(e.path()) else {
                    continue;
                };
                if md.file_type().is_symlink() {
                    continue; // links are never followed or synced
                }
                if md.is_dir() {
                    stack.push(rel.clone());
                } else if !md.is_file() {
                    continue;
                }
                if let Ok(le) = self.entry(&rel, &md, now) {
                    if !le.is_dir {
                        observed.insert(rel.clone(), (le.size, le.mtime_ns, md.ino()));
                    }
                    seen.insert(rel);
                    out.push(le);
                }
            }
        }
        self.cache.retain(|k, _| seen.contains(k));
        let live: BTreeSet<Seen> = observed.values().copied().collect();
        self.own.retain(|k| live.contains(k));
        if self.seen.as_ref() != Some(&observed) || self.own != self.own_saved {
            self.save_seen(&observed);
            self.seen = Some(observed);
            self.own_saved = self.own.clone();
        }
        out.sort_by(|a, b| a.path.cmp(&b.path));
        Ok(out)
    }

    fn stat(&mut self, path: &str) -> FResult<Option<LocalEntry>> {
        match fs::symlink_metadata(self.abs(path)?) {
            Ok(md) if md.is_dir() || md.is_file() => {
                let now = now_ns();
                Ok(Some(self.entry(path, &md, now)?))
            }
            Ok(_) => Ok(None),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
            Err(e) => Err(map_io(&e)),
        }
    }

    fn open(&mut self, path: &str) -> FResult<Box<dyn Read>> {
        Ok(Box::new(
            File::open(self.abs(path)?).map_err(|e| map_io(&e))?,
        ))
    }

    fn begin_write(&mut self, path: &str, _size_hint: u64) -> FResult<Box<dyn Staged + '_>> {
        let dest = self.abs(path)?;
        let part = PathBuf::from(format!("{}.eri-part", dest.display()));
        let f = fs::OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .open(&part)
            .map_err(|e| map_io(&e))?;
        Ok(Box::new(DirStaged {
            fs: self,
            rel: path.to_owned(),
            part,
            file: Some(HashingFile {
                f,
                h: blake3::Hasher::new(),
            }),
        }))
    }

    fn mkdir(&mut self, path: &str) -> FResult<()> {
        let p = self.abs(path)?;
        match fs::create_dir(&p) {
            Ok(()) => {
                if let Some(d) = p.parent() {
                    fsync_dir(d);
                }
                Ok(())
            }
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists && p.is_dir() => Ok(()),
            Err(e) => Err(map_io(&e)),
        }
    }

    fn rename(&mut self, from: &str, to: &str) -> FResult<()> {
        let (a, b) = (self.abs(from)?, self.abs(to)?);
        // a case-only (or normalization-only) rename of the SAME entry is allowed where the volume folds names
        if let (Ok(x), Ok(y)) = (fs::symlink_metadata(&a), fs::symlink_metadata(&b)) {
            if !(x.dev() == y.dev() && x.ino() == y.ino()) {
                return Err(FsErr::Exists);
            }
        } else if b.exists() {
            return Err(FsErr::Exists);
        }
        fs::rename(&a, &b).map_err(|e| map_io(&e))?;
        for p in [a.parent(), b.parent()].into_iter().flatten() {
            fsync_dir(p);
        }
        Ok(())
    }

    fn trash(&mut self, path: &str, expect: Option<&Hash>) -> FResult<()> {
        let p = self.abs(path)?;
        let md = fs::symlink_metadata(&p).map_err(|e| map_io(&e))?;
        if md.is_dir() {
            if fs::read_dir(&p)
                .map_err(|e| map_io(&e))?
                .flatten()
                .any(|e| e.file_name() != AREA)
            {
                return Err(FsErr::NotEmpty);
            }
        } else if let Some(h) = expect
            && hash_file(&p).map_err(|e| map_io(&e))? != *h
        {
            return Err(FsErr::Changed);
        }
        let slot = self.trash_slot().join(path);
        if let Some(d) = slot.parent() {
            fs::create_dir_all(d).map_err(|e| map_io(&e))?;
        }
        match fs::rename(&p, &slot) {
            Ok(()) => {}
            // the state folder is on another volume than the synced one (Android's private storage next to shared storage)
            Err(e) if e.raw_os_error() == Some(18) => {
                if md.is_dir() {
                    fs::create_dir_all(&slot).map_err(|e| map_io(&e))?;
                    fs::remove_dir(&p).map_err(|e| map_io(&e))?;
                } else {
                    fs::copy(&p, &slot).map_err(|e| map_io(&e))?;
                    // the copy is whole before the original goes
                    let (a, b) = (
                        hash_file(&p).map_err(|e| map_io(&e))?,
                        hash_file(&slot).map_err(|e| map_io(&e))?,
                    );
                    if a != b {
                        let _ = fs::remove_file(&slot);
                        return Err(FsErr::Changed);
                    }
                    fs::remove_file(&p).map_err(|e| map_io(&e))?;
                }
            }
            Err(e) => return Err(map_io(&e)),
        }
        if let Some(d) = p.parent() {
            fsync_dir(d);
        }
        Ok(())
    }
}
