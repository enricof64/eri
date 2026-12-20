// SPDX-License-Identifier: MPL-2.0
//! The scenario driver: N clients and a server, a seeded script of what people and other writers do,
//! faults (lost requests, lost responses, duplicate delivery, crashes of the client at any
//! checkpoint, a full disk, a vanished folder), then a fault-free healing phase and the invariants
//! of plan section 14:
//!
//! * I1 no loss: every content that existed and was not destroyed by its own owner still exists somewhere
//!   (a folder, the sync trash, the server tree, its versions or its trash);
//! * I2 convergence: after healing every folder equals the server tree (quarantined and blocked paths aside);
//! * I3 the server tree has unique name keys, no cycles, no ghosts; the client's view of it is the same tree;
//! * I4 a request delivered twice has the effect of one;
//! * I5 an edit on one side and a rename on the other never produce a conflict copy;
//! * I6 a crash at any checkpoint is recovered by simply running again;
//! * I7 the journal has no gaps and a resync never resurrects what was deleted.

use super::memfs::MemFs;
use super::model::{ModelHandle, ModelServer};
use super::rng::Rng;
use crate::engine::{Crash, Engine, EngineCfg, EngineErr, Env};
use crate::names::{is_under, key};
use crate::plan::PlanCfg;
use crate::state::MemStore;
use crate::transport::{Changes, Head, Page, PutBase, TErr, TResult, Transport};
use crate::types::{Hash, RItem, Rid};
use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
use std::io::{Read, Write};
use std::rc::Rc;

/// What the simulation needs from a server, whether it is the model or the real store.
/// path -> (is a folder, content hash)
pub type TreeMap = BTreeMap<String, (bool, Option<Hash>)>;

pub trait SimServer {
    fn transport(&self, client: usize) -> Box<dyn Transport>;
    fn admin_put(&mut self, path: &str, data: &[u8]) -> bool;
    fn admin_mkdir(&mut self, path: &str) -> bool;
    fn admin_move(&mut self, from: &str, to: &str) -> bool;
    fn admin_delete(&mut self, path: &str) -> bool;
    /// Drop the journal (and with it the tombstones): every older cursor now gets 410.
    fn compact(&mut self);
    /// Rebuild the index from the tree: a new epoch, and (maybe) new ids.
    fn rebuild(&mut self, new_ids: bool);
    fn set_revoked(&mut self, client: usize, on: bool);
    fn tree(&self) -> TreeMap;
    fn has_hash(&self, h: &Hash) -> bool;
    fn integrity(&self) -> Vec<String>;
    /// A live view of the alive tree (for the ledger of deletions that reached the server).
    fn tree_probe(&self) -> Rc<dyn Fn() -> TreeMap>;
    /// A live reading of the number of journal rows (to prove a duplicate did nothing).
    fn journal_probe(&self) -> Rc<dyn Fn() -> i64>;
    fn journal_len(&self) -> i64 {
        (self.journal_probe())()
    }
}

#[derive(Default)]
pub struct ModelSim {
    pub srv: Rc<RefCell<ModelServer>>,
}

impl ModelSim {
    pub fn new() -> ModelSim {
        ModelSim {
            srv: Rc::new(RefCell::new(ModelServer::new())),
        }
    }
}

impl SimServer for ModelSim {
    fn transport(&self, client: usize) -> Box<dyn Transport> {
        Box::new(ModelHandle {
            srv: self.srv.clone(),
            client,
        })
    }
    fn admin_put(&mut self, path: &str, data: &[u8]) -> bool {
        self.srv
            .borrow_mut()
            .do_put(
                "",
                path,
                None,
                &Hash::of(data),
                data.len() as u64,
                data.to_vec(),
            )
            .is_ok()
    }
    fn admin_mkdir(&mut self, path: &str) -> bool {
        self.srv.borrow_mut().do_mkdir("", path).is_ok()
    }
    fn admin_move(&mut self, from: &str, to: &str) -> bool {
        self.srv.borrow_mut().do_move("", from, to, None).is_ok()
    }
    fn admin_delete(&mut self, path: &str) -> bool {
        self.srv
            .borrow_mut()
            .do_delete("", path, None, None, false)
            .is_ok()
    }
    fn compact(&mut self) {
        self.srv.borrow_mut().compact();
    }
    fn rebuild(&mut self, new_ids: bool) {
        self.srv.borrow_mut().rebuild(new_ids);
    }
    fn set_revoked(&mut self, client: usize, on: bool) {
        let mut s = self.srv.borrow_mut();
        if on {
            s.revoked.insert(client);
        } else {
            s.revoked.remove(&client);
        }
    }
    fn tree(&self) -> TreeMap {
        self.srv.borrow().tree()
    }
    fn has_hash(&self, h: &Hash) -> bool {
        self.srv.borrow().has_hash(h)
    }
    fn integrity(&self) -> Vec<String> {
        self.srv.borrow().integrity()
    }
    fn journal_probe(&self) -> Rc<dyn Fn() -> i64> {
        let s = self.srv.clone();
        Rc::new(move || s.borrow().seq)
    }
    fn tree_probe(&self) -> Rc<dyn Fn() -> TreeMap> {
        let s = self.srv.clone();
        Rc::new(move || s.borrow().tree())
    }
}

