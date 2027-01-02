// SPDX-License-Identifier: MPL-2.0
//! An in-memory folder with the properties the real ones differ in: case-insensitive volumes
//! (APFS default), no inode numbers, a missing root sentinel, a full disk, files still being
//! written. A file written by "safe save" gets a NEW inode (that is what editors do); an in-place
//! edit keeps it. Everything the sync destroys on purpose goes to `trash`, as in the real client.
//!
//! It also fails the way real folders fail: an entry can be unreadable (a permission, an I/O error, a cloud placeholder) or
//! a symlink. The scan reports such an entry (and hides what a folder of that kind holds), every call on it or through it
//! fails, and a call the sync makes on an entry that its own scan had reported unreadable is recorded as a violation.

use crate::names::{is_under, key};
use crate::transport::{FResult, FsErr, LocalFs, Staged};
use crate::types::{Hash, LocalEntry, Unreadable};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{Cursor, Read, Write};

#[derive(Clone, Debug)]
pub struct Node {
    pub is_dir: bool,
    pub data: Vec<u8>,
    pub fid: u64,
    pub mtime: i64,
    /// Creation time: given once to a new file, kept by a rename and by an edit in place, new for a replaced file.
    pub born: i64,
}

#[derive(Clone, Debug, Default)]
pub struct MemFs {
    pub nodes: BTreeMap<String, Node>,
    next_fid: u64,
    next_born: i64,
    clock: i64,
    /// Case-insensitive volume: names that fold to one key cannot coexist.
    pub ci: bool,
    /// The platform reports no inode numbers.
    pub no_fid: bool,
    /// The platform reports no creation time (a FUSE mount, an older kernel).
    pub no_born: bool,
    pub root_gone: bool,
    pub full: bool,
    /// Entries a writer still holds open.
    pub unstable: BTreeSet<String>,
    /// What the sync removed or replaced: path and bytes.
    pub trash: Vec<(String, Vec<u8>)>,
    /// The real folder's settle rule: a file is read as stable only when the previous scan saw it at the SAME path with the
    /// same identity and time (or the sync installed it itself). So a new file is not uploaded on its first scan, and a file
    /// that was moved or renamed, or sits in a folder that was, waits one scan. Off by default (the recorded seeds keep their
    /// behaviour); the no-delete generator turns it on.
    pub settle: bool,
    seen: BTreeMap<String, (u64, i64)>,
    own: BTreeSet<(u64, i64)>,
    /// A person who acts WHILE a sync round runs: just before the round's `.0`-th call into the folder, `.1` is renamed to `.2`
    /// (between the scan and an operation, or between sending a request and recording its result).
    pub race: Option<(u32, String, String)>,
    /// Calls into the folder in the current round (the clock of `race`).
    pub calls: u32,
    /// Whether the racing rename happened in the last round.
    pub raced: bool,
    /// Entries that cannot be read (a folder hides what it holds): path -> why. A symlink is a node (an empty file) here.
    pub unreadable: BTreeMap<String, Unreadable>,
    /// Become unreadable at the end of the next scan (a permission taken away between the scan and the operations).
    pub unreadable_after_scan: BTreeMap<String, Unreadable>,
    /// What the last scan reported unreadable: the sync must not touch these nor anything below them.
    scan_held: BTreeSet<String>,
    /// Calls the sync made on (or through) an entry its scan had reported unreadable. Must stay empty.
    pub touched_unreadable: Vec<String>,
}

impl MemFs {
    pub fn new(ci: bool, no_fid: bool) -> MemFs {
        MemFs {
            ci,
            no_fid,
            next_fid: 1,
            ..Default::default()
        }
    }

