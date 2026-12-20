// SPDX-License-Identifier: MPL-2.0
//! The model server: the semantics of `eri-files-server` (plan section 5.3) in a few hundred lines
//! of in-memory Rust, fast enough for a million scenarios. A DIFFERENTIAL test (tests/differential.rs)
//! runs the same random operations against this and against the real store and requires the same
//! answers, which is what lets the million model runs stand for the real server.

use crate::names::{base_name, key, parent_of};
use crate::transport::{Changes, Head, OpAnswer, Page, PutBase, TErr, TResult, Transport};
use crate::types::{Hash, RItem, Rid};
use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
use std::io::{Read, Write};
use std::rc::Rc;

#[derive(Clone, Debug)]
pub struct MItem {
    pub id: u64,
    pub parent: u64,
    pub name: String,
    pub is_dir: bool,
    pub data: Vec<u8>,
    pub hash: Option<Hash>,
    pub content_rev: i64,
    pub place_rev: i64,
    pub dir_rev: i64,
    pub alive: bool,
}

pub struct ModelServer {
    pub items: BTreeMap<u64, MItem>,
    next_id: u64,
    pub root: u64,
    pub epoch: i64,
    pub seq: i64,
    pub floor: i64,
    pub journal: Vec<(i64, u64)>,
    /// Contents replaced by a newer one: kept (plan 10.3).
    pub versions: Vec<Vec<u8>>,
    ops: BTreeMap<String, (String, u64)>,
    /// What each operation left (hash, content rev, place rev) when it was applied: the server's op record.
    op_results: BTreeMap<String, (Option<Hash>, i64, i64)>,
    pub revoked: BTreeSet<usize>,
    pub page: usize,
}

impl Default for ModelServer {
    fn default() -> Self {
        ModelServer::new()
    }
}

fn etag_of(m: &MItem) -> String {
    if m.is_dir {
        format!("d{}", m.dir_rev)
    } else {
        let h = m.hash.map(|h| h.hex()).unwrap_or_default();
        format!("{}-{}", m.content_rev, &h[..16.min(h.len())])
    }
}

impl ModelServer {
    pub fn new() -> ModelServer {
        let mut items = BTreeMap::new();
        items.insert(
            1,
            MItem {
                id: 1,
                parent: 0,
                name: String::new(),
                is_dir: true,
                data: vec![],
                hash: None,
                content_rev: 1,
                place_rev: 1,
                dir_rev: 0,
                alive: true,
            },
        );
        ModelServer {
            items,
            next_id: 2,
            root: 1,
            epoch: 1,
            seq: 0,
            floor: 0,
            journal: vec![],
            versions: vec![],
            ops: BTreeMap::new(),
            op_results: BTreeMap::new(),
            revoked: BTreeSet::new(),
            page: 3,
        }
    }

    pub fn ritem(&self, m: &MItem) -> RItem {
        RItem {
            id: Rid(m.id.to_string()),
            parent: if m.id == self.root {
                None
            } else {
                Some(Rid(m.parent.to_string()))
            },
            name: m.name.clone(),
            is_dir: m.is_dir,
            hash: m.hash,
            size: m.data.len() as u64,
            content_rev: m.content_rev,
            place_rev: m.place_rev,
            dir_rev: m.dir_rev,
            etag: etag_of(m),
        }
    }

    fn children(&self, parent: u64) -> Vec<&MItem> {
        let mut v: Vec<&MItem> = self
            .items
            .values()
            .filter(|m| m.alive && m.parent == parent && m.id != self.root)
            .collect();
        v.sort_by(|a, b| a.name.cmp(&b.name));
        v
    }

    fn child_by_key(&self, parent: u64, name: &str) -> Option<&MItem> {
        let k = key(name);
        self.items
            .values()
            .find(|m| m.alive && m.parent == parent && m.id != self.root && key(&m.name) == k)
    }

    pub fn lookup(&self, path: &str) -> Option<u64> {
        let mut cur = self.root;
        for c in path.split('/').filter(|c| !c.is_empty()) {
            // uniqueness is by key, but a path names an item by its exact spelling (a variant is "not found")
            let m = self.child_by_key(cur, c)?;
            if m.name != c {
                return None;
            }
            cur = m.id;
        }
        Some(cur)
    }

    fn is_under(&self, mut id: u64, anc: u64) -> bool {
        for _ in 0..4096 {
            if id == anc {
                return true;
            }
            match self.items.get(&id) {
                Some(m) if m.id != self.root => id = m.parent,
                _ => return false,
            }
        }
        false
    }

