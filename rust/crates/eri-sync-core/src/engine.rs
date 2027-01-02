// SPDX-License-Identifier: MPL-2.0
//! One sync round: learn the server's state, look at the folder, ask the planner, execute.
//!
//! The engine keeps no queue. Every round starts from the persisted state, the journal and a fresh
//! scan, so a crash (or a dropped connection, or a full disk) at ANY point leaves a state the next
//! round understands: the planner recognises "this was already done" because both sides then agree.
//! Operation UUIDs make the retry of a half-acknowledged request return the stored result instead of
//! writing twice.

use crate::plan::{Op, PlanCfg, UpBase, plan};
use crate::state::{Delta, Hint, Resync, State, StateStore};
use crate::transport::{FsErr, LocalFs, PutBase, TErr, Transport};
use crate::types::{BaseEntry, LocalEntry, RItem, Rid};
use std::collections::{BTreeMap, BTreeSet};

/// A simulated or real interruption of the client process.
#[derive(Debug, PartialEq, Eq)]
pub struct Crash;

#[derive(Debug)]
pub enum EngineErr {
    Crash,
    Fatal(String),
}

/// Everything impure the engine needs besides the three seams.
pub trait Env {
    /// A place where the process may be killed (the simulation kills it on purpose; real: no-op).
    fn checkpoint(&mut self, _label: &'static str) -> Result<(), Crash> {
        Ok(())
    }
    fn new_op_id(&mut self) -> String;
    /// Unix seconds, for the retention floor of the server's operation records (`None`: unknown).
    fn now_secs(&mut self) -> Option<i64> {
        None
    }
    /// Printable stamp for conflict names.
    fn stamp(&mut self) -> String;
}

#[derive(Clone, Debug, Default)]
pub struct EngineCfg {
    pub plan: PlanCfg,
    /// First association of a folder with a space: its local-only files are the user's to upload.
    pub first_sync: bool,
    /// Fill `RoundReport::plan` (the simulation's trace).
    pub debug: bool,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RoundReport {
    pub planned: usize,
    pub done: usize,
    /// Operations that the world changed under (412, 409, changed file): the next round re-plans.
    pub replanned: usize,
    pub deferred: usize,
    /// Nothing to do and nothing waiting.
    pub quiet: bool,
    pub net_error: bool,
    pub root_missing: bool,
    pub revoked: bool,
    pub disk_full: bool,
    pub resynced: bool,
    pub guard: Option<String>,
    /// The set of deletions the guard holds (with `guard`), or the one a person's answer was applied to (`mass_applied`).
    pub mass: Option<crate::plan::MassHeld>,
    pub mass_applied: Option<crate::plan::MassAction>,
    pub blocked: Vec<(String, String)>,
    /// Entries the folder could not read for a reason that may pass (a permission, an I/O error, a cloud placeholder): the
    /// round can be quiet, but the folder is not in step while they last. Links, special files and names that are not
    /// UTF-8 are only reported (`blocked`): they never will be synced.
    pub unreadable: usize,
    pub quarantined: usize,
    pub plan: Vec<String>,
}

/// Rounds with the same plan and no progress before the engine reports `stuck` instead of trying again.
pub const STALL_ROUNDS: u32 = 5;

pub struct Engine {
    pub st: State,
    pub cfg: EngineCfg,
    /// The last reason an operation was given up for the round (debug aid).
    pub last_err: String,
    /// (digest of the last plan, how many rounds in a row it came out the same and achieved nothing)
    stall: (u64, u32),
}

enum Out {
    Done,
    Replan,
    Net,
    Full,
}

enum Refresh {
    Ok,
    Net,
    Revoked,
}

struct Cx<'a> {
    tr: &'a mut dyn Transport,
    fs: &'a mut dyn LocalFs,
    store: &'a mut dyn StateStore,
    env: &'a mut dyn Env,
}

macro_rules! cp {
    ($cx:expr, $l:expr) => {
        $cx.env.checkpoint($l).map_err(|_| EngineErr::Crash)?
    };
}

impl Engine {
    pub fn open(store: &mut dyn StateStore, cfg: EngineCfg) -> Result<Engine, String> {
        Ok(Engine {
            st: store.load()?,
            cfg,
            last_err: String::new(),
            stall: (0, 0),
        })
    }

    fn commit(&mut self, store: &mut dyn StateStore, d: Vec<Delta>) -> Result<(), EngineErr> {
        if d.is_empty() {
            return Ok(());
        }
        store.commit(&d).map_err(EngineErr::Fatal)?;
        for x in &d {
            self.st.apply(x);
        }
        Ok(())
    }

