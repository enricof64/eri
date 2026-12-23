// SPDX-License-Identifier: MPL-2.0
//! ERI PIM import (phase 4): bring contacts and calendars from an external source into the native store, safely.
//!
//! ```text
//!  source (CardDAV/CalDAV server, personal-CRM REST)
//!      |  fetch: connectors + a read-only Transport           (the fetch binary: the ONLY code with a socket)
//!      v
//!   Bundle (neutral records: vCard / iCalendar bytes with their external ids, CRM people)   <- a private file
//!      |  plan: transform + reconcile against a Snapshot        (this crate, pure)
//!      v
//!   Plan { ops, reviews, report }  --dry run--> report (counts, hashes, reason codes: never content)
//!      |  apply: one transaction, journal, undo log             (eri-pim-store; no network)
//!      v
//!   schema pim
//! ```
//!
//! Rules held here (docs/operate/pim-migration.md):
//!
//! * **No way to contact anyone.** Nothing in this crate opens a connection or builds a scheduling or mail message. A source is
//!   read through [`transport::Transport`], whose [`transport::Method`] has `Get`, `Propfind` and `Report`: a write is not
//!   representable. Attendees and organisers are bytes inside an event.
//! * **Reports never carry content.** Counts, aggregate hashes, reason codes, run-salted opaque ids.
//! * **Deterministic.** The same bundle and the same snapshot give the same plan, byte for byte; a second run changes nothing.

pub mod bundle;
pub mod crm;
pub mod dav;
pub mod msxml;
pub mod plan;
pub mod report;
pub mod transform;
pub mod transport;

pub use bundle::{Bundle, Mapping};
pub use plan::{Plan, build_plan};