// ---- faults ----------------------------------------------------------------------------------

#[derive(Clone, Copy, Default, Debug)]
pub struct NetFaults {
    pub drop_req: u32,
    pub drop_resp: u32,
    pub dup: u32,
}

type Violations = Rc<RefCell<Vec<String>>>;

struct Faulty {
    inner: Box<dyn Transport>,
    rng: Rng,
    f: NetFaults,
    bad: Violations,
    seq: Rc<dyn Fn() -> i64>,
    tree: Rc<dyn Fn() -> TreeMap>,
    deleted_log: Rc<RefCell<BTreeSet<Hash>>>,
    /// What the deleting folder holds: a rename the client could not follow is a delete plus a new file, not a deletion of bytes.
    own: BTreeSet<Hash>,
    /// Uploads whose response was lost after the server applied them.
    lost_acks: Rc<std::cell::Cell<u32>>,
}

impl Faulty {
    fn roll<T>(
        &mut self,
        mutating: bool,
        call: &mut dyn FnMut(&mut dyn Transport) -> TResult<T>,
    ) -> TResult<T>
    where
        T: PartialEq + std::fmt::Debug,
    {
        if self.rng.pct(self.f.drop_req) {
            return Err(TErr::Net("request lost".into()));
        }
        let r = call(&mut *self.inner);
        if mutating && self.rng.pct(self.f.dup) {
            let before = (self.seq)();
            let r2 = call(&mut *self.inner);
            // I4: the second delivery has no effect and answers the same
            if (self.seq)() != before {
                self.bad
                    .borrow_mut()
                    .push("I4: a duplicate delivery wrote the journal again".into());
            }
            if let (Ok(a), Ok(b)) = (&r, &r2)
                && a != b
            {
                self.bad.borrow_mut().push(format!(
                    "I4: duplicate answered differently: {a:?} vs {b:?}"
                ));
            }
        }
        if self.rng.pct(self.f.drop_resp) {
            return Err(TErr::Net("response lost".into()));
        }
        r
    }
}

impl Transport for Faulty {
    fn deleted_evidence(&mut self, hashes: &[Hash]) -> TResult<std::collections::BTreeSet<Hash>> {
        if self.rng.pct(self.f.drop_req) {
            return Err(TErr::Net("lost".into()));
        }
        self.inner.deleted_evidence(hashes)
    }
    fn head(&mut self) -> TResult<Head> {
        if self.rng.pct(self.f.drop_req) {
            return Err(TErr::Net("lost".into()));
        }
        self.inner.head()
    }
    fn list(&mut self, parent: &Rid, after: Option<&str>) -> TResult<Page> {
        if self.rng.pct(self.f.drop_req) {
            return Err(TErr::Net("lost".into()));
        }
        self.inner.list(parent, after)
    }
    fn changes(&mut self, epoch: i64, cursor: i64) -> TResult<Changes> {
        if self.rng.pct(self.f.drop_req) {
            return Err(TErr::Net("lost".into()));
        }
        self.inner.changes(epoch, cursor)
    }
    fn stat(&mut self, id: &Rid) -> TResult<Option<RItem>> {
        if self.rng.pct(self.f.drop_req) {
            return Err(TErr::Net("lost".into()));
        }
        self.inner.stat(id)
    }
    fn mkdir(&mut self, op: &str, path: &str) -> TResult<RItem> {
        self.roll(true, &mut |t| t.mkdir(op, path))
    }
    fn mv(&mut self, op: &str, from: &str, to: &str, base: Option<i64>) -> TResult<RItem> {
        self.roll(true, &mut |t| t.mv(op, from, to, base))
    }
    fn delete(&mut self, op: &str, path: &str, bc: Option<i64>, bd: Option<i64>) -> TResult<RItem> {
        let before = (self.tree)();
        let r = self.roll(true, &mut |t| t.delete(op, path, bc, bd));
        // a delete that reached the server is "on purpose": its bytes must not come back
        let after = (self.tree)();
        for (p, v) in &before {
            if !after.contains_key(p)
                && let (false, Some(h)) = (v.0, v.1)
                && crate::names::is_under(p, path.trim_matches('/'))
                && !self.own.contains(&h)
            {
                self.deleted_log.borrow_mut().insert(h);
            }
        }
        r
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
        let mut bytes = Vec::new();
        body.read_to_end(&mut bytes)
            .map_err(|e| TErr::Net(e.to_string()))?;
        let r = self.roll(true, &mut |t| {
            t.put(op, path, base, hash, size, &mut bytes.as_slice())
        });
        if matches!(&r, Err(TErr::Net(m)) if m == "response lost") {
            self.lost_acks.set(self.lost_acks.get() + 1);
        }
        r
    }
    fn get(&mut self, id: &Rid, out: &mut dyn Write) -> TResult<()> {
        if self.rng.pct(self.f.drop_req) {
            return Err(TErr::Net("lost".into()));
        }
        // a transfer cut in the middle: part of the bytes arrive, then the connection drops
        if self.rng.pct(self.f.drop_resp) {
            let mut tmp = Vec::new();
            self.inner.get(id, &mut tmp)?;
            let _ = out.write_all(&tmp[..tmp.len() / 2]);
            return Err(TErr::Net("cut".into()));
        }
        self.inner.get(id, out)
    }
}

