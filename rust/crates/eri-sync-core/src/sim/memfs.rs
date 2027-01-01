// SPDX-License-Identifier: MPL-2.0
//! An in-memory folder with the properties the real ones differ in: case-insensitive volumes
//! (APFS default), no inode numbers, a missing root sentinel, a full disk, files still being
//! written. A file written by "safe save" gets a NEW inode (that is what editors do); an in-place
//! edit keeps it. Everything the sync destroys on purpose goes to `trash`, as in the real client.

use crate::names::{is_under, key};
use crate::transport::{FResult, FsErr, LocalFs, Staged};
use crate::types::{Hash, LocalEntry};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{Cursor, Read, Write};

#[derive(Clone, Debug)]
pub struct Node {
    pub is_dir: bool,
    pub data: Vec<u8>,
    pub fid: u64,
    pub mtime: i64,
}

#[derive(Clone, Debug, Default)]
pub struct MemFs {
    pub nodes: BTreeMap<String, Node>,
    next_fid: u64,
    clock: i64,
    /// Case-insensitive volume: names that fold to one key cannot coexist.
    pub ci: bool,
    /// The platform reports no inode numbers.
    pub no_fid: bool,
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

    fn tick(&mut self) -> i64 {
        self.clock += 1;
        self.clock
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
        if !self.parent_ok(path) {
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
                let fid = self.fid();
                let cp = self.canon(path);
                self.nodes.insert(
                    cp,
                    Node {
                        is_dir: false,
                        data: data.to_vec(),
                        fid,
                        mtime: m,
                    },
                );
                true
            }
        }
    }

    /// Write a temporary and rename over: a NEW inode at the same path.
    pub fn user_safe_save(&mut self, path: &str, data: &[u8]) -> bool {
        let Some(p) = self.find(path) else {
            return self.user_write(path, data);
        };
        if self.nodes[&p].is_dir {
            return false;
        }
        let m = self.tick();
        let fid = self.fid();
        self.nodes.insert(
            p,
            Node {
                is_dir: false,
                data: data.to_vec(),
                fid,
                mtime: m,
            },
        );
        true
    }

    pub fn user_mkdir(&mut self, path: &str) -> bool {
        if !self.parent_ok(path) || self.find(path).is_some() {
            return false;
        }
        let (m, fid) = (self.tick(), self.fid());
        let cp = self.canon(path);
        self.nodes.insert(
            cp,
            Node {
                is_dir: true,
                data: vec![],
                fid,
                mtime: m,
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
        true
    }

    pub fn user_rename(&mut self, from: &str, to: &str) -> bool {
        self.rename(from, to).is_ok()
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
        fs.nodes.insert(
            path.clone(),
            Node {
                is_dir: false,
                data: buf,
                fid,
                mtime: m,
            },
        );
        Ok(LocalEntry {
            path,
            is_dir: false,
            hash: Some(*expect),
            size,
            mtime_ns: m,
            fid: if fs.no_fid { None } else { Some(fid) },
            stable: true,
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
            self.raced = self.rename(&from, &to).is_ok();
        }
    }
}

impl LocalFs for MemFs {
    fn scan(&mut self) -> FResult<Vec<LocalEntry>> {
        self.tick_call();
        if self.root_gone {
            return Err(FsErr::RootMissing);
        }
        let seen: BTreeMap<String, (u64, i64)> = self
            .nodes
            .iter()
            .filter(|(_, n)| !n.is_dir)
            .map(|(p, n)| (p.clone(), (n.fid, n.mtime)))
            .collect();
        let prev = std::mem::replace(&mut self.seen, seen);
        let settled = |p: &String, n: &Node| {
            n.is_dir
                || self.own.contains(&(n.fid, n.mtime))
                || prev.get(p) == Some(&(n.fid, n.mtime))
        };
        let settle = self.settle;
        Ok(self
            .nodes
            .iter()
            .map(|(p, n)| LocalEntry {
                path: p.clone(),
                is_dir: n.is_dir,
                hash: if n.is_dir {
                    None
                } else {
                    Some(Hash::of(&n.data))
                },
                size: n.data.len() as u64,
                mtime_ns: n.mtime,
                fid: if self.no_fid { None } else { Some(n.fid) },
                stable: !self.unstable.contains(p) && (!settle || settled(p, n)),
            })
            .collect())
    }

    fn stat(&mut self, path: &str) -> FResult<Option<LocalEntry>> {
        self.tick_call();
        let no_fid = self.no_fid;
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
            stable: true,
        }))
    }

    fn open(&mut self, path: &str) -> FResult<Box<dyn Read>> {
        self.tick_call();
        match self.nodes.get(path) {
            Some(n) if !n.is_dir => Ok(Box::new(Cursor::new(n.data.clone()))),
            _ => Err(FsErr::NotFound),
        }
    }

    fn begin_write(&mut self, path: &str, _size_hint: u64) -> FResult<Box<dyn Staged + '_>> {
        self.tick_call();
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
                self.nodes.insert(
                    cp,
                    Node {
                        is_dir: true,
                        data: vec![],
                        fid,
                        mtime: m,
                    },
                );
                Ok(())
            }
        }
    }

    fn rename(&mut self, from: &str, to: &str) -> FResult<()> {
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

    fn trash(&mut self, path: &str, expect: Option<&Hash>) -> FResult<()> {
        self.tick_call();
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
