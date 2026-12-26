// SPDX-License-Identifier: MPL-2.0
//! Durable commit intents and their recovery (spec 0991, "ERI Files: durable commit").
//!
//! An intent is a `pending` row, committed BEFORE the tree is touched (SQLite WAL with
//! `synchronous=FULL`, so it survives a power cut). It names every path the commit may create and
//! the hashes of the old and the new content. Recovery never guesses from "what is on disk now":
//! it asks which of the states the protocol can produce it is looking at.
//!
//! * the staged file still exists: the rename never happened, the tree is as before: ROLL BACK;
//! * the staged file is gone and the live file has the new hash: ROLL FORWARD (finalize);
//! * anything else: somebody wrote outside ERI Files. The bytes are left alone, the intent is
//!   recorded as an `anomaly` and dropped. Nothing is guessed, nothing is accepted.
//!
//! The same decision procedure runs when a commit fails with an ordinary error (ENOSPC, a failed
//! fsync) and at start-up before the server listens, so there is one code path to get right.

use crate::fsops;
use crate::model::{Actor, Error, Meta, Result, SpaceInfo};
use crate::names::{name_key, search_key};
use crate::store::{ITEM_COLS, Store, dev_ino, hash_file, mtime_ns, new_uid, row_meta};
use crate::time::now_secs;
use rusqlite::{Connection, OptionalExtension, params};
use std::path::{Path, PathBuf};

/// The identity of one mutation, chosen by the client. A retry with the same id and the same
/// fingerprint returns the stored result; the same id with another fingerprint is refused.
#[derive(Clone, Debug)]
pub struct OpCtx {
    pub id: String,
    pub fingerprint: String,
}

/// Marker error of a simulated process death (tests only): cleanup code must not run after it.
pub(crate) const CRASH: &str = "__injected_crash__";

pub(crate) fn is_crash(e: &Error) -> bool {
    matches!(e, Error::Other(s) if s == CRASH)
}

/// Where a test can break a commit. Each point is a boundary of the protocol.
#[cfg(test)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Point {
    /// fsync of the staged file (before the intent).
    StagedSync,
    /// Right after the intent is durable.
    Intent,
    /// Before the version copy is written.
    VersionCopy,
    /// After the version copy and its directories are durable.
    VersionDone,
    /// Before the rename that installs the bytes.
    Rename,
    /// Between the two renames of a folder replace.
    MidMove,
    /// Right after the rename, nothing synced yet.
    Renamed,
    /// fsync of the parent directories.
    DirSync,
    /// After the directories are durable.
    DirSynced,
    /// Inside the finalize transaction, before COMMIT.
    Finalize,
    /// `space-move`: before one file of the copy is installed.
    MoveCopy,
    /// `space-move`: inside the switch transaction, before COMMIT.
    MoveCommit,
}

#[cfg(test)]
#[derive(Clone, Copy, Debug)]
pub(crate) enum Fault {
    /// The process dies here: nothing after this line runs, not even cleanup.
    Crash,
    /// The call fails with this errno (`EIO` for a failed fsync, `ENOSPC` for a full disk).
    Errno(i32),
}

/// What a commit is about to do, durable before it does it.
#[derive(Clone, Debug, Default)]
pub(crate) struct Intent {
    pub id: i64,
    pub space: i64,
    pub op: String,
    pub p1: String,
    pub p2: Option<String>,
    pub staged: Option<String>,
    pub item: Option<i64>,
    pub item2: Option<i64>,
    pub old_hash: Option<Vec<u8>>,
    pub new_hash: Option<Vec<u8>>,
    pub new_size: Option<i64>,
    pub version_rel: Option<String>,
    pub trash_rel: Option<String>,
    pub actor: Option<String>,
    pub op_id: Option<String>,
    pub op_fp: Option<String>,
}

const INTENT_COLS: &str = "id,space,op,p1,p2,staged,item,item2,old_hash,new_hash,new_size,version_rel,trash_rel,actor,op_id,op_fp";

impl Intent {
    pub(crate) fn new(
        space: i64,
        op: &str,
        p1: &str,
        actor: &Actor,
        ctx: Option<&OpCtx>,
    ) -> Intent {
        Intent {
            space,
            op: op.to_owned(),
            p1: p1.to_owned(),
            actor: Some(actor.0.clone()),
            op_id: ctx.map(|c| c.id.clone()),
            op_fp: ctx.map(|c| c.fingerprint.clone()),
            ..Intent::default()
        }
    }