struct SimEnv {
    cps: u32,
    crash_at: Option<u32>,
    ids: u64,
    seed: u64,
    stamps: u64,
}

impl Env for SimEnv {
    fn checkpoint(&mut self, _label: &'static str) -> Result<(), Crash> {
        self.cps += 1;
        if Some(self.cps) == self.crash_at {
            return Err(Crash);
        }
        Ok(())
    }
    fn new_op_id(&mut self) -> String {
        self.ids += 1;
        format!(
            "{:08x}-{:04x}-4{:03x}-8{:03x}-{:012x}",
            (self.seed >> 32) as u32,
            (self.seed & 0xffff) as u16,
            (self.ids >> 12) & 0xfff,
            self.ids & 0xfff,
            self.seed & 0xffff_ffff_ffff
        )
    }
    fn stamp(&mut self) -> String {
        self.stamps += 1;
        format!("s{}", self.stamps)
    }
}

// ---- clients and scenario ------------------------------------------------------------------------

struct Client {
    fs: MemFs,
    store: MemStore,
    engine: Engine,
    last_blocked: Vec<(String, String)>,
    quiet: bool,
}

#[derive(Clone, Debug)]
pub struct Opts {
    pub steps: usize,
    pub faults: bool,
    /// Kill the client at checkpoint `.1` of its `.0`-th sync round (the exhaustive crash sweep).
    pub crash_at: Option<(u32, u32)>,
    pub trace: bool,
    /// Where a failure tells you to replay it: the test file and the replay test in it.
    pub suite: (&'static str, &'static str),
}

impl Default for Opts {
    fn default() -> Self {
        Opts {
            steps: 24,
            faults: true,
            crash_at: None,
            trace: false,
            suite: ("sim_model", "replay"),
        }
    }
}

#[derive(Clone, Debug, Default)]
pub struct Report {
    pub rounds: u64,
    pub ops: u64,
    pub crashes: u64,
    pub resyncs: u64,
    pub conflicts: u64,
    pub quarantined: u64,
    pub checkpoints_last_round: u32,
    pub db_lost: u64,
    pub epoch_moves: u64,
    pub trace: Vec<String>,
}

pub struct Scenario<'a, S: SimServer> {
    seed: u64,
    rng: Rng,
    srv: &'a mut S,
    clients: Vec<Client>,
    opts: Opts,
    created: BTreeSet<Hash>,
    legit_lost: BTreeSet<Hash>,
    deleted: BTreeSet<Hash>,
    deleted_log: Rc<RefCell<BTreeSet<Hash>>>,
    /// Contents renamed on a client without file ids.
    moved_nofid: BTreeSet<Hash>,
    lost_acks: Rc<std::cell::Cell<u32>>,
    counter: u64,
    bad: Violations,
    rep: Report,
    sync_no: u32,
    env_ids: u64,
}

const NAMES: [&str; 9] = [
    "a", "A", "b", "c.txt", "C.txt", "d", "\u{e9}", "e\u{301}", "f.md",
];

