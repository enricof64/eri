// SPDX-License-Identifier: MPL-2.0
//! The remote-tree index and its change log.
//!
//! The File Provider sync anchor is an opaque value the EXTENSION owns. Here it is `change.anchor`, a
//! local monotonic counter: independent of the server cursor (which moves in batches and is lost on a
//! 410), so the system can always be told "nothing since anchor N" or "your anchor is unknown" (the
//! latter is `syncAnchorExpired` on the Swift side, which makes the system re-enumerate).

use eri_sync_core::types::{Hash, RItem, Rid};
use rusqlite::{Connection, OptionalExtension, params};
use std::path::Path;

const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS item(
  id TEXT PRIMARY KEY, parent TEXT, name TEXT NOT NULL, is_dir INTEGER NOT NULL,
  hash TEXT, size INTEGER NOT NULL, content_rev INTEGER NOT NULL, place_rev INTEGER NOT NULL,
  dir_rev INTEGER NOT NULL, etag TEXT NOT NULL) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS item_parent ON item(parent);
CREATE TABLE IF NOT EXISTS change(
  anchor INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL, kind TEXT NOT NULL);
-- what `pull` wrote: only these files are ever removed or replaced by it
CREATE TABLE IF NOT EXISTS local(id TEXT PRIMARY KEY, rel TEXT NOT NULL, hash TEXT NOT NULL) WITHOUT ROWID;
";

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum ChangeKind {
    Upsert,
    Delete,
}

pub struct Index {
    pub(crate) c: Connection,
}

fn row_item(r: &rusqlite::Row) -> rusqlite::Result<RItem> {
    Ok(RItem {
        id: Rid(r.get(0)?),
        parent: r.get::<_, Option<String>>(1)?.map(Rid),
        name: r.get(2)?,
        is_dir: r.get::<_, i64>(3)? != 0,
        hash: r
            .get::<_, Option<String>>(4)?
            .and_then(|h| Hash::from_hex(&h)),
        size: r.get::<_, i64>(5)? as u64,
        content_rev: r.get(6)?,
        place_rev: r.get(7)?,
        dir_rev: r.get(8)?,
        etag: r.get(9)?,
    })
}
const COLS: &str = "id,parent,name,is_dir,hash,size,content_rev,place_rev,dir_rev,etag";

impl Index {
    pub fn open(path: &Path) -> Result<Index, String> {
        if let Some(p) = path.parent() {
            std::fs::create_dir_all(p).map_err(|e| e.to_string())?;
        }
        let c = Connection::open(path).map_err(|e| e.to_string())?;
        c.execute_batch(
            "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA busy_timeout=5000;",
        )
        .map_err(|e| e.to_string())?;
        c.execute_batch(SCHEMA).map_err(|e| e.to_string())?;
        Ok(Index { c })
    }