    /// The unreadable entry at `path` or on the way to it.
    /// (by name key only on a case-folding volume: elsewhere `a` and `A` are two entries)
    fn held_in<'m>(ci: bool, set: impl Iterator<Item = &'m String>, path: &str) -> bool {
        let k: Vec<String> = path.split('/').map(key).collect();
        set.into_iter().any(|h| {
            let hk: Vec<String> = h.split('/').map(key).collect();
            is_under(path, h) || (ci && k.len() >= hk.len() && k[..hk.len()] == hk[..])
        })
    }

    fn is_link(&self, path: &str) -> bool {
        self.find(path)
            .is_some_and(|p| self.unreadable.get(&p) == Some(&Unreadable::Symlink))
    }

    fn held(&self, path: &str) -> bool {
        Self::held_in(self.ci, self.unreadable.keys(), path)
    }

    /// A call of the sync on `paths`: refused if any is (or is under) an unreadable entry, and recorded when the sync's own
    /// scan had said so.
    fn guard(&mut self, call: &str, paths: &[&str]) -> FResult<()> {
        let mut refused = false;
        for p in paths {
            if Self::held_in(self.ci, self.scan_held.iter(), p) {
                self.touched_unreadable.push(format!("{call} {p}"));
            }
            refused |= self.held(p);
        }
        if refused {
            Err(FsErr::Io(format!("{call}: cannot be read")))
        } else {
            Ok(())
        }
    }

    /// A person (or the system) makes `path` unreadable.
    pub fn make_unreadable(&mut self, path: &str, why: Unreadable) -> bool {
        match self.find(path) {
            Some(p) => {
                self.unreadable.insert(p, why);
                true
            }
            None => false,
        }
    }

    /// A person replaces `path` (a file or a folder with all it holds) by a symlink to somewhere outside the folder.
    pub fn user_symlink(&mut self, path: &str) -> bool {
        let Some(p) = self.find(path) else {
            return false;
        };
        let doomed: Vec<String> = self
            .nodes
            .keys()
            .filter(|k| is_under(k, &p))
            .cloned()
            .collect();
        for d in doomed {
            self.nodes.remove(&d);
        }
        let (m, fid) = (self.tick(), self.fid());
        let born = self.born();
        self.nodes.insert(
            p.clone(),
            Node {
                is_dir: false,
                data: vec![],
                fid,
                mtime: m,
                born,
            },
        );
        self.unreadable.insert(p, Unreadable::Symlink);
        true
    }

    /// Everything readable again; a symlink is removed by the person (its target was never the folder's).
    pub fn heal_unreadable(&mut self) {
        let links: Vec<String> = self
            .unreadable
            .iter()
            .filter(|(_, w)| **w == Unreadable::Symlink)
            .map(|(p, _)| p.clone())
            .collect();
        for l in links {
            self.nodes.remove(&l);
        }
        self.unreadable.clear();
        self.unreadable_after_scan.clear();
    }

    fn tick(&mut self) -> i64 {
        self.clock += 1;
        self.clock
    }

    fn born(&mut self) -> i64 {
        self.next_born += 1;
        self.next_born
    }

    fn fid(&mut self) -> u64 {
        self.next_fid += 1;
        self.next_fid
    }

    fn find(&self, path: &str) -> Option<String> {
        if self.nodes.contains_key(path) {
            return Some(path.to_owned());
        }
        if !self.ci {
            return None;
        }
        let k: Vec<String> = path.split('/').map(key).collect();
        self.nodes
            .keys()
            .find(|p| p.split('/').map(key).collect::<Vec<_>>() == k)
            .cloned()
    }

    /// On a case/normalization-insensitive volume a new name lands in the folder that already
    /// exists under another spelling (that is what APFS does), not in a folder of its own spelling.
    fn canon(&self, path: &str) -> String {
        if !self.ci {
            return path.to_owned();
        }
        match path.rsplit_once('/') {
            Some((p, n)) => format!("{}/{n}", self.find(p).unwrap_or_else(|| p.to_owned())),
            None => path.to_owned(),
        }
    }

    fn parent_ok(&self, path: &str) -> bool {
        match path.rsplit_once('/') {
            None => true,
            Some((p, _)) => self.find(p).is_some_and(|q| self.nodes[&q].is_dir),
        }
    }

    // ---- what a person does -------------------------------------------------------------------

    /// Create or edit in place (same inode when it exists).
    pub fn user_write(&mut self, path: &str, data: &[u8]) -> bool {
        // (a write onto a symlink lands in its target, outside the folder: nothing changes here)
        if !self.parent_ok(path) || self.is_link(path) {
            return false;
        }
        let m = self.tick();
        match self.find(path) {
            Some(p) if self.nodes[&p].is_dir => false,
            Some(p) => {
                if let Some(n) = self.nodes.get_mut(&p) {
                    n.data = data.to_vec();
                    n.mtime = m;
                }
                true
            }
            None => {
                self.fresh(path);
                let fid = self.fid();
                let cp = self.canon(path);
                let born = self.born();
                self.nodes.insert(
                    cp,
                    Node {
                        is_dir: false,
                        data: data.to_vec(),
                        fid,
                        mtime: m,
                        born,
                    },
                );
                true
            }
        }
    }

    /// Write a temporary and rename over: a NEW inode at the same path.
    pub fn user_safe_save(&mut self, path: &str, data: &[u8]) -> bool {
        if self.is_link(path) {
            return false;
        }
        let Some(p) = self.find(path) else {
            return self.user_write(path, data);
        };
        if self.nodes[&p].is_dir {
            return false;
        }
        let m = self.tick();
        let fid = self.fid();
        let born = self.born();
        self.nodes.insert(
            p,
            Node {
                is_dir: false,
                data: data.to_vec(),
                fid,
                mtime: m,
                born,
            },
        );
        true
    }

    pub fn user_mkdir(&mut self, path: &str) -> bool {
        if !self.parent_ok(path) || self.find(path).is_some() {
            return false;
        }
        self.fresh(path);
        let (m, fid) = (self.tick(), self.fid());
        let cp = self.canon(path);
        let born = self.born();
        self.nodes.insert(
            cp,
            Node {
                is_dir: true,
                data: vec![],
                fid,
                mtime: m,
                born,
            },
        );
        true
    }

    /// `rm -r`: gone for good (the person's own act).
    pub fn user_delete(&mut self, path: &str) -> bool {
        let Some(p) = self.find(path) else {
            return false;
        };
        let doomed: Vec<String> = self
            .nodes
            .keys()
            .filter(|k| is_under(k, &p))
            .cloned()
            .collect();
        for d in doomed {
            self.nodes.remove(&d);
        }
        self.unreadable.retain(|k, _| !is_under(k, &p));
        true
    }

    pub fn user_rename(&mut self, from: &str, to: &str) -> bool {
        let Some(src) = self.find(from) else {
            return false;
        };
        if self.rename_raw(from, to).is_err() {
            return false;
        }
        // what could not be read goes with the entry (a link renamed is still a link)
        let dst = self.canon(to);
        let moved: Vec<(String, Unreadable)> = self
            .unreadable
            .iter()
            .filter(|(p, _)| is_under(p, &src))
            .map(|(p, w)| (p.clone(), *w))
            .collect();
        for (p, w) in moved {
            self.unreadable.remove(&p);
            self.unreadable
                .insert(format!("{dst}{}", &p[src.len()..]), w);
        }
        true
    }

    /// A new entry at `path`: whatever could not be read there before was something else.
    fn fresh(&mut self, path: &str) {
        let p = self.canon(path);
        self.unreadable.remove(&p);
    }

    pub fn contents(&self) -> BTreeMap<String, (bool, Option<Hash>)> {
        self.nodes
            .iter()
            .map(|(p, n)| {
                (
                    p.clone(),
                    (
                        n.is_dir,
                        if n.is_dir {
                            None
                        } else {
                            Some(Hash::of(&n.data))
                        },
                    ),
                )
            })
            .collect()
    }
}

