// SPDX-License-Identifier: MPL-2.0
//! The REAL server code behind the simulation's seams: `eri_files_core::Store` (the one commit path
//! of eri-files-server) in-process, through the same calls `api.rs` makes. Network faults are the
//! simulation's job; crashes inside the commit are covered by the store's own `crash_tests.rs` and by
//! `bins/eri-files-server/tests/chaos.rs` (`kill -9` of the real binary).

#![allow(dead_code)]

use eri_files_core::model::hex;
use eri_files_core::store::StoreConfig;
use eri_files_core::{Actor, Base, DirGuard, Error, Meta, OpCtx, Put, SpaceInfo, Store};
use eri_sync_core::sim::SimServer;
use eri_sync_core::transport::{Changes, Head, Page, PutBase, TErr, TResult, Transport};
use eri_sync_core::types::{Hash, RItem, Rid};
use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
use std::io::{Read, Write};
use std::path::PathBuf;
use std::rc::Rc;
use std::sync::Arc;

static N: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

pub fn tmp(tag: &str) -> PathBuf {
    let base = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    let p = base.join(format!(
        "erisync-{tag}-{}-{}",
        std::process::id(),
        N.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
    ));
    std::fs::create_dir_all(&p).expect("tmp dir");
    p
}

pub struct Inner {
    pub dir: PathBuf,
    pub store: Arc<Store>,
    pub space: String,
    pub revoked: BTreeSet<usize>,
    pub page: usize,
}

impl Inner {
    pub fn sp(&self) -> SpaceInfo {
        self.store.space(&self.space).expect("space")
    }
}

