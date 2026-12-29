// SPDX-License-Identifier: MPL-2.0
//! The store: volumes, spaces, reads and the helpers every commit shares.
//!
//! * The tree on disk is the truth for bytes; SQLite is an index and is rebuildable.
//! * Every writer (WebDAV bridge, native API, scanner, mail intake) goes through the `commit_*`
//!   methods of this type (`commit.rs`). They hold the ONE write connection (the "commit actor");
//!   reads use pooled read-only connections in WAL mode, in parallel.
//! * ETag = revision, one commit path, so the bridge and the native API cannot race.

use crate::db::PRAGMAS;
use crate::fsops::{self, VolumeCaps};
use crate::model::{Actor, Change, Error, Meta, Result, SpaceInfo, valid_name};
use crate::names::name_key;
use crate::time::now_ns;
use rusqlite::{Connection, OptionalExtension, params};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Mutex, MutexGuard, RwLock};

pub const ITEM_COLS: &str = "id,uid,space,parent,name,is_dir,size,mtime_ns,hash,content_rev,place_rev,dir_rev,dev,ino,index_policy,conflict_of";

pub(crate) fn row_meta(r: &rusqlite::Row<'_>) -> rusqlite::Result<Meta> {
    let uid: Vec<u8> = r.get(1)?;
    let mut u = [0_u8; 16];
    if uid.len() == 16 {
        u.copy_from_slice(&uid);
    }
    Ok(Meta {
        id: r.get(0)?,
        uid: u,
        space: r.get(2)?,
        parent: r.get(3)?,
        name: r.get(4)?,
        is_dir: r.get::<_, i64>(5)? != 0,
        size: u64::try_from(r.get::<_, i64>(6)?).unwrap_or(0),
        mtime_ns: r.get(7)?,
        hash: r.get(8)?,
        content_rev: r.get(9)?,
        place_rev: r.get(10)?,
        dir_rev: r.get(11)?,
        dev: r.get(12)?,
        ino: r.get(13)?,
        index_policy: r.get(14)?,
        conflict_of: r.get(15)?,
    })
}

#[derive(Clone, Debug)]
pub struct StoreConfig {
    /// Deleted things stay in the trash this long.
    pub trash_days: i64,
    /// Refuse writes that would leave less than this free on the volume.
    pub reserve_bytes: u64,
    /// Queue the document pipeline for every new content (the server turns it on).
    pub auto_jobs: bool,
    /// A scan applies no disappearance count above this ...
    pub stale_max_count: u64,
    /// ... AND above this fraction of the space (both must be exceeded to trip the breaker).
    pub stale_max_ratio: f64,
}

impl Default for StoreConfig {
    fn default() -> Self {
        StoreConfig {
            trash_days: 30,
            reserve_bytes: 0,
            auto_jobs: false,
            stale_max_count: 50,
            stale_max_ratio: 0.2,
        }
    }
}

#[derive(Debug, Default)]
pub struct Counters {
    pub reflinks: AtomicU64,
    pub copies: AtomicU64,
    pub commits: AtomicU64,
    pub noops: AtomicU64,
}

struct Volume {
    name: String,
    path: PathBuf,
    caps: VolumeCaps,
}

pub struct Store {
    vols: Vec<Volume>,
    pub(crate) conn: Mutex<Connection>,
    readers: Mutex<Vec<Connection>>,
    pub(crate) db_path: PathBuf,
    seq: AtomicU64,
    /// The folder-sharing switch (`ERI_FILES_FOLDER_SHARING`): off, folder grants are stored but never read as access.
    pub(crate) folder_sharing: std::sync::atomic::AtomicBool,
    /// Secret of the sealed values a folder-only member sees (cursors, folder revisions); lives in `meta`.
    pub(crate) view_key: std::sync::OnceLock<[u8; 32]>,
    spaces: RwLock<Vec<SpaceInfo>>,
    pub cfg: StoreConfig,
    pub counters: Counters,
    #[cfg(test)]
    pub(crate) faults: Mutex<Vec<(crate::intent::Point, crate::intent::Fault)>>,
}

impl Drop for Store {
    fn drop(&mut self) {
        let _ = self.checkpoint_truncate();
    }
}

/// Limits of the WebDAV dead properties of one item.
pub const DEAD_PROP_MAX_VALUE: usize = 16 * 1024;
pub const DEAD_PROP_MAX_NAME: usize = 512;
pub const DEAD_PROP_MAX_COUNT: i64 = 64;
pub const DEAD_PROP_MAX_TOTAL: i64 = 128 * 1024;

impl Store {
    /// Open (and create) the store. `volumes`: (name, directory); the first is the primary one and
    /// holds `.eri/meta.sqlite`. Refuses a volume that cannot do `RENAME_NOREPLACE` (shfs).
    pub fn open(volumes: Vec<(String, PathBuf)>, cfg: StoreConfig) -> Result<Store> {
        let db_path = volumes
            .first()
            .ok_or_else(|| Error::Other("no volume configured".into()))?
            .1
            .join(".eri")
            .join("meta.sqlite");
        Store::open_with_db(volumes, cfg, db_path)
    }