struct MemStaged<'a> {
    fs: &'a mut MemFs,
    path: String,
    buf: Vec<u8>,
}

impl Staged for MemStaged<'_> {
    fn writer(&mut self) -> &mut dyn Write {
        &mut self.buf
    }
    fn finish(self: Box<Self>, expect: &Hash, replace: Option<&Hash>) -> FResult<LocalEntry> {
        let MemStaged { fs, path, buf } = *self;
        fs.guard("install", &[&path])?;
        if Hash::of(&buf) != *expect {
            return Err(FsErr::Changed);
        }
        if fs.full {
            return Err(FsErr::NoSpace);
        }
        if !fs.parent_ok(&path) {
            return Err(FsErr::Changed);
        }
        match (fs.find(&path), replace) {
            (None, None) => {}
            (Some(p), Some(h)) => {
                let n = &fs.nodes[&p];
                if n.is_dir || Hash::of(&n.data) != *h {
                    return Err(FsErr::Changed);
                }
                let old = fs.nodes.remove(&p).map(|n| n.data).unwrap_or_default();
                fs.trash.push((p, old));
            }
            _ => return Err(FsErr::Changed),
        }
        let (m, fid) = (fs.tick(), fs.fid());
        fs.own.insert((fid, m));
        let size = buf.len() as u64;
        let path = fs.canon(&path);
        let born = fs.born();
        fs.nodes.insert(
            path.clone(),
            Node {
                is_dir: false,
                data: buf,
                fid,
                mtime: m,
                born,
            },
        );
        Ok(LocalEntry {
            path,
            is_dir: false,
            hash: Some(*expect),
            size,
            mtime_ns: m,
            fid: if fs.no_fid { None } else { Some(fid) },
            born: if fs.no_born { None } else { Some(born) },
            stable: true,
            unreadable: None,
        })
    }
    fn abort(self: Box<Self>) {}
}

