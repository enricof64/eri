// SPDX-License-Identifier: MPL-2.0
//! Maintenance: version retention, trash purge, the daily snapshot, `export`, `verify`, `rebuild`.
//!
//! Everything here is recoverable by construction: the tree is the truth for bytes, the snapshot
//! (`VACUUM INTO`, a plain SQLite file) and the JSONL export hold the one thing the tree cannot give
//! back, the document metadata.

use crate::fsops::reflink_or_copy;
use crate::intent::OpCtx;
use crate::model::{Actor, Error, Result, SpaceInfo, hex};
use crate::scan::{ScanOpts, ScanReport};
use crate::store::{Store, StoreConfig, hash_file};
use crate::time::{civil_from_days, date, now_secs, stamp};
use rusqlite::{Connection, OptionalExtension, params};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::io::Write as _;
use std::path::{Path, PathBuf};

/// Which versions to keep: the newest 10, then the newest of each day for 30 days, then the newest
/// of each week for 12 months. `(id, ts)` in any order; returns the ids to KEEP.
pub fn retention_keep(versions: &[(i64, i64)], now: i64) -> HashSet<i64> {
    let mut v: Vec<(i64, i64)> = versions.to_vec();
    v.sort_by_key(|x| std::cmp::Reverse((x.1, x.0)));
    let mut keep = HashSet::new();
    for (id, _) in v.iter().take(10) {
        keep.insert(*id);
    }
    let mut days: HashSet<i64> = HashSet::new();
    let mut weeks: HashSet<i64> = HashSet::new();
    for (id, ts) in &v {
        let age = now - ts;
        let day = ts.div_euclid(86_400);
        let week = (ts.div_euclid(86_400) + 3).div_euclid(7);
        if age <= 30 * 86_400 && days.insert(day) {
            keep.insert(*id);
        }
        if age <= 366 * 86_400 && weeks.insert(week) {
            keep.insert(*id);
        }
    }
    keep
}

/// The bytes of a lower-case hex string (a cached text is named after its content hash).
fn unhex(s: &str) -> Option<Vec<u8>> {
    if s.is_empty() || !s.len().is_multiple_of(2) || !s.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).ok())
        .collect()
}

/// How long the versions of a DELETED item (in the trash) stay: the trash's own 30 days. After a purge none stay at all.
pub const DELETED_VERSION_DAYS: i64 = 30;

/// `retention_keep` for the versions of an item that is in the trash: the newest 10 are kept ONLY while they are younger than
/// `DELETED_VERSION_DAYS` (a deleted file does not keep ten old versions for ever).
pub fn retention_keep_deleted(versions: &[(i64, i64)], now: i64) -> HashSet<i64> {
    let ts: HashMap<i64, i64> = versions.iter().copied().collect();
    retention_keep(versions, now)
        .into_iter()
        .filter(|id| now - ts.get(id).copied().unwrap_or(0) <= DELETED_VERSION_DAYS * 86_400)
        .collect()
}

/// How long operation results are kept (`purge_op_results`), in days. Reported by the lookup so a
/// client knows how far back "unknown" can be trusted.
pub const OP_RESULT_DAYS: i64 = 30;

/// What the server stored about one applied operation (spec 0994).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct OpRecord {
    pub op_id: String,
    pub kind: String,
    /// The item's public id.
    pub item: String,
    pub content_rev: i64,
    pub place_rev: i64,
    /// Hex BLAKE3 of the content the operation left (null for folders, deletes of folders and rows
    /// written before the field existed).
    pub hash: Option<String>,
    /// The item has been deleted since (trash, purged, or replaced).
    pub deleted: bool,
    pub ts: i64,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum OpLookup {
    Applied(OpRecord),
    /// No record. `floor_ts`: results stored before this time are gone or were never carried over,
    /// so for an operation SENT before it the answer means "unknown", not "not applied".
    Unknown {
        floor_ts: i64,
        epoch: i64,
    },
}

#[derive(Debug, Default, Clone)]
pub struct PruneReport {
    pub versions_removed: u64,
    pub version_bytes: u64,
    pub trash_removed: u64,
    pub trash_bytes: u64,
    pub journal_compacted: u64,
}

#[derive(Debug, Default, Clone)]
pub struct ExportReport {
    pub files: u64,
    pub dirs: u64,
    pub bytes: u64,
    pub mismatches: Vec<String>,
}

#[derive(Debug, Default, Clone)]
pub struct VerifyReport {
    pub checked: u64,
    pub ok: u64,
    pub changed: Vec<String>,
    pub missing: Vec<String>,
}

/// What a purge of trash entries on request did.
#[derive(Debug, Default, Clone)]
pub struct TrashPurge {
    pub removed: u64,
    pub bytes: u64,
    /// The stored result of an earlier call with the same operation id.
    pub replayed: bool,
}

#[derive(Debug, Default, Clone)]
pub struct RebuildReport {
    pub spaces: u64,
    pub scan: ScanReport,
    pub ids_reused: u64,
    pub docs_restored: u64,
    pub old_db: Option<PathBuf>,
}

