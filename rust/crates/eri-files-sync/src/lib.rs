// SPDX-License-Identifier: MPL-2.0
//! ERI Files provider-side sync core, milestone M0 of the macOS client (`docs/dev/eri-files-mac.md`).
//!
//! A File Provider extension does not keep a three-tree folder in step (that is `eri-sync-core`): the
//! system owns the files on disk and asks the extension three things: what exists (a remote-tree index),
//! what changed since an anchor (a change feed with an anchor the extension itself owns), and the bytes
//! of one item (a hashed, atomic fetch). This crate is exactly that, over the same [`Transport`] seam
//! and the same sealed `/v1/files` API as the folder engine, with no new wire types.
//!
//! * [`index::Index`]: SQLite, the remote tree plus a local, monotonic change log (`anchor`).
//! * [`mirror::refresh`]: bring the index up to date from the server (full listing, or the journal).
//! * [`fetch::fetch_to`]: stream one item into a file, verify BLAKE3 and size, install atomically.
//! * [`pull::pull`]: one-way mirror of the index into a directory (the `pull` command): the real
//!   protocol end to end, and a stand-in for what the extension does when the system materialises.
//!
//! [`Transport`]: eri_sync_core::Transport

pub mod fetch;
pub mod index;
pub mod mirror;
pub mod pull;
