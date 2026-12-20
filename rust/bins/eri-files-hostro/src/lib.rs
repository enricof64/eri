// SPDX-License-Identifier: MPL-2.0
//! `eri-files-hostro`: the read-only, owner-only view of the server's disks and shares (spec 992).
//!
//! This crate is the whole trust boundary of the "Server" tab of ERI Files. It does not depend on
//! `eri-files-core` or on any database: it cannot put a name into the Files index, the journal, the
//! RAG, WebDAV or sync, because it has no way to talk to them. Every request resolves a path with
//! `openat2` from an approved root descriptor (`fsx`), is decided by an explicit policy (`policy`),
//! passes four gates (`authn`) and is written to a hash-chained audit log (`audit`) before it is answered.

pub mod api;
pub mod audit;
pub mod authn;
pub mod fsx;
pub mod policy;
pub mod sizes;
pub mod unraid;
