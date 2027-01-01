// SPDX-License-Identifier: MPL-2.0
//! The client's persistent state and the atomic deltas that change it.
//!
//! Everything the engine learns or decides is a [`Delta`]; a [`StateStore`] commits a batch of
//! deltas atomically (one SQLite transaction in the real client, one `apply` in the simulation).
//! The engine applies the SAME deltas to its in-memory copy, so a crash at any point leaves the
//! store at some committed prefix and a restart simply re-plans from it: the planner is a function
//! of (local scan, remote tree, base), never of a half-executed queue.

use crate::types::{BaseEntry, Hash, RItem, Rid};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Clone, PartialEq, Eq, Debug, Serialize, Deserialize)]
pub struct Quarantined {
    pub hash: Option<Hash>,
    pub why: String,
}

/// A mutation that may have been applied whose answer did not come (an upload that creates an item): its request, its
/// operation id and what it was made from. It outlives renames, resyncs and quiet rounds, and goes only with an answer.
#[derive(Clone, PartialEq, Eq, Debug, Serialize, Deserialize)]
pub struct PendingOp {
    pub op: String,
    pub lpath: String,
    pub hash: Hash,
    /// The local identity (inode) the bytes had when they were sent.
    pub fid: Option<u64>,
    pub epoch: i64,
    pub sent_ts: Option<i64>,
}

#[derive(Clone, PartialEq, Eq, Debug, Serialize, Deserialize)]
pub struct Hint {
    pub is_dir: bool,
    pub hash: Option<Hash>,
}

/// A resync in progress: what the old base said about each path (evidence for "was this file
/// known before?"), kept until the resync plan has nothing left to do.
#[derive(Clone, PartialEq, Eq, Debug, Serialize, Deserialize)]
pub struct Resync {
    pub hints: BTreeMap<String, Hint>,
    /// The items the listing that started this resync contained; later arrivals are the normal planner's.
    pub rids: std::collections::BTreeSet<Rid>,
    /// First association of a folder: the user said "this folder is the source of the local files".
    pub trust_local: bool,
    /// The client had a database before (so a local file without a hint is new, not lost history).
    pub had_history: bool,
}

#[derive(Clone, Default, PartialEq, Eq, Debug, Serialize, Deserialize)]
pub struct State {
    pub epoch: i64,
    /// The journal position (`seq`) up to which the remote tree is applied. `None`: never synced.
    pub cursor: Option<i64>,
    pub root: Option<Rid>,
    pub base: BTreeMap<Rid, BaseEntry>,
    pub remote: BTreeMap<Rid, RItem>,
    /// Local paths that are neither uploaded nor deleted until a person decides.
    pub quarantine: BTreeMap<String, Quarantined>,
    /// Operation fingerprint -> operation UUID, kept until the operation is settled.
    pub opids: BTreeMap<String, String>,
    /// Unknown outcomes (see [`PendingOp`]), by operation fingerprint.
    #[serde(default)]
    pub pending_ops: BTreeMap<String, PendingOp>,
    /// Operations given up on ("not synced on this device"): operation text -> why. See `PlanCfg::parked`.
    #[serde(default)]
    pub parked: BTreeMap<String, String>,
    pub resync: Option<Resync>,
    /// A local move that was decided and may or may not have happened (finished first thing after a restart).
    pub pending_moves: BTreeMap<Rid, (String, String)>,
    /// The server said we may no longer see this space: nothing is synced and nothing is deleted.
    pub revoked: bool,
    /// Items that LEFT the synced folder (they were moved out of it, they still exist elsewhere): not deletions. Their local
    /// copy still goes to the sync trash, but they do not count toward the mass-delete guard (a filing assistant that
    /// moves a batch out of a Downloads folder is not a mass deletion). Dropped when the item is forgotten or seen again.
    #[serde(default)]
    pub left: std::collections::BTreeSet<Rid>,
    /// Files deleted without a person's confirmation in the last day or so: (unix seconds, how many). The cumulative mass-delete guard
    /// (`PlanCfg::recent_deletes`) reads it, so a slow trickle of deletions is held to the same percentage as a burst.
    #[serde(default)]
    pub deleted_log: Vec<(i64, u32)>,
    /// Bytes this client itself took off the server (its own `DeleteRemote`, decided because the file was no longer seen
    /// here), with when (unix seconds, 0 when unknown). Such a deletion is an inference from absence, not an observation: when
    /// the same bytes stand in the folder again (the "deleted" file was in fact moved, the folder renamed, read at the wrong
    /// moment), the server's trash is not evidence against them and they are uploaded again, never held as `deleted_on_server`.
    #[serde(default)]
    pub self_deleted: BTreeMap<Hash, i64>,
}

/// How many entries [`State::self_deleted`] keeps (the oldest go first).
pub const SELF_DELETED_MAX: usize = 20_000;

