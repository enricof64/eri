// SPDX-License-Identifier: MPL-2.0
//! THE commit path. Every writer goes through here, holding the one write connection.
//!
//! Order of a content commit (the file is truth, the DB follows):
//! 1. the bytes are staged in `.eri/tmp` of the volume (same filesystem), hashed, fsynced;
//! 2. preconditions (parent, name key, base revision, quota, free space) are checked;
//! 3. a `pending` row says what is about to happen to the tree (durable on its own);
//! 4. a replaced file is first reflinked/copied into `.eri/versions` (an independent inode);
//! 5. the staged file is renamed into place (atomic; `NOREPLACE` for a new name);
//! 6. one SQL transaction: item, version row, journal, folder revisions, the pending row removed;
//! 7. the folder is fsynced.
//!
//! A crash between 3 and 6 leaves a `pending` row: at start-up `recover` re-reads those paths from
//! the tree and the DB agrees with the tree again (`scan.rs`). Nothing is ever half-committed.

use crate::fsops::{self, CloneKind};
use crate::model::{Actor, Base, Error, Meta, Result, SpaceInfo, valid_name};
use crate::names::name_key;
use crate::store::{ITEM_COLS, Store, dev_ino, hash_file, mtime_ns, new_uid, row_meta};
use crate::time::{now_secs, stamp};
use rusqlite::{Connection, OptionalExtension, params};
use std::path::{Path, PathBuf};
use std::sync::atomic::Ordering;

/// A replaced target: the item, the version kept for it, the trash slot it went to (relative path, size).
type Replaced = (Meta, Option<String>, Option<(String, i64)>);

/// One trash entry: id, original path, size, is a folder, time.
pub type TrashRow = (i64, String, u64, bool, i64);

/// Options of a content commit.
pub struct Put<'a> {
    pub expected_size: Option<u64>,
    pub expected_hash: Option<&'a [u8]>,
    pub base: &'a Base,
    pub actor: &'a Actor,
    /// The id of the item this is a conflict copy of (never re-conflicted).
    pub conflict_of: Option<i64>,
}

impl<'a> Put<'a> {
    pub fn new(base: &'a Base, actor: &'a Actor) -> Put<'a> {
        Put {
            expected_size: None,
            expected_hash: None,
            base,
            actor,
            conflict_of: None,
        }
    }
}

fn check_base(cur: Option<&Meta>, base: &Base) -> Result<()> {
    match (base, cur) {
        (Base::Any, _) | (Base::IfNoneMatch, None) => Ok(()),
        (Base::IfNoneMatch, Some(m)) => Err(Error::Stale(Some(Box::new(m.clone())))),
        (Base::IfMatch(_), None) => Err(Error::Stale(None)),
        (Base::IfMatch(e), Some(m)) => {
            let e = e.trim().trim_start_matches("W/").trim_matches('"');
            if e == "*" || e == m.etag() {
                Ok(())
            } else {
                Err(Error::Stale(Some(Box::new(m.clone()))))
            }
        }
        (Base::Revs { content, place }, Some(m)) => {
            if content.is_some_and(|c| c != m.content_rev)
                || place.is_some_and(|p| p != m.place_rev)
            {
                Err(Error::Stale(Some(Box::new(m.clone()))))
            } else {
                Ok(())
            }
        }
        (Base::Revs { content, place }, None) => {
            if content.is_some() || place.is_some() {
                Err(Error::Stale(None))
            } else {
                Ok(())
            }
        }
    }
}

fn join(rel: &[String]) -> String {
    rel.join("/")
}

fn same_key(c: &Connection, parent: i64, name: &str) -> Result<Option<Meta>> {
    Ok(c.prepare_cached(&format!(
        "SELECT {ITEM_COLS} FROM item WHERE parent=?1 AND name_key=?2 AND deleted=0"
    ))?
    .query_row(params![parent, name_key(name)], row_meta)
    .optional()?)
}

fn ext_of(name: &str) -> &str {
    match name.rfind('.') {
        Some(i) if i > 0 && name.len() - i <= 12 => &name[i..],
        _ => "",
    }
}

impl Store {
    fn begin_pending(
        &self,
        c: &Connection,
        space: i64,
        op: &str,
        p1: &str,
        p2: Option<&str>,
        staged: Option<&Path>,
    ) -> Result<i64> {
        c.execute(
            "INSERT INTO pending(space,op,p1,p2,staged,ts) VALUES(?1,?2,?3,?4,?5,?6)",
            params![
                space,
                op,
                p1,
                p2,
                staged.map(|p| p.to_string_lossy().into_owned()),
                now_secs()
            ],
        )?;
        Ok(c.last_insert_rowid())
    }

    fn drop_pending(c: &Connection, id: i64) -> Result<()> {
        c.execute("DELETE FROM pending WHERE id=?1", [id])?;
        Ok(())
    }