impl<S: SimServer> Scenario<'_, S> {
    fn note(&mut self, s: String) {
        if self.opts.trace {
            self.rep.trace.push(s);
        }
    }

    fn content(&mut self) -> Vec<u8> {
        self.counter += 1;
        let r = self.rng.next_u64() % 1000;
        format!("v{}-{r}", self.counter).into_bytes()
    }

    fn new_client(&mut self, ci: bool, no_fid: bool) -> Client {
        let cfg = EngineCfg {
            plan: PlanCfg {
                device: format!("d{}", self.clients.len()),
                ci_volume: ci,
                mass_min: 1000,
                ..PlanCfg::default()
            },
            first_sync: true,
            debug: self.opts.trace,
        };
        let mut store = MemStore::default();
        let engine = Engine::open(&mut store, cfg).expect("open");
        Client {
            fs: MemFs::new(ci, no_fid),
            store,
            engine,
            last_blocked: vec![],
            quiet: false,
        }
    }

    fn pick_dir(&mut self, c: usize) -> String {
        let dirs: Vec<String> = self.clients[c]
            .fs
            .nodes
            .iter()
            .filter(|(_, n)| n.is_dir)
            .map(|(p, _)| p.clone())
            .collect();
        if dirs.is_empty() || self.rng.pct(50) {
            String::new()
        } else {
            self.rng.pick(&dirs).clone()
        }
    }

    fn new_path(&mut self, c: usize) -> String {
        let d = self.pick_dir(c);
        let n = *self.rng.pick(&NAMES);
        if d.is_empty() {
            n.to_owned()
        } else {
            format!("{d}/{n}")
        }
    }

    fn pick_node(&mut self, c: usize, want_file: Option<bool>) -> Option<String> {
        let v: Vec<String> = self.clients[c]
            .fs
            .nodes
            .iter()
            .filter(|(_, n)| want_file.is_none_or(|f| f != n.is_dir))
            .map(|(p, _)| p.clone())
            .collect();
        if v.is_empty() {
            None
        } else {
            Some(self.rng.pick(&v).clone())
        }
    }

    /// The person is about to destroy `hashes` in a folder: bytes nobody else has are theirs to lose.
    fn user_destroys(&mut self, hashes: Vec<Hash>, deleting: bool) {
        for h in hashes {
            if !self.srv.has_hash(&h) {
                self.legit_lost.insert(h);
            }
            let _ = deleting;
        }
    }

    fn hashes_under(&self, c: usize, path: &str) -> Vec<Hash> {
        self.clients[c]
            .fs
            .nodes
            .iter()
            .filter(|(p, n)| is_under(p, path) && !n.is_dir)
            .map(|(_, n)| Hash::of(&n.data))
            .collect()
    }

    fn user_action(&mut self, c: usize) {
        let roll = self.rng.below(100);
        match roll {
            0..=29 => {
                let p = self.new_path(c);
                let data = self.content();
                if self.clients[c].fs.find_pub(&p).is_none()
                    && self.clients[c].fs.user_write(&p, &data)
                {
                    self.created.insert(Hash::of(&data));
                    self.note(format!("c{c} create {p}"));
                }
            }
            30..=49 => {
                if let Some(p) = self.pick_node(c, Some(true)) {
                    let old = self.hashes_under(c, &p);
                    let data = self.content();
                    let safe = self.rng.pct(50);
                    let ok = if safe {
                        self.clients[c].fs.user_safe_save(&p, &data)
                    } else {
                        self.clients[c].fs.user_write(&p, &data)
                    };
                    if ok {
                        self.user_destroys(old, false);
                        self.created.insert(Hash::of(&data));
                        self.note(format!("c{c} edit {p} safe={safe}"));
                    }
                }
            }
            50..=62 => {
                if let Some(p) = self.pick_node(c, None) {
                    let old = self.hashes_under(c, &p);
                    if self.clients[c].fs.user_delete(&p) {
                        self.user_destroys(old, true);
                        self.note(format!("c{c} delete {p}"));
                    }
                }
            }
            63..=82 => {
                if let Some(from) = self.pick_node(c, None) {
                    let to = self.new_path(c);
                    let held = self.hashes_under(c, &from);
                    if self.clients[c].fs.user_rename(&from, &to) {
                        // the person re-asserts these bytes: identity follows the rename, the deletion is void.
                        // A client with no file ids cannot tell a rename from delete + create: for it the bytes are
                        // new for good (documented limit, the planner's safe side), so they leave the ledger for good.
                        if self.clients[c].fs.no_fid {
                            self.moved_nofid.extend(held.iter().copied());
                        }
                        for h in &held {
                            self.deleted.remove(h);
                            self.deleted_log.borrow_mut().remove(h);
                        }
                        self.note(format!("c{c} rename {from} -> {to}"));
                    }
                }
            }
            _ => {
                let p = self.new_path(c);
                if self.clients[c].fs.user_mkdir(&p) {
                    self.note(format!("c{c} mkdir {p}"));
                }
            }
        }
    }

    fn server_action(&mut self) {
        let tree = self.srv.tree();
        let paths: Vec<String> = tree.keys().cloned().collect();
        let dirs: Vec<String> = tree
            .iter()
            .filter(|(_, v)| v.0)
            .map(|(p, _)| p.clone())
            .collect();
        let pick_parent = |rng: &mut Rng| {
            if dirs.is_empty() || rng.pct(50) {
                String::new()
            } else {
                rng.pick(&dirs).clone()
            }
        };
        match self.rng.below(100) {
            0..=39 => {
                let d = pick_parent(&mut self.rng);
                let n = *self.rng.pick(&NAMES);
                let p = if d.is_empty() {
                    n.to_owned()
                } else {
                    format!("{d}/{n}")
                };
                let data = self.content();
                if tree.get(&p).is_none_or(|v| !v.0) && self.srv.admin_put(&p, &data) {
                    self.created.insert(Hash::of(&data));
                    self.note(format!("srv put {p}"));
                }
            }
            40..=64 => {
                if !paths.is_empty() {
                    let p = self.rng.pick(&paths).clone();
                    let gone: Vec<Hash> = tree
                        .iter()
                        .filter(|(q, v)| is_under(q, &p) && !v.0)
                        .filter_map(|(_, v)| v.1)
                        .collect();
                    if self.srv.admin_delete(&p) {
                        self.deleted.extend(gone);
                        self.note(format!("srv delete {p}"));
                    }
                }
            }
            65..=84 => {
                if !paths.is_empty() {
                    let from = self.rng.pick(&paths).clone();
                    let d = pick_parent(&mut self.rng);
                    let n = *self.rng.pick(&NAMES);
                    let to = if d.is_empty() {
                        n.to_owned()
                    } else {
                        format!("{d}/{n}")
                    };
                    if self.srv.admin_move(&from, &to) {
                        self.note(format!("srv move {from} -> {to}"));
                    }
                }
            }
            _ => {
                let d = pick_parent(&mut self.rng);
                let n = *self.rng.pick(&NAMES);
                let p = if d.is_empty() {
                    n.to_owned()
                } else {
                    format!("{d}/{n}")
                };
                if self.srv.admin_mkdir(&p) {
                    self.note(format!("srv mkdir {p}"));
                }
            }
        }
    }

    /// One sync round of client `c`, with faults. A crash restarts the engine from its store.
    fn sync(&mut self, c: usize, faults: bool) {
        self.sync_no += 1;
        let net = if faults && self.opts.faults && self.rng.pct(35) {
            NetFaults {
                drop_req: 6,
                drop_resp: 8,
                dup: 12,
            }
        } else {
            NetFaults::default()
        };
        let crash_at = match self.opts.crash_at {
            Some((n, cp)) if n == self.sync_no => Some(cp),
            Some(_) => None,
            None if faults && self.opts.faults && self.rng.pct(12) => {
                Some(1 + self.rng.below(40) as u32)
            }
            None => None,
        };
        let bad = self.bad.clone();
        let sv: Rc<dyn Fn() -> i64> = self.srv.journal_probe();
        let own: BTreeSet<Hash> = self.clients[c]
            .fs
            .nodes
            .values()
            .filter(|n| !n.is_dir)
            .map(|n| Hash::of(&n.data))
            .collect();
        let mut tr = Faulty {
            inner: self.srv.transport(c),
            rng: Rng::new(self.rng.next_u64()),
            f: net,
            bad,
            seq: sv,
            tree: self.srv.tree_probe(),
            deleted_log: self.deleted_log.clone(),
            own,
            lost_acks: self.lost_acks.clone(),
        };
        let mut env = SimEnv {
            cps: 0,
            crash_at,
            ids: self.env_ids,
            seed: self.seed,
            stamps: self.sync_no as u64 * 1000,
        };
        let cl = &mut self.clients[c];
        let r = cl
            .engine
            .round(&mut tr, &mut cl.fs, &mut cl.store, &mut env);
        self.env_ids = env.ids.max(self.env_ids) + 1;
        self.rep.rounds += 1;
        self.rep.checkpoints_last_round = env.cps;
        if self.opts.trace {
            let t = match &r {
                Ok(x) => format!(
                    "#{} c{c} sync net={net:?} crash={crash_at:?} cps={} planned={} done={} replan={} deferred={} quiet={} net_err={} q={} plan={:?}",
                    self.sync_no,
                    env.cps,
                    x.planned,
                    x.done,
                    x.replanned,
                    x.deferred,
                    x.quiet,
                    x.net_error,
                    x.quarantined,
                    x.plan
                ),
                Err(e) => format!(
                    "#{} c{c} sync net={net:?} crash={crash_at:?} -> {e:?}",
                    self.sync_no
                ),
            };
            if std::env::var("ERI_SIM_LIVE").is_ok() {
                eprintln!("TRACE {t}");
            }
            self.rep.trace.push(t);
        }
        if self.opts.trace
            && std::env::var("ERI_SIM_DUMP")
                .ok()
                .and_then(|v| v.parse::<u32>().ok())
                == Some(self.sync_no)
        {
            let lines: Vec<String> = (0..self.clients.len())
                .flat_map(|c| {
                    let cl = &self.clients[c];
                    vec![
                        format!(
                            "DUMP client {c} fs={:?}",
                            cl.fs
                                .nodes
                                .iter()
                                .map(|(p, n)| (p.clone(), n.fid, n.is_dir))
                                .collect::<Vec<_>>()
                        ),
                        format!(
                            "DUMP q={:?} resync={} base={:?}",
                            cl.engine.st.quarantine.keys().collect::<Vec<_>>(),
                            cl.engine.st.resync.is_some(),
                            cl.engine
                                .st
                                .base
                                .values()
                                .map(|b| (
                                    b.rid.0.clone(),
                                    b.parent.0.clone(),
                                    b.name.clone(),
                                    b.fid
                                ))
                                .collect::<Vec<_>>()
                        ),
                        format!(
                            "DUMP remote={:?}",
                            cl.engine
                                .st
                                .remote
                                .values()
                                .map(|b| (
                                    b.id.0.clone(),
                                    b.parent.as_ref().map(|p| p.0.clone()),
                                    b.name.clone()
                                ))
                                .collect::<Vec<_>>()
                        ),
                    ]
                })
                .collect();
            self.rep.trace.extend(lines);
        }
        match r {
            Ok(rep) => {
                self.rep.ops += rep.done as u64;
                self.rep.quarantined = self.rep.quarantined.max(rep.quarantined as u64);
                if rep.resynced {
                    self.rep.resyncs += 1;
                }
                self.clients[c].last_blocked = rep.blocked.clone();
                self.clients[c].quiet = rep.quiet;
                if rep.guard.is_some() {
                    self.bad
                        .borrow_mut()
                        .push("a mass-delete guard tripped in a small scenario".into());
                }
            }
            Err(EngineErr::Crash) => {
                self.rep.crashes += 1;
                // the process died: memory is gone, the folder and the state store are what they were
                let cl = &mut self.clients[c];
                let cfg = cl.engine.cfg.clone();
                cl.engine = Engine::open(&mut cl.store, cfg).expect("reopen");
                self.clients[c].quiet = false;
            }
            Err(EngineErr::Fatal(e)) => self.bad.borrow_mut().push(format!("engine fatal: {e}")),
        }
    }

    fn heal(&mut self) -> bool {
        for c in 0..self.clients.len() {
            self.clients[c].fs.root_gone = false;
            self.clients[c].fs.full = false;
            self.clients[c].fs.unstable.clear();
            self.srv.set_revoked(c, false);
        }
        for _ in 0..120 {
            let mut all_quiet = true;
            let before = self.srv.journal_len();
            for c in 0..self.clients.len() {
                self.sync(c, false);
                all_quiet &= self.clients[c].quiet;
            }
            if all_quiet && self.srv.journal_len() == before {
                return true;
            }
        }
        false
    }

    fn check(&mut self) {
        let mut bad = self.bad.borrow_mut();
        bad.extend(
            self.srv
                .integrity()
                .into_iter()
                .map(|s| format!("I3 server: {s}")),
        );
        let tree = self.srv.tree();
        // everything that exists somewhere
        let mut held: BTreeSet<Hash> = BTreeSet::new();
        for cl in &self.clients {
            for n in cl.fs.nodes.values().filter(|n| !n.is_dir) {
                held.insert(Hash::of(&n.data));
            }
            for (_, d) in &cl.fs.trash {
                held.insert(Hash::of(d));
            }
        }
        for h in &self.created {
            if !self.legit_lost.contains(h) && !held.contains(h) && !self.srv.has_hash(h) {
                bad.push(format!("I1 data loss: content {h:?} is nowhere"));
            }
        }
        // I2 / I3: folders = server tree (modulo quarantine and blocked names)
        for (i, cl) in self.clients.iter().enumerate() {
            let skip: Vec<String> = cl
                .engine
                .st
                .quarantine
                .keys()
                .cloned()
                .chain(cl.last_blocked.iter().map(|b| b.0.clone()))
                .collect();
            let skipped = |p: &str| skip.iter().any(|s| is_under(p, s) || key(p) == key(s));
            let kp = |p: &str| p.split('/').map(key).collect::<Vec<_>>().join("/");
            // names that collide on a case-folding client are hidden from it, on both sides
            let collide: BTreeSet<String> = if cl.fs.ci {
                let mut groups: BTreeMap<String, Vec<&String>> = BTreeMap::new();
                for p in tree.keys() {
                    groups.entry(kp(p)).or_default().push(p);
                }
                groups
                    .into_iter()
                    .filter(|(_, v)| v.len() > 1)
                    .map(|(k, _)| k)
                    .collect()
            } else {
                BTreeSet::new()
            };
            let hidden = |p: &str| {
                collide.iter().any(|k| {
                    let kk = kp(p);
                    kk == *k || kk.starts_with(&format!("{k}/"))
                })
            };
            let local: TreeMap = cl
                .fs
                .contents()
                .into_iter()
                .filter(|(p, _)| !skipped(p) && !hidden(p))
                .map(|(p, v)| (kp(&p), v))
                .collect();
            // an item the client followed (by file id) into a path it reports as blocked or quarantined is parked, not missing
            let parked: BTreeSet<String> = cl
                .engine
                .st
                .base
                .values()
                .filter_map(|b| {
                    let fid = b.fid?;
                    let (lp, _) = cl
                        .fs
                        .nodes
                        .iter()
                        .find(|(_, n)| !cl.fs.no_fid && n.fid == fid)?;
                    if skipped(lp) {
                        cl.engine.st.rpath(&b.rid).map(|p| kp(&p))
                    } else {
                        None
                    }
                })
                .collect();
            let server: TreeMap = tree
                .iter()
                .filter(|(p, _)| !skipped(p) && !hidden(p) && !parked.contains(&kp(p)))
                .map(|(p, v)| (kp(p), *v))
                .collect();
            if local != server {
                let only_l: Vec<_> = local
                    .iter()
                    .filter(|(k, v)| server.get(*k) != Some(*v))
                    .take(4)
                    .collect();
                let only_s: Vec<_> = server
                    .iter()
                    .filter(|(k, v)| local.get(*k) != Some(*v))
                    .take(4)
                    .collect();
                bad.push(format!("I2 client {i} does not converge: local-only/different {only_l:?}; server-only/different {only_s:?}"));
            }
            // the client's view of the server tree is the server tree
            let view: TreeMap = cl
                .engine
                .st
                .remote
                .values()
                .filter_map(|r| {
                    cl.engine
                        .st
                        .rpath(&r.id)
                        .map(|p| (kp(&p), (r.is_dir, r.hash)))
                })
                .collect();
            let all_server: TreeMap = tree.iter().map(|(p, v)| (kp(p), *v)).collect();
            if view != all_server && cl.quiet {
                bad.push(format!(
                    "I3 client {i}: its view of the server tree differs from the tree"
                ));
            }
            for (rid, b) in &cl.engine.st.base {
                if !cl.engine.st.remote.contains_key(rid) {
                    bad.push(format!(
                        "I3 client {i}: ghost base entry {} ({rid:?})",
                        b.name
                    ));
                }
            }
        }
        // I7: nothing deleted on purpose came back
        let gone: BTreeSet<Hash> = self
            .deleted
            .union(&self.deleted_log.borrow())
            .copied()
            .collect();
        for (p, v) in &tree {
            if let Some(h) = v.1
                && gone.contains(&h)
                && !self.moved_nofid.contains(&h)
            {
                bad.push(format!(
                    "I7 resurrection: {p} carries content that was deleted on purpose"
                ));
            }
        }
    }
}