impl MemFs {
    /// One call into the folder by the engine: a person racing it acts first.
    fn tick_call(&mut self) {
        self.calls += 1;
        if let Some((at, from, to)) = self.race.clone()
            && at == self.calls
        {
            self.race = None;
            self.raced = self.user_rename(&from, &to);
        }
    }
}

impl LocalFs for MemFs {
    fn scan(&mut self) -> FResult<Vec<LocalEntry>> {
        self.tick_call();
        if self.root_gone {
            return Err(FsErr::RootMissing);
        }
        // (an entry the person removed or renamed since takes its marker with it)
        let nodes = &self.nodes;
        self.unreadable.retain(|p, _| nodes.contains_key(p));
        let seen: BTreeMap<String, (u64, i64)> = self
            .nodes
            .iter()
            .filter(|(_, n)| !n.is_dir)
            .map(|(p, n)| (p.clone(), (n.fid, n.mtime)))
            .collect();
        let prev = std::mem::replace(&mut self.seen, seen);
        let settle = self.settle;
        let own = &self.own;
        let settled = |p: &String, n: &Node| {
            n.is_dir || own.contains(&(n.fid, n.mtime)) || prev.get(p) == Some(&(n.fid, n.mtime))
        };
        let out = self
            .nodes
            .iter()
            // below an unreadable folder nothing is seen
            .filter(|(p, _)| !self.unreadable.keys().any(|h| *p != h && is_under(p, h)))
            .map(|(p, n)| {
                let fid = if self.no_fid { None } else { Some(n.fid) };
                if let Some(why) = self.unreadable.get(p) {
                    return LocalEntry::unreadable(
                        p.clone(),
                        n.is_dir && *why != Unreadable::Symlink,
                        fid,
                        *why,
                    );
                }
                LocalEntry {
                    path: p.clone(),
                    is_dir: n.is_dir,
                    hash: if n.is_dir {
                        None
                    } else {
                        Some(Hash::of(&n.data))
                    },
                    size: n.data.len() as u64,
                    mtime_ns: n.mtime,
                    fid,
                    born: if self.no_born { None } else { Some(n.born) },
                    stable: !self.unstable.contains(p) && (!settle || settled(p, n)),
                    unreadable: None,
                }
            })
            .collect();
        self.scan_held = self.unreadable.keys().cloned().collect();
        let later = std::mem::take(&mut self.unreadable_after_scan);
        for (p, w) in later {
            self.make_unreadable(&p, w);
        }
        Ok(out)
    }