    /// Copy the current content of `rel` into `.eri/versions` BEFORE it is replaced.
    /// Returns (path relative to `.eri/versions`, size).
    fn keep_version(&self, space: &SpaceInfo, rel: &[String], cur: &Meta) -> Result<String> {
        let src = self.phys(space, rel).ok_or(Error::InvalidName)?;
        let meta = self.meta_dir(&space.volume).ok_or(Error::NotFound)?;
        let mut dir = meta.join("versions").join(&space.name);
        for comp in rel {
            dir.push(comp);
        }
        std::fs::create_dir_all(&dir)?;
        let ext = ext_of(rel.last().map_or("", String::as_str));
        let base = format!("{}--r{}", stamp(now_secs()), cur.content_rev);
        let mut dst = dir.join(format!("{base}{ext}"));
        let mut n = 2;
        while dst.exists() {
            dst = dir.join(format!("{base}-{n}{ext}"));
            n += 1;
        }
        match fsops::reflink_or_copy(&src, &dst)? {
            CloneKind::Reflink => self.counters.reflinks.fetch_add(1, Ordering::Relaxed),
            CloneKind::Copy => self.counters.copies.fetch_add(1, Ordering::Relaxed),
        };
        let relv = dst.strip_prefix(meta.join("versions")).map_or_else(
            |_| dst.to_string_lossy().into_owned(),
            |p| p.to_string_lossy().into_owned(),
        );
        Ok(relv)
    }

    fn record_version(
        tx: &Connection,
        space: i64,
        cur: &Meta,
        rel: &str,
        actor: &Actor,
    ) -> Result<()> {
        tx.execute(
            "INSERT INTO version(space,item,rev,hash,rel,size,ts,actor) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
            params![
                space,
                cur.id,
                cur.content_rev,
                cur.hash,
                rel,
                i64::try_from(cur.size).unwrap_or(i64::MAX),
                now_secs(),
                actor.0
            ],
        )?;
        Ok(())
    }

    /// THE commit of file content. `staged` was fully written (and fsynced) by the caller.
    pub fn commit_put(
        &self,
        space: &SpaceInfo,
        rel: &[String],
        staged: &Path,
        o: &Put<'_>,
    ) -> Result<Meta> {
        let r = self.commit_put_inner(space, rel, staged, o);
        if r.is_err() {
            let _ = std::fs::remove_file(staged);
        }
        r
    }

    fn commit_put_inner(
        &self,
        space: &SpaceInfo,
        rel: &[String],
        staged: &Path,
        o: &Put<'_>,
    ) -> Result<Meta> {
        if rel.is_empty() || !rel.iter().all(|c| valid_name(c)) {
            return Err(Error::InvalidName);
        }
        let (hash, size) = hash_file(staged)?;
        if let Some(exp) = o.expected_size
            && exp != size
        {
            return Err(Error::SizeMismatch {
                expected: exp,
                got: size,
            });
        }
        if let Some(h) = o.expected_hash
            && h != hash.as_slice()
        {
            return Err(Error::HashMismatch);
        }
        let (name, parent_rel) = rel.split_last().ok_or(Error::NotFound)?;
        let mut conn = self.writer()?;
        let parent = Self::lookup_in(&conn, space.id, parent_rel)?
            .filter(|m| m.is_dir)
            .ok_or(Error::ParentMissing)?;
        let cur = same_key(&conn, parent.id, name)?;
        if let Some(m) = &cur
            && (&m.name != name || m.is_dir)
        {
            return Err(Error::NameExists);
        }
        check_base(cur.as_ref(), o.base)?;
        if let Some(c) = &cur
            && c.hash.as_deref() == Some(hash.as_slice())
        {
            // identical content: a no-op, ETag unchanged (Nextcloud bumps it, we do not)
            let _ = std::fs::remove_file(staged);
            self.counters.noops.fetch_add(1, Ordering::Relaxed);
            return Ok(c.clone());
        }
        self.quota_check(space, cur.as_ref().map_or(0, |c| c.size), size)?;
        let dest = self.phys(space, rel).ok_or(Error::InvalidName)?;
        let pend = self.begin_pending(&conn, space.id, "put", &join(rel), None, Some(staged))?;
        let version = match &cur {
            Some(c) => Some(self.keep_version(space, rel, c)?),
            None => None,
        };
        let placed = if cur.is_some() {
            std::fs::rename(staged, &dest)
        } else {
            fsops::rename_noreplace(staged, &dest)
        };
        if let Err(e) = placed {
            Self::drop_pending(&conn, pend)?;
            return Err(if e.kind() == std::io::ErrorKind::AlreadyExists {
                Error::NameExists
            } else {
                e.into()
            });
        }
        let md = std::fs::metadata(&dest)?;
        let (dev, ino) = dev_ino(&md);
        let tx = conn.transaction()?;
        let (id, op) = match &cur {
            Some(c) => {
                tx.execute(
                    "UPDATE item SET size=?1,mtime_ns=?2,hash=?3,content_rev=content_rev+1,dev=?4,ino=?5 WHERE id=?6",
                    params![i64::try_from(size).unwrap_or(i64::MAX), mtime_ns(&md), hash, dev, ino, c.id],
                )?;
                if let Some(v) = &version {
                    Self::record_version(&tx, space.id, c, v, o.actor)?;
                }
                (c.id, "content")
            }
            None => {
                tx.execute(
                    "INSERT INTO item(uid,space,parent,name,name_key,is_dir,size,mtime_ns,hash,dev,ino,conflict_of) VALUES(?1,?2,?3,?4,?5,0,?6,?7,?8,?9,?10,?11)",
                    params![
                        new_uid().as_slice(),
                        space.id,
                        parent.id,
                        name,
                        name_key(name),
                        i64::try_from(size).unwrap_or(i64::MAX),
                        mtime_ns(&md),
                        hash,
                        dev,
                        ino,
                        o.conflict_of
                    ],
                )?;
                (tx.last_insert_rowid(), "create")
            }
        };
        let m = Self::get_in(&tx, id)?.ok_or(Error::NotFound)?;
        Self::journal(&tx, &m, op, o.actor, &[parent.id])?;
        if self.cfg.auto_jobs {
            crate::jobs::enqueue_in(&tx, m.id, "dedup", &hash)?;
        }
        Self::drop_pending(&tx, pend)?;
        tx.commit()?;
        if let Some(d) = dest.parent() {
            let _ = fsops::fsync_dir(d);
        }
        self.counters.commits.fetch_add(1, Ordering::Relaxed);
        Ok(m)
    }