    /// Persist the intent (one autocommit statement: durable when this returns).
    pub(crate) fn insert(&mut self, c: &Connection) -> Result<()> {
        c.execute(
            "INSERT INTO pending(space,op,p1,p2,staged,ts,item,item2,old_hash,new_hash,new_size,version_rel,trash_rel,actor,op_id,op_fp)
             VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14,?15,?16)",
            params![
                self.space,
                self.op,
                self.p1,
                self.p2,
                self.staged,
                now_secs(),
                self.item,
                self.item2,
                self.old_hash,
                self.new_hash,
                self.new_size,
                self.version_rel,
                self.trash_rel,
                self.actor,
                self.op_id,
                self.op_fp
            ],
        )?;
        self.id = c.last_insert_rowid();
        Ok(())
    }

    pub(crate) fn load_all(c: &Connection) -> Result<Vec<Intent>> {
        let mut st = c.prepare(&format!("SELECT {INTENT_COLS} FROM pending ORDER BY id"))?;
        let v = st
            .query_map([], |r| {
                Ok(Intent {
                    id: r.get(0)?,
                    space: r.get(1)?,
                    op: r.get(2)?,
                    p1: r.get(3)?,
                    p2: r.get(4)?,
                    staged: r.get(5)?,
                    item: r.get(6)?,
                    item2: r.get(7)?,
                    old_hash: r.get(8)?,
                    new_hash: r.get(9)?,
                    new_size: r.get(10)?,
                    version_rel: r.get(11)?,
                    trash_rel: r.get(12)?,
                    actor: r.get(13)?,
                    op_id: r.get(14)?,
                    op_fp: r.get(15)?,
                })
            })?
            .collect::<std::result::Result<Vec<_>, _>>()?;
        Ok(v)
    }

    pub(crate) fn drop_row(&self, c: &Connection) -> Result<()> {
        c.execute("DELETE FROM pending WHERE id=?1", [self.id])?;
        Ok(())
    }

    /// Written by this build (the intent carries what recovery needs) rather than by F1.
    pub(crate) fn is_durable_style(&self) -> bool {
        self.actor.is_some()
    }

    fn actor(&self) -> Actor {
        Actor::new(self.actor.as_deref().unwrap_or("recovery"))
    }
}

/// An open report: (id, kind, path, detail, ts).
pub type AnomalyRow = (i64, String, String, String, i64);

/// A report row: something the index did not do itself.
pub(crate) struct Anomaly<'a> {
    pub space: i64,
    pub kind: &'a str,
    pub path: &'a str,
    pub item: Option<i64>,
    pub expected: Option<&'a [u8]>,
    pub found: Option<&'a [u8]>,
    pub detail: &'a str,
}

/// What the decision procedure did with one intent.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Resolution {
    /// The new state is in the tree: metadata and journal were finalized.
    Forward,
    /// The tree was never touched: the intent was dropped and its leftovers removed.
    Back,
    /// The tree matches neither state: reported in `anomaly`, nothing touched.
    Anomaly(String),
}

pub(crate) fn rel_of(p: &str) -> Vec<String> {
    p.split('/').map(str::to_owned).collect()
}

fn remove_quiet(p: &Path) {
    let _ = std::fs::remove_file(p);
}

impl Store {
    /// Fire an armed fault (tests only).
    #[cfg(test)]
    pub(crate) fn fault_hit(&self, at: Point) -> Result<()> {
        let mut f = self.faults.lock().map_err(crate::store::poison)?;
        if let Some(i) = f.iter().position(|(p, _)| *p == at) {
            let (_, fault) = f.remove(i);
            return Err(match fault {
                Fault::Crash => Error::Other(CRASH.into()),
                Fault::Errno(n) => std::io::Error::from_raw_os_error(n).into(),
            });
        }
        Ok(())
    }

    /// Arm a one-shot fault (tests only).
    #[cfg(test)]
    pub(crate) fn arm(&self, at: Point, f: Fault) {
        self.faults.lock().unwrap().push((at, f));
    }

