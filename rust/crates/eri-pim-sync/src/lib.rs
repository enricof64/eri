// SPDX-License-Identifier: MPL-2.0
//! ERI PIM two-way calendar sync (docs/dev/eri-pim-twoway-sync.md).
//!
//! This crate is the CONTRACT and, from the next slice, the engine. It is pure on purpose (Option A of the design): it opens no
//! socket, talks to no database and has no mail code. Three seams carry everything that touches the world:
//!
//! * [`adapter::RemoteCalendar`]: one implementation per remote kind (CalDAV, Google Calendar API, Microsoft Graph). The unit it
//!   speaks is one iCalendar object (a UID with all its `RECURRENCE-ID` overrides).
//! * [`local::LocalCalendar`]: the native calendar, as a change journal plus a way to apply remote changes without journaling
//!   them as the person's.
//! * [`grant::WriteGrant`]: the only value that lets a write reach an adapter. It can be issued only for a calendar explicitly
//!   enabled for write, with the global flag on, the kill switch off, past the first sync and outside a dry run.
//!
//! What the importers (`eri-pim-import`) keep: their `Method` still has exactly three read verbs, and nothing here changes it.

pub mod adapter;
pub mod caldav;
pub mod discover;
pub mod engine;
pub mod google;
pub mod grant;
pub mod graph;
pub mod local;
pub mod merge;
pub mod msxml;
pub mod transport;
pub mod types;

pub use adapter::{
    AdapterError, Capabilities, ChangesRequest, DeleteRequest, Notify, Precondition, PutRequest,
    RemoteCalendar, WriteAck,
};
pub use engine::{Env, Report, run_link};
pub use grant::{Denied, WriteGrant};
pub use local::{LocalCalendar, LocalChange, LocalChangeKind, LocalError, LocalSeq, Origin};
pub use types::{
    Direction, GlobalFlags, InvitedPolicy, LinkConfig, LinkState, NotifyPolicy, ObjectLink,
    RemoteCursor, RemoteDelta, RemoteId, RemoteObject, RemoteVersion, RunMode, Window,
};
