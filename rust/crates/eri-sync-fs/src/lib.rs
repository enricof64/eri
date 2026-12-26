// SPDX-License-Identifier: MPL-2.0
//! ERI Files sync, the folder side: everything `eri-sync-core` leaves abstract, made real.
//!
//! * [`dirfs::DirFs`]: a real directory as a [`eri_sync_core::LocalFs`] (scan, atomic installs, a sync trash)
//! * [`sqlite::SqliteState`]: the client database, one transaction per batch of deltas
//! * [`http::HttpTransport`]: the `/v1/files` API of `eri-files-server` over HTTP(S) (plain `http://` only to this machine)
//! * [`app`]: the pieces the `eri-sync` command uses
//!
//! macOS specifics (FSEvents as an accelerator, APFS case/NFD, xattrs, packages like `.app`/`.pages`) are
//! behind `cfg(target_os = "macos")` and listed in `docs/dev/eri-files-sync.md` ("The Mac checklist").

pub mod app;
pub mod dirfs;
pub mod http;
pub mod sqlite;