    pub fn round(
        &mut self,
        tr: &mut dyn Transport,
        fs: &mut dyn LocalFs,
        store: &mut dyn StateStore,
        env: &mut dyn Env,
    ) -> Result<RoundReport, EngineErr> {
        let mut rep = RoundReport::default();
        let mut cx = Cx { tr, fs, store, env };
        cp!(cx, "round_start");
        if self.st.revoked {
            match cx.tr.head() {
                Ok(_) => self.commit(cx.store, vec![Delta::SetRevoked(false)])?,
                Err(_) => {
                    rep.revoked = true;
                    rep.quiet = true;
                    return Ok(rep);
                }
            }
        }
        self.recover_pending(&mut cx)?;
        // 1. the folder must be the folder (sentinel present) before anything else happens
        let local = match cx.fs.scan() {
            Ok(l) => l,
            Err(FsErr::RootMissing) => {
                rep.root_missing = true;
                return Ok(rep);
            }
            Err(e) => return Err(EngineErr::Fatal(format!("scan: {e:?}"))),
        };
        cp!(cx, "after_scan");
        // 2. the server's state
        match self.refresh(&mut cx)? {
            Refresh::Ok => {}
            Refresh::Net => {
                rep.net_error = true;
                if self.cfg.debug {
                    rep.plan.push(format!("NET {}", self.last_err));
                }
                return Ok(rep);
            }
            Refresh::Revoked => {
                self.commit(cx.store, vec![Delta::SetRevoked(true)])?;
                rep.revoked = true;
                rep.quiet = true;
                return Ok(rep);
            }
        }
        cp!(cx, "after_poll");
        let mut unknown_outcome = BTreeSet::new();
        if !self.st.pending_ops.is_empty()
            && !self.resolve_pending(&mut cx, &local, &mut unknown_outcome)?
        {
            rep.net_error = true;
            return Ok(rep);
        }
        // 3. plan
        let mut pc = self.cfg.plan.clone();
        pc.stamp = cx.env.stamp();
        pc.unknown_outcome = unknown_outcome;
        pc.parked = self.st.parked.keys().cloned().collect();
        // what this client already deleted without a confirmation in the last 24 hours counts toward the mass-delete guard
        let now = cx.env.now_secs();
        if let Some(now) = now {
            let since = now - 86_400;
            pc.recent_deletes = self
                .st
                .deleted_log
                .iter()
                .filter(|(t, _)| *t >= since)
                .map(|(_, n)| *n as usize)
                .sum();
            if self.st.deleted_log.iter().any(|(t, _)| *t < since) {
                self.commit(cx.store, vec![Delta::DelLogPrune(since)])?;
            }
        }
        // bytes the folder has that this client never synced: has the server deleted them on purpose?
        {
            let known: std::collections::BTreeSet<_> = self
                .st
                .remote
                .values()
                .filter_map(|r| r.hash)
                // a base entry whose item the server no longer has is no proof that its bytes are welcome: the folder may
                // hold them at another path (a rename this client could not follow), and they may have been deleted on purpose
                .chain(
                    self.st
                        .base
                        .values()
                        .filter(|b| self.st.remote.contains_key(&b.rid))
                        .filter_map(|b| b.hash),
                )
                .collect();
            let mut fresh: Vec<crate::types::Hash> = local
                .iter()
                .filter(|l| !l.is_dir)
                .filter_map(|l| l.hash)
                .filter(|h| !known.contains(h))
                .collect();
            fresh.sort();
            fresh.dedup();
            for chunk in fresh.chunks(1000) {
                match cx.tr.deleted_evidence(chunk) {
                    // bytes this client itself took off the server because it no longer saw them here are NOT evidence of a
                    // deletion when they stand in the folder again: that deletion was an inference from absence and the
                    // folder now proves it wrong (a move it could not follow, a folder renamed under it). In doubt the bytes go
                    // up again; they are never held back as `deleted_on_server` on that ground.
                    Ok(set) => pc.tombstoned.extend(
                        set.into_iter()
                            .filter(|h| !self.st.self_deleted.contains_key(h)),
                    ),
                    Err(_) => {
                        rep.net_error = true;
                        return Ok(rep);
                    }
                }
            }
        }
        let p = plan(&local, &self.st, &pc);
        // a parked operation the plan no longer proposes has been overtaken by events: forget it
        let gone: Vec<Delta> = self
            .st
            .parked
            .keys()
            .filter(|k| !p.op_keys.contains(*k))
            .map(|k| Delta::Unpark(k.clone()))
            .collect();
        if !gone.is_empty() {
            self.commit(cx.store, gone)?;
        }
        rep.planned = p.ops.len();
        rep.deferred = p.deferred;
        rep.guard = p.guard.clone();
        rep.mass = p.mass.clone();
        rep.mass_applied = p.mass_applied;
        // the person's answer matched this set: what later rounds of this pass plan of it (a part the first round could not
        // finish) is answered too. A set that grows is not.
        if p.mass_applied.is_some()
            && let (Some(m), Some(d)) = (&p.mass, self.cfg.plan.mass_decision.as_mut())
        {
            d.approved
                .extend(m.keys.iter().map(|k| crate::plan::loose_key(k)));
        }
        rep.blocked = p.blocked.clone();
        rep.unreadable = local
            .iter()
            .filter(|l| l.unreadable.is_some_and(crate::types::Unreadable::may_pass))
            .count();
        if self.cfg.debug {
            rep.plan = p.ops.iter().map(|o| format!("{o:?}")).collect();
        }
        let mut d = Vec::new();
        for (path, q) in &p.quarantine {
            d.push(Delta::QPut(path.clone(), q.clone()));
        }
        for path in &p.unquarantine {
            d.push(Delta::QDel(path.clone()));
        }
        for rid in &p.forget {
            d.push(Delta::BaseDel(rid.clone()));
        }
        self.commit(cx.store, d)?;
        rep.quarantined = self
            .st
            .quarantine
            .values()
            .filter(|q| q.why != crate::plan::WHY_RELEASED)
            .count();
        // 4. execute
        let mut deleted_now = 0_usize;
        for (idx, op) in p.ops.iter().enumerate() {
            cp!(cx, "before_op");
            match self.exec(op, &mut cx)? {
                Out::Done => {
                    rep.done += 1;
                    deleted_now += p.del_weights.get(idx).copied().unwrap_or(0);
                }
                Out::Replan => {
                    rep.replanned += 1;
                    if self.cfg.debug {
                        rep.plan
                            .push(format!("REPLAN {:.60?} because {}", op, self.last_err));
                    }
                }
                Out::Net => {
                    rep.net_error = true;
                    break;
                }
                Out::Full => rep.disk_full = true,
            }
        }
        // deletions a person confirmed (`confirm_mass`, or an answer for the set) are theirs: only the unconfirmed ones are logged for the 24-hour window
        if deleted_now > 0
            && !pc.confirm_mass
            && p.mass_applied.is_none()
            && let Some(now) = now
        {
            self.commit(
                cx.store,
                vec![Delta::DelLog(
                    now,
                    u32::try_from(deleted_now).unwrap_or(u32::MAX),
                )],
            )?;
        }
        if p.resync_done && !rep.net_error && rep.replanned == 0 && !rep.disk_full {
            self.commit(cx.store, vec![Delta::SetResync(None)])?;
            rep.resynced = true;
        }
        // progress bound: the same plan, round after round, with nothing achieved, is not going to settle by trying
        // again. It is reported (blocked: `stuck`) and the round ends quiet, so a person looks instead of a loop spinning.
        let digest = {
            use std::hash::{Hash as _, Hasher as _};
            let mut h = std::collections::hash_map::DefaultHasher::new();
            format!("{:?}", p.ops).hash(&mut h);
            h.finish()
        };
        if !p.ops.is_empty()
            && rep.done == 0
            && !rep.net_error
            && !rep.disk_full
            && digest == self.stall.0
        {
            self.stall.1 += 1;
        } else {
            self.stall = (digest, 0);
        }
        let stuck = self.stall.1 >= STALL_ROUNDS;
        if stuck {
            // no progress for several rounds with the same plan: these operations are not going to settle by trying again.
            // They become "not synced on this device": reported with their paths in every round (blocked), never planned
            // again while the plan proposes exactly them, nothing deleted, nothing uploaded. When the world changes the
            // operation changes and it is tried afresh.
            let d: Vec<Delta> = p
                .ops
                .iter()
                .map(|op| Delta::Park(format!("{op:?}"), self.last_err.chars().take(80).collect()))
                .collect();
            self.commit(cx.store, d)?;
            self.stall = (0, 0);
            for op in &p.ops {
                for path in op.paths() {
                    rep.blocked.push((
                        path,
                        format!(
                            "not_synced_here: {}",
                            format!("{op:?}").chars().take(120).collect::<String>()
                        ),
                    ));
                }
            }
        }
        rep.quiet = stuck
            || p.is_quiet()
                && !rep.net_error
                && rep.replanned == 0
                && !rep.disk_full
                && self.st.resync.is_none();
        // a quiet round settles nothing that is still unknown: an operation whose outcome is pending keeps its id
        let settled: Vec<Delta> = self
            .st
            .opids
            .keys()
            .filter(|k| !self.st.pending_ops.contains_key(*k))
            .map(|k| Delta::OpIdDel(k.clone()))
            .collect();
        if rep.quiet && !settled.is_empty() {
            self.commit(cx.store, settled)?;
        }
        Ok(rep)
    }

