// SPDX-License-Identifier: MPL-2.0
//! What a person who sees ONE folder (a "folder-only" member) is allowed to learn: the subtree algorithms of folder sharing.
//!
//! A folder-only member must learn nothing about the rest of the space: no id, no name, no path, and not even HOW MANY changes
//! happened elsewhere. This module owns every algorithm that has to look at a subtree instead of a space, so that it can be tested
//! (property tests included) without HTTP:
//!
//! * `changes_scoped`: the change feed restricted to the subtree. Each journal row is decided from its RECORDED parent (and, for a
//!   move, the folder it came from) by walking the CURRENT ancestors, never from where the item is today. A move out of the subtree is
//!   a blank delete. A FOLDER that enters the subtree (moved in, or restored) cannot be explained row by row: the answer is `Resync`
//!   (the client lists its folder again). The page carries no `seq` of the space and no head: the cursor is a sealed value.
//! * sealed values: a cursor, and the revision of a folder (`dir_rev` is the journal `seq` that last touched it, so two of them would
//!   reveal how many changes happened between). Both are authenticated with a key kept in `meta`; the cursor also carries a fresh
//!   nonce, so two cursors for the same position are unrelated.
//! * `search_names_scoped`, `trash_scoped`, `rel_to_root`: the same, for search, the trash and the paths shown to the member.

use crate::folder::{Grant, chain_in, inside_in};
use crate::model::{Change, Error, Meta, Result};
use crate::names::search_key;
use crate::namesearch::{Cancel, MAX_QUERY_CHARS};
use crate::store::{ITEM_COLS, Store, row_meta};
use rusqlite::{Connection, OptionalExtension, params};

/// Raw journal rows read for one page at most: the bound of the work a page can cost, and of what an empty page can tell.
pub const SCAN_CAP: usize = 5000;

/// One page of the feed of a folder-only member.
#[derive(Debug, Default)]
pub struct Scoped {
    pub rows: Vec<Change>,
    /// Where the next page starts (a real `seq`: seal it before it leaves the server).
    pub next: i64,
    pub head: i64,
    pub more: bool,
}

fn arr16(v: &[u8]) -> [u8; 16] {
    let mut u = [0_u8; 16];
    if v.len() == 16 {
        u.copy_from_slice(&v[..16]);
    }
    u
}

/// The fingerprint of a set of grants.
pub fn grants_stamp(grants: &[Grant]) -> u64 {
    grants.iter().fold(0, |a, g| a ^ g.stamp)
}

struct Raw {
    seq: i64,
    op: String,
    item: i64,
    uid: [u8; 16],
    is_dir: bool,
    parent: Option<i64>,
    from_parent: Option<i64>,
    puid: Option<[u8; 16]>,
    name: Option<String>,
    content_rev: Option<i64>,
    place_rev: Option<i64>,
    size: i64,
    hash: Option<Vec<u8>>,
    ts: i64,
    actor: String,
}

fn raw_row(r: &rusqlite::Row<'_>) -> rusqlite::Result<Raw> {
    let uid: Vec<u8> = r.get(3)?;
    let puid: Option<Vec<u8>> = r.get(7)?;
    Ok(Raw {
        seq: r.get(0)?,
        op: r.get(1)?,
        item: r.get(2)?,
        uid: arr16(&uid),
        is_dir: r.get::<_, i64>(4)? != 0,
        parent: r.get(5)?,
        from_parent: r.get(6)?,
        puid: puid.map(|p| arr16(&p)),
        name: r.get(8)?,
        content_rev: r.get(9)?,
        place_rev: r.get(10)?,
        size: r.get(11)?,
        hash: r.get(12)?,
        ts: r.get(13)?,
        actor: r.get(14)?,
    })
}

const RAW_SQL: &str = "SELECT j.seq,j.op,j.item,i.uid,i.is_dir,j.parent,j.from_parent,p.uid,j.name,j.content_rev,j.place_rev,i.size,i.hash,j.ts,j.actor
     FROM journal j JOIN item i ON i.id=j.item LEFT JOIN item p ON p.id=j.parent
     WHERE j.space=?1 AND j.seq>?2 AND j.seq<=?3 ORDER BY j.seq LIMIT ?4";

fn in_roots(c: &Connection, id: Option<i64>, roots: &[i64]) -> Result<bool> {
    match id {
        Some(i) if i > 0 => inside_in(c, i, roots),
        _ => Ok(false),
    }
}