impl Store {
    pub fn prune_versions(&self, space: &SpaceInfo) -> Result<PruneReport> {
        let mut rep = PruneReport::default();
        // (version id, item, ts, rel, size, item.deleted). A version whose item row is gone is treated as live (as before).
        let rows: Vec<(i64, i64, i64, String, i64, i64)> = self.read(|c| {
            let mut st = c.prepare(
                "SELECT v.id,v.item,v.ts,v.rel,v.size,COALESCE(i.deleted,0) FROM version v LEFT JOIN item i ON i.id=v.item WHERE v.space=?1",
            )?;
            let v = st
                .query_map([space.id], |r| {
                    Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })?;
        let mut by_item: HashMap<i64, (i64, Vec<(i64, i64)>)> = HashMap::new();
        for (id, item, ts, _, _, deleted) in &rows {
            by_item
                .entry(*item)
                .or_insert((*deleted, Vec::new()))
                .1
                .push((*id, *ts));
        }
        let info: HashMap<i64, (&String, i64)> = rows
            .iter()
            .map(|(id, _, _, rel, size, _)| (*id, (rel, *size)))
            .collect();
        let meta = self.meta_dir(&space.volume).ok_or(Error::NotFound)?;
        let now = now_secs();
        for (deleted, vs) in by_item.values() {
            let keep = match *deleted {
                0 => retention_keep(vs, now),
                // purged for good (`-2`): nothing of it stays
                -2 => HashSet::new(),
                // in the trash: only what is younger than the trash itself
                _ => retention_keep_deleted(vs, now),
            };
            for (id, _) in vs {
                if keep.contains(id) {
                    continue;
                }
                let (rel, size) = info[id];
                let p = meta.join("versions").join(rel);
                let _ = fs::remove_file(&p);
                prune_empty_parents(&p, &meta.join("versions"));
                let c = self.writer()?;
                c.execute("DELETE FROM version WHERE id=?1", [id])?;
                rep.versions_removed += 1;
                rep.version_bytes += u64::try_from(size).unwrap_or(0);
            }
        }
        self.sweep_text_cache(&space.volume)?;
        Ok(rep)
    }

    /// The versions of the items a trash entry held, removed from the index (the files are returned for `finish_purge`), plus the content
    /// hashes those items had. Runs inside the caller's transaction, before the items are marked gone.
    fn purge_leftovers(c: &Connection, trash_id: i64) -> Result<(Vec<String>, Vec<Vec<u8>>)> {
        let rels = {
            let mut st = c.prepare(
                "SELECT rel FROM version WHERE item IN (SELECT id FROM item WHERE deleted=?1)",
            )?;
            st.query_map([trash_id], |r| r.get::<_, String>(0))?
                .collect::<std::result::Result<Vec<_>, _>>()?
        };
        let hashes = {
            let mut st =
                c.prepare("SELECT DISTINCT hash FROM item WHERE deleted=?1 AND hash IS NOT NULL")?;
            st.query_map([trash_id], |r| r.get::<_, Vec<u8>>(0))?
                .collect::<std::result::Result<Vec<_>, _>>()?
        };
        c.execute(
            "DELETE FROM version WHERE item IN (SELECT id FROM item WHERE deleted=?1)",
            [trash_id],
        )?;
        Ok((rels, hashes))
    }

    /// After a purge committed: remove the version files, and the cached text of every content hash that no item (live or in the
    /// trash) uses any more. A file that is still a live item's content never loses a byte here.
    fn finish_purge(&self, space: &SpaceInfo, rels: &[String], hashes: &[Vec<u8>]) {
        let Some(meta) = self.meta_dir(&space.volume) else {
            return;
        };
        let vroot = meta.join("versions");
        for rel in rels {
            if Path::new(rel)
                .components()
                .any(|c| !matches!(c, std::path::Component::Normal(_)))
            {
                continue;
            }
            let p = vroot.join(rel);
            let _ = fs::remove_file(&p);
            prune_empty_parents(&p, &vroot);
        }
        if hashes.is_empty() {
            return;
        }
        let Ok(used) = self.hashes_in_use() else {
            return;
        };
        for h in hashes.iter().filter(|h| !used.contains(*h)) {
            self.drop_text(&space.volume, h);
        }
    }

    /// Content hashes of every item that still exists (live or in the trash). Tombstones (`deleted = -2`) do not count.
    fn hashes_in_use(&self) -> Result<HashSet<Vec<u8>>> {
        self.read(|c| {
            let mut st =
                c.prepare("SELECT DISTINCT hash FROM item WHERE deleted>=0 AND hash IS NOT NULL")?;
            Ok(st
                .query_map([], |r| r.get::<_, Vec<u8>>(0))?
                .collect::<std::result::Result<HashSet<_>, _>>()?)
        })
    }

    /// Remove one cached extraction: the file under `.eri/text` and its `text_cache` row.
    fn drop_text(&self, volume: &str, hash: &[u8]) {
        if let Some(p) = self.text_path(volume, hash) {
            let _ = fs::remove_file(p);
        }
        if let Ok(c) = self.writer() {
            let _ = c.execute("DELETE FROM text_cache WHERE hash=?1", [hash]);
        }
    }

    /// Nightly: cached text whose content no item uses any more (the leftover of a purge made before this existed, or of a crash
    /// between the purge and the removal). Only files named like a content hash are touched.
    pub fn sweep_text_cache(&self, volume: &str) -> Result<u64> {
        let Some(meta) = self.meta_dir(volume) else {
            return Ok(0);
        };
        let Ok(rd) = fs::read_dir(meta.join("text")) else {
            return Ok(0);
        };
        let used = self.hashes_in_use()?;
        let mut n = 0;
        for e in rd.flatten() {
            let name = e.file_name().to_string_lossy().into_owned();
            let Some(stem) = name.strip_suffix(".txt") else {
                continue;
            };
            let Some(h) = unhex(stem) else { continue };
            if !used.contains(&h) {
                self.drop_text(volume, &h);
                n += 1;
            }
        }
        Ok(n)
    }

    /// Remove trash older than `trash_days` (`0` = everything): files first, then rows.
    pub fn purge_trash(&self, space: &SpaceInfo, older_than_days: i64) -> Result<PruneReport> {
        let mut rep = PruneReport::default();
        let cutoff = now_secs() - older_than_days * 86_400;
        let rows: Vec<(i64, String, i64)> = self.read(|c| {
            let mut st = c.prepare("SELECT id,rel,size FROM trash WHERE space=?1 AND ts<=?2")?;
            let v = st
                .query_map(params![space.id, cutoff], |r| {
                    Ok((r.get(0)?, r.get(1)?, r.get(2)?))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })?;
        let meta = self.meta_dir(&space.volume).ok_or(Error::NotFound)?;
        for (id, rel, size) in rows {
            let p = meta.join("trash").join(&rel);
            if p.is_dir() {
                let _ = fs::remove_dir_all(&p);
            } else {
                let _ = fs::remove_file(&p);
            }
            prune_empty_parents(&p, &meta.join("trash"));
            let (rels, hashes) = {
                let c = self.writer()?;
                let left = Self::purge_leftovers(&c, id)?;
                c.execute("DELETE FROM item WHERE deleted=?1", [id])?;
                c.execute("DELETE FROM trash WHERE id=?1", [id])?;
                left
            };
            self.finish_purge(space, &rels, &hashes);
            rep.trash_removed += 1;
            rep.trash_bytes += u64::try_from(size).unwrap_or(0);
        }
        Ok(rep)
    }

    /// The stored result of a purge with this operation id, if any (`OpIdReused` when the id was used for another request).
    pub fn purge_replay(&self, space: &SpaceInfo, op: &OpCtx) -> Result<Option<TrashPurge>> {
        let conn = self.writer()?;
        Self::purge_replay_in(&conn, space.id, op)
    }

    fn purge_replay_in(conn: &Connection, space: i64, op: &OpCtx) -> Result<Option<TrashPurge>> {
        let row: Option<(String, String)> = conn
            .query_row(
                "SELECT fingerprint,result FROM op_result WHERE space=?1 AND op_id=?2",
                params![space, op.id],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?;
        let Some((fp, result)) = row else {
            return Ok(None);
        };
        if fp != op.fingerprint {
            return Err(Error::OpIdReused);
        }
        let v: serde_json::Value = serde_json::from_str(&result).unwrap_or_default();
        Ok(Some(TrashPurge {
            removed: v["removed"].as_u64().unwrap_or(0),
            bytes: v["bytes"].as_u64().unwrap_or(0),
            replayed: true,
        }))
    }

    /// Delete trash entries for good, on the person's request (the nightly `purge_trash` is the age-based sibling).
    ///
    /// * Rows first, in ONE transaction with the operation result: the trash row goes, the items it held become `deleted = -2` ("gone
    ///   from the tree, nothing in the trash") and KEEP their uid and hash. A client that is behind therefore still reads the delete
    ///   in the feed, and `reconcile` still finds the hash as deletion evidence, so a stale copy is quarantined and not brought back.
    ///   Only then are the files removed: a crash in between leaves an orphan file in `.eri/trash` (never a row that points at nothing).
    /// * Only the entry's own files go: versions live in their own files (reflinks with their own inode), so a version of a live item
    ///   never loses a byte. The versions of the purged items go with them, and so does the cached text of a content hash no other item uses.
    /// * `strict` (one entry asked by id): an unknown id is `NotFound`. Otherwise ids that are gone are skipped.
    /// * With `op`, a retry returns the stored result (`replayed`); the same id for another request is `OpIdReused`.
    pub fn purge_trash_entries(
        &self,
        space: &SpaceInfo,
        ids: &[i64],
        strict: bool,
        op: Option<&OpCtx>,
    ) -> Result<TrashPurge> {
        let mut conn = self.writer()?;
        let kind = if strict { "purge_trash" } else { "empty_trash" };
        if let Some(op) = op
            && let Some(r) = Self::purge_replay_in(&conn, space.id, op)?
        {
            return Ok(r);
        }
        let mut out = TrashPurge::default();
        let mut files: Vec<String> = Vec::new();
        let (mut version_files, mut hashes): (Vec<String>, Vec<Vec<u8>>) = (Vec::new(), Vec::new());
        let tx = conn.transaction()?;
        for id in ids {
            let row: Option<(String, i64)> = tx
                .query_row(
                    "SELECT rel,size FROM trash WHERE id=?1 AND space=?2",
                    params![id, space.id],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )
                .optional()?;
            let Some((rel, size)) = row else {
                if strict {
                    return Err(Error::NotFound);
                }
                continue;
            };
            tx.execute(
                "DELETE FROM file_lock WHERE item IN (SELECT id FROM item WHERE deleted=?1)",
                [id],
            )?;
            // "delete for good" takes the old versions of those items with it (rows now, files after the commit)
            let (r, h) = Self::purge_leftovers(&tx, *id)?;
            version_files.extend(r);
            hashes.extend(h);
            tx.execute("UPDATE item SET deleted=-2 WHERE deleted=?1", [id])?;
            tx.execute("DELETE FROM trash WHERE id=?1", [id])?;
            out.removed += 1;
            out.bytes += u64::try_from(size).unwrap_or(0);
            files.push(rel);
        }
        if let Some(op) = op {
            tx.execute(
                "INSERT OR REPLACE INTO op_result(space,op_id,fingerprint,kind,item,result,ts) VALUES(?1,?2,?3,?4,NULL,?5,?6)",
                params![
                    space.id,
                    op.id,
                    op.fingerprint,
                    kind,
                    format!("{{\"removed\":{},\"bytes\":{}}}", out.removed, out.bytes),
                    now_secs()
                ],
            )?;
        }
        tx.commit()?;
        drop(conn);
        self.finish_purge(space, &version_files, &hashes);
        if let Some(meta) = self.meta_dir(&space.volume) {
            let root = meta.join("trash");
            for rel in files {
                // a path that is not plain names (`..`, absolute) is never followed out of the trash
                if Path::new(&rel)
                    .components()
                    .any(|c| !matches!(c, std::path::Component::Normal(_)))
                {
                    continue;
                }
                let p = root.join(&rel);
                if p.is_dir() {
                    let _ = fs::remove_dir_all(&p);
                } else {
                    let _ = fs::remove_file(&p);
                }
                prune_empty_parents(&p, &root);
            }
        }
        Ok(out)
    }

    /// Forget journal entries older than `days` and push the horizon: a client behind it resyncs.
    pub fn compact_journal(&self, space: &SpaceInfo, days: i64) -> Result<u64> {
        let cutoff = now_secs() - days * 86_400;
        let c = self.writer()?;
        let maxseq: Option<i64> = c.query_row(
            "SELECT MAX(seq) FROM journal WHERE space=?1 AND ts<=?2",
            params![space.id, cutoff],
            |r| r.get(0),
        )?;
        let Some(maxseq) = maxseq else { return Ok(0) };
        let n = c.execute(
            "DELETE FROM journal WHERE space=?1 AND seq<=?2",
            params![space.id, maxseq],
        )?;
        c.execute(
            "UPDATE space SET journal_floor=MAX(journal_floor,?1) WHERE id=?2",
            params![maxseq, space.id],
        )?;
        Ok(n as u64)
    }

    /// Forget operation results older than `days`: a client retries within minutes, and an id
    /// older than the journal's own memory means nothing. Returns how many rows went.
    ///
    /// The cutoff is remembered (`meta.op_result_floor`, in the same transaction): a lookup that
    /// finds nothing can then say "older than what is kept", which is NOT "never applied"
    /// (spec 0994). The floor only moves forward.
    pub fn purge_op_results(&self, days: i64) -> Result<u64> {
        let cutoff = now_secs() - days * 86_400;
        let mut c = self.writer()?;
        let tx = c.transaction()?;
        let n = tx.execute("DELETE FROM op_result WHERE ts<=?1", [cutoff])?;
        Self::raise_op_floor(&tx, cutoff)?;
        tx.commit()?;
        Ok(n as u64)
    }

    /// Everything stored before `ts` is gone or was never carried over (a rebuild keeps no results).
    pub(crate) fn raise_op_floor(c: &Connection, ts: i64) -> Result<()> {
        c.execute(
            "INSERT INTO meta(k,v) VALUES('op_result_floor',?1)
             ON CONFLICT(k) DO UPDATE SET v=MAX(CAST(v AS INTEGER),CAST(excluded.v AS INTEGER))",
            [ts.to_string()],
        )?;
        Ok(())
    }

    /// Was the operation with this id applied? Reads only (spec 0994). `op_id` is compared lower
    /// case; the lookup is per space.
    /// The answer for an operation that is not on record, with the retention floor and the epoch.
    pub fn op_unknown(&self, space: i64) -> Result<OpLookup> {
        self.read(|c| Self::op_unknown_in(c, space))
    }

    fn op_unknown_in(c: &Connection, space: i64) -> Result<OpLookup> {
        let floor: i64 = c
            .query_row(
                "SELECT CAST(v AS INTEGER) FROM meta WHERE k='op_result_floor'",
                [],
                |r| r.get(0),
            )
            .optional()?
            .unwrap_or(0);
        let epoch: i64 = c
            .query_row("SELECT epoch FROM space WHERE id=?1", [space], |r| r.get(0))
            .optional()?
            .unwrap_or(0);
        Ok(OpLookup::Unknown {
            floor_ts: floor,
            epoch,
        })
    }

    pub fn op_lookup(&self, space: i64, op_id: &str) -> Result<OpLookup> {
        let op_id = op_id.to_ascii_lowercase();
        self.read(|c| {
            let row: Option<(String, Option<i64>, String, i64)> = c
                .query_row(
                    "SELECT kind,item,result,ts FROM op_result WHERE space=?1 AND op_id=?2",
                    params![space, op_id],
                    |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
                )
                .optional()?;
            let Some((kind, item, result, ts)) = row else {
                // the floor is read AFTER the miss: it moves in the same transaction as the delete and
                // never goes back, so what is read here is at least as new as the miss
                return Self::op_unknown_in(c, space);
            };
            let v: serde_json::Value = serde_json::from_str(&result).unwrap_or_default();
            // the item row is gone after a purge of the trash: that is "deleted" too
            let live: bool = match item {
                Some(id) => c
                    .query_row("SELECT deleted=0 FROM item WHERE id=?1", [id], |r| r.get(0))
                    .optional()?
                    .unwrap_or(false),
                None => false,
            };
            Ok(OpLookup::Applied(OpRecord {
                op_id,
                kind,
                item: v["item"].as_str().unwrap_or_default().to_owned(),
                content_rev: v["content_rev"].as_i64().unwrap_or(0),
                place_rev: v["place_rev"].as_i64().unwrap_or(0),
                hash: v["hash"].as_str().map(str::to_owned),
                deleted: !live,
                ts,
            }))
        })
    }

    /// The daily snapshot: `meta-YYYYMMDD.sqlite` (a consistent copy of the index) and
    /// `docs-YYYYMMDD.jsonl` (path, hash and the document metadata) in the primary volume's
    /// `.eri/backup`. Keeps the last `keep` of each. Returns the snapshot path.
    pub fn snapshot(&self, keep: usize) -> Result<PathBuf> {
        let (_, vol) = self.volumes().into_iter().next().ok_or(Error::NotFound)?;
        let dir = vol.join(".eri").join("backup");
        fs::create_dir_all(&dir)?;
        let d = date(now_secs()).replace('-', "");
        let snap = dir.join(format!("meta-{d}.sqlite"));
        let _ = fs::remove_file(&snap);
        {
            let c = self.writer()?;
            c.execute("VACUUM INTO ?1", [snap.to_string_lossy().as_ref()])?;
        }
        let jl = dir.join(format!("docs-{d}.jsonl"));
        let tmp = dir.join(format!("docs-{d}.jsonl.part"));
        {
            let mut f = fs::File::create(&tmp)?;
            for line in self.docs_jsonl()? {
                writeln!(f, "{line}")?;
            }
            f.sync_all()?;
        }
        fs::rename(&tmp, &jl)?;
        for prefix in ["meta-", "docs-"] {
            let mut names: Vec<_> = fs::read_dir(&dir)?
                .flatten()
                .filter(|e| e.file_name().to_string_lossy().starts_with(prefix))
                .map(|e| e.path())
                .collect();
            names.sort();
            while names.len() > keep {
                let _ = fs::remove_file(names.remove(0));
            }
        }
        Ok(snap)
    }

    /// One JSON line per document with metadata: the part of the index the tree cannot restore.
    pub fn docs_jsonl(&self) -> Result<Vec<String>> {
        self.read(|c| {
            let mut st = c.prepare(
                "SELECT s.name, i.id, i.hash, d.doc_type, d.correspondent, d.title, d.doc_date, d.lang, d.amount,
                        d.currency, d.status, d.confidence, d.summary, d.source
                 FROM doc d JOIN item i ON i.id=d.item JOIN space s ON s.id=i.space WHERE i.deleted=0 ORDER BY i.id",
            )?;
            let rows = st
                .query_map([], |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, i64>(1)?,
                        r.get::<_, Option<Vec<u8>>>(2)?,
                        [
                            r.get::<_, Option<String>>(3)?,
                            r.get::<_, Option<String>>(4)?,
                            r.get::<_, Option<String>>(5)?,
                            r.get::<_, Option<String>>(6)?,
                            r.get::<_, Option<String>>(7)?,
                            r.get::<_, Option<String>>(8)?,
                            r.get::<_, Option<String>>(9)?,
                            r.get::<_, Option<String>>(10)?,
                            r.get::<_, Option<String>>(12)?,
                            r.get::<_, Option<String>>(13)?,
                        ],
                        r.get::<_, Option<f64>>(11)?,
                    ))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            let mut out = Vec::new();
            for (space, id, hash, f, conf) in rows {
                let path = Self::path_in(c, id)?.join("/");
                let tags: Vec<String> = {
                    let mut t = c.prepare("SELECT tag FROM item_tag WHERE item=?1 ORDER BY tag")?;
                    t.query_map([id], |r| r.get(0))?.collect::<std::result::Result<Vec<_>, _>>()?
                };
                let dl: Vec<(String, String, String, i64)> = {
                    let mut t = c.prepare("SELECT due,kind,description,done FROM deadline WHERE item=?1 ORDER BY due")?;
                    t.query_map([id], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?
                        .collect::<std::result::Result<Vec<_>, _>>()?
                };
                let v = serde_like(&space, &path, hash.as_deref(), &f, conf, &tags, &dl);
                out.push(v);
            }
            Ok(out)
        })
    }

    /// Copy a space's tree to an empty folder as plain files (reflink when possible), checking every
    /// file's hash on the way. The tree under `dest` is identical to the space by content.
    pub fn export_space(
        &self,
        space: &SpaceInfo,
        dest: &Path,
        sidecars: bool,
    ) -> Result<ExportReport> {
        if dest.exists() && fs::read_dir(dest)?.next().is_some() {
            return Err(Error::Other("export destination is not empty".into()));
        }
        fs::create_dir_all(dest)?;
        let mut rep = ExportReport::default();
        let mut stack = vec![(space.root_item, dest.to_path_buf())];
        while let Some((id, dir)) = stack.pop() {
            for m in self.children(id)? {
                let p = dir.join(&m.name);
                if m.is_dir {
                    fs::create_dir(&p)?;
                    rep.dirs += 1;
                    stack.push((m.id, p));
                    continue;
                }
                let src = self
                    .phys(space, &self.path_of(m.id)?)
                    .ok_or(Error::InvalidName)?;
                reflink_or_copy(&src, &p)?;
                let (h, n) = hash_file(&p)?;
                rep.files += 1;
                rep.bytes += n;
                if m.hash.as_deref().is_some_and(|d| d != h.as_slice()) {
                    rep.mismatches
                        .push(p.strip_prefix(dest).unwrap_or(&p).display().to_string());
                }
                if sidecars && let Some(line) = self.sidecar(m.id)? {
                    fs::write(dir.join(format!("{}.eri.json", m.name)), line)?;
                }
            }
        }
        Ok(rep)
    }

    fn sidecar(&self, item: i64) -> Result<Option<String>> {
        let lines = self.docs_jsonl()?;
        let Some(h) = self.get(item)?.and_then(|m| m.hash) else {
            return Ok(None);
        };
        let needle = format!("\"hash\":\"{}\"", hex(&h));
        Ok(lines.into_iter().find(|l| l.contains(&needle)))
    }

    /// Re-hash `fraction` of the live files (rotating by `round`) and compare with the index: the
    /// nightly scrub that finds bit rot and edits made behind our back.
    pub fn verify(&self, space: &SpaceInfo, fraction: f64, round: u64) -> Result<VerifyReport> {
        let denom = (1.0 / fraction.clamp(0.0001, 1.0)).round().max(1.0) as u64;
        let ids: Vec<(i64, Vec<u8>)> = self.read(|c| {
            let mut st = c.prepare(
                "SELECT id,hash FROM item WHERE space=?1 AND deleted=0 AND is_dir=0 AND hash IS NOT NULL ORDER BY id",
            )?;
            let v = st
                .query_map([space.id], |r| Ok((r.get(0)?, r.get(1)?)))?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })?;
        let mut rep = VerifyReport::default();
        for (id, hash) in ids {
            if u64::try_from(id).unwrap_or(0) % denom != round % denom {
                continue;
            }
            let path = self.path_of(id)?;
            let Some(p) = self.phys(space, &path) else {
                continue;
            };
            rep.checked += 1;
            match hash_file(&p) {
                Ok((h, _)) if h == hash => rep.ok += 1,
                Ok(_) => rep.changed.push(path.join("/")),
                Err(_) => rep.missing.push(path.join("/")),
            }
        }
        Ok(rep)
    }
}

fn prune_empty_parents(p: &Path, stop: &Path) {
    let mut cur = p.parent();
    while let Some(d) = cur {
        if d == stop || !d.starts_with(stop) || fs::remove_dir(d).is_err() {
            break;
        }
        cur = d.parent();
    }
}

fn serde_like(
    space: &str,
    path: &str,
    hash: Option<&[u8]>,
    f: &[Option<String>; 10],
    conf: Option<f64>,
    tags: &[String],
    dl: &[(String, String, String, i64)],
) -> String {
    fn q(s: &str) -> String {
        let mut o = String::from("\"");
        for ch in s.chars() {
            match ch {
                '"' => o.push_str("\\\""),
                '\\' => o.push_str("\\\\"),
                '\n' => o.push_str("\\n"),
                '\r' => o.push_str("\\r"),
                '\t' => o.push_str("\\t"),
                c if (c as u32) < 0x20 => o.push_str(&format!("\\u{:04x}", c as u32)),
                c => o.push(c),
            }
        }
        o.push('"');
        o
    }
    fn opt(v: &Option<String>) -> String {
        v.as_deref().map_or_else(|| "null".into(), q)
    }
    let names = [
        "doc_type",
        "correspondent",
        "title",
        "doc_date",
        "lang",
        "amount",
        "currency",
        "status",
        "summary",
        "source",
    ];
    let mut s = format!(
        "{{\"space\":{},\"path\":{},\"hash\":{}",
        q(space),
        q(path),
        hash.map_or_else(|| "null".into(), |h| format!("\"{}\"", hex(h)))
    );
    for (n, v) in names.iter().zip(f.iter()) {
        s.push_str(&format!(",\"{n}\":{}", opt(v)));
    }
    s.push_str(&format!(
        ",\"confidence\":{}",
        conf.map_or_else(|| "null".into(), |c| format!("{c}"))
    ));
    s.push_str(",\"tags\":[");
    s.push_str(&tags.iter().map(|t| q(t)).collect::<Vec<_>>().join(","));
    s.push_str("],\"deadlines\":[");
    s.push_str(
        &dl.iter()
            .map(|(due, kind, desc, done)| {
                format!(
                    "{{\"due\":{},\"kind\":{},\"description\":{},\"done\":{}}}",
                    q(due),
                    q(kind),
                    q(desc),
                    *done != 0
                )
            })
            .collect::<Vec<_>>()
            .join(","),
    );
    s.push_str("]}");
    s
}

/// `rebuild`: build a NEW index from the trees. The old file is kept next to it (`.old-<stamp>`);
/// the epoch goes up, so every client resyncs and reconciles by hash (it never infers a deletion).
/// Item ids and document metadata are carried over where path and hash still match.
pub fn rebuild(
    volumes: Vec<(String, PathBuf)>,
    cfg: StoreConfig,
) -> Result<(Store, RebuildReport)> {
    let primary = volumes
        .first()
        .ok_or_else(|| Error::Other("no volume".into()))?
        .1
        .clone();
    let db = primary.join(".eri").join("meta.sqlite");
    let mut rep = RebuildReport::default();
    // where the old definitions come from: the live file, else the newest snapshot
    let src = if db.exists()
        && Connection::open(&db)
            .and_then(|c| c.query_row("SELECT count(*) FROM space", [], |r| r.get::<_, i64>(0)))
            .is_ok()
    {
        Some(db.clone())
    } else {
        let bd = primary.join(".eri").join("backup");
        let mut v: Vec<PathBuf> = fs::read_dir(&bd)
            .map(|r| {
                r.flatten()
                    .map(|e| e.path())
                    .filter(|p| p.extension().is_some_and(|x| x == "sqlite"))
                    .collect()
            })
            .unwrap_or_default();
        v.sort();
        v.pop()
    };
    let mut keep_old: Option<PathBuf> = None;
    if db.exists() {
        let old = primary
            .join(".eri")
            .join(format!("meta.sqlite.old-{}", stamp(now_secs())));
        fs::rename(&db, &old)?;
        for ext in ["-wal", "-shm"] {
            let _ = fs::rename(
                format!("{}{ext}", db.display()),
                format!("{}{ext}", old.display()),
            );
        }
        keep_old = Some(old.clone());
        rep.old_db = Some(old);
    }
    let read_from = match (&keep_old, &src) {
        (Some(o), Some(s)) if *s == db => Some(o.clone()),
        (_, Some(s)) => Some(s.clone()),
        _ => None,
    };
    let store = Store::open(volumes, cfg)?;
    type SpaceDef = (
        String,
        String,
        String,
        String,
        Option<i64>,
        i64,
        Option<String>,
    );
    let mut old_spaces: Vec<SpaceDef> = Vec::new();
    if let Some(p) = &read_from
        && let Ok(oc) = Connection::open_with_flags(p, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)
        && let Ok(mut st) = oc.prepare(
            "SELECT name,kind,scope,volume,quota_bytes,epoch,root_path FROM space ORDER BY id",
        )
    {
        old_spaces = st
            .query_map([], |r| {
                Ok((
                    r.get(0)?,
                    r.get(1)?,
                    r.get(2)?,
                    r.get(3)?,
                    r.get(4)?,
                    r.get(5)?,
                    r.get(6)?,
                ))
            })?
            .collect::<std::result::Result<Vec<_>, _>>()?;
    }
    if old_spaces.is_empty() {
        // no definitions anywhere: adopt the directories found under spaces/ as personal spaces
        for (vol, path) in store.volumes() {
            if let Ok(rd) = fs::read_dir(path.join("spaces")) {
                for e in rd.flatten().filter(|e| e.path().is_dir()) {
                    let n = e.file_name().to_string_lossy().into_owned();
                    old_spaces.push((n.clone(), "personal".into(), n, vol.clone(), None, 0, None));
                }
            }
        }
    }
    for (name, kind, scope, volume, quota, epoch, root) in &old_spaces {
        let sp = store.add_space_at(
            name,
            kind,
            scope,
            volume,
            quota.and_then(|q| u64::try_from(q).ok()),
            root.as_deref().map(Path::new),
        )?;
        {
            let c = store.writer()?;
            c.execute(
                "UPDATE space SET epoch=?1 WHERE id=?2",
                params![epoch + 1, sp.id],
            )?;
        }
        rep.spaces += 1;
    }
    store.reload_spaces_pub()?;
    // a rebuilt index carries no operation results: say so, so "unknown" is not read as "not applied"
    Store::raise_op_floor(&*store.writer()?, now_secs())?;
    for sp in store.spaces() {
        let r = store.scan_space(
            &sp,
            &ScanOpts {
                hash: true,
                guard: false,
                actor: Actor::new("rebuild"),
                ..ScanOpts::default()
            },
        )?;
        rep.scan.created += r.created;
        rep.scan.files += r.files;
        rep.scan.dirs += r.dirs;
        rep.scan.bytes += r.bytes;
        rep.scan.collisions.extend(r.collisions);
    }
    if let Some(p) = &read_from {
        let (ids, docs) = store.carry_over(p)?;
        rep.ids_reused = ids;
        rep.docs_restored = docs;
    }
    let _ = civil_from_days(0);
    Ok((store, rep))
}

impl Store {
    pub fn reload_spaces_pub(&self) -> Result<()> {
        // `add_space` already reloads; this exists for the epoch update above.
        let names: Vec<String> = self.spaces().into_iter().map(|s| s.name).collect();
        let _ = names;
        self.reload_spaces_inner()
    }

    /// Reuse item ids and restore document metadata from an old index/snapshot file, matching on
    /// (space, path, hash). Returns (ids reused, documents restored).
    fn carry_over(&self, old: &Path) -> Result<(u64, u64)> {
        let oc = Connection::open_with_flags(old, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        let paths_sql = "WITH RECURSIVE p(id, space, path) AS (
              SELECT id, space, '' FROM item WHERE parent=0
              UNION ALL
              SELECT i.id, i.space, CASE WHEN p.path='' THEN i.name ELSE p.path||'/'||i.name END
              FROM item i JOIN p ON i.parent=p.id WHERE i.deleted=0)
            SELECT s.name, p.path, i.uid, i.hash, i.id, i.legacy_doc_id, i.index_policy FROM p JOIN item i ON i.id=p.id JOIN space s ON s.id=p.space WHERE p.path<>'' AND i.is_dir=0";
        type OldRow = (Vec<u8>, Option<Vec<u8>>, i64, Option<String>, String);
        let mut old_map: HashMap<(String, String), OldRow> = HashMap::new();
        {
            let mut st = oc.prepare(paths_sql)?;
            let rows = st.query_map([], |r| {
                Ok((
                    (r.get::<_, String>(0)?, r.get::<_, String>(1)?),
                    (r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?, r.get(6)?),
                ))
            })?;
            for r in rows.flatten() {
                old_map.insert(r.0, r.1);
            }
        }
        let new_rows: Vec<(String, String, i64, Option<Vec<u8>>)> = self.read(|c| {
            let mut st = c.prepare(&paths_sql.replace(
                "SELECT s.name, p.path, i.uid, i.hash, i.id, i.legacy_doc_id, i.index_policy",
                "SELECT s.name, p.path, i.id, i.hash, 0, NULL, ''",
            ))?;
            let v = st
                .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })?;
        let (mut ids, mut docs) = (0_u64, 0_u64);
        let c = self.writer()?;
        c.execute(
            "ATTACH DATABASE ?1 AS old",
            [old.to_string_lossy().as_ref()],
        )?;
        let old_has_identity: bool = c
            .query_row(
                "SELECT count(*) FROM old.sqlite_master WHERE type='table' AND name='doc_identity'",
                [],
                |r| r.get::<_, i64>(0).map(|n| n > 0),
            )
            .unwrap_or(false);
        // the deletion evidence of the index being replaced: deleted rows, replaced versions, and what it carried itself
        // (matched by space NAME: the rebuilt spaces have new ids)
        let old_has_evidence: bool = c
            .query_row(
                "SELECT count(*) FROM old.sqlite_master WHERE type='table' AND name='deleted_evidence'",
                [],
                |r| r.get::<_, i64>(0).map(|n| n > 0),
            )
            .unwrap_or(false);
        let mut sources = vec![
            "SELECT s.name AS n, i.hash AS h, 0 AS t FROM old.item i JOIN old.space s ON s.id=i.space WHERE i.deleted<>0 AND i.hash IS NOT NULL",
            "SELECT s.name, v.hash, v.ts FROM old.version v JOIN old.space s ON s.id=v.space WHERE v.hash IS NOT NULL",
        ];
        if old_has_evidence {
            sources.push("SELECT s.name, e.hash, e.ts FROM old.deleted_evidence e JOIN old.space s ON s.id=e.space");
        }
        c.execute(
            &format!(
                "INSERT OR IGNORE INTO deleted_evidence(space,hash,ts) SELECT ns.id, x.h, x.t FROM ({}) x JOIN main.space ns ON ns.name=x.n",
                sources.join(" UNION ")
            ),
            [],
        )?;
        // SPEC 1012: project folders, links and favourites are not derivable from the tree: carry them over by space NAME, keeping a row
        // whose folder uid exists in the rebuilt index (a folder uid is regenerated by a rebuild, as for `folder_member`: those links
        // then read "unavailable" until they are added again). Favourites of a missing target are kept; they resolve to "unavailable".
        let has = |t: &str| -> bool {
            c.query_row(
                "SELECT count(*) FROM old.sqlite_master WHERE type='table' AND name=?1",
                [t],
                |r| r.get::<_, i64>(0).map(|n| n > 0),
            )
            .unwrap_or(false)
        };
        if has("project_folder") {
            c.execute(
                "INSERT OR IGNORE INTO project_folder(project_id,space,item_uid,created)
                 SELECT p.project_id, ns.id, p.item_uid, p.created FROM old.project_folder p JOIN old.space os ON os.id=p.space
                 JOIN main.space ns ON ns.name=os.name WHERE EXISTS(SELECT 1 FROM main.item i WHERE i.uid=p.item_uid AND i.deleted=0)",
                [],
            )?;
            // a folder uid is regenerated by a rebuild: a binding whose folder is gone is carried over to the re-indexed top-level folder
            // of the SAME name in the same space, so the person's own project folder is found again by its recorded binding (and a
            // same-named folder nobody bound is never adopted by name alone, see `ensure_project_folder`)
            c.execute(
                "INSERT OR IGNORE INTO project_folder(project_id,space,item_uid,created)
                 SELECT p.project_id, ns.id, ni.uid, p.created FROM old.project_folder p
                 JOIN old.space os ON os.id=p.space JOIN main.space ns ON ns.name=os.name
                 JOIN old.item oi ON oi.uid=p.item_uid JOIN old.item orr ON orr.id=oi.parent AND orr.parent=0
                 JOIN main.item ni ON ni.space=ns.id AND ni.name_key=oi.name_key AND ni.is_dir=1 AND ni.deleted=0
                 JOIN main.item nr ON nr.id=ni.parent AND nr.parent=0
                 WHERE oi.is_dir=1",
                [],
            )?;
        }
        if has("folder_link") {
            c.execute(
                "INSERT OR IGNORE INTO folder_link(space,folder_uid,target_space,target_uid,label,created_by,ts)
                 SELECT ns.id, l.folder_uid, nt.id, l.target_uid, l.label, l.created_by, l.ts FROM old.folder_link l
                 JOIN old.space os ON os.id=l.space JOIN main.space ns ON ns.name=os.name
                 JOIN old.space ot ON ot.id=l.target_space JOIN main.space nt ON nt.name=ot.name
                 WHERE EXISTS(SELECT 1 FROM main.item i WHERE i.uid=l.folder_uid AND i.deleted=0)",
                [],
            )?;
        }
        if has("favourite") {
            c.execute(
                "INSERT OR IGNORE INTO favourite(owner,target_space,target_uid,label,ts)
                 SELECT f.owner, nt.id, f.target_uid, f.label, f.ts FROM old.favourite f
                 JOIN old.space ot ON ot.id=f.target_space JOIN main.space nt ON nt.name=ot.name",
                [],
            )?;
        }
        let r = (|| -> Result<()> {
            for (space, path, new_id, new_hash) in new_rows {
                let Some((uid, old_hash, old_id, legacy, policy)) = old_map.get(&(space, path))
                else {
                    continue;
                };
                if old_hash.is_some() && new_hash.is_some() && old_hash != &new_hash {
                    continue; // the content changed while the index was gone: it is a new document
                }
                // the unique uid of the fresh row must not collide: free it first
                let taken: Option<i64> = c
                    .query_row("SELECT id FROM item WHERE uid=?1", [uid], |r| r.get(0))
                    .ok();
                if taken.is_some_and(|t| t != new_id) {
                    continue;
                }
                c.execute(
                    "UPDATE item SET uid=?1, legacy_doc_id=?2, index_policy=?3 WHERE id=?4",
                    params![uid, legacy, policy, new_id],
                )?;
                ids += 1;
                let n = c.execute(
                    "INSERT OR REPLACE INTO doc(item,doc_type,correspondent,title,doc_date,lang,amount,currency,status,confidence,duplicate_of,text_hash,summary,source,updated)
                     SELECT ?1,doc_type,correspondent,title,doc_date,lang,amount,currency,status,confidence,NULL,text_hash,summary,source,updated FROM old.doc WHERE item=?2",
                    params![new_id, old_id],
                )?;
                docs += n as u64;
                c.execute("INSERT OR IGNORE INTO item_tag(item,tag) SELECT ?1,tag FROM old.item_tag WHERE item=?2", params![new_id, old_id])?;
                // the RAG identities travel with the item (one-to-many; a v1 file only has the legacy column)
                if old_has_identity {
                    c.execute(
                        "INSERT OR IGNORE INTO doc_identity(item,source,owner,href,scope,state,created,updated)
                         SELECT ?1,source,owner,href,scope,state,created,updated FROM old.doc_identity WHERE item=?2",
                        params![new_id, old_id],
                    )?;
                } else if let Some(h) = legacy.as_deref().filter(|h| !h.is_empty()) {
                    c.execute(
                        "INSERT OR IGNORE INTO doc_identity(item,source,owner,href,scope,state,created,updated)
                         SELECT ?1,'nextcloud',?2,?3,COALESCE((SELECT scope FROM space WHERE id=item.space),''),'indexed',?4,?4 FROM item WHERE id=?1",
                        params![new_id, crate::identity::owner_of_href(h), h, now_secs()],
                    )?;
                }
                c.execute(
                    "INSERT INTO deadline(item,due,kind,description,done) SELECT ?1,due,kind,description,done FROM old.deadline WHERE item=?2",
                    params![new_id, old_id],
                )?;
            }
            c.execute(
                "INSERT OR IGNORE INTO term(kind,name) SELECT kind,name FROM old.term",
                [],
            )?;
            Ok(())
        })();
        let _ = c.execute("DETACH DATABASE old", []);
        r?;
        Ok((ids, docs))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commit::tests::{mk, put};
    use crate::model::Base;

    #[test]
    fn retention_keeps_ten_then_daily_then_weekly() {
        let now = 400 * 86_400;
        let mut v = Vec::new();
        // 30 versions in the last 3 hours: only the newest 10 (and one per day) survive
        for i in 0..30 {
            v.push((i, now - i * 300));
        }
        // one version per day for the past 60 days, one per week beyond
        for d in 1..60 {
            v.push((100 + d, now - d * 86_400));
        }
        v.push((900, now - 500 * 86_400));
        let keep = retention_keep(&v, now);
        for i in 0..10 {
            assert!(keep.contains(&i));
        }
        assert!(!keep.contains(&25), "an old duplicate of the same day goes");
        assert!(
            keep.contains(&(100 + 20)),
            "a daily one within 30 days stays"
        );
        assert!(!keep.contains(&900), "older than a year goes");
    }

    #[test]
    fn snapshot_export_verify_and_rebuild_round_trip() {
        let (base, s, sp) = mk();
        put(&s, &sp, "a.txt", b"alpha", &Base::Any).unwrap();
        let op = crate::intent::OpCtx {
            id: "44444444-4444-4444-8444-444444444444".into(),
            fingerprint: "mkdir Sub".into(),
        };
        s.commit_mkdir_op(&sp, &["Sub".into()], &Actor::new("t"), Some(&op))
            .unwrap();
        assert!(matches!(
            s.op_lookup(sp.id, &op.id).unwrap(),
            OpLookup::Applied(_)
        ));
        let m = put(&s, &sp, "Sub/b.txt", b"beta", &Base::Any).unwrap();
        {
            let c = s.writer().unwrap();
            c.execute(
                "INSERT INTO doc(item,doc_type,correspondent,title,status,updated) VALUES(?1,'invoice','Acme','Invoice 1','done',0)",
                [m.id],
            )
            .unwrap();
            c.execute("INSERT INTO item_tag(item,tag) VALUES(?1,'work')", [m.id])
                .unwrap();
            c.execute(
                "INSERT INTO deadline(item,due,kind) VALUES(?1,'2027-01-31','payment')",
                [m.id],
            )
            .unwrap();
        }
        let snap = s.snapshot(3).unwrap();
        assert!(snap.exists());
        let jl = fs::read_to_string(snap.with_file_name(format!(
            "docs-{}.jsonl",
            &snap.file_name().unwrap().to_string_lossy()[5..13]
        )))
        .unwrap();
        assert!(jl.contains("\"correspondent\":\"Acme\"") && jl.contains("\"2027-01-31\""));

        let out = base.join("exported");
        let r = s.export_space(&sp, &out, true).unwrap();
        assert_eq!((r.files, r.dirs, r.mismatches.len()), (2, 1, 0));
        assert_eq!(fs::read(out.join("Sub/b.txt")).unwrap(), b"beta");
        assert!(out.join("Sub/b.txt.eri.json").exists());
        assert!(
            s.export_space(&sp, &out, false).is_err(),
            "not into a non-empty folder"
        );

        let v = s.verify(&sp, 1.0, 0).unwrap();
        assert_eq!((v.checked, v.ok), (2, 2));
        fs::write(base.join("spaces/personal-alice/a.txt"), b"bit rot").unwrap();
        let v = s.verify(&sp, 1.0, 0).unwrap();
        assert_eq!(v.changed, vec!["a.txt".to_string()]);

        // the index is lost: rebuild from the tree keeps ids and metadata, raises the epoch
        let uid = m.uid;
        drop(s);
        let (s2, rep) =
            rebuild(vec![("main".into(), base.clone())], StoreConfig::default()).unwrap();
        assert_eq!(rep.spaces, 1);
        let sp2 = s2.space("personal-alice").unwrap();
        assert_eq!(sp2.epoch, 2);
        let m2 = s2
            .lookup(sp2.id, &["Sub".into(), "b.txt".into()])
            .unwrap()
            .unwrap();
        assert_eq!(m2.uid, uid);
        assert!(rep.docs_restored >= 1);
        assert!(matches!(s2.changes(sp2.id, 1, 0, 10), Err(Error::Resync)));
        // a rebuilt index carries no operation results: "unknown" must say so (floor = the rebuild)
        let OpLookup::Unknown { floor_ts, epoch } = s2.op_lookup(sp2.id, &op.id).unwrap() else {
            panic!("a rebuild keeps no op results")
        };
        assert_eq!(epoch, 2);
        assert!(
            floor_ts >= now_secs() - 60 && floor_ts <= now_secs(),
            "{floor_ts}"
        );
        let docs = s2.docs_jsonl().unwrap();
        assert!(docs[0].contains("Invoice 1") && docs[0].contains("\"work\""));
    }

    /// What proves a file was deleted on purpose (a deleted row, a replaced version) must survive the index being rebuilt,
    /// and a second rebuild: otherwise a stale client resurrects it (found by the sync simulation against the real store).
    #[test]
    fn deletion_evidence_survives_a_rebuild() {
        use crate::sync::{LocalFile, Verdict};
        let (base, s, sp) = mk();
        put(&s, &sp, "gone.txt", b"deleted bytes", &Base::Any).unwrap();
        put(&s, &sp, "kept.txt", b"old version bytes", &Base::Any).unwrap();
        put(&s, &sp, "kept.txt", b"new bytes", &Base::Any).unwrap(); // replaces: the old bytes become a version
        s.commit_delete(&sp, &["gone.txt".into()], &Base::Any, &Actor::new("t"))
            .unwrap();
        let lf = |d: &[u8]| LocalFile {
            path: "elsewhere.txt".into(),
            hash: blake3::hash(d).as_bytes().to_vec(),
            mtime_ns: 1,
        };
        let check = |s: &Store, sp: &SpaceInfo| {
            for d in [&b"deleted bytes"[..], b"old version bytes"] {
                let v = s.reconcile(sp, &[lf(d)], Some(0)).unwrap();
                assert_eq!(
                    v[0],
                    Verdict::Quarantine(crate::sync::WHY_DELETED),
                    "{}",
                    String::from_utf8_lossy(d)
                );
            }
            let v = s.reconcile(sp, &[lf(b"never seen")], Some(0)).unwrap();
            assert_eq!(v[0], Verdict::Upload, "unrelated bytes are still new");
        };
        check(&s, &sp);
        drop(s);
        let (s2, _) = rebuild(vec![("main".into(), base.clone())], StoreConfig::default()).unwrap();
        let sp2 = s2.space("personal-alice").unwrap();
        check(&s2, &sp2);
        // and across a second rebuild (the evidence was carried by its own table the first time)
        drop(s2);
        let (s3, _) = rebuild(vec![("main".into(), base)], StoreConfig::default()).unwrap();
        let sp3 = s3.space("personal-alice").unwrap();
        check(&s3, &sp3);
    }

    /// SPEC 1012: favourites and the space survive a rebuild; project folders and links are dropped when their folder got a new uid
    /// (the same limit as folder grants), and the project then ADOPTS the re-indexed folder instead of making `Name (2)`.
    #[test]
    fn project_space_rows_across_a_rebuild() {
        let (base, s, _sp) = mk();
        let ps = s
            .add_space("projects-alice", "projects", "alice", "main", None)
            .unwrap();
        let pe = s.space("personal-alice").unwrap();
        let (f, _) = s
            .ensure_project_folder(&ps, "pr_1", "Acme", &Actor::new("t"))
            .unwrap();
        let tgt = s
            .commit_mkdir(&pe, &["Taxes".into()], &Actor::new("t"))
            .unwrap();
        s.add_link(ps.id, &f.uid, pe.id, &tgt.uid, "Taxes", "alice")
            .unwrap();
        s.add_favourite("alice", pe.id, &tgt.uid, "Taxes").unwrap();
        drop(s);
        let (s2, _) = rebuild(vec![("main".into(), base)], StoreConfig::default()).unwrap();
        let ps2 = s2.space("projects-alice").unwrap();
        assert_eq!(ps2.kind, "projects");
        assert_eq!(
            s2.favourites("alice").unwrap().len(),
            1,
            "favourites are carried by space name"
        );
        let (f2, created) = s2
            .ensure_project_folder(&ps2, "pr_1", "Acme", &Actor::new("t"))
            .unwrap();
        assert!(
            !created && f2.name == "Acme",
            "the re-indexed folder is adopted, not duplicated"
        );
        // a same-named folder nobody bound is NOT adopted by another project after the rebuild
        let (g, created) = s2
            .ensure_project_folder(&ps2, "pr_2", "Acme", &Actor::new("t"))
            .unwrap();
        assert!(created && g.name == "Acme (2)");
    }

    #[test]
    fn trash_pages_do_not_overlap_and_end() {
        let (_base, s, sp) = mk();
        for i in 0..5 {
            let n = format!("f{i}.txt");
            put(&s, &sp, &n, b"1", &Base::Any).unwrap();
            s.commit_delete(&sp, &[n], &Base::Any, &Actor::new("t"))
                .unwrap();
        }
        let all = s.trash_list(sp.id).unwrap();
        assert_eq!(all.len(), 5);
        let a = s.trash_page(sp.id, 2, 0).unwrap();
        let b = s.trash_page(sp.id, 2, 2).unwrap();
        let c = s.trash_page(sp.id, 2, 4).unwrap();
        assert_eq!((a.len(), b.len(), c.len()), (2, 2, 1));
        let ids: Vec<i64> = a.iter().chain(&b).chain(&c).map(|r| r.0).collect();
        assert_eq!(ids, all.iter().map(|r| r.0).collect::<Vec<_>>());
        assert!(s.trash_page(sp.id, 2, 99).unwrap().is_empty());
    }

    #[test]
    fn dead_properties_are_bounded_per_item() {
        use crate::store::{DEAD_PROP_MAX_COUNT, DEAD_PROP_MAX_VALUE};
        let (_base, s, sp) = mk();
        let m = put(&s, &sp, "p.txt", b"1", &Base::Any).unwrap();
        // one value over the limit is refused, one at the limit is not
        let big = "x".repeat(DEAD_PROP_MAX_VALUE + 1);
        assert!(s.set_dead_prop(m.id, "urn:t", "big", Some(&big)).is_err());
        // the total of one item is capped well before count x value size
        let v = "y".repeat(DEAD_PROP_MAX_VALUE);
        let mut ok = 0;
        for i in 0..DEAD_PROP_MAX_COUNT + 5 {
            if s.set_dead_prop(m.id, "urn:t", &format!("p{i}"), Some(&v))
                .is_ok()
            {
                ok += 1;
            }
        }
        assert!(
            ok < DEAD_PROP_MAX_COUNT,
            "total size cap bites first, got {ok}"
        );
        assert!(ok >= 1);
        // replacing an existing property still works when the item is full
        assert!(s.set_dead_prop(m.id, "urn:t", "p0", Some("small")).is_ok());
        // and removing is always allowed
        assert!(s.set_dead_prop(m.id, "urn:t", "p0", None).is_ok());
    }

    #[test]
    fn trash_purge_and_journal_compaction() {
        let (base, s, sp) = mk();
        put(&s, &sp, "x", b"1", &Base::Any).unwrap();
        s.commit_delete(&sp, &["x".into()], &Base::Any, &Actor::new("t"))
            .unwrap();
        assert_eq!(s.trash_list(sp.id).unwrap().len(), 1);
        let r = s.purge_trash(&sp, 30).unwrap();
        assert_eq!(r.trash_removed, 0, "not old enough");
        let r = s.purge_trash(&sp, 0).unwrap();
        assert_eq!(r.trash_removed, 1);
        assert!(
            fs::read_dir(base.join(".eri/trash"))
                .unwrap()
                .flatten()
                .all(|e| e.path().is_dir())
        );
        assert_eq!(s.trash_list(sp.id).unwrap().len(), 0);
        assert!(s.compact_journal(&sp, 0).unwrap() >= 1);
        assert!(matches!(
            s.changes(sp.id, sp.epoch, 0, 10),
            Err(Error::Resync)
        ));
    }

    fn files_under(d: &Path) -> usize {
        fs::read_dir(d).map_or(0, |rd| {
            rd.flatten()
                .map(|e| {
                    if e.path().is_dir() {
                        files_under(&e.path())
                    } else {
                        1
                    }
                })
                .sum()
        })
    }

    #[test]
    fn a_purge_on_request_removes_the_entry_and_spares_the_versions_of_live_items() {
        let (base, s, sp) = mk();
        let a = Actor::new("t");
        put(&s, &sp, "keep", b"one", &Base::Any).unwrap();
        put(&s, &sp, "keep", b"two", &Base::Any).unwrap();
        put(&s, &sp, "x", b"one", &Base::Any).unwrap();
        s.commit_delete(&sp, &["x".into()], &Base::Any, &a).unwrap();
        let keep = s.lookup(sp.id, &["keep".into()]).unwrap().unwrap();
        assert_eq!(s.versions(keep.id).unwrap().len(), 1);
        let (tid, ..) = s.trash_list(sp.id).unwrap().remove(0);
        let r = s.purge_trash_entries(&sp, &[tid], true, None).unwrap();
        assert_eq!((r.removed, r.bytes, r.replayed), (1, 3, false));
        assert!(s.trash_list(sp.id).unwrap().is_empty());
        assert_eq!(files_under(&base.join(".eri/trash")), 0);
        // the version of the live item is untouched, and still restorable
        let v = s.versions(keep.id).unwrap();
        assert_eq!(v.len(), 1);
        s.restore_version(&sp, v[0].0, &a).unwrap();
        assert_eq!(
            fs::read(s.phys(&sp, &["keep".into()]).unwrap()).unwrap(),
            b"one"
        );
        // the entry cannot come back, and asking for it again is a plain not found
        assert!(matches!(
            s.restore_trash(&sp, tid, &a),
            Err(Error::NotFound)
        ));
        assert!(matches!(
            s.purge_trash_entries(&sp, &[tid], true, None),
            Err(Error::NotFound)
        ));
        // a client that is behind still reads the delete, and a stale copy of the bytes is still recognised as deleted
        let (rows, _) = s.changes(sp.id, sp.epoch, 0, 100).unwrap();
        assert!(rows.iter().any(|c| c.op == "delete" && c.name == "x"));
        let lf = crate::sync::LocalFile {
            path: "x".into(),
            hash: blake3::hash(b"one").as_bytes().to_vec(),
            mtime_ns: i64::MAX,
        };
        let v = s.reconcile(&sp, &[lf], Some(1)).unwrap();
        assert!(matches!(v[0], crate::sync::Verdict::Quarantine(_)));
    }

    #[test]
    fn a_purge_on_request_is_idempotent_with_an_operation_id() {
        let (_b, s, sp) = mk();
        let a = Actor::new("t");
        for n in ["p", "q", "r"] {
            put(&s, &sp, n, b"zz", &Base::Any).unwrap();
            s.commit_delete(&sp, &[n.into()], &Base::Any, &a).unwrap();
        }
        let ids: Vec<i64> = s.trash_list(sp.id).unwrap().iter().map(|t| t.0).collect();
        let op = OpCtx {
            id: "0b0b0b0b-0000-4000-8000-000000000001".into(),
            fingerprint: "purge:1".into(),
        };
        let r = s
            .purge_trash_entries(&sp, &ids[..1], true, Some(&op))
            .unwrap();
        assert!(!r.replayed);
        let again = s.purge_replay(&sp, &op).unwrap().unwrap();
        assert!((again.replayed, again.removed) == (true, 1));
        let other = OpCtx {
            fingerprint: "empty".into(),
            ..op.clone()
        };
        assert!(matches!(
            s.purge_replay(&sp, &other),
            Err(Error::OpIdReused)
        ));
        assert!(matches!(
            s.purge_trash_entries(&sp, &ids[1..], false, Some(&other)),
            Err(Error::OpIdReused)
        ));
        assert_eq!(s.trash_list(sp.id).unwrap().len(), 2);
        // empty, with ids that are already gone skipped
        let op2 = OpCtx {
            id: "0b0b0b0b-0000-4000-8000-000000000002".into(),
            fingerprint: "empty".into(),
        };
        let r = s.purge_trash_entries(&sp, &ids, false, Some(&op2)).unwrap();
        assert_eq!((r.removed, r.bytes), (2, 4));
        assert!(s.trash_list(sp.id).unwrap().is_empty());
        let r = s.purge_replay(&sp, &op2).unwrap().unwrap();
        assert_eq!((r.replayed, r.removed), (true, 2));
        // the operation lookup reads it as applied
        assert!(matches!(
            s.op_lookup(sp.id, &op2.id).unwrap(),
            OpLookup::Applied(_)
        ));
    }

    #[test]
    fn purging_a_trashed_folder_removes_its_tree_and_keeps_live_content_with_the_same_bytes() {
        let (base, s, sp) = mk();
        let a = Actor::new("t");
        s.commit_mkdir(&sp, &["d".into()], &a).unwrap();
        put(&s, &sp, "d/f", b"same", &Base::Any).unwrap();
        put(&s, &sp, "live", b"same", &Base::Any).unwrap();
        s.commit_delete(&sp, &["d".into()], &Base::Any, &a).unwrap();
        let (tid, ..) = s.trash_list(sp.id).unwrap().remove(0);
        s.purge_trash_entries(&sp, &[tid], true, None).unwrap();
        assert_eq!(files_under(&base.join(".eri/trash")), 0);
        assert_eq!(
            fs::read(s.phys(&sp, &["live".into()]).unwrap()).unwrap(),
            b"same"
        );
        assert!(s.lookup(sp.id, &["d".into()]).unwrap().is_none());
    }

    fn count(s: &Store, sql: &str) -> i64 {
        s.read(|c| Ok(c.query_row(sql, [], |r| r.get(0))?)).unwrap()
    }

    #[test]
    fn deleting_for_good_takes_the_versions_and_the_unshared_text_with_it() {
        let (base, s, sp) = mk();
        let a = Actor::new("t");
        let rel = |p: &str| vec![p.to_owned()];
        // a.txt has an old version; b.txt has the same final content as a.txt and stays; c.txt is unique and has a version too
        put(&s, &sp, "a.txt", b"one", &Base::Any).unwrap();
        let ma = put(&s, &sp, "a.txt", b"shared", &Base::Any).unwrap();
        let mb = put(&s, &sp, "b.txt", b"shared", &Base::Any).unwrap();
        put(&s, &sp, "b.txt", b"b-new", &Base::Any).unwrap();
        put(&s, &sp, "b.txt", b"shared", &Base::Any).unwrap();
        put(&s, &sp, "c.txt", b"c-old", &Base::Any).unwrap();
        let mc = put(&s, &sp, "c.txt", b"c-new", &Base::Any).unwrap();
        let (ha, hc) = (ma.hash.clone().unwrap(), mc.hash.clone().unwrap());
        assert_eq!(ma.hash, mb.hash);
        s.put_text("main", &ha, "text of shared", "t", 1.0).unwrap();
        s.put_text("main", &hc, "text of c", "t", 1.0).unwrap();
        let (va, vb, vc) = (
            count(
                &s,
                &format!("SELECT count(*) FROM version WHERE item={}", ma.id),
            ),
            count(
                &s,
                &format!("SELECT count(*) FROM version WHERE item={}", mb.id),
            ),
            count(
                &s,
                &format!("SELECT count(*) FROM version WHERE item={}", mc.id),
            ),
        );
        assert!(va >= 1 && vb >= 1 && vc >= 1);
        s.commit_delete(&sp, &rel("a.txt"), &Base::Any, &a).unwrap();
        s.commit_delete(&sp, &rel("c.txt"), &Base::Any, &a).unwrap();
        let ids: Vec<i64> = s.trash_list(sp.id).unwrap().iter().map(|t| t.0).collect();
        // in the trash nothing is lost yet: it can still be restored with its history
        assert_eq!(
            count(
                &s,
                &format!("SELECT count(*) FROM version WHERE item={}", ma.id)
            ),
            va
        );
        s.purge_trash_entries(&sp, &ids, false, None).unwrap();
        for it in [ma.id, mc.id] {
            assert_eq!(
                count(&s, &format!("SELECT count(*) FROM version WHERE item={it}")),
                0,
                "the versions of a purged item go"
            );
        }
        assert_eq!(
            count(
                &s,
                &format!("SELECT count(*) FROM version WHERE item={}", mb.id)
            ),
            vb,
            "a live item keeps its history"
        );
        let vdir = base.join(".eri/versions");
        let left: usize = walk_files(&vdir);
        assert_eq!(
            left as i64, vb,
            "no version file of the purged items stays on disk"
        );
        // the text of the content b.txt still has stays; the text nobody uses goes, row and file
        assert!(s.cached_text("main", &ha).is_some());
        assert!(s.cached_text("main", &hc).is_none());
        assert_eq!(count(&s, "SELECT count(*) FROM text_cache"), 1);
        // the tombstone keeps the hash: a stale copy is still recognised
        assert_eq!(count(&s, "SELECT count(*) FROM item WHERE deleted=-2"), 2);
    }

    fn walk_files(p: &Path) -> usize {
        fs::read_dir(p).map_or(0, |rd| {
            rd.flatten()
                .map(|e| {
                    if e.path().is_dir() {
                        walk_files(&e.path())
                    } else {
                        1
                    }
                })
                .sum()
        })
    }

    #[test]
    fn the_nightly_purge_and_the_sweep_leave_nothing_of_a_gone_item() {
        let (_base, s, sp) = mk();
        let a = Actor::new("t");
        put(&s, &sp, "x.txt", b"x1", &Base::Any).unwrap();
        let m = put(&s, &sp, "x.txt", b"x2", &Base::Any).unwrap();
        let h = m.hash.clone().unwrap();
        s.put_text("main", &h, "x", "t", 1.0).unwrap();
        s.commit_delete(&sp, &["x.txt".into()], &Base::Any, &a)
            .unwrap();
        s.purge_trash(&sp, 0).unwrap();
        assert_eq!(count(&s, "SELECT count(*) FROM version"), 0);
        assert!(s.cached_text("main", &h).is_none());
        // an orphan text (a purge from before) is swept, a used one is not
        let m2 = put(&s, &sp, "y.txt", b"y", &Base::Any).unwrap();
        s.put_text("main", &m2.hash.clone().unwrap(), "y", "t", 1.0)
            .unwrap();
        s.put_text("main", &[7_u8; 32], "orphan", "t", 1.0).unwrap();
        assert_eq!(s.sweep_text_cache("main").unwrap(), 1);
        assert!(s.cached_text("main", &m2.hash.unwrap()).is_some());
        assert!(s.cached_text("main", &[7_u8; 32]).is_none());
    }

    #[test]
    fn retention_of_a_deleted_item_is_bounded_by_age() {
        let now = 400 * 86_400;
        let v = vec![
            (1, now - 2 * 86_400),
            (2, now - 40 * 86_400),
            (3, now - 200 * 86_400),
        ];
        // a live item keeps all three (newest 10); a deleted one only what is younger than the trash
        assert_eq!(retention_keep(&v, now).len(), 3);
        let keep = retention_keep_deleted(&v, now);
        assert!(keep.contains(&1) && !keep.contains(&2) && !keep.contains(&3));
    }

    #[test]
    fn prune_removes_every_version_of_an_old_tombstone_and_the_old_ones_in_the_trash() {
        let (_b, s, sp) = mk();
        let a = Actor::new("t");
        put(&s, &sp, "t.txt", b"1", &Base::Any).unwrap();
        let mt = put(&s, &sp, "t.txt", b"2", &Base::Any).unwrap();
        put(&s, &sp, "l.txt", b"1", &Base::Any).unwrap();
        let ml = put(&s, &sp, "l.txt", b"2", &Base::Any).unwrap();
        s.commit_delete(&sp, &["t.txt".into()], &Base::Any, &a)
            .unwrap();
        {
            // as a purge from before this fix left it: gone from the tree, versions still there
            let c = s.writer().unwrap();
            c.execute("UPDATE item SET deleted=-2 WHERE id=?1", [mt.id])
                .unwrap();
        }
        s.prune_versions(&sp).unwrap();
        assert_eq!(
            count(
                &s,
                &format!("SELECT count(*) FROM version WHERE item={}", mt.id)
            ),
            0
        );
        assert!(
            count(
                &s,
                &format!("SELECT count(*) FROM version WHERE item={}", ml.id)
            ) >= 1
        );
    }
}