    pub fn commit_mkdir(&self, space: &SpaceInfo, rel: &[String], actor: &Actor) -> Result<Meta> {
        if rel.is_empty() || !rel.iter().all(|c| valid_name(c)) {
            return Err(Error::InvalidName);
        }
        let (name, parent_rel) = rel.split_last().ok_or(Error::NotFound)?;
        let mut conn = self.writer()?;
        let parent = Self::lookup_in(&conn, space.id, parent_rel)?
            .filter(|m| m.is_dir)
            .ok_or(Error::ParentMissing)?;
        if same_key(&conn, parent.id, name)?.is_some() {
            return Err(Error::NameExists);
        }
        let p = self.phys(space, rel).ok_or(Error::InvalidName)?;
        let pend = self.begin_pending(&conn, space.id, "mkdir", &join(rel), None, None)?;
        if let Err(e) = std::fs::create_dir(&p) {
            Self::drop_pending(&conn, pend)?;
            return Err(if e.kind() == std::io::ErrorKind::AlreadyExists {
                Error::NameExists
            } else {
                e.into()
            });
        }
        let md = std::fs::metadata(&p)?;
        let (dev, ino) = dev_ino(&md);
        let tx = conn.transaction()?;
        tx.execute(
            "INSERT INTO item(uid,space,parent,name,name_key,is_dir,mtime_ns,dev,ino) VALUES(?1,?2,?3,?4,?5,1,?6,?7,?8)",
            params![new_uid().as_slice(), space.id, parent.id, name, name_key(name), mtime_ns(&md), dev, ino],
        )?;
        let m = Self::get_in(&tx, tx.last_insert_rowid())?.ok_or(Error::NotFound)?;
        Self::journal(&tx, &m, "create", actor, &[parent.id, m.id])?;
        Self::drop_pending(&tx, pend)?;
        tx.commit()?;
        if let Some(d) = p.parent() {
            let _ = fsops::fsync_dir(d);
        }
        let m = self.get(m.id)?.unwrap_or(m);
        Ok(m)
    }

