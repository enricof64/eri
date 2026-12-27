// SPDX-License-Identifier: MPL-2.0
//! The vocabulary shared by the engine and every adapter. Identifiers are opaque to the engine: a CalDAV adapter puts a path in
//! [`RemoteId`] and an `ETag` in [`RemoteVersion`], the Google adapter an event id and its `etag`, and so on.

use chrono::{DateTime, Duration, Utc};
use std::collections::BTreeMap;

/// Which way a calendar link moves data. `Read` is the default of every link: it is the old read-only connector.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Direction {
    /// remote -> ERI only. Nothing is ever written to the remote.
    #[default]
    Read,
    /// ERI -> remote only (the remote's own changes are not applied locally).
    Write,
    /// both ways.
    Both,
}

impl Direction {
    pub fn as_str(self) -> &'static str {
        match self {
            Direction::Read => "read",
            Direction::Write => "write",
            Direction::Both => "both",
        }
    }
    pub fn parse(s: &str) -> Option<Direction> {
        match s {
            "read" => Some(Direction::Read),
            "write" => Some(Direction::Write),
            "both" => Some(Direction::Both),
            _ => None,
        }
    }
    pub fn reads(self) -> bool {
        matches!(self, Direction::Read | Direction::Both)
    }
    pub fn writes(self) -> bool {
        matches!(self, Direction::Write | Direction::Both)
    }
}

/// Whether a write may make the REMOTE server notify the guests of an event. ERI itself never sends an invitation for an event
/// on a remote calendar; this is only about what the remote does once it has the object.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum NotifyPolicy {
    /// ask the remote not to notify anyone, where the remote can be asked (default).
    #[default]
    Suppress,
    /// the remote schedules as it normally does. Only for writes that come from a person's own edit; opt-in per calendar.
    RemoteSchedules,
}

/// What to do with a write whose object has attendees, when the adapter cannot suppress notifications and the policy is not
/// `RemoteSchedules`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum InvitedPolicy {
    /// do not write it: report it as held, until the person confirms that very change (default).
    #[default]
    Hold,
    /// write it as it is (the person accepted that this remote may notify the guests).
    PassThrough,
}

/// One link between a native calendar and one calendar on a remote. Persisted by the runner, one row per link.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LinkConfig {
    /// opaque, stable; the only thing that goes in an audit record besides counts
    pub link_id: String,
    /// the native calendar (a slug of the person's home)
    pub calendar: String,
    /// where the remote calendar is (a collection path, a calendar id): opaque to the engine
    pub remote_ref: String,
    pub enabled: bool,
    pub direction: Direction,
    pub notify: NotifyPolicy,
    pub invited: InvitedPolicy,
    /// the window starts this many days before now (30) and has no end
    pub window_back_days: u32,
    /// at most this many remote writes in one run (a runaway guard)
    pub max_writes_per_run: u32,
    /// a deletion waits this long before it is carried over to the other side: a local delete is a tombstone that is held
    /// until it is this old, a remote deletion has to be seen missing for this long before the local object goes. 0 = at once
    /// (the engine's own default; the runner sets an hour unless told otherwise). A new edit or the object coming back
    /// cancels the wait.
    pub delete_grace_secs: u32,
    /// a hard lock: the calendar can never be written to, whatever `direction` says (a work calendar). The runner sets it from
    /// its own configuration, so a person cannot lift it from a screen.
    pub read_only_lock: bool,
}

impl LinkConfig {
    /// A new link: read-only, disabled, 30 days back, 200 writes per run at most.
    pub fn new(link_id: &str, calendar: &str, remote_ref: &str) -> LinkConfig {
        LinkConfig {
            link_id: link_id.into(),
            calendar: calendar.into(),
            remote_ref: remote_ref.into(),
            enabled: false,
            direction: Direction::Read,
            notify: NotifyPolicy::Suppress,
            invited: InvitedPolicy::Hold,
            window_back_days: 30,
            max_writes_per_run: 200,
            delete_grace_secs: 0,
            read_only_lock: false,
        }
    }
}