    /// Record something the index did not do itself.
    pub(crate) fn record_anomaly(c: &Connection, a: &Anomaly<'_>) -> Result<()> {
        // one open report per (space, kind, path): a scan every hour must not pile up rows
        let open: Option<i64> = c
            .query_row(
                "SELECT id FROM anomaly WHERE space=?1 AND kind=?2 AND path=?3 AND resolved=0",
                params![a.space, a.kind, a.path],
                |r| r.get(0),
            )
            .optional()?;
        if let Some(id) = open {
            c.execute(
                "UPDATE anomaly SET found_hash=?1, detail=?2, ts=?3 WHERE id=?4",
                params![a.found, a.detail, now_secs(), id],
            )?;
            return Ok(());
        }
        c.execute(
            "INSERT INTO anomaly(space,kind,path,item,expected_hash,found_hash,detail,ts) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
            params![a.space, a.kind, a.path, a.item, a.expected, a.found, a.detail, now_secs()],
        )?;
        Ok(())
    }

    /// Open reports of a space: (id, kind, path, detail, ts), oldest first.
    pub fn anomalies(&self, space: i64) -> Result<Vec<AnomalyRow>> {
        self.read(|c| {
            let mut st = c.prepare(
                "SELECT id,kind,path,detail,ts FROM anomaly WHERE space=?1 AND resolved=0 ORDER BY id",
            )?;
            let v = st
                .query_map([space], |r| {
                    Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    /// A person looked at an anomaly and accepts the tree as it is: the folder is scanned with
    /// `ExternalPolicy::Accept` (the new bytes become a revision, the old ones stay a version where
    /// the commit path kept them) and the report is closed. Never done by a timer.
    pub fn accept_anomaly(&self, space: &SpaceInfo, id: i64, actor: &Actor) -> Result<()> {
        let path: String = self
            .read(|c| {
                Ok(c.query_row(
                    "SELECT path FROM anomaly WHERE id=?1 AND space=?2 AND resolved=0",
                    params![id, space.id],
                    |r| r.get(0),
                )
                .optional()?)
            })?
            .ok_or(Error::NotFound)?;
        let rel = rel_of(&path);
        let parent: Vec<String> = rel[..rel.len().saturating_sub(1)].to_vec();
        self.scan_space(
            space,
            &crate::scan::ScanOpts {
                actor: actor.clone(),
                from: Some(parent),
                enqueue: self.cfg.auto_jobs,
                external: crate::scan::ExternalPolicy::Accept,
                ..crate::scan::ScanOpts::default()
            },
        )?;
        let c = self.writer()?;
        c.execute("UPDATE anomaly SET resolved=1 WHERE id=?1", [id])?;
        Ok(())
    }

    /// The stored result of a mutation with this operation id, if any.
    /// `Err(OpIdReused)` when the id was used for another request.
    pub(crate) fn replay_in(c: &Connection, space: i64, op: &OpCtx) -> Result<Option<Meta>> {
        let row: Option<(String, Option<i64>)> = c
            .query_row(
                "SELECT fingerprint,item FROM op_result WHERE space=?1 AND op_id=?2",
                params![space, op.id],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?;
        match row {
            None => Ok(None),
            Some((fp, _)) if fp != op.fingerprint => Err(Error::OpIdReused),
            Some((_, item)) => {
                let Some(item) = item else { return Ok(None) };
                // a deleted item is still the result of its delete: read it whatever its state
                Ok(c.query_row(
                    &format!("SELECT {ITEM_COLS} FROM item WHERE id=?1"),
                    [item],
                    row_meta,
                )
                .optional()?)
            }
        }
    }

    pub(crate) fn record_op(tx: &Connection, it: &Intent, kind: &str, m: &Meta) -> Result<()> {
        if let Some(id) = &it.op_id {
            tx.execute(
                "INSERT OR REPLACE INTO op_result(space,op_id,fingerprint,kind,item,result,ts) VALUES(?1,?2,?3,?4,?5,?6,?7)",
                params![
                    it.space,
                    id,
                    it.op_fp.clone().unwrap_or_default(),
                    kind,
                    m.id,
                    // `hash`: the content the operation left on the item (spec 0994); rows written
                    // before this field have none and read back as null
                    format!(
                        "{{\"item\":\"{}\",\"content_rev\":{},\"place_rev\":{},\"hash\":{}}}",
                        m.uid_string(),
                        m.content_rev,
                        m.place_rev,
                        m.hash
                            .as_deref()
                            .map_or("null".to_owned(), |h| format!("\"{}\"", crate::model::hex(h)))
                    ),
                    now_secs()
                ],
            )?;
        }
        Ok(())
    }

    // ---- finalize: the one transaction that makes a commit real ------------------------------

    /// Item + version row + journal + operation result + the intent removed, in the caller's
    /// transaction. Used by the live commit and by recovery, so they cannot disagree.
    pub(crate) fn finalize_put(
        &self,
        tx: &Connection,
        it: &Intent,
        parent: i64,
        name: &str,
        cur: Option<&Meta>,
        md: &std::fs::Metadata,
    ) -> Result<Meta> {
        let (dev, ino) = dev_ino(md);
        let size = it.new_size.unwrap_or(0);
        let hash = it.new_hash.clone();
        let actor = it.actor();
        let (id, op) = match cur {
            Some(c) => {
                tx.execute(
                    "UPDATE item SET size=?1,mtime_ns=?2,hash=?3,content_rev=content_rev+1,dev=?4,ino=?5 WHERE id=?6",
                    params![size, mtime_ns(md), hash, dev, ino, c.id],
                )?;
                if let Some(v) = &it.version_rel {
                    Self::record_version(tx, it.space, c, v, &actor)?;
                }
                (c.id, "content")
            }
            None => {
                tx.execute(
                    "INSERT INTO item(uid,space,parent,name,name_key,search_key,is_dir,size,mtime_ns,hash,dev,ino,conflict_of) VALUES(?1,?2,?3,?4,?5,?12,0,?6,?7,?8,?9,?10,?11)",
                    params![
                        new_uid().as_slice(),
                        it.space,
                        parent,
                        name,
                        name_key(name),
                        size,
                        mtime_ns(md),
                        hash,
                        dev,
                        ino,
                        it.item2,
                        search_key(name)
                    ],
                )?;
                (tx.last_insert_rowid(), "create")
            }
        };
        let m = Self::get_in(tx, id)?.ok_or(Error::NotFound)?;
        Self::journal(tx, &m, op, &actor, &[parent])?;
        if self.cfg.auto_jobs
            && let Some(h) = &hash
        {
            crate::jobs::enqueue_in(tx, m.id, "dedup", h)?;
        }
        Self::record_op(tx, it, "put", &m)?;
        it.drop_row(tx)?;
        #[cfg(test)]
        self.fault_hit(Point::Finalize)?;
        Ok(m)
    }

    pub(crate) fn finalize_mkdir(
        &self,
        tx: &Connection,
        it: &Intent,
        parent: i64,
        name: &str,
        md: &std::fs::Metadata,
    ) -> Result<Meta> {
        let (dev, ino) = dev_ino(md);
        tx.execute(
            "INSERT INTO item(uid,space,parent,name,name_key,search_key,is_dir,mtime_ns,dev,ino) VALUES(?1,?2,?3,?4,?5,?9,1,?6,?7,?8)",
            params![new_uid().as_slice(), it.space, parent, name, name_key(name), mtime_ns(md), dev, ino, search_key(name)],
        )?;
        let m = Self::get_in(tx, tx.last_insert_rowid())?.ok_or(Error::NotFound)?;
        Self::journal(tx, &m, "create", &it.actor(), &[parent, m.id])?;
        Self::record_op(tx, it, "mkdir", &m)?;
        it.drop_row(tx)?;
        #[cfg(test)]
        self.fault_hit(Point::Finalize)?;
        Ok(m)
    }

    pub(crate) fn finalize_delete(&self, tx: &Connection, it: &Intent, cur: &Meta) -> Result<()> {
        let trash_rel = it.trash_rel.clone().unwrap_or_default();
        let size: i64 = if cur.is_dir {
            tx.query_row(
                "WITH RECURSIVE sub(id) AS (SELECT ?1 UNION ALL SELECT item.id FROM item JOIN sub ON item.parent=sub.id WHERE item.deleted=0)
                 SELECT COALESCE(SUM(size),0) FROM item WHERE id IN (SELECT id FROM sub)",
                [cur.id],
                |r| r.get(0),
            )?
        } else {
            i64::try_from(cur.size).unwrap_or(i64::MAX)
        };
        tx.execute(
            "INSERT INTO trash(space,item,orig_path,rel,size,is_dir,ts) VALUES(?1,?2,?3,?4,?5,?6,?7)",
            params![it.space, cur.id, it.p1, trash_rel, size, i64::from(cur.is_dir), now_secs()],
        )?;
        let tid = tx.last_insert_rowid();
        // a deleted folder takes its folder grants with it: a restore must not bring back what the owner may have removed
        Self::drop_folder_grants_under(tx, cur.id)?;
        tx.execute(
            "WITH RECURSIVE sub(id) AS (SELECT ?1 UNION ALL SELECT item.id FROM item JOIN sub ON item.parent=sub.id WHERE item.deleted=0)
             UPDATE item SET deleted=?2 WHERE id IN (SELECT id FROM sub)",
            params![cur.id, tid],
        )?;
        // the journal row reads the item, which is now "deleted": built from `cur`
        Self::journal(tx, cur, "delete", &it.actor(), &[cur.parent])?;
        Self::record_op(tx, it, "delete", cur)?;
        it.drop_row(tx)?;
        #[cfg(test)]
        self.fault_hit(Point::Finalize)?;
        Ok(())
    }

    /// `target`: the item that stood at the destination, when `replace` removed it.
    pub(crate) fn finalize_move(
        &self,
        tx: &Connection,
        it: &Intent,
        cur: &Meta,
        target: Option<&Meta>,
        to_parent: i64,
        to_name: &str,
    ) -> Result<Meta> {
        let actor = it.actor();
        let to_path = it.p2.clone().unwrap_or_default();
        if let Some(t) = target {
            if let Some(v) = &it.version_rel {
                Self::record_version(tx, it.space, t, v, &actor)?;
                tx.execute("UPDATE item SET deleted=-1 WHERE id=?1", [t.id])?;
            }
            if let Some(trel) = &it.trash_rel {
                tx.execute(
                    "INSERT INTO trash(space,item,orig_path,rel,size,is_dir,ts) VALUES(?1,?2,?3,?4,?5,?6,?7)",
                    params![
                        it.space,
                        t.id,
                        to_path,
                        trel,
                        i64::try_from(t.size).unwrap_or(0),
                        i64::from(t.is_dir),
                        now_secs()
                    ],
                )?;
                let tid = tx.last_insert_rowid();
                Self::drop_folder_grants_under(tx, t.id)?;
                tx.execute(
                    "WITH RECURSIVE sub(id) AS (SELECT ?1 UNION ALL SELECT item.id FROM item JOIN sub ON item.parent=sub.id WHERE item.deleted=0)
                     UPDATE item SET deleted=?2 WHERE id IN (SELECT id FROM sub)",
                    params![t.id, tid],
                )?;
            }
            Self::journal(tx, t, "delete", &actor, &[])?;
        }
        tx.execute(
            "UPDATE item SET parent=?1,name=?2,name_key=?3,search_key=?5,place_rev=place_rev+1 WHERE id=?4",
            params![to_parent, to_name, name_key(to_name), cur.id, search_key(to_name)],
        )?;
        let m = Self::get_in(tx, cur.id)?.ok_or(Error::NotFound)?;
        Self::journal_from(
            tx,
            &m,
            "move",
            &actor,
            &[to_parent, cur.parent],
            Some(cur.parent),
        )?;
        Self::record_op(tx, it, "move", &m)?;
        it.drop_row(tx)?;
        #[cfg(test)]
        self.fault_hit(Point::Finalize)?;
        Ok(m)
    }

    pub(crate) fn finalize_restore(&self, tx: &Connection, it: &Intent) -> Result<Meta> {
        let (Some(item), Some(trash_id)) = (it.item, it.item2) else {
            return Err(Error::Other("restore intent without item".into()));
        };
        tx.execute("UPDATE item SET deleted=0 WHERE deleted=?1", [trash_id])?;
        tx.execute("DELETE FROM trash WHERE id=?1", [trash_id])?;
        let m: Meta = tx.query_row(
            &format!("SELECT {ITEM_COLS} FROM item WHERE id=?1"),
            [item],
            row_meta,
        )?;
        Self::journal(tx, &m, "restore", &it.actor(), &[m.parent])?;
        Self::record_op(tx, it, "restore", &m)?;
        it.drop_row(tx)?;
        #[cfg(test)]
        self.fault_hit(Point::Finalize)?;
        Ok(m)
    }

    // ---- the decision procedure ---------------------------------------------------------------

    /// Decide what became of an intent and make the index and the tree agree, idempotently.
    /// Every step is safe to repeat after a crash in the middle of it.
    pub(crate) fn resolve_intent(&self, conn: &mut Connection, it: &Intent) -> Result<Resolution> {
        let Some(space) = self.space_by_id(it.space) else {
            it.drop_row(conn)?;
            return Ok(Resolution::Back);
        };
        let rel = rel_of(&it.p1);
        let meta = self.meta_dir(&space.volume).ok_or(Error::NotFound)?;
        let src = self.phys(&space, &rel).ok_or(Error::InvalidName)?;
        match it.op.as_str() {
            "put" => self.resolve_put(conn, it, &space, &rel, &src, &meta),
            "mkdir" => {
                let (name, parent_rel) = rel.split_last().ok_or(Error::NotFound)?;
                if !src.is_dir() {
                    it.drop_row(conn)?;
                    return Ok(Resolution::Back);
                }
                let parent = Self::lookup_in(conn, space.id, parent_rel)?.filter(|m| m.is_dir);
                let Some(parent) = parent else {
                    return self.anomaly(
                        conn,
                        it,
                        "intent_unresolved",
                        None,
                        "parent of a new folder is gone",
                    );
                };
                let md = std::fs::metadata(&src)?;
                let tx = conn.transaction()?;
                self.finalize_mkdir(&tx, it, parent.id, name, &md)?;
                tx.commit()?;
                Ok(Resolution::Forward)
            }
            "delete" => {
                let Some(trel) = &it.trash_rel else {
                    it.drop_row(conn)?;
                    return Ok(Resolution::Back);
                };
                let dst = meta.join("trash").join(trel);
                let cur = it.item.and_then(|i| Self::get_in(conn, i).ok().flatten());
                match (src.exists(), dst.exists(), cur) {
                    (true, false, _) => {
                        it.drop_row(conn)?;
                        Ok(Resolution::Back)
                    }
                    (false, true, Some(cur)) => {
                        let tx = conn.transaction()?;
                        self.finalize_delete(&tx, it, &cur)?;
                        tx.commit()?;
                        Ok(Resolution::Forward)
                    }
                    _ => self.anomaly(
                        conn,
                        it,
                        "intent_unresolved",
                        None,
                        "delete: the tree matches neither state",
                    ),
                }
            }
            "move" => self.resolve_move(conn, it, &space, &src, &meta),
            "restore" => {
                let Some(trel) = &it.trash_rel else {
                    it.drop_row(conn)?;
                    return Ok(Resolution::Back);
                };
                let from = meta.join("trash").join(trel);
                match (from.exists(), src.exists()) {
                    (true, _) => {
                        it.drop_row(conn)?;
                        Ok(Resolution::Back)
                    }
                    (false, true) => {
                        let tx = conn.transaction()?;
                        self.finalize_restore(&tx, it)?;
                        tx.commit()?;
                        Ok(Resolution::Forward)
                    }
                    _ => self.anomaly(
                        conn,
                        it,
                        "intent_unresolved",
                        None,
                        "restore: the tree matches neither state",
                    ),
                }
            }
            _ => {
                it.drop_row(conn)?;
                Ok(Resolution::Back)
            }
        }
    }

    fn anomaly(
        &self,
        conn: &Connection,
        it: &Intent,
        kind: &str,
        found: Option<&[u8]>,
        detail: &str,
    ) -> Result<Resolution> {
        Self::record_anomaly(
            conn,
            &Anomaly {
                space: it.space,
                kind,
                path: &it.p1,
                item: it.item,
                expected: it.new_hash.as_deref().or(it.old_hash.as_deref()),
                found,
                detail,
            },
        )?;
        it.drop_row(conn)?;
        Ok(Resolution::Anomaly(detail.to_owned()))
    }

    fn resolve_put(
        &self,
        conn: &mut Connection,
        it: &Intent,
        space: &SpaceInfo,
        rel: &[String],
        dest: &Path,
        meta: &Path,
    ) -> Result<Resolution> {
        let staged = it.staged.as_deref().map(PathBuf::from);
        if staged.as_ref().is_some_and(|s| s.exists()) {
            // the rename never happened: the tree is as it was. Undo what the intent prepared.
            if let Some(s) = &staged {
                remove_quiet(s);
            }
            if let Some(v) = &it.version_rel {
                remove_quiet(&meta.join("versions").join(v));
            }
            it.drop_row(conn)?;
            return Ok(Resolution::Back);
        }
        let live = hash_file(dest).ok();
        match live {
            Some((h, _)) if Some(&h) == it.new_hash.as_ref() => {
                let (name, parent_rel) = rel.split_last().ok_or(Error::NotFound)?;
                let parent = Self::lookup_in(conn, space.id, parent_rel)?.filter(|m| m.is_dir);
                let Some(parent) = parent else {
                    return self.anomaly(
                        conn,
                        it,
                        "intent_unresolved",
                        Some(&h),
                        "put: the parent folder is gone",
                    );
                };
                let cur = match it.item {
                    Some(i) => Self::get_in(conn, i)?,
                    None => None,
                };
                let md = std::fs::metadata(dest)?;
                let it2 = {
                    // keep the version row only if the copy really exists
                    let mut x = it.clone();
                    if x.version_rel
                        .as_ref()
                        .is_some_and(|v| !meta.join("versions").join(v).exists())
                    {
                        x.version_rel = None;
                    }
                    x
                };
                let tx = conn.transaction()?;
                self.finalize_put(&tx, &it2, parent.id, name, cur.as_ref(), &md)?;
                tx.commit()?;
                Ok(Resolution::Forward)
            }
            other => {
                let found = other.map(|(h, _)| h);
                self.anomaly(
                    conn,
                    it,
                    "intent_unresolved",
                    found.as_deref(),
                    "put: the live file has neither the old nor the new content (written outside ERI Files?)",
                )
            }
        }
    }

    fn resolve_move(
        &self,
        conn: &mut Connection,
        it: &Intent,
        space: &SpaceInfo,
        src: &Path,
        meta: &Path,
    ) -> Result<Resolution> {
        let to = rel_of(it.p2.as_deref().unwrap_or(""));
        let dst = self.phys(space, &to).ok_or(Error::InvalidName)?;
        let (to_name, to_parent_rel) = to.split_last().ok_or(Error::NotFound)?;
        let cur = it.item.and_then(|i| Self::get_in(conn, i).ok().flatten());
        let target = it
            .item2
            .filter(|t| Some(*t) != it.item)
            .and_then(|i| Self::get_in(conn, i).ok().flatten());
        let trash = it.trash_rel.as_ref().map(|t| meta.join("trash").join(t));
        let Some(cur) = cur else {
            it.drop_row(conn)?;
            return Ok(Resolution::Back);
        };
        let moved = !src.exists() && dst.exists();
        let not_moved = src.exists();
        // a folder replace parks the old target in the trash first: undo that on the way back
        if not_moved
            && let Some(t) = &trash
            && t.exists()
            && !dst.exists()
        {
            fsops::rename_beneath(None, t, Some(&space.root), &dst, true)?;
        }
        if moved {
            let parent = Self::lookup_in(conn, space.id, to_parent_rel)?.filter(|m| m.is_dir);
            let Some(parent) = parent else {
                return self.anomaly(
                    conn,
                    it,
                    "intent_unresolved",
                    None,
                    "move: the destination folder is gone",
                );
            };
            let tx = conn.transaction()?;
            self.finalize_move(&tx, it, &cur, target.as_ref(), parent.id, to_name)?;
            tx.commit()?;
            return Ok(Resolution::Forward);
        }
        if not_moved {
            if let Some(v) = &it.version_rel {
                remove_quiet(&meta.join("versions").join(v));
            }
            it.drop_row(conn)?;
            return Ok(Resolution::Back);
        }
        self.anomaly(
            conn,
            it,
            "intent_unresolved",
            None,
            "move: neither the source nor the destination exists",
        )
    }

    /// Start-up (before the server listens): decide every unfinished intent. Returns the count.
    /// Also removes staging files nobody refers to.
    pub(crate) fn recover_intents(&self) -> Result<(usize, Vec<Intent>)> {
        let all = {
            let c = self.writer()?;
            Intent::load_all(&c)?
        };
        let mut legacy = Vec::new();
        let mut n = 0;
        for it in all {
            if !it.is_durable_style() {
                legacy.push(it);
                continue;
            }
            let mut c = self.writer()?;
            self.resolve_intent(&mut c, &it)?;
            n += 1;
        }
        Ok((n, legacy))
    }
}