    pub fn open_with_db(
        volumes: Vec<(String, PathBuf)>,
        cfg: StoreConfig,
        db_path: PathBuf,
    ) -> Result<Store> {
        let mut vols = Vec::new();
        for (name, path) in volumes {
            for d in ["tmp", "versions", "trash", "text", "backup", "spaces"] {
                if d == "spaces" {
                    std::fs::create_dir_all(path.join(d))?;
                } else {
                    std::fs::create_dir_all(path.join(".eri").join(d))?;
                }
            }
            let caps = fsops::probe(&path.join(".eri").join("tmp"))?;
            if !caps.noreplace {
                return Err(Error::BadVolume(format!(
                    "volume `{name}` does not support atomic no-replace rename (is it on shfs/FUSE? use a direct disk path)"
                )));
            }
            vols.push(Volume { name, path, caps });
        }
        if let Some(p) = db_path.parent() {
            std::fs::create_dir_all(p)?;
        }
        let mut conn = Connection::open(&db_path)?;
        // the busy handler first: nothing below may fail at once because another process (a CLI command, a snapshot) holds the file
        conn.busy_timeout(std::time::Duration::from_secs(5))?;
        conn.execute_batch(PRAGMAS)?;
        crate::db::migrate(&mut conn)?;
        // every write transaction takes the write lock when it BEGINs, so SQLite waits for it (busy_timeout) instead of failing a
        // read-then-write upgrade at once, which is a case the busy handler never covers
        conn.set_transaction_behavior(rusqlite::TransactionBehavior::Immediate);
        let s = Store {
            vols,
            conn: Mutex::new(conn),
            readers: Mutex::new(Vec::new()),
            db_path,
            seq: AtomicU64::new(0),
            folder_sharing: std::sync::atomic::AtomicBool::new(false),
            view_key: std::sync::OnceLock::new(),
            spaces: RwLock::new(Vec::new()),
            cfg,
            counters: Counters::default(),
            #[cfg(test)]
            faults: Mutex::new(Vec::new()),
        };
        s.reload_spaces()?;
        // rows that predate migration v3 (or a newer folding) get their search key; a no-op afterwards
        s.reindex_names()?;
        Ok(s)
    }

    /// Leave the database as ONE file: close the pooled readers first (a reader still open when the
    /// writer closes makes SQLite skip its close-time checkpoint, and a read-only connection can never
    /// remove the WAL), then fold the WAL into `meta.sqlite` and truncate it. Called on drop, so a clean
    /// stop (SIGTERM) and every one-shot CLI command (`snapshot`, ...) end with an empty `-wal`.
    pub fn checkpoint_truncate(&self) -> Result<()> {
        if let Ok(mut v) = self.readers.lock() {
            v.clear();
        }
        let c = self.writer()?;
        c.query_row("PRAGMA wal_checkpoint(TRUNCATE)", [], |_| Ok(()))?;
        Ok(())
    }

    // ---- volumes and spaces -------------------------------------------------------------

    pub fn volume_caps(&self, volume: &str) -> Option<VolumeCaps> {
        self.vols.iter().find(|v| v.name == volume).map(|v| v.caps)
    }

    pub fn volume_path(&self, volume: &str) -> Option<&Path> {
        self.vols
            .iter()
            .find(|v| v.name == volume)
            .map(|v| v.path.as_path())
    }

    pub fn volumes(&self) -> Vec<(String, PathBuf)> {
        self.vols
            .iter()
            .map(|v| (v.name.clone(), v.path.clone()))
            .collect()
    }

    /// `<volume>/.eri`
    pub fn meta_dir(&self, volume: &str) -> Option<PathBuf> {
        self.volume_path(volume).map(|p| p.join(".eri"))
    }

    pub(crate) fn reload_spaces_inner(&self) -> Result<()> {
        self.reload_spaces()
    }