    fn stat(&mut self, path: &str) -> FResult<Option<LocalEntry>> {
        self.tick_call();
        if let Some(why) = self.unreadable.get(path).copied() {
            let n = &self.nodes[path];
            let fid = if self.no_fid { None } else { Some(n.fid) };
            let is_dir = n.is_dir && why != Unreadable::Symlink;
            return Ok(Some(LocalEntry::unreadable(
                path.to_owned(),
                is_dir,
                fid,
                why,
            )));
        }
        if self.held(path) {
            return Err(FsErr::Io("below an entry that cannot be read".into()));
        }
        let (no_fid, no_born) = (self.no_fid, self.no_born);
        Ok(self.nodes.get(path).map(|n| LocalEntry {
            path: path.to_owned(),
            is_dir: n.is_dir,
            hash: if n.is_dir {
                None
            } else {
                Some(Hash::of(&n.data))
            },
            size: n.data.len() as u64,
            mtime_ns: n.mtime,
            fid: if no_fid { None } else { Some(n.fid) },
            born: if no_born { None } else { Some(n.born) },
            stable: true,
            unreadable: None,
        }))
    }

    fn open(&mut self, path: &str) -> FResult<Box<dyn Read>> {
        self.tick_call();
        self.guard("open", &[path])?;
        match self.nodes.get(path) {
            Some(n) if !n.is_dir => Ok(Box::new(Cursor::new(n.data.clone()))),
            _ => Err(FsErr::NotFound),
        }
    }

    fn begin_write(&mut self, path: &str, _size_hint: u64) -> FResult<Box<dyn Staged + '_>> {
        self.tick_call();
        self.guard("write", &[path])?;
        if self.full {
            return Err(FsErr::NoSpace);
        }
        Ok(Box::new(MemStaged {
            fs: self,
            path: path.to_owned(),
            buf: Vec::new(),
        }))
    }

    fn mkdir(&mut self, path: &str) -> FResult<()> {
        self.tick_call();
        self.guard("mkdir", &[path])?;
        if self.full {
            return Err(FsErr::NoSpace);
        }
        if !self.parent_ok(path) {
            return Err(FsErr::NotFound);
        }
        match self.find(path) {
            Some(p) if self.nodes[&p].is_dir => Ok(()),
            Some(_) => Err(FsErr::Exists),
            None => {
                let (m, fid) = (self.tick(), self.fid());
                let cp = self.canon(path);
                let born = self.born();
                self.nodes.insert(
                    cp,
                    Node {
                        is_dir: true,
                        data: vec![],
                        fid,
                        mtime: m,
                        born,
                    },
                );
                Ok(())
            }
        }
    }

    fn rename(&mut self, from: &str, to: &str) -> FResult<()> {
        self.guard("rename", &[from, to])?;
        self.rename_raw(from, to)
    }

    fn trash(&mut self, path: &str, expect: Option<&Hash>) -> FResult<()> {
        self.tick_call();
        self.guard("trash", &[path])?;
        let n = self.nodes.get(path).ok_or(FsErr::NotFound)?.clone();
        if n.is_dir {
            if self.nodes.keys().any(|k| k != path && is_under(k, path)) {
                return Err(FsErr::NotEmpty);
            }
        } else if expect.is_some_and(|h| Hash::of(&n.data) != *h) {
            return Err(FsErr::Changed);
        }
        self.nodes.remove(path);
        self.trash.push((path.to_owned(), n.data));
        Ok(())
    }
}

impl MemFs {
    fn rename_raw(&mut self, from: &str, to: &str) -> FResult<()> {
        let src = self
            .nodes
            .contains_key(from)
            .then(|| from.to_owned())
            .ok_or(FsErr::NotFound)?;
        let canon_to = self.canon(to);
        if (is_under(to, &src) || is_under(&canon_to, &src)) && canon_to != src {
            return Err(FsErr::Changed);
        }
        if !self.parent_ok(to) {
            return Err(FsErr::NotFound);
        }
        if let Some(t) = self.find(to)
            && !(self.ci && t == src && crate::names::key(from) == crate::names::key(to))
        {
            return Err(FsErr::Exists);
        }
        let to = &self.canon(to);
        let moved: Vec<String> = self
            .nodes
            .keys()
            .filter(|k| is_under(k, &src))
            .cloned()
            .collect();
        for old in moved {
            let n = self.nodes.remove(&old).ok_or(FsErr::NotFound)?;
            let new = format!("{to}{}", &old[src.len()..]);
            self.nodes.insert(new, n);
        }
        Ok(())
    }
}