    fn touch(&mut self, id: u64) -> i64 {
        self.seq += 1;
        self.journal.push((self.seq, id));
        // the subtree revision of every ancestor
        let mut cur = self.items.get(&id).map_or(0, |m| m.parent);
        let seq = self.seq;
        for _ in 0..4096 {
            match self.items.get_mut(&cur) {
                Some(m) => {
                    m.dir_rev = seq;
                    if m.id == self.root {
                        break;
                    }
                    cur = m.parent;
                }
                None => break,
            }
        }
        seq
    }

    fn valid_name(n: &str) -> bool {
        !n.is_empty() && n != "." && n != ".." && n.len() <= 255 && !n.contains(['/', '\0'])
    }

    fn replay(&self, op: &str, fp: &str) -> TResult<Option<RItem>> {
        match self.ops.get(op) {
            None => Ok(None),
            Some((f, _)) if f != fp => Err(TErr::OpIdReused),
            Some((_, id)) => Ok(self.items.get(id).map(|m| self.ritem(m))),
        }
    }

    fn record(&mut self, op: &str, fp: String, id: u64) {
        if !op.is_empty() {
            if let Some(m) = self.items.get(&id) {
                self.op_results
                    .insert(op.to_owned(), (m.hash, m.content_rev, m.place_rev));
            }
            self.ops.insert(op.to_owned(), (fp, id));
        }
    }

    fn split(path: &str) -> Option<(&str, &str)> {
        let p = path.trim_matches('/');
        if p.is_empty() {
            return None;
        }
        Some((parent_of(p), base_name(p)))
    }

    // ---- the operations, as the server performs them ----------------------------------------

    pub fn do_put(
        &mut self,
        op: &str,
        path: &str,
        base: Option<&PutBase>,
        hash: &Hash,
        size: u64,
        bytes: Vec<u8>,
    ) -> TResult<RItem> {
        let fp = format!("put|{}|{size}|{}", path.trim_matches('/'), hash.hex());
        if !op.is_empty()
            && let Some(r) = self.replay(op, &fp)?
        {
            return Ok(r);
        }
        let (pp, name) = Self::split(path).ok_or(TErr::InvalidName)?;
        if !Self::valid_name(name) {
            return Err(TErr::InvalidName);
        }
        if bytes.len() as u64 != size || Hash::of(&bytes) != *hash {
            return Err(TErr::HashMismatch);
        }
        let parent = self
            .lookup(pp)
            .filter(|p| self.items[p].is_dir)
            .ok_or(TErr::ParentMissing)?;
        let existing = self.child_by_key(parent, name).cloned();
        match existing {
            Some(e) if e.is_dir || e.name != name => Err(TErr::NameExists),
            Some(e) => {
                match base {
                    Some(PutBase::Create) => {
                        return Err(TErr::Stale(Some(Box::new(self.ritem(&e)))));
                    }
                    Some(PutBase::Etag(x)) if *x != etag_of(&e) => {
                        return Err(TErr::Stale(Some(Box::new(self.ritem(&e)))));
                    }
                    _ => {}
                }
                if e.hash == Some(*hash) {
                    self.record(op, fp, e.id);
                    return Ok(self.ritem(&e));
                }
                self.versions.push(e.data.clone());
                {
                    let m = self.items.get_mut(&e.id).ok_or(TErr::NotFound)?;
                    m.data = bytes;
                    m.hash = Some(*hash);
                    m.content_rev += 1;
                }
                self.touch(e.id);
                self.record(op, fp, e.id);
                Ok(self.ritem(&self.items[&e.id]))
            }
            None => {
                if matches!(base, Some(PutBase::Etag(_))) {
                    return Err(TErr::Stale(None));
                }
                let id = self.next_id;
                self.next_id += 1;
                self.items.insert(
                    id,
                    MItem {
                        id,
                        parent,
                        name: name.to_owned(),
                        is_dir: false,
                        data: bytes,
                        hash: Some(*hash),
                        content_rev: 1,
                        place_rev: 1,
                        dir_rev: 0,
                        alive: true,
                    },
                );
                self.touch(id);
                self.record(op, fp, id);
                Ok(self.ritem(&self.items[&id]))
            }
        }
    }

