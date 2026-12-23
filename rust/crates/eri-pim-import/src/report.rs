// SPDX-License-Identifier: MPL-2.0
//! The report of a run: counts, aggregate hashes, reason codes and run-salted opaque ids. NEVER a name, a UID, an href, a
//! slug, a number, an address or a text: a report can be pasted into a ticket. A test greps it for every invented value of the
//! fixtures.

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;

pub const FORMAT: u32 = 1;

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct CollReport {
    /// `c-` + 12 hex of sha256(salt, key): the same collection has the same id within one run only
    pub id: String,
    pub book: bool,
    pub items_in: u64,
    pub items_out: u64,
    /// sha256 over the sorted UIDs that will be stored: equal source/target means the same set
    pub uid_set: String,
    /// sha256 over the sorted (UID, ETag) pairs of what will be stored: equal means the same bytes
    pub content: String,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Report {
    pub format: u32,
    pub dry_run: bool,
    pub plan_hash: String,
    /// dotted counters: `cards.in`, `cards.rejected.<code>`, `objects.created`, `notes.to_review`...
    pub counts: BTreeMap<String, u64>,
    pub collections: Vec<CollReport>,
    /// review items by reason code (the real keys are in `pim.import_review`, not here)
    pub reviews: BTreeMap<String, u64>,
}

impl Report {
    pub fn new(dry_run: bool) -> Report {
        Report {
            format: FORMAT,
            dry_run,
            ..Default::default()
        }
    }
    pub fn inc(&mut self, k: &str) {
        self.add(k, 1);
    }
    pub fn add(&mut self, k: &str, n: u64) {
        *self.counts.entry(k.to_string()).or_default() += n;
    }
    pub fn to_json(&self) -> String {
        serde_json::to_string_pretty(self).unwrap_or_default()
    }
}

pub fn sha_hex(parts: &[&str]) -> String {
    let mut h = Sha256::new();
    for p in parts {
        h.update((p.len() as u64).to_be_bytes());
        h.update(p.as_bytes());
    }
    h.finalize().iter().map(|b| format!("{b:02x}")).collect()
}

/// A run-salted opaque id for a thing the operator may need to refer to (`c-...`).
pub fn opaque(prefix: &str, salt: &str, key: &str) -> String {
    format!("{prefix}-{}", &sha_hex(&[salt, key])[..12])
}
