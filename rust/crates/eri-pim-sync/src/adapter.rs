// SPDX-License-Identifier: MPL-2.0
//! The adapter interface: what the engine needs from one kind of remote calendar.
//!
//! One implementation per kind: the CalDAV adapter (next slice), the Google Calendar API adapter, the Microsoft Graph adapter.
//! Implementations live on the socket side (a binary or a crate that is allowed a transport); this crate only defines the contract.
//!
//! Rules every adapter keeps:
//!
//! * **The unit is one iCalendar object**: a UID with its master and all its `RECURRENCE-ID` overrides, `VTIMEZONE`s included. An
//!   adapter whose remote stores instances as separate resources (Google, Graph) groups them on the way in and splits them on the
//!   way out. [`RemoteObject::id`] names the group; for a split remote it can encode the master's id.
//! * **Raw bytes are the truth.** On a write the adapter sends the bytes the engine hands it, converting only what the remote's
//!   format requires. It never "normalises" an object it was not asked to change.
//! * **Writes need a grant** and a precondition, and carry an explicit [`Notify`]: an adapter does not choose the notification
//!   behaviour of the remote (for Google, `sendUpdates` is `none` for [`Notify::Suppress`]; for CalDAV there is nothing to send).
//! * **Errors are codes.** Never a URL, a header, a token or a body.

use crate::grant::WriteGrant;
use crate::types::{RemoteCursor, RemoteDelta, RemoteId, RemoteVersion, Window};
use std::collections::BTreeMap;

/// What a remote can do. The engine adapts its behaviour to it (see "Invitations" in the design).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Capabilities {
    /// `changes` can use a cursor (a sync token, a delta link); if false the adapter diffs ETags itself and a cursor is only a hint
    pub incremental: bool,
    /// the remote enforces `If-Match` / `If-None-Match` (or the equivalent) on writes
    pub conditional_writes: bool,
    /// the remote can be told not to notify the guests of a write ([`Notify::Suppress`] is honoured)
    pub can_suppress_notifications: bool,
    /// the remote returns the new version in the answer to a write (otherwise the adapter reads it back)
    pub version_in_write_answer: bool,
}

/// Whether the remote may notify guests of this write. Derived by the engine from the journal entry's origin and the link's
/// policy; an adapter only obeys it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Notify {
    Suppress,
    RemoteSchedules,
}

/// A write is conditional, always.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Precondition {
    /// create only if nothing is there (`If-None-Match: *`)
    IfNoneMatch,
    /// replace or delete only if the remote still has this version (`If-Match`)
    IfMatch(RemoteVersion),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum AdapterError {
    /// the precondition failed: someone changed the object (412, or the remote's conflict answer). The engine re-reads and resolves.
    PreconditionFailed,
    /// the cursor is no longer valid (410, `fullSyncRequired`, an expired token): the engine runs a full read
    SyncTokenInvalid,
    /// the object does not exist (a delete of a missing object is a success to the engine)
    NotFound,
    /// too many requests; wait at least this long (seconds) when the remote said so
    RateLimited { retry_after_secs: Option<u32> },
    /// credentials refused or expired and not renewable here: the link stops and asks the person to reconnect
    Auth,
    /// a failure worth retrying with backoff (network, 5xx)
    Transient(String),
    /// a failure that retrying will not fix (a refused object, a quota)
    Permanent(String),
    /// the adapter cannot do what was asked (e.g. a write on a read-only remote calendar)
    Unsupported(String),
}

impl AdapterError {
    pub fn code(&self) -> &str {
        match self {
            AdapterError::PreconditionFailed => "precondition_failed",
            AdapterError::SyncTokenInvalid => "sync_token_invalid",
            AdapterError::NotFound => "not_found",
            AdapterError::RateLimited { .. } => "rate_limited",
            AdapterError::Auth => "auth",
            AdapterError::Transient(c)
            | AdapterError::Permanent(c)
            | AdapterError::Unsupported(c) => c,
        }
    }
}

impl std::fmt::Display for AdapterError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.code())
    }
}

impl std::error::Error for AdapterError {}

/// A read: what changed since the cursor, inside the window.
#[derive(Debug, Clone)]
pub struct ChangesRequest<'a> {
    /// `None` = read everything in the window
    pub since: Option<&'a RemoteCursor>,
    /// every object the engine has linked, with the version it last saw: an adapter without a cursor diffs against it
    pub known: &'a BTreeMap<RemoteId, RemoteVersion>,
    /// the window: objects wholly before `window.from` need not be returned (an adapter may use it as a server-side filter)
    pub window: Window,
}

/// Create or replace one object.
#[derive(Debug, Clone)]
pub struct PutRequest<'a> {
    /// for a create: the id the adapter should use (a CalDAV adapter derives `<uid>.ics`); for a replace: the existing id
    pub id: &'a RemoteId,
    pub uid: &'a str,
    pub ics: &'a [u8],
    pub precondition: Precondition,
    pub notify: Notify,
}

#[derive(Debug, Clone)]
pub struct DeleteRequest<'a> {
    pub id: &'a RemoteId,
    pub precondition: Precondition,
    pub notify: Notify,
}

/// The answer to a write.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WriteAck {
    pub id: RemoteId,
    /// the new version if the remote said it; `None` if it did not (the engine then reads it back in the next delta and matches
    /// by content hash)
    pub version: Option<RemoteVersion>,
}

pub trait RemoteCalendar {
    fn capabilities(&self) -> Capabilities;

    /// The remote id to use when the engine creates the object with this UID. Default: the UID itself; a CalDAV adapter returns
    /// `<collection path><uid>.ics`.
    fn new_id(&self, uid: &str) -> RemoteId {
        RemoteId(uid.to_string())
    }

    /// Read what changed. Never writes. **`removed` is the adapter's job**: every id of `req.known` that the remote no longer has
    /// (after a full read as well as after an incremental one) goes in `removed`; the engine never infers a deletion from absence.
    /// `changed` holds the objects that are new or whose version differs from the one in `known`.
    fn changes(&self, req: &ChangesRequest<'_>) -> Result<RemoteDelta, AdapterError>;

    /// Create or replace one object. Needs a grant for this link.
    fn put(&self, grant: &WriteGrant, req: &PutRequest<'_>) -> Result<WriteAck, AdapterError>;

    /// Delete one object. Needs a grant for this link.
    fn delete(&self, grant: &WriteGrant, req: &DeleteRequest<'_>) -> Result<(), AdapterError>;
}