    pub fn do_mkdir(&mut self, op: &str, path: &str) -> TResult<RItem> {
        let fp = format!("mkdir|{}", path.trim_matches('/'));
        if !op.is_empty()
            && let Some(r) = self.replay(op, &fp)?
        {
            return Ok(r);
        }
        let (pp, name) = Self::split(path).ok_or(TErr::InvalidName)?;
        if !Self::valid_name(name) {
            return Err(TErr::InvalidName);
        }
        let parent = self
            .lookup(pp)
            .filter(|p| self.items[p].is_dir)
            .ok_or(TErr::ParentMissing)?;
        if self.child_by_key(parent, name).is_some() {
            return Err(TErr::NameExists);
        }
        let id = self.next_id;
        self.next_id += 1;
        self.items.insert(
            id,
            MItem {
                id,
                parent,
                name: name.to_owned(),
                is_dir: true,
                data: vec![],
                hash: None,
                content_rev: 1,
                place_rev: 1,
                dir_rev: 0,
                alive: true,
            },
        );
        let seq = self.touch(id);
        if let Some(m) = self.items.get_mut(&id) {
            m.dir_rev = seq;
        }
        self.record(op, fp, id);
        Ok(self.ritem(&self.items[&id]))
    }

    pub fn do_move(
        &mut self,
        op: &str,
        from: &str,
        to: &str,
        base_place: Option<i64>,
    ) -> TResult<RItem> {
        let fp = format!(
            "move|{}|{}|{base_place:?}",
            from.trim_matches('/'),
            to.trim_matches('/')
        );
        if !op.is_empty()
            && let Some(r) = self.replay(op, &fp)?
        {
            return Ok(r);
        }
        let (tp, tname) = Self::split(to).ok_or(TErr::InvalidName)?;
        if !Self::valid_name(tname) {
            return Err(TErr::InvalidName);
        }
        let cur = self
            .lookup(from)
            .filter(|i| *i != self.root)
            .ok_or(TErr::NotFound)?;
        let curm = self.items[&cur].clone();
        if base_place.is_some_and(|p| p != curm.place_rev) {
            return Err(TErr::Stale(Some(Box::new(self.ritem(&curm)))));
        }
        let parent = self
            .lookup(tp)
            .filter(|p| self.items[p].is_dir)
            .ok_or(TErr::ParentMissing)?;
        if self.is_under(parent, cur) {
            return Err(TErr::Cycle);
        }
        if let Some(t) = self.child_by_key(parent, tname)
            && t.id != cur
        {
            return Err(TErr::NameExists);
        }
        {
            let m = self.items.get_mut(&cur).ok_or(TErr::NotFound)?;
            m.parent = parent;
            m.name = tname.to_owned();
            m.place_rev += 1;
        }
        self.touch(cur);
        self.record(op, fp, cur);
        Ok(self.ritem(&self.items[&cur]))
    }

    /// `guard`: Some(dir revision seen) for the native API; None = no guard (WebDAV).
    pub fn do_delete(
        &mut self,
        op: &str,
        path: &str,
        base_content: Option<i64>,
        base_dir: Option<i64>,
        guarded: bool,
    ) -> TResult<RItem> {
        let fp = format!(
            "delete|{}|{base_content:?}|{base_dir:?}",
            path.trim_matches('/')
        );
        if !op.is_empty()
            && let Some(r) = self.replay(op, &fp)?
        {
            return Ok(r);
        }
        let cur = self
            .lookup(path)
            .filter(|i| *i != self.root)
            .ok_or(TErr::NotFound)?;
        let m = self.items[&cur].clone();
        if base_content.is_some_and(|c| c != m.content_rev) {
            return Err(TErr::Stale(Some(Box::new(self.ritem(&m)))));
        }
        if m.is_dir && guarded {
            match base_dir {
                Some(r) if r == m.dir_rev => {}
                Some(_) => return Err(TErr::Stale(Some(Box::new(self.ritem(&m))))),
                None => {
                    if !self.children(cur).is_empty() {
                        return Err(TErr::DirRevRequired);
                    }
                }
            }
        }
        let ids: Vec<u64> = self
            .items
            .values()
            .filter(|x| x.alive && self.is_under(x.id, cur))
            .map(|x| x.id)
            .collect();
        for i in ids {
            if let Some(x) = self.items.get_mut(&i) {
                x.alive = false;
            }
        }
        self.touch(cur);
        self.record(op, fp, cur);
        Ok(self.ritem(&self.items[&cur]))
    }

