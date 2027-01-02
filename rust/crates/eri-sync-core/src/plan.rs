// SPDX-License-Identifier: MPL-2.0
//! THE PLANNER: a pure function of (what the folder holds now, what the server holds now, what both
//! agreed on last time). No I/O, no clock, no threads, no randomness: the same inputs give the same
//! operations, which is what makes a million simulated scenarios replayable from one seed.
//!
//! Rules (plan sections 5.3 and 5.4, review risk 3):
//!
//! * identity is the server's item id (`Rid`), kept in the base; locally a file is followed by its
//!   `fid` (inode) and, failing that, by its path. Content and place are separate: an edit on one
//!   side and a rename on the other do NOT conflict;
//! * content edited on both sides with different bytes: the server keeps the name, the local bytes
//!   become a conflict COPY (uploaded as a new file). Same bytes on both sides: nothing to do;
//! * edit vs delete: the edit wins, the file comes back. Delete vs rename: the delete stands (the
//!   bytes are in the trash on the server, in the sync trash locally);
//! * two moves of one item: the server's place wins;
//! * a name that exists on the other side with other bytes is never overwritten: the NEW one gets a
//!   conflict name. Names are never rewritten otherwise;
//! * a local file the server does not know after a `410`/epoch change/lost database is quarantined
//!   (never uploaded as "new" without evidence, never deleted), so a deleted file is not resurrected;
//! * a large set of deletions is held as one set until a person answers for exactly that set (`guard`): more than
//!   `mass_min` files and more than `mass_pct`% of the folder, or more than `mass_cap` files, in one round (also the first);
//!   the same over 24 hours with what this client already deleted (`recent_deletes`, `window_min`); every deletion of a resync;
//! * a folder is deleted remotely only against the folder revision seen, and only when nothing the
//!   client does not know about is inside;
//! * an entry the scanner saw but could not read (`LocalEntry::unreadable`: a permission, an I/O error, a symlink, a
//!   placeholder of a cloud provider) is present with an unknown content. Nothing is deleted, uploaded, downloaded, moved or
//!   forgotten at it or below it, on either side; it is reported (`blocked`, `unreadable: <why>`) and the base keeps what it
//!   knew, so once it can be read again the ordinary rules take over as if nothing had happened.
//!
//! Operations that touch related paths are not planned in the same round when one of them moves or
//! deletes: the engine re-plans after executing, which is cheaper than reasoning about intermediate
//! trees and is what makes every round safe to interrupt.

use crate::names::{
    SWAP_PREFIX, base_name, conflict_name, is_hidden, is_under, join, key, local_name_ok,
    parent_of, related, same_name,
};
use crate::state::{Quarantined, State};
use crate::types::{BaseEntry, Hash, LocalEntry, RItem, Rid, WHY_UNREADABLE};
use std::collections::{BTreeMap, BTreeSet};

mod guard;
pub use guard::{
    MASS_LIST_MAX, MASS_WHY_CAP, MASS_WHY_RESYNC, MASS_WHY_SHARE, MASS_WHY_WINDOW, MassAction,
    MassDecision, MassHeld, MassPath, digest_of, loose_key,
};

pub const WHY_AMBIGUOUS: &str = "ambiguous_after_resync";
pub const WHY_NO_HISTORY: &str = "no_sync_history";
pub const WHY_DELETED: &str = "deleted_on_server";
/// An earlier upload of these bytes may or may not have been applied, and the server cannot say.
pub const WHY_UNKNOWN: &str = "unknown_outcome";
/// A person decided (`eri-sync release`): the file is uploaded whatever the evidence says. The marker stays until it is bound.
pub const WHY_RELEASED: &str = "released";

/// Which way changes flow (E6).
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Direction {
    /// Both ways: the engine's normal job.
    #[default]
    TwoWay,
    /// A mirror: this folder is the primary. What changes here goes to the server (new files, edits, renames and deletions);
    /// nothing the server holds is brought here, and nothing here is ever changed or deleted because of the server.
    UploadOnly,
    /// An upload-only inbox that never deletes on the server (Downloads): new files, edits and renames made here go up; nothing the
    /// server holds is brought here or changed here, and **a file deleted here stays on the server** (a mirror would delete it there).
    UploadKeep,
    /// A read-only copy: the server is the primary. What changes on the server comes here (also deletions, through the sync
    /// trash); nothing here is sent: new and edited local files stay local, and a file deleted here stays deleted here.
    DownloadOnly,
}

impl Direction {
    pub fn parse(s: &str) -> Option<Direction> {
        match s {
            "two-way" => Some(Direction::TwoWay),
            "upload-only" => Some(Direction::UploadOnly),
            "upload-keep" => Some(Direction::UploadKeep),
            "download-only" => Some(Direction::DownloadOnly),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Direction::TwoWay => "two-way",
            Direction::UploadOnly => "upload-only",
            Direction::UploadKeep => "upload-keep",
            Direction::DownloadOnly => "download-only",
        }
    }

    /// Does this direction let `op` through? State-only operations (`Adopt`, `Forget`) always pass.
    fn allows(self, op: &Op) -> bool {
        let local = matches!(
            op,
            Op::MkdirLocal { .. }
                | Op::Download { .. }
                | Op::ConflictDownload { .. }
                | Op::MoveLocal { .. }
                | Op::ChainLocal { .. }
                | Op::DeleteLocal { .. }
                | Op::RenameLocal { .. }
        );
        let remote = matches!(
            op,
            Op::Mkdir { .. }
                | Op::Upload { .. }
                | Op::MoveRemote { .. }
                | Op::ChainRemote { .. }
                | Op::DeleteRemote { .. }
        );
        match self {
            Direction::TwoWay => true,
            Direction::UploadOnly => !local,
            // a deletion here is never sent: the state keeps the item, so a file brought back here is an edit, not a new file
            Direction::UploadKeep => !local && !matches!(op, Op::DeleteRemote { .. }),
            Direction::DownloadOnly => !remote,
        }
    }
}

#[derive(Clone, Debug)]
pub struct PlanCfg {
    pub device: String,
    /// Printable stamp for conflict names (`2026-12-19 10-04`); the caller owns the clock.
    pub stamp: String,
    /// The local volume cannot hold two names with the same key (APFS default, NTFS).
    pub ci_volume: bool,
    /// Refuse names the platform cannot hold (`:` on macOS).
    pub strict_names: bool,
    /// The guard's floor: a round with this many deletions or fewer never trips it on its own (10).
    pub mass_min: usize,
    /// Above the floor, a round that deletes more than this share of the files the folder knows trips it (20).
    pub mass_pct: usize,
    /// Above the floor, a round that deletes more than this many files trips it whatever the share (200).
    pub mass_cap: usize,
    /// A blind yes to every mass delete: for the core's own tests and the simulation only. The command line and the
    /// library never set it: a person answers for one set (`mass_decision`).
    pub confirm_mass: bool,
    /// A person's answer for one held set (by its digest): apply it, or undo it.
    pub mass_decision: Option<MassDecision>,
    /// Every deletion a resync would make from absence is held for a person (the simulation turns it off: it checks
    /// convergence, the guard has its own tests).
    pub hold_resync_deletes: bool,
    /// Files this client deleted (or asked the server to delete) in the last 24 hours without a person's confirmation: the engine fills it
    /// from its own log. Together with the deletions of this round they are held to `mass_pct` and `window_min`, so a slow trickle of
    /// deletions (or a small folder) is not waved through round by round.
    pub recent_deletes: usize,
    /// The cumulative guard's own floor: fewer deletions than this in the window never trip it.
    pub window_min: usize,
    /// Content hashes the server says it deleted on purpose (its trash and replaced versions, `/reconcile`).
    /// A local file with these bytes is never uploaded as new: it is quarantined.
    pub tombstoned: std::collections::BTreeSet<Hash>,
    /// Bytes of a create whose outcome is unknown (the server cannot say whether it was applied). A local file with these
    /// bytes is never uploaded as new: it is quarantined until a person decides, or the answer is known.
    pub unknown_outcome: std::collections::BTreeSet<Hash>,
    /// Operations (by their `{op:?}` text) the engine gave up on after rounds without progress: "not synced on this device".
    /// They are not planned again while the plan keeps proposing exactly them; when the world changes the operation changes
    /// and it is tried afresh.
    pub parked: std::collections::BTreeSet<String>,
    /// Names that are never synced (`crate::ignore`): never uploaded, never downloaded, never deleted, never reported as
    /// quarantined. Empty by default; the client's configuration brings the list a person wants.
    pub ignore: crate::ignore::IgnoreRules,
    /// Which way changes flow; an operation the direction does not allow is not planned at all (so the folder can still be
    /// in step: what the direction keeps apart is not waited for).
    pub direction: Direction,
}

impl Default for PlanCfg {
    fn default() -> Self {
        PlanCfg {
            device: "dev".into(),
            stamp: "stamp".into(),
            ci_volume: false,
            strict_names: false,
            mass_min: 10,
            mass_pct: 20,
            mass_cap: 200,
            confirm_mass: false,
            mass_decision: None,
            hold_resync_deletes: true,
            recent_deletes: 0,
            window_min: 10,
            tombstoned: Default::default(),
            unknown_outcome: Default::default(),
            parked: Default::default(),
            ignore: Default::default(),
            direction: Direction::TwoWay,
        }
    }
}

#[derive(Clone, PartialEq, Eq, Debug)]
pub enum UpBase {
    Create,
    Update { rid: Rid, etag: String },
}

#[derive(Clone, PartialEq, Eq, Debug)]
pub enum Op {
    /// Record that local `lpath` and remote `rid` are the same thing, as of now. No I/O.
    Adopt {
        rid: Rid,
        lpath: String,
    },
    /// Drop a base entry (its remote item is gone and the local survivor will be recreated).
    Forget {
        rid: Rid,
    },
    MkdirLocal {
        rid: Rid,
        lpath: String,
    },
    Mkdir {
        lpath: String,
        rpath: String,
    },
    /// `replace`: the hash the local file must still have; `None`: the path must be free.
    Download {
        rid: Rid,
        lpath: String,
        replace: Option<Hash>,
    },
    /// Both sides changed: the local bytes move to `copy` (then upload as new), the remote bytes land at `lpath`.
    ConflictDownload {
        rid: Rid,
        lpath: String,
        copy: String,
        local: Hash,
    },
    Upload {
        lpath: String,
        rpath: String,
        hash: Hash,
        size: u64,
        base: UpBase,
    },
    MoveRemote {
        rid: Rid,
        from: String,
        to: String,
        base_place_rev: i64,
    },
    MoveLocal {
        rid: Rid,
        from: String,
        to: String,
    },
    /// A rename cycle on the server: each step is (item, from, to, base_place_rev or "the one the previous step returned").
    ChainRemote {
        steps: Vec<(Rid, String, String, Option<i64>)>,
    },
    ChainLocal {
        steps: Vec<(Rid, String, String)>,
    },
    DeleteRemote {
        rid: Rid,
        rpath: String,
        base_content_rev: Option<i64>,
        base_dir_rev: Option<i64>,
        is_dir: bool,
    },
    DeleteLocal {
        rid: Option<Rid>,
        lpath: String,
        expect: Option<Hash>,
        is_dir: bool,
    },
    /// Make room: a local entry gets a conflict name.
    RenameLocal {
        from: String,
        to: String,
    },
}

impl Op {
    /// The paths this operation touches (what a "stuck" report names).
    pub fn paths(&self) -> Vec<String> {
        match self {
            Op::Adopt { lpath, .. } | Op::MkdirLocal { lpath, .. } | Op::Download { lpath, .. } => {
                vec![lpath.clone()]
            }
            Op::ConflictDownload { lpath, copy, .. } => vec![lpath.clone(), copy.clone()],
            Op::Forget { rid } => vec![format!("<item {}>", rid.0)],
            Op::Mkdir { lpath, .. } | Op::Upload { lpath, .. } => vec![lpath.clone()],
            Op::MoveRemote { from, to, .. }
            | Op::MoveLocal { from, to, .. }
            | Op::RenameLocal { from, to } => vec![from.clone(), to.clone()],
            Op::ChainRemote { steps } => steps.iter().map(|s| s.1.clone()).collect(),
            Op::ChainLocal { steps } => steps.iter().map(|s| s.1.clone()).collect(),
            Op::DeleteRemote { rpath, .. } => vec![rpath.clone()],
            Op::DeleteLocal { lpath, .. } => vec![lpath.clone()],
        }
    }
}

#[derive(Clone, PartialEq, Eq, Debug, Default)]
pub struct Plan {
    pub ops: Vec<Op>,
    pub quarantine: Vec<(String, Quarantined)>,
    pub unquarantine: Vec<String>,
    /// (path, why): not synchronizable here (invalid name, case collision).
    pub blocked: Vec<(String, String)>,
    pub guard: Option<String>,
    /// The set of deletions the guard holds (with `guard`), or the set a person's answer was applied to (with `mass_applied`).
    pub mass: Option<MassHeld>,
    /// A person's answer matched the set planned now and was applied to it.
    pub mass_applied: Option<MassAction>,
    /// Base entries to drop in ONE commit before any operation runs (a restore: the items it brings back are no longer
    /// "known here", so a pass cut halfway never reads the ones not yet back as deletions).
    pub forget: Vec<Rid>,
    /// Every operation key of this plan before the parked ones were removed (only filled when something is parked).
    pub op_keys: std::collections::BTreeSet<String>,
    /// The resync pass has nothing left to do (the normal plan is what follows in `ops`).
    pub resync_done: bool,
    /// Operations left for the next round (they touch the same paths as one planned now).
    pub deferred: usize,
    /// How many files each operation of `ops` deletes (0 for anything else): what the engine adds to its 24-hour log when the operation is done.
    pub del_weights: Vec<usize>,
}

impl Plan {
    /// Nothing to do and nothing waiting: the folder, the server and the base agree.
    pub fn is_quiet(&self) -> bool {
        self.ops.is_empty() && self.deferred == 0
    }
}

pub fn plan(local: &[LocalEntry], st: &State, cfg: &PlanCfg) -> Plan {
    if st.resync.is_some() {
        let mut p = P::new(local, st, cfg);
        p.resync();
        let first = p.finish();
        // held deletions leave the resync plan empty, but it is not done: it waits for the person
        if !first.is_quiet() || first.guard.is_some() {
            return first;
        }
        // nothing left of the resync itself: what remains is ordinary work, planned from the state without the flag
        let mut st2 = st.clone();
        st2.resync = None;
        for (path, q) in &first.quarantine {
            st2.quarantine.insert(path.clone(), q.clone());
        }
        let mut p = P::new(local, &st2, cfg);
        p.normal();
        let mut second = p.finish();
        second.quarantine.extend(first.quarantine);
        second.resync_done = true;
        return second;
    }
    let mut p = P::new(local, st, cfg);
    p.normal();
    p.finish()
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Kind {
    Create,
    Content,
    Mv,
    Del,
}

struct Item {
    op: Op,
    kind: Kind,
    paths: Vec<String>,
    /// Where a move lands, and where it comes from.
    dests: Vec<String>,
    froms: Vec<String>,
    phase: u8,
    order: usize,
}

struct P<'a> {
    st: &'a State,
    cfg: &'a PlanCfg,
    root: Option<Rid>,
    local: BTreeMap<&'a str, &'a LocalEntry>,
    lkids: BTreeMap<&'a str, Vec<&'a LocalEntry>>,
    rkids: BTreeMap<Rid, Vec<&'a RItem>>,
    rpath: BTreeMap<Rid, String>,
    /// base rid -> current local path
    lpath_of: BTreeMap<Rid, String>,
    /// current local path -> base rid
    bound: BTreeMap<String, Rid>,
    /// remote rids claimed by a local entry in this pass (adopted or matched)
    claimed: BTreeSet<Rid>,
    items: Vec<Item>,
    out: Plan,
    deferred: usize,
    /// local entries not to touch this round (unstable, quarantined, blocked)
    skip: BTreeSet<String>,
    /// local files bound to an item by inode number alone, because they cannot be read yet (not settled): what they are is
    /// decided when their bytes are known, and nothing is planned for them until then
    identity_pending: BTreeSet<String>,
    /// base rid -> where the base says it lives locally (through its parents), bound or not
    expected: BTreeMap<Rid, String>,
    /// some local entry could not be read
    any_unreadable: bool,
}