impl Drop for Inner {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn rel(p: &str) -> Vec<String> {
    p.split('/')
        .filter(|c| !c.is_empty())
        .map(str::to_owned)
        .collect()
}

pub fn terr(e: Error) -> TErr {
    match e {
        Error::NotFound => TErr::NotFound,
        Error::ParentMissing => TErr::ParentMissing,
        Error::NameExists => TErr::NameExists,
        Error::Stale(c) => TErr::Stale(c.map(|m| Box::new(ritem_of(&Store_placeholder(), &m)))),
        Error::Cycle => TErr::Cycle,
        Error::SizeMismatch { .. } | Error::HashMismatch => TErr::HashMismatch,
        Error::Quota { .. } | Error::NoSpace => TErr::NoSpace,
        Error::InvalidName => TErr::InvalidName,
        Error::OpIdReused => TErr::OpIdReused,
        Error::DirRevRequired => TErr::DirRevRequired,
        Error::Resync => TErr::Resync,
        other => TErr::Other(format!("{other}")),
    }
}

// the Stale payload needs the parent uid; the sim only compares kinds, so a payload without the parent is enough
#[allow(non_snake_case)]
fn Store_placeholder() -> Option<()> {
    None
}

fn hash_of(m: &Meta) -> Option<Hash> {
    m.hash
        .as_ref()
        .and_then(|h| <[u8; 32]>::try_from(h.as_slice()).ok())
        .map(Hash)
}

fn ritem_of(_: &Option<()>, m: &Meta) -> RItem {
    RItem {
        id: Rid(m.uid_string()),
        parent: None,
        name: m.name.clone(),
        is_dir: m.is_dir,
        hash: hash_of(m),
        size: m.size,
        content_rev: m.content_rev,
        place_rev: m.place_rev,
        dir_rev: m.dir_rev,
        etag: m.etag(),
    }
}

fn ritem(store: &Store, m: &Meta) -> RItem {
    let mut r = ritem_of(&None, m);
    if m.parent != 0 {
        r.parent = store
            .get(m.parent)
            .ok()
            .flatten()
            .map(|p| Rid(p.uid_string()));
    }
    r
}

fn uid(id: &Rid) -> Option<[u8; 16]> {
    uuid_parse(&id.0)
}

fn uuid_parse(s: &str) -> Option<[u8; 16]> {
    let h: String = s.chars().filter(|c| *c != '-').collect();
    let v = eri_files_core::model::parse_hex(&h)?;
    <[u8; 16]>::try_from(v.as_slice()).ok()
}

fn op_ctx(op: &str, fp: String) -> Option<OpCtx> {
    if op.is_empty() {
        None
    } else {
        Some(OpCtx {
            id: op.to_ascii_lowercase(),
            fingerprint: fp,
        })
    }
}

#[derive(Clone)]
pub struct StoreHandle {
    pub inner: Rc<RefCell<Inner>>,
    pub client: usize,
}

impl StoreHandle {
    fn gate(&self) -> TResult<()> {
        if self.inner.borrow().revoked.contains(&self.client) {
            Err(TErr::Forbidden)
        } else {
            Ok(())
        }
    }
}

impl Transport for StoreHandle {
    /// The store's own `reconcile` (what `POST /reconcile` runs), asked about a path that does not exist.
    fn deleted_evidence(&mut self, hashes: &[Hash]) -> TResult<BTreeSet<Hash>> {
        self.gate()?;
        let i = self.inner.borrow();
        let sp = i.sp();
        let files: Vec<eri_files_core::sync::LocalFile> = hashes
            .iter()
            .map(|h| eri_files_core::sync::LocalFile {
                path: format!(".eri-probe/{}", h.hex()),
                hash: h.0.to_vec(),
                mtime_ns: 0,
            })
            .collect();
        let v = i.store.reconcile(&sp, &files, None).map_err(terr)?;
        Ok(hashes.iter().zip(v).filter(|(_, v)| matches!(v, eri_files_core::sync::Verdict::Quarantine(w) if *w == eri_files_core::sync::WHY_DELETED)).map(|(h, _)| *h).collect())
    }
    fn head(&mut self) -> TResult<Head> {
        self.gate()?;
        let i = self.inner.borrow();
        let sp = i.sp();
        let (_, head) = i
            .store
            .changes(sp.id, sp.epoch, i64::MAX - 1, 1)
            .map_err(terr)?;
        let root = i
            .store
            .get(sp.root_item)
            .map_err(terr)?
            .ok_or(TErr::NotFound)?;
        Ok(Head {
            epoch: sp.epoch,
            seq: head,
            root: Rid(root.uid_string()),
        })
    }
    fn list(&mut self, parent: &Rid, after: Option<&str>) -> TResult<Page> {
        self.gate()?;
        let i = self.inner.borrow();
        let sp = i.sp();
        let dir = i
            .store
            .get_uid(&uid(parent).ok_or(TErr::NotFound)?)
            .map_err(terr)?
            .filter(|m| m.space == sp.id && m.is_dir)
            .ok_or(TErr::NotFound)?;
        let kids = i.store.children(dir.id).map_err(terr)?;
        let kids: Vec<&Meta> = kids
            .iter()
            .filter(|k| after.is_none_or(|a| k.name.as_str() > a))
            .collect();
        let more = kids.len() > i.page;
        let items: Vec<RItem> = kids
            .iter()
            .take(i.page)
            .map(|m| ritem(&i.store, m))
            .collect();
        let next = if more {
            items.last().map(|x| x.name.clone())
        } else {
            None
        };
        Ok(Page { items, next })
    }
    fn changes(&mut self, epoch: i64, cursor: i64) -> TResult<Changes> {
        self.gate()?;
        let i = self.inner.borrow();
        let sp = i.sp();
        let (rows, head) = i
            .store
            .changes(sp.id, epoch, cursor, i.page + 2)
            .map_err(terr)?;
        let last = rows.last().map_or(cursor, |c| c.seq);
        let touched = rows.iter().map(|c| Rid(uuid_str(&c.item))).collect();
        Ok(Changes {
            epoch: sp.epoch,
            touched,
            cursor: last,
            more: last < head,
        })
    }
    fn op_lookup(
        &mut self,
        op: &str,
        sent_epoch: i64,
        _sent_ts: Option<i64>,
    ) -> TResult<eri_sync_core::transport::OpAnswer> {
        use eri_sync_core::transport::OpAnswer;
        self.gate()?;
        if std::env::var("ERI_SIM_NO_LOOKUP").is_ok() {
            return Ok(OpAnswer::Unknown);
        }
        let i = self.inner.borrow();
        let sp = i.sp();
        Ok(match i.store.op_lookup(sp.id, op).map_err(terr)? {
            eri_files_core::maint::OpLookup::Applied(r) => OpAnswer::Applied {
                item: Rid(r.item),
                hash: r.hash.as_deref().and_then(Hash::from_hex),
                content_rev: r.content_rev,
                place_rev: r.place_rev,
                deleted: r.deleted,
            },
            eri_files_core::maint::OpLookup::Unknown { epoch, .. } if epoch == sent_epoch => {
                OpAnswer::NotApplied
            }
            eri_files_core::maint::OpLookup::Unknown { .. } => OpAnswer::Unknown,
        })
    }
    fn stat(&mut self, id: &Rid) -> TResult<Option<RItem>> {
        self.gate()?;
        let i = self.inner.borrow();
        let sp = i.sp();
        let Some(u) = uid(id) else { return Ok(None) };
        Ok(i.store
            .get_uid(&u)
            .map_err(terr)?
            .filter(|m| m.space == sp.id)
            .map(|m| ritem(&i.store, &m)))
    }
    fn mkdir(&mut self, op: &str, path: &str) -> TResult<RItem> {
        self.gate()?;
        let i = self.inner.borrow();
        let sp = i.sp();
        let r = rel(path);
        let ctx = op_ctx(op, format!("mkdir|{}", r.join("/")));
        let m = i
            .store
            .commit_mkdir_op(&sp, &r, &Actor::new("sync"), ctx.as_ref())
            .map_err(terr)?;
        Ok(ritem(&i.store, &m))
    }
    fn mv(
        &mut self,
        op: &str,
        from: &str,
        to: &str,
        base_place_rev: Option<i64>,
    ) -> TResult<RItem> {
        self.gate()?;
        let i = self.inner.borrow();
        let sp = i.sp();
        let (f, t) = (rel(from), rel(to));
        let ctx = op_ctx(
            op,
            format!("move|{}|{}|{base_place_rev:?}", f.join("/"), t.join("/")),
        );
        let base = Base::Revs {
            item: None,
            content: None,
            place: base_place_rev,
        };
        let m = i
            .store
            .commit_move_op(&sp, &f, &t, false, &base, &Actor::new("sync"), ctx.as_ref())
            .map_err(terr)?;
        Ok(ritem(&i.store, &m))
    }
    fn delete(&mut self, op: &str, path: &str, bc: Option<i64>, bd: Option<i64>) -> TResult<RItem> {
        self.gate()?;
        let i = self.inner.borrow();
        let sp = i.sp();
        let r = rel(path);
        let ctx = op_ctx(op, format!("delete|{}|{bc:?}|{bd:?}", r.join("/")));
        let base = Base::Revs {
            item: None,
            content: bc,
            place: None,
        };
        let m = i
            .store
            .commit_delete_op(
                &sp,
                &r,
                &base,
                &Actor::new("sync"),
                ctx.as_ref(),
                DirGuard::Required(bd),
            )
            .map_err(terr)?;
        Ok(ritem(&i.store, &m))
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
        let i = self.inner.borrow();
        let sp = i.sp();
        let r = rel(path);
        let staged = i.store.stage_path(&sp);
        std::fs::write(&staged, &bytes).map_err(|e| TErr::Other(e.to_string()))?;
        let b = match base {
            PutBase::Create => Base::IfNoneMatch,
            PutBase::Etag(e) => Base::IfMatch(e.clone()),
        };
        let ctx = op_ctx(op, format!("put|{}|{size}|{}", r.join("/"), hash.hex()));
        let a = Actor::new("sync");
        let mut o = Put::new(&b, &a);
        o.expected_size = Some(size);
        o.expected_hash = Some(&hash.0);
        o.op = ctx.as_ref();
        let m = i.store.commit_put(&sp, &r, &staged, &o).map_err(terr)?;
        Ok(ritem(&i.store, &m))
    }
    fn get(&mut self, id: &Rid, out: &mut dyn Write) -> TResult<()> {
        self.gate()?;
        let i = self.inner.borrow();
        let sp = i.sp();
        let m = i
            .store
            .get_uid(&uid(id).ok_or(TErr::NotFound)?)
            .map_err(terr)?
            .filter(|m| m.space == sp.id && !m.is_dir)
            .ok_or(TErr::NotFound)?;
        let p = i
            .store
            .phys(&sp, &i.store.path_of(m.id).map_err(terr)?)
            .ok_or(TErr::NotFound)?;
        let b = std::fs::read(p).map_err(|_| TErr::NotFound)?;
        out.write_all(&b).map_err(|e| TErr::Net(e.to_string()))
    }
}

fn uuid_str(u: &[u8; 16]) -> String {
    let h = hex(u);
    format!(
        "{}-{}-{}-{}-{}",
        &h[0..8],
        &h[8..12],
        &h[12..16],
        &h[16..20],
        &h[20..32]
    )
}

pub struct RealSim {
    pub inner: Rc<RefCell<Inner>>,
}

impl RealSim {
    pub fn new() -> RealSim {
        let dir = tmp("real");
        let store = Arc::new(
            Store::open(vec![("main".into(), dir.clone())], StoreConfig::default())
                .expect("open store"),
        );
        store
            .add_space("sim", "personal", "alice", "main", None)
            .expect("space");
        RealSim {
            inner: Rc::new(RefCell::new(Inner {
                dir,
                store,
                space: "sim".into(),
                revoked: BTreeSet::new(),
                page: 3,
            })),
        }
    }