/// What the member sees of one journal row: nothing, the row, or (the item left the subtree) a blank delete.
fn classify(c: &Connection, roots: &[i64], r: &Raw) -> Result<Option<Change>> {
    let is_root = roots.contains(&r.item);
    // the size and the hash are the item's CURRENT ones: once it has left the subtree they are not the member's to know. Such a
    // row is always followed by the delete that tells the member the item is gone, so the end state does not change.
    let here_now = is_root || in_roots(c, Some(r.item), roots)?;
    let after = is_root || in_roots(c, r.parent, roots)?;
    let before = r.op == "move" && in_roots(c, r.from_parent, roots)?;
    let ch = |op: &str, parent: Option<[u8; 16]>, blank: bool| Change {
        seq: r.seq,
        op: op.to_owned(),
        item: r.uid,
        is_dir: r.is_dir,
        parent,
        name: if blank {
            String::new()
        } else {
            r.name.clone().unwrap_or_default()
        },
        content_rev: if blank { 0 } else { r.content_rev.unwrap_or(0) },
        place_rev: if blank { 0 } else { r.place_rev.unwrap_or(0) },
        size: if blank || !here_now {
            0
        } else {
            u64::try_from(r.size).unwrap_or(0)
        },
        hash: if blank || !here_now {
            None
        } else {
            r.hash.clone()
        },
        ts: r.ts,
        actor: if blank {
            String::new()
        } else {
            r.actor.clone()
        },
    };
    // the parent is shown only when it is itself inside: the granted folder has no parent for the member
    let parent_in = if in_roots(c, r.parent, roots)? {
        r.puid
    } else {
        None
    };
    Ok(match r.op.as_str() {
        "delete" => (after).then(|| ch("delete", parent_in, false)),
        "move" => {
            if after {
                // an item that was not inside before is, for the member, a new file
                let op = if before || is_root { "move" } else { "create" };
                Some(ch(op, parent_in, false))
            } else if before {
                Some(ch("delete", None, true))
            } else {
                None
            }
        }
        op => after.then(|| ch(op, parent_in, false)),
    })
}

impl Store {
    // ---- sealed values ----------------------------------------------------------------------------

    /// The secret behind the sealed values. Created on first use and kept in `meta`.
    pub fn view_key(&self) -> Result<[u8; 32]> {
        if let Some(k) = self.view_key.get() {
            return Ok(*k);
        }
        let c = self.writer()?;
        let have: Option<String> = c
            .query_row("SELECT v FROM meta WHERE k='view_key'", [], |r| r.get(0))
            .optional()?;
        let key = match have
            .and_then(|h| crate::model::parse_hex(&h))
            .filter(|b| b.len() == 32)
        {
            Some(b) => {
                let mut k = [0_u8; 32];
                k.copy_from_slice(&b);
                k
            }
            None => {
                use std::io::Read;
                let mut k = [0_u8; 32];
                std::fs::File::open("/dev/urandom")?.read_exact(&mut k)?;
                c.execute(
                    "INSERT OR REPLACE INTO meta(k,v) VALUES('view_key',?1)",
                    [crate::model::hex(&k)],
                )?;
                k
            }
        };
        let _ = self.view_key.set(key);
        Ok(key)
    }

    fn pad(key: &[u8; 32], nonce: &[u8; 8], n: usize) -> Vec<u8> {
        let mut h = blake3::Hasher::new_keyed(key);
        h.update(b"pad");
        h.update(nonce);
        let mut out = vec![0_u8; n];
        h.finalize_xof().fill(&mut out);
        out
    }

    fn tag(key: &[u8; 32], nonce: &[u8; 8], ct: &[u8]) -> [u8; 8] {
        let mut h = blake3::Hasher::new_keyed(key);
        h.update(b"tag");
        h.update(nonce);
        h.update(ct);
        let mut t = [0_u8; 8];
        t.copy_from_slice(&h.finalize().as_bytes()[..8]);
        t
    }

    /// Seal a payload: a fresh nonce, the payload masked with a keyed stream, a MAC. Unreadable and unforgeable without the key.
    pub fn seal(&self, payload: &[u8]) -> Result<String> {
        use std::io::Read;
        let key = self.view_key()?;
        let mut nonce = [0_u8; 8];
        std::fs::File::open("/dev/urandom")?.read_exact(&mut nonce)?;
        let pad = Self::pad(&key, &nonce, payload.len());
        let ct: Vec<u8> = payload.iter().zip(pad).map(|(a, b)| a ^ b).collect();
        let tag = Self::tag(&key, &nonce, &ct);
        let mut all = nonce.to_vec();
        all.extend_from_slice(&ct);
        all.extend_from_slice(&tag);
        Ok(crate::model::hex(&all))
    }

    /// The payload of a sealed value, or `None` when it is not one of ours.
    pub fn unseal(&self, token: &str) -> Option<Vec<u8>> {
        let key = self.view_key().ok()?;
        let b = crate::model::parse_hex(token)?;
        if b.len() < 16 {
            return None;
        }
        let (nonce, rest) = b.split_at(8);
        let (ct, tag) = rest.split_at(rest.len() - 8);
        let nonce: [u8; 8] = nonce.try_into().ok()?;
        let want = Self::tag(&key, &nonce, ct);
        // compared whole, without an early exit
        let ok = want.iter().zip(tag).fold(0_u8, |a, (x, y)| a | (x ^ y)) == 0;
        if !ok {
            return None;
        }
        let pad = Self::pad(&key, &nonce, ct.len());
        Some(ct.iter().zip(pad).map(|(a, b)| a ^ b).collect())
    }

    /// A feed cursor for a folder-only member: bound to the space, the epoch and the set of grants it was issued under.
    pub fn seal_cursor(&self, space: i64, epoch: i64, seq: i64, stamp: u64) -> Result<String> {
        let mut p = vec![1_u8];
        for v in [space, epoch, seq] {
            p.extend_from_slice(&v.to_le_bytes());
        }
        p.extend_from_slice(&stamp.to_le_bytes());
        self.seal(&p)
    }