    pub fn meta(&self, k: &str) -> Option<String> {
        self.c
            .query_row("SELECT v FROM meta WHERE k=?1", [k], |r| r.get(0))
            .optional()
            .ok()
            .flatten()
    }
    pub fn set_meta(&self, k: &str, v: &str) -> Result<(), String> {
        self.c
            .execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?1,?2)", [k, v])
            .map(|_| ())
            .map_err(|e| e.to_string())
    }
    /// `(epoch, cursor)` of the last fully applied journal position.
    pub fn position(&self) -> Option<(i64, i64)> {
        Some((
            self.meta("epoch")?.parse().ok()?,
            self.meta("cursor")?.parse().ok()?,
        ))
    }
    pub fn root(&self) -> Option<Rid> {
        self.meta("root").map(Rid)
    }

    pub fn get(&self, id: &Rid) -> Option<RItem> {
        self.c
            .query_row(
                &format!("SELECT {COLS} FROM item WHERE id=?1"),
                [&id.0],
                row_item,
            )
            .optional()
            .ok()
            .flatten()
    }
    pub fn children(&self, parent: &Rid) -> Vec<RItem> {
        let Ok(mut s) = self.c.prepare(&format!(
            "SELECT {COLS} FROM item WHERE parent=?1 ORDER BY name"
        )) else {
            return vec![];
        };
        s.query_map([&parent.0], row_item)
            .map(|it| it.filter_map(Result::ok).collect())
            .unwrap_or_default()
    }
    pub fn count(&self) -> i64 {
        self.c
            .query_row("SELECT COUNT(*) FROM item", [], |r| r.get(0))
            .unwrap_or(0)
    }

    /// Insert or update an item; records a change only when something that matters moved.
    /// Returns true if a change was recorded.
    pub fn upsert(&self, it: &RItem) -> Result<bool, String> {
        if self.get(&it.id).as_ref() == Some(it) {
            return Ok(false);
        }
        self.c
            .execute(
                &format!(
                    "INSERT OR REPLACE INTO item({COLS}) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10)"
                ),
                params![
                    it.id.0,
                    it.parent.as_ref().map(|p| &p.0),
                    it.name,
                    it.is_dir as i64,
                    it.hash.map(|h| h.hex()),
                    it.size as i64,
                    it.content_rev,
                    it.place_rev,
                    it.dir_rev,
                    it.etag
                ],
            )
            .map_err(|e| e.to_string())?;
        self.log(&it.id, ChangeKind::Upsert)?;
        Ok(true)
    }

    /// Remove an item and everything below it (children are gone with their folder), logging each.
    pub fn remove_tree(&self, id: &Rid) -> Result<usize, String> {
        let mut n = 0;
        for ch in self.children(id) {
            n += self.remove_tree(&ch.id)?;
        }
        if self.get(id).is_some() {
            self.c
                .execute("DELETE FROM item WHERE id=?1", [&id.0])
                .map_err(|e| e.to_string())?;
            self.log(id, ChangeKind::Delete)?;
            n += 1;
        }
        Ok(n)
    }

    fn log(&self, id: &Rid, k: ChangeKind) -> Result<(), String> {
        self.c
            .execute(
                "INSERT INTO change(id,kind) VALUES(?1,?2)",
                params![
                    id.0,
                    if k == ChangeKind::Upsert {
                        "upsert"
                    } else {
                        "delete"
                    }
                ],
            )
            .map(|_| ())
            .map_err(|e| e.to_string())
    }

    /// The anchor "now": what a File Provider `currentSyncAnchor` returns.
    pub fn anchor(&self) -> i64 {
        self.c
            .query_row("SELECT COALESCE(MAX(anchor),0) FROM change", [], |r| {
                r.get(0)
            })
            .unwrap_or(0)
    }
    /// The oldest anchor still answerable. An anchor below it is expired (`syncAnchorExpired`).
    pub fn anchor_floor(&self) -> i64 {
        self.meta("anchor_floor")
            .and_then(|v| v.parse().ok())
            .unwrap_or(0)
    }
    /// Changes after `anchor`, collapsed to the last kind per item, in anchor order. `None`: the anchor is
    /// older than what is kept, the caller must answer "expired" so the system re-enumerates.
    pub fn changes_since(&self, anchor: i64) -> Option<(Vec<(Rid, ChangeKind)>, i64)> {
        if anchor < self.anchor_floor() || anchor > self.anchor() {
            return None;
        }
        let mut s = self
            .c
            .prepare("SELECT anchor,id,kind FROM change WHERE anchor>?1 ORDER BY anchor")
            .ok()?;
        let mut last: Vec<(Rid, ChangeKind)> = vec![];
        let mut head = anchor;
        let rows = s
            .query_map([anchor], |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                ))
            })
            .ok()?;
        for r in rows.flatten() {
            head = r.0;
            let k = if r.2 == "delete" {
                ChangeKind::Delete
            } else {
                ChangeKind::Upsert
            };
            last.retain(|(i, _)| i.0 != r.1);
            last.push((Rid(r.1), k));
        }
        Some((last, head))
    }
    /// Forget the log up to `anchor` (it only has to cover what the system may still ask about).
    pub fn compact(&self, anchor: i64) -> Result<(), String> {
        self.c
            .execute("DELETE FROM change WHERE anchor<=?1", [anchor])
            .map_err(|e| e.to_string())?;
        self.set_meta("anchor_floor", &anchor.to_string())
    }

    // `local`: what pull wrote
    pub fn local_get(&self, id: &Rid) -> Option<(String, String)> {
        self.c
            .query_row("SELECT rel,hash FROM local WHERE id=?1", [&id.0], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })
            .optional()
            .ok()
            .flatten()
    }
    pub fn local_set(&self, id: &Rid, rel: &str, hash: &Hash) -> Result<(), String> {
        self.c
            .execute(
                "INSERT OR REPLACE INTO local(id,rel,hash) VALUES(?1,?2,?3)",
                params![id.0, rel, hash.hex()],
            )
            .map(|_| ())
            .map_err(|e| e.to_string())
    }
    pub fn local_del(&self, id: &Rid) -> Result<(), String> {
        self.c
            .execute("DELETE FROM local WHERE id=?1", [&id.0])
            .map(|_| ())
            .map_err(|e| e.to_string())
    }
    pub fn local_all(&self) -> Vec<(Rid, String, String)> {
        let Ok(mut s) = self.c.prepare("SELECT id,rel,hash FROM local") else {
            return vec![];
        };
        s.query_map([], |r| Ok((Rid(r.get(0)?), r.get(1)?, r.get(2)?)))
            .map(|it| it.filter_map(Result::ok).collect())
            .unwrap_or_default()
    }
}
