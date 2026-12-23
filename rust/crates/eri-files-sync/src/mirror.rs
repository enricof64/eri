// SPDX-License-Identifier: MPL-2.0
//! Bring the [`Index`] up to date from the server, through the sealed API only (`head`, `list`,
//! `changes`, `stat` of [`Transport`]).
//!
//! * First run, a new epoch, or `410`: a full listing. The cursor is the head read BEFORE the listing, so a
//!   change made while listing is replayed afterwards (applying a change is idempotent). Items the listing no
//!   longer holds are dropped from the INDEX (that is the server's truth; it never touches local files here).
//! * Otherwise: the journal. A row only says "item X changed", so each touched id is `stat`ed; a touched
//!   FOLDER is also listed again, because the journal names the folder and not what came back inside it
//!   (docs/dev/eri-files-sync.md, seed 459). A folder gone from the server takes its subtree with it.
//!   The cursor advances after the whole page is applied; a crash replays the page.

use crate::index::Index;
use eri_sync_core::transport::{TErr, Transport};
use eri_sync_core::types::{RItem, Rid};
use std::collections::BTreeSet;

#[derive(Debug, Default, PartialEq, Eq)]
pub struct Refreshed {
    pub full: bool,
    pub upserts: usize,
    pub removed: usize,
}

fn err(e: TErr) -> String {
    format!("{e:?}")
}

pub fn refresh(ix: &Index, t: &mut dyn Transport) -> Result<Refreshed, String> {
    let head = t.head().map_err(err)?;
    let known = ix.position();
    let same_root = ix.root().as_ref() == Some(&head.root);
    if let (Some((epoch, cursor)), true) = (known, same_root)
        && epoch == head.epoch
    {
        match incremental(ix, t, epoch, cursor) {
            Err(TErr::Resync) => {}
            r => return r.map_err(err),
        }
    }
    full(ix, t, &head)
}

fn upsert_counted(ix: &Index, it: &RItem, out: &mut Refreshed) -> Result<(), String> {
    if ix.upsert(it)? {
        out.upserts += 1;
    }
    Ok(())
}

fn full(
    ix: &Index,
    t: &mut dyn Transport,
    head: &eri_sync_core::transport::Head,
) -> Result<Refreshed, String> {
    let mut out = Refreshed {
        full: true,
        ..Default::default()
    };
    let mut seen: BTreeSet<Rid> = BTreeSet::new();
    seen.insert(head.root.clone());
    let mut stack = vec![head.root.clone()];
    while let Some(dir) = stack.pop() {
        let mut after: Option<String> = None;
        loop {
            let page = t.list(&dir, after.as_deref()).map_err(err)?;
            for it in page.items {
                if !seen.insert(it.id.clone()) {
                    continue;
                }
                upsert_counted(ix, &it, &mut out)?;
                if it.is_dir {
                    stack.push(it.id.clone());
                }
            }
            match page.next {
                Some(n) => after = Some(n),
                None => break,
            }
        }
    }
    // Absence from a COMPLETE listing is the server's word: drop it from the index (not from any disk).
    let stale: Vec<Rid> = all_ids(ix)
        .into_iter()
        .filter(|i| !seen.contains(i))
        .collect();
    for id in stale {
        out.removed += ix.remove_tree(&id)?;
    }
    ix.set_meta("root", &head.root.0)?;
    ix.set_meta("epoch", &head.epoch.to_string())?;
    ix.set_meta("cursor", &head.seq.to_string())?;
    Ok(out)
}

fn all_ids(ix: &Index) -> Vec<Rid> {
    let Ok(mut s) = ix.c.prepare("SELECT id FROM item") else {
        return vec![];
    };
    s.query_map([], |r| Ok(Rid(r.get(0)?)))
        .map(|it| it.filter_map(Result::ok).collect())
        .unwrap_or_default()
}

fn incremental(
    ix: &Index,
    t: &mut dyn Transport,
    epoch: i64,
    mut cursor: i64,
) -> Result<Refreshed, TErr> {
    let mut out = Refreshed::default();
    let root = ix.root().ok_or(TErr::Resync)?;
    loop {
        let ch = t.changes(epoch, cursor)?;
        if ch.epoch != epoch {
            return Err(TErr::Resync);
        }
        let touched: BTreeSet<Rid> = ch.touched.into_iter().collect();
        for id in touched {
            if id == root {
                continue;
            }
            match t.stat(&id)? {
                Some(it) => {
                    // an item whose parent we do not know yet is listed under its folder below, or arrives with it
                    ix.upsert(&it)
                        .map(|c| out.upserts += c as usize)
                        .map_err(TErr::Other)?;
                    if it.is_dir {
                        relist(ix, t, &it.id, &mut out)?;
                    }
                }
                None => {
                    out.removed += ix.remove_tree(&id).map_err(TErr::Other)?;
                }
            }
        }
        cursor = ch.cursor;
        ix.set_meta("cursor", &cursor.to_string())
            .map_err(TErr::Other)?;
        if !ch.more {
            return Ok(out);
        }
    }
}

fn relist(ix: &Index, t: &mut dyn Transport, dir: &Rid, out: &mut Refreshed) -> Result<(), TErr> {
    let mut now: BTreeSet<Rid> = BTreeSet::new();
    let mut after: Option<String> = None;
    loop {
        let page = t.list(dir, after.as_deref())?;
        for it in page.items {
            now.insert(it.id.clone());
            ix.upsert(&it)
                .map(|c| out.upserts += c as usize)
                .map_err(TErr::Other)?;
        }
        match page.next {
            Some(n) => after = Some(n),
            None => break,
        }
    }
    for old in ix.children(dir) {
        if !now.contains(&old.id) {
            out.removed += ix.remove_tree(&old.id).map_err(TErr::Other)?;
        }
    }
    Ok(())
}
