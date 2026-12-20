// SPDX-License-Identifier: MPL-2.0
//! ERI Files core: the tree on disk is the truth, SQLite is a rebuildable index.
//!
//! Layers (each module says what it owns): `store` (volumes, spaces, reads), `commit` (the single
//! write path), `scan` (observing the tree: scanner, adopt, rebuild, crash recovery), `maint`
//! (versions retention, trash purge, snapshot, export, verify), `jobs`/`pipeline` (the document
//! stages), `nchref` (Nextcloud-compatible hrefs), `names` (name keys).

pub mod commit;
pub mod compat;
pub mod db;
pub mod fsops;
pub mod httpc;
pub mod jobs;
pub mod maint;
pub mod model;
pub mod names;
pub mod nchref;
pub mod pipeline;
pub mod scan;

pub mod store;
pub mod time;

#[cfg(test)]
pub(crate) mod testutil;

pub use commit::Put;
pub use model::{Actor, Base, Change, Error, Meta, Result, SpaceInfo};
pub use store::{Store, StoreConfig};