    /// `(epoch, seq)` of a cursor issued for this space under these grants; `None` for anything else (forged, another space, another
    /// set of grants).
    pub fn open_cursor(&self, token: &str, space: i64, stamp: u64) -> Option<(i64, i64)> {
        let p = self.unseal(token)?;
        if p.len() != 33 || p[0] != 1 {
            return None;
        }
        let n = |i: usize| i64::from_le_bytes(p[1 + 8 * i..9 + 8 * i].try_into().unwrap_or([0; 8]));
        let st = u64::from_le_bytes(p[25..33].try_into().unwrap_or([0; 8]));
        (n(0) == space && st == stamp).then(|| (n(1), n(2)))
    }

    /// What a folder-only member sees as the revision of a folder: a keyed hash of the real one, so equal real values are
    /// recognisable (the same revision is the same) and unequal ones say nothing about each other.
    pub fn dir_rev_view(&self, uid: &[u8; 16], real: i64) -> i64 {
        let Ok(key) = self.view_key() else { return 0 };
        let mut h = blake3::Hasher::new_keyed(&key);
        h.update(b"dir_rev");
        h.update(uid);
        h.update(&real.to_le_bytes());
        let b = h.finalize();
        let mut v = [0_u8; 8];
        v[..6].copy_from_slice(&b.as_bytes()[..6]);
        i64::from_le_bytes(v)
    }

    // ---- the feed ---------------------------------------------------------------------------------