    /// Delete = move to `.eri/trash/<space>/<stamp>/<path>` and mark the subtree. Never a hard delete.
    pub fn commit_delete(
        &self,
        space: &SpaceInfo,
        rel: &[String],
        base: &Base,
        actor: &Actor,
    ) -> Result<Meta> {
        if rel.is_empty() {
            return Err(Error::InvalidName);
        }
        let mut conn = self.writer()?;
        let cur = Self::lookup_in(&conn, space.id, rel)?.ok_or(Error::NotFound)?;
        check_base(Some(&cur), base)?;
        let src = self.phys(space, rel).ok_or(Error::InvalidName)?;
        let meta = self.meta_dir(&space.volume).ok_or(Error::NotFound)?;
        let size: i64 = if cur.is_dir {
            conn.query_row(
                "WITH RECURSIVE sub(id) AS (SELECT ?1 UNION ALL SELECT item.id FROM item JOIN sub ON item.parent=sub.id WHERE item.deleted=0)
                 SELECT COALESCE(SUM(size),0) FROM item WHERE id IN (SELECT id FROM sub)",
                [cur.id],
                |r| r.get(0),
            )?
        } else {
            i64::try_from(cur.size).unwrap_or(i64::MAX)
        };
        let pend = self.begin_pending(&conn, space.id, "delete", &join(rel), None, None)?;
        let (trash_rel, dst) = Self::trash_target(&meta, &space.name, rel)?;
        if let Err(e) = fsops::rename_noreplace(&src, &dst) {
            Self::drop_pending(&conn, pend)?;
            return Err(e.into());
        }
        let tx = conn.transaction()?;
        tx.execute(
            "INSERT INTO trash(space,item,orig_path,rel,size,is_dir,ts) VALUES(?1,?2,?3,?4,?5,?6,?7)",
            params![space.id, cur.id, join(rel), trash_rel, size, i64::from(cur.is_dir), now_secs()],
        )?;
        let tid = tx.last_insert_rowid();
        tx.execute(
            "WITH RECURSIVE sub(id) AS (SELECT ?1 UNION ALL SELECT item.id FROM item JOIN sub ON item.parent=sub.id WHERE item.deleted=0)
             UPDATE item SET deleted=?2 WHERE id IN (SELECT id FROM sub)",
            params![cur.id, tid],
        )?;
        // the journal row reads the item, which is now "deleted": build it from `cur`
        Self::journal(&tx, &cur, "delete", actor, &[cur.parent])?;
        Self::drop_pending(&tx, pend)?;
        tx.commit()?;
        if let Some(d) = src.parent() {
            let _ = fsops::fsync_dir(d);
        }
        Ok(cur)
    }

    /// `.eri/trash/<space>/<stamp>[-n]/<path>`: returns (path relative to `.eri/trash`, absolute path).
    fn trash_target(meta: &Path, space: &str, rel: &[String]) -> Result<(String, PathBuf)> {
        let st = stamp(now_secs());
        let mut n = 1;
        loop {
            let slot = if n == 1 {
                st.clone()
            } else {
                format!("{st}-{n}")
            };
            let mut dst = meta.join("trash").join(space).join(&slot);
            for c in rel {
                dst.push(c);
            }
            if !dst.exists() {
                if let Some(p) = dst.parent() {
                    std::fs::create_dir_all(p)?;
                }
                let mut r = format!("{space}/{slot}");
                for c in rel {
                    r.push('/');
                    r.push_str(c);
                }
                return Ok((r, dst));
            }
            n += 1;
            if n > 1000 {
                return Err(Error::Other("trash slot exhausted".into()));
            }
        }
    }