    pub fn handle(&self, client: usize) -> StoreHandle {
        StoreHandle {
            inner: self.inner.clone(),
            client,
        }
    }
}

impl Default for RealSim {
    fn default() -> Self {
        RealSim::new()
    }
}

fn put_any(i: &Inner, path: &str, data: &[u8]) -> bool {
    let sp = i.sp();
    let staged = i.store.stage_path(&sp);
    if std::fs::write(&staged, data).is_err() {
        return false;
    }
    let (b, a) = (Base::Any, Actor::new("webdav"));
    i.store
        .commit_put(&sp, &rel(path), &staged, &Put::new(&b, &a))
        .is_ok()
}

fn walk(i: &Inner, dir: i64, prefix: &str, out: &mut BTreeMap<String, (bool, Option<Hash>)>) {
    for c in i.store.children(dir).unwrap_or_default() {
        let p = if prefix.is_empty() {
            c.name.clone()
        } else {
            format!("{prefix}/{}", c.name)
        };
        out.insert(p.clone(), (c.is_dir, hash_of(&c)));
        if c.is_dir {
            walk(i, c.id, &p, out);
        }
    }
}

impl SimServer for RealSim {
    fn transport(&self, client: usize) -> Box<dyn Transport> {
        Box::new(self.handle(client))
    }
    fn admin_put(&mut self, path: &str, data: &[u8]) -> bool {
        put_any(&self.inner.borrow(), path, data)
    }
    fn admin_mkdir(&mut self, path: &str) -> bool {
        let i = self.inner.borrow();
        i.store
            .commit_mkdir(&i.sp(), &rel(path), &Actor::new("webdav"))
            .is_ok()
    }
    fn admin_move(&mut self, from: &str, to: &str) -> bool {
        let i = self.inner.borrow();
        i.store
            .commit_move(
                &i.sp(),
                &rel(from),
                &rel(to),
                false,
                &Base::Any,
                &Actor::new("webdav"),
            )
            .is_ok()
    }
    fn admin_delete(&mut self, path: &str) -> bool {
        let i = self.inner.borrow();
        i.store
            .commit_delete(&i.sp(), &rel(path), &Base::Any, &Actor::new("webdav"))
            .is_ok()
    }
    fn compact(&mut self) {
        // the server's own compaction: every journal row up to now goes and the horizon moves, so a client behind it resyncs
        let i = self.inner.borrow();
        let _ = i.store.compact_journal(&i.sp(), 0);
    }
    fn rebuild(&mut self, _new_ids: bool) {
        // the real rebuild keeps ids where path and hash still match, so "new ids" is not a thing it can do
        let mut i = self.inner.borrow_mut();
        let vols = vec![("main".to_owned(), i.dir.clone())];
        let old = i.store.clone();
        drop(old);
        if let Ok((s, _)) = eri_files_core::maint::rebuild(vols, StoreConfig::default()) {
            i.store = Arc::new(s);
        }
    }
    fn set_revoked(&mut self, client: usize, on: bool) {
        let mut i = self.inner.borrow_mut();
        if on {
            i.revoked.insert(client);
        } else {
            i.revoked.remove(&client);
        }
    }
    fn tree(&self) -> BTreeMap<String, (bool, Option<Hash>)> {
        let i = self.inner.borrow();
        let mut out = BTreeMap::new();
        walk(&i, i.sp().root_item, "", &mut out);
        out
    }
    fn has_hash(&self, h: &Hash) -> bool {
        let i = self.inner.borrow();
        let sp = i.sp();
        i.store
            .read(|c| {
                Ok(c.query_row(
                    "SELECT EXISTS(SELECT 1 FROM item WHERE space=?1 AND hash=?2) OR EXISTS(SELECT 1 FROM version WHERE space=?1 AND hash=?2)",
                    rusqlite::params![sp.id, h.0.to_vec()],
                    |r| r.get::<_, bool>(0),
                )?)
            })
            .unwrap_or(false)
            || on_disk(&i.dir.join(".eri"), h)
    }
    fn integrity(&self) -> Vec<String> {
        let t = self.tree();
        let mut bad = Vec::new();
        let mut seen = BTreeSet::new();
        for p in t.keys() {
            let k: Vec<String> = p.split('/').map(eri_sync_core::names::key).collect();
            if !seen.insert(k.join("/")) {
                bad.push(format!("duplicate name key: {p}"));
            }
            if let Some((parent, _)) = p.rsplit_once('/')
                && !t.get(parent).is_some_and(|v| v.0)
            {
                bad.push(format!("ghost: {p} has no live parent"));
            }
        }
        bad
    }
    fn journal_probe(&self) -> Rc<dyn Fn() -> i64> {
        let i = self.inner.clone();
        Rc::new(move || {
            let i = i.borrow();
            let sp = i.sp();
            i.store
                .changes(sp.id, sp.epoch, i64::MAX - 1, 1)
                .map(|(_, h)| h)
                .unwrap_or(0)
        })
    }
    fn tree_probe(&self) -> Rc<dyn Fn() -> BTreeMap<String, (bool, Option<Hash>)>> {
        let i = self.inner.clone();
        Rc::new(move || {
            let i = i.borrow();
            let mut out = BTreeMap::new();
            walk(&i, i.sp().root_item, "", &mut out);
            out
        })
    }
}

/// Versions and the trash are plain files under `.eri/` (they survive a rebuild of the index): look there too.
fn on_disk(dir: &std::path::Path, h: &Hash) -> bool {
    for sub in ["versions", "trash"] {
        let mut stack = vec![dir.join(sub)];
        while let Some(d) = stack.pop() {
            let Ok(rd) = std::fs::read_dir(&d) else {
                continue;
            };
            for e in rd.flatten() {
                let p = e.path();
                if p.is_dir() {
                    stack.push(p);
                } else if std::fs::read(&p).is_ok_and(|b| Hash::of(&b) == *h) {
                    return true;
                }
            }
        }
    }
    false
}