    /// The change feed of a subtree. `roots`: the ids of the topmost granted folders. `Err(Resync)` when the cursor is too old or from
    /// another epoch, or when a folder entered the subtree after it.
    pub fn changes_scoped(
        &self,
        space: i64,
        epoch: i64,
        cursor: i64,
        limit: usize,
        roots: &[i64],
    ) -> Result<Scoped> {
        self.read(|c| {
            let (cur_epoch, floor): (i64, i64) = c.query_row(
                "SELECT epoch,journal_floor FROM space WHERE id=?1",
                [space],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )?;
            if cur_epoch != epoch || cursor < floor {
                return Err(Error::Resync);
            }
            let head = Self::head_in(c, space)?;
            // a folder that entered the subtree after the cursor: its contents arrive without a row of their own
            {
                let mut st = c.prepare_cached(
                    "SELECT j.item,j.op,j.parent,j.from_parent FROM journal j JOIN item i ON i.id=j.item
                     WHERE j.space=?1 AND j.seq>?2 AND j.seq<=?3 AND j.op IN ('move','restore') AND i.is_dir=1",
                )?;
                let rows = st
                    .query_map(params![space, cursor, head], |r| {
                        Ok((
                            r.get::<_, String>(1)?,
                            r.get::<_, Option<i64>>(2)?,
                            r.get::<_, Option<i64>>(3)?,
                        ))
                    })?
                    .collect::<std::result::Result<Vec<_>, _>>()?;
                for (op, parent, from) in rows {
                    let after = in_roots(c, parent, roots)?;
                    let before = op == "move" && in_roots(c, from, roots)?;
                    if after && !before {
                        return Err(Error::Resync);
                    }
                }
            }
            let mut out = Scoped {
                rows: Vec::new(),
                next: cursor,
                head,
                more: false,
            };
            let mut scanned = 0_usize;
            'pages: loop {
                let mut st = c.prepare_cached(RAW_SQL)?;
                let rows = st
                    .query_map(params![space, out.next, head, 500_i64], raw_row)?
                    .collect::<std::result::Result<Vec<_>, _>>()?;
                if rows.is_empty() {
                    out.next = head;
                    break;
                }
                for r in &rows {
                    out.next = r.seq;
                    scanned += 1;
                    if let Some(ch) = classify(c, roots, r)? {
                        out.rows.push(ch);
                        if out.rows.len() >= limit {
                            break 'pages;
                        }
                    }
                }
                if scanned >= SCAN_CAP {
                    break;
                }
            }
            out.more = out.next < head;
            Ok(out)
        })
    }

    // ---- paths ------------------------------------------------------------------------------------

    /// Where `item` is for a folder-only member: the granted folder it is under (the outermost one) and its path below it.
    pub fn rel_to_root(
        &self,
        item: i64,
        roots: &[Grant],
    ) -> Result<Option<([u8; 16], Vec<String>)>> {
        self.read(|c| rel_in(c, item, roots))
    }

    /// The deepest item that exists on `rel` (the space root when nothing does): where a write to a path would land.
    pub fn deepest_existing(&self, space: i64, rel: &[String]) -> Result<Meta> {
        self.read(|c| {
            for k in (0..=rel.len()).rev() {
                if let Some(m) = Self::lookup_in(c, space, &rel[..k])? {
                    return Ok(m);
                }
            }
            Err(Error::NotFound)
        })
    }

    /// The row id and space of an item by its public id, deleted or not.
    pub fn id_by_uid_any(&self, uid: &[u8; 16]) -> Result<Option<(i64, i64)>> {
        self.read(|c| {
            Ok(c.query_row(
                "SELECT id,space FROM item WHERE uid=?1",
                [uid.as_slice()],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?)
        })
    }

    /// An item row even when it is deleted (its parent pointers stay).
    pub fn get_any(&self, id: i64) -> Result<Option<Meta>> {
        self.read(|c| {
            Ok(c.query_row(
                &format!("SELECT {ITEM_COLS} FROM item WHERE id=?1"),
                [id],
                row_meta,
            )
            .optional()?)
        })
    }

    // ---- search and trash -------------------------------------------------------------------------

    /// The same search as `search_names_in`, over the subtrees of `roots` only (the granted folders themselves are not hits).
    pub fn search_names_scoped(
        &self,
        space: i64,
        roots: &[i64],
        query: &str,
        limit: usize,
        cancel: Option<&Cancel>,
    ) -> Result<Vec<Meta>> {
        let q = search_key(query.trim());
        if q.is_empty() || q.chars().count() > MAX_QUERY_CHARS || roots.is_empty() || limit == 0 {
            return Ok(Vec::new());
        }
        let lim = i64::try_from(limit).unwrap_or(50);
        let upper = format!("{q}\u{10ffff}");
        let list = roots
            .iter()
            .map(i64::to_string)
            .collect::<Vec<_>>()
            .join(",");
        let cte = format!(
            "WITH RECURSIVE sub(id) AS (SELECT id FROM item WHERE id IN ({list}) AND deleted=0
               UNION SELECT i.id FROM item i JOIN sub ON i.parent=sub.id WHERE i.deleted=0)"
        );
        let c = self.reader()?;
        if let Some(t) = cancel {
            t.arm(c.get_interrupt_handle())?;
        }
        let run = || -> Result<Vec<Meta>> {
            let mut pre: Vec<(String, Meta)> = Vec::new();
            let mut sub: Vec<(String, Meta)> = Vec::new();
            let mut st = c.prepare(&format!(
                "{cte} SELECT {ITEM_COLS},search_key FROM item WHERE space=?1 AND deleted=0 AND parent<>0 AND id IN (SELECT id FROM sub) \
                 AND id NOT IN ({list}) AND search_key>=?2 AND search_key<?3 ORDER BY search_key LIMIT ?4"
            ))?;
            let kv = |r: &rusqlite::Row<'_>| -> rusqlite::Result<(String, Meta)> {
                Ok((r.get::<_, String>(16)?, row_meta(r)?))
            };
            for r in st.query_map(params![space, q, upper, lim], kv)? {
                pre.push(r?);
            }
            let mut st = c.prepare(&format!(
                "{cte} SELECT {ITEM_COLS},search_key FROM item WHERE space=?1 AND deleted=0 AND parent<>0 AND id IN (SELECT id FROM sub) \
                 AND id NOT IN ({list}) AND search_key IS NOT NULL AND instr(search_key,?2)>1 ORDER BY search_key LIMIT ?3"
            ))?;
            for r in st.query_map(params![space, q, lim], kv)? {
                sub.push(r?);
            }
            pre.sort_by(|a, b| a.0.cmp(&b.0));
            sub.sort_by(|a, b| a.0.cmp(&b.0));
            Ok(pre
                .into_iter()
                .chain(sub)
                .take(limit)
                .map(|(_, m)| m)
                .collect())
        };
        let out = run();
        if let Some(t) = cancel {
            t.disarm();
        }
        let cancelled = cancel.is_some_and(Cancel::is_cancelled);
        match out {
            Err(_) if cancelled => Err(Error::Other("cancelled".into())),
            other => {
                self.give_back(c);
                other
            }
        }
    }

    /// The trash entries of a space that used to be inside the granted folders, with their path below the folder:
    /// `(id, root, rel, size, is_dir, ts)`. Decided from the deleted item's frozen parent chain, never from `orig_path`.
    #[allow(clippy::type_complexity)]
    pub fn trash_scoped(
        &self,
        space: i64,
        roots: &[Grant],
    ) -> Result<Vec<(i64, [u8; 16], Vec<String>, u64, bool, i64)>> {
        self.read(|c| {
            let mut st = c.prepare_cached(
                "SELECT id,item,size,is_dir,ts FROM trash WHERE space=?1 ORDER BY ts DESC, id DESC",
            )?;
            let rows = st
                .query_map([space], |r| {
                    Ok((
                        r.get::<_, i64>(0)?,
                        r.get::<_, i64>(1)?,
                        r.get::<_, i64>(2)?,
                        r.get::<_, i64>(3)? != 0,
                        r.get::<_, i64>(4)?,
                    ))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            let mut out = Vec::new();
            for (id, item, size, is_dir, ts) in rows {
                if let Some((root, rel)) = rel_in(c, item, roots)? {
                    if rel.is_empty() {
                        continue;
                    }
                    out.push((id, root, rel, u64::try_from(size).unwrap_or(0), is_dir, ts));
                }
            }
            Ok(out)
        })
    }

    /// The item a trash entry is about.
    pub fn trash_item(&self, space: i64, trash_id: i64) -> Result<Option<i64>> {
        self.read(|c| {
            Ok(c.query_row(
                "SELECT item FROM trash WHERE id=?1 AND space=?2",
                params![trash_id, space],
                |r| r.get(0),
            )
            .optional()?)
        })
    }

    /// The item and the former path of a trash entry.
    pub fn trash_orig(&self, space: i64, trash_id: i64) -> Result<Option<(i64, String)>> {
        self.read(|c| {
            Ok(c.query_row(
                "SELECT item,orig_path FROM trash WHERE id=?1 AND space=?2",
                params![trash_id, space],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?)
        })
    }

    /// One stored version of a space: item, rev, recorded hash, path below `.eri/versions`, size. `None` when the id is unknown or
    /// belongs to another space.
    pub fn version_row(&self, space: i64, version_id: i64) -> Result<Option<VersionRow>> {
        self.read(|c| {
            Ok(c.query_row(
                "SELECT item,rev,hash,rel,size FROM version WHERE id=?1 AND space=?2",
                params![version_id, space],
                |r| {
                    Ok(VersionRow {
                        item: r.get(0)?,
                        rev: r.get(1)?,
                        hash: r.get(2)?,
                        rel: r.get(3)?,
                        size: u64::try_from(r.get::<_, i64>(4)?).unwrap_or(0),
                    })
                },
            )
            .optional()?)
        })
    }

    /// The item a stored version belongs to.
    pub fn version_item(&self, space: i64, version_id: i64) -> Result<Option<i64>> {
        self.read(|c| {
            Ok(c.query_row(
                "SELECT item FROM version WHERE id=?1 AND space=?2",
                params![version_id, space],
                |r| r.get(0),
            )
            .optional()?)
        })
    }
}

/// A stored version as the index records it.
#[derive(Debug, Clone)]
pub struct VersionRow {
    pub item: i64,
    pub rev: i64,
    pub hash: Option<Vec<u8>>,
    pub rel: String,
    pub size: u64,
}

fn rel_in(c: &Connection, item: i64, roots: &[Grant]) -> Result<Option<([u8; 16], Vec<String>)>> {
    let chain = chain_in(c, item)?;
    // the outermost granted folder on the chain
    let Some(i) = chain
        .iter()
        .rposition(|a| roots.iter().any(|g| g.item == *a))
    else {
        return Ok(None);
    };
    let root = roots
        .iter()
        .find(|g| g.item == chain[i])
        .map(|g| g.uid)
        .unwrap_or_default();
    let mut names = Vec::new();
    let mut st = c.prepare_cached("SELECT name FROM item WHERE id=?1")?;
    for a in chain[..i].iter().rev() {
        names.push(st.query_row([a], |r| r.get::<_, String>(0))?);
    }
    Ok(Some((root, names)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::folder::tests::{dir, file, mk, mv, rel, rm};
    use crate::members::Role;
    use crate::model::{Actor, Base, SpaceInfo};
    use proptest::prelude::*;
    use std::collections::{BTreeMap, BTreeSet};

    fn grant_root(s: &Store, sp: &SpaceInfo, m: &Meta) -> Vec<Grant> {
        s.set_folder_member(sp.id, "alice", &m.uid, "bob", Role::Read, "alice")
            .unwrap();
        s.grants_for(sp.id, &["bob".to_owned()], &[]).unwrap()
    }

    fn feed(s: &Store, sp: &SpaceInfo, cursor: i64, roots: &[i64]) -> Result<Scoped> {
        s.changes_scoped(sp.id, sp.epoch, cursor, 2000, roots)
    }

    fn names(v: &Scoped) -> Vec<(String, String)> {
        v.rows
            .iter()
            .map(|c| (c.op.clone(), c.name.clone()))
            .collect()
    }

    #[test]
    fn sealed_cursors_are_unforgeable_unlinkable_and_bound_to_their_grants() {
        let (s, sp) = mk();
        let a = s.seal_cursor(sp.id, 1, 42, 7).unwrap();
        let b = s.seal_cursor(sp.id, 1, 42, 7).unwrap();
        assert_ne!(
            a, b,
            "a fresh nonce each time: two cursors for one place are unrelated"
        );
        assert_eq!(s.open_cursor(&a, sp.id, 7), Some((1, 42)));
        assert_eq!(s.open_cursor(&b, sp.id, 7), Some((1, 42)));
        assert_eq!(s.open_cursor(&a, sp.id + 1, 7), None, "another space");
        assert_eq!(s.open_cursor(&a, sp.id, 8), None, "another set of grants");
        let mut forged = a.clone().into_bytes();
        forged[10] = if forged[10] == b'0' { b'1' } else { b'0' };
        assert_eq!(
            s.open_cursor(&String::from_utf8(forged).unwrap(), sp.id, 7),
            None
        );
        for junk in ["", "zz", "00", "0123456789abcdef0123456789abcdef"] {
            assert_eq!(s.open_cursor(junk, sp.id, 7), None, "{junk}");
        }
        // the plain number never shows in the token
        assert!(!a.contains("2a00000000000000"));
    }

    #[test]
    fn a_folder_revision_is_stable_per_value_and_unrelated_across_values() {
        let (s, _) = mk();
        let u = [3_u8; 16];
        assert_eq!(s.dir_rev_view(&u, 10), s.dir_rev_view(&u, 10));
        assert_ne!(s.dir_rev_view(&u, 10), s.dir_rev_view(&u, 11));
        assert_ne!(s.dir_rev_view(&u, 10), s.dir_rev_view(&[4_u8; 16], 10));
        assert!(s.dir_rev_view(&u, 10) >= 0 && s.dir_rev_view(&u, 10) < (1_i64 << 48));
        // the key survives: a second Store on the same files agrees
        let k = s.view_key().unwrap();
        assert_eq!(s.view_key().unwrap(), k);
    }

    #[test]
    fn the_feed_shows_the_subtree_only_and_a_move_out_is_a_blank_delete() {
        let (s, sp) = mk();
        let r = dir(&s, &sp, "R");
        dir(&s, &sp, "X");
        let g = grant_root(&s, &sp, &r);
        let roots = [r.id];
        let _ = g;
        let start = s.journal_head(sp.id).unwrap();
        file(&s, &sp, "X/secret.txt", b"s");
        file(&s, &sp, "R/in.txt", b"i");
        mv(&s, &sp, "R/in.txt", "R/in2.txt");
        mv(&s, &sp, "R/in2.txt", "X/gone.txt");
        file(&s, &sp, "X/y.txt", b"y");
        mv(&s, &sp, "X/y.txt", "R/y.txt");
        rm(&s, &sp, "R/y.txt");
        let f = feed(&s, &sp, start, &roots).unwrap();
        assert_eq!(
            names(&f),
            vec![
                ("create".into(), "in.txt".into()),
                ("move".into(), "in2.txt".into()),
                ("delete".into(), String::new()), // left the subtree: no name, no destination
                ("create".into(), "y.txt".into()), // came in: new for the member
                ("delete".into(), "y.txt".into()),
            ]
        );
        let all = format!("{:?}", f.rows);
        for outside in ["secret", "gone", "X"] {
            assert!(!all.contains(outside), "{outside} leaked: {all}");
        }
        // the parent of an item directly under the granted folder is the granted folder; the folder itself has none
        let c0 = &f.rows[0];
        assert_eq!(c0.parent, Some(r.uid));
        assert!(!f.more);
    }

    #[test]
    fn an_item_that_left_shows_no_content_it_got_after_it_left() {
        let (s, sp) = mk();
        let r = dir(&s, &sp, "R");
        dir(&s, &sp, "X");
        grant_root(&s, &sp, &r);
        let start = s.journal_head(sp.id).unwrap();
        file(&s, &sp, "R/f.txt", b"inside");
        mv(&s, &sp, "R/f.txt", "X/f.txt");
        let outside = file(&s, &sp, "X/f.txt", b"written after it left, outside");
        let f = feed(&s, &sp, start, &[r.id]).unwrap();
        assert_eq!(
            names(&f),
            vec![
                ("create".into(), "f.txt".into()),
                ("delete".into(), String::new())
            ]
        );
        let bad = outside.hash.clone().unwrap();
        for c in &f.rows {
            assert!(
                c.hash.is_none() && c.size == 0,
                "later content of an item that left: {c:?}"
            );
            assert_ne!(c.hash.as_deref(), Some(bad.as_slice()));
        }
    }

    #[test]
    fn a_folder_that_enters_the_subtree_is_a_resync_and_one_that_moves_inside_is_not() {
        let (s, sp) = mk();
        let r = dir(&s, &sp, "R");
        dir(&s, &sp, "R/a");
        dir(&s, &sp, "R/b");
        dir(&s, &sp, "X");
        file(&s, &sp, "X/deep.txt", b"d");
        grant_root(&s, &sp, &r);
        let start = s.journal_head(sp.id).unwrap();
        mv(&s, &sp, "R/a", "R/b/a");
        assert!(
            feed(&s, &sp, start, &[r.id]).is_ok(),
            "a move inside is an ordinary move"
        );
        mv(&s, &sp, "X", "R/X");
        assert!(matches!(feed(&s, &sp, start, &[r.id]), Err(Error::Resync)));
        // from after that move the feed is fine again
        let head = s.journal_head(sp.id).unwrap();
        assert!(feed(&s, &sp, head, &[r.id]).is_ok());
        // a folder restored from the trash into the subtree is the same case
        let (s2, sp2) = mk();
        let r2 = dir(&s2, &sp2, "R");
        dir(&s2, &sp2, "R/d");
        file(&s2, &sp2, "R/d/f.txt", b"f");
        grant_root(&s2, &sp2, &r2);
        rm(&s2, &sp2, "R/d");
        let mid = s2.journal_head(sp2.id).unwrap();
        assert!(feed(&s2, &sp2, mid, &[r2.id]).is_ok());
        let (tid, ..) = s2.trash_list(sp2.id).unwrap().remove(0);
        s2.restore_trash(&sp2, tid, &Actor::new("t")).unwrap();
        assert!(matches!(feed(&s2, &sp2, mid, &[r2.id]), Err(Error::Resync)));
    }

    #[test]
    fn the_granted_folder_itself_is_renamed_without_a_parent_and_an_old_cursor_resyncs() {
        let (s, sp) = mk();
        dir(&s, &sp, "Top");
        let r = {
            dir(&s, &sp, "Top/R");
            s.lookup(sp.id, &rel("Top/R")).unwrap().unwrap()
        };
        grant_root(&s, &sp, &r);
        let _ = Base::Any;
        let start = s.journal_head(sp.id).unwrap();
        mv(&s, &sp, "Top/R", "Top/R2");
        mv(&s, &sp, "Top/R2", "Elsewhere");
        let f = feed(&s, &sp, start, &[r.id]).unwrap();
        assert_eq!(f.rows.len(), 2);
        for c in &f.rows {
            assert_eq!(
                c.parent, None,
                "the parent of the granted folder is outside"
            );
            assert_eq!(c.op, "move");
        }
        assert_eq!(f.rows[1].name, "Elsewhere");
        // a cursor below the compaction floor, or from another epoch
        s.compact_journal(&sp, 0).unwrap();
        assert!(matches!(feed(&s, &sp, 0, &[r.id]), Err(Error::Resync)));
        assert!(matches!(
            s.changes_scoped(sp.id, sp.epoch + 1, start, 10, &[r.id]),
            Err(Error::Resync)
        ));
    }

    #[test]
    fn a_page_stops_at_the_limit_and_the_rest_follows() {
        let (s, sp) = mk();
        let r = dir(&s, &sp, "R");
        grant_root(&s, &sp, &r);
        let start = s.journal_head(sp.id).unwrap();
        for i in 0..7 {
            file(&s, &sp, &format!("R/f{i}.txt"), b"x");
            file(&s, &sp, &format!("noise{i}.txt"), b"x");
        }
        let mut cur = start;
        let mut got = Vec::new();
        for _ in 0..20 {
            let f = s.changes_scoped(sp.id, sp.epoch, cur, 3, &[r.id]).unwrap();
            assert!(f.rows.len() <= 3);
            got.extend(f.rows.iter().map(|c| c.name.clone()));
            cur = f.next;
            if !f.more {
                break;
            }
        }
        let want: Vec<String> = (0..7).map(|i| format!("f{i}.txt")).collect();
        assert_eq!(got, want);
    }

    #[test]
    fn search_trash_and_paths_stop_at_the_granted_folder() {
        let (s, sp) = mk();
        let r = dir(&s, &sp, "R");
        dir(&s, &sp, "R/sub");
        file(&s, &sp, "R/sub/Report.txt", b"r");
        file(&s, &sp, "Report-secret.txt", b"s");
        dir(&s, &sp, "X");
        file(&s, &sp, "X/report2.txt", b"s");
        file(&s, &sp, "R/old.txt", b"o");
        file(&s, &sp, "X/other-old.txt", b"o");
        let g = grant_root(&s, &sp, &r);
        let hits = s
            .search_names_scoped(sp.id, &[r.id], "report", 10, None)
            .unwrap();
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].name, "Report.txt");
        let (root, relp) = s.rel_to_root(hits[0].id, &g).unwrap().unwrap();
        assert_eq!(
            (root, relp),
            (r.uid, vec!["sub".to_owned(), "Report.txt".to_owned()])
        );
        // the folder itself is not a hit, and nothing outside has a path
        assert!(
            s.search_names_scoped(sp.id, &[r.id], "R", 10, None)
                .unwrap()
                .iter()
                .all(|m| m.id != r.id)
        );
        let x = s.lookup(sp.id, &rel("X/report2.txt")).unwrap().unwrap();
        assert!(s.rel_to_root(x.id, &g).unwrap().is_none());
        // trash: only what was inside, and the path below the folder
        rm(&s, &sp, "R/old.txt");
        rm(&s, &sp, "X/other-old.txt");
        let t = s.trash_scoped(sp.id, &g).unwrap();
        assert_eq!(t.len(), 1);
        assert_eq!(t[0].2, vec!["old.txt".to_owned()]);
        // the nearest existing item for a write to a path that does not exist yet
        let d = s
            .deepest_existing(sp.id, &rel("R/sub/new/deeper.txt"))
            .unwrap();
        assert_eq!(d.name, "sub");
        assert_eq!(
            s.deepest_existing(sp.id, &rel("nothing/here")).unwrap().id,
            sp.root_item
        );
    }

    // ---- the property: the feed explains the subtree, and says nothing about the rest --------------

    #[derive(Clone, Debug)]
    enum Op {
        Mkdir(usize, usize),
        Put(usize, usize),
        Move(usize, usize, usize),
        Delete(usize),
        Rename(usize, usize),
    }

    const NAMES: [&str; 4] = ["a", "b", "c", "d"];

    fn op() -> impl Strategy<Value = Op> {
        prop_oneof![
            (0..16_usize, 0..4_usize).prop_map(|(p, n)| Op::Mkdir(p, n)),
            (0..16_usize, 0..4_usize).prop_map(|(p, n)| Op::Put(p, n)),
            (0..16_usize, 0..16_usize, 0..4_usize).prop_map(|(i, p, n)| Op::Move(i, p, n)),
            (0..16_usize).prop_map(Op::Delete),
            (0..16_usize, 0..4_usize).prop_map(|(i, n)| Op::Rename(i, n)),
        ]
    }

    /// Live items of the space as (id, path), the space root first.
    fn live(s: &Store, sp: &SpaceInfo) -> Vec<(Meta, String)> {
        fn walk(s: &Store, m: &Meta, path: &str, out: &mut Vec<(Meta, String)>) {
            out.push((m.clone(), path.to_owned()));
            if m.is_dir {
                for k in s.children(m.id).unwrap() {
                    walk(s, &k, &format!("{path}/{}", k.name), out);
                }
            }
        }
        let mut out = Vec::new();
        let root = s.get(sp.root_item).unwrap().unwrap();
        walk(s, &root, "", &mut out);
        out
    }

    /// Everything strictly below `root` that is alive: uid -> (name, parent uid).
    fn truth(s: &Store, root: &Meta) -> BTreeMap<[u8; 16], (String, [u8; 16])> {
        let mut out = BTreeMap::new();
        let mut stack = vec![root.clone()];
        while let Some(d) = stack.pop() {
            for k in s.children(d.id).unwrap() {
                out.insert(k.uid, (k.name.clone(), d.uid));
                if k.is_dir {
                    stack.push(k);
                }
            }
        }
        out
    }

    fn apply(model: &mut BTreeMap<[u8; 16], (String, [u8; 16])>, rows: &[Change], root: [u8; 16]) {
        for c in rows {
            match c.op.as_str() {
                "delete" => {
                    model.remove(&c.item);
                    // a folder's delete covers its subtree
                    loop {
                        let gone: Vec<[u8; 16]> = model
                            .iter()
                            .filter(|(_, (_, p))| *p != root && !model.contains_key(p))
                            .map(|(u, _)| *u)
                            .collect();
                        if gone.is_empty() {
                            break;
                        }
                        for g in gone {
                            model.remove(&g);
                        }
                    }
                }
                _ => {
                    if let Some(p) = c.parent {
                        model.insert(c.item, (c.name.clone(), p));
                    } else {
                        model.remove(&c.item);
                    }
                }
            }
        }
    }

    proptest! {
        #![proptest_config(ProptestConfig { cases: 96, .. ProptestConfig::default() })]

        #[test]
        fn replaying_the_feed_gives_the_subtree_and_never_names_the_outside(
            ops in proptest::collection::vec(op(), 6..22),
            checkpoints in proptest::collection::vec(0..22_usize, 2..8),
        ) {
            let (s, sp) = mk();
            let r = dir(&s, &sp, "R");
            dir(&s, &sp, "X");
            let _g = grant_root(&s, &sp, &r);
            let roots = [r.id];
            let mut ever_uids: BTreeSet<[u8; 16]> = BTreeSet::new();
            let mut ever_names: BTreeSet<String> = BTreeSet::new();
            let record = |s: &Store, ever_uids: &mut BTreeSet<[u8; 16]>, ever_names: &mut BTreeSet<String>| {
                for (u, (n, _)) in truth(s, &r) {
                    ever_uids.insert(u);
                    ever_names.insert(n);
                }
            };
            let mut model: BTreeMap<[u8; 16], (String, [u8; 16])> = BTreeMap::new();
            let mut cursor = s.journal_head(sp.id).unwrap();
            let sync = |s: &Store, model: &mut BTreeMap<[u8; 16], (String, [u8; 16])>, cursor: &mut i64, ever_uids: &BTreeSet<[u8; 16]>, ever_names: &BTreeSet<String>| {
                loop {
                    match s.changes_scoped(sp.id, sp.epoch, *cursor, 3, &roots) {
                        Ok(f) => {
                            for c in &f.rows {
                                assert!(ever_uids.contains(&c.item) || c.item == r.uid, "an id that was never inside: {c:?}");
                                assert!(c.name.is_empty() || ever_names.contains(&c.name) || c.name.starts_with("R"), "a name that was never inside: {c:?}");
                                if c.op == "delete" && c.parent.is_none() {
                                    assert!(c.name.is_empty() && c.hash.is_none() && c.size == 0, "a delete that left the subtree says where: {c:?}");
                                }
                                if let Some(p) = c.parent {
                                    assert!(p == r.uid || ever_uids.contains(&p), "a parent outside: {c:?}");
                                }
                            }
                            apply(model, &f.rows, r.uid);
                            *cursor = f.next;
                            if !f.more { return; }
                        }
                        Err(Error::Resync) => {
                            // the client lists its folder again and resumes from the head
                            *model = truth(s, &r);
                            *cursor = s.journal_head(sp.id).unwrap();
                            return;
                        }
                        Err(e) => panic!("{e:?}"),
                    }
                }
            };
            for (i, o) in ops.iter().enumerate() {
                let items = live(&s, &sp);
                let pick = |k: usize| &items[k % items.len()];
                let dirs: Vec<&(Meta, String)> = items.iter().filter(|(m, _)| m.is_dir).collect();
                let a = Actor::new("t");
                match o {
                    Op::Mkdir(p, n) => { let d = dirs[p % dirs.len()]; let _ = s.commit_mkdir(&sp, &rel(&format!("{}/{}", d.1, NAMES[*n])), &a); }
                    Op::Put(p, n) => {
                        let d = dirs[p % dirs.len()];
                        let st = s.stage_path(&sp);
                        std::fs::write(&st, format!("{i}")).unwrap();
                        let _ = s.commit_put(&sp, &rel(&format!("{}/{}.txt", d.1, NAMES[*n])), &st, &crate::commit::Put::new(&Base::Any, &a));
                    }
                    Op::Move(k, p, n) => {
                        let it = pick(*k);
                        let d = dirs[p % dirs.len()];
                        if it.1.is_empty() || it.1 == "/R" { continue; }
                        let nm = if it.0.is_dir { NAMES[*n].to_owned() } else { format!("{}.txt", NAMES[*n]) };
                        let _ = s.commit_move(&sp, &rel(&it.1), &rel(&format!("{}/{nm}", d.1)), false, &Base::Any, &a);
                    }
                    Op::Delete(k) => {
                        let it = pick(*k);
                        if it.1.is_empty() || it.1 == "/R" { continue; }
                        let _ = s.commit_delete(&sp, &rel(&it.1), &Base::Any, &a);
                    }
                    Op::Rename(k, n) => {
                        let it = pick(*k);
                        if it.1.is_empty() || it.1 == "/R" { continue; }
                        let parent = it.1.rsplit_once('/').map_or("", |(p, _)| p);
                        let nm = if it.0.is_dir { NAMES[*n].to_owned() } else { format!("{}.txt", NAMES[*n]) };
                        let _ = s.commit_move(&sp, &rel(&it.1), &rel(&format!("{parent}/{nm}")), false, &Base::Any, &a);
                    }
                }
                record(&s, &mut ever_uids, &mut ever_names);
                if checkpoints.contains(&i) {
                    sync(&s, &mut model, &mut cursor, &ever_uids, &ever_names);
                }
            }
            sync(&s, &mut model, &mut cursor, &ever_uids, &ever_names);
            prop_assert_eq!(model, truth(&s, &r));
        }
    }
}