    /// Move or rename, always on the item id (never delete+add). `replace`: WebDAV `Overwrite: T`,
    /// the replaced target is kept (a version for a file, the trash for a folder).
    pub fn commit_move(
        &self,
        space: &SpaceInfo,
        from: &[String],
        to: &[String],
        replace: bool,
        base: &Base,
        actor: &Actor,
    ) -> Result<Meta> {
        if from.is_empty() || to.is_empty() || !to.iter().all(|c| valid_name(c)) {
            return Err(Error::InvalidName);
        }
        let (name, parent_rel) = to.split_last().ok_or(Error::NotFound)?;
        let mut conn = self.writer()?;
        let cur = Self::lookup_in(&conn, space.id, from)?.ok_or(Error::NotFound)?;
        check_base(Some(&cur), base)?;
        let parent = Self::lookup_in(&conn, space.id, parent_rel)?
            .filter(|m| m.is_dir)
            .ok_or(Error::ParentMissing)?;
        // a folder cannot become its own descendant
        let mut p = parent.id;
        let mut guard = 0;
        while p > 0 && guard < 4096 {
            if p == cur.id {
                return Err(Error::Cycle);
            }
            p = conn.query_row("SELECT parent FROM item WHERE id=?1", [p], |r| r.get(0))?;
            guard += 1;
        }
        let target = same_key(&conn, parent.id, name)?;
        let src = self.phys(space, from).ok_or(Error::InvalidName)?;
        let dst = self.phys(space, to).ok_or(Error::InvalidName)?;
        let meta = self.meta_dir(&space.volume).ok_or(Error::NotFound)?;
        let pend =
            self.begin_pending(&conn, space.id, "move", &join(from), Some(&join(to)), None)?;
        let mut replaced: Option<Replaced> = None;
        let res: Result<()> = (|| {
            match &target {
                Some(t) if t.id == cur.id => {
                    // rename that only changes case or Unicode form: an explicit move of the same item
                    std::fs::rename(&src, &dst)?;
                }
                Some(t) => {
                    if !replace {
                        return Err(Error::NameExists);
                    }
                    if t.is_dir || cur.is_dir {
                        let (trel, tpath) = Self::trash_target(&meta, &space.name, to)?;
                        fsops::rename_noreplace(&dst, &tpath)?;
                        replaced = Some((
                            t.clone(),
                            None,
                            Some((trel, i64::try_from(t.size).unwrap_or(0))),
                        ));
                        fsops::rename_noreplace(&src, &dst)?;
                    } else {
                        let v = self.keep_version(space, to, t)?;
                        replaced = Some((t.clone(), Some(v), None));
                        std::fs::rename(&src, &dst)?;
                    }
                }
                None => fsops::rename_noreplace(&src, &dst)?,
            }
            Ok(())
        })();
        if let Err(e) = res {
            if replaced.is_none() {
                Self::drop_pending(&conn, pend)?;
            }
            return Err(e);
        }
        let tx = conn.transaction()?;
        if let Some((t, version, trash)) = &replaced {
            if let Some(v) = version {
                Self::record_version(&tx, space.id, t, v, actor)?;
                tx.execute("UPDATE item SET deleted=-1 WHERE id=?1", [t.id])?;
            }
            if let Some((trel, size)) = trash {
                tx.execute(
                    "INSERT INTO trash(space,item,orig_path,rel,size,is_dir,ts) VALUES(?1,?2,?3,?4,?5,?6,?7)",
                    params![space.id, t.id, join(to), trel, size, i64::from(t.is_dir), now_secs()],
                )?;
                let tid = tx.last_insert_rowid();
                tx.execute(
                    "WITH RECURSIVE sub(id) AS (SELECT ?1 UNION ALL SELECT item.id FROM item JOIN sub ON item.parent=sub.id WHERE item.deleted=0)
                     UPDATE item SET deleted=?2 WHERE id IN (SELECT id FROM sub)",
                    params![t.id, tid],
                )?;
            }
            Self::journal(&tx, t, "delete", actor, &[])?;
        }
        tx.execute(
            "UPDATE item SET parent=?1,name=?2,name_key=?3,place_rev=place_rev+1 WHERE id=?4",
            params![parent.id, name, name_key(name), cur.id],
        )?;
        let m = Self::get_in(&tx, cur.id)?.ok_or(Error::NotFound)?;
        Self::journal(&tx, &m, "move", actor, &[parent.id, cur.parent])?;
        Self::drop_pending(&tx, pend)?;
        tx.commit()?;
        for d in [dst.parent(), src.parent()].into_iter().flatten() {
            let _ = fsops::fsync_dir(d);
        }
        Ok(m)
    }

    /// Copy of a FILE through the same commit path (reflink into staging, then `commit_put`).
    pub fn commit_copy(
        &self,
        space: &SpaceInfo,
        from: &[String],
        to: &[String],
        actor: &Actor,
    ) -> Result<Meta> {
        let cur = self.lookup(space.id, from)?.ok_or(Error::NotFound)?;
        if cur.is_dir {
            return Err(Error::NameExists);
        }
        let st = self.stage_path(space);
        fsops::reflink_or_copy(&self.phys(space, from).ok_or(Error::InvalidName)?, &st)?;
        self.commit_put(space, to, &st, &Put::new(&Base::Any, actor))
    }