    // ---- administration (other writers, maintenance) ------------------------------------------

    pub fn compact(&mut self) {
        self.floor = self.seq;
        self.journal.clear();
    }

    /// The index was rebuilt from the tree: a new epoch; `new_ids` re-assigns every id.
    pub fn rebuild(&mut self, new_ids: bool) {
        self.epoch += 1;
        self.floor = self.seq;
        self.journal.clear();
        self.ops.clear();
        self.op_results.clear();
        if new_ids {
            let mut map = BTreeMap::new();
            let ids: Vec<u64> = self.items.keys().copied().collect();
            for i in ids {
                if i == self.root {
                    map.insert(i, i);
                } else {
                    map.insert(i, self.next_id);
                    self.next_id += 1;
                }
            }
            let old = std::mem::take(&mut self.items);
            for (i, mut m) in old {
                m.id = map[&i];
                m.parent = map.get(&m.parent).copied().unwrap_or(0);
                self.items.insert(m.id, m);
            }
        }
    }

    // ---- inspection ---------------------------------------------------------------------------

    pub fn tree(&self) -> BTreeMap<String, (bool, Option<Hash>)> {
        let mut out = BTreeMap::new();
        fn walk(
            s: &ModelServer,
            id: u64,
            prefix: &str,
            out: &mut BTreeMap<String, (bool, Option<Hash>)>,
        ) {
            for c in s.children(id) {
                let p = if prefix.is_empty() {
                    c.name.clone()
                } else {
                    format!("{prefix}/{}", c.name)
                };
                out.insert(p.clone(), (c.is_dir, c.hash));
                if c.is_dir {
                    walk(s, c.id, &p, out);
                }
            }
        }
        walk(self, self.root, "", &mut out);
        out
    }

    pub fn has_hash(&self, h: &Hash) -> bool {
        self.items.values().any(|m| m.hash.as_ref() == Some(h))
            || self.versions.iter().any(|v| Hash::of(v) == *h)
    }

    pub fn integrity(&self) -> Vec<String> {
        let mut bad = Vec::new();
        let mut seen: BTreeSet<(u64, String)> = BTreeSet::new();
        for m in self.items.values().filter(|m| m.alive && m.id != self.root) {
            if !seen.insert((m.parent, key(&m.name))) {
                bad.push(format!("duplicate name key under {}: {}", m.parent, m.name));
            }
            match self.items.get(&m.parent) {
                Some(p) if p.alive && p.is_dir => {}
                _ => bad.push(format!("ghost: {} has no live parent {}", m.name, m.parent)),
            }
            if self.is_under(m.parent, m.id) {
                bad.push(format!("cycle at {}", m.name));
            }
        }
        for w in self.journal.windows(2) {
            if w[1].0 != w[0].0 + 1 {
                bad.push(format!("journal gap {} -> {}", w[0].0, w[1].0));
            }
        }
        bad
    }
}

/// A client's view of the shared model server.
#[derive(Clone)]
pub struct ModelHandle {
    pub srv: Rc<RefCell<ModelServer>>,
    pub client: usize,
}

impl ModelHandle {
    fn gate(&self) -> TResult<()> {
        if self.srv.borrow().revoked.contains(&self.client) {
            Err(TErr::Forbidden)
        } else {
            Ok(())
        }
    }
}

fn rid_num(r: &Rid) -> u64 {
    r.0.parse().unwrap_or(0)
}

