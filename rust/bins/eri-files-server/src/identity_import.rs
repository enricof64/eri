// SPDX-License-Identifier: MPL-2.0
//! `eri-files identity-import`: attach the identities an import wrote down (`eri-files-migrate paperless ... --identities-out`)
//! to their items. Host side only: no HTTP route, so no device token can claim a RAG `doc_id`.
//!
//! One JSON line per identity: `{"space","id","source","owner","href"}` (extra keys are ignored). A line is applied only when the
//! item exists, is a file, lives in the named space and is not deleted. The scope of the identity is the scope of the space.
//! Without `apply` nothing is written. Attaching again is a no-op (`identity_add` upserts on source+owner+href), and an href that is
//! already attached to ANOTHER item is counted (`moved`) and, with `apply`, re-pointed to this one (what `identity_add` does).

use eri_files_core::Store;
use serde_json::Value;
use std::collections::BTreeMap;

pub fn run(store: &Store, text: &str, apply: bool) -> BTreeMap<&'static str, u64> {
    let mut c: BTreeMap<&'static str, u64> = BTreeMap::new();
    let mut bump = |k: &'static str| *c.entry(k).or_insert(0) += 1;
    for line in text.lines().filter(|l| !l.trim().is_empty()) {
        let Ok(v) = serde_json::from_str::<Value>(line) else {
            bump("bad_line");
            continue;
        };
        let s = |k: &str| v[k].as_str().unwrap_or("").to_owned();
        let (space, id, source, owner, href) =
            (s("space"), s("id"), s("source"), s("owner"), s("href"));
        if source.is_empty() || href.is_empty() || owner.is_empty() {
            bump("bad_line");
            continue;
        }
        let Some(sp) = store.space(&space) else {
            bump("unknown_space");
            continue;
        };
        let uid = crate::api::uid_of(&id);
        let item = uid
            .and_then(|u| store.get_uid(&u).ok().flatten())
            .filter(|m| m.space == sp.id && !m.is_dir);
        let Some(item) = item else {
            bump("item_missing");
            continue;
        };
        match store.identity_find(&source, &owner, &href) {
            Ok(Some(i)) if i.item == item.id && i.state == "indexed" => {
                bump("already_attached");
                continue;
            }
            Ok(Some(i)) if i.item != item.id => bump("moved"),
            _ => {}
        }
        if !apply {
            bump("would_attach");
            continue;
        }
        match store.identity_add(item.id, &source, &owner, &href, &sp.scope) {
            Ok(_) => bump("attached"),
            Err(_) => bump("failed"),
        }
    }
    c
}