    /// Put a trashed item back where it was. `NameExists` if the name is taken now.
    pub fn restore_trash(&self, space: &SpaceInfo, trash_id: i64, actor: &Actor) -> Result<Meta> {
        let mut conn = self.writer()?;
        let (item, orig, trel): (i64, String, String) = conn
            .query_row(
                "SELECT item,orig_path,rel FROM trash WHERE id=?1 AND space=?2",
                params![trash_id, space.id],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .optional()?
            .ok_or(Error::NotFound)?;
        let rel: Vec<String> = orig.split('/').map(str::to_owned).collect();
        let (name, parent_rel) = rel.split_last().ok_or(Error::NotFound)?;
        let parent = Self::lookup_in(&conn, space.id, parent_rel)?
            .filter(|m| m.is_dir)
            .ok_or(Error::ParentMissing)?;
        if same_key(&conn, parent.id, name)?.is_some() {
            return Err(Error::NameExists);
        }
        let meta = self.meta_dir(&space.volume).ok_or(Error::NotFound)?;
        let src = meta.join("trash").join(&trel);
        let dst = self.phys(space, &rel).ok_or(Error::InvalidName)?;
        let pend = self.begin_pending(&conn, space.id, "restore", &orig, None, None)?;
        if let Err(e) = fsops::rename_noreplace(&src, &dst) {
            Self::drop_pending(&conn, pend)?;
            return Err(if e.kind() == std::io::ErrorKind::AlreadyExists {
                Error::NameExists
            } else {
                e.into()
            });
        }
        let tx = conn.transaction()?;
        tx.execute("UPDATE item SET deleted=0 WHERE deleted=?1", [trash_id])?;
        tx.execute("DELETE FROM trash WHERE id=?1", [trash_id])?;
        let m: Meta = tx.query_row(
            &format!("SELECT {ITEM_COLS} FROM item WHERE id=?1"),
            [item],
            row_meta,
        )?;
        Self::journal(&tx, &m, "restore", actor, &[m.parent])?;
        Self::drop_pending(&tx, pend)?;
        tx.commit()?;
        Ok(m)
    }

    /// Bring a kept version back as the current content (the current content becomes a version).
    pub fn restore_version(
        &self,
        space: &SpaceInfo,
        version_id: i64,
        actor: &Actor,
    ) -> Result<Meta> {
        let (item, relv): (i64, String) = self
            .read(|c| {
                Ok(c.query_row(
                    "SELECT item,rel FROM version WHERE id=?1 AND space=?2",
                    params![version_id, space.id],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )
                .optional()?)
            })?
            .ok_or(Error::NotFound)?;
        let m = self.get(item)?.ok_or(Error::NotFound)?;
        let rel = self.path_of(m.id)?;
        let meta = self.meta_dir(&space.volume).ok_or(Error::NotFound)?;
        let st = self.stage_path(space);
        fsops::reflink_or_copy(&meta.join("versions").join(relv), &st)?;
        self.commit_put(space, &rel, &st, &Put::new(&Base::Any, actor))
    }

    /// Versions of an item, newest first: (id, rev, size, ts).
    pub fn versions(&self, item: i64) -> Result<Vec<(i64, i64, u64, i64)>> {
        self.read(|c| {
            let mut st = c.prepare_cached(
                "SELECT id,rev,size,ts FROM version WHERE item=?1 ORDER BY ts DESC, id DESC",
            )?;
            let v = st
                .query_map([item], |r| {
                    Ok((
                        r.get(0)?,
                        r.get(1)?,
                        u64::try_from(r.get::<_, i64>(2)?).unwrap_or(0),
                        r.get(3)?,
                    ))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    /// Trash of a space, newest first: (id, original path, size, is_dir, ts).
    pub fn trash_list(&self, space: i64) -> Result<Vec<TrashRow>> {
        self.read(|c| {
            let mut st = c.prepare_cached("SELECT id,orig_path,size,is_dir,ts FROM trash WHERE space=?1 ORDER BY ts DESC, id DESC")?;
            let v = st
                .query_map([space], |r| {
                    Ok((
                        r.get(0)?,
                        r.get(1)?,
                        u64::try_from(r.get::<_, i64>(2)?).unwrap_or(0),
                        r.get::<_, i64>(3)? != 0,
                        r.get(4)?,
                    ))
                })?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    /// Physical file of a version (for a download).
    pub fn version_path(&self, space: &SpaceInfo, version_id: i64) -> Result<PathBuf> {
        let relv: String = self
            .read(|c| {
                Ok(c.query_row(
                    "SELECT rel FROM version WHERE id=?1 AND space=?2",
                    params![version_id, space.id],
                    |r| r.get(0),
                )
                .optional()?)
            })?
            .ok_or(Error::NotFound)?;
        Ok(self
            .meta_dir(&space.volume)
            .ok_or(Error::NotFound)?
            .join("versions")
            .join(relv))
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::store::StoreConfig;
    use crate::testutil::tmpdir;

    pub(crate) fn mk() -> (PathBuf, Store, SpaceInfo) {
        let base = tmpdir("commit");
        let s = Store::open(vec![("main".into(), base.clone())], StoreConfig::default()).unwrap();
        let sp = s
            .add_space("personal-alice", "personal", "alice", "main", None)
            .unwrap();
        (base, s, sp)
    }
    fn rel(p: &str) -> Vec<String> {
        p.split('/').map(str::to_owned).collect()
    }
    pub(crate) fn put(
        s: &Store,
        sp: &SpaceInfo,
        path: &str,
        data: &[u8],
        base: &Base,
    ) -> Result<Meta> {
        let st = s.stage_path(sp);
        std::fs::write(&st, data).unwrap();
        let a = Actor::new("test");
        s.commit_put(sp, &rel(path), &st, &Put::new(base, &a))
    }

    #[test]
    fn put_replace_keeps_a_version_and_bumps_the_revision() {
        let (base, s, sp) = mk();
        let m1 = put(&s, &sp, "a.txt", b"one", &Base::Any).unwrap();
        assert_eq!(m1.content_rev, 1);
        let same = put(&s, &sp, "a.txt", b"one", &Base::Any).unwrap();
        assert_eq!(same.etag(), m1.etag(), "identical content is a no-op");
        let stale = put(&s, &sp, "a.txt", b"two", &Base::IfMatch("9-dead".into()));
        assert!(matches!(stale, Err(Error::Stale(_))));
        let m2 = put(&s, &sp, "a.txt", b"two", &Base::IfMatch(m1.etag())).unwrap();
        assert_eq!(m2.content_rev, 2);
        assert_eq!(
            std::fs::read(base.join("spaces/personal-alice/a.txt")).unwrap(),
            b"two"
        );
        let v = s.versions(m2.id).unwrap();
        assert_eq!(v.len(), 1);
        let vp = s.version_path(&sp, v[0].0).unwrap();
        assert_eq!(std::fs::read(vp).unwrap(), b"one");
        // the journal follows
        let (ch, head) = s.changes(sp.id, sp.epoch, 0, 100).unwrap();
        assert_eq!(head, 2);
        assert_eq!(
            ch.iter().map(|c| c.op.as_str()).collect::<Vec<_>>(),
            ["create", "content"]
        );
    }

    #[test]
    fn a_version_survives_an_in_place_write_to_the_live_file() {
        let (base, s, sp) = mk();
        put(&s, &sp, "doc.txt", b"original", &Base::Any).unwrap();
        let m = put(&s, &sp, "doc.txt", b"second", &Base::Any).unwrap();
        // an external writer edits the live file in place (shell, rsync --inplace)
        std::fs::OpenOptions::new()
            .write(true)
            .open(base.join("spaces/personal-alice/doc.txt"))
            .unwrap();
        std::fs::write(base.join("spaces/personal-alice/doc.txt"), b"EXTERNAL").unwrap();
        let v = s.versions(m.id).unwrap();
        assert_eq!(
            std::fs::read(s.version_path(&sp, v[0].0).unwrap()).unwrap(),
            b"original"
        );
    }

    #[test]
    fn size_and_hash_mismatch_never_commit() {
        let (base, s, sp) = mk();
        let st = s.stage_path(&sp);
        std::fs::write(&st, b"short").unwrap();
        let a = Actor::new("t");
        let mut o = Put::new(&Base::Any, &a);
        o.expected_size = Some(100);
        assert!(matches!(
            s.commit_put(&sp, &rel("t.bin"), &st, &o),
            Err(Error::SizeMismatch { .. })
        ));
        assert!(!base.join("spaces/personal-alice/t.bin").exists());
        let st = s.stage_path(&sp);
        std::fs::write(&st, b"short").unwrap();
        let bad = [0_u8; 32];
        let mut o = Put::new(&Base::Any, &a);
        o.expected_hash = Some(&bad);
        assert!(matches!(
            s.commit_put(&sp, &rel("t.bin"), &st, &o),
            Err(Error::HashMismatch)
        ));
        assert_eq!(std::fs::read_dir(base.join(".eri/tmp")).unwrap().count(), 0);
    }

    #[test]
    fn case_variant_is_409_and_rename_only_case_is_a_move() {
        let (base, s, sp) = mk();
        put(&s, &sp, "report.pdf", b"x", &Base::Any).unwrap();
        assert!(matches!(
            put(&s, &sp, "Report.pdf", b"y", &Base::Any),
            Err(Error::NameExists)
        ));
        let a = Actor::new("t");
        let m = s
            .commit_move(
                &sp,
                &rel("report.pdf"),
                &rel("Report.pdf"),
                false,
                &Base::Any,
                &a,
            )
            .unwrap();
        assert_eq!((m.name.as_str(), m.place_rev), ("Report.pdf", 2));
        assert!(base.join("spaces/personal-alice/Report.pdf").exists());
        assert!(!base.join("spaces/personal-alice/report.pdf").exists());
    }

    #[test]
    fn cycle_refused_delete_goes_to_trash_and_restores() {
        let (base, s, sp) = mk();
        let a = Actor::new("t");
        s.commit_mkdir(&sp, &rel("A"), &a).unwrap();
        s.commit_mkdir(&sp, &rel("A/B"), &a).unwrap();
        assert!(matches!(
            s.commit_move(&sp, &rel("A"), &rel("A/B/A"), false, &Base::Any, &a),
            Err(Error::Cycle)
        ));
        put(&s, &sp, "A/B/f", b"z", &Base::Any).unwrap();
        s.commit_delete(&sp, &rel("A"), &Base::Any, &a).unwrap();
        assert!(!base.join("spaces/personal-alice/A").exists());
        assert!(s.lookup(sp.id, &rel("A/B/f")).unwrap().is_none());
        let t = s.trash_list(sp.id).unwrap();
        assert_eq!(t.len(), 1);
        let on_disk = std::fs::read_dir(base.join(".eri/trash/personal-alice"))
            .unwrap()
            .next()
            .unwrap()
            .unwrap();
        assert!(on_disk.path().join("A/B/f").exists());
        s.restore_trash(&sp, t[0].0, &a).unwrap();
        assert_eq!(
            std::fs::read(base.join("spaces/personal-alice/A/B/f")).unwrap(),
            b"z"
        );
        assert!(s.lookup(sp.id, &rel("A/B/f")).unwrap().is_some());
    }

    #[test]
    fn an_untracked_file_is_never_clobbered() {
        let (base, s, sp) = mk();
        std::fs::write(base.join("spaces/personal-alice/ext.txt"), b"external").unwrap();
        assert!(matches!(
            put(&s, &sp, "ext.txt", b"mine", &Base::Any),
            Err(Error::NameExists)
        ));
        assert_eq!(
            std::fs::read(base.join("spaces/personal-alice/ext.txt")).unwrap(),
            b"external"
        );
    }

    #[test]
    fn quota_is_checked_before_the_bytes_land() {
        let (base, s, _sp) = mk();
        s.set_quota("personal-alice", Some(10)).unwrap();
        let sp = s.space("personal-alice").unwrap();
        put(&s, &sp, "a", b"12345678", &Base::Any).unwrap();
        assert!(matches!(
            put(&s, &sp, "b", b"1234", &Base::Any),
            Err(Error::Quota { .. })
        ));
        assert!(!base.join("spaces/personal-alice/b").exists());
        // replacing counts the old size as freed
        put(&s, &sp, "a", b"1234567890", &Base::Any).unwrap();
    }

    #[test]
    fn if_none_match_and_revs_bases() {
        let (_b, s, sp) = mk();
        let m = put(&s, &sp, "n", b"1", &Base::IfNoneMatch).unwrap();
        assert!(matches!(
            put(&s, &sp, "n", b"2", &Base::IfNoneMatch),
            Err(Error::Stale(_))
        ));
        let r = Base::Revs {
            content: Some(m.content_rev + 5),
            place: None,
        };
        assert!(matches!(put(&s, &sp, "n", b"2", &r), Err(Error::Stale(_))));
        let r = Base::Revs {
            content: Some(m.content_rev),
            place: Some(m.place_rev),
        };
        put(&s, &sp, "n", b"2", &r).unwrap();
    }

    #[test]
    fn move_replace_keeps_the_target_as_a_version() {
        let (base, s, sp) = mk();
        put(&s, &sp, "a", b"AAA", &Base::Any).unwrap();
        let b = put(&s, &sp, "b", b"BBB", &Base::Any).unwrap();
        let a = Actor::new("t");
        assert!(matches!(
            s.commit_move(&sp, &rel("a"), &rel("b"), false, &Base::Any, &a),
            Err(Error::NameExists)
        ));
        s.commit_move(&sp, &rel("a"), &rel("b"), true, &Base::Any, &a)
            .unwrap();
        assert_eq!(
            std::fs::read(base.join("spaces/personal-alice/b")).unwrap(),
            b"AAA"
        );
        let v = s.versions(b.id).unwrap();
        assert_eq!(
            std::fs::read(s.version_path(&sp, v[0].0).unwrap()).unwrap(),
            b"BBB"
        );
    }

    #[test]
    fn dir_rev_climbs_the_folder_chain() {
        let (_b, s, sp) = mk();
        let a = Actor::new("t");
        let d1 = s.commit_mkdir(&sp, &rel("d1"), &a).unwrap();
        s.commit_mkdir(&sp, &rel("d1/d2"), &a).unwrap();
        let before = s.get(d1.id).unwrap().unwrap().dir_rev;
        put(&s, &sp, "d1/d2/f", b"x", &Base::Any).unwrap();
        let after = s.get(d1.id).unwrap().unwrap().dir_rev;
        assert!(after > before);
        let root = s.get(sp.root_item).unwrap().unwrap();
        assert_eq!(root.dir_rev, after);
    }

    #[test]
    fn two_spaces_are_independent_trees() {
        let (base, s, a) = mk();
        let b = s
            .add_space("personal-bob", "personal", "bob", "main", None)
            .unwrap();
        put(&s, &a, "same.txt", b"alice", &Base::Any).unwrap();
        put(&s, &b, "same.txt", b"bob", &Base::Any).unwrap();
        assert_eq!(
            std::fs::read(base.join("spaces/personal-bob/same.txt")).unwrap(),
            b"bob"
        );
        assert_eq!(s.lookup(a.id, &rel("same.txt")).unwrap().unwrap().size, 5);
        assert_eq!(s.lookup(b.id, &rel("same.txt")).unwrap().unwrap().size, 3);
        // each journal counts for itself
        assert_eq!(s.changes(a.id, a.epoch, 0, 10).unwrap().1, 1);
        assert_eq!(s.changes(b.id, b.epoch, 0, 10).unwrap().1, 1);
    }
}
