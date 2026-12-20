// SPDX-License-Identifier: MPL-2.0
//! The two seams of the engine: the server and the folder. Both are traits so that the same engine
//! runs against the in-memory model, the real store in-process, the real server over HTTP, and a
//! real directory.

use crate::types::{Hash, LocalEntry, RItem, Rid};
use std::io::{Read, Write};

/// A server answer that is not success. `Net` means "I do not know whether it was applied".
#[derive(Clone, PartialEq, Eq, Debug)]
pub enum TErr {
    /// 412: the revision we sent is not the current one (the current item, if it exists).
    Stale(Option<Box<RItem>>),
    /// 409 name_exists
    NameExists,
    /// 409 parent_missing
    ParentMissing,
    /// 409 cycle
    Cycle,
    /// 404
    NotFound,
    /// 410: cursor too old or from another epoch
    Resync,
    /// 507
    NoSpace,
    /// 428: a non-empty folder needs `base_dir_rev`
    DirRevRequired,
    /// 409 op_id_reused
    OpIdReused,
    /// 400 hash/size mismatch: the bytes we sent are not the bytes we declared
    HashMismatch,
    InvalidName,
    /// 401/403 or the space is gone for us (revoked share)
    Forbidden,
    /// Connection dropped, timeout, 5xx: retry later with the same operation id.
    Net(String),
    Other(String),
}

pub type TResult<T> = Result<T, TErr>;

#[derive(Clone, Debug)]
pub struct Head {
    pub epoch: i64,
    pub seq: i64,
    pub root: Rid,
}

#[derive(Clone, Debug, Default)]
pub struct Page {
    pub items: Vec<RItem>,
    /// Pass back as `after` for the next page.
    pub next: Option<String>,
}

#[derive(Clone, Debug, Default)]
pub struct Changes {
    pub epoch: i64,
    /// Items the journal says were touched; the CURRENT state of each is what counts.
    pub touched: Vec<Rid>,
    pub cursor: i64,
    pub more: bool,
}

#[derive(Clone, Debug)]
pub enum PutBase {
    /// `If-None-Match: *`
    Create,
    /// `If-Match: <etag>`
    Etag(String),
}

/// What the server says about an operation id (spec 0994, `GET /v1/files/{space}/ops/{op_id}`).
#[derive(Clone, PartialEq, Eq, Debug)]
pub enum OpAnswer {
    /// Applied: what it did. `item` may be deleted since: `stat` it before binding anything to it.
    Applied {
        item: Rid,
        hash: Option<Hash>,
        content_rev: i64,
        place_rev: i64,
        deleted: bool,
    },
    /// No record, the id is newer than the retention floor, same epoch: the request never took effect. Safe to send again.
    NotApplied,
    /// No record and it cannot be said: older than the stored results, or sent under another epoch. The outcome stays
    /// unknown (never "not applied"): the engine keeps the pending operation and takes the safe side.
    Unknown,
}

pub trait Transport {
    /// Was the operation `op` applied? `sent_epoch`: the epoch it was sent under; `sent_ts`: unix seconds when it was
    /// first sent (the server compares it with its retention floor). A server that cannot say answers `Unknown`.
    fn op_lookup(
        &mut self,
        _op: &str,
        _sent_epoch: i64,
        _sent_ts: Option<i64>,
    ) -> TResult<OpAnswer> {
        Ok(OpAnswer::Unknown)
    }
    /// Which of these content hashes the server holds as DELETED (its trash, its replaced versions): the
    /// evidence that a local file with those bytes must not be uploaded as new. Servers that cannot say answer none.
    fn deleted_evidence(&mut self, _hashes: &[Hash]) -> TResult<std::collections::BTreeSet<Hash>> {
        Ok(Default::default())
    }
    fn head(&mut self) -> TResult<Head>;
    fn list(&mut self, parent: &Rid, after: Option<&str>) -> TResult<Page>;
    /// `Err(Resync)` if `epoch` is not the current one or the cursor is older than the journal.
    fn changes(&mut self, epoch: i64, cursor: i64) -> TResult<Changes>;
    /// Current state of an item; `None` if it does not exist (deleted).
    fn stat(&mut self, id: &Rid) -> TResult<Option<RItem>>;
    fn mkdir(&mut self, op: &str, path: &str) -> TResult<RItem>;
    fn mv(&mut self, op: &str, from: &str, to: &str, base_place_rev: Option<i64>)
    -> TResult<RItem>;
    fn delete(
        &mut self,
        op: &str,
        path: &str,
        base_content_rev: Option<i64>,
        base_dir_rev: Option<i64>,
    ) -> TResult<RItem>;
    fn put(
        &mut self,
        op: &str,
        path: &str,
        base: &PutBase,
        hash: &Hash,
        size: u64,
        body: &mut dyn Read,
    ) -> TResult<RItem>;
    /// Stream the content of a file item into `out`; returns the hash of what was written.
    fn get(&mut self, id: &Rid, out: &mut dyn Write) -> TResult<()>;
}

#[derive(Clone, PartialEq, Eq, Debug)]
pub enum FsErr {
    /// The sentinel of the synced folder is missing (volume unmounted, folder moved or emptied).
    RootMissing,
    NotFound,
    /// The thing on disk is not what the operation expected: re-scan and re-plan.
    Changed,
    Exists,
    NoSpace,
    NotEmpty,
    Io(String),
}

pub type FResult<T> = Result<T, FsErr>;

/// A file being written next to its destination (`name.eri-part`).
pub trait Staged {
    fn writer(&mut self) -> &mut dyn Write;
    /// Verify the bytes, fsync, and atomically install them at the destination. `replace`: the hash
    /// the destination must still have (`None`: it must not exist). A replaced file goes to the sync
    /// trash first, so no local byte is lost to a download.
    fn finish(self: Box<Self>, expect: &Hash, replace: Option<&Hash>) -> FResult<LocalEntry>;
    fn abort(self: Box<Self>);
}

pub trait LocalFs {
    /// Everything in the folder except the sync's own area. `Err(RootMissing)` if the sentinel is gone.
    fn scan(&mut self) -> FResult<Vec<LocalEntry>>;
    fn stat(&mut self, path: &str) -> FResult<Option<LocalEntry>>;
    fn open(&mut self, path: &str) -> FResult<Box<dyn Read>>;
    fn begin_write(&mut self, path: &str, size_hint: u64) -> FResult<Box<dyn Staged + '_>>;
    /// Idempotent: an existing folder is fine.
    fn mkdir(&mut self, path: &str) -> FResult<()>;
    /// `to` must not exist, unless it is the same entry spelled differently (case-only rename).
    fn rename(&mut self, from: &str, to: &str) -> FResult<()>;
    /// Move to the sync trash. A file only if it still has `expect`; a folder only if empty.
    fn trash(&mut self, path: &str, expect: Option<&Hash>) -> FResult<()>;
}
