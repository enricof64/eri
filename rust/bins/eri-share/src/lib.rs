// SPDX-License-Identifier: MPL-2.0
//! ERI Share gateway: serves published bundles to people outside, from a read-only copy (docs/dev/eri-files-share-links.md).
//!
//! Trust level T6 (public). It holds no credential of any other service, opens no connection to anything, and links only
//! `eri-share-core` (never the Files crates). Its only output is its own event files.

pub mod app;
pub mod bundle;
pub mod config;
pub mod events;
pub mod limits;
pub mod page;
pub mod policy;
pub mod selfcheck;
pub mod server;
pub mod session;
pub mod zipstream;

#[cfg(test)]
pub mod tests_support {
    use eri_share_core::manifest::{Entry, Manifest};
    pub fn sample() -> Manifest {
        Manifest {
            v: 1,
            id: "AAAAAAAAAAAAAAAAAAAAAA".into(),
            producer: "files".into(),
            created: 1_790_000_000,
            expires: 1_790_604_800,
            password: eri_share_core::pass::dummy_hash().to_owned(),
            epoch: 1,
            max_downloads: None,
            mode: "download".into(),
            note: String::new(),
            title: "t".into(),
            sharer_label: None,
            scan: "clean".into(),
            entries: vec![Entry {
                n: 0,
                path: "a.txt".into(),
                size: 1,
                blake3: "0".repeat(64),
                kind: "other".into(),
                inline: false,
                unscanned: false,
            }],
        }
    }
}