    /// Ask the server what became of the creates whose answer never came (spec 0994). Applied: the item is ours; bind it to
    /// the local file that had those bytes (by inode, else the only file with them), wherever that file is now, so a rename
    /// since is a move and a deletion since is a deletion. Never applied: forget it. Unknown (older than the server's records,
    /// another epoch): it stays pending and nothing is assumed. `Ok(false)`: the server could not be asked.
    fn resolve_pending(
        &mut self,
        cx: &mut Cx,
        local: &[LocalEntry],
        unknown: &mut BTreeSet<crate::types::Hash>,
    ) -> Result<bool, EngineErr> {
        let pend: Vec<(String, crate::state::PendingOp)> = self
            .st
            .pending_ops
            .iter()
            .map(|(k, v)| (k.clone(), v.clone()))
            .collect();
        for (fp, p) in pend {
            let ans = match cx.tr.op_lookup(&p.op, p.epoch, p.sent_ts) {
                Ok(a) => a,
                Err(TErr::Net(_)) => return Ok(false),
                Err(_) => continue,
            };
            match ans {
                crate::transport::OpAnswer::Unknown => {
                    // (an entry that cannot be read may be the one: the question stays open until it can)
                    let still = local
                        .iter()
                        .any(|l| (!l.is_dir && l.hash == Some(p.hash)) || l.unreadable.is_some());
                    let released = self
                        .st
                        .quarantine
                        .values()
                        .any(|q| q.why == crate::plan::WHY_RELEASED && q.hash == Some(p.hash));
                    if !still || released {
                        // nothing left to protect, or a person decided
                        self.commit(
                            cx.store,
                            vec![Delta::PendOpDel(fp.clone()), Delta::OpIdDel(fp)],
                        )?;
                    } else {
                        // the safe side: bytes with an unknown outcome are not uploaded as new
                        unknown.insert(p.hash);
                    }
                }
                crate::transport::OpAnswer::NotApplied => {
                    // never took effect: nothing left to recover. A file still there is simply new again (a fresh id)
                    self.commit(
                        cx.store,
                        vec![Delta::PendOpDel(fp.clone()), Delta::OpIdDel(fp)],
                    )?;
                }
                crate::transport::OpAnswer::Applied {
                    item,
                    hash,
                    content_rev,
                    place_rev,
                    ..
                } => {
                    let done = vec![Delta::PendOpDel(fp.clone()), Delta::OpIdDel(fp)];
                    let it = match cx.tr.stat(&item) {
                        Ok(Some(it)) => it,
                        Ok(None) => {
                            self.commit(cx.store, done)?;
                            continue;
                        }
                        Err(TErr::Net(_)) => return Ok(false),
                        Err(_) => continue,
                    };
                    if let Some(b) = self.st.base.get(&it.id).cloned() {
                        // an update that was applied: the base is what it left (a change since is a change to merge)
                        let mut d = done;
                        if !it.is_dir && content_rev > b.content_rev {
                            d.push(Delta::BasePut(BaseEntry {
                                hash: hash.or(Some(p.hash)),
                                content_rev,
                                ..b
                            }));
                        }
                        self.commit(cx.store, d)?;
                        continue;
                    }
                    if it.is_dir {
                        self.commit(cx.store, done)?;
                        continue;
                    }
                    // the file that was sent: same inode, else the only one with the bytes
                    let by_fid = p.fid.and_then(|f| {
                        local
                            .iter()
                            .find(|l| !l.is_dir && l.fid == Some(f) && l.hash == Some(p.hash))
                    });
                    let same: Vec<&LocalEntry> = local
                        .iter()
                        .filter(|l| !l.is_dir && l.hash == Some(p.hash))
                        .collect();
                    let cand = by_fid.or(if same.len() == 1 { Some(same[0]) } else { None });
                    let fid = cand.and_then(|l| l.fid).or(p.fid);
                    let mut d = done;
                    d.push(Delta::RemotePut(it.clone()));
                    // the base is what the operation left, not what the item is now: whatever changed since is a change
                    // to be merged like any other (a server edit is downloaded, not mistaken for a local edit)
                    let mut be = Self::base_from(&it, fid, cand.and_then(|l| l.born));
                    be.hash = hash.or(Some(p.hash));
                    be.content_rev = content_rev;
                    be.place_rev = place_rev;
                    d.push(Delta::BasePut(be));
                    self.commit(cx.store, d)?;
                }
            }
        }
        Ok(true)
    }

    /// Finish the local moves that were decided before the process died: where the item is now decides.
    fn recover_pending(&mut self, cx: &mut Cx) -> Result<(), EngineErr> {
        let pend: Vec<(Rid, (String, String))> = self
            .st
            .pending_moves
            .iter()
            .map(|(k, v)| (k.clone(), v.clone()))
            .collect();
        for (rid, (from, to)) in pend {
            let at_from = cx.fs.stat(&from).ok().flatten().is_some();
            let at_to = cx.fs.stat(&to).ok().flatten().is_some();
            if (at_from && !at_to && cx.fs.rename(&from, &to).is_ok()) || (at_to && !at_from) {
                self.rebase_place(cx, &rid, &to)?;
            } else {
                self.commit(cx.store, vec![Delta::PendDone(rid)])?;
            }
        }
        Ok(())
    }