/// What a shared inode number says about a local entry and a base entry.
enum Proof {
    /// The same file: bind.
    Same,
    /// Another file that got the number: do not bind (the base item stays free for the path and the bytes to claim).
    Other,
    /// Cannot be told yet (the bytes are not readable): bind, but plan nothing for it this round.
    Unknown,
    /// A folder with nothing to compare: decided by what it holds.
    ByContent,
}

/// An inode number names a file only while the file lives: ext4 and f2fs hand it out again at once. So a match on the number
/// needs a second proof. The creation time when both sides have one (a rename keeps it, a new file has a new one); else the
/// bytes for a file (a rename without an edit); else, for a folder, its content (see `match_local`). An entry that could not be
/// read keeps the old rule: it is held, whatever it is.
fn fid_proof(e: &LocalEntry, b: &BaseEntry) -> Proof {
    if e.unreadable.is_some() {
        return Proof::Same;
    }
    if let (Some(x), Some(y)) = (e.born, b.born) {
        return if x == y { Proof::Same } else { Proof::Other };
    }
    if e.is_dir {
        return Proof::ByContent;
    }
    match e.hash {
        Some(h) if e.stable => {
            if Some(h) == b.hash {
                Proof::Same
            } else {
                Proof::Other
            }
        }
        _ => Proof::Unknown,
    }
}

fn depth(p: &str) -> usize {
    if p.is_empty() {
        0
    } else {
        p.matches('/').count() + 1
    }
}

impl<'a> P<'a> {
    fn new(local: &'a [LocalEntry], st: &'a State, cfg: &'a PlanCfg) -> P<'a> {
        let mut lm = BTreeMap::new();
        let mut lkids: BTreeMap<&str, Vec<&LocalEntry>> = BTreeMap::new();
        for e in local {
            lm.insert(e.path.as_str(), e);
            lkids.entry(parent_of(&e.path)).or_default().push(e);
        }
        let mut rkids: BTreeMap<Rid, Vec<&RItem>> = BTreeMap::new();
        for r in st.remote.values() {
            if let Some(p) = &r.parent {
                rkids.entry(p.clone()).or_default().push(r);
            }
        }
        for v in rkids.values_mut() {
            v.sort_by(|a, b| a.name.cmp(&b.name).then(a.id.cmp(&b.id)));
        }
        let mut rpath = BTreeMap::new();
        for id in st.remote.keys() {
            if let Some(p) = st.rpath(id) {
                rpath.insert(id.clone(), p);
            }
        }
        P {
            st,
            cfg,
            root: st.root.clone(),
            local: lm,
            lkids,
            rkids,
            rpath,
            lpath_of: BTreeMap::new(),
            bound: BTreeMap::new(),
            claimed: BTreeSet::new(),
            items: Vec::new(),
            out: Plan::default(),
            deferred: 0,
            skip: BTreeSet::new(),
            identity_pending: BTreeSet::new(),
            expected: BTreeMap::new(),
            any_unreadable: local.iter().any(|e| e.unreadable.is_some()),
        }
    }

    /// The entry at `path`, or one of the folders on the way to it, was seen and could not be read: what stands there is
    /// unknown, so nothing may be decided at or below it (no delete, no upload, no download, no move, no forget).
    fn held_by_unreadable(&self, path: &str) -> bool {
        if !self.any_unreadable {
            return false;
        }
        let mut p = path;
        while !p.is_empty() {
            if self.local_by_key(p).is_some_and(|e| e.unreadable.is_some()) {
                return true;
            }
            p = parent_of(p);
        }
        false
    }

    /// A base item the folder may still hold behind an entry that cannot be read: its place (bound, else expected) is held,
    /// or, on a platform without file ids, it is not found and an unreadable entry of its kind without an id stands in the
    /// folder where it was (a rename that cannot be followed without reading it).
    fn base_held(&self, b: &BaseEntry) -> bool {
        if !self.any_unreadable {
            return false;
        }
        if let Some(p) = self.lpath_of.get(&b.rid) {
            return self.held_by_unreadable(p);
        }
        let Some(exp) = self.expected.get(&b.rid) else {
            return false;
        };
        if self.held_by_unreadable(exp) {
            return true;
        }
        self.lkids.get(parent_of(exp)).is_some_and(|kids| {
            kids.iter().any(|e| {
                e.unreadable.is_some() && e.fid.is_none() && !self.bound.contains_key(&e.path)
            })
        })
    }

    fn push(&mut self, op: Op, kind: Kind, phase: u8, paths: Vec<String>) {
        let order = self.items.len();
        let (dests, froms) = match &op {
            Op::MoveRemote { from, to, .. }
            | Op::MoveLocal { from, to, .. }
            | Op::RenameLocal { from, to } => (vec![to.clone()], vec![from.clone()]),
            Op::ChainRemote { steps } => (
                steps.iter().map(|s| s.2.clone()).collect(),
                steps.iter().map(|s| s.1.clone()).collect(),
            ),
            Op::ChainLocal { steps } => (
                steps.iter().map(|s| s.2.clone()).collect(),
                steps.iter().map(|s| s.1.clone()).collect(),
            ),
            _ => (vec![], vec![]),
        };
        self.items.push(Item {
            op,
            kind,
            paths,
            dests,
            froms,
            phase,
            order,
        });
    }

    fn remote_item(&self, rid: &Rid) -> Option<&'a RItem> {
        self.st.remote.get(rid)
    }

    fn rpath_of(&self, rid: &Rid) -> Option<&String> {
        self.rpath.get(rid)
    }

    /// Where a LOCAL path would live on the server: through its parent's binding, or (new parent) by name.
    fn target_rpath(&self, lpath: &str) -> Option<String> {
        if lpath.is_empty() {
            return Some(String::new());
        }
        let pp = parent_of(lpath);
        let pr = if pp.is_empty() {
            String::new()
        } else {
            match self
                .bound
                .get(pp)
                .filter(|r| self.st.remote.contains_key(*r))
            {
                Some(rid) => self.rpath_of(rid)?.clone(),
                None => self.target_rpath(pp)?,
            }
        };
        Some(join(&pr, base_name(lpath)))
    }

    /// Where a REMOTE item would live locally: through its parent's local path.
    fn target_lpath(&self, r: &RItem) -> Option<String> {
        let parent = r.parent.as_ref()?;
        let pl = if Some(parent) == self.root.as_ref() {
            String::new()
        } else if let Some(l) = self.lpath_of.get(parent) {
            l.clone()
        } else {
            self.target_lpath(self.remote_item(parent)?)?
        };
        Some(join(&pl, &r.name))
    }

