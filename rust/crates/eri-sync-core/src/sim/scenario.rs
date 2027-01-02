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
//! * I7 the journal has no gaps and a resync never resurrects what was deleted;
//! * I8 (with `Opts::no_delete`, where nothing is deleted on purpose) no file is ever held as `deleted_on_server` and no
//!   content ends only in the server's trash or versions.
//! * with `Opts::fs_faults`, the folder also fails (entries become unreadable, folders are replaced by symlinks, a
//!   permission goes in the middle of a round): nothing is ever deleted on the server at or below an entry the client's scan
//!   could not read, the client never calls its folder on (or through) such an entry, and once everything is readable again
//!   the ordinary invariants hold.

use super::memfs::MemFs;
use super::model::{ModelHandle, ModelServer};
use super::rng::Rng;
use super::schedule::{Schedule, Step};
use crate::engine::{Crash, Engine, EngineCfg, EngineErr, Env};
use crate::names::{is_under, key};
use crate::plan::PlanCfg;
use crate::state::MemStore;
use crate::transport::{Changes, Head, Page, PutBase, TErr, TResult, Transport};
use crate::types::{Hash, RItem, Rid, Unreadable};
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
    /// Which client request first sent some bytes to the server's trash or versions (what an I8 failure names).
    trash_log: Rc<RefCell<BTreeMap<Hash, String>>>,
    client: usize,
    /// What the client's folder could not read when the round began: never deleted on the server.
    held: Vec<String>,
}