    // ---- the server's state -----------------------------------------------------------------

    fn refresh(&mut self, cx: &mut Cx) -> Result<Refresh, EngineErr> {
        for _ in 0..64 {
            if self.st.cursor.is_none() || self.st.root.is_none() {
                match self.begin_resync(cx)? {
                    Refresh::Ok => {}
                    other => return Ok(other),
                }
                continue;
            }
            let (epoch, cursor) = (self.st.epoch, self.st.cursor.unwrap_or(0));
            match cx.tr.changes(epoch, cursor) {
                Err(TErr::Resync) => match self.begin_resync(cx)? {
                    Refresh::Ok => {}
                    other => return Ok(other),
                },
                Err(TErr::Forbidden | TErr::NotFound) => return Ok(Refresh::Revoked),
                Err(e) => {
                    self.last_err = format!("changes: {e:?}");
                    return Ok(Refresh::Net);
                }
                Ok(ch) => {
                    if ch.epoch != epoch {
                        match self.begin_resync(cx)? {
                            Refresh::Ok => {}
                            other => return Ok(other),
                        }
                        continue;
                    }
                    let mut d = Vec::new();
                    match self.apply_touched(cx, &ch.touched, &mut d) {
                        Ok(()) => {}
                        Err(TErr::Forbidden | TErr::NotFound) => return Ok(Refresh::Revoked),
                        Err(e) => {
                            self.last_err = format!("apply_touched: {e:?}");
                            return Ok(Refresh::Net);
                        }
                    }
                    d.push(Delta::SetCursor {
                        epoch,
                        cursor: ch.cursor,
                    });
                    self.commit(cx.store, d)?;
                    if !ch.more {
                        return Ok(Refresh::Ok);
                    }
                }
            }
        }
        Ok(Refresh::Net)
    }

    /// Learn the whole tree afresh. The journal position is read BEFORE listing, so whatever happens
    /// during the listing is replayed afterwards (applying a change is "stat the item", hence idempotent).
    fn begin_resync(&mut self, cx: &mut Cx) -> Result<Refresh, EngineErr> {
        let head = match cx.tr.head() {
            Ok(h) => h,
            Err(TErr::Forbidden | TErr::NotFound) => return Ok(Refresh::Revoked),
            Err(e) => {
                self.last_err = format!("{e:?}");
                return Ok(Refresh::Net);
            }
        };
        let mut items: Vec<RItem> = Vec::new();
        let mut queue = vec![head.root.clone()];
        while let Some(dir) = queue.pop() {
            let mut after: Option<String> = None;
            loop {
                match cx.tr.list(&dir, after.as_deref()) {
                    Ok(pg) => {
                        for it in pg.items {
                            if it.is_dir {
                                queue.push(it.id.clone());
                            }
                            items.push(it);
                        }
                        match pg.next {
                            Some(n) => after = Some(n),
                            None => break,
                        }
                    }
                    Err(TErr::Forbidden | TErr::NotFound) => return Ok(Refresh::Revoked),
                    Err(e) => {
                        self.last_err = format!("{e:?}");
                        return Ok(Refresh::Net);
                    }
                }
            }
        }
        // what the old base said, by local path (the evidence for "was this file known?")
        let had_history = !self.st.base.is_empty() || self.st.cursor.is_some();
        let prev = self.st.resync.clone();
        let mut hints: BTreeMap<String, Hint> =
            prev.as_ref().map(|p| p.hints.clone()).unwrap_or_default();
        for b in self.st.base.values() {
            if let Some(p) = base_lpath(&self.st, b) {
                hints.insert(
                    crate::names::nfc(&p),
                    Hint {
                        is_dir: b.is_dir,
                        hash: b.hash,
                    },
                );
            }
        }
        let rs = Resync {
            hints,
            rids: items.iter().map(|i| i.id.clone()).collect(),
            trust_local: prev
                .as_ref()
                .map_or(self.cfg.first_sync && !had_history, |p| p.trust_local),
            had_history: prev.as_ref().is_some_and(|p| p.had_history) || had_history,
        };
        let mut d = vec![
            Delta::BaseClear,
            Delta::RemoteClear,
            Delta::SetRoot(head.root.clone()),
        ];
        for it in items {
            d.push(Delta::RemotePut(it));
        }
        d.push(Delta::SetCursor {
            epoch: head.epoch,
            cursor: head.seq,
        });
        d.push(Delta::SetResync(Some(rs)));
        self.commit(cx.store, d)?;
        Ok(Refresh::Ok)
    }

    /// `id` and everything below it in `known`.
    fn known_subtree(known: &BTreeMap<Rid, RItem>, id: &Rid) -> Vec<Rid> {
        let mut gone = vec![id.clone()];
        let mut i = 0;
        while i < gone.len() {
            let cur = gone[i].clone();
            for (k, v) in known {
                if v.parent.as_ref() == Some(&cur) && !gone.contains(k) {
                    gone.push(k.clone());
                }
            }
            i += 1;
        }
        gone
    }