/// Run one scenario. `Err` carries every violation and how to replay it.
pub fn run_scenario<S: SimServer>(seed: u64, srv: &mut S, opts: &Opts) -> Result<Report, String> {
    let mut rng = Rng::new(seed);
    let n_clients = 2 + rng.below(2);
    let flags: Vec<(bool, bool)> = (0..n_clients).map(|_| (rng.pct(35), rng.pct(20))).collect();
    let mut sc = Scenario {
        seed,
        rng,
        srv,
        clients: vec![],
        opts: opts.clone(),
        created: BTreeSet::new(),
        legit_lost: BTreeSet::new(),
        deleted: BTreeSet::new(),
        deleted_log: Rc::new(RefCell::new(BTreeSet::new())),
        moved_nofid: BTreeSet::new(),
        lost_acks: Rc::new(std::cell::Cell::new(0)),
        counter: 0,
        bad: Rc::new(RefCell::new(vec![])),
        rep: Report::default(),
        sync_no: 0,
        env_ids: 0,
    };
    for (ci, nf) in flags {
        let c = sc.new_client(ci, nf);
        sc.clients.push(c);
    }
    let i5 = seed.is_multiple_of(16);
    if i5 {
        sc.disjoint_scenario();
    } else {
        for _ in 0..opts.steps {
            let c = sc.rng.below(sc.clients.len());
            match sc.rng.below(100) {
                0..=39 => sc.user_action(c),
                40..=69 => sc.sync(c, true),
                70..=79 => sc.server_action(),
                80..=82 => {
                    sc.rep.epoch_moves += 1;
                    sc.srv.compact()
                }
                83..=84 => {
                    let ni = sc.rng.pct(50);
                    sc.srv.rebuild(ni);
                    sc.rep.epoch_moves += 1;
                    sc.note(format!("rebuild new_ids={ni}"));
                }
                85..=86 => {
                    // the client's database is lost (new install, restored backup)
                    let (ci, nf) = (sc.clients[c].fs.ci, sc.clients[c].fs.no_fid);
                    let cfg = EngineCfg {
                        first_sync: false,
                        ..sc.clients[c].engine.cfg.clone()
                    };
                    let _ = (ci, nf);
                    sc.clients[c].store = MemStore::default();
                    sc.clients[c].engine =
                        Engine::open(&mut sc.clients[c].store, cfg).expect("open");
                    sc.rep.db_lost += 1;
                    sc.note(format!("c{c} database lost"));
                }
                87..=88 => {
                    let on = sc.rng.pct(60);
                    sc.srv.set_revoked(c, on);
                    sc.note(format!("revoke c{c} {on}"));
                }
                89 => {
                    sc.clients[c].fs.root_gone = !sc.clients[c].fs.root_gone;
                }
                90..=91 => {
                    sc.clients[c].fs.full = !sc.clients[c].fs.full;
                }
                92 => {
                    if let Some(p) = sc.pick_node(c, Some(true)) {
                        sc.clients[c].fs.unstable.insert(p);
                    }
                }
                _ => sc.user_action(c),
            }
        }
    }
    let converged = sc.heal();
    if !converged {
        sc.bad
            .borrow_mut()
            .push("no convergence after 120 healing passes".into());
    }
    sc.check();
    if i5 {
        sc.check_no_spurious_conflict();
    }
    let bad = sc.bad.borrow().clone();
    let crash = opts
        .crash_at
        .map_or(String::new(), |(r, c)| format!("ERI_SIM_CRASH={r}:{c} "));
    if bad.is_empty() {
        Ok(sc.rep)
    } else {
        Err(format!(
            "SIM_SEED={seed} failed:\n  {}\ntags: resync={} quarantine={} crash={} dblost={} epoch_moves={} lostack={}\nreplay: {crash}ERI_SIM_SEED={seed} ERI_SIM_TRACE=1 cargo test -p eri-sync-core --test {} {} -- --nocapture\ntrace:\n  {}",
            bad.join("\n  "),
            sc.rep.resyncs,
            sc.rep.quarantined,
            sc.rep.crashes,
            sc.rep.db_lost,
            sc.rep.epoch_moves,
            sc.lost_acks.get(),
            opts.suite.0,
            opts.suite.1,
            sc.rep.trace.join("\n  ")
        ))
    }
}