/// The installation-wide switches. Both default to "no writes".
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct GlobalFlags {
    /// `ERI_PIM_SYNC_WRITE`: off by default
    pub write_enabled: bool,
    /// `ERI_PIM_SYNC_KILL`: when set, no link writes and none reads, at once
    pub kill_switch: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RunMode {
    /// compute and report; touch nothing, locally or remotely
    DryRun,
    Apply,
}

/// The time window a link keeps in sync: from `now - window_back_days`, with no end.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Window {
    pub from: DateTime<Utc>,
}

impl Window {
    pub fn of(now: DateTime<Utc>, back_days: u32) -> Window {
        Window {
            from: now - Duration::days(i64::from(back_days)),
        }
    }
}

/// Where a remote says it is. Opaque and adapter-defined: a sync-token or a ctag (CalDAV), a `syncToken` (Google), a delta link
/// (Graph). The engine stores it and gives it back; it never reads it.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord)]
pub struct RemoteCursor(pub String);

/// The remote's name for one iCalendar object (a path, an event id).
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord)]
pub struct RemoteId(pub String);

/// The remote's version of one object (an `ETag`). Opaque; compared for equality only.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord)]
pub struct RemoteVersion(pub String);

/// One remote object as the engine sees it: ONE iCalendar object, the UID plus all its `RECURRENCE-ID` overrides. An adapter whose
/// remote stores instances separately (Google, Graph) groups them into one object here and splits them again on a write.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteObject {
    pub id: RemoteId,
    pub version: RemoteVersion,
    /// iCalendar bytes, no `METHOD`, `VTIMEZONE`s included
    pub ics: Vec<u8>,
}

/// What changed on the remote since a cursor.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteDelta {
    /// the cursor to store for the next run
    pub cursor: RemoteCursor,
    /// `true` when this answer came from a full read (no cursor was given, or the remote forgot it). Informational: the adapter
    /// always fills `removed` itself, from the `known` map of the request
    pub full: bool,
    /// objects that are new or whose version differs from the one in `known`
    pub changed: Vec<RemoteObject>,
    /// objects of `known` that no longer exist on the remote
    pub removed: Vec<RemoteId>,
}

/// What the engine remembers about one object it has linked: the last state both sides agreed on.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ObjectLink {
    pub uid: String,
    pub remote_id: RemoteId,
    /// the remote version at the last agreement
    pub base_version: RemoteVersion,
    /// hash of the bytes at the last agreement
    pub base_hash: String,
    /// per component (`""` = the master, else the `RECURRENCE-ID` value) hash at the last agreement: the three-way merge base
    pub base_components: BTreeMap<String, String>,
    /// the version the remote gave back for OUR last write, and the hash we wrote: the next delta that carries exactly this is
    /// an echo of ourselves and is ignored
    pub echo: Option<(RemoteVersion, String)>,
    /// the object had attendees at the last agreement: deleting it may make the remote cancel, so it follows the invitation rules
    pub has_attendees: bool,
    /// the object lies wholly before the window: remembered (so it is not fetched again and its absence is not read as a
    /// deletion) but neither applied locally nor ever written
    pub outside_window: bool,
}

/// Everything the engine persists for one link.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct LinkState {
    pub cursor: Option<RemoteCursor>,
    /// false until one full read has completed; while false the link NEVER writes
    pub first_sync_done: bool,
    /// the last local journal sequence number the engine has handled
    pub local_seq: u64,
    pub objects: BTreeMap<String, ObjectLink>,
    /// do not run again before this instant (rate limit or backoff)
    pub not_before: Option<DateTime<Utc>>,
    /// consecutive failed runs (drives the backoff; reset by a run that reads the remote)
    pub failures: u32,
    /// objects the remote no longer lists, by UID, with the time a run first saw them missing: a remote deletion is carried over
    /// only after `delete_grace_secs`. Ids and times, no text.
    pub gone_since: BTreeMap<String, DateTime<Utc>>,
}