    fn apply_touched(
        &mut self,
        cx: &mut Cx,
        touched: &[Rid],
        d: &mut Vec<Delta>,
    ) -> Result<(), TErr> {
        // a working copy of the remote map, so ancestors learned in this page count
        let mut known: BTreeMap<Rid, RItem> = self.st.remote.clone();
        let root = self.st.root.clone();
        let mut seen = BTreeSet::new();
        // folders met on the way up that are above or beside the synced folder (so a busy space is not stat-ed twice)
        let mut outside: BTreeSet<Rid> = BTreeSet::new();
        for id in touched {
            if !seen.insert(id.clone()) {
                continue;
            }
            match cx.tr.stat(id)? {
                None => {
                    if root.as_ref() == Some(id) {
                        // the folder this client syncs is gone: that ends the sync (nothing is deleted here for it)
                        return Err(TErr::NotFound);
                    }
                    // gone: it and everything below it
                    for g in Self::known_subtree(&known, id) {
                        if known.remove(&g).is_some() {
                            d.push(Delta::RemoteDel(g));
                        }
                    }
                }
                Some(it) if root.as_ref() == Some(id) && it.parent.is_some() => {
                    // the folder this client syncs, inside a larger space: where it stands is not our business
                }
                Some(it) => {
                    // ancestors first
                    let mut chain = Vec::new();
                    let mut cur = it.parent.clone();
                    let mut ok = true;
                    for _ in 0..4096 {
                        match cur.clone() {
                            Some(p)
                                if Some(&p) != root.as_ref()
                                    && !known.contains_key(&p)
                                    && !outside.contains(&p) =>
                            {
                                match cx.tr.stat(&p)? {
                                    Some(pi) => {
                                        cur = pi.parent.clone();
                                        chain.push(pi);
                                    }
                                    None => {
                                        ok = false;
                                        break;
                                    }
                                }
                            }
                            _ => break,
                        }
                    }
                    if !ok {
                        continue;
                    }
                    // The chain ran out above the folder without meeting it: the item is OUTSIDE the synced folder (this
                    // client syncs a folder inside a space). One we knew has LEFT: it still exists, elsewhere, so it is
                    // marked as left (not a deletion for the mass-delete guard); one we never knew is none of our business.
                    if root.as_ref().is_some_and(|r| *r != it.id)
                        && cur.as_ref().is_none_or(|p| outside.contains(p))
                    {
                        outside.extend(chain.iter().map(|c| c.id.clone()));
                        if it.is_dir {
                            outside.insert(it.id.clone());
                        }
                        for g in Self::known_subtree(&known, &it.id) {
                            if known.remove(&g).is_some() {
                                d.push(Delta::RemoteDel(g.clone()));
                                if self.st.base.contains_key(&g) {
                                    d.push(Delta::Left(g)); // (what was never here has nothing to protect)
                                }
                            }
                        }
                        continue;
                    }
                    for pi in chain.into_iter().rev() {
                        known.insert(pi.id.clone(), pi.clone());
                        d.push(Delta::RemotePut(pi));
                    }
                    // a folder that appears (created, or restored from the trash) or whose subtree revision moved is listed
                    // again: the journal names the folder, not what came back inside it
                    let relist =
                        it.is_dir && known.get(&it.id).is_none_or(|k| k.dir_rev != it.dir_rev);
                    known.insert(it.id.clone(), it.clone());
                    d.push(Delta::RemotePut(it.clone()));
                    if relist {
                        let mut queue = vec![it.id.clone()];
                        while let Some(dir) = queue.pop() {
                            let mut after: Option<String> = None;
                            let mut seen: BTreeSet<Rid> = BTreeSet::new();
                            loop {
                                let pg = cx.tr.list(&dir, after.as_deref())?;
                                for c in pg.items {
                                    seen.insert(c.id.clone());
                                    if c.is_dir
                                        && known.get(&c.id).is_none_or(|k| k.dir_rev != c.dir_rev)
                                    {
                                        queue.push(c.id.clone());
                                    }
                                    known.insert(c.id.clone(), c.clone());
                                    d.push(Delta::RemotePut(c));
                                }
                                match pg.next {
                                    Some(n) => after = Some(n),
                                    None => break,
                                }
                            }
                            // what we knew inside and the folder no longer lists is gone, with everything below it
                            let missing: Vec<Rid> = known
                                .iter()
                                .filter(|(k, v)| {
                                    v.parent.as_ref() == Some(&dir) && !seen.contains(*k)
                                })
                                .map(|(k, _)| k.clone())
                                .collect();
                            for m in missing {
                                let mut gone = vec![m];
                                let mut i = 0;
                                while i < gone.len() {
                                    let cur = gone[i].clone();
                                    for (k, v) in &known {
                                        if v.parent.as_ref() == Some(&cur) && !gone.contains(k) {
                                            gone.push(k.clone());
                                        }
                                    }
                                    i += 1;
                                }
                                for g in gone {
                                    if known.remove(&g).is_some() {
                                        d.push(Delta::RemoteDel(g));
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        Ok(())
    }

    // ---- executing one operation --------------------------------------------------------------

    /// The last refusal or transport error the engine saw (diagnostics).
    pub fn last_error(&self) -> &str {
        &self.last_err
    }

    fn opid(&mut self, cx: &mut Cx, fp: &str) -> Result<String, EngineErr> {
        if let Some(id) = self.st.opids.get(fp) {
            return Ok(id.clone());
        }
        let id = cx.env.new_op_id();
        self.commit(cx.store, vec![Delta::OpId(fp.to_owned(), id.clone())])?;
        Ok(id)
    }

    fn settle(&mut self, cx: &mut Cx, fp: &str) -> Result<(), EngineErr> {
        let mut d = vec![];
        if self.st.opids.contains_key(fp) {
            d.push(Delta::OpIdDel(fp.to_owned()));
        }
        if self.st.pending_ops.contains_key(fp) {
            d.push(Delta::PendOpDel(fp.to_owned()));
        }
        if !d.is_empty() {
            self.commit(cx.store, d)?;
        }
        Ok(())
    }

    fn base_from(it: &RItem, fid: Option<u64>, born: Option<i64>) -> BaseEntry {
        BaseEntry {
            rid: it.id.clone(),
            parent: it.parent.clone().unwrap_or_else(|| Rid(String::new())),
            name: it.name.clone(),
            is_dir: it.is_dir,
            hash: it.hash,
            content_rev: it.content_rev,
            place_rev: it.place_rev,
            etag: it.etag.clone(),
            fid,
            born,
        }
    }

    /// Map a server error of a mutation: `Net` stops the round (unknown outcome, same op id next time),
    /// anything else means the world changed and the next round re-plans.
    fn mutation_err(&mut self, cx: &mut Cx, fp: &str, e: TErr) -> Result<Out, EngineErr> {
        self.last_err = format!("{e:?}");
        match e {
            TErr::Net(_) => Ok(Out::Net),
            TErr::NoSpace => {
                self.settle(cx, fp)?;
                Ok(Out::Full)
            }
            _ => {
                self.settle(cx, fp)?;
                Ok(Out::Replan)
            }
        }
    }

    /// The inode number and the creation time of what stands at `path` now.
    fn fid_of(cx: &mut Cx, path: &str) -> (Option<u64>, Option<i64>) {
        cx.fs
            .stat(path)
            .ok()
            .flatten()
            .map_or((None, None), |e| (e.fid, e.born))
    }

    fn exec(&mut self, op: &Op, cx: &mut Cx) -> Result<Out, EngineErr> {
        let fp = format!("{op:?}");
        match op {
            Op::Adopt { rid, lpath } => {
                let (Some(r), Ok(Some(l))) = (self.st.remote.get(rid).cloned(), cx.fs.stat(lpath))
                else {
                    return Ok(Out::Replan);
                };
                // (what cannot be read is never bound: a link where a folder was would otherwise pass as that folder)
                if l.unreadable.is_some() || (!l.is_dir && l.hash != r.hash) {
                    return Ok(Out::Replan);
                }
                // a creation time already known is kept when this scan has none (the platform stopped giving it), unless the
                // inode changed too: then it belonged to another file
                let kept = self
                    .st
                    .base
                    .get(rid)
                    .filter(|b| b.fid == l.fid)
                    .and_then(|b| b.born);
                self.commit(
                    cx.store,
                    vec![Delta::BasePut(Self::base_from(&r, l.fid, l.born.or(kept)))],
                )?;
                Ok(Out::Done)
            }
            Op::Forget { rid } => {
                self.commit(cx.store, vec![Delta::BaseDel(rid.clone())])?;
                Ok(Out::Done)
            }
            Op::MkdirLocal { rid, lpath } => {
                let Some(r) = self.st.remote.get(rid).cloned() else {
                    return Ok(Out::Replan);
                };
                match cx.fs.mkdir(lpath) {
                    Ok(()) => {}
                    Err(FsErr::NoSpace) => return Ok(Out::Full),
                    Err(e) => {
                        self.last_err = format!("mkdir {e:?}");
                        return Ok(Out::Replan);
                    }
                }
                let (fid, born) = Self::fid_of(cx, lpath);
                self.commit(
                    cx.store,
                    vec![Delta::BasePut(Self::base_from(&r, fid, born))],
                )?;
                Ok(Out::Done)
            }
            Op::Mkdir { lpath, rpath } => {
                // the local identity is read BEFORE the request: the person may rename the folder while it is in flight,
                // and the inode then at `lpath` (none, or another folder's) is not this item's. A base entry bound to the
                // wrong identity loses the folder next round and reads as a deletion.
                let Ok(Some(here)) = cx.fs.stat(lpath) else {
                    return Ok(Out::Replan);
                };
                if !here.is_dir {
                    return Ok(Out::Replan);
                }
                let (made_fid, made_born) = (here.fid, here.born);
                let retried = self.st.opids.contains_key(&fp);
                let id = self.opid(cx, &fp)?;
                cp!(cx, "before_remote");
                let res = cx.tr.mkdir(&id, rpath);
                cp!(cx, "after_remote");
                match res {
                    Ok(it) => {
                        // a retried operation may answer with the stored result of an item that was deleted since:
                        // that item is not ours any more, and nothing must be bound to it
                        if retried {
                            match cx.tr.stat(&it.id) {
                                Ok(None) => {
                                    self.last_err = "the stored result is a deleted item".into();
                                    self.settle(cx, &fp)?;
                                    return Ok(Out::Replan);
                                }
                                // cannot tell whether it is alive: bind nothing, try again with the same id
                                Err(_) => return Ok(Out::Net),
                                Ok(Some(_)) => {}
                            }
                        }
                        self.commit(
                            cx.store,
                            vec![
                                Delta::RemotePut(it.clone()),
                                Delta::BasePut(Self::base_from(&it, made_fid, made_born)),
                                Delta::OpIdDel(fp.clone()),
                            ],
                        )?;
                        cp!(cx, "after_commit");
                        Ok(Out::Done)
                    }
                    Err(e) => self.mutation_err(cx, &fp, e),
                }
            }
            Op::Download {
                rid,
                lpath,
                replace,
            } => self.download(cx, rid, lpath, replace.as_ref()),
            Op::ConflictDownload {
                rid,
                lpath,
                copy,
                local,
            } => {
                let Ok(Some(l)) = cx.fs.stat(lpath) else {
                    return Ok(Out::Replan);
                };
                if l.hash != Some(*local) {
                    return Ok(Out::Replan);
                }
                // the base must stop following this inode BEFORE the bytes move, or the copy would be read as a rename
                if let Some(b) = self.st.base.get(rid).cloned() {
                    self.commit(
                        cx.store,
                        vec![Delta::BasePut(BaseEntry {
                            fid: None,
                            born: None,
                            ..b
                        })],
                    )?;
                }
                cp!(cx, "before_conflict_rename");
                if cx.fs.rename(lpath, copy).is_err() {
                    return Ok(Out::Replan);
                }
                cp!(cx, "after_conflict_rename");
                self.download(cx, rid, lpath, None)
            }
            Op::Upload {
                lpath,
                rpath,
                hash,
                size,
                base,
            } => {
                // the identity of the bytes that are sent, read BEFORE the request (as for `Mkdir`): a file moved or renamed
                // while the upload is in flight keeps its inode, and that inode is what the base must follow
                let Ok(Some(here)) = cx.fs.stat(lpath) else {
                    return Ok(Out::Replan);
                };
                if here.is_dir {
                    return Ok(Out::Replan);
                }
                let (sent_fid, sent_born) = (here.fid, here.born);
                let retried = self.st.opids.contains_key(&fp);
                let id = self.opid(cx, &fp)?;
                let mut body = match cx.fs.open(lpath) {
                    Ok(b) => b,
                    Err(_) => return Ok(Out::Replan),
                };
                // a create whose answer may be lost: remember what it was made from, until an answer settles it
                if !self.st.pending_ops.contains_key(&fp) {
                    let p = crate::state::PendingOp {
                        op: id.clone(),
                        lpath: lpath.clone(),
                        hash: *hash,
                        fid: sent_fid,
                        epoch: self.st.epoch,
                        sent_ts: cx.env.now_secs(),
                    };
                    self.commit(cx.store, vec![Delta::PendOp(fp.clone(), p)])?;
                }
                let pb = match base {
                    UpBase::Create => PutBase::Create,
                    UpBase::Update { etag, .. } => PutBase::Etag(etag.clone()),
                };
                cp!(cx, "before_remote");
                let res = cx.tr.put(&id, rpath, &pb, hash, *size, &mut body);
                cp!(cx, "after_remote");
                match res {
                    Ok(it) => {
                        // a retried operation may answer with the stored result of an item that was deleted since:
                        // that item is not ours any more, and nothing must be bound to it
                        if retried {
                            match cx.tr.stat(&it.id) {
                                Ok(None) => {
                                    self.last_err = "the stored result is a deleted item".into();
                                    self.settle(cx, &fp)?;
                                    return Ok(Out::Replan);
                                }
                                // cannot tell whether it is alive: bind nothing, try again with the same id
                                Err(_) => return Ok(Out::Net),
                                Ok(Some(_)) => {}
                            }
                        }
                        let mut d = vec![
                            Delta::RemotePut(it.clone()),
                            Delta::BasePut(Self::base_from(&it, sent_fid, sent_born)),
                            Delta::OpIdDel(fp.clone()),
                            Delta::PendOpDel(fp.clone()),
                        ];
                        // the bytes are on the server again: the record of having deleted them has done its job
                        if self.st.self_deleted.contains_key(hash) {
                            d.push(Delta::SelfDelForget(vec![*hash]));
                        }
                        self.commit(cx.store, d)?;
                        cp!(cx, "after_commit");
                        Ok(Out::Done)
                    }
                    Err(e) => self.mutation_err(cx, &fp, e),
                }
            }
            Op::MoveRemote {
                rid,
                from,
                to,
                base_place_rev,
            } => {
                let retried = self.st.opids.contains_key(&fp);
                let id = self.opid(cx, &fp)?;
                cp!(cx, "before_remote");
                let res = cx.tr.mv(&id, from, to, Some(*base_place_rev));
                cp!(cx, "after_remote");
                match res {
                    Ok(it) => {
                        // a retried operation may answer with the stored result of an item that was deleted since:
                        // that item is not ours any more, and nothing must be bound to it
                        if retried {
                            match cx.tr.stat(&it.id) {
                                Ok(None) => {
                                    self.last_err = "the stored result is a deleted item".into();
                                    self.settle(cx, &fp)?;
                                    return Ok(Out::Replan);
                                }
                                // cannot tell whether it is alive: bind nothing, try again with the same id
                                Err(_) => return Ok(Out::Net),
                                Ok(Some(_)) => {}
                            }
                        }
                        let mut d = vec![Delta::RemotePut(it.clone()), Delta::OpIdDel(fp.clone())];
                        if let Some(b) = self.st.base.get(rid) {
                            d.push(Delta::BasePut(BaseEntry {
                                parent: it.parent.clone().unwrap_or_else(|| b.parent.clone()),
                                name: it.name.clone(),
                                place_rev: it.place_rev,
                                ..b.clone()
                            }));
                        }
                        self.commit(cx.store, d)?;
                        cp!(cx, "after_commit");
                        Ok(Out::Done)
                    }
                    Err(e) => self.mutation_err(cx, &fp, e),
                }
            }
            Op::MoveLocal { rid, from, to } => {
                // the intent is stored first: a restart between the rename and the base update finishes the job
                self.commit(
                    cx.store,
                    vec![Delta::PendMove(rid.clone(), from.clone(), to.clone())],
                )?;
                match cx.fs.rename(from, to) {
                    Ok(()) => {}
                    Err(FsErr::NoSpace) => return Ok(Out::Full),
                    Err(e) => {
                        self.last_err = format!("rename {e:?}");
                        self.commit(cx.store, vec![Delta::PendDone(rid.clone())])?;
                        return Ok(Out::Replan);
                    }
                }
                cp!(cx, "after_local_move");
                self.rebase_place(cx, rid, to)?;
                Ok(Out::Done)
            }
            Op::ChainLocal { steps } => {
                for (rid, from, to) in steps {
                    if cx.fs.rename(from, to).is_err() {
                        return Ok(Out::Replan);
                    }
                    cp!(cx, "after_local_move");
                    if !crate::names::base_name(to).starts_with(crate::names::SWAP_PREFIX) {
                        self.rebase_place(cx, rid, to)?;
                    }
                }
                Ok(Out::Done)
            }
            Op::ChainRemote { steps } => {
                let mut last_rev: BTreeMap<Rid, i64> = BTreeMap::new();
                for (i, (rid, from, to, rev)) in steps.iter().enumerate() {
                    let sfp = format!("{fp}#{i}");
                    let id = self.opid(cx, &sfp)?;
                    let br = rev.or_else(|| last_rev.get(rid).copied());
                    cp!(cx, "before_remote");
                    let res = cx.tr.mv(&id, from, to, br);
                    cp!(cx, "after_remote");
                    match res {
                        Ok(it) => {
                            last_rev.insert(rid.clone(), it.place_rev);
                            let mut d = vec![Delta::RemotePut(it.clone()), Delta::OpIdDel(sfp)];
                            if !it.name.starts_with(crate::names::SWAP_PREFIX)
                                && let Some(b) = self.st.base.get(rid)
                            {
                                d.push(Delta::BasePut(BaseEntry {
                                    parent: it.parent.clone().unwrap_or_else(|| b.parent.clone()),
                                    name: it.name.clone(),
                                    place_rev: it.place_rev,
                                    ..b.clone()
                                }));
                            }
                            self.commit(cx.store, d)?;
                        }
                        Err(e) => return self.mutation_err(cx, &sfp, e),
                    }
                }
                Ok(Out::Done)
            }
            Op::DeleteRemote {
                rid,
                rpath,
                base_content_rev,
                base_dir_rev,
                is_dir,
            } => {
                if *is_dir {
                    // a folder's revision moves with anything inside it, and the journal does not name the folder:
                    // read the current one first; if it moved, the plan is stale and is made again from the fresh state
                    match cx.tr.stat(rid) {
                        Ok(Some(cur)) if Some(cur.dir_rev) != *base_dir_rev => {
                            self.commit(cx.store, vec![Delta::RemotePut(cur)])?;
                            self.last_err = "folder revision moved".into();
                            return Ok(Out::Replan);
                        }
                        Ok(_) => {}
                        Err(TErr::Net(_)) => return Ok(Out::Net),
                        Err(_) => return Ok(Out::Replan),
                    }
                }
                let id = self.opid(cx, &fp)?;
                // what this deletion takes off the server is recorded BEFORE the request (like a pending create): an answer lost
                // or a kill after the server applied it must not leave these bytes looking deleted by somebody else
                self.note_self_deleted(cx, rid)?;
                cp!(cx, "before_remote");
                let res = cx.tr.delete(&id, rpath, *base_content_rev, *base_dir_rev);
                cp!(cx, "after_remote");
                match res {
                    Ok(_) => {
                        let mut d = vec![Delta::OpIdDel(fp.clone())];
                        for g in self.subtree(rid) {
                            d.push(Delta::RemoteDel(g.clone()));
                            d.push(Delta::BaseDel(g));
                        }
                        self.commit(cx.store, d)?;
                        cp!(cx, "after_commit");
                        Ok(Out::Done)
                    }
                    Err(TErr::NotFound) if matches!(cx.tr.stat(rid), Ok(None)) => {
                        // already gone (a deletion by somebody else we have not read yet): the goal is met
                        let mut d = vec![Delta::OpIdDel(fp.clone())];
                        for g in self.subtree(rid) {
                            d.push(Delta::RemoteDel(g.clone()));
                            d.push(Delta::BaseDel(g));
                        }
                        self.commit(cx.store, d)?;
                        Ok(Out::Done)
                    }
                    Err(e) => self.mutation_err(cx, &fp, e),
                }
            }
            Op::DeleteLocal {
                rid,
                lpath,
                expect,
                is_dir,
            } => {
                let ex = if *is_dir { None } else { expect.as_ref() };
                if cx.fs.trash(lpath, ex).is_err() {
                    return Ok(Out::Replan);
                }
                cp!(cx, "after_local_delete");
                if let Some(r) = rid {
                    self.commit(cx.store, vec![Delta::BaseDel(r.clone())])?;
                }
                Ok(Out::Done)
            }
            Op::RenameLocal { from, to } => match cx.fs.rename(from, to) {
                Ok(()) => Ok(Out::Done),
                Err(FsErr::NoSpace) => Ok(Out::Full),
                Err(e) => {
                    self.last_err = format!("rename {e:?}");
                    Ok(Out::Replan)
                }
            },
        }
    }

    /// Record the bytes below `rid` as deleted by this client itself ([`crate::state::State::self_deleted`]), keeping the
    /// record bounded. An entry for a deletion that was then refused only means: these exact bytes, back in this folder, go up.
    fn note_self_deleted(&mut self, cx: &mut Cx, rid: &Rid) -> Result<(), EngineErr> {
        let hashes: Vec<crate::types::Hash> = self
            .subtree(rid)
            .iter()
            .filter_map(|g| self.st.remote.get(g))
            .filter(|r| !r.is_dir)
            .filter_map(|r| r.hash)
            .filter(|h| !self.st.self_deleted.contains_key(h))
            .collect();
        if hashes.is_empty() {
            return Ok(());
        }
        let over = (self.st.self_deleted.len() + hashes.len())
            .saturating_sub(crate::state::SELF_DELETED_MAX);
        let mut d = Vec::new();
        if over > 0 {
            let mut old: Vec<(i64, crate::types::Hash)> =
                self.st.self_deleted.iter().map(|(h, t)| (*t, *h)).collect();
            old.sort();
            d.push(Delta::SelfDelForget(
                old.into_iter().take(over).map(|x| x.1).collect(),
            ));
        }
        d.push(Delta::SelfDel(hashes, cx.env.now_secs().unwrap_or(0)));
        self.commit(cx.store, d)
    }

    fn subtree(&self, rid: &Rid) -> Vec<Rid> {
        let mut out = vec![rid.clone()];
        let mut i = 0;
        while i < out.len() {
            let cur = out[i].clone();
            for (k, v) in &self.st.remote {
                if v.parent.as_ref() == Some(&cur) && !out.contains(k) {
                    out.push(k.clone());
                }
            }
            i += 1;
        }
        out
    }

    /// After a local move: the base follows the server's place for the item.
    fn rebase_place(&mut self, cx: &mut Cx, rid: &Rid, to: &str) -> Result<(), EngineErr> {
        let (Some(r), Some(b)) = (
            self.st.remote.get(rid).cloned(),
            self.st.base.get(rid).cloned(),
        ) else {
            return self.commit(cx.store, vec![Delta::PendDone(rid.clone())]);
        };
        let (fid, born) = Self::fid_of(cx, to);
        self.commit(
            cx.store,
            vec![
                Delta::BasePut(BaseEntry {
                    parent: r.parent.clone().unwrap_or_else(|| b.parent.clone()),
                    name: r.name.clone(),
                    place_rev: r.place_rev,
                    fid: fid.or(b.fid),
                    // (a creation time already known goes with its inode: kept unless the inode is another one)
                    born: born.or(b.born.filter(|_| fid.is_none() || fid == b.fid)),
                    ..b
                }),
                Delta::PendDone(rid.clone()),
            ],
        )
    }

    fn download(
        &mut self,
        cx: &mut Cx,
        rid: &Rid,
        lpath: &str,
        replace: Option<&crate::types::Hash>,
    ) -> Result<Out, EngineErr> {
        let Some(r) = self.st.remote.get(rid).cloned() else {
            return Ok(Out::Replan);
        };
        let Some(expect) = r.hash else {
            return Ok(Out::Replan);
        };
        let mut staged = match cx.fs.begin_write(lpath, r.size) {
            Ok(s) => s,
            Err(FsErr::NoSpace) => return Ok(Out::Full),
            Err(_) => return Ok(Out::Replan),
        };
        cp!(cx, "before_download");
        if let Err(e) = cx.tr.get(rid, staged.writer()) {
            staged.abort();
            return Ok(match e {
                TErr::Net(_) => Out::Net,
                TErr::NoSpace => Out::Full,
                _ => Out::Replan,
            });
        }
        cp!(cx, "before_install");
        match staged.finish(&expect, replace) {
            Ok(entry) => {
                self.commit(
                    cx.store,
                    vec![Delta::BasePut(Self::base_from(&r, entry.fid, entry.born))],
                )?;
                cp!(cx, "after_commit");
                Ok(Out::Done)
            }
            Err(FsErr::NoSpace) => Ok(Out::Full),
            Err(e) => {
                self.last_err = format!("install {e:?}");
                Ok(Out::Replan)
            }
        }
    }
}

/// Where the base entry lives locally (by its recorded names), used to turn a base into resync hints.
fn base_lpath(st: &State, b: &BaseEntry) -> Option<String> {
    let mut parts = vec![b.name.clone()];
    let mut cur = b.parent.clone();
    for _ in 0..4096 {
        if Some(&cur) == st.root.as_ref() || cur.0.is_empty() {
            parts.reverse();
            return Some(parts.join("/"));
        }
        let p = st.base.get(&cur)?;
        parts.push(p.name.clone());
        cur = p.parent.clone();
    }
    None
}