    fn remote_child_by_key(&self, parent: &Rid, name: &str) -> Option<&'a RItem> {
        let k = key(name);
        self.rkids
            .get(parent)?
            .iter()
            .copied()
            .find(|c| key(&c.name) == k)
    }

    fn local_by_key(&self, path: &str) -> Option<&'a LocalEntry> {
        if let Some(e) = self.local.get(path) {
            return Some(*e);
        }
        let pp = parent_of(path);
        let k = key(base_name(path));
        self.lkids
            .get(pp)?
            .iter()
            .copied()
            .find(|e| key(base_name(&e.path)) == k)
    }

    /// A free conflict name next to `path`, free locally AND on the server side `rparent`.
    fn free_conflict(&self, path: &str, is_dir: bool, rparent: Option<&Rid>) -> String {
        let pp = parent_of(path);
        let name = base_name(path);
        let mut n = 1;
        loop {
            let cand = conflict_name(name, &self.cfg.device, &self.cfg.stamp, n, is_dir);
            let free_l = self.local_by_key(&join(pp, &cand)).is_none();
            let free_r = rparent.is_none_or(|r| self.remote_child_by_key(r, &cand).is_none());
            if free_l && free_r {
                return join(pp, &cand);
            }
            n += 1;
        }
    }

    // ---- matching: which local entry is which base item ------------------------------------

    fn match_local(&mut self) {
        let st = self.st;
        let mut fid_rid: BTreeMap<u64, &Rid> = BTreeMap::new();
        for b in st.base.values() {
            if let Some(f) = b.fid {
                fid_rid.insert(f, &b.rid);
            }
        }
        let mut taken_local: BTreeSet<&str> = BTreeSet::new();
        // 1. by fid (survives renames and moves), when a second proof agrees: an inode number is handed out again as soon
        // as its file is gone, so a new file can carry the number of a deleted one. See `fid_proof`.
        let mut pending: BTreeSet<String> = BTreeSet::new();
        let mut folders: Vec<(&LocalEntry, &BaseEntry)> = Vec::new();
        for e in self.local.values() {
            if let Some(f) = e.fid
                && let Some(rid) = fid_rid.get(&f)
                && let Some(b) = st.base.get(*rid)
                && b.is_dir == e.is_dir
                && !self.lpath_of.contains_key(*rid)
            {
                match fid_proof(e, b) {
                    Proof::Same => {}
                    Proof::Other => continue,
                    Proof::Unknown => {
                        pending.insert(e.path.clone());
                    }
                    Proof::ByContent => {
                        folders.push((e, b));
                        continue;
                    }
                }
                self.lpath_of.insert((*rid).clone(), e.path.clone());
                taken_local.insert(e.path.as_str());
            }
        }
        // a folder with no creation time to compare is the same folder when it holds nothing, or when something it held is
        // found inside it (the files were decided above, and do not depend on the folder). When all that is found is a file
        // not settled yet, the folder is bound and held with it, as the file is
        if !folders.is_empty() {
            let mut files_under: BTreeMap<&Rid, Vec<&Rid>> = BTreeMap::new();
            for b in st.base.values().filter(|b| !b.is_dir) {
                let mut cur = &b.parent;
                let mut hops = 0;
                while let Some(p) = st.base.get(cur) {
                    files_under.entry(&p.rid).or_default().push(&b.rid);
                    cur = &p.parent;
                    hops += 1;
                    if hops > 4096 {
                        break;
                    }
                }
            }
            for (e, b) in folders {
                // (a file bound but not settled yet counts too, and holds the folder with it until it is)
                let (mut settled, mut unsettled) = (false, false);
                for f in files_under.get(&b.rid).into_iter().flatten() {
                    if let Some(p) = self.lpath_of.get(*f)
                        && is_under(p, &e.path)
                    {
                        if pending.contains(p) {
                            unsettled = true;
                        } else {
                            settled = true;
                        }
                    }
                }
                let empty = !files_under.contains_key(&b.rid);
                if (empty || settled || unsettled) && !self.lpath_of.contains_key(&b.rid) {
                    if !empty && !settled {
                        pending.insert(e.path.clone());
                    }
                    self.lpath_of.insert(b.rid.clone(), e.path.clone());
                    taken_local.insert(e.path.as_str());
                }
            }
        }
        self.identity_pending = pending;
        // 2. by expected path, top-down (a safe-save replaces the inode: same path, new fid)
        let mut order: Vec<&BaseEntry> = st.base.values().collect();
        order.sort_by_key(|b| (self.base_depth(b), b.rid.clone()));
        let mut expected: BTreeMap<Rid, String> = BTreeMap::new();
        for b in order {
            let parent_path = if Some(&b.parent) == self.root.as_ref() {
                Some(String::new())
            } else if let Some(l) = self.lpath_of.get(&b.parent) {
                Some(l.clone())
            } else {
                expected.get(&b.parent).cloned()
            };
            let Some(pp) = parent_path else { continue };
            let exp = join(&pp, &b.name);
            expected.insert(b.rid.clone(), exp.clone());
            if self.lpath_of.contains_key(&b.rid) {
                continue;
            }
            // exact spelling first, then the same key (a case-folding volume may report another case)
            let cand = self.local.get(exp.as_str()).copied().or_else(|| {
                // the same name in the other Unicode form (macOS hands names back normalized), or, on a
                // case-folding volume, in another case
                let want = crate::names::nfc(&exp);
                self.local
                    .values()
                    .copied()
                    .find(|e| crate::names::nfc(&e.path) == want)
                    .or_else(|| {
                        if self.cfg.ci_volume {
                            self.local_by_key(&exp)
                        } else {
                            None
                        }
                    })
            });
            // (an entry that cannot be read holds the name whatever its kind: a link standing where a folder was)
            if let Some(e) = cand
                && !taken_local.contains(e.path.as_str())
                && (e.is_dir == b.is_dir || e.unreadable.is_some())
            {
                self.lpath_of.insert(b.rid.clone(), e.path.clone());
                taken_local.insert(e.path.as_str());
            }
        }
        // 3. a client with no file ids cannot see a rename: the file is "gone" from its old path and "new" at another. Local
        // evidence still identifies it when it is unambiguous: exactly one unbound base file has these bytes and exactly one
        // unbound local file without an id carries them. Then it IS that item (so a rename is a move, and a server-side
        // delete wins as it does for a client with ids). Anything less clear is left alone: the safe side.
        let mut base_by_hash: BTreeMap<Hash, Vec<&BaseEntry>> = BTreeMap::new();
        for b in st.base.values() {
            if b.is_dir || b.fid.is_some() {
                continue;
            }
            let Some(h) = b.hash else { continue };
            // unbound, or bound by its path to something with other bytes: the person renamed it and made something else
            // under the old name (or edited it and kept a copy: the same final tree, only the identity differs)
            let replaced = self
                .lpath_of
                .get(&b.rid)
                .and_then(|p| self.local.get(p.as_str()))
                .is_some_and(|e| e.hash != Some(h));
            if replaced || !self.lpath_of.contains_key(&b.rid) {
                base_by_hash.entry(h).or_default().push(b);
            }
        }
        let mut local_by_hash: BTreeMap<Hash, Vec<&LocalEntry>> = BTreeMap::new();
        // who holds a local path by path-matching alone, and whether the bytes there are not that item's own
        let holder: BTreeMap<&str, &BaseEntry> = self
            .lpath_of
            .iter()
            .filter_map(|(rid, p)| st.base.get(rid).map(|b| (p.as_str(), b)))
            .collect();
        for e in self.local.values() {
            let Some(h) = e.hash else { continue };
            // a local file with an id that some base entry already claims is that entry's; an id nobody claims does not
            // stop a base entry WITHOUT an id (one whose identity was never learned) from following its bytes
            if e.is_dir || e.fid.is_some_and(|f| fid_rid.contains_key(&f)) {
                continue;
            }
            // free, or standing on the old name of an item whose bytes it does not have (replaced by a renamed file)
            let free = !taken_local.contains(e.path.as_str())
                || holder
                    .get(e.path.as_str())
                    .is_some_and(|o| !o.is_dir && o.fid.is_none() && o.hash != Some(h));
            if free {
                local_by_hash.entry(h).or_default().push(e);
            }
        }
        for (h, bs) in &base_by_hash {
            if let ([b], Some([e])) = (bs.as_slice(), local_by_hash.get(h).map(Vec::as_slice)) {
                // the item that was path-matched to this file loses it: the person replaced it (its own bytes are gone)
                let evicted: Vec<Rid> = self
                    .lpath_of
                    .iter()
                    .filter(|(r, p)| **p == e.path && **r != b.rid)
                    .map(|(r, _)| r.clone())
                    .collect();
                for r in evicted {
                    self.lpath_of.remove(&r);
                }
                if let Some(old) = self.lpath_of.insert(b.rid.clone(), e.path.clone()) {
                    taken_local.remove(old.as_str());
                }
                taken_local.insert(e.path.as_str());
            }
        }
        for (rid, p) in &self.lpath_of {
            self.bound.insert(p.clone(), rid.clone());
        }
        self.expected = expected;
    }

    fn base_depth(&self, b: &BaseEntry) -> usize {
        let mut d = 0;
        let mut cur = &b.parent;
        while Some(cur) != self.root.as_ref() && d < 4096 {
            match self.st.base.get(cur) {
                Some(p) => {
                    cur = &p.parent;
                    d += 1;
                }
                None => break,
            }
        }
        d
    }

    // ---- the normal mode -----------------------------------------------------------------------

    fn normal(&mut self) {
        let Some(root) = self.root.clone() else {
            return;
        };
        self.match_local();
        self.screen_local();

        let st = self.st;
        let mut bases: Vec<&BaseEntry> = st.base.values().collect();
        bases.sort_by_key(|b| (self.base_depth(b), b.rid.clone()));

        // survivors of a remotely deleted folder decide whether it is recreated
        let mut rebind: Vec<Rid> = Vec::new();
        let mut local_deletes: Vec<(usize, Op, String)> = Vec::new();
        let mut moves_remote: Vec<(Rid, String, String, i64)> = Vec::new();
        let mut moves_local: Vec<(Rid, String, String)> = Vec::new();

        for b in &bases {
            let r = self.remote_item(&b.rid);
            if self.base_held(b) {
                // present here with an unknown content: the base keeps what it knew, nothing is planned for it
                if let Some(r) = r {
                    self.claimed.insert(r.id.clone());
                }
                continue;
            }
            let l = self
                .lpath_of
                .get(&b.rid)
                .and_then(|p| self.local.get(p.as_str()).copied());
            match (l, r) {
                (None, None) => {
                    self.push(Op::Forget { rid: b.rid.clone() }, Kind::Create, 0, vec![])
                }
                (Some(l), Some(r)) => {
                    self.claimed.insert(r.id.clone());
                    self.both(b, l, r, &mut moves_remote, &mut moves_local);
                }
                (Some(l), None) => {
                    // the server no longer has it
                    if self.skip.contains(&l.path) {
                        // the local file stays where it is (blocked or held back: never deleted), but the item it
                        // stood for is gone: the base must not keep an entry for it
                        self.push(Op::Forget { rid: b.rid.clone() }, Kind::Create, 0, vec![]);
                        continue;
                    }
                    if l.is_dir {
                        rebind.push(b.rid.clone()); // decided after the children
                    } else if l.hash == b.hash && l.stable && !self.is_released(&l.path, l.hash) {
                        local_deletes.push((
                            depth(&l.path),
                            Op::DeleteLocal {
                                rid: Some(b.rid.clone()),
                                lpath: l.path.clone(),
                                expect: l.hash,
                                is_dir: false,
                            },
                            l.path.clone(),
                        ));
                    } else if l.stable {
                        // edited here, deleted there: the edit wins, the file is created again (and so does a file a person
                        // released: a restore of a set the server deleted that a cut pass left half done)
                        self.push(Op::Forget { rid: b.rid.clone() }, Kind::Create, 0, vec![]);
                        self.bound.remove(&l.path);
                    }
                }
                (None, Some(r)) => self.local_missing(b, r),
            }
        }

        // directories deleted on the server: delete locally when nothing survives, else recreate
        rebind.sort_by_key(|rid| {
            std::cmp::Reverse(depth(self.lpath_of.get(rid).map_or("", String::as_str)))
        });
        let mut deleting: BTreeSet<String> =
            local_deletes.iter().map(|(_, _, p)| p.clone()).collect();
        for rid in rebind {
            let Some(path) = self.lpath_of.get(&rid).cloned() else {
                continue;
            };
            let survivors = self
                .lkids
                .get(path.as_str())
                .is_some_and(|k| k.iter().any(|c| !deleting.contains(&c.path)));
            if survivors {
                self.push(Op::Forget { rid: rid.clone() }, Kind::Create, 0, vec![]);
                self.bound.remove(&path);
            } else {
                deleting.insert(path.clone());
                local_deletes.push((
                    depth(&path),
                    Op::DeleteLocal {
                        rid: Some(rid.clone()),
                        lpath: path.clone(),
                        expect: None,
                        is_dir: true,
                    },
                    path,
                ));
            }
        }
        local_deletes.sort_by_key(|(d, _, _)| std::cmp::Reverse(*d));
        for (_, op, path) in local_deletes {
            self.push(op, Kind::Del, 5, vec![path]);
        }

        self.local_new(&root);
        self.remote_new(&root);
        self.order_moves(moves_remote, moves_local);
    }

    /// Entries that must not be planned this round.
    fn screen_local(&mut self) {
        let st = self.st;
        let mut skip = BTreeSet::new();
        for e in self.local.values() {
            let name = base_name(&e.path);
            if is_hidden(name) || self.cfg.ignore.matches(&e.path) {
                // (before the settle check: a stalled partial download must not keep the folder from ever being quiet)
                skip.insert(e.path.clone());
            } else if let Some(why) = e.unreadable {
                self.out.blocked.push((e.path.clone(), why.why()));
                skip.insert(e.path.clone());
            } else if !local_name_ok(name, self.cfg.strict_names) {
                self.out
                    .blocked
                    .push((e.path.clone(), "invalid_name".into()));
                skip.insert(e.path.clone());
            } else if !e.stable || self.identity_pending.contains(&e.path) {
                self.deferred += 1;
                skip.insert(e.path.clone());
            }
        }
        // two local names with one key cannot both reach a server that keys on casefold(NFC)
        for kids in self.lkids.values() {
            let mut by_key: BTreeMap<String, Vec<&LocalEntry>> = BTreeMap::new();
            for k in kids {
                by_key.entry(key(base_name(&k.path))).or_default().push(k);
            }
            for group in by_key.values().filter(|g| g.len() > 1) {
                // the one that is already bound keeps the name; the others are blocked
                let keeper = group
                    .iter()
                    .find(|e| self.bound.contains_key(&e.path))
                    .map(|e| e.path.clone());
                for e in group {
                    if Some(&e.path) != keeper.as_ref() && !self.bound.contains_key(&e.path) {
                        self.out
                            .blocked
                            .push((e.path.clone(), "name_collision".into()));
                        skip.insert(e.path.clone());
                    }
                }
            }
        }
        // inside a skipped folder nothing is planned either
        let dirs: Vec<String> = skip.iter().cloned().collect();
        for e in self.local.values() {
            if dirs
                .iter()
                .any(|d| e.path != *d && is_under(&e.path, d) && !self.bound.contains_key(d))
            {
                skip.insert(e.path.clone());
            }
        }
        // quarantine: stays while the bytes are the ones quarantined and the server still lacks the path
        for (path, q) in &st.quarantine {
            if self.held_by_unreadable(path) {
                // cannot be read now: the decision stands until it can
                skip.insert(path.clone());
                continue;
            }
            match self.local.get(path.as_str()) {
                // released: a new file like any other, whatever the evidence says; the marker goes once it is bound
                // (also when the path is bound to an item: the release covers the upload of an edit)
                Some(e) if e.hash == q.hash && q.why == WHY_RELEASED => {
                    // bound to an item that holds exactly these bytes: the release has done its job
                    if self
                        .bound
                        .get(path)
                        .and_then(|r| st.remote.get(r))
                        .is_some_and(|r| r.hash == e.hash)
                    {
                        self.out.unquarantine.push(path.clone());
                    }
                }
                // (a file held back as an edit onto a bound name stays held too: it is the same decision)
                Some(e)
                    if (!self.bound.contains_key(path) || q.why == WHY_AMBIGUOUS)
                        && e.hash == q.hash =>
                {
                    // released only when the server holds exactly these bytes under exactly this name
                    // (then it is simply in sync); any other occupant of the name leaves it quarantined
                    let same = self
                        .target_rpath(path)
                        .and_then(|rp| self.remote_at(&rp))
                        .is_some_and(|x| {
                            !x.is_dir && x.hash == e.hash && x.name == base_name(path)
                        });
                    if same {
                        self.out.unquarantine.push(path.clone());
                    } else {
                        skip.insert(path.clone());
                    }
                }
                _ => self.out.unquarantine.push(path.clone()),
            }
        }
        self.skip = skip;
    }

    /// Some folder on the way to `path` is blocked or held back here (a name collision, an invalid name): nothing can land there.
    fn under_skipped(&self, path: &str) -> bool {
        let mut p = parent_of(path);
        while !p.is_empty() {
            if self.skip.contains(p) || self.skip.iter().any(|s| key(s) == key(p)) {
                return true;
            }
            p = parent_of(p);
        }
        false
    }

    /// A person released this path (and the bytes are still the ones released).
    fn is_released(&self, path: &str, hash: Option<Hash>) -> bool {
        self.st
            .quarantine
            .get(path)
            .is_some_and(|q| q.why == WHY_RELEASED && q.hash == hash)
    }

    fn remote_at(&self, rpath: &str) -> Option<&'a RItem> {
        let root = self.root.as_ref()?;
        let mut cur = root.clone();
        let mut found = None;
        for comp in rpath.split('/').filter(|c| !c.is_empty()) {
            let c = self.remote_child_by_key(&cur, comp)?;
            cur = c.id.clone();
            found = Some(c);
        }
        found
    }

    /// Both sides have the item.
    fn both(
        &mut self,
        b: &BaseEntry,
        l: &LocalEntry,
        r: &RItem,
        moves_remote: &mut Vec<(Rid, String, String, i64)>,
        moves_local: &mut Vec<(Rid, String, String)>,
    ) {
        if self.skip.contains(&l.path) {
            return;
        }
        let rpath = self.rpath_of(&r.id).cloned().unwrap_or_default();
        let lp_parent = parent_of(&l.path);
        let lparent_rid = if lp_parent.is_empty() {
            self.root.clone()
        } else {
            self.bound.get(lp_parent).cloned()
        };
        let lname = base_name(&l.path);
        let l_swap = lname.starts_with(SWAP_PREFIX);
        let r_swap = r.name.starts_with(SWAP_PREFIX);
        let local_place_same_as_remote =
            lparent_rid.as_ref() == r.parent.as_ref() && same_name(lname, &r.name);
        let lp = !l_swap && !(lparent_rid.as_ref() == Some(&b.parent) && same_name(lname, &b.name));
        let rp = !r_swap && (r.parent.as_ref() != Some(&b.parent) || !same_name(&r.name, &b.name));

        // ---- place
        let mut place_busy = false;
        if l_swap && !r_swap {
            // a local rename cycle was cut short: finish it by going where the server has the item
            if let Some(to) = self.target_lpath(r) {
                if !self.local_ancestor_is_file(&to) {
                    moves_local.push((b.rid.clone(), l.path.clone(), to));
                }
                place_busy = true;
            }
        } else if r_swap && !l_swap {
            // a server-side cycle was cut short: finish it where the folder has the item
            if !local_place_same_as_remote && let Some(to) = self.target_rpath(&l.path) {
                moves_remote.push((b.rid.clone(), rpath.clone(), to, r.place_rev));
                place_busy = true;
            }
        } else if lp && rp {
            if local_place_same_as_remote {
                self.push(
                    Op::Adopt {
                        rid: b.rid.clone(),
                        lpath: l.path.clone(),
                    },
                    Kind::Create,
                    0,
                    vec![],
                );
            } else if let Some(to) = self.target_lpath(r) {
                // two moves of one item: the server's place wins
                if self.under_skipped(&to) {
                    // it cannot land where the server has it (a blocked folder): it stays, and says so
                    self.out.blocked.push((
                        l.path.clone(),
                        format!("not_synced_here: its place on the server ({to}) is under a blocked name"),
                    ));
                } else if !self.local_ancestor_is_file(&to) {
                    moves_local.push((b.rid.clone(), l.path.clone(), to));
                } else if !l.is_dir && is_under(&to, &l.path) {
                    // the item itself stands where its destination's parent must be (the person renamed it to the name the
                    // server now uses for a folder): it steps aside first, the swap name is finished next round
                    let tmp = join(parent_of(&l.path), &format!("{SWAP_PREFIX}{}", b.rid.0));
                    moves_local.push((b.rid.clone(), l.path.clone(), tmp));
                }
                place_busy = true;
            }
        } else if lp {
            if let Some(to) = self.target_rpath(&l.path)
                && self.parent_exists_or_planned(&to)
            {
                if self.would_cycle(&b.rid, &to) {
                    // the server's tree wins: the person's move would make a cycle with what the other side did, so
                    // it is undone here (the item goes back where the server has it) and the rest follows from that
                    if let Some(back) = self.target_lpath(r)
                        && !self.local_ancestor_is_file(&back)
                        && back != l.path
                    {
                        moves_local.push((b.rid.clone(), l.path.clone(), back));
                    }
                } else if to == rpath {
                    // the same place by name: only the way the base names the parent differs. Nothing to move.
                    self.push(
                        Op::Adopt {
                            rid: b.rid.clone(),
                            lpath: l.path.clone(),
                        },
                        Kind::Create,
                        0,
                        vec![],
                    );
                } else {
                    moves_remote.push((b.rid.clone(), rpath.clone(), to, r.place_rev));
                }
                place_busy = true;
            }
        } else if rp && let Some(to) = self.target_lpath(r) {
            if self.held_by_unreadable(&to) {
                // its place on the server is behind an entry that cannot be read here: it stays, and says so
                self.out.blocked.push((
                    l.path.clone(),
                    format!("{WHY_UNREADABLE}its place on the server ({to}) cannot be read here"),
                ));
            } else {
                moves_local.push((b.rid.clone(), l.path.clone(), to));
            }
            place_busy = true;
        }
        if l.is_dir {
            if !place_busy
                && (b.place_rev != r.place_rev
                    || b.fid != l.fid
                    || (l.born.is_some() && b.born != l.born))
            {
                self.push(
                    Op::Adopt {
                        rid: b.rid.clone(),
                        lpath: l.path.clone(),
                    },
                    Kind::Create,
                    0,
                    vec![],
                );
            }
            return;
        }

        // ---- content
        let lc = l.hash != b.hash;
        let rc = r.content_rev != b.content_rev || r.hash != b.hash;
        // "edited" into the bytes of something the server deleted on purpose, or that this client holds back elsewhere: a
        // different file was put on this name (a rename onto it), not an edit. It is held back like the original was.
        if lc
            && let Some(h) = l.hash
            && !self.is_released(&l.path, l.hash)
            && (self.cfg.tombstoned.contains(&h)
                || self.cfg.unknown_outcome.contains(&h)
                || self
                    .st
                    .quarantine
                    .iter()
                    .any(|(p, q)| *p != l.path && q.hash == Some(h) && q.why != WHY_RELEASED))
        {
            self.out.quarantine.push((
                l.path.clone(),
                Quarantined {
                    hash: l.hash,
                    why: WHY_AMBIGUOUS.into(),
                },
            ));
            return;
        }
        match (lc, rc) {
            (false, false) => {
                if !place_busy
                    && (r.place_rev != b.place_rev
                        || l.fid != b.fid
                        || (l.born.is_some() && b.born != l.born))
                {
                    self.push(
                        Op::Adopt {
                            rid: b.rid.clone(),
                            lpath: l.path.clone(),
                        },
                        Kind::Create,
                        0,
                        vec![],
                    );
                }
            }
            (true, false) => {
                if let Some(h) = l.hash {
                    self.push(
                        Op::Upload {
                            lpath: l.path.clone(),
                            rpath: rpath.clone(),
                            hash: h,
                            size: l.size,
                            base: UpBase::Update {
                                rid: r.id.clone(),
                                etag: r.etag.clone(),
                            },
                        },
                        Kind::Content,
                        4,
                        vec![l.path.clone(), rpath],
                    );
                }
            }
            (false, true) => {
                self.push(
                    Op::Download {
                        rid: r.id.clone(),
                        lpath: l.path.clone(),
                        replace: l.hash,
                    },
                    Kind::Content,
                    4,
                    vec![l.path.clone(), rpath],
                );
            }
            (true, true) => {
                if l.hash == r.hash && l.hash.is_some() {
                    self.push(
                        Op::Adopt {
                            rid: b.rid.clone(),
                            lpath: l.path.clone(),
                        },
                        Kind::Create,
                        0,
                        vec![],
                    );
                } else if let Some(h) = l.hash {
                    let copy = self.free_conflict(&l.path, false, r.parent.as_ref());
                    self.push(
                        Op::ConflictDownload {
                            rid: r.id.clone(),
                            lpath: l.path.clone(),
                            copy: copy.clone(),
                            local: h,
                        },
                        Kind::Mv,
                        3,
                        vec![l.path.clone(), copy, rpath],
                    );
                }
            }
        }
    }

    /// The server has it, the folder does not (and the base knew it).
    fn local_missing(&mut self, b: &BaseEntry, r: &RItem) {
        let Some(rpath) = self.rpath_of(&r.id).cloned() else {
            return;
        };
        self.claimed.insert(r.id.clone());
        if self.held_by_unreadable(&rpath)
            || self
                .target_lpath(r)
                .is_some_and(|to| self.held_by_unreadable(&to))
        {
            // its place on the server is behind an entry that cannot be read here: whatever is decided for it waits
            return;
        }
        // (only where the folder would go in ONE recursive delete: everything below known and unmoved. Where something below
        // has changed or moved in, the folder is brought back here instead and nothing below it is deleted with it.)
        if r.is_dir
            && self.dir_subtree_state(r) == (true, false)
            && let Some(kept) = self.child_kept_here(r)
        {
            // the folder is gone from here, but something it holds on the server still stands in this folder elsewhere (moved
            // out of it, or the folder was renamed where the client cannot follow folders). A recursive delete now would take
            // that item off the server with it, and its bytes would then read as deleted on purpose. The item's own move
            // goes first; the folder is decided when nothing of it is kept here.
            match self.local.get(kept.as_str()) {
                // not settled yet: its move comes in a later round
                Some(e) if !e.stable => self.deferred += 1,
                // held back here for good (an ignored or invalid name, a collision, a quarantine): its move is never planned,
                // so the folder stays on the server and says why
                _ if self.skip.contains(&kept) || self.under_skipped(&kept) => {
                    self.out.blocked.push((
                        rpath.clone(),
                        format!("not_synced_here: it still holds {kept}, which is not synced"),
                    ))
                }
                _ => self.deferred += 1,
            }
            return;
        }
        if r.is_dir {
            // deleted here. If everything under it is known and unchanged, one guarded delete;
            // otherwise the known-unchanged files go one by one and the survivors bring the folder back.
            let (all_known, survivors) = self.dir_subtree_state(r);
            if all_known && !survivors {
                self.push(
                    Op::DeleteRemote {
                        rid: r.id.clone(),
                        rpath: rpath.clone(),
                        base_content_rev: None,
                        base_dir_rev: Some(r.dir_rev),
                        is_dir: true,
                    },
                    Kind::Del,
                    5,
                    vec![rpath],
                );
            } else if survivors && let Some(to) = self.target_lpath(r) {
                if self.held_by_unreadable(&to) {
                    return;
                }
                if let Some(le) = self.local_by_key(&to) {
                    // something else is there (a quarantined file, say): it makes room, nothing is overwritten
                    self.yield_quarantined(le, r.parent.as_ref());
                    return;
                }
                self.push(
                    Op::MkdirLocal {
                        rid: r.id.clone(),
                        lpath: to.clone(),
                    },
                    Kind::Create,
                    1,
                    vec![to],
                );
                self.lpath_of
                    .insert(r.id.clone(), self.target_lpath(r).unwrap_or_default());
            }
            return;
        }
        // a file
        if self.under_deleted_dir(r) {
            return; // the folder-level decision covers it
        }
        if r.content_rev == b.content_rev && r.hash == b.hash {
            self.push(
                Op::DeleteRemote {
                    rid: r.id.clone(),
                    rpath: rpath.clone(),
                    base_content_rev: Some(b.content_rev),
                    base_dir_rev: None,
                    is_dir: false,
                },
                Kind::Del,
                5,
                vec![rpath],
            );
        } else if let Some(to) = self.target_lpath(r)
            && !self.held_by_unreadable(&to)
        {
            // changed there, deleted here: the edit wins, the file comes back
            self.push(
                Op::Download {
                    rid: r.id.clone(),
                    lpath: to.clone(),
                    replace: None,
                },
                Kind::Create,
                4,
                vec![to, rpath],
            );
        }
    }

    /// The local path of an item below the server folder `d` that this folder still holds (somewhere else, since `d` itself is
    /// missing here), if there is one.
    fn child_kept_here(&self, d: &RItem) -> Option<String> {
        let mut stack: Vec<&RItem> = self
            .rkids
            .get(&d.id)
            .map(|v| v.to_vec())
            .unwrap_or_default();
        while let Some(x) = stack.pop() {
            // only an item the SERVER left where both sides last agreed: the person moved it out of the folder here, so its
            // move goes up and lands. One the server moved (into this folder, or within it) follows the ordinary rules
            // (the server's place, the folder made again for it), as before.
            if let Some(b) = self.st.base.get(&x.id)
                && x.parent.as_ref() == Some(&b.parent)
                && same_name(&x.name, &b.name)
                && let Some(p) = self.lpath_of.get(&x.id)
                && self.local.contains_key(p.as_str())
                // (a transient swap name is the engine's own step aside: that item goes back to its place in the folder)
                && !base_name(p).starts_with(SWAP_PREFIX)
            {
                return Some(p.clone());
            }
            if let Some(k) = self.rkids.get(&x.id) {
                stack.extend(k.iter().copied());
            }
        }
        None
    }

    /// For a folder missing locally: (every item below is known to the base, some item below must stay).
    fn dir_subtree_state(&self, d: &RItem) -> (bool, bool) {
        let (mut all_known, mut survivors) = (true, false);
        let mut stack: Vec<&RItem> = self
            .rkids
            .get(&d.id)
            .map(|v| v.to_vec())
            .unwrap_or_default();
        while let Some(x) = stack.pop() {
            match self.st.base.get(&x.id) {
                None => {
                    all_known = false;
                    survivors = true;
                }
                Some(bx) => {
                    let changed =
                        !x.is_dir && (x.content_rev != bx.content_rev || x.hash != bx.hash);
                    let moved_in = x.parent != Some(bx.parent.clone()) || x.name != bx.name;
                    if changed || moved_in {
                        survivors = true;
                    }
                }
            }
            if let Some(k) = self.rkids.get(&x.id) {
                stack.extend(k.iter().copied());
            }
        }
        (all_known, survivors)
    }

    fn under_deleted_dir(&self, r: &RItem) -> bool {
        // an ancestor folder whose single delete will carry this file away
        let mut cur = r.parent.clone();
        let mut n = 0;
        while let Some(p) = cur {
            if Some(&p) == self.root.as_ref() || n > 4096 {
                return false;
            }
            let Some(pi) = self.remote_item(&p) else {
                return false;
            };
            if self.st.base.contains_key(&p) && !self.lpath_of.contains_key(&p) {
                let (known, surv) = self.dir_subtree_state(pi);
                if known && !surv {
                    return true;
                }
            }
            cur = pi.parent.clone();
            n += 1;
        }
        false
    }

    /// Local entries the server has no item for: new files and folders (and edits that outlived a delete).
    fn local_new(&mut self, _root: &Rid) {
        let mut paths: Vec<&'a LocalEntry> = self
            .local
            .values()
            .copied()
            .filter(|e| !self.bound.contains_key(&e.path) && !self.skip.contains(&e.path))
            .collect();
        paths.sort_by(|a, b| {
            depth(&a.path)
                .cmp(&depth(&b.path))
                .then(a.path.cmp(&b.path))
        });
        for e in paths {
            // a parent that is skipped (blocked) or not creatable blocks the child
            let pp = parent_of(&e.path);
            if !pp.is_empty() && self.skip.contains(pp) {
                continue;
            }
            let Some(rp) = self.target_rpath(&e.path) else {
                continue;
            };
            let rparent_path = parent_of(&rp).to_owned();
            let rparent = if rparent_path.is_empty() {
                self.root.clone()
            } else {
                self.remote_at(&rparent_path)
                    .filter(|i| i.is_dir)
                    .map(|i| i.id.clone())
            };
            // the parent must exist on the server, or be created by this very plan (earlier in the list)
            let parent_ok = rparent.is_some() || (!pp.is_empty() && self.new_dirs_contains(pp));
            if !parent_ok {
                continue;
            }
            let existing = rparent
                .as_ref()
                .and_then(|p| self.remote_child_by_key(p, base_name(&e.path)));
            match existing {
                Some(x) if self.claimed.contains(&x.id) => {
                    // the name is taken by an item that is another local entry's: this one yields
                    let to = self.free_conflict(&e.path, e.is_dir, rparent.as_ref());
                    self.push(
                        Op::RenameLocal {
                            from: e.path.clone(),
                            to: to.clone(),
                        },
                        Kind::Mv,
                        3,
                        vec![e.path.clone(), to],
                    );
                }
                Some(x) => {
                    let same_name_exact = x.name == base_name(&e.path);
                    let adopt = same_name_exact
                        && ((e.is_dir && x.is_dir)
                            || (!e.is_dir && !x.is_dir && e.hash.is_some() && e.hash == x.hash));
                    if adopt {
                        self.claimed.insert(x.id.clone());
                        self.bound.insert(e.path.clone(), x.id.clone());
                        self.lpath_of.insert(x.id.clone(), e.path.clone());
                        self.push(
                            Op::Adopt {
                                rid: x.id.clone(),
                                lpath: e.path.clone(),
                            },
                            Kind::Create,
                            0,
                            vec![],
                        );
                    } else {
                        let to = self.free_conflict(&e.path, e.is_dir, rparent.as_ref());
                        self.push(
                            Op::RenameLocal {
                                from: e.path.clone(),
                                to: to.clone(),
                            },
                            Kind::Mv,
                            3,
                            vec![e.path.clone(), to],
                        );
                    }
                }
                None => {
                    if e.is_dir {
                        self.push(
                            Op::Mkdir {
                                lpath: e.path.clone(),
                                rpath: rp.clone(),
                            },
                            Kind::Create,
                            1,
                            vec![rp],
                        );
                    } else if let Some(h) = e.hash {
                        let held = if self.cfg.tombstoned.contains(&h) {
                            Some(WHY_DELETED)
                        } else if self.cfg.unknown_outcome.contains(&h) {
                            Some(WHY_UNKNOWN)
                        } else {
                            None
                        };
                        if let Some(why) = held
                            && !self.is_released(&e.path, e.hash)
                        {
                            self.out.quarantine.push((
                                e.path.clone(),
                                Quarantined {
                                    hash: Some(h),
                                    why: why.into(),
                                },
                            ));
                            continue;
                        }
                        self.push(
                            Op::Upload {
                                lpath: e.path.clone(),
                                rpath: rp.clone(),
                                hash: h,
                                size: e.size,
                                base: UpBase::Create,
                            },
                            Kind::Create,
                            4,
                            vec![rp],
                        );
                    }
                }
            }
        }
    }

    /// A quarantined local entry sits where the server has something else: it moves aside (and stays
    /// quarantined under its new name), so the server's item can land. Nothing is uploaded or deleted.
    fn yield_quarantined(&mut self, le: &LocalEntry, rparent: Option<&Rid>) {
        let Some(q) = self.st.quarantine.get(&le.path) else {
            return;
        };
        if self
            .items
            .iter()
            .any(|i| matches!(&i.op, Op::RenameLocal { from, .. } if *from == le.path))
        {
            return;
        }
        let to = self.free_conflict(&le.path, le.is_dir, rparent);
        self.out.quarantine.push((to.clone(), q.clone()));
        self.out.unquarantine.push(le.path.clone());
        self.push(
            Op::RenameLocal {
                from: le.path.clone(),
                to: to.clone(),
            },
            Kind::Mv,
            3,
            vec![le.path.clone(), to],
        );
    }

    /// The folder a path would land in exists on the server (as a folder) or is created by this plan.
    /// Putting `rid` at `rpath` on the server would put it inside itself (the server's tree has the destination's parent
    /// below `rid`): the other side moved a folder the person's move now lands in.
    fn would_cycle(&self, rid: &Rid, rpath: &str) -> bool {
        let pp = parent_of(rpath);
        let mut cur = if pp.is_empty() {
            return false;
        } else {
            match self.remote_at(pp) {
                Some(i) => i.id.clone(),
                None => return false,
            }
        };
        for _ in 0..4096 {
            if &cur == rid {
                return true;
            }
            match self.remote_item(&cur).and_then(|i| i.parent.clone()) {
                Some(p) => cur = p,
                None => return false,
            }
        }
        true
    }

    fn parent_exists_or_planned(&self, rpath: &str) -> bool {
        let pp = parent_of(rpath);
        pp.is_empty() || self.remote_at(pp).is_some_and(|i| i.is_dir) || self.new_dirs_contains(pp)
    }

    fn files_below(&self, rid: &Rid) -> usize {
        let (mut n, mut stack) = (0, vec![rid.clone()]);
        while let Some(d) = stack.pop() {
            for c in self.rkids.get(&d).into_iter().flatten() {
                if c.is_dir {
                    stack.push(c.id.clone());
                } else {
                    n += 1;
                }
            }
        }
        n
    }

    /// Some folder on the way to `path` is a FILE in the folder right now (the person made one where the server has a
    /// folder): a move there cannot land; the name conflict is settled first (the file gets a conflict name).
    fn local_ancestor_is_file(&self, path: &str) -> bool {
        let mut p = parent_of(path);
        while !p.is_empty() {
            if self.local.get(p).is_some_and(|e| !e.is_dir) {
                return true;
            }
            p = parent_of(p);
        }
        false
    }

    fn new_dirs_contains(&self, path: &str) -> bool {
        self.items
            .iter()
            .any(|i| matches!(&i.op, Op::Mkdir { lpath, .. } if lpath == path))
    }

    /// Items the folder does not have and the base never knew: download them.
    fn remote_new(&mut self, root: &Rid) {
        let mut stack: Vec<&RItem> = self.rkids.get(root).map(|v| v.to_vec()).unwrap_or_default();
        stack.reverse();
        let mut seen_keys: BTreeMap<(Rid, String), Rid> = BTreeMap::new();
        while let Some(r) = stack.pop() {
            if let Some(k) = self.rkids.get(&r.id) {
                let mut kk: Vec<&RItem> = k.to_vec();
                kk.reverse();
                stack.extend(kk);
            }
            if self.st.base.contains_key(&r.id) || self.claimed.contains(&r.id) {
                continue;
            }
            let Some(parent) = r.parent.clone() else {
                continue;
            };
            // a case-folding volume cannot hold two server names with one key: the first keeps it
            let k = (parent.clone(), key(&r.name));
            if self.cfg.ci_volume {
                if let Some(first) = seen_keys.get(&k)
                    && *first != r.id
                {
                    self.out.blocked.push((
                        self.rpath_of(&r.id).cloned().unwrap_or_default(),
                        "hidden_to_ci_client".into(),
                    ));
                    continue;
                }
                seen_keys.insert(k, r.id.clone());
            }
            if !local_name_ok(&r.name, self.cfg.strict_names) || is_hidden(&r.name) {
                self.out.blocked.push((
                    self.rpath_of(&r.id).cloned().unwrap_or_default(),
                    "invalid_name".into(),
                ));
                continue;
            }
            if let Some(rp) = self
                .rpath_of(&r.id)
                .filter(|p| self.cfg.ignore.matches(p))
                .cloned()
            {
                // an ignored name on the server is not brought here (and nothing here is changed for it)
                self.out.blocked.push((rp, "ignored".into()));
                continue;
            }
            let Some(to) = self.target_lpath(r) else {
                continue;
            };
            if self.held_by_unreadable(&to) {
                // a name (or a folder) here that cannot be read: nothing lands on it or in it
                continue;
            }
            // the parent must exist locally: bound already, or made by this plan
            let pp = parent_of(&to);
            let parent_ok = pp.is_empty()
                || self.local.get(pp).is_some_and(|e| e.is_dir)
                || self
                    .items
                    .iter()
                    .any(|i| matches!(&i.op, Op::MkdirLocal { lpath, .. } if lpath == pp));
            if !parent_ok || self.skip.contains(pp) {
                continue;
            }
            if let Some(le) = self.local_by_key(&to) {
                // a volume that tells cases apart holds `A` and `a` side by side: another item standing under the other
                // spelling does not stand in the way of this one (it may even be waiting on a move that cannot happen yet)
                let coexists = !self.cfg.ci_volume
                    && le.path != to
                    && !self.local.contains_key(to.as_str())
                    && self.bound.contains_key(&le.path);
                if !coexists {
                    // a local entry is there: local_new decides (adopt or conflict name); a quarantined one makes room
                    self.yield_quarantined(le, r.parent.as_ref());
                    continue;
                }
            }
            self.lpath_of.insert(r.id.clone(), to.clone());
            let rp = self.rpath_of(&r.id).cloned().unwrap_or_default();
            if r.is_dir {
                self.push(
                    Op::MkdirLocal {
                        rid: r.id.clone(),
                        lpath: to.clone(),
                    },
                    Kind::Create,
                    1,
                    vec![to],
                );
            } else {
                self.push(
                    Op::Download {
                        rid: r.id.clone(),
                        lpath: to.clone(),
                        replace: None,
                    },
                    Kind::Create,
                    4,
                    vec![to, rp],
                );
            }
        }
    }

    // ---- moves: cycles are cut with a transient name -------------------------------------------

    fn order_moves(&mut self, mr: Vec<(Rid, String, String, i64)>, ml: Vec<(Rid, String, String)>) {
        // a move whose target is the source of another move of the same side is part of a chain
        let (cyc_r, rest_r) = split_cycles(mr.iter().map(|m| (m.1.clone(), m.2.clone())).collect());
        for cyc in cyc_r {
            let idx: Vec<&(Rid, String, String, i64)> = cyc.iter().map(|i| &mr[*i]).collect();
            let tmp = join(
                parent_of(&idx[0].1),
                &format!("{SWAP_PREFIX}{}", idx[0].0.0),
            );
            let mut steps = vec![(
                idx[0].0.clone(),
                idx[0].1.clone(),
                tmp.clone(),
                Some(idx[0].3),
            )];
            for m in idx.iter().skip(1).rev() {
                steps.push((m.0.clone(), m.1.clone(), m.2.clone(), Some(m.3)));
            }
            steps.push((idx[0].0.clone(), tmp, idx[0].2.clone(), None));
            let paths = idx
                .iter()
                .flat_map(|m| [m.1.clone(), m.2.clone()])
                .collect();
            self.push(Op::ChainRemote { steps }, Kind::Mv, 3, paths);
        }
        for i in rest_r {
            let m = &mr[i];
            // the target name may be held by an unrelated server item: the mover yields locally
            let to_parent = parent_of(&m.2).to_owned();
            let rparent = if to_parent.is_empty() {
                self.root.clone()
            } else {
                self.remote_at(&to_parent).map(|x| x.id.clone())
            };
            if let Some(rparent) = rparent
                && let Some(x) = self.remote_child_by_key(&rparent, base_name(&m.2))
                && x.id != m.0
            {
                if let Some(lp) = self.lpath_of.get(&m.0).cloned() {
                    let to = self.free_conflict(
                        &lp,
                        self.remote_item(&m.0).is_some_and(|r| r.is_dir),
                        Some(&rparent),
                    );
                    self.push(
                        Op::RenameLocal {
                            from: lp.clone(),
                            to: to.clone(),
                        },
                        Kind::Mv,
                        3,
                        vec![lp, to],
                    );
                }
                continue;
            }
            self.push(
                Op::MoveRemote {
                    rid: m.0.clone(),
                    from: m.1.clone(),
                    to: m.2.clone(),
                    base_place_rev: m.3,
                },
                Kind::Mv,
                3,
                vec![m.1.clone(), m.2.clone()],
            );
        }
        let (cyc_l, rest_l) = split_cycles(ml.iter().map(|m| (m.1.clone(), m.2.clone())).collect());
        for cyc in cyc_l {
            let idx: Vec<&(Rid, String, String)> = cyc.iter().map(|i| &ml[*i]).collect();
            let tmp = join(
                parent_of(&idx[0].1),
                &format!("{SWAP_PREFIX}{}", idx[0].0.0),
            );
            let mut steps = vec![(idx[0].0.clone(), idx[0].1.clone(), tmp.clone())];
            for m in idx.iter().skip(1).rev() {
                steps.push((m.0.clone(), m.1.clone(), m.2.clone()));
            }
            steps.push((idx[0].0.clone(), tmp, idx[0].2.clone()));
            let paths = idx
                .iter()
                .flat_map(|m| [m.1.clone(), m.2.clone()])
                .collect();
            self.push(Op::ChainLocal { steps }, Kind::Mv, 3, paths);
        }
        for i in rest_l {
            let m = &ml[i];
            if self.held_by_unreadable(&m.2) {
                // the target is, or is inside, an entry that cannot be read: it is never moved aside nor written through
                self.out.blocked.push((
                    m.1.clone(),
                    format!(
                        "{WHY_UNREADABLE}its place on the server ({}) cannot be read here",
                        m.2
                    ),
                ));
                continue;
            }
            // a local entry that is not that item sits on the target: it yields (it is the loser here)
            if let Some(o) = self.local_by_key(&m.2)
                && self.bound.get(&o.path) != Some(&m.0)
            {
                let to = self.free_conflict(&o.path, o.is_dir, None);
                self.push(
                    Op::RenameLocal {
                        from: o.path.clone(),
                        to: to.clone(),
                    },
                    Kind::Mv,
                    3,
                    vec![o.path.clone(), to],
                );
                continue;
            }
            self.push(
                Op::MoveLocal {
                    rid: m.0.clone(),
                    from: m.1.clone(),
                    to: m.2.clone(),
                },
                Kind::Mv,
                3,
                vec![m.1.clone(), m.2.clone()],
            );
        }
    }

    // ---- resync: the server and the folder are listed afresh, ids are not trusted --------------

    fn resync(&mut self) {
        let Some(root) = self.root.clone() else {
            return;
        };
        let rs = self.st.resync.clone().unwrap_or_else(unreachable_resync);
        let st = self.st;
        // base entries already adopted in this resync keep their binding
        self.match_local();
        self.screen_local();
        // Renames the folder holds that the resync can follow by content: a local file with no record at its own path whose
        // bytes this client synced under another name, and exactly one server item that had those bytes at that name, that
        // nothing local stands at, and that no other renamed file could be. That item IS the file (a move, not an upload).
        let mut rename_map: BTreeMap<Rid, String> = BTreeMap::new();
        {
            let renamed: Vec<&LocalEntry> = self
                .local
                .values()
                .copied()
                .filter(|e| {
                    !e.is_dir
                        && e.hash.is_some()
                        && !self.skip.contains(&e.path)
                        && !self.bound.contains_key(&e.path)
                        && !rs.hints.contains_key(&crate::names::nfc(&e.path))
                        && rs.hints.values().any(|h| !h.is_dir && h.hash == e.hash)
                })
                .collect();
            for e in &renamed {
                let cands: Vec<&RItem> = st
                    .remote
                    .values()
                    .filter(|r| {
                        !r.is_dir
                            && r.hash == e.hash
                            && rs.rids.contains(&r.id)
                            && !st.base.contains_key(&r.id)
                    })
                    .filter(|r| {
                        // the server may have moved it too: it is the bytes that identify it, not where it stands
                        self.rpath_of(&r.id).is_some_and(|p| {
                            !self
                                .local_by_key(p)
                                .is_some_and(|l| !l.is_dir && l.hash == r.hash)
                        })
                    })
                    .collect();
                let rivals = renamed.iter().filter(|o| o.hash == e.hash).count();
                if let [r] = cands.as_slice()
                    && rivals == 1
                {
                    rename_map.insert(r.id.clone(), e.path.clone());
                }
            }
        }
        let mut stack: Vec<&RItem> = self
            .rkids
            .get(&root)
            .map(|v| v.to_vec())
            .unwrap_or_default();
        stack.reverse();
        let mut remote_paths: BTreeSet<String> = BTreeSet::new();
        let mut late_paths: BTreeSet<String> = BTreeSet::new();
        while let Some(r) = stack.pop() {
            if let Some(k) = self.rkids.get(&r.id) {
                let mut kk: Vec<&RItem> = k.to_vec();
                kk.reverse();
                stack.extend(kk);
            }
            let Some(rp) = self.rpath_of(&r.id).cloned() else {
                continue;
            };
            remote_paths.insert(key_path(&rp));
            if !rs.rids.contains(&r.id) {
                // arrived after the listing: the normal planner's. What stands at or under its name locally waits for it
                // (deciding that now would be deciding without knowing the item).
                late_paths.insert(key_path(&rp));
                continue;
            }
            if st.base.contains_key(&r.id) {
                self.claimed.insert(r.id.clone());
                continue; // already adopted by an earlier round of this resync
            }
            if !local_name_ok(&r.name, self.cfg.strict_names) || is_hidden(&r.name) {
                self.out.blocked.push((rp, "invalid_name".into()));
                continue;
            }
            if self.cfg.ignore.matches(&rp) {
                self.out.blocked.push((rp, "ignored".into()));
                continue;
            }
            if let Some(lp) = rename_map.get(&r.id) {
                // the folder holds this item under another name: bind them, the normal planner moves it
                self.claimed.insert(r.id.clone());
                self.bound.insert(lp.clone(), r.id.clone());
                self.lpath_of.insert(r.id.clone(), lp.clone());
                self.push(
                    Op::Adopt {
                        rid: r.id.clone(),
                        lpath: lp.clone(),
                    },
                    Kind::Create,
                    0,
                    vec![],
                );
                continue;
            }
            if self.held_by_unreadable(&rp) {
                // at or under an entry the folder cannot read: whether the person deleted it cannot be told
                self.claimed.insert(r.id.clone());
                continue;
            }
            let l = self.local_by_key(&rp);
            match l {
                None => {
                    let parent_local_ok = parent_of(&rp).is_empty() || self.local.get(parent_of(&rp)).is_some_and(|e| e.is_dir) || self.items.iter().any(|i| matches!(&i.op, Op::MkdirLocal { lpath, .. } if lpath == parent_of(&rp)));
                    if !parent_local_ok {
                        continue;
                    }
                    if r.is_dir {
                        self.push(
                            Op::MkdirLocal {
                                rid: r.id.clone(),
                                lpath: rp.clone(),
                            },
                            Kind::Create,
                            1,
                            vec![rp],
                        );
                    } else if r.hash.is_some()
                        && rs
                            .hints
                            .get(&crate::names::nfc(&rp))
                            .is_some_and(|h| !h.is_dir && h.hash == r.hash)
                    {
                        // known at this path before, absent from the folder, unchanged on the server since: the person deleted it
                        self.push(
                            Op::DeleteRemote {
                                rid: r.id.clone(),
                                rpath: rp.clone(),
                                base_content_rev: Some(r.content_rev),
                                base_dir_rev: None,
                                is_dir: false,
                            },
                            Kind::Del,
                            5,
                            vec![rp],
                        );
                    } else {
                        self.push(
                            Op::Download {
                                rid: r.id.clone(),
                                lpath: rp.clone(),
                                replace: None,
                            },
                            Kind::Create,
                            4,
                            vec![rp],
                        );
                    }
                    self.claimed.insert(r.id.clone());
                }
                Some(l) => {
                    if self.skip.contains(&l.path) {
                        self.yield_quarantined(l, r.parent.as_ref());
                        continue;
                    }
                    self.claimed.insert(r.id.clone());
                    if l.path != rp || l.is_dir != r.is_dir {
                        // same key, other spelling or other kind: the local one yields (and stays quarantined if
                        // the evidence says it is something the server may have deleted)
                        let to = self.free_conflict(&l.path, l.is_dir, r.parent.as_ref());
                        let known = rs.hints.get(&crate::names::nfc(&l.path)).is_some_and(|h| {
                            h.is_dir == l.is_dir && (l.is_dir || h.hash == l.hash)
                        });
                        if !l.is_dir && (known || (!rs.had_history && !rs.trust_local)) {
                            let why = if rs.had_history {
                                WHY_AMBIGUOUS
                            } else {
                                WHY_NO_HISTORY
                            };
                            self.out.quarantine.push((
                                to.clone(),
                                Quarantined {
                                    hash: l.hash,
                                    why: why.into(),
                                },
                            ));
                        }
                        self.push(
                            Op::RenameLocal {
                                from: l.path.clone(),
                                to: to.clone(),
                            },
                            Kind::Mv,
                            3,
                            vec![l.path.clone(), to],
                        );
                        continue;
                    }
                    if r.is_dir {
                        self.push(
                            Op::Adopt {
                                rid: r.id.clone(),
                                lpath: l.path.clone(),
                            },
                            Kind::Create,
                            0,
                            vec![],
                        );
                        self.bound.insert(l.path.clone(), r.id.clone());
                        continue;
                    }
                    if l.hash == r.hash && l.hash.is_some() {
                        self.push(
                            Op::Adopt {
                                rid: r.id.clone(),
                                lpath: l.path.clone(),
                            },
                            Kind::Create,
                            0,
                            vec![],
                        );
                        continue;
                    }
                    // the bytes of something this client synced under ANOTHER name: a renamed file standing on this name,
                    // not an edit of this item. It never goes up (a later deletion of the original could not reach a twin):
                    // it steps aside and is held back, and the server's file lands.
                    if let Some(h) = l.hash
                        && !rs
                            .hints
                            .get(&crate::names::nfc(&l.path))
                            .is_some_and(|x| x.hash == Some(h))
                        && rs.hints.iter().any(|(p, x)| {
                            !x.is_dir && x.hash == Some(h) && *p != crate::names::nfc(&l.path)
                        })
                        && !self.is_released(&l.path, l.hash)
                    {
                        let copy = self.free_conflict(&l.path, false, r.parent.as_ref());
                        self.out.quarantine.push((
                            copy.clone(),
                            Quarantined {
                                hash: l.hash,
                                why: WHY_AMBIGUOUS.into(),
                            },
                        ));
                        self.push(
                            Op::RenameLocal {
                                from: l.path.clone(),
                                to: copy.clone(),
                            },
                            Kind::Mv,
                            3,
                            vec![l.path.clone(), copy],
                        );
                        continue;
                    }
                    let hint = rs
                        .hints
                        .get(&crate::names::nfc(&l.path))
                        .and_then(|h| h.hash);
                    if hint.is_some() && hint == l.hash {
                        // the folder still has what we last synced: the server changed it
                        self.push(
                            Op::Download {
                                rid: r.id.clone(),
                                lpath: l.path.clone(),
                                replace: l.hash,
                            },
                            Kind::Content,
                            4,
                            vec![l.path.clone()],
                        );
                    } else if hint.is_some() && hint == r.hash {
                        if let Some(h) = l.hash {
                            self.push(
                                Op::Upload {
                                    lpath: l.path.clone(),
                                    rpath: rp.clone(),
                                    hash: h,
                                    size: l.size,
                                    base: UpBase::Update {
                                        rid: r.id.clone(),
                                        etag: r.etag.clone(),
                                    },
                                },
                                Kind::Content,
                                4,
                                vec![l.path.clone()],
                            );
                        }
                    } else if let Some(h) = l.hash {
                        let copy = self.free_conflict(&l.path, false, r.parent.as_ref());
                        if rs.had_history {
                            self.push(
                                Op::ConflictDownload {
                                    rid: r.id.clone(),
                                    lpath: l.path.clone(),
                                    copy: copy.clone(),
                                    local: h,
                                },
                                Kind::Mv,
                                3,
                                vec![l.path.clone(), copy],
                            );
                        } else {
                            // no history at all (the database was lost): the local bytes may be something the server deleted on
                            // purpose. They move aside and stay quarantined (never uploaded, never deleted); the server's file lands.
                            self.out.quarantine.push((
                                copy.clone(),
                                Quarantined {
                                    hash: l.hash,
                                    why: WHY_NO_HISTORY.into(),
                                },
                            ));
                            self.push(
                                Op::RenameLocal {
                                    from: l.path.clone(),
                                    to: copy.clone(),
                                },
                                Kind::Mv,
                                3,
                                vec![l.path.clone(), copy],
                            );
                        }
                    }
                }
            }
        }
        // local entries with no counterpart on the server
        let mut locals: Vec<&LocalEntry> = self
            .local
            .values()
            .copied()
            .filter(|e| !self.skip.contains(&e.path))
            .collect();
        locals.sort_by(|a, b| {
            depth(&a.path)
                .cmp(&depth(&b.path))
                .then(a.path.cmp(&b.path))
        });
        let mut would_upload: BTreeSet<String> = BTreeSet::new();
        let mut decisions: Vec<(&LocalEntry, bool)> = Vec::new();
        for e in locals {
            // on the server, or already known to this client's base (the ordinary rules decide those)
            let mut anc = e.path.as_str();
            let mut under_late = false;
            while !anc.is_empty() {
                if late_paths.contains(&key_path(anc)) {
                    under_late = true;
                    break;
                }
                anc = parent_of(anc);
            }
            if under_late
                || remote_paths.contains(&key_path(&e.path))
                || self.bound.contains_key(&e.path)
                || self.bound.keys().any(|b| is_under(&e.path, b))
            {
                continue;
            }
            let hint = rs.hints.get(&crate::names::nfc(&e.path));
            // the same bytes this client had synced, now under another name (a rename it could not follow, or a
            // path the server moved): the instance is known, and the server no longer has it. Never upload it as new.
            let known_bytes = !e.is_dir
                && e.hash.is_some()
                && rs.hints.values().any(|h| !h.is_dir && h.hash == e.hash);
            let upload = match hint {
                _ if self.is_released(&e.path, e.hash) => true,
                _ if e.hash.is_some_and(|h| {
                    self.cfg.tombstoned.contains(&h) || self.cfg.unknown_outcome.contains(&h)
                }) =>
                {
                    false
                }
                _ if known_bytes
                    && !self
                        .st
                        .remote
                        .values()
                        .any(|r| r.hash == e.hash && rs.rids.contains(&r.id)) =>
                {
                    false
                }
                // the bytes of something this client synced under another name, and the server still has a copy that this
                // file cannot be told from: keep both, upload nothing (a later deletion of that item must not see a twin)
                None if known_bytes => false,
                Some(h) if h.is_dir == e.is_dir && (e.is_dir || h.hash == e.hash) => false, // known and untouched: ambiguous
                Some(_) => true, // known, but edited since: the edit is never dropped
                None => rs.trust_local || rs.had_history,
            };
            if upload {
                would_upload.insert(e.path.clone());
            }
            decisions.push((e, upload));
        }
        for (e, upload) in decisions {
            let has_live_child = e.is_dir
                && would_upload
                    .iter()
                    .any(|p| is_under(p, &e.path) && *p != e.path);
            if upload || has_live_child {
                self.new_item_resync(e, &root);
            } else {
                let why = if rs.had_history {
                    WHY_AMBIGUOUS
                } else {
                    WHY_NO_HISTORY
                };
                if !self.st.quarantine.contains_key(&e.path)
                    || self
                        .st
                        .quarantine
                        .get(&e.path)
                        .is_some_and(|q| q.hash != e.hash)
                {
                    self.out.quarantine.push((
                        e.path.clone(),
                        Quarantined {
                            hash: e.hash,
                            why: why.into(),
                        },
                    ));
                }
            }
        }
    }

    fn new_item_resync(&mut self, e: &LocalEntry, root: &Rid) {
        let Some(rp) = self.target_rpath_resync(&e.path) else {
            return;
        };
        let _ = root;
        // the parent must be a folder on the server or one this plan creates; otherwise the ordinary planner takes over
        let pp = parent_of(&rp).to_owned();
        if !pp.is_empty()
            && !self.remote_at(&pp).is_some_and(|i| i.is_dir)
            && !self.new_dirs_contains(&pp)
        {
            return;
        }
        if e.is_dir {
            self.push(
                Op::Mkdir {
                    lpath: e.path.clone(),
                    rpath: rp.clone(),
                },
                Kind::Create,
                1,
                vec![rp],
            );
        } else if let Some(h) = e.hash {
            self.push(
                Op::Upload {
                    lpath: e.path.clone(),
                    rpath: rp.clone(),
                    hash: h,
                    size: e.size,
                    base: UpBase::Create,
                },
                Kind::Create,
                4,
                vec![rp],
            );
        }
    }

    /// In a resync the remote path of a local entry is simply its own path (ids are not trusted yet).
    fn target_rpath_resync(&self, lpath: &str) -> Option<String> {
        self.target_rpath(lpath)
    }

    // ---- assembly -------------------------------------------------------------------------------

    fn finish(mut self) -> Plan {
        let mut items = std::mem::take(&mut self.items);
        items.sort_by_key(|i| (i.phase, i.order));
        if !self.cfg.parked.is_empty() {
            let mut keep = Vec::with_capacity(items.len());
            for i in items {
                let key = format!("{:?}", i.op);
                self.out.op_keys.insert(key.clone());
                if self.cfg.parked.contains(&key) {
                    for path in i.op.paths() {
                        self.out.blocked.push((
                            path,
                            format!(
                                "not_synced_here: {}",
                                key.chars().take(120).collect::<String>()
                            ),
                        ));
                    }
                } else {
                    keep.push(i);
                }
            }
            items = keep;
        }
        if self.cfg.direction != Direction::TwoWay {
            let d = self.cfg.direction;
            items.retain(|i| d.allows(&i.op));
        }
        // mass delete guard: the round's deletions are held, applied or undone as one set
        self.mass_guard(&mut items);
        // keep what commutes; the rest waits one round
        // moves are selected first (they decide where everything beneath them lives), then deletions, then the rest
        let prio = |k: Kind| match k {
            Kind::Mv => 0,
            Kind::Del => 1,
            _ => 2,
        };
        let mut sel: Vec<Item> = items;
        sel.sort_by_key(|i| (prio(i.kind), i.phase, i.order));
        let mut kept: Vec<Item> = Vec::new();
        let mut deferred = self.deferred;
        for it in sel {
            let clash = kept.iter().any(|k| {
                let hard = |a: Kind, b: Kind| {
                    a == Kind::Mv
                        || b == Kind::Mv
                        || (a == Kind::Del && matches!(b, Kind::Create | Kind::Content))
                        || (b == Kind::Del && matches!(a, Kind::Create | Kind::Content))
                };
                if !(hard(it.kind, k.kind)
                    && it
                        .paths
                        .iter()
                        .any(|p| k.paths.iter().any(|q| related(p, q))))
                {
                    return false;
                }
                // a folder that is created so a move can land in it is not in the move's way
                let is_mkdir = matches!(it.op, Op::Mkdir { .. } | Op::MkdirLocal { .. });
                !(is_mkdir
                    && it.paths.iter().all(|p| {
                        k.dests.iter().any(|d| d.len() > p.len() && is_under(d, p))
                            && !k.froms.iter().any(|f| related(p, f))
                    }))
            });
            if clash {
                deferred += 1;
            } else {
                kept.push(it);
            }
        }
        kept.sort_by_key(|i| (i.phase, i.order));
        let left = &self.st.left;
        self.out.del_weights = kept
            .iter()
            .map(|i| match &i.op {
                Op::DeleteLocal { rid: Some(r), .. } if left.contains(r) => 0,
                Op::DeleteRemote { is_dir: false, .. } | Op::DeleteLocal { is_dir: false, .. } => 1,
                Op::DeleteRemote {
                    is_dir: true, rid, ..
                } => self.files_below(rid),
                _ => 0,
            })
            .collect();
        self.out.ops = kept.into_iter().map(|i| i.op).collect();
        self.out.deferred = deferred;
        self.out
    }
}