    fn reload_spaces(&self) -> Result<()> {
        let c = self.conn.lock().map_err(poison)?;
        let mut st = c.prepare(
            "SELECT id,name,kind,scope,volume,quota_bytes,epoch,root_item,root_path FROM space ORDER BY id",
        )?;
        let rows = st
            .query_map([], |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, String>(4)?,
                    r.get::<_, Option<i64>>(5)?,
                    r.get::<_, i64>(6)?,
                    r.get::<_, i64>(7)?,
                    r.get::<_, Option<String>>(8)?,
                ))
            })?
            .collect::<std::result::Result<Vec<_>, _>>()?;
        let mut out = Vec::new();
        for (id, name, kind, scope, volume, quota, epoch, root_item, root_path) in rows {
            let Some(vp) = self.volume_path(&volume) else {
                return Err(Error::Other(format!(
                    "space `{name}` lives on volume `{volume}` which is not configured"
                )));
            };
            out.push(SpaceInfo {
                id,
                root: root_path.map_or_else(|| vp.join("spaces").join(&name), PathBuf::from),
                name,
                kind,
                scope,
                volume,
                quota_bytes: quota.and_then(|q| u64::try_from(q).ok()),
                epoch,
                root_item,
            });
        }
        *self.spaces.write().map_err(poison)? = out;
        Ok(())
    }

    pub fn spaces(&self) -> Vec<SpaceInfo> {
        self.spaces.read().map(|s| s.clone()).unwrap_or_default()
    }

    pub fn space(&self, name: &str) -> Option<SpaceInfo> {
        self.spaces().into_iter().find(|s| s.name == name)
    }

    pub fn space_by_id(&self, id: i64) -> Option<SpaceInfo> {
        self.spaces().into_iter().find(|s| s.id == id)
    }

    /// Create a space (idempotent by name): its directory, its root item.
    pub fn add_space(
        &self,
        name: &str,
        kind: &str,
        scope: &str,
        volume: &str,
        quota_bytes: Option<u64>,
    ) -> Result<SpaceInfo> {
        self.add_space_at(name, kind, scope, volume, quota_bytes, None)
    }

    /// Like `add_space`, with the tree at an explicit directory (an existing folder to adopt, or a
    /// per-person path). It must be on the same filesystem as the volume's `.eri/tmp`: commits are
    /// atomic renames and versions are reflinks, neither works across devices. Nothing in the
    /// directory is written or changed.
    pub fn add_space_at(
        &self,
        name: &str,
        kind: &str,
        scope: &str,
        volume: &str,
        quota_bytes: Option<u64>,
        root: Option<&Path>,
    ) -> Result<SpaceInfo> {
        let ok = !name.is_empty()
            && name.len() <= 64
            && name
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_')
            && !name.starts_with(['-', '_']);
        if !ok || scope.is_empty() {
            return Err(Error::InvalidName);
        }
        let vp = self
            .volume_path(volume)
            .ok_or_else(|| Error::Other(format!("unknown volume `{volume}`")))?
            .to_owned();
        if let Some(s) = self.space(name) {
            return Ok(s);
        }
        // names the API uses as a first path segment: a space called so would be unreachable
        if matches!(
            name,
            "devices"
                | "invites"
                | "shared"
                | "spaces"
                | "stats"
                | "search"
                | "sort"
                | "favourites"
                | "service"
        ) {
            return Err(Error::InvalidName);
        }
        let dir = root.map_or_else(|| vp.join("spaces").join(name), Path::to_path_buf);
        std::fs::create_dir_all(&dir)?;
        if root.is_some() {
            use std::os::unix::fs::MetadataExt;
            let (a, b) = (
                std::fs::metadata(&dir)?.dev(),
                std::fs::metadata(vp.join(".eri").join("tmp"))?.dev(),
            );
            if a != b {
                return Err(Error::BadVolume("the space directory is on another filesystem than its volume: atomic commits need the same one".into()));
            }
        }
        {
            let mut c = self.conn.lock().map_err(poison)?;
            let tx = c.transaction()?;
            tx.execute(
                "INSERT INTO space(name,kind,scope,volume,quota_bytes,created,root_path) VALUES(?1,?2,?3,?4,?5,?6,?7)",
                params![
                    name,
                    kind,
                    scope,
                    volume,
                    quota_bytes.map(|q| i64::try_from(q).unwrap_or(i64::MAX)),
                    now_ns() / 1_000_000_000,
                    root.map(|r| r.to_string_lossy().into_owned())
                ],
            )?;
            let sid = tx.last_insert_rowid();
            let md = std::fs::metadata(&dir)?;
            let (dev, ino) = dev_ino(&md);
            tx.execute(
                "INSERT INTO item(uid,space,parent,name,name_key,search_key,is_dir,mtime_ns,dev,ino) VALUES(?1,?2,0,'','','',1,?3,?4,?5)",
                params![new_uid().as_slice(), sid, mtime_ns(&md), dev, ino],
            )?;
            let root = tx.last_insert_rowid();
            tx.execute(
                "UPDATE space SET root_item=?1 WHERE id=?2",
                params![root, sid],
            )?;
            tx.commit()?;
        }
        self.reload_spaces()?;
        self.space(name)
            .ok_or_else(|| Error::Other("space vanished".into()))
    }

    pub fn set_quota(&self, space: &str, quota: Option<u64>) -> Result<()> {
        let s = self.space(space).ok_or(Error::NotFound)?;
        {
            let c = self.conn.lock().map_err(poison)?;
            c.execute(
                "UPDATE space SET quota_bytes=?1 WHERE id=?2",
                params![quota.map(|q| i64::try_from(q).unwrap_or(i64::MAX)), s.id],
            )?;
        }
        self.reload_spaces()
    }

    // ---- connections ---------------------------------------------------------------------

    pub(crate) fn writer(&self) -> Result<MutexGuard<'_, Connection>> {
        self.conn.lock().map_err(poison)
    }

    pub(crate) fn reader(&self) -> Result<Connection> {
        if let Some(c) = self.readers.lock().map_err(poison)?.pop() {
            return Ok(c);
        }
        let c = Connection::open_with_flags(
            &self.db_path,
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY | rusqlite::OpenFlags::SQLITE_OPEN_NO_MUTEX,
        )?;
        c.execute_batch("PRAGMA busy_timeout=5000; PRAGMA cache_size=-2048; PRAGMA mmap_size=0;")?;
        Ok(c)
    }

    pub(crate) fn give_back(&self, c: Connection) {
        if let Ok(mut v) = self.readers.lock()
            && v.len() < 8
        {
            v.push(c);
        }
    }

    /// Run a read-only closure on a pooled connection.
    pub fn read<T>(&self, f: impl FnOnce(&Connection) -> Result<T>) -> Result<T> {
        let c = self.reader()?;
        let r = f(&c);
        self.give_back(c);
        r
    }

    // ---- reads ---------------------------------------------------------------------------

    pub(crate) fn lookup_in(c: &Connection, space: i64, rel: &[String]) -> Result<Option<Meta>> {
        let root: i64 = c
            .query_row("SELECT root_item FROM space WHERE id=?1", [space], |r| {
                r.get(0)
            })
            .optional()?
            .ok_or(Error::NotFound)?;
        let mut cur = Self::get_in(c, root)?;
        let mut st = c.prepare_cached(&format!(
            "SELECT {ITEM_COLS} FROM item WHERE parent=?1 AND name_key=?2 AND deleted=0"
        ))?;
        for comp in rel {
            let parent = match &cur {
                Some(m) if m.is_dir => m.id,
                _ => return Ok(None),
            };
            let m = st
                .query_row(params![parent, name_key(comp)], row_meta)
                .optional()?;
            match m {
                // exact name required: a case/NFC variant is "not found" for a read
                Some(m) if &m.name == comp => cur = Some(m),
                _ => return Ok(None),
            }
        }
        Ok(cur)
    }

    pub(crate) fn get_in(c: &Connection, id: i64) -> Result<Option<Meta>> {
        Ok(c.prepare_cached(&format!(
            "SELECT {ITEM_COLS} FROM item WHERE id=?1 AND deleted=0"
        ))?
        .query_row([id], row_meta)
        .optional()?)
    }

    pub fn lookup(&self, space: i64, rel: &[String]) -> Result<Option<Meta>> {
        self.read(|c| Self::lookup_in(c, space, rel))
    }

    pub fn get(&self, id: i64) -> Result<Option<Meta>> {
        self.read(|c| Self::get_in(c, id))
    }

    pub fn get_uid(&self, uid: &[u8; 16]) -> Result<Option<Meta>> {
        self.read(|c| {
            Ok(c.prepare_cached(&format!(
                "SELECT {ITEM_COLS} FROM item WHERE uid=?1 AND deleted=0"
            ))?
            .query_row([uid.as_slice()], row_meta)
            .optional()?)
        })
    }

    pub fn children(&self, dir_id: i64) -> Result<Vec<Meta>> {
        self.read(|c| {
            let mut st = c.prepare_cached(&format!(
                "SELECT {ITEM_COLS} FROM item WHERE parent=?1 AND deleted=0 ORDER BY name"
            ))?;
            let v = st
                .query_map([dir_id], row_meta)?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    /// One page of a folder, keyset-paginated in SQL (the cursor is a name: the page starts after it in
    /// `name_key` order). `space` is in the WHERE so the unique `(space, parent, name_key)` index serves
    /// the query: the cost of a page is the size of the page, not of the folder.
    pub fn children_page(
        &self,
        space: i64,
        dir_id: i64,
        after: Option<&str>,
        limit: usize,
        cancel: Option<&crate::namesearch::Cancel>,
    ) -> Result<Vec<Meta>> {
        let c = self.reader()?;
        if let Some(t) = cancel {
            t.arm(c.get_interrupt_handle())?;
        }
        let key = after.map(name_key);
        let r = (|| -> Result<Vec<Meta>> {
            let mut st = c.prepare_cached(&format!(
                "SELECT {ITEM_COLS} FROM item WHERE space=?1 AND parent=?2 AND deleted=0 AND (?3 IS NULL OR name_key>?3) \
                 ORDER BY name_key LIMIT ?4"
            ))?;
            let v = st
                .query_map(
                    params![space, dir_id, key, i64::try_from(limit).unwrap_or(500)],
                    row_meta,
                )?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })();
        if let Some(t) = cancel {
            t.disarm();
            if t.is_cancelled() {
                // an interrupted connection is dropped, not pooled
                return Err(Error::Other("cancelled".into()));
            }
        }
        self.give_back(c);
        r
    }

    /// Path components of an item, root excluded.
    pub fn path_of(&self, id: i64) -> Result<Vec<String>> {
        self.read(|c| Self::path_in(c, id))
    }

    pub(crate) fn path_in(c: &Connection, id: i64) -> Result<Vec<String>> {
        let mut out = Vec::new();
        let mut cur = id;
        let mut guard = 0;
        while cur > 0 && guard < 4096 {
            let (parent, name): (i64, String) = c
                .prepare_cached("SELECT parent,name FROM item WHERE id=?1")?
                .query_row([cur], |r| Ok((r.get(0)?, r.get(1)?)))
                .optional()?
                .ok_or(Error::NotFound)?;
            if parent == 0 {
                break;
            }
            out.push(name);
            cur = parent;
            guard += 1;
        }
        out.reverse();
        Ok(out)
    }

    /// Physical path of a space-relative path. `None` if a component is invalid.
    pub fn phys(&self, space: &SpaceInfo, rel: &[String]) -> Option<PathBuf> {
        let mut p = space.root.clone();
        for c in rel {
            if !valid_name(c) {
                return None;
            }
            p.push(c);
        }
        Some(p)
    }

    /// Sum of the sizes of the live files of a space.
    pub fn usage(&self, space: i64) -> Result<u64> {
        self.read(|c| {
            let n: i64 = c.query_row(
                "SELECT COALESCE(SUM(size),0) FROM item WHERE space=?1 AND deleted=0 AND is_dir=0",
                [space],
                |r| r.get(0),
            )?;
            Ok(u64::try_from(n).unwrap_or(0))
        })
    }

    pub fn versions_usage(&self, space: i64) -> Result<u64> {
        self.read(|c| {
            let n: i64 = c.query_row(
                "SELECT COALESCE(SUM(size),0) FROM version WHERE space=?1",
                [space],
                |r| r.get(0),
            )?;
            Ok(u64::try_from(n).unwrap_or(0))
        })
    }

    pub fn count_items(&self) -> Result<i64> {
        self.read(|c| {
            Ok(c.query_row(
                "SELECT count(*) FROM item WHERE deleted=0 AND parent<>0",
                [],
                |r| r.get(0),
            )?)
        })
    }

    /// Live files with the same content hash (duplicates), most recent first.
    pub fn same_hash(&self, space: i64, hash: &[u8]) -> Result<Vec<Meta>> {
        self.read(|c| {
            let mut st = c.prepare_cached(&format!(
                "SELECT {ITEM_COLS} FROM item WHERE space=?1 AND hash=?2 AND deleted=0 AND is_dir=0 ORDER BY id"
            ))?;
            let v = st
                .query_map(params![space, hash], row_meta)?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    // ---- journal --------------------------------------------------------------------------

    /// Who wrote the newest journal entry of the item with this uid (`api`, `webdav`, `filing:<person>`…), or None when it has none.
    /// What lets the filing assistant delete or restore only what ITS OWN last act produced (SPEC §999.7 `trash_own`).
    pub fn last_actor_of_uid(&self, space: i64, uid: &[u8; 16]) -> Result<Option<String>> {
        self.read(|c| {
            Ok(c.query_row(
                "SELECT actor FROM journal WHERE space=?1 AND item=(SELECT id FROM item WHERE space=?1 AND uid=?2) ORDER BY seq DESC LIMIT 1",
                params![space, uid.as_slice()],
                |r| r.get(0),
            )
            .optional()?)
        })
    }

    /// Who wrote the `create` entry of the item with this uid (None when the journal no longer holds it: the caller fails closed).
    pub fn creator_of_uid(&self, space: i64, uid: &[u8; 16]) -> Result<Option<String>> {
        self.read(|c| {
            Ok(c.query_row(
                "SELECT actor FROM journal WHERE space=?1 AND op='create' AND item=(SELECT id FROM item WHERE space=?1 AND uid=?2) ORDER BY seq LIMIT 1",
                params![space, uid.as_slice()],
                |r| r.get(0),
            )
            .optional()?)
        })
    }

    /// The same for the item behind a trash entry.
    pub fn last_actor_of_trash(&self, space: i64, trash_id: i64) -> Result<Option<String>> {
        self.read(|c| {
            Ok(c.query_row(
                "SELECT actor FROM journal WHERE space=?1 AND item=(SELECT item FROM trash WHERE id=?2 AND space=?1) ORDER BY seq DESC LIMIT 1",
                params![space, trash_id],
                |r| r.get(0),
            )
            .optional()?)
        })
    }

    /// The newest `seq` of a space, never below the floor: after a compaction emptied the journal the
    /// horizon IS the head.
    pub(crate) fn head_in(c: &Connection, space: i64) -> Result<i64> {
        Ok(c.query_row(
            "SELECT MAX(COALESCE((SELECT MAX(seq) FROM journal WHERE space=?1),0),
                        COALESCE((SELECT journal_floor FROM space WHERE id=?1),0))",
            [space],
            |r| r.get(0),
        )?)
    }

    /// The head a client resumes from after it listed the tree (read it BEFORE listing).
    pub fn journal_head(&self, space: i64) -> Result<i64> {
        self.read(|c| Self::head_in(c, space))
    }

    /// What changed in a space after `cursor` (a `seq`). `Err(Resync)` if the cursor is older than
    /// the horizon or from another epoch: the client lists the tree again and reconciles by hash.
    pub fn changes(
        &self,
        space: i64,
        epoch: i64,
        cursor: i64,
        limit: usize,
    ) -> Result<(Vec<Change>, i64)> {
        self.read(|c| {
            let (cur_epoch, floor): (i64, i64) = c.query_row(
                "SELECT epoch,journal_floor FROM space WHERE id=?1",
                [space],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )?;
            if cur_epoch != epoch || cursor < floor {
                return Err(Error::Resync);
            }
            let mut st = c.prepare_cached(
                "SELECT j.seq,j.op,i.uid,i.is_dir,p.uid,j.name,j.content_rev,j.place_rev,i.size,i.hash,j.ts,j.actor
                 FROM journal j JOIN item i ON i.id=j.item LEFT JOIN item p ON p.id=j.parent
                 WHERE j.space=?1 AND j.seq>?2 ORDER BY j.seq LIMIT ?3",
            )?;
            let rows = st
                .query_map(params![space, cursor, i64::try_from(limit).unwrap_or(500)], |r| {
                    let uid: Vec<u8> = r.get(2)?;
                    let puid: Option<Vec<u8>> = r.get(4)?;
                    Ok(Change {
                        seq: r.get(0)?,
                        op: r.get(1)?,
                        item: arr16(&uid),
                        is_dir: r.get::<_, i64>(3)? != 0,
                        parent: puid.map(|p| arr16(&p)),
                        name: r.get::<_, Option<String>>(5)?.unwrap_or_default(),
                        content_rev: r.get::<_, Option<i64>>(6)?.unwrap_or(0),
                        place_rev: r.get::<_, Option<i64>>(7)?.unwrap_or(0),
                        size: u64::try_from(r.get::<_, i64>(8)?).unwrap_or(0),
                        hash: r.get(9)?,
                        ts: r.get(10)?,
                        actor: r.get(11)?,
                    })
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            let head = Self::head_in(c, space)?;
            Ok((rows, head))
        })
    }

    // ---- helpers shared by the commit code ------------------------------------------------

    /// A fresh staging path in `.eri/tmp` of the space's volume (same filesystem as the tree).
    pub fn stage_path(&self, space: &SpaceInfo) -> PathBuf {
        let n = self.seq.fetch_add(1, Ordering::Relaxed);
        let base = self
            .meta_dir(&space.volume)
            .unwrap_or_else(|| PathBuf::from(".eri"));
        base.join("tmp")
            .join(format!("up-{}-{}-{}", std::process::id(), now_ns(), n))
    }

    /// The next journal `seq`. `journal_floor` is the persisted high-water mark of what compaction
    /// removed: with the journal emptied, `MAX(seq)` alone would restart at 1, below every client's
    /// cursor and below the floor, and every client would get `410` for ever.
    pub(crate) fn next_seq(tx: &Connection, space: i64) -> Result<i64> {
        Ok(tx.query_row(
            "SELECT MAX(COALESCE((SELECT MAX(seq) FROM journal WHERE space=?1),0),
                        COALESCE((SELECT journal_floor FROM space WHERE id=?1),0))+1",
            [space],
            |r| r.get(0),
        )?)
    }

    /// Append to the journal and stamp the folder chain with the new `seq` (`dir_rev`).
    pub(crate) fn journal(
        tx: &Connection,
        m: &Meta,
        op: &str,
        actor: &Actor,
        touched_dirs: &[i64],
    ) -> Result<i64> {
        Self::journal_from(tx, m, op, actor, touched_dirs, None)
    }

    /// Same, for a move: `from_parent` is the folder the item left.
    pub(crate) fn journal_from(
        tx: &Connection,
        m: &Meta,
        op: &str,
        actor: &Actor,
        touched_dirs: &[i64],
        from_parent: Option<i64>,
    ) -> Result<i64> {
        let seq = Self::next_seq(tx, m.space)?;
        tx.execute(
            "INSERT INTO journal(space,seq,item,op,content_rev,place_rev,parent,name,ts,actor,from_parent) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11)",
            params![
                m.space,
                seq,
                m.id,
                op,
                m.content_rev,
                m.place_rev,
                m.parent,
                m.name,
                now_ns() / 1_000_000_000,
                actor.0,
                from_parent
            ],
        )?;
        for d in touched_dirs {
            Self::touch_dirs(tx, *d, seq)?;
        }
        Ok(seq)
    }

    /// `dir_rev := seq` for a folder and all its ancestors (O(depth)).
    pub(crate) fn touch_dirs(tx: &Connection, mut dir: i64, seq: i64) -> Result<()> {
        let mut guard = 0;
        while dir > 0 && guard < 4096 {
            tx.prepare_cached("UPDATE item SET dir_rev=?1 WHERE id=?2")?
                .execute(params![seq, dir])?;
            dir = tx
                .prepare_cached("SELECT parent FROM item WHERE id=?1")?
                .query_row([dir], |r| r.get(0))
                .optional()?
                .unwrap_or(0);
            guard += 1;
        }
        Ok(())
    }

    /// What counts against a space's quota: live files **plus** the version history **plus** the trash. Deleting or
    /// overwriting a file moves bytes into history, it does not free them until the trash is purged or the versions pruned.
    pub fn quota_used(&self, space: i64) -> Result<u64> {
        let trash: i64 = self.read(|c| {
            Ok(c.query_row(
                "SELECT COALESCE(SUM(size),0) FROM trash WHERE space=?1",
                [space],
                |r| r.get(0),
            )?)
        })?;
        Ok(self
            .usage(space)?
            .saturating_add(self.versions_usage(space)?)
            .saturating_add(u64::try_from(trash).unwrap_or(0)))
    }

    pub fn quota_check(&self, space: &SpaceInfo, replacing: u64, incoming: u64) -> Result<()> {
        self.quota_check_reserved(space, replacing, incoming, 0, 0)
    }

    /// [`quota_check`](Self::quota_check) that also counts bytes already promised to other open uploads: `pending_space` of this
    /// space (against its quota) and `pending_volume` of the volume (against the free space).
    pub fn quota_check_reserved(
        &self,
        space: &SpaceInfo,
        replacing: u64,
        incoming: u64,
        pending_space: u64,
        pending_volume: u64,
    ) -> Result<()> {
        if let Some(limit) = space.quota_bytes {
            let used = self.quota_used(space.id)?;
            if used
                .saturating_sub(replacing)
                .saturating_add(pending_space)
                .saturating_add(incoming)
                > limit
            {
                return Err(Error::Quota {
                    used,
                    limit,
                    incoming: incoming.saturating_sub(replacing),
                });
            }
        }
        let (free, _) = fsops::space(&space.root)?;
        if incoming > 0
            && free
                < self
                    .cfg
                    .reserve_bytes
                    .saturating_add(incoming)
                    .saturating_add(pending_volume)
        {
            return Err(Error::NoSpace);
        }
        Ok(())
    }

    /// The most bytes one more upload of unknown length may still write: the quota left and the free space above the reserve,
    /// minus what other open uploads have promised; `replacing` is the size of the file this upload would replace. `u64::MAX` when neither limit applies.
    pub fn upload_headroom(
        &self,
        space: &SpaceInfo,
        replacing: u64,
        pending_space: u64,
        pending_volume: u64,
    ) -> Result<u64> {
        let mut room = u64::MAX;
        if let Some(limit) = space.quota_bytes {
            room = limit
                .saturating_add(replacing)
                .saturating_sub(self.quota_used(space.id)?)
                .saturating_sub(pending_space);
        }
        let (free, _) = fsops::space(&space.root)?;
        Ok(room.min(
            free.saturating_sub(self.cfg.reserve_bytes)
                .saturating_sub(pending_volume),
        ))
    }

    /// Row counts for the metrics endpoint: (spaces, live items, pending jobs).
    pub fn stats(&self) -> Result<HashMap<&'static str, i64>> {
        self.read(|c| {
            let mut m = HashMap::new();
            m.insert(
                "spaces",
                c.query_row("SELECT count(*) FROM space", [], |r| r.get(0))?,
            );
            m.insert(
                "items",
                c.query_row(
                    "SELECT count(*) FROM item WHERE deleted=0 AND parent<>0",
                    [],
                    |r| r.get(0),
                )?,
            );
            m.insert(
                "jobs_pending",
                c.query_row("SELECT count(*) FROM job WHERE state='pending'", [], |r| {
                    r.get(0)
                })?,
            );
            m.insert(
                "jobs_failed",
                c.query_row("SELECT count(*) FROM job WHERE state='failed'", [], |r| {
                    r.get(0)
                })?,
            );
            m.insert(
                "review",
                c.query_row("SELECT count(*) FROM doc WHERE status='review'", [], |r| {
                    r.get(0)
                })?,
            );
            // public links that were reported and not released since (from the audit rows): the number the owner must hear about
            m.insert(
                "share_links_held",
                c.query_row(
                    "SELECT count(*) FROM share_link l WHERE l.state='active' AND
                     (SELECT a.op FROM share_audit a WHERE a.id=l.id AND a.op IN ('reported','released') ORDER BY a.ts DESC, a.rowid DESC LIMIT 1)='reported'",
                    [],
                    |r| r.get(0),
                )?,
            );
            m.insert(
                "pending_commits",
                c.query_row("SELECT count(*) FROM pending", [], |r| r.get(0))?,
            );
            Ok(m)
        })
    }
}

pub(crate) fn poison<T>(_: std::sync::PoisonError<T>) -> Error {
    Error::Other("internal lock poisoned".into())
}

pub fn new_uid() -> [u8; 16] {
    *uuid::Uuid::now_v7().as_bytes()
}

pub(crate) fn arr16(v: &[u8]) -> [u8; 16] {
    let mut a = [0_u8; 16];
    if v.len() == 16 {
        a.copy_from_slice(v);
    }
    a
}

pub fn mtime_ns(md: &std::fs::Metadata) -> i64 {
    use std::os::unix::fs::MetadataExt;
    md.mtime()
        .saturating_mul(1_000_000_000)
        .saturating_add(md.mtime_nsec())
}

pub fn dev_ino(md: &std::fs::Metadata) -> (i64, i64) {
    use std::os::unix::fs::MetadataExt;
    (
        i64::try_from(md.dev()).unwrap_or(0),
        i64::try_from(md.ino()).unwrap_or(0),
    )
}

pub fn hash_file(p: &Path) -> std::io::Result<(Vec<u8>, u64)> {
    hash_reader(&mut std::fs::File::open(p)?)
}

/// BLAKE3 and length of everything `f` yields.
pub fn hash_reader(f: &mut impl std::io::Read) -> std::io::Result<(Vec<u8>, u64)> {
    let mut h = blake3::Hasher::new();
    let mut buf = vec![0_u8; 256 * 1024];
    let mut n = 0_u64;
    loop {
        let k = f.read(&mut buf)?;
        if k == 0 {
            break;
        }
        h.update(&buf[..k]);
        n += k as u64;
    }
    Ok((h.finalize().as_bytes().to_vec(), n))
}

impl Store {
    /// Teach the classifier a term (a document type, a correspondent, a tag).
    pub fn taxonomy_add(&self, kind: &str, name: &str) -> Result<()> {
        let c = self.writer()?;
        c.execute(
            "INSERT OR IGNORE INTO term(kind,name) VALUES(?1,?2)",
            params![kind, name],
        )?;
        Ok(())
    }
}

/// A credential of a person's device (never the token).
#[derive(Clone, Debug)]
pub struct Device {
    pub id: i64,
    pub name: String,
    pub scope: String,
    pub owner: String,
    pub readonly: bool,
    pub created: i64,
    pub last_used: Option<i64>,
    pub revoked: bool,
    /// Unix seconds after which the credential is refused (`None`: never; only a row this build has not migrated).
    pub expires: Option<i64>,
}

impl Store {
    /// Register a device token (only its BLAKE3 is stored). `scope`: scopes joined by `+`. The owner is the first scope.
    pub fn add_device(&self, name: &str, scope: &str, token: &str) -> Result<i64> {
        let owner = scope.split('+').next().unwrap_or(scope).to_owned();
        self.add_device_for(name, scope, token, &owner, false)
    }

    /// Lifetime of a new device credential: a year, and 30 days for the installation owner's (`all`) one.
    pub fn device_lifetime_secs(scope: &str) -> i64 {
        if scope.split('+').any(|s| s == "all") {
            30 * 86_400
        } else {
            365 * 86_400
        }
    }

    /// A device that belongs to `owner` (the person: what `list` and `revoke` of a person are keyed on). `readonly`: it never writes.
    pub fn add_device_for(
        &self,
        name: &str,
        scope: &str,
        token: &str,
        owner: &str,
        readonly: bool,
    ) -> Result<i64> {
        let now = crate::time::now_secs();
        let c = self.writer()?;
        c.execute(
            "INSERT INTO device(name,scope,token_hash,created,owner,readonly,expires) VALUES(?1,?2,?3,?4,?5,?6,?7)",
            params![
                name,
                scope,
                blake3::hash(token.as_bytes()).as_bytes().as_slice(),
                now,
                owner,
                i64::from(readonly),
                now + Self::device_lifetime_secs(scope)
            ],
        )?;
        Ok(c.last_insert_rowid())
    }

    /// A device with no expiry (a row an older build wrote) gets one now, counted from the moment of the repair: the default lifetime
    /// of its scope, never less than 30 days, so the repair does not lock anybody out but nothing stays permanent. Returns how many
    /// rows it changed. No schema change: safe to run at every start, and the server also refuses such a row until it has run.
    pub fn repair_device_expiry(&self) -> Result<usize> {
        let now = crate::time::now_secs();
        let c = self.writer()?;
        let mut n = 0;
        let rows: Vec<(i64, String)> = {
            let mut q = c.prepare("SELECT id, scope FROM device WHERE expires IS NULL")?;
            q.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
                .collect::<std::result::Result<_, _>>()?
        };
        for (id, scope) in rows {
            n += c.execute(
                "UPDATE device SET expires=?2 WHERE id=?1 AND expires IS NULL",
                params![
                    id,
                    now + Self::device_lifetime_secs(&scope).max(30 * 86_400)
                ],
            )?;
        }
        Ok(n)
    }

    /// Test helper: make a device look like an old row without an expiry.
    #[doc(hidden)]
    pub fn clear_device_expiry_for_test(&self, id: i64) -> Result<()> {
        self.writer()?
            .execute("UPDATE device SET expires=NULL WHERE id=?1", params![id])?;
        Ok(())
    }

    /// (id, name, scope, created, last_used, revoked)
    #[allow(clippy::type_complexity)]
    pub fn devices(&self) -> Result<Vec<(i64, String, String, i64, Option<i64>, bool)>> {
        Ok(self
            .device_list()?
            .into_iter()
            .map(|d| (d.id, d.name, d.scope, d.created, d.last_used, d.revoked))
            .collect())
    }

    pub fn device_list(&self) -> Result<Vec<Device>> {
        self.read(|c| {
            let mut st = c.prepare(
                "SELECT id,name,scope,created,last_used,revoked,COALESCE(owner,''),readonly,expires FROM device ORDER BY id",
            )?;
            let v = st
                .query_map([], |r| {
                    Ok(Device {
                        id: r.get(0)?,
                        name: r.get(1)?,
                        scope: r.get(2)?,
                        created: r.get(3)?,
                        last_used: r.get(4)?,
                        revoked: r.get::<_, i64>(5)? != 0,
                        owner: r.get(6)?,
                        readonly: r.get::<_, i64>(7)? != 0,
                        expires: r.get(8)?,
                    })
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    /// Live devices that stop working within `within_secs` (including any already past, not yet revoked): (id, name, scope, expires).
    /// The report an owner reads before a credential quietly runs out.
    pub fn devices_expiring(&self, within_secs: i64) -> Result<Vec<(i64, String, String, i64)>> {
        let horizon = crate::time::now_secs() + within_secs;
        Ok(self
            .device_list()?
            .into_iter()
            .filter(|d| !d.revoked)
            .filter_map(|d| {
                d.expires
                    .filter(|e| *e <= horizon)
                    .map(|e| (d.id, d.name, d.scope, e))
            })
            .collect())
    }

    /// Does `person` own a live, writable device that reaches `scope` (directly or as `all`)?
    pub fn person_has_writable_device(&self, person: &str, scope: &str) -> bool {
        let now = crate::time::now_secs();
        self.device_list().unwrap_or_default().into_iter().any(|d| {
            !d.revoked
                && !d.readonly
                && d.owner == person
                && d.expires.is_none_or(|e| e > now)
                && d.scope.split('+').any(|s| s == scope || s == "all")
        })
    }

    /// Move a device's expiry (renewing it, or ending it now).
    pub fn set_device_expires(&self, id: i64, expires: i64) -> Result<bool> {
        let c = self.writer()?;
        Ok(c.execute(
            "UPDATE device SET expires=?2 WHERE id=?1",
            params![id, expires],
        )? > 0)
    }

    pub fn revoke_device(&self, id: i64) -> Result<bool> {
        let c = self.writer()?;
        Ok(c.execute("UPDATE device SET revoked=1 WHERE id=?1", [id])? > 0)
    }

    pub fn touch_device(&self, token: &str) {
        if let Ok(c) = self.writer() {
            let _ = c.execute(
                "UPDATE device SET last_used=?1 WHERE token_hash=?2",
                params![
                    crate::time::now_secs(),
                    blake3::hash(token.as_bytes()).as_bytes().as_slice()
                ],
            );
        }
    }
}

impl Store {
    /// Dead properties of an item (WebDAV `PROPPATCH`): (namespace, name, xml).
    pub fn dead_props(&self, item: i64) -> Result<Vec<(String, String, String)>> {
        self.read(|c| {
            let mut st = c.prepare_cached(
                "SELECT ns,name,xml FROM dead_prop WHERE item=?1 ORDER BY ns,name",
            )?;
            let v = st
                .query_map([item], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    pub fn set_dead_prop(&self, item: i64, ns: &str, name: &str, xml: Option<&str>) -> Result<()> {
        let c = self.writer()?;
        match xml {
            Some(x) => {
                if x.len() > DEAD_PROP_MAX_VALUE
                    || ns.len() > DEAD_PROP_MAX_NAME
                    || name.len() > DEAD_PROP_MAX_NAME
                {
                    return Err(Error::Other("property too large".into()));
                }
                // what this item holds already, not counting the one this call replaces
                let (n, bytes): (i64, i64) = c.query_row(
                    "SELECT count(*), coalesce(sum(length(xml)+length(ns)+length(name)),0) FROM dead_prop \
                     WHERE item=?1 AND NOT (ns=?2 AND name=?3)",
                    params![item, ns, name],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )?;
                if n >= DEAD_PROP_MAX_COUNT {
                    return Err(Error::Other("too many properties".into()));
                }
                let add = i64::try_from(x.len() + ns.len() + name.len()).unwrap_or(i64::MAX);
                if bytes.saturating_add(add) > DEAD_PROP_MAX_TOTAL {
                    return Err(Error::Other("properties of this item too large".into()));
                }
                c.execute(
                    "INSERT OR REPLACE INTO dead_prop(item,ns,name,xml) VALUES(?1,?2,?3,?4)",
                    params![item, ns, name, x],
                )?;
            }
            None => {
                c.execute(
                    "DELETE FROM dead_prop WHERE item=?1 AND ns=?2 AND name=?3",
                    params![item, ns, name],
                )?;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod wal_tests {
    use super::*;

    #[test]
    fn drop_after_a_read_leaves_no_wal() {
        let base = crate::testutil::tmpdir("wal-clean");
        let db = base.join(".eri").join("meta.sqlite");
        let s = Store::open(vec![("main".into(), base.clone())], StoreConfig::default()).unwrap();
        s.add_space("personal-alice", "personal", "alice", "main", None)
            .unwrap();
        s.read(|c| Ok(c.query_row("SELECT count(*) FROM space", [], |r| r.get::<_, i64>(0))?))
            .unwrap();
        drop(s);
        let wal = db.with_extension("sqlite-wal");
        assert!(
            !wal.exists() || std::fs::metadata(&wal).unwrap().len() == 0,
            "WAL left behind"
        );
    }
}