impl<S: SimServer> Scenario<'_, S> {
    /// I5: an edit on one side and a rename (or a folder move) on the other are not a conflict.
    fn disjoint_scenario(&mut self) {
        let a = 0;
        let b = 1;
        // a shared file in a folder, synced everywhere
        self.clients[a].fs.user_mkdir("dir");
        let d1 = self.content();
        self.clients[a].fs.user_write("dir/f.txt", &d1);
        self.created.insert(Hash::of(&d1));
        let d2 = self.content();
        self.clients[a].fs.user_write("g.txt", &d2);
        self.created.insert(Hash::of(&d2));
        self.heal();
        // A edits both files; B renames one and moves the folder
        let e1 = self.content();
        self.clients[a].fs.user_write("dir/f.txt", &e1);
        self.created.insert(Hash::of(&e1));
        let e2 = self.content();
        self.clients[a].fs.user_safe_save("g.txt", &e2);
        self.created.insert(Hash::of(&e2));
        let renamed = self.clients[b].fs.user_rename("g.txt", "g-renamed.txt");
        let moved = self.clients[b].fs.user_rename("dir", "dir2");
        let order = [a, b, a, b];
        let first_b = self.rng.pct(50);
        for (i, c) in order.iter().enumerate() {
            let c = if first_b { 1 - *c } else { *c };
            let f = i % 2 == 0 && self.rng.pct(30);
            self.sync(c, f);
        }
        let _ = (renamed, moved);
    }

    fn check_no_spurious_conflict(&mut self) {
        for (i, cl) in self.clients.iter().enumerate() {
            for p in cl.fs.nodes.keys() {
                if p.contains("(conflict") {
                    self.bad
                        .borrow_mut()
                        .push(format!("I5 spurious conflict copy at client {i}: {p}"));
                }
            }
        }
    }
}

impl MemFs {
    pub fn find_pub(&self, path: &str) -> Option<String> {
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
}
