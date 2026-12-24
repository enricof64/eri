// SPDX-License-Identifier: MPL-2.0
//! The runner of ERI Calendar two-way sync (docs/dev/eri-pim-twoway-sync.md, "Architecture: Option A").
//!
//! It is the ONE place that holds both sides of a link: the native calendar, reached only through the eri-pim HTTP API with a signed
//! actor (the [`api::Pim`] port and its [`api::HttpPim`] implementation), and the remote calendar, reached through the sync adapters
//! over `eri-connect-http`. It has no database connection and names no store crate.
//!
//! * [`state`]: the engine's `LinkState` to and from JSON (ids, versions and hashes; never event text).
//! * [`runner`]: one pass over the links: per-link schedule and backoff, the kill switch and the global write flag, `read|write|both`
//!   per calendar, dry runs, per-link isolation, the audit record.
//! * [`caldav_creds`] and [`remotes`]: the CalDAV connector's credentials from the Brain API, and how each kind of remote is built (with
//!   the CalDAV origin binding and the check that the calendar is one of the person's).
//! * [`tokens`]: short-lived Google access tokens from the Brain API (the refresh token stays sealed there).

pub mod api;
pub mod caldav_creds;
pub mod remotes;
pub mod runner;
pub mod state;
pub mod tokens;