fn unreachable_resync() -> crate::state::Resync {
    crate::state::Resync {
        hints: BTreeMap::new(),
        rids: BTreeSet::new(),
        trust_local: false,
        had_history: false,
    }
}

fn key_path(p: &str) -> String {
    p.split('/').map(key).collect::<Vec<_>>().join("/")
}

/// Moves as (from, to) paths of one side. Returns the cycles (indexes in rotation order, each
/// element's `to` is the next one's `from`) and the indexes that are not in a cycle.
fn split_cycles(m: Vec<(String, String)>) -> (Vec<Vec<usize>>, Vec<usize>) {
    let by_from: BTreeMap<String, usize> = m
        .iter()
        .enumerate()
        .map(|(i, x)| (key_path(&x.0), i))
        .collect();
    let mut in_cycle = vec![false; m.len()];
    let mut cycles = Vec::new();
    for start in 0..m.len() {
        if in_cycle[start] {
            continue;
        }
        let mut path = vec![start];
        let mut cur = start;
        while let Some(&nx) = by_from.get(&key_path(&m[cur].1)) {
            if nx == start && path.len() > 1 {
                for i in &path {
                    in_cycle[*i] = true;
                }
                cycles.push(path.clone());
                break;
            }
            if path.contains(&nx) || nx == cur {
                break;
            }
            path.push(nx);
            cur = nx;
        }
    }
    let rest = (0..m.len()).filter(|i| !in_cycle[*i]).collect();
    (cycles, rest)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::Delta;

    fn rid(s: &str) -> Rid {
        Rid(s.into())
    }
    fn dir(id: &str, parent: &str, name: &str) -> RItem {
        RItem {
            id: rid(id),
            parent: Some(rid(parent)),
            name: name.into(),
            is_dir: true,
            hash: None,
            size: 0,
            content_rev: 1,
            place_rev: 1,
            dir_rev: 1,
            etag: "d1".into(),
        }
    }
    fn file(id: &str, parent: &str, name: &str, data: &[u8]) -> RItem {
        let h = Hash::of(data);
        RItem {
            id: rid(id),
            parent: Some(rid(parent)),
            name: name.into(),
            is_dir: false,
            hash: Some(h),
            size: data.len() as u64,
            content_rev: 1,
            place_rev: 1,
            dir_rev: 0,
            etag: format!("1-{}", &h.hex()[..16]),
        }
    }
    fn base_of(it: &RItem, fid: Option<u64>) -> BaseEntry {
        BaseEntry {
            rid: it.id.clone(),
            parent: it.parent.clone().unwrap(),
            name: it.name.clone(),
            is_dir: it.is_dir,
            hash: it.hash,
            content_rev: it.content_rev,
            place_rev: it.place_rev,
            etag: it.etag.clone(),
            fid,
            born: None,
        }
    }
    fn lf(path: &str, data: &[u8], fid: u64) -> LocalEntry {
        LocalEntry {
            path: path.into(),
            is_dir: false,
            hash: Some(Hash::of(data)),
            size: data.len() as u64,
            mtime_ns: 0,
            fid: Some(fid),
            born: None,
            stable: true,
            unreadable: None,
        }
    }
    fn st(remote: &[RItem], base: &[BaseEntry]) -> State {
        let mut s = State {
            root: Some(rid("root")),
            cursor: Some(1),
            ..State::default()
        };
        for r in remote {
            s.apply(&Delta::RemotePut(r.clone()));
        }
        for b in base {
            s.apply(&Delta::BasePut(b.clone()));
        }
        s
    }

    fn ld(path: &str, fid: u64) -> LocalEntry {
        LocalEntry {
            path: path.into(),
            is_dir: true,
            hash: None,
            size: 0,
            mtime_ns: 0,
            fid: Some(fid),
            born: None,
            stable: true,
            unreadable: None,
        }
    }

    fn deletes(p: &Plan) -> Vec<&Op> {
        p.ops
            .iter()
            .filter(|o| matches!(o, Op::DeleteRemote { .. }))
            .collect()
    }

    /// A folder that is gone here while one of its files still stands here elsewhere (moved out of it first) is not deleted
    /// on the server with that file inside: the file's move goes first, the folder waits.
    #[test]
    fn a_folder_is_not_deleted_while_a_file_of_it_stands_here_elsewhere() {
        let d = dir("2", "root", "Old");
        let f = file("3", "2", "a.txt", b"alpha");
        let s = st(
            &[d.clone(), f.clone()],
            &[base_of(&d, Some(20)), base_of(&f, Some(30))],
        );
        // the person moved a.txt into a new folder and then removed Old
        let local = [ld("New", 40), lf("New/a.txt", b"alpha", 30)];
        let p = plan(&local, &s, &PlanCfg::default());
        assert!(deletes(&p).is_empty(), "{:?}", p.ops);
        assert!(p.deferred > 0);
        // once the file has moved on the server, the folder goes (nothing of it is kept here any more)
        let f2 = RItem {
            parent: Some(rid("4")),
            place_rev: 2,
            ..f.clone()
        };
        let n = dir("4", "root", "New");
        let s = st(
            &[d.clone(), n.clone(), f2.clone()],
            &[
                base_of(&d, Some(20)),
                base_of(&n, Some(40)),
                base_of(&f2, Some(30)),
            ],
        );
        let p = plan(&local, &s, &PlanCfg::default());
        assert!(
            matches!(deletes(&p).as_slice(), [Op::DeleteRemote { rid, is_dir: true, .. }] if *rid == d.id),
            "{:?}",
            p.ops
        );
    }

    /// The same, when the file that is kept stands under an ignored name: its move is never planned, so the folder is kept
    /// on the server and reported (it used to be deleted with the file in it).
    #[test]
    fn a_folder_holding_a_file_kept_here_under_an_ignored_name_is_kept_and_reported() {
        let d = dir("2", "root", "Old");
        let f = file("3", "2", "a.pdf", b"alpha");
        let s = st(
            &[d.clone(), f.clone()],
            &[base_of(&d, Some(20)), base_of(&f, Some(30))],
        );
        let cfg = PlanCfg {
            ignore: crate::ignore::IgnoreRules::new(&["*.tmp"]),
            ..PlanCfg::default()
        };
        let p = plan(&[lf("a.tmp", b"alpha", 30)], &s, &cfg);
        assert!(deletes(&p).is_empty(), "{:?}", p.ops);
        assert!(
            p.blocked
                .iter()
                .any(|(path, why)| path == "Old" && why.starts_with("not_synced_here")),
            "{:?}",
            p.blocked
        );
    }

    /// A base entry whose local identity was never learned (no inode recorded) follows its bytes, as on a client without
    /// file ids: a renamed file is a move, not a deletion of the old name.
    #[test]
    fn a_base_file_without_an_id_follows_its_bytes_to_a_renamed_file() {
        let f = file("3", "root", "n20.txt", b"alpha");
        let s = st(std::slice::from_ref(&f), &[base_of(&f, None)]);
        let p = plan(&[lf("m30.txt", b"alpha", 77)], &s, &PlanCfg::default());
        assert!(deletes(&p).is_empty(), "{:?}", p.ops);
        assert!(
            p.ops
                .iter()
                .any(|o| matches!(o, Op::MoveRemote { to, .. } if to == "m30.txt")),
            "{:?}",
            p.ops
        );
        // an inode another base entry claims is that entry's, not a candidate
        let g = file("4", "root", "other.txt", b"beta");
        let s = st(
            &[f.clone(), g.clone()],
            &[base_of(&f, None), base_of(&g, Some(77))],
        );
        let p = plan(&[lf("m30.txt", b"alpha", 77)], &s, &PlanCfg::default());
        assert!(
            !p.ops
                .iter()
                .any(|o| matches!(o, Op::MoveRemote { rid, .. } if *rid == f.id)),
            "{:?}",
            p.ops
        );
    }

    #[test]
    fn stale_base_entries_are_forgotten() {
        let f = file("6", "root", "a", b"x");
        let g = file("11", "root", "a", b"x");
        let s = st(&[], &[base_of(&f, Some(8)), base_of(&g, Some(8))]);
        let p = plan(&[], &s, &PlanCfg::default());
        assert_eq!(
            p.ops
                .iter()
                .filter(|o| matches!(o, Op::Forget { .. }))
                .count(),
            2,
            "{:?}",
            p.ops
        );
    }

    #[test]
    fn deleted_on_server_and_unchanged_here_is_deleted_here() {
        let f = file("6", "root", "a", b"x");
        let s = st(&[], &[base_of(&f, Some(8))]);
        let p = plan(&[lf("a", b"x", 8)], &s, &PlanCfg::default());
        assert!(
            matches!(p.ops.as_slice(), [Op::DeleteLocal { .. }]),
            "{:?}",
            p.ops
        );
    }

    #[test]
    fn edit_on_one_side_and_rename_on_the_other_is_not_a_conflict() {
        let f = file("6", "root", "a", b"x");
        let mut moved = f.clone();
        moved.name = "b".into();
        moved.place_rev = 2;
        let s = st(&[moved], &[base_of(&f, Some(8))]);
        let p = plan(&[lf("a", b"edited", 8)], &s, &PlanCfg::default());
        // the rename lands locally first; the edit follows next round (it touches the same path)
        assert!(
            p.ops
                .iter()
                .all(|o| !matches!(o, Op::ConflictDownload { .. } | Op::RenameLocal { .. })),
            "{:?}",
            p.ops
        );
        assert!(
            p.ops.iter().any(|o| matches!(o, Op::MoveLocal { .. })),
            "{:?}",
            p.ops
        );
    }

    #[test]
    fn both_edit_differently_makes_a_conflict_copy() {
        let f = file("6", "root", "a", b"x");
        let mut r = file("6", "root", "a", b"theirs");
        r.content_rev = 2;
        let s = st(&[r], &[base_of(&f, Some(8))]);
        let p = plan(&[lf("a", b"mine", 8)], &s, &PlanCfg::default());
        assert!(
            matches!(p.ops.as_slice(), [Op::ConflictDownload { .. }]),
            "{:?}",
            p.ops
        );
    }

    #[test]
    fn a_swap_of_two_names_is_a_chain_not_two_failing_moves() {
        let a = file("1", "root", "a", b"1");
        let b = file("2", "root", "b", b"2");
        let s = st(
            &[a.clone(), b.clone()],
            &[base_of(&a, Some(1)), base_of(&b, Some(2))],
        );
        let p = plan(
            &[lf("b", b"1", 1), lf("a", b"2", 2)],
            &s,
            &PlanCfg::default(),
        );
        assert!(
            matches!(p.ops.as_slice(), [Op::ChainRemote { .. }]),
            "{:?}",
            p.ops
        );
    }

    #[test]
    fn a_mass_delete_stops() {
        let mut remote = vec![];
        let mut base = vec![];
        for i in 0..80 {
            let f = file(&format!("{i}"), "root", &format!("f{i}"), b"x");
            base.push(base_of(&f, Some(i + 100)));
            remote.push(f);
        }
        let s = st(&remote, &base);
        let cfg = PlanCfg {
            mass_min: 50,
            ..PlanCfg::default()
        };
        let p = plan(&[], &s, &cfg);
        assert!(p.guard.is_some() && p.ops.is_empty(), "{:?}", p.ops.len());
        let p = plan(
            &[],
            &s,
            &PlanCfg {
                confirm_mass: true,
                ..cfg
            },
        );
        assert_eq!(p.ops.len(), 80);
    }

    #[test]
    fn a_folder_is_not_deleted_while_it_holds_something_unknown() {
        let d = dir("d", "root", "d");
        let known = file("1", "root-d", "k", b"k");
        let _ = known;
        let k = RItem {
            parent: Some(rid("d")),
            ..file("1", "d", "k", b"k")
        };
        let n = RItem {
            parent: Some(rid("d")),
            ..file("2", "d", "new", b"n")
        };
        let s = st(
            &[d.clone(), k.clone(), n],
            &[base_of(&d, Some(1)), base_of(&k, Some(2))],
        );
        let p = plan(&[], &s, &PlanCfg::default());
        assert!(
            !p.ops
                .iter()
                .any(|o| matches!(o, Op::DeleteRemote { is_dir: true, .. })),
            "{:?}",
            p.ops
        );
    }

    fn ignoring() -> PlanCfg {
        PlanCfg {
            ignore: crate::ignore::IgnoreRules::defaults(),
            ..PlanCfg::default()
        }
    }

    #[test]
    fn an_ignored_local_file_is_never_uploaded_deleted_or_quarantined_and_does_not_keep_the_folder_busy()
     {
        let s = st(&[], &[]);
        let mut part = lf("movie.mkv.crdownload", b"half", 5);
        part.stable = false; // still growing: would be "deferred" if it were not ignored
        let p = plan(
            &[part, lf("Safari.download/Info.plist", b"x", 6)],
            &s,
            &ignoring(),
        );
        assert!(p.ops.is_empty(), "{:?}", p.ops);
        assert!(p.quarantine.is_empty() && p.blocked.is_empty(), "{p:?}");
        assert!(
            p.is_quiet(),
            "a stalled partial download must not keep the folder waiting"
        );
        // without the rules the same entry is an upload waiting for the file to settle
        let p = plan(
            &[lf("movie.mkv.crdownload", b"half", 5)],
            &s,
            &PlanCfg::default(),
        );
        assert!(!p.ops.is_empty());
    }

    #[test]
    fn a_synced_file_renamed_to_an_ignored_name_is_not_deleted_on_the_server_by_that_alone_but_forgotten_when_gone()
     {
        // a bound file whose local copy now has an ignored name is left alone: nothing is uploaded or removed for it
        let f = file("6", "root", "a.pdf", b"x");
        let s = st(&[], &[base_of(&f, Some(8))]);
        let p = plan(&[lf("a.tmp", b"x", 8)], &s, &ignoring());
        assert!(
            !p.ops
                .iter()
                .any(|o| matches!(o, Op::Upload { .. } | Op::DeleteLocal { .. })),
            "{:?}",
            p.ops
        );
        // and when the server has deleted it meanwhile (the local path is `a.pdf`, ignored by a rule added later)
        let s = st(&[], &[base_of(&f, Some(8))]);
        let cfg = PlanCfg {
            ignore: crate::ignore::IgnoreRules::new(&["*.pdf"]),
            ..PlanCfg::default()
        };
        let p = plan(&[lf("a.pdf", b"x", 8)], &s, &cfg);
        assert!(
            p.ops.iter().all(|o| matches!(o, Op::Forget { .. })),
            "an ignored file is never deleted: {:?}",
            p.ops
        );
    }

    #[test]
    fn an_ignored_name_on_the_server_is_not_downloaded_and_is_reported_by_name() {
        let r = file("9", "root", "Thumbs.db", b"t");
        let g = file("10", "root", "report.pdf", b"r");
        let s = st(&[r, g], &[]);
        let p = plan(&[], &s, &ignoring());
        let downloads: Vec<_> = p
            .ops
            .iter()
            .filter(|o| matches!(o, Op::Download { .. }))
            .collect();
        assert_eq!(downloads.len(), 1, "{:?}", p.ops);
        assert!(
            p.blocked
                .iter()
                .any(|(path, why)| path == "Thumbs.db" && why == "ignored"),
            "{:?}",
            p.blocked
        );
    }

    fn left_world(n: usize) -> (Vec<RItem>, Vec<BaseEntry>) {
        let mut remote = vec![];
        let mut base = vec![];
        for i in 0..n {
            let f = file(&format!("{i}"), "root", &format!("f{i}"), b"x");
            base.push(base_of(&f, Some(i as u64 + 100)));
            remote.push(f);
        }
        (remote, base)
    }

    #[test]
    fn deletions_add_up_over_a_day_even_when_each_round_is_small() {
        let (remote, base) = left_world(30);
        let s = st(&remote, &base);
        // five of the thirty files were deleted here
        let local: Vec<LocalEntry> = (5..30)
            .map(|i| lf(&format!("f{i}"), b"x", i + 100))
            .collect();
        let dels = |p: &Plan| {
            p.ops
                .iter()
                .filter(|o| matches!(o, Op::DeleteRemote { .. }))
                .count()
        };
        // alone: below the burst floor, goes through, and each operation says how many files it deletes
        let p = plan(&local, &s, &PlanCfg::default());
        assert!(p.guard.is_none() && dels(&p) == 5, "{:?}", p.guard);
        assert_eq!(p.del_weights.iter().sum::<usize>(), 5);
        assert_eq!(p.del_weights.len(), p.ops.len());
        // with what was deleted earlier in the day: 7 + 5 of 30 files is 40%, over the window floor: it asks
        let cfg = PlanCfg {
            recent_deletes: 7,
            ..PlanCfg::default()
        };
        let p = plan(&local, &s, &cfg);
        assert!(
            p.guard
                .as_deref()
                .is_some_and(|g| g.contains("last 24 hours")),
            "{:?}",
            p.guard
        );
        assert_eq!(dels(&p), 0);
        // a few earlier deletions stay under the floor, and a confirmed batch is the person's
        let few = PlanCfg {
            recent_deletes: 2,
            ..PlanCfg::default()
        };
        assert!(plan(&local, &s, &few).guard.is_none());
        let confirmed = PlanCfg {
            confirm_mass: true,
            ..cfg.clone()
        };
        let p = plan(&local, &s, &confirmed);
        assert!(p.guard.is_none() && dels(&p) == 5);
        // no deletion this round: nothing to hold back, however much happened before
        let all: Vec<LocalEntry> = (0..30)
            .map(|i| lf(&format!("f{i}"), b"x", i + 100))
            .collect();
        assert!(plan(&all, &s, &cfg).guard.is_none());
    }

    #[test]
    fn items_that_left_the_folder_do_not_count_as_a_mass_delete_but_still_go_to_the_trash() {
        let (_, base) = left_world(80);
        let mut s = st(&[], &base);
        for b in &base {
            s.apply(&Delta::Left(b.rid.clone()));
        }
        let local: Vec<LocalEntry> = (0..80)
            .map(|i| lf(&format!("f{i}"), b"x", i + 100))
            .collect();
        let p = plan(&local, &s, &PlanCfg::default());
        assert!(p.guard.is_none(), "{:?}", p.guard);
        assert_eq!(
            p.ops
                .iter()
                .filter(|o| matches!(o, Op::DeleteLocal { .. }))
                .count(),
            80
        );
        // the same without the marker is a deletion burst
        let s = st(&[], &base);
        let p = plan(&local, &s, &PlanCfg::default());
        assert!(p.guard.is_some());
    }

    #[test]
    fn the_left_marker_goes_with_the_base_entry_or_when_the_item_is_seen_again() {
        let (remote, base) = left_world(2);
        let mut s = st(&[], &base);
        s.apply(&Delta::Left(base[0].rid.clone()));
        s.apply(&Delta::Left(base[1].rid.clone()));
        s.apply(&Delta::BaseDel(base[0].rid.clone()));
        s.apply(&Delta::RemotePut(remote[1].clone()));
        assert!(s.left.is_empty());
    }

    // ---- entries the folder cannot read --------------------------------------------------------

    use crate::types::Unreadable;

    fn unreadable(path: &str, is_dir: bool, fid: Option<u64>, why: Unreadable) -> LocalEntry {
        LocalEntry::unreadable(path.into(), is_dir, fid, why)
    }
    fn ldir(path: &str, fid: u64) -> LocalEntry {
        LocalEntry {
            path: path.into(),
            is_dir: true,
            hash: None,
            size: 0,
            mtime_ns: 0,
            fid: Some(fid),
            born: None,
            stable: true,
            unreadable: None,
        }
    }
    const DIRECTIONS: [Direction; 3] = [
        Direction::TwoWay,
        Direction::UploadOnly,
        Direction::DownloadOnly,
    ];
    fn with(d: Direction) -> PlanCfg {
        PlanCfg {
            direction: d,
            ..PlanCfg::default()
        }
    }
    /// Nothing at all is planned at or below `path` (no delete, no upload, no download, no move, no forget of its items).
    fn untouched(p: &Plan, path: &str, rids: &[&str]) {
        for o in &p.ops {
            assert!(
                !o.paths().iter().any(|q| related(q, path)),
                "{o:?} touches {path}: {:?}",
                p.ops
            );
            if let Op::Forget { rid } | Op::Adopt { rid, .. } = o {
                assert!(!rids.contains(&rid.0.as_str()), "{o:?}: {:?}", p.ops);
            }
        }
        assert!(p.quarantine.is_empty(), "{:?}", p.quarantine);
    }
    /// A synced folder `docs` (rid d) holding `a` (rid 1) and `b` (rid 2).
    fn docs() -> (Vec<RItem>, Vec<BaseEntry>) {
        let d = dir("d", "root", "docs");
        let a = file("1", "d", "a", b"a");
        let b = file("2", "d", "b", b"b");
        let base = vec![
            base_of(&d, Some(10)),
            base_of(&a, Some(11)),
            base_of(&b, Some(12)),
        ];
        (vec![d, a, b], base)
    }

    #[test]
    fn a_file_that_cannot_be_read_is_neither_deleted_nor_uploaded_and_is_reported() {
        let (remote, base) = docs();
        let s = st(&remote, &base);
        for why in [Unreadable::Permission, Unreadable::Io, Unreadable::Dataless] {
            for d in DIRECTIONS {
                let local = [
                    ldir("docs", 10),
                    unreadable("docs/a", false, Some(11), why),
                    lf("docs/b", b"b", 12),
                ];
                let p = plan(&local, &s, &with(d));
                untouched(&p, "docs/a", &["1"]);
                assert!(p.is_quiet(), "{d:?} {why:?}: {:?}", p.ops);
                assert_eq!(p.blocked, vec![("docs/a".to_owned(), why.why())], "{d:?}");
                // the old scan left the entry out: that was a deletion (the regression this guards)
                if d != Direction::DownloadOnly {
                    let p = plan(
                        &local[..1]
                            .iter()
                            .chain(&local[2..])
                            .cloned()
                            .collect::<Vec<_>>(),
                        &s,
                        &with(d),
                    );
                    assert!(
                        p.ops.iter().any(|o| matches!(o, Op::DeleteRemote { .. })),
                        "{:?}",
                        p.ops
                    );
                }
            }
        }
    }

    #[test]
    fn a_folder_that_cannot_be_read_keeps_everything_below_it_whatever_the_server_did() {
        let (mut remote, base) = docs();
        // meanwhile on the server: `a` edited, `b` deleted, a new `c`
        remote[1].content_rev = 2;
        remote[1].hash = Some(Hash::of(b"a2"));
        remote.remove(2);
        remote.push(file("3", "d", "c", b"c"));
        let s = st(&remote, &base);
        for why in [Unreadable::Permission, Unreadable::Io] {
            for d in DIRECTIONS {
                let local = [unreadable("docs", true, Some(10), why)];
                let p = plan(&local, &s, &with(d));
                untouched(&p, "docs", &["d", "1", "2"]);
                assert!(p.is_quiet(), "{:?}", p.ops);
                assert_eq!(p.blocked, vec![("docs".to_owned(), why.why())]);
            }
        }
        // readable again: the ordinary rules, as if nothing had happened (the base kept `b`, so its deletion arrives)
        let local = [
            ldir("docs", 10),
            lf("docs/a", b"a", 11),
            lf("docs/b", b"b", 12),
        ];
        let p = plan(&local, &s, &PlanCfg::default());
        assert!(p.quarantine.is_empty() && p.blocked.is_empty(), "{p:?}");
        assert!(
            p.ops
                .iter()
                .any(|o| matches!(o, Op::Download { lpath, .. } if lpath == "docs/a")),
            "{:?}",
            p.ops
        );
        assert!(
            p.ops
                .iter()
                .any(|o| matches!(o, Op::DeleteLocal { lpath, .. } if lpath == "docs/b")),
            "{:?}",
            p.ops
        );
    }

    #[test]
    fn a_symlink_in_place_of_a_synced_folder_deletes_nothing_on_the_server() {
        let (mut remote, base) = docs();
        remote.push(file("3", "d", "new", b"n"));
        let s = st(&remote, &base);
        for d in DIRECTIONS {
            // a link has its own inode: nothing binds it by id
            let local = [unreadable("docs", false, Some(99), Unreadable::Symlink)];
            let p = plan(&local, &s, &with(d));
            untouched(&p, "docs", &["d", "1", "2"]);
            assert_eq!(
                p.blocked,
                vec![("docs".to_owned(), "unreadable: symlink".to_owned())]
            );
            // the old scan left the link out: the whole folder was deleted on the server
            if d != Direction::DownloadOnly {
                let p = plan(&[], &s, &with(d));
                assert!(
                    p.ops.iter().any(|o| matches!(o, Op::DeleteRemote { .. })),
                    "{:?}",
                    p.ops
                );
            }
        }
    }

    #[test]
    fn nothing_lands_on_or_in_a_link_the_server_has_no_item_for() {
        // the server made `inbox/` and `note`; here both names are links
        let inbox = dir("i", "root", "inbox");
        let x = file("5", "i", "x", b"x");
        let note = file("6", "root", "note", b"n");
        let s = st(&[inbox, x, note], &[]);
        let local = [
            unreadable("inbox", false, Some(40), Unreadable::Symlink),
            unreadable("note", false, Some(41), Unreadable::Special),
        ];
        let p = plan(&local, &s, &PlanCfg::default());
        untouched(&p, "inbox", &[]);
        untouched(&p, "note", &[]);
        assert_eq!(p.blocked.len(), 2, "{:?}", p.blocked);
    }

    #[test]
    fn a_server_move_into_a_folder_that_cannot_be_read_waits() {
        let (mut remote, mut base) = docs();
        let top = file("7", "root", "top", b"t");
        base.push(base_of(&top, Some(13)));
        let mut moved = top.clone();
        moved.parent = Some(rid("d"));
        moved.place_rev = 2;
        remote.push(moved);
        let s = st(&remote, &base);
        let local = [
            unreadable("docs", true, Some(10), Unreadable::Permission),
            lf("top", b"t", 13),
        ];
        let p = plan(&local, &s, &PlanCfg::default());
        untouched(&p, "docs", &["d", "1", "2"]);
        assert!(
            !p.ops
                .iter()
                .any(|o| matches!(o, Op::MoveLocal { .. } | Op::RenameLocal { .. })),
            "{:?}",
            p.ops
        );
        assert!(
            p.blocked
                .iter()
                .any(|(path, why)| path == "top" && why.starts_with(WHY_UNREADABLE))
        );
    }

    #[test]
    fn a_held_back_file_that_cannot_be_read_stays_held_back() {
        let s = {
            let mut s = st(&[], &[]);
            s.quarantine.insert(
                "old.pdf".into(),
                Quarantined {
                    hash: Some(Hash::of(b"o")),
                    why: WHY_DELETED.into(),
                },
            );
            s
        };
        let p = plan(
            &[unreadable(
                "old.pdf",
                false,
                Some(3),
                Unreadable::Permission,
            )],
            &s,
            &PlanCfg::default(),
        );
        assert!(p.unquarantine.is_empty(), "{p:?}");
        assert!(p.ops.is_empty(), "{:?}", p.ops);
    }

    #[test]
    fn a_resync_never_deletes_what_it_cannot_read() {
        let (remote, _) = docs();
        let mut s = st(&remote, &[]);
        let hints = [
            ("docs", true, None),
            ("docs/a", false, Some(Hash::of(b"a"))),
            ("docs/b", false, Some(Hash::of(b"b"))),
        ]
        .into_iter()
        .map(|(p, d, h)| (p.to_owned(), crate::state::Hint { is_dir: d, hash: h }))
        .collect();
        s.resync = Some(crate::state::Resync {
            hints,
            rids: remote.iter().map(|r| r.id.clone()).collect(),
            trust_local: false,
            had_history: true,
        });
        for local in [
            vec![unreadable("docs", true, Some(10), Unreadable::Io)],
            vec![
                ldir("docs", 10),
                unreadable("docs/a", false, Some(11), Unreadable::Permission),
                lf("docs/b", b"b", 12),
            ],
        ] {
            let p = plan(&local, &s, &PlanCfg::default());
            assert!(
                !p.ops
                    .iter()
                    .any(|o| matches!(o, Op::DeleteRemote { .. } | Op::Download { .. })),
                "{:?}",
                p.ops
            );
        }
        // the same resync with the file missing: the person deleted it (known, unchanged), which is what the hint says; a
        // resync's deletion from absence waits for a person (the mass-delete guard, reason `resync`)
        let missing = [ldir("docs", 10), lf("docs/b", b"b", 12)];
        let p = plan(&missing, &s, &PlanCfg::default());
        let m = p.mass.as_ref().expect("held for a person");
        assert_eq!(m.why, MASS_WHY_RESYNC);
        assert!(m.paths.iter().any(|x| x.path == "docs/a"), "{m:?}");
        assert!(
            !p.ops.iter().any(|o| matches!(o, Op::DeleteRemote { .. })),
            "{:?}",
            p.ops
        );
        // and it is the deletion the planner proposes once that hold is off
        let p = plan(
            &missing,
            &s,
            &PlanCfg {
                hold_resync_deletes: false,
                ..PlanCfg::default()
            },
        );
        assert!(
            p.ops
                .iter()
                .any(|o| matches!(o, Op::DeleteRemote { rpath, .. } if rpath == "docs/a")),
            "{:?}",
            p.ops
        );
    }

    #[test]
    fn without_file_ids_a_file_renamed_to_a_name_that_cannot_be_read_is_not_deleted() {
        let a = file("1", "root", "a", b"a");
        let s = st(std::slice::from_ref(&a), &[base_of(&a, None)]);
        let p = plan(
            &[unreadable("renamed", false, None, Unreadable::Permission)],
            &s,
            &PlanCfg::default(),
        );
        assert!(
            !p.ops.iter().any(|o| matches!(o, Op::DeleteRemote { .. })),
            "{:?}",
            p.ops
        );
    }

    // ---- a second proof for an inode number (creation time, bytes, content) --------------------

    fn base_born(b: BaseEntry, born: i64) -> BaseEntry {
        BaseEntry {
            born: Some(born),
            ..b
        }
    }
    fn local_born(e: LocalEntry, born: i64) -> LocalEntry {
        LocalEntry {
            born: Some(born),
            ..e
        }
    }
    fn is_move(p: &Plan) -> bool {
        p.ops.iter().any(|o| matches!(o, Op::MoveRemote { .. }))
    }
    fn is_update(p: &Plan) -> bool {
        p.ops.iter().any(|o| {
            matches!(
                o,
                Op::Upload {
                    base: UpBase::Update { .. },
                    ..
                }
            )
        })
    }
    fn creates(p: &Plan, to: &str) -> bool {
        p.ops
            .iter()
            .any(|o| matches!(o, Op::Upload { lpath, base: UpBase::Create, .. } if lpath == to))
    }

    #[test]
    fn a_new_file_with_a_reused_inode_and_another_creation_time_is_not_the_old_item() {
        let f = file("2", "root", "old.pdf", b"the old report");
        let s = st(
            std::slice::from_ref(&f),
            &[base_born(base_of(&f, Some(5)), 100)],
        );
        let local = [local_born(lf("new.zip", b"a different thing", 5), 200)];
        for d in [Direction::UploadKeep, Direction::TwoWay] {
            let p = plan(&local, &s, &with(d));
            assert!(!is_move(&p) && !is_update(&p), "{d:?}: {:?}", p.ops);
            assert!(creates(&p, "new.zip"), "{d:?}: {:?}", p.ops);
            let gone = deletes(&p).len();
            assert_eq!(
                gone,
                usize::from(d == Direction::TwoWay),
                "{d:?}: {:?}",
                p.ops
            );
        }
    }

    #[test]
    fn a_rename_keeps_the_creation_time_and_is_followed_even_when_edited() {
        let f = file("2", "root", "a.txt", b"alpha");
        let s = st(
            std::slice::from_ref(&f),
            &[base_born(base_of(&f, Some(5)), 100)],
        );
        // the same bytes under another name
        let p = plan(
            &[local_born(lf("b.txt", b"alpha", 5), 100)],
            &s,
            &PlanCfg::default(),
        );
        assert!(is_move(&p) && deletes(&p).is_empty(), "{:?}", p.ops);
        // renamed and edited in place: still that file (same inode, same creation time). The move goes first and the new
        // bytes follow in the next round, as for any rename with an edit.
        let p = plan(
            &[local_born(lf("b.txt", b"alpha and more", 5), 100)],
            &s,
            &PlanCfg::default(),
        );
        assert!(
            is_move(&p) && !creates(&p, "b.txt") && deletes(&p).is_empty(),
            "{:?}",
            p.ops
        );
    }

    #[test]
    fn without_a_creation_time_an_inode_needs_the_same_bytes() {
        let f = file("2", "root", "old.pdf", b"the old report");
        let s = st(std::slice::from_ref(&f), &[base_of(&f, Some(5))]);
        // another file under the freed number: not the item, upload-keep keeps the old one
        let p = plan(
            &[lf("new.zip", b"something else", 5)],
            &s,
            &with(Direction::UploadKeep),
        );
        assert!(
            !is_move(&p) && !is_update(&p) && deletes(&p).is_empty(),
            "{:?}",
            p.ops
        );
        assert!(creates(&p, "new.zip"), "{:?}", p.ops);
        // the same bytes under another name: a rename
        let p = plan(
            &[lf("new.pdf", b"the old report", 5)],
            &s,
            &with(Direction::UploadKeep),
        );
        assert!(is_move(&p) && !creates(&p, "new.pdf"), "{:?}", p.ops);
    }

    #[test]
    fn a_creation_time_known_on_one_side_only_never_tells_two_files_apart() {
        let f = file("2", "root", "a.txt", b"alpha");
        // the base knew it, the platform no longer gives it: the bytes decide, and the same bytes are the same file
        let s = st(
            std::slice::from_ref(&f),
            &[base_born(base_of(&f, Some(5)), 100)],
        );
        let p = plan(&[lf("b.txt", b"alpha", 5)], &s, &PlanCfg::default());
        assert!(is_move(&p), "{:?}", p.ops);
        // and the base is not emptied of the time it knew
        let s = st(std::slice::from_ref(&f), &[base_of(&f, Some(5))]);
        let p = plan(
            &[local_born(lf("a.txt", b"alpha", 5), 100)],
            &s,
            &PlanCfg::default(),
        );
        assert!(
            p.ops.iter().all(|o| matches!(o, Op::Adopt { .. })) && !p.ops.is_empty(),
            "an old base learns the creation time, nothing is sent: {:?}",
            p.ops
        );
    }

    #[test]
    fn a_file_not_settled_yet_is_held_not_taken_for_missing() {
        let f = file("2", "root", "a.txt", b"alpha");
        let s = st(std::slice::from_ref(&f), &[base_of(&f, Some(5))]);
        // renamed while still being written: its bytes cannot tell yet
        let mut e = lf("b.txt", b"alph", 5);
        e.stable = false;
        for d in [Direction::TwoWay, Direction::UploadKeep] {
            let p = plan(std::slice::from_ref(&e), &s, &with(d));
            assert!(
                p.ops.iter().all(|o| !matches!(
                    o,
                    Op::DeleteRemote { .. } | Op::MoveRemote { .. } | Op::Upload { .. }
                )),
                "{d:?}: {:?}",
                p.ops
            );
            assert!(p.deferred > 0);
        }
        // settled, with the same bytes: a rename
        let p = plan(&[lf("b.txt", b"alpha", 5)], &s, &PlanCfg::default());
        assert!(is_move(&p), "{:?}", p.ops);
    }

    #[test]
    fn a_new_folder_with_a_reused_inode_does_not_take_over_the_files_of_the_old_one() {
        let d = dir("2", "root", "Foo");
        let f = file("3", "2", "x.jpg", b"old picture");
        let s = st(
            &[d.clone(), f.clone()],
            &[base_of(&d, Some(9)), base_of(&f, Some(10))],
        );
        // Foo was removed; Bar took its number and has a file of the same name with other bytes (a new inode)
        let local = [ld("Bar", 9), lf("Bar/x.jpg", b"new picture", 11)];
        let p = plan(&local, &s, &with(Direction::UploadKeep));
        assert!(!is_move(&p) && !is_update(&p), "{:?}", p.ops);
        assert!(deletes(&p).is_empty(), "{:?}", p.ops);
        assert!(creates(&p, "Bar/x.jpg"), "{:?}", p.ops);
        // with creation times the folders tell themselves apart too
        let s = st(
            &[d.clone(), f.clone()],
            &[base_born(base_of(&d, Some(9)), 1), base_of(&f, Some(10))],
        );
        let p = plan(
            &[
                local_born(ld("Bar", 9), 2),
                lf("Bar/x.jpg", b"new picture", 11),
            ],
            &s,
            &with(Direction::UploadKeep),
        );
        assert!(!is_move(&p) && !is_update(&p), "{:?}", p.ops);
    }

    #[test]
    fn a_renamed_folder_is_followed_by_what_it_holds_or_by_being_empty() {
        let d = dir("2", "root", "Foo");
        let f = file("3", "2", "x.jpg", b"picture");
        let s = st(
            &[d.clone(), f.clone()],
            &[base_of(&d, Some(9)), base_of(&f, Some(10))],
        );
        let local = [ld("Bar", 9), lf("Bar/x.jpg", b"picture", 10)];
        let p = plan(&local, &s, &PlanCfg::default());
        assert!(
            p.ops
                .iter()
                .any(|o| matches!(o, Op::MoveRemote { to, .. } if to == "Bar")),
            "a renamed folder is a rename: {:?}",
            p.ops
        );
        assert!(
            deletes(&p).is_empty() && !creates(&p, "Bar/x.jpg"),
            "{:?}",
            p.ops
        );
        // a folder the server holds nothing in: nothing to compare, nothing to lose
        let s = st(std::slice::from_ref(&d), &[base_of(&d, Some(9))]);
        let p = plan(&[ld("Bar", 9)], &s, &PlanCfg::default());
        assert!(
            p.ops
                .iter()
                .any(|o| matches!(o, Op::MoveRemote { to, .. } if to == "Bar")),
            "{:?}",
            p.ops
        );
    }

    #[test]
    fn a_file_replaced_by_a_safe_save_is_still_an_edit_and_learns_its_new_identity() {
        let f = file("2", "root", "a.txt", b"alpha");
        let s = st(
            std::slice::from_ref(&f),
            &[base_born(base_of(&f, Some(5)), 100)],
        );
        // same path, new inode, new creation time
        let p = plan(
            &[local_born(lf("a.txt", b"alpha edited", 6), 200)],
            &s,
            &PlanCfg::default(),
        );
        assert!(
            is_update(&p) && !is_move(&p) && deletes(&p).is_empty(),
            "{:?}",
            p.ops
        );
    }

    #[test]
    fn an_old_base_without_creation_times_is_adopted_in_place() {
        let f = file("2", "root", "a.txt", b"alpha");
        let d = dir("3", "root", "Docs");
        let s = st(
            &[f.clone(), d.clone()],
            &[base_of(&f, Some(5)), base_of(&d, Some(6))],
        );
        let local = [
            local_born(lf("a.txt", b"alpha", 5), 100),
            local_born(ld("Docs", 6), 101),
        ];
        let p = plan(&local, &s, &PlanCfg::default());
        assert_eq!(p.ops.len(), 2, "{:?}", p.ops);
        assert!(
            p.ops.iter().all(|o| matches!(o, Op::Adopt { .. })),
            "{:?}",
            p.ops
        );
    }
}
