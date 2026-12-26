// SPDX-License-Identifier: MPL-2.0
//! `eri-files-migrate`: copy a WebDAV tree into ERI Files spaces. Read-only on the source, resumable, verified, dry-run by default.
//! The contract and the runbook are in `docs/operate/files-migration.md`.

pub mod dest;
pub mod http;
pub mod mapping;
pub mod md5;
pub mod names;
pub mod pace;
pub mod paperless;
pub mod run;
pub mod source;
pub mod state;