impl Faulty {
    /// Note the bytes a mutation took out of the server's tree (into its trash or versions).
    fn note_gone(&self, what: &str, before: &TreeMap) {
        let after = (self.tree)();
        let alive: BTreeSet<Hash> = after.values().filter_map(|v| v.1).collect();
        let mut log = self.trash_log.borrow_mut();
        for v in before.values() {
            if let (false, Some(h)) = (v.0, v.1)
                && !alive.contains(&h)
            {
                log.entry(h)
                    .or_insert_with(|| format!("client {} {what}", self.client));
            }
        }
    }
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
    fn op_lookup(
        &mut self,
        op: &str,
        sent_epoch: i64,
        sent_ts: Option<i64>,
    ) -> TResult<crate::transport::OpAnswer> {
        if self.rng.pct(self.f.drop_req) {
            return Err(TErr::Net("lost".into()));
        }
        self.inner.op_lookup(op, sent_epoch, sent_ts)
    }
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
        let p = path.trim_matches('/');
        if let Some(h) = self.held.iter().find(|h| is_under(p, h)) {
            self.bad.borrow_mut().push(format!(
                "A1: deleted {p} on the server, at or below {h}, which the folder could not read"
            ));
        }
        let before = (self.tree)();
        let r = self.roll(true, &mut |t| t.delete(op, path, bc, bd));
        self.note_gone(&format!("delete {path} op={op}"), &before);
        // a delete that reached the server is "on purpose": its bytes must not come back
        let after = (self.tree)();
        let alive: BTreeSet<Hash> = after.values().filter_map(|v| v.1).collect();
        for (p, v) in &before {
            if !after.contains_key(p)
                && !v.1.is_some_and(|h| alive.contains(&h))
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
        let before = (self.tree)();
        let r = self.roll(true, &mut |t| {
            t.put(op, path, base, hash, size, &mut bytes.as_slice())
        });
        self.note_gone(&format!("put {path} {base:?} op={op}"), &before);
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
    /// The generator without deletions: people create, edit, rename and move files and folders (folder moves racing file
    /// moves into them on another client), the server's other writers only create and move, and clients are killed often.
    /// Nothing is ever deleted, so no byte may end in the server's trash and no file may be held as `deleted_on_server`.
    pub no_delete: bool,
    /// The folders fail too: unreadable entries (permission, I/O, cloud placeholder), symlinks in place of entries, a
    /// permission taken away in the middle of a round. Off by default, so the recorded seeds keep their streams.
    pub fs_faults: bool,
    /// The mass-delete guard as shipped (floor, share, cap, and every deletion of a resync held), with a person who confirms
    /// each held set by its digest at the next round. Off by default (the guard is then out of the way, as it always was here).
    pub guard: bool,
}

impl Default for Opts {
    fn default() -> Self {
        Opts {
            steps: 24,
            faults: true,
            crash_at: None,
            trace: false,
            suite: ("sim_model", "replay"),
            no_delete: false,
            fs_faults: false,
            guard: false,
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
    /// Clients that end with operations "not synced on this device" (given up on after rounds without progress).
    pub parked: u64,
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
    /// Bytes a person moved out of a folder (and left a symlink in their place): they exist, outside every folder.
    outside: BTreeSet<Hash>,
    deleted: BTreeSet<Hash>,
    /// Bytes somebody destroyed on purpose, by any route: a person's delete or edit, a delete or an overwrite by another writer.
    /// Only these may legitimately be in a server trash or held as `deleted_on_server` (the phantom-delete oracle, I8).
    destroyed: BTreeSet<Hash>,
    deleted_log: Rc<RefCell<BTreeSet<Hash>>>,
    lost_acks: Rc<std::cell::Cell<u32>>,
    trash_log: Rc<RefCell<BTreeMap<Hash, String>>>,
    counter: u64,
    bad: Violations,
    rep: Report,
    sync_no: u32,
    env_ids: u64,
    /// The concrete steps taken so far (a schedule the shrinker can replay without the random stream).
    rec: Vec<Step>,
}

/// Consecutive quiet, fault-free passes (journal unchanged) that count as quiescence.
const QUIET_TAIL: u32 = 3;

/// Why a path may legitimately stay out of agreement (everything else is a failure).
const LEGIT_BLOCKED: [&str; 3] = ["name_collision", "invalid_name", "hidden_to_ci_client"];

fn legit_blocked(why: &str) -> bool {
    LEGIT_BLOCKED.contains(&why) || why.starts_with("not_synced_here")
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
                // the simulation checks convergence and loss; holding deletions for a person is the guard's job, tested on
                // its own (tests/mass_guard.rs), and here only with `Opts::guard`
                mass_min: if self.opts.guard {
                    PlanCfg::default().mass_min
                } else {
                    1000
                },
                hold_resync_deletes: self.opts.guard,
                ..PlanCfg::default()
            },
            first_sync: true,
            debug: self.opts.trace,
        };
        let mut store = MemStore::default();
        let engine = Engine::open(&mut store, cfg).expect("open");
        let mut fs = MemFs::new(ci, no_fid);
        fs.settle = self.opts.no_delete;
        Client {
            fs,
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
            self.destroyed.insert(h);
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

    // ---- generation: a step is chosen from the random stream and the live state, then executed ----

    fn gen_user(&mut self, c: usize) -> Option<Step> {
        match self.rng.below(100) {
            0..=29 => {
                let path = self.new_path(c);
                let data = self.content();
                Some(Step::Create { c, path, data })
            }
            30..=49 => {
                let path = self.pick_node(c, Some(true))?;
                let data = self.content();
                let safe = self.rng.pct(50);
                Some(Step::Edit {
                    c,
                    path,
                    data,
                    safe,
                })
            }
            50..=62 => Some(Step::Delete {
                c,
                path: self.pick_node(c, None)?,
            }),
            63..=82 => {
                let from = self.pick_node(c, None)?;
                let to = self.new_path(c);
                Some(Step::Rename { c, from, to })
            }
            _ => Some(Step::Mkdir {
                c,
                path: self.new_path(c),
            }),
        }
    }

    fn gen_server(&mut self) -> Option<Step> {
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
        let join = |d: String, n: &str| {
            if d.is_empty() {
                n.to_owned()
            } else {
                format!("{d}/{n}")
            }
        };
        match self.rng.below(100) {
            0..=39 => {
                let d = pick_parent(&mut self.rng);
                let n = *self.rng.pick(&NAMES);
                let path = join(d, n);
                let data = self.content();
                Some(Step::SrvPut { path, data })
            }
            40..=64 => {
                if paths.is_empty() {
                    return None;
                }
                Some(Step::SrvDelete {
                    path: self.rng.pick(&paths).clone(),
                })
            }
            65..=84 => {
                if paths.is_empty() {
                    return None;
                }
                let from = self.rng.pick(&paths).clone();
                let d = pick_parent(&mut self.rng);
                let n = *self.rng.pick(&NAMES);
                Some(Step::SrvMove {
                    from,
                    to: join(d, n),
                })
            }
            _ => {
                let d = pick_parent(&mut self.rng);
                let n = *self.rng.pick(&NAMES);
                Some(Step::SrvMkdir { path: join(d, n) })
            }
        }
    }

    /// The faults of the next sync round of client `c`, drawn from the random stream.
    fn gen_sync(&mut self, c: usize, faults: bool) -> Step {
        let net = if faults && self.opts.faults && self.rng.pct(35) {
            (6, 8, 12)
        } else {
            (0, 0, 0)
        };
        let crash = match self.opts.crash_at {
            Some((n, cp)) if n == self.sync_no + 1 => Some(cp),
            Some(_) => None,
            None if faults && self.opts.faults && self.rng.pct(12) => {
                Some(1 + self.rng.below(40) as u32)
            }
            None => None,
        };
        let fseed = self.rng.next_u64();
        Step::Sync {
            c,
            net,
            crash,
            fseed,
        }
    }

    /// Record a step and execute it.
    fn run(&mut self, s: Step) {
        self.rec.push(s.clone());
        self.exec(s);
    }

    fn sync_rec(&mut self, c: usize, faults: bool) {
        let s = self.gen_sync(c, faults);
        self.run(s);
    }

    /// A sync round that is not part of the schedule (the healing phase draws its own, with no faults).
    fn sync_plain(&mut self, c: usize) {
        let s = self.gen_sync(c, false);
        self.exec(s);
    }

    fn exec(&mut self, s: Step) {
        match s {
            Step::Create { c, path: p, data } => {
                if self.clients[c].fs.find_pub(&p).is_none()
                    && self.clients[c].fs.user_write(&p, &data)
                {
                    self.created.insert(Hash::of(&data));
                    self.note(format!("c{c} create {p}"));
                }
            }
            Step::Edit {
                c,
                path: p,
                data,
                safe,
            } => {
                let old = self.hashes_under(c, &p);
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
            Step::Write {
                c,
                path: p,
                data,
                safe,
            } => {
                let old = self.hashes_under(c, &p);
                if safe {
                    self.clients[c].fs.user_safe_save(&p, &data);
                } else {
                    self.clients[c].fs.user_write(&p, &data);
                }
                self.destroyed.extend(old);
                self.created.insert(Hash::of(&data));
                self.note(format!("c{c} write {p} safe={safe}"));
            }
            Step::Delete { c, path: p } => {
                let old = self.hashes_under(c, &p);
                if self.clients[c].fs.user_delete(&p) {
                    self.user_destroys(old, true);
                    self.note(format!("c{c} delete {p}"));
                }
            }
            Step::Rename { c, from, to } => {
                if self.clients[c].fs.user_rename(&from, &to) {
                    // a rename does not revive an instance that was deleted: delete stands (the bytes are in a trash).
                    // A client with no file ids expresses a rename as delete + create: evidence must tell them apart.
                    self.note(format!("c{c} rename {from} -> {to}"));
                }
            }
            Step::Mkdir { c, path: p } => {
                if self.clients[c].fs.user_mkdir(&p) {
                    self.note(format!("c{c} mkdir {p}"));
                }
            }
            Step::Sync {
                c,
                net,
                crash,
                fseed,
            } => {
                let net = NetFaults {
                    drop_req: net.0,
                    drop_resp: net.1,
                    dup: net.2,
                };
                self.exec_sync(c, net, crash, fseed);
            }
            Step::SrvPut { path: p, data } => {
                let tree = self.srv.tree();
                if tree.get(&p).is_none_or(|v| !v.0) && self.srv.admin_put(&p, &data) {
                    // an overwrite replaces the bytes that stood there: they become a version, destroyed on purpose
                    if let Some((false, Some(old))) = tree.get(&p) {
                        self.destroyed.insert(*old);
                    }
                    self.created.insert(Hash::of(&data));
                    self.note(format!("srv put {p}"));
                }
            }
            Step::SrvDelete { path: p } => {
                let tree = self.srv.tree();
                let gone: Vec<Hash> = tree
                    .iter()
                    .filter(|(q, v)| is_under(q, &p) && !v.0)
                    .filter_map(|(_, v)| v.1)
                    .collect();
                if self.srv.admin_delete(&p) {
                    self.destroyed.extend(gone.iter().copied());
                    // a twin that already stands elsewhere is another instance with the same bytes: the deletion kills one
                    let after = self.srv.tree();
                    let alive: BTreeSet<Hash> = after.values().filter_map(|v| v.1).collect();
                    self.deleted
                        .extend(gone.into_iter().filter(|h| !alive.contains(h)));
                    self.note(format!("srv delete {p}"));
                }
            }
            Step::SrvMove { from, to } => {
                if self.srv.admin_move(&from, &to) {
                    self.note(format!("srv move {from} -> {to}"));
                }
            }
            Step::SrvMkdir { path: p } => {
                if self.srv.admin_mkdir(&p) {
                    self.note(format!("srv mkdir {p}"));
                }
            }
            Step::Compact => {
                self.rep.epoch_moves += 1;
                self.srv.compact()
            }
            Step::Rebuild { new_ids } => {
                self.srv.rebuild(new_ids);
                self.rep.epoch_moves += 1;
                self.note(format!("rebuild new_ids={new_ids}"));
            }
            Step::DbLost { c } => {
                // the client's database is lost (new install, restored backup)
                let cfg = EngineCfg {
                    first_sync: false,
                    ..self.clients[c].engine.cfg.clone()
                };
                self.clients[c].store = MemStore::default();
                self.clients[c].engine =
                    Engine::open(&mut self.clients[c].store, cfg).expect("open");
                self.rep.db_lost += 1;
                self.note(format!("c{c} database lost"));
            }
            Step::Revoke { c, on } => {
                self.srv.set_revoked(c, on);
                self.note(format!("revoke c{c} {on}"));
            }
            Step::RootGone { c } => {
                self.clients[c].fs.root_gone = !self.clients[c].fs.root_gone;
                self.note(format!("c{c} root-gone toggled"));
            }
            Step::Full { c } => {
                self.clients[c].fs.full = !self.clients[c].fs.full;
                self.note(format!("c{c} disk-full toggled"));
            }
            Step::Unstable { c, path } => {
                self.clients[c].fs.unstable.insert(path);
            }
            Step::Race { c, at, from, to } => {
                self.clients[c].fs.race = Some((at, from, to));
            }
            Step::Unreadable {
                c,
                path,
                why,
                after_scan,
            } => {
                let w = match why.as_str() {
                    "io" => Unreadable::Io,
                    "dataless" => Unreadable::Dataless,
                    _ => Unreadable::Permission,
                };
                let fs = &mut self.clients[c].fs;
                if after_scan {
                    fs.unreadable_after_scan.insert(path.clone(), w);
                } else {
                    fs.make_unreadable(&path, w);
                }
                self.note(format!(
                    "c{c} unreadable {path} ({why}, after_scan={after_scan})"
                ));
            }
            Step::Link { c, path } => {
                // the entry goes somewhere outside the folder: its bytes still exist there
                let old = self.hashes_under(c, &path);
                if self.clients[c].fs.user_symlink(&path) {
                    self.outside.extend(old);
                    self.note(format!("c{c} symlink in place of {path}"));
                }
            }
            Step::Heal => {
                self.heal();
            }
        }
    }

    /// A failure of the folder (with `Opts::fs_faults`).
    fn gen_fs_fault(&mut self, c: usize) -> Option<Step> {
        let path = self.pick_node(c, None)?;
        Some(match self.rng.below(100) {
            0..=79 => {
                let why = match self.rng.below(10) {
                    0..=4 => "permission",
                    5..=7 => "io",
                    _ => "dataless",
                };
                Step::Unreadable {
                    c,
                    path,
                    why: why.into(),
                    after_scan: self.rng.pct(30),
                }
            }
            _ => Step::Link { c, path },
        })
    }

    fn gen_step(&mut self) {
        if self.opts.no_delete {
            return self.gen_step_no_delete();
        }
        let c = self.rng.below(self.clients.len());
        // (drawn only when asked for: the default stream, and every recorded seed, stay what they were)
        if self.opts.fs_faults && self.rng.pct(10) {
            if let Some(s) = self.gen_fs_fault(c) {
                self.run(s);
            }
            return;
        }
        let s = match self.rng.below(100) {
            0..=39 => self.gen_user(c),
            40..=69 => Some(self.gen_sync(c, true)),
            70..=79 => self.gen_server(),
            80..=82 => Some(Step::Compact),
            83..=84 => Some(Step::Rebuild {
                new_ids: self.rng.pct(50),
            }),
            85..=86 => Some(Step::DbLost { c }),
            87..=88 => Some(Step::Revoke {
                c,
                on: self.rng.pct(60),
            }),
            89 => Some(Step::RootGone { c }),
            90..=91 => Some(Step::Full { c }),
            92 => self
                .pick_node(c, Some(true))
                .map(|path| Step::Unstable { c, path }),
            _ => self.gen_user(c),
        };
        if let Some(s) = s {
            self.run(s);
        }
    }

    /// One sync round of client `c` with the faults it was given. A crash restarts the engine from its store.
    fn exec_sync(&mut self, c: usize, net: NetFaults, crash_at: Option<u32>, fseed: u64) {
        self.sync_no += 1;
        let bad = self.bad.clone();
        let sv: Rc<dyn Fn() -> i64> = self.srv.journal_probe();
        let own: BTreeSet<Hash> = self.clients[c]
            .fs
            .nodes
            .values()
            .filter(|n| !n.is_dir)
            .map(|n| Hash::of(&n.data))
            .collect();
        // (a marker whose entry the person deleted or renamed since is not held: the scan drops it)
        let fs = &self.clients[c].fs;
        let held: Vec<String> = fs
            .unreadable
            .keys()
            .filter(|p| fs.nodes.contains_key(*p))
            .cloned()
            .collect();
        let mut tr = Faulty {
            inner: self.srv.transport(c),
            rng: Rng::new(fseed),
            f: net,
            bad,
            seq: sv,
            tree: self.srv.tree_probe(),
            deleted_log: self.deleted_log.clone(),
            own,
            lost_acks: self.lost_acks.clone(),
            trash_log: self.trash_log.clone(),
            client: c,
            held,
        };
        let mut env = SimEnv {
            cps: 0,
            crash_at,
            ids: self.env_ids,
            seed: self.seed,
            stamps: self.sync_no as u64 * 1000,
        };
        let cl = &mut self.clients[c];
        cl.fs.calls = 0;
        cl.fs.raced = false;
        let race = cl.fs.race.clone();
        let r = cl
            .engine
            .round(&mut tr, &mut cl.fs, &mut cl.store, &mut env);
        // a racing rename belongs to this round only
        cl.fs.race = None;
        let raced = cl.fs.raced;
        let touched = std::mem::take(&mut cl.fs.touched_unreadable);
        if raced && let Some((at, from, to)) = race {
            self.note(format!(
                "c{c} rename {from} -> {to} (during the round, call {at})"
            ));
        }
        self.env_ids = env.ids.max(self.env_ids) + 1;
        for t in touched {
            self.bad.borrow_mut().push(format!(
                "A1/A3: the client called its folder on an entry its scan could not read: {t}"
            ));
        }
        self.rep.rounds += 1;
        self.rep.checkpoints_last_round = env.cps;
        if self.opts.trace {
            let t = match &r {
                Ok(x) => format!(
                    "#{} c{c} sync net={net:?} crash={crash_at:?} cps={} planned={} done={} replan={} deferred={} quiet={} net_err={} q={} blocked={:?} plan={:?}",
                    self.sync_no,
                    env.cps,
                    x.planned,
                    x.done,
                    x.replanned,
                    x.deferred,
                    x.quiet,
                    x.net_error,
                    x.quarantined,
                    x.blocked,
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
                if self.i8() {
                    self.check_no_phantom_delete(c);
                }
                if self.opts.guard {
                    // the person looks at the held set and says yes to exactly that one; the answer goes with the next rounds
                    let d = &mut self.clients[c].engine.cfg.plan.mass_decision;
                    match (&rep.guard, &rep.mass) {
                        (Some(_), Some(m)) => {
                            *d = Some(crate::plan::MassDecision::new(
                                &m.digest,
                                crate::plan::MassAction::Confirm,
                            ))
                        }
                        _ if rep.quiet => *d = None,
                        _ => {}
                    }
                } else if rep.guard.is_some() {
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
            self.clients[c].fs.heal_unreadable();
            self.srv.set_revoked(c, false);
        }
        // a fault-free quiet tail: several passes in a row where every client is quiet and the journal does not move
        let mut streak = 0;
        for _ in 0..120 {
            let mut all_quiet = true;
            let before = self.srv.journal_len();
            for c in 0..self.clients.len() {
                self.sync_plain(c);
                all_quiet &= self.clients[c].quiet;
            }
            if all_quiet && self.srv.journal_len() == before {
                streak += 1;
                if streak >= QUIET_TAIL {
                    return true;
                }
            } else {
                streak = 0;
            }
        }
        false
    }

    /// What a person does with `eri-sync release PATH` for everything the engine holds back.
    fn release_all(&mut self) -> bool {
        use crate::state::StateStore;
        let mut any = false;
        for c in 0..self.clients.len() {
            let held: Vec<(String, Option<Hash>)> = self.clients[c]
                .engine
                .st
                .quarantine
                .iter()
                .map(|(p, q)| (p.clone(), q.hash))
                .collect();
            for (p, hash) in held {
                if self.clients[c]
                    .engine
                    .st
                    .quarantine
                    .get(&p)
                    .is_some_and(|q| q.why == crate::plan::WHY_RELEASED)
                {
                    continue;
                }
                any = true;
                let d = crate::state::Delta::QPut(
                    p,
                    crate::state::Quarantined {
                        hash,
                        why: crate::plan::WHY_RELEASED.into(),
                    },
                );
                let cl = &mut self.clients[c];
                if cl.store.commit(std::slice::from_ref(&d)).is_ok() {
                    cl.engine.st.apply(&d);
                }
            }
        }
        any
    }

    /// I7: nothing deleted on purpose came back (judged before quarantined files are released: releasing is a decision).
    fn check_i7(&mut self) {
        let mut bad = self.bad.borrow_mut();
        let tree = self.srv.tree();
        let gone: BTreeSet<Hash> = self
            .deleted
            .union(&self.deleted_log.borrow())
            .copied()
            .collect();
        for (p, v) in &tree {
            if let Some(h) = v.1
                && gone.contains(&h)
            {
                bad.push(format!(
                    "I7 resurrection: {p} carries content that was deleted on purpose"
                ));
            }
        }
    }

    /// Final state: nothing reported stuck, I1, I2, I3.
    fn check(&mut self) {
        for cl in &self.clients {
            if cl
                .last_blocked
                .iter()
                .any(|b| b.1.starts_with("not_synced_here"))
            {
                self.rep.parked += 1;
            }
        }
        for (i, cl) in self.clients.iter().enumerate() {
            for (path, why) in &cl.last_blocked {
                if !legit_blocked(why) {
                    self.bad
                        .borrow_mut()
                        .push(format!("stuck: client {i} cannot settle {path} ({why})"));
                }
            }
        }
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
            if !self.legit_lost.contains(h)
                && !held.contains(h)
                && !self.outside.contains(h)
                && !self.srv.has_hash(h)
            {
                bad.push(format!("I1 data loss: content {h:?} is nowhere"));
            }
        }
        // I2 / I3: folders = server tree (modulo quarantine and blocked names)
        for (i, cl) in self.clients.iter().enumerate() {
            // only paths the client reports by name with a reason it can justify; quarantine was released before
            let skip: Vec<String> = cl
                .last_blocked
                .iter()
                .filter(|b| legit_blocked(&b.1))
                .map(|b| b.0.clone())
                .collect();
            // names compare up to normalisation; case matters unless the volume folds it
            let ci = cl.fs.ci;
            let kp = move |p: &str| {
                p.split('/')
                    .map(|n| if ci { key(n) } else { crate::names::nfc(n) })
                    .collect::<Vec<_>>()
                    .join("/")
            };
            // a blocked name hides what is under it, whichever Unicode form (or case, on a folding volume) it is spelled in
            let skipped = |p: &str| {
                skip.iter().any(|s| {
                    let (a, b) = (kp(p), kp(s));
                    is_under(p, s) || a == b || a.starts_with(&format!("{b}/"))
                })
            };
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
            // a client without file ids follows an item by its bytes (the planner's own rule: exactly one base file and one
            // local file carry them)
            let mut parked = parked;
            if cl.fs.no_fid {
                for b in cl.engine.st.base.values().filter(|b| !b.is_dir) {
                    let Some(h) = b.hash else { continue };
                    let holders: Vec<&String> = cl
                        .fs
                        .nodes
                        .iter()
                        .filter(|(_, n)| !n.is_dir && Hash::of(&n.data) == h)
                        .map(|(p, _)| p)
                        .collect();
                    if let [lp] = holders.as_slice()
                        && skipped(lp)
                        && let Some(p) = cl.engine.st.rpath(&b.rid)
                    {
                        parked.insert(kp(&p));
                    }
                }
            }
            let server: TreeMap = tree
                .iter()
                .filter(|(p, v)| {
                    let k = kp(p);
                    // an item parked under a blocked name takes its subtree with it
                    // a folder the client would only create to put a parked operation's item in is not missing either
                    let for_parked =
                        v.0 && skip.iter().any(|s| {
                            let (a, b) = (kp(s), k.clone());
                            a.starts_with(&format!("{b}/"))
                        }) && !cl.fs.nodes.keys().any(|n| kp(n) == k);
                    // and nothing is expected under a folder the client does not have while it reports names it cannot sync
                    let orphan = !skip.is_empty() && {
                        let mut anc = k.as_str();
                        let mut missing = false;
                        while let Some(i) = anc.rfind('/') {
                            anc = &anc[..i];
                            if !cl.fs.nodes.keys().any(|n| kp(n) == anc) {
                                missing = true;
                            }
                        }
                        missing
                    };
                    !skipped(p)
                        && !orphan
                        && !for_parked
                        && !hidden(p)
                        && !parked
                            .iter()
                            .any(|q| *q == k || k.starts_with(&format!("{q}/")))
                })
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
                let held: Vec<String> = cl
                    .engine
                    .st
                    .quarantine
                    .iter()
                    .map(|(p, q)| format!("{p} [{}]", q.why))
                    .collect();
                bad.push(format!("I2 client {i} does not converge: local-only/different {only_l:?}; server-only/different {only_s:?}; quarantine {held:?}"));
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
    }
}

/// Everything a scenario produced: the violations, the report, and the schedule that can be replayed.
pub struct Outcome {
    pub bad: Vec<String>,
    pub rep: Report,
    pub lost_acks: u32,
    pub schedule: Schedule,
}

/// Run one scenario. With `replay` the steps come from that schedule and the random stream is not used (except by
/// the faults, whose seeds are in the steps); without it they are drawn from `seed`.
pub fn drive<S: SimServer>(
    seed: u64,
    srv: &mut S,
    opts: &Opts,
    replay: Option<&Schedule>,
) -> Outcome {
    let mut rng = Rng::new(seed);
    let flags: Vec<(bool, bool)> = match replay {
        Some(r) => r.clients.clone(),
        None => {
            let n_clients = 2 + rng.below(2);
            (0..n_clients).map(|_| (rng.pct(35), rng.pct(20))).collect()
        }
    };
    let mut sc = Scenario {
        seed,
        rng,
        srv,
        clients: vec![],
        opts: opts.clone(),
        created: BTreeSet::new(),
        legit_lost: BTreeSet::new(),
        outside: BTreeSet::new(),
        deleted: BTreeSet::new(),
        destroyed: BTreeSet::new(),
        deleted_log: Rc::new(RefCell::new(BTreeSet::new())),
        lost_acks: Rc::new(std::cell::Cell::new(0)),
        trash_log: Rc::new(RefCell::new(BTreeMap::new())),
        counter: 0,
        bad: Rc::new(RefCell::new(vec![])),
        rep: Report::default(),
        sync_no: 0,
        env_ids: 0,
        rec: vec![],
    };
    for (i, &(ci, nf)) in flags.iter().enumerate() {
        let mut c = sc.new_client(ci, nf);
        // about half of the clients have no creation time (a FUSE mount, an old kernel): drawn from the seed, not from the
        // generator, so the recorded seeds keep their schedules
        c.fs.no_born = seed.wrapping_add(i as u64) / 2 % 2 == 1;
        sc.clients.push(c);
    }
    let i5 = replay.map_or(seed.is_multiple_of(16), |r| r.i5);
    match replay {
        Some(r) => {
            for s in &r.steps {
                // a step on a client the schedule no longer has is dropped (the shrinker removes clients)
                if s.client().is_some_and(|c| c >= sc.clients.len()) {
                    continue;
                }
                sc.run(s.clone());
            }
        }
        None if i5 => sc.disjoint_scenario(),
        None => {
            for _ in 0..opts.steps {
                sc.gen_step();
            }
        }
    }
    let converged = sc.heal();
    if !converged {
        sc.bad
            .borrow_mut()
            .push("no convergence after 120 healing passes".into());
    }
    if sc.i8() {
        sc.check_trash_only();
    }
    let i7_from = sc.bad.borrow().len();
    sc.check_i7();
    let i7: Vec<String> = sc.bad.borrow_mut().split_off(i7_from);
    // a person decides about everything held back, then the folders must agree with the server without exemptions
    // (releasing a folder can expose children that are held back in their turn: release again, a few times)
    for _ in 0..5 {
        if !sc.release_all() {
            break;
        }
        if !sc.heal() {
            sc.bad
                .borrow_mut()
                .push("no convergence after the quarantine was released".into());
            break;
        }
    }
    sc.check();
    sc.bad.borrow_mut().extend(i7);
    if i5 {
        sc.check_no_spurious_conflict();
    }
    let bad = sc.bad.borrow().clone();
    Outcome {
        bad,
        lost_acks: sc.lost_acks.get(),
        schedule: Schedule {
            seed,
            clients: flags,
            steps: std::mem::take(&mut sc.rec),
            i5,
        },
        rep: sc.rep,
    }
}

/// Replay a recorded schedule.
pub fn run_schedule<S: SimServer>(sch: &Schedule, srv: &mut S, opts: &Opts) -> Outcome {
    drive(sch.seed, srv, opts, Some(sch))
}

/// Run one scenario. `Err` carries every violation and how to replay it.
pub fn run_scenario<S: SimServer>(seed: u64, srv: &mut S, opts: &Opts) -> Result<Report, String> {
    let o = drive(seed, srv, opts, None);
    if o.bad.is_empty() {
        return Ok(o.rep);
    }
    let crash = opts
        .crash_at
        .map_or(String::new(), |(r, c)| format!("ERI_SIM_CRASH={r}:{c} "));
    Err(format!(
        "SIM_SEED={seed} failed:\n  {}\ntags: clients={} resync={} quarantine={} crash={} dblost={} epoch_moves={} lostack={}\nreplay: {crash}ERI_SIM_SEED={seed} ERI_SIM_TRACE=1 cargo test -p eri-sync-core --test {} {} -- --nocapture\ntrace:\n  {}",
        o.bad.join("\n  "),
        o.schedule
            .clients
            .iter()
            .map(|(a, b)| format!("ci{}nf{}", *a as u8, *b as u8))
            .collect::<Vec<_>>()
            .join(","),
        o.rep.resyncs,
        o.rep.quarantined,
        o.rep.crashes,
        o.rep.db_lost,
        o.rep.epoch_moves,
        o.lost_acks,
        opts.suite.0,
        opts.suite.1,
        o.rep.trace.join("\n  ")
    ))
}

impl<S: SimServer> Scenario<'_, S> {
    /// I5: an edit on one side and a rename (or a folder move) on the other are not a conflict.
    fn disjoint_scenario(&mut self) {
        let (a, b) = (0, 1);
        // a shared file in a folder, synced everywhere
        self.run(Step::Mkdir {
            c: a,
            path: "dir".into(),
        });
        let d1 = self.content();
        self.run(Step::Write {
            c: a,
            path: "dir/f.txt".into(),
            data: d1,
            safe: false,
        });
        let d2 = self.content();
        self.run(Step::Write {
            c: a,
            path: "g.txt".into(),
            data: d2,
            safe: false,
        });
        self.run(Step::Heal);
        // A edits both files; B renames one and moves the folder
        let e1 = self.content();
        self.run(Step::Write {
            c: a,
            path: "dir/f.txt".into(),
            data: e1,
            safe: false,
        });
        let e2 = self.content();
        self.run(Step::Write {
            c: a,
            path: "g.txt".into(),
            data: e2,
            safe: true,
        });
        self.run(Step::Rename {
            c: b,
            from: "g.txt".into(),
            to: "g-renamed.txt".into(),
        });
        self.run(Step::Rename {
            c: b,
            from: "dir".into(),
            to: "dir2".into(),
        });
        let order = [a, b, a, b];
        let first_b = self.rng.pct(50);
        for (i, c) in order.iter().enumerate() {
            let c = if first_b { 1 - *c } else { *c };
            let f = i % 2 == 0 && self.rng.pct(30);
            self.sync_rec(c, f);
        }
    }

    /// I8 is exact only where nothing is deleted on purpose (`Opts::no_delete`). Elsewhere the ledger of who destroyed what
    /// cannot be complete (a resync that deletes from absence, a client without file ids, a conflict copy), so it is a
    /// diagnostic: `ERI_SIM_I8=1` turns it on for any run.
    fn i8(&self) -> bool {
        self.opts.no_delete || std::env::var("ERI_SIM_I8").is_ok()
    }

    /// I8 (no phantom delete), after every round of client `c`: a file is held back as `deleted_on_server` only when somebody
    /// destroyed its bytes on purpose (a person's delete or edit, another writer's delete or overwrite). Bytes nobody destroyed
    /// are uploaded or realigned, never treated as deleted.
    fn check_no_phantom_delete(&mut self, c: usize) {
        let phantom: Vec<(String, String)> = self.clients[c]
            .engine
            .st
            .quarantine
            .iter()
            .filter(|(_, q)| q.why == crate::plan::WHY_DELETED)
            .filter(|(_, q)| q.hash.is_some_and(|h| !self.destroyed.contains(&h)))
            .map(|(p, q)| {
                let from = q
                    .hash
                    .and_then(|h| self.trash_log.borrow().get(&h).cloned())
                    .unwrap_or_else(|| "?".into());
                (p.clone(), from)
            })
            .collect();
        for (p, from) in phantom {
            let msg = format!(
                "I8 phantom delete: client {c} holds {p} as deleted_on_server, but nobody deleted or overwrote its bytes (they left the server's tree by: {from})"
            );
            if !self.bad.borrow().contains(&msg) {
                self.bad.borrow_mut().push(msg);
            }
        }
    }

    /// I8 on the server, after healing: content that nobody destroyed is in the server's tree, not only in its trash or
    /// among its versions (the backup must not go missing without a word).
    fn check_trash_only(&mut self) {
        let tree = self.srv.tree();
        let alive: BTreeSet<Hash> = tree.values().filter_map(|v| v.1).collect();
        let mut bad = self.bad.borrow_mut();
        for h in &self.created {
            if !self.destroyed.contains(h) && !alive.contains(h) && self.srv.has_hash(h) {
                let from = self
                    .trash_log
                    .borrow()
                    .get(h)
                    .cloned()
                    .unwrap_or_else(|| "?".into());
                bad.push(format!(
                    "I8 phantom delete: content {h:?} that nobody deleted is only in the server's trash or versions (it left the tree by: {from})"
                ));
            }
        }
    }

    /// The no-delete generator (`Opts::no_delete`): unique names, folder renames and moves racing file creates, moves and
    /// renames into those folders on another client, frequent kills of the client, no deletion anywhere.
    fn gen_step_no_delete(&mut self) {
        let n = self.clients.len();
        let c = self.rng.below(n);
        self.counter += 1;
        let k = self.counter;
        let dirs = |fs: &MemFs| -> Vec<String> {
            fs.nodes
                .iter()
                .filter(|(_, n)| n.is_dir)
                .map(|(p, _)| p.clone())
                .collect()
        };
        let files = |fs: &MemFs| -> Vec<String> {
            fs.nodes
                .iter()
                .filter(|(_, n)| !n.is_dir)
                .map(|(p, _)| p.clone())
                .collect()
        };
        let join = |d: &str, n: String| {
            if d.is_empty() { n } else { format!("{d}/{n}") }
        };
        let s = match self.rng.below(100) {
            // create a file, often inside a folder
            0..=21 => {
                let ds = dirs(&self.clients[c].fs);
                let d = if ds.is_empty() || self.rng.pct(30) {
                    String::new()
                } else {
                    self.rng.pick(&ds).clone()
                };
                let data = self.content();
                Some(Step::Create {
                    c,
                    path: join(&d, format!("n{k}.txt")),
                    data,
                })
            }
            // rename or move a file (into another folder, or the same one)
            22..=37 => {
                let fs = files(&self.clients[c].fs);
                if fs.is_empty() {
                    None
                } else {
                    let from = self.rng.pick(&fs).clone();
                    let ds = dirs(&self.clients[c].fs);
                    let d = if self.rng.pct(40) {
                        from.rsplit_once('/')
                            .map_or(String::new(), |x| x.0.to_owned())
                    } else if ds.is_empty() || self.rng.pct(25) {
                        String::new()
                    } else {
                        self.rng.pick(&ds).clone()
                    };
                    Some(Step::Rename {
                        c,
                        from,
                        to: join(&d, format!("m{k}.txt")),
                    })
                }
            }
            // rename or move a folder (the race with the other client's file operations inside it)
            38..=51 => {
                let ds = dirs(&self.clients[c].fs);
                if ds.is_empty() {
                    None
                } else {
                    let from = self.rng.pick(&ds).clone();
                    let d = if self.rng.pct(60) {
                        from.rsplit_once('/')
                            .map_or(String::new(), |x| x.0.to_owned())
                    } else {
                        let other: Vec<String> =
                            ds.into_iter().filter(|x| !is_under(x, &from)).collect();
                        if other.is_empty() || self.rng.pct(30) {
                            String::new()
                        } else {
                            self.rng.pick(&other).clone()
                        }
                    };
                    Some(Step::Rename {
                        c,
                        from,
                        to: join(&d, format!("mv{k}")),
                    })
                }
            }
            52..=58 => {
                let ds = dirs(&self.clients[c].fs);
                let d = if ds.is_empty() || self.rng.pct(60) {
                    String::new()
                } else {
                    self.rng.pick(&ds).clone()
                };
                Some(Step::Mkdir {
                    c,
                    path: join(&d, format!("dir{k}")),
                })
            }
            59..=62 => {
                let fs = files(&self.clients[c].fs);
                if fs.is_empty() {
                    None
                } else {
                    let path = self.rng.pick(&fs).clone();
                    let data = self.content();
                    let safe = self.rng.pct(50);
                    Some(Step::Edit {
                        c,
                        path,
                        data,
                        safe,
                    })
                }
            }
            // the person renames a file or a folder WHILE the next round runs (between a scan and an operation, or between a
            // request and the record of its answer)
            63..=70 => {
                let all: Vec<(String, bool)> = self.clients[c]
                    .fs
                    .nodes
                    .iter()
                    .map(|(p, n)| (p.clone(), n.is_dir))
                    .collect();
                if all.is_empty() {
                    None
                } else {
                    let (from, is_dir) = self.rng.pick(&all).clone();
                    let d = from
                        .rsplit_once('/')
                        .map_or(String::new(), |x| x.0.to_owned());
                    let to = join(
                        &d,
                        if is_dir {
                            format!("mv{k}")
                        } else {
                            format!("m{k}.txt")
                        },
                    );
                    let at = 1 + self.rng.below(12) as u32;
                    self.run(Step::Race { c, at, from, to });
                    Some(self.gen_sync(c, true))
                }
            }
            // a sync round; kills are more frequent than in the general generator
            71..=92 => {
                let mut s = self.gen_sync(c, true);
                if let Step::Sync { crash, .. } = &mut s
                    && crash.is_none()
                    && self.opts.crash_at.is_none()
                    && self.opts.faults
                    && self.rng.pct(20)
                {
                    *crash = Some(1 + self.rng.below(40) as u32);
                }
                Some(s)
            }
            // another writer on the server: moves and creates only
            93..=96 => {
                let tree = self.srv.tree();
                let paths: Vec<String> = tree.keys().cloned().collect();
                if paths.is_empty() {
                    None
                } else {
                    let from = self.rng.pick(&paths).clone();
                    let sd: Vec<String> = tree
                        .iter()
                        .filter(|(p, v)| v.0 && !is_under(p, &from))
                        .map(|(p, _)| p.clone())
                        .collect();
                    let d = if sd.is_empty() || self.rng.pct(40) {
                        String::new()
                    } else {
                        self.rng.pick(&sd).clone()
                    };
                    Some(Step::SrvMove {
                        from,
                        to: join(&d, format!("s{k}")),
                    })
                }
            }
            97 => Some(Step::SrvMkdir {
                path: format!("sd{k}"),
            }),
            _ => {
                let data = self.content();
                Some(Step::SrvPut {
                    path: format!("sp{k}.txt"),
                    data,
                })
            }
        };
        if let Some(s) = s {
            self.run(s);
        }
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
