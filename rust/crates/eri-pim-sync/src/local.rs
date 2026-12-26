// SPDX-License-Identifier: MPL-2.0
//! The native calendar as the engine sees it: a change journal to read, and a way to apply what came from the remote.
//!
//! The implementation lives next to the eri-pim API (the runner talks to it with the signed actor), never in this crate.

use chrono::{DateTime, Utc};

pub type LocalSeq = u64;

/// Who caused a local change. It decides what may leave: only [`Origin::Person`] may produce a write that carries attendees.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Origin {
    /// a person edited in an ERI client or a device
    Person,
    /// an agent proposed it and a person approved it (still data movement, never an invitation)
    Agent,
    /// an import or a migration
    Import,
    /// `rebuild`, a restore, a replay
    Rebuild,
    /// the sync engine applied a remote change (never pushed back: this is the loop breaker)
    Sync,
    /// a conflict copy made by the engine
    Conflict,
}

impl Origin {
    pub fn is_person(self) -> bool {
        matches!(self, Origin::Person)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LocalChangeKind {
    /// created or modified
    Upsert,
    /// deleted: a tombstone, kept until the engine has handled it
    Delete,
}

/// One entry of the local journal.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LocalChange {
    pub seq: LocalSeq,
    pub uid: String,
    pub kind: LocalChangeKind,
    pub origin: Origin,
    pub at: DateTime<Utc>,
    /// the object's bytes after the change (`None` for a delete)
    pub ics: Option<Vec<u8>>,
}

/// A failure, as a stable code.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LocalError(pub String);

impl std::fmt::Display for LocalError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for LocalError {}

pub trait LocalCalendar {
    /// Journal entries with `seq > after`, in order, for the linked calendar. A tombstone stays visible until the engine moves its
    /// `local_seq` past it. Entries of origin [`Origin::Sync`] are included (the engine skips them) so the sequence has no gaps.
    fn journal_since(&self, after: LocalSeq) -> Result<Vec<LocalChange>, LocalError>;

    /// The current bytes of an object, `None` if it does not exist (or is deleted).
    fn get(&self, uid: &str) -> Result<Option<Vec<u8>>, LocalError>;

    /// Create or replace an object as a remote-origin change ([`Origin::Sync`]): it is journaled, but never as the person's, so
    /// it is never pushed back. Returns the journal sequence number of the change.
    fn apply_upsert(&self, uid: &str, ics: &[u8]) -> Result<LocalSeq, LocalError>;

    /// Delete an object as a remote-origin change.
    fn apply_delete(&self, uid: &str) -> Result<LocalSeq, LocalError>;

    /// Create a conflict copy: a new object with its own UID, marked as a copy and as never-to-be-synced, so it stays in ERI only.
    fn put_conflict_copy(&self, new_uid: &str, ics: &[u8]) -> Result<LocalSeq, LocalError>;
}
