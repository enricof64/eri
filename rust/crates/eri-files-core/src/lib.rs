// SPDX-License-Identifier: MPL-2.0
//! ERI Files core: the tree on disk is the truth, SQLite is a rebuildable index.
//!
//! Layers (each module says what it owns): `store` (volumes, spaces, reads), `commit` (the single
//! write path), `scan` (observing the tree: scanner, adopt, rebuild, crash recovery), `maint`
//! (versions retention, trash purge, snapshot, export, verify), `jobs`/`pipeline` (the document
//! stages), `nchref` (Nextcloud-compatible hrefs), `names` (name keys).

/// A fault-injection point of the commit protocol: compiled to nothing outside tests.
macro_rules! fault {
    ($s:expr, $p:ident) => {{
        #[cfg(test)]
        {
            $s.fault_hit($crate::intent::Point::$p)?;
        }
    }};
}
pub(crate) use fault;

pub mod commit;
pub mod compat;
#[cfg(test)]
mod crash_tests;
pub mod db;
pub mod folder;
pub mod fsops;
pub mod httpc;
pub mod identity;
pub mod intent;
pub mod jobs;
pub mod links;
pub mod maint;
pub mod members;
pub mod model;
pub mod names;
pub mod namesearch;
pub mod nchref;
pub mod pipeline;
pub mod scan;
pub mod scoped;
pub mod seed;
pub mod sharelink;
pub mod spacemove;

pub mod offers;
pub mod store;
pub mod sync;
pub mod time;

#[cfg(test)]
pub(crate) mod testutil;

pub use commit::{DirGuard, Put};
pub use intent::{OpCtx, Resolution};
pub use maint::{OP_RESULT_DAYS, OpLookup, OpRecord, TrashPurge};
pub use model::{Actor, Base, Change, Error, Meta, Result, SpaceInfo};
pub use spacemove::{MoveOpts, MoveReport};
pub use store::{Device, Store, StoreConfig};