#[derive(Clone, PartialEq, Eq, Debug, Serialize, Deserialize)]
pub enum Delta {
    SetCursor {
        epoch: i64,
        cursor: i64,
    },
    SetRoot(Rid),
    BasePut(BaseEntry),
    BaseDel(Rid),
    BaseClear,
    RemotePut(RItem),
    RemoteDel(Rid),
    RemoteClear,
    QPut(String, Quarantined),
    QDel(String),
    OpId(String, String),
    OpIdDel(String),
    PendOp(String, PendingOp),
    PendOpDel(String),
    Park(String, String),
    Unpark(String),
    SetResync(Option<Resync>),
    SetRevoked(bool),
    PendMove(Rid, String, String),
    PendDone(Rid),
    /// The item left the synced folder (see [`State::left`]).
    Left(Rid),
    /// This many files were deleted (unconfirmed) at this time.
    DelLog(i64, u32),
    /// Forget what was logged before this time.
    DelLogPrune(i64),
    /// This client deleted these bytes on the server itself, at this time (see [`State::self_deleted`]).
    SelfDel(Vec<Hash>, i64),
    /// These bytes are on the server again (or the record is too old): they leave [`State::self_deleted`].
    SelfDelForget(Vec<Hash>),
}

impl State {
    pub fn apply(&mut self, d: &Delta) {
        match d {
            Delta::SetCursor { epoch, cursor } => {
                self.epoch = *epoch;
                self.cursor = Some(*cursor);
            }
            Delta::SetRoot(r) => self.root = Some(r.clone()),
            Delta::BasePut(b) => {
                self.base.insert(b.rid.clone(), b.clone());
            }
            Delta::BaseDel(r) => {
                self.base.remove(r);
                self.left.remove(r);
            }
            Delta::BaseClear => {
                self.base.clear();
                self.left.clear();
            }
            Delta::RemotePut(i) => {
                self.left.remove(&i.id);
                self.remote.insert(i.id.clone(), i.clone());
            }
            Delta::Left(r) => {
                self.left.insert(r.clone());
            }
            Delta::RemoteDel(r) => {
                self.remote.remove(r);
            }
            Delta::RemoteClear => self.remote.clear(),
            Delta::QPut(p, q) => {
                self.quarantine.insert(p.clone(), q.clone());
            }
            Delta::QDel(p) => {
                self.quarantine.remove(p);
            }
            Delta::OpId(k, v) => {
                self.opids.insert(k.clone(), v.clone());
            }
            Delta::PendOp(k, v) => {
                self.pending_ops.insert(k.clone(), v.clone());
            }
            Delta::PendOpDel(k) => {
                self.pending_ops.remove(k);
            }
            Delta::Park(k, v) => {
                self.parked.insert(k.clone(), v.clone());
            }
            Delta::Unpark(k) => {
                self.parked.remove(k);
            }
            Delta::OpIdDel(k) => {
                self.opids.remove(k);
            }
            Delta::SetResync(r) => self.resync = r.clone(),
            Delta::SetRevoked(v) => self.revoked = *v,
            Delta::PendMove(r, a, b) => {
                self.pending_moves.insert(r.clone(), (a.clone(), b.clone()));
            }
            Delta::PendDone(r) => {
                self.pending_moves.remove(r);
            }
            Delta::DelLog(ts, n) => self.deleted_log.push((*ts, *n)),
            Delta::DelLogPrune(before) => self.deleted_log.retain(|(t, _)| t >= before),
            Delta::SelfDel(hs, ts) => {
                for h in hs {
                    self.self_deleted.insert(*h, *ts);
                }
            }
            Delta::SelfDelForget(hs) => {
                for h in hs {
                    self.self_deleted.remove(h);
                }
            }
        }
    }

    /// Remote path of an item (`a/b/c`), `None` if the chain does not reach the root.
    pub fn rpath(&self, id: &Rid) -> Option<String> {
        let root = self.root.as_ref()?;
        let mut parts = Vec::new();
        let mut cur = id.clone();
        for _ in 0..4096 {
            if &cur == root {
                parts.reverse();
                return Some(parts.join("/"));
            }
            let it = self.remote.get(&cur)?;
            parts.push(it.name.as_str());
            cur = it.parent.clone()?;
        }
        None
    }
}

/// Where the client keeps its state across restarts.
pub trait StateStore {
    fn load(&mut self) -> Result<State, String>;
    /// Atomically: either every delta is stored or none.
    fn commit(&mut self, deltas: &[Delta]) -> Result<(), String>;
}

/// The simplest store: memory. `crash()` in the simulation drops the engine and keeps this.
#[derive(Default, Clone)]
pub struct MemStore {
    pub state: State,
}

impl StateStore for MemStore {
    fn load(&mut self) -> Result<State, String> {
        Ok(self.state.clone())
    }
    fn commit(&mut self, deltas: &[Delta]) -> Result<(), String> {
        for d in deltas {
            self.state.apply(d);
        }
        Ok(())
    }
}