impl Transport for ModelHandle {
    fn deleted_evidence(&mut self, hashes: &[Hash]) -> TResult<std::collections::BTreeSet<Hash>> {
        self.gate()?;
        let s = self.srv.borrow();
        Ok(hashes
            .iter()
            .filter(|h| {
                s.items
                    .values()
                    .any(|m| !m.alive && m.hash.as_ref() == Some(*h))
                    || s.versions.iter().any(|v| Hash::of(v) == **h)
            })
            .copied()
            .collect())
    }
    fn head(&mut self) -> TResult<Head> {
        self.gate()?;
        let s = self.srv.borrow();
        Ok(Head {
            epoch: s.epoch,
            seq: s.seq,
            root: Rid(s.root.to_string()),
        })
    }
    fn list(&mut self, parent: &Rid, after: Option<&str>) -> TResult<Page> {
        self.gate()?;
        let s = self.srv.borrow();
        let pid = rid_num(parent);
        if !s.items.get(&pid).is_some_and(|m| m.alive && m.is_dir) {
            return Err(TErr::NotFound);
        }
        let kids: Vec<&MItem> = s
            .children(pid)
            .into_iter()
            .filter(|c| after.is_none_or(|a| c.name.as_str() > a))
            .collect();
        let more = kids.len() > s.page;
        let items: Vec<RItem> = kids.iter().take(s.page).map(|m| s.ritem(m)).collect();
        let next = if more {
            items.last().map(|i| i.name.clone())
        } else {
            None
        };
        Ok(Page { items, next })
    }
    fn changes(&mut self, epoch: i64, cursor: i64) -> TResult<Changes> {
        self.gate()?;
        let s = self.srv.borrow();
        if epoch != s.epoch || cursor < s.floor {
            return Err(TErr::Resync);
        }
        let rows: Vec<&(i64, u64)> = s
            .journal
            .iter()
            .filter(|(q, _)| *q > cursor)
            .take(s.page + 2)
            .collect();
        let last = rows.last().map_or(cursor, |r| r.0);
        Ok(Changes {
            epoch: s.epoch,
            touched: rows.iter().map(|r| Rid(r.1.to_string())).collect(),
            cursor: last,
            more: last < s.seq,
        })
    }
    fn stat(&mut self, id: &Rid) -> TResult<Option<RItem>> {
        self.gate()?;
        let s = self.srv.borrow();
        Ok(s.items
            .get(&rid_num(id))
            .filter(|m| m.alive)
            .map(|m| s.ritem(m)))
    }
    fn mkdir(&mut self, op: &str, path: &str) -> TResult<RItem> {
        self.gate()?;
        self.srv.borrow_mut().do_mkdir(op, path)
    }
    fn mv(
        &mut self,
        op: &str,
        from: &str,
        to: &str,
        base_place_rev: Option<i64>,
    ) -> TResult<RItem> {
        self.gate()?;
        self.srv.borrow_mut().do_move(op, from, to, base_place_rev)
    }
    fn delete(
        &mut self,
        op: &str,
        path: &str,
        base_content_rev: Option<i64>,
        base_dir_rev: Option<i64>,
    ) -> TResult<RItem> {
        self.gate()?;
        self.srv
            .borrow_mut()
            .do_delete(op, path, base_content_rev, base_dir_rev, true)
    }
    fn put(
        &mut self,
        op: &str,
        path: &str,
        base: &PutBase,
        hash: &Hash,
        size: u64,
        body: &mut dyn Read,
    ) -> TResult<RItem> {
        self.gate()?;
        let mut bytes = Vec::new();
        body.read_to_end(&mut bytes)
            .map_err(|e| TErr::Net(e.to_string()))?;
        self.srv
            .borrow_mut()
            .do_put(op, path, Some(base), hash, size, bytes)
    }
    fn op_lookup(&mut self, op: &str, sent_epoch: i64, _sent_ts: Option<i64>) -> TResult<OpAnswer> {
        self.gate()?;
        // the server of spec 0994; `ERI_SIM_NO_LOOKUP=1` runs the same scenarios against a server without it
        if std::env::var("ERI_SIM_NO_LOOKUP").is_ok() {
            return Ok(OpAnswer::Unknown);
        }
        let s = self.srv.borrow();
        if let Some((_, id)) = s.ops.get(op) {
            return Ok(match s.items.get(id) {
                Some(m) => {
                    let (hash, content_rev, place_rev) = s.op_results.get(op).copied().unwrap_or((
                        m.hash,
                        m.content_rev,
                        m.place_rev,
                    ));
                    OpAnswer::Applied {
                        item: Rid(m.id.to_string()),
                        hash,
                        content_rev,
                        place_rev,
                        deleted: !m.alive,
                    }
                }
                None => OpAnswer::Unknown,
            });
        }
        // no record: "never applied" only under the epoch it was sent in (a rebuild forgets the records)
        Ok(if sent_epoch == s.epoch {
            OpAnswer::NotApplied
        } else {
            OpAnswer::Unknown
        })
    }
    fn get(&mut self, id: &Rid, out: &mut dyn Write) -> TResult<()> {
        self.gate()?;
        let s = self.srv.borrow();
        let m = s
            .items
            .get(&rid_num(id))
            .filter(|m| m.alive && !m.is_dir)
            .ok_or(TErr::NotFound)?;
        out.write_all(&m.data).map_err(|e| TErr::Net(e.to_string()))
    }
}
