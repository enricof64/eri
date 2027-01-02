// SPDX-License-Identifier: MPL-2.0
//! THE commit path. Every writer goes through here, holding the one write connection.
//!
//! Order of a content commit (the file is truth, the DB follows; spec 0991):
//! 1. the bytes are staged in `.eri/tmp` of the volume (same filesystem), hashed, fsynced;
//! 2. preconditions (parent, name key, base revision, quota, free space, the live file still
//!    matches the index) are checked;
//! 3. the INTENT (`pending` row: paths, old and new hash, version slot) is committed, durable
//!    (`synchronous=FULL`) before the tree is touched;
//! 4. a replaced file is first reflinked/copied into `.eri/versions`, and the copy and the
//!    directories it created are fsynced;
//! 5. the staged file is renamed into place (atomic; `NOREPLACE` for a new name);
//! 6. the directories are fsynced (an error here is an error, not ignored);
//! 7. one SQL transaction: item, version row, journal, folder revisions, operation result, the
//!    intent removed.
//!
//! A crash anywhere between 3 and 7 leaves the intent: `intent.rs` decides roll back or roll
//! forward from the staged file and the hash of the live one, before the server serves anything.
//! Delete, move, mkdir and restore follow the same shape. The tests in this file break every
//! boundary (`intent::Point`) and check the outcome is the old or the new version, never neither.

use crate::fsops::{self, CloneKind};
use crate::intent::{Anomaly, Intent, OpCtx, is_crash};
use crate::model::{Actor, Base, Error, Meta, Result, SpaceInfo, valid_name};
use crate::names::name_key;
use crate::store::{ITEM_COLS, Store, dev_ino, hash_file, mtime_ns, row_meta};
use crate::time::{now_secs, stamp};
use rusqlite::{Connection, OptionalExtension, params};
use std::path::{Path, PathBuf};
use std::sync::atomic::Ordering;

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
    /// Client operation id: a retry returns the stored result instead of writing twice.
    pub op: Option<&'a OpCtx>,
}

impl<'a> Put<'a> {
    pub fn new(base: &'a Base, actor: &'a Actor) -> Put<'a> {
        Put {
            expected_size: None,
            expected_hash: None,
            base,
            actor,
            conflict_of: None,
            op: None,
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
        (
            Base::Revs {
                content,
                place,
                item,
            },
            Some(m),
        ) => {
            // identity first: a recreated name is another item, whatever its revisions say
            if item.is_some_and(|u| u != m.uid) {
                return Err(Error::ItemMismatch(Some(Box::new(m.clone()))));
            }
            if content.is_some_and(|c| c != m.content_rev)
                || place.is_some_and(|p| p != m.place_rev)
            {
                Err(Error::Stale(Some(Box::new(m.clone()))))
            } else {
                Ok(())
            }
        }
        (
            Base::Revs {
                content,
                place,
                item,
            },
            None,
        ) => {
            if content.is_some() || place.is_some() || item.is_some() {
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

/// How a delete of a folder is guarded: a recursive delete must name the folder revision the
/// caller saw, so a folder that gained files since cannot be wiped blind.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DirGuard {
    /// No check (WebDAV `DELETE` without a precondition is ordinary client behaviour).
    None,
    /// The native API: `Some(rev)` must equal the folder's `dir_rev`; `None` is refused when the
    /// folder is not empty.
    Required(Option<i64>),
    /// The native API with `as_of`: the caller names the journal position it has seen (`epoch`, `seq`). Nothing below the folder may
    /// have changed after it (409 `changed_since`), otherwise the delete goes ahead even when the folder is not empty. `seen`, when
    /// given, is the `Required(Some(_))` check as well. A position older than the journal horizon, or of another epoch, is `Resync`.
    Since {
        seen: Option<i64>,
        epoch: i64,
        seq: i64,
    },
}

/// Most descendants a `changed_since` answer names.
pub const CHANGED_LIST_MAX: usize = 20;

impl Store {
    /// Copy-on-replace slot: the file `.eri/versions/<space>/<path>/<stamp>--r<rev>[-n]<ext>`,
    /// chosen (not created) so the intent can name it before anything is written.
    fn plan_version(
        &self,
        space: &SpaceInfo,
        rel: &[String],
        cur: &Meta,
    ) -> Result<(PathBuf, String)> {
        let meta = self.meta_dir(&space.volume).ok_or(Error::NotFound)?;
        let mut dir = meta.join("versions").join(&space.name);
        for comp in rel {
            dir.push(comp);
        }
        let ext = ext_of(rel.last().map_or("", String::as_str));
        let base = format!("{}--r{}", stamp(now_secs()), cur.content_rev);
        let mut dst = dir.join(format!("{base}{ext}"));
        let mut n = 2;
        while dst.exists() {
            dst = dir.join(format!("{base}-{n}{ext}"));
            n += 1;
        }
        let relv = dst.strip_prefix(meta.join("versions")).map_or_else(
            |_| dst.to_string_lossy().into_owned(),
            |p| p.to_string_lossy().into_owned(),
        );
        Ok((dst, relv))
    }

    /// Write the version copy of `src` to `dst` and make it, and every directory it needed, durable.
    fn write_version(&self, space: &SpaceInfo, src: &Path, dst: &Path) -> Result<()> {
        let meta = self.meta_dir(&space.volume).ok_or(Error::NotFound)?;
        let vroot = meta.join("versions");
        let dir = dst.parent().ok_or(Error::InvalidName)?;
        fsops::create_dir_all_durable(&vroot, dir)?;
        crate::fault!(self, VersionCopy);
        match fsops::reflink_or_copy(src, dst)? {
            CloneKind::Reflink => self.counters.reflinks.fetch_add(1, Ordering::Relaxed),
            CloneKind::Copy => self.counters.copies.fetch_add(1, Ordering::Relaxed),
        };
        fsops::fsync_dir(dir)?;
        crate::fault!(self, VersionDone);
        Ok(())
    }

    pub(crate) fn record_version(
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

    /// The live file must still be what the index says (spec 0991, "external writers"). A stat that
    /// differs from the row is hashed; a different hash is an out-of-band write: the commit is
    /// refused with 409 `external_change`, the bytes are left alone and the change is reported.
    fn check_live(
        &self,
        conn: &Connection,
        space: &SpaceInfo,
        rel: &[String],
        cur: &Meta,
    ) -> Result<()> {
        let p = self.phys(space, rel).ok_or(Error::InvalidName)?;
        let shown = join(rel);
        let md = match std::fs::metadata(&p) {
            Ok(m) => m,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                Self::record_anomaly(
                    conn,
                    &Anomaly {
                        space: space.id,
                        kind: "external_missing",
                        path: &shown,
                        item: Some(cur.id),
                        expected: cur.hash.as_deref(),
                        found: None,
                        detail: "the file vanished outside ERI Files",
                    },
                )?;
                return Err(Error::ExternalChange(shown));
            }
            Err(e) => return Err(e.into()),
        };
        let (_, ino) = dev_ino(&md);
        if md.len() == cur.size && mtime_ns(&md) == cur.mtime_ns && ino == cur.ino {
            return Ok(());
        }
        let Some(expected) = &cur.hash else {
            return Ok(()); // adopted and not hashed yet: nothing to compare with
        };
        let (h, _) = hash_file(&p)?;
        if &h == expected {
            return Ok(()); // touched, not changed
        }
        Self::record_anomaly(
            conn,
            &Anomaly {
                space: space.id,
                kind: "external_change",
                path: &shown,
                item: Some(cur.id),
                expected: Some(expected),
                found: Some(&h),
                detail: "the content changed outside ERI Files",
            },
        )?;
        Err(Error::ExternalChange(shown))
    }

    /// An ordinary (non-crash) error after the intent: decide it exactly as recovery would. A step
    /// that already dropped its own intent (nothing of ours happened) has nothing left to decide.
    fn settle(&self, conn: &mut Connection, it: &Intent, e: Error) -> Error {
        if !is_crash(&e) {
            let still: bool = conn
                .query_row(
                    "SELECT EXISTS(SELECT 1 FROM pending WHERE id=?1)",
                    [it.id],
                    |r| r.get(0),
                )
                .unwrap_or(false);
            if still {
                let _ = self.resolve_intent(conn, it);
            }
        }
        e
    }

    /// THE commit of file content. `staged` was fully written by the caller (it is fsynced here).
    pub fn commit_put(
        &self,
        space: &SpaceInfo,
        rel: &[String],
        staged: &Path,
        o: &Put<'_>,
    ) -> Result<Meta> {
        let r = self.commit_put_inner(space, rel, staged, o);
        if let Err(e) = &r
            && !is_crash(e)
        {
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
        if let Some(op) = o.op
            && let Some(m) = Self::replay_in(&conn, space.id, op)?
        {
            let _ = std::fs::remove_file(staged);
            return Ok(m);
        }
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
        if let Some(c) = &cur {
            self.check_live(&conn, space, rel, c)?;
        }
        crate::fault!(self, StagedSync);
        fsops::sync_file(staged)?;

        let mut it = Intent::new(space.id, "put", &join(rel), o.actor, o.op);
        it.staged = Some(staged.to_string_lossy().into_owned());
        it.item = cur.as_ref().map(|c| c.id);
        it.item2 = o.conflict_of;
        it.old_hash = cur.as_ref().and_then(|c| c.hash.clone());
        it.new_hash = Some(hash);
        it.new_size = Some(i64::try_from(size).unwrap_or(i64::MAX));
        let version = match &cur {
            Some(c) => Some(self.plan_version(space, rel, c)?),
            None => None,
        };
        it.version_rel = version.as_ref().map(|v| v.1.clone());
        it.insert(&conn)?;
        crate::fault!(self, Intent);

        let steps = (|| -> Result<Meta> {
            if let Some((vdst, _)) = &version {
                self.write_version(space, &dest, vdst)?;
            }
            crate::fault!(self, Rename);
            // the destination is in the user's tree: its directories are entered one by one without following a link
            let placed =
                fsops::rename_beneath(None, staged, Some(&space.root), &dest, cur.is_none());
            if let Err(e) = placed {
                return Err(if e.kind() == std::io::ErrorKind::AlreadyExists {
                    Error::NameExists
                } else {
                    e.into()
                });
            }
            crate::fault!(self, Renamed);
            crate::fault!(self, DirSync);
            fsops::fsync_dir(dest.parent().ok_or(Error::InvalidName)?)?;
            crate::fault!(self, DirSynced);
            let md = std::fs::metadata(&dest)?;
            let tx = conn.transaction()?;
            let m = self.finalize_put(&tx, &it, parent.id, name, cur.as_ref(), &md)?;
            tx.commit()?;
            Ok(m)
        })();
        match steps {
            Ok(m) => {
                self.counters.commits.fetch_add(1, Ordering::Relaxed);
                Ok(m)
            }
            Err(e) => Err(self.settle(&mut conn, &it, e)),
        }
    }

    pub fn commit_mkdir(&self, space: &SpaceInfo, rel: &[String], actor: &Actor) -> Result<Meta> {
        self.commit_mkdir_op(space, rel, actor, None)
    }

    pub fn commit_mkdir_op(
        &self,
        space: &SpaceInfo,
        rel: &[String],
        actor: &Actor,
        op: Option<&OpCtx>,
    ) -> Result<Meta> {
        if rel.is_empty() || !rel.iter().all(|c| valid_name(c)) {
            return Err(Error::InvalidName);
        }
        let (name, parent_rel) = rel.split_last().ok_or(Error::NotFound)?;
        let mut conn = self.writer()?;
        if let Some(op) = op
            && let Some(m) = Self::replay_in(&conn, space.id, op)?
        {
            return Ok(m);
        }
        let parent = Self::lookup_in(&conn, space.id, parent_rel)?
            .filter(|m| m.is_dir)
            .ok_or(Error::ParentMissing)?;
        if same_key(&conn, parent.id, name)?.is_some() {
            return Err(Error::NameExists);
        }
        let p = self.phys(space, rel).ok_or(Error::InvalidName)?;
        let mut it = Intent::new(space.id, "mkdir", &join(rel), actor, op);
        it.insert(&conn)?;
        crate::fault!(self, Intent);
        let steps = (|| -> Result<Meta> {
            crate::fault!(self, Rename);
            if let Err(e) = fsops::mkdir_beneath(&space.root, &p) {
                if e.kind() == std::io::ErrorKind::AlreadyExists {
                    // somebody else's folder: nothing of ours happened, so there is nothing to decide
                    it.drop_row(&conn)?;
                    return Err(Error::NameExists);
                }
                return Err(e.into());
            }
            crate::fault!(self, Renamed);
            crate::fault!(self, DirSync);
            fsops::fsync_dir(p.parent().ok_or(Error::InvalidName)?)?;
            crate::fault!(self, DirSynced);
            let md = std::fs::metadata(&p)?;
            let tx = conn.transaction()?;
            let m = self.finalize_mkdir(&tx, &it, parent.id, name, &md)?;
            tx.commit()?;
            Ok(m)
        })();
        match steps {
            Ok(m) => Ok(self.get(m.id)?.unwrap_or(m)),
            Err(e) => {
                // an existing untracked folder is not ours to adopt here: back out, 409
                Err(self.settle(&mut conn, &it, e))
            }
        }
    }

    /// Delete = move to `.eri/trash/<space>/<stamp>/<path>` and mark the subtree. Never a hard delete.
    pub fn commit_delete(
        &self,
        space: &SpaceInfo,
        rel: &[String],
        base: &Base,
        actor: &Actor,
    ) -> Result<Meta> {
        self.commit_delete_op(space, rel, base, actor, None, DirGuard::None)
    }

    pub fn commit_delete_op(
        &self,
        space: &SpaceInfo,
        rel: &[String],
        base: &Base,
        actor: &Actor,
        op: Option<&OpCtx>,
        guard: DirGuard,
    ) -> Result<Meta> {
        if rel.is_empty() {
            return Err(Error::InvalidName);
        }
        let mut conn = self.writer()?;
        if let Some(op) = op
            && let Some(m) = Self::replay_in(&conn, space.id, op)?
        {
            return Ok(m);
        }
        let cur = Self::lookup_in(&conn, space.id, rel)?.ok_or(Error::NotFound)?;
        check_base(Some(&cur), base)?;
        if cur.is_dir
            && let DirGuard::Since { seen, epoch, seq } = guard
        {
            if let Some(r) = seen
                && r != cur.dir_rev
            {
                return Err(Error::Stale(Some(Box::new(cur))));
            }
            Self::changed_since_in(&conn, space.id, cur.id, epoch, seq)?;
        }
        if cur.is_dir
            && let DirGuard::Required(seen) = guard
        {
            match seen {
                Some(r) if r == cur.dir_rev => {}
                Some(_) => return Err(Error::Stale(Some(Box::new(cur)))),
                None => {
                    let busy: bool = conn.query_row(
                        "SELECT EXISTS(SELECT 1 FROM item WHERE parent=?1 AND deleted=0)",
                        [cur.id],
                        |r| r.get(0),
                    )?;
                    if busy {
                        return Err(Error::DirRevRequired);
                    }
                }
            }
        }
        let src = self.phys(space, rel).ok_or(Error::InvalidName)?;
        let meta = self.meta_dir(&space.volume).ok_or(Error::NotFound)?;
        let (trash_rel, dst) = Self::trash_target(&meta, &space.name, rel)?;
        let mut it = Intent::new(space.id, "delete", &join(rel), actor, op);
        it.item = Some(cur.id);
        it.old_hash = cur.hash.clone();
        it.trash_rel = Some(trash_rel);
        it.insert(&conn)?;
        crate::fault!(self, Intent);
        let steps = (|| -> Result<()> {
            fsops::create_dir_all_durable(
                &meta.join("trash"),
                dst.parent().ok_or(Error::InvalidName)?,
            )?;
            crate::fault!(self, Rename);
            fsops::rename_beneath(Some(&space.root), &src, None, &dst, true)?;
            crate::fault!(self, Renamed);
            crate::fault!(self, DirSync);
            fsops::fsync_dir(src.parent().ok_or(Error::InvalidName)?)?;
            fsops::fsync_dir(dst.parent().ok_or(Error::InvalidName)?)?;
            crate::fault!(self, DirSynced);
            let tx = conn.transaction()?;
            self.finalize_delete(&tx, &it, &cur)?;
            tx.commit()?;
            Ok(())
        })();
        match steps {
            Ok(()) => Ok(cur),
            Err(e) => Err(self.settle(&mut conn, &it, e)),
        }
    }

    /// `Err(ChangedSince)` when a live descendant of folder `dir` has a journal row after `seq`; `Err(Resync)` when `epoch` is not the
    /// space's or `seq` is older than the journal horizon (nothing can be decided, so nothing is deleted). Read inside the writer's
    /// connection, so no commit can land between this check and the delete.
    fn changed_since_in(
        conn: &Connection,
        space: i64,
        dir: i64,
        epoch: i64,
        seq: i64,
    ) -> Result<()> {
        let (cur_epoch, floor): (i64, i64) = conn.query_row(
            "SELECT epoch,journal_floor FROM space WHERE id=?1",
            [space],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        if cur_epoch != epoch || seq < floor {
            return Err(Error::Resync);
        }
        const SUB: &str = "WITH RECURSIVE sub(id) AS (
               SELECT id FROM item WHERE parent=?1 AND deleted=0
               UNION ALL SELECT i.id FROM item i JOIN sub s ON i.parent=s.id WHERE i.deleted=0)";
        let hit = "sub.id IN (SELECT item FROM journal WHERE space=?2 AND seq>?3)";
        let count: i64 = conn.query_row(
            &format!("{SUB} SELECT COUNT(*) FROM sub WHERE {hit}"),
            params![dir, space, seq],
            |r| r.get(0),
        )?;
        if count == 0 {
            return Ok(());
        }
        let mut st = conn.prepare(&format!(
            "{SUB} SELECT i.uid FROM sub JOIN item i ON i.id=sub.id WHERE {hit} ORDER BY i.id LIMIT ?4"
        ))?;
        let ids = st
            .query_map(
                params![
                    dir,
                    space,
                    seq,
                    i64::try_from(CHANGED_LIST_MAX).unwrap_or(20)
                ],
                |r| r.get::<_, Vec<u8>>(0),
            )?
            .collect::<std::result::Result<Vec<_>, _>>()?
            .iter()
            .map(|u| {
                let mut a = [0_u8; 16];
                let n = u.len().min(16);
                a[..n].copy_from_slice(&u[..n]);
                a
            })
            .collect();
        Err(Error::ChangedSince {
            count: u64::try_from(count).unwrap_or(0),
            ids,
        })
    }

    /// `.eri/trash/<space>/<stamp>[-n]/<path>`: returns (path relative to `.eri/trash`, absolute path).
    /// Chooses a free slot; creates nothing.
    fn trash_target(meta: &Path, space: &str, rel: &[String]) -> Result<(String, PathBuf)> {
        Self::trash_target_at(meta, space, rel, &stamp(now_secs()))
    }

    /// `trash_target` with the slot stamp given (a test fixes it so it cannot straddle a second).
    ///
    /// A slot is free only if `dst` is absent AND no prefix of it inside the slot is a file: a file
    /// `x` and then `x/y` (the name was recreated as a folder within the same second) would
    /// otherwise pick the slot where `x` is a file, and `create_dir_all` fails with ENOTDIR.
    /// `symlink_metadata`, not `exists`: `exists` reports false for "a component is not a
    /// directory", which is exactly the case to detect.
    fn trash_target_at(
        meta: &Path,
        space: &str,
        rel: &[String],
        st: &str,
    ) -> Result<(String, PathBuf)> {
        let mut n = 1;
        loop {
            let slot = if n == 1 {
                st.to_owned()
            } else {
                format!("{st}-{n}")
            };
            let base = meta.join("trash").join(space).join(&slot);
            let mut dst = base.clone();
            let mut free = true;
            for (i, c) in rel.iter().enumerate() {
                dst.push(c);
                match std::fs::symlink_metadata(&dst) {
                    // an intermediate component that is not a folder, or the target itself exists
                    Ok(md) if i + 1 == rel.len() || !md.is_dir() => {
                        free = false;
                        break;
                    }
                    Ok(_) => {}
                    // nothing below a missing component can exist
                    Err(_) => break,
                }
            }
            if free {
                let mut r = format!("{space}/{slot}");
                for c in rel {
                    r.push('/');
                    r.push_str(c);
                }
                let mut full = base;
                for c in rel {
                    full.push(c);
                }
                return Ok((r, full));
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
        self.commit_move_op(space, from, to, replace, base, actor, None)
    }

    #[allow(clippy::too_many_arguments)]
    pub fn commit_move_op(
        &self,
        space: &SpaceInfo,
        from: &[String],
        to: &[String],
        replace: bool,
        base: &Base,
        actor: &Actor,
        op: Option<&OpCtx>,
    ) -> Result<Meta> {
        if from.is_empty() || to.is_empty() || !to.iter().all(|c| valid_name(c)) {
            return Err(Error::InvalidName);
        }
        let (name, parent_rel) = to.split_last().ok_or(Error::NotFound)?;
        let mut conn = self.writer()?;
        if let Some(op) = op
            && let Some(m) = Self::replay_in(&conn, space.id, op)?
        {
            return Ok(m);
        }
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

        /// How the destination is taken.
        enum Plan {
            Plain,
            SameItem,
            ReplaceFile(PathBuf),
            ReplaceDir(PathBuf),
        }
        let mut it = Intent::new(space.id, "move", &join(from), actor, op);
        it.p2 = Some(join(to));
        it.item = Some(cur.id);
        let (plan, replaced) = match &target {
            Some(t) if t.id == cur.id => (Plan::SameItem, None),
            Some(t) => {
                if !replace {
                    return Err(Error::NameExists);
                }
                it.item2 = Some(t.id);
                it.old_hash = t.hash.clone();
                if t.is_dir || cur.is_dir {
                    let (trel, tpath) = Self::trash_target(&meta, &space.name, to)?;
                    it.trash_rel = Some(trel);
                    (Plan::ReplaceDir(tpath), Some(t.clone()))
                } else {
                    self.check_live(&conn, space, to, t)?;
                    let (vdst, vrel) = self.plan_version(space, to, t)?;
                    it.version_rel = Some(vrel);
                    (Plan::ReplaceFile(vdst), Some(t.clone()))
                }
            }
            None => (Plan::Plain, None),
        };
        it.insert(&conn)?;
        crate::fault!(self, Intent);
        let steps = (|| -> Result<Meta> {
            match &plan {
                Plan::SameItem => {
                    crate::fault!(self, Rename);
                    // rename that only changes case or Unicode form: an explicit move of the same item
                    fsops::rename_beneath(Some(&space.root), &src, Some(&space.root), &dst, false)?;
                }
                Plan::Plain => {
                    crate::fault!(self, Rename);
                    fsops::rename_noreplace_beneath(&space.root, &src, &dst)?;
                }
                Plan::ReplaceFile(vdst) => {
                    self.write_version(space, &dst, vdst)?;
                    crate::fault!(self, Rename);
                    fsops::rename_beneath(Some(&space.root), &src, Some(&space.root), &dst, false)?;
                }
                Plan::ReplaceDir(tpath) => {
                    fsops::create_dir_all_durable(
                        &meta.join("trash"),
                        tpath.parent().ok_or(Error::InvalidName)?,
                    )?;
                    crate::fault!(self, Rename);
                    fsops::rename_beneath(Some(&space.root), &dst, None, tpath, true)?;
                    crate::fault!(self, MidMove);
                    fsops::rename_noreplace_beneath(&space.root, &src, &dst)?;
                }
            }
            crate::fault!(self, Renamed);
            crate::fault!(self, DirSync);
            for d in [dst.parent(), src.parent()].into_iter().flatten() {
                fsops::fsync_dir(d)?;
            }
            if let Plan::ReplaceDir(t) = &plan
                && let Some(d) = t.parent()
            {
                fsops::fsync_dir(d)?;
            }
            crate::fault!(self, DirSynced);
            let tx = conn.transaction()?;
            let m = self.finalize_move(&tx, &it, &cur, replaced.as_ref(), parent.id, name)?;
            tx.commit()?;
            Ok(m)
        })();
        match steps {
            Ok(m) => Ok(m),
            Err(e) => Err(self.settle(&mut conn, &it, e)),
        }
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

    /// Copy of a FILE into ANOTHER space (or the same one), create-only: the new item goes through the ordinary commit of the destination
    /// space (quota, journal, name rules), staged on the destination's own volume. The source is untouched; the caller verifies the hash
    /// and only then removes the source. A crash in between leaves two copies, never none.
    pub fn commit_copy_to(
        &self,
        from_space: &SpaceInfo,
        from: &[String],
        to_space: &SpaceInfo,
        to: &[String],
        actor: &Actor,
    ) -> Result<Meta> {
        let cur = self.lookup(from_space.id, from)?.ok_or(Error::NotFound)?;
        if cur.is_dir {
            return Err(Error::NameExists);
        }
        let st = self.stage_path(to_space);
        fsops::reflink_or_copy(&self.phys(from_space, from).ok_or(Error::InvalidName)?, &st)?;
        self.commit_put(to_space, to, &st, &Put::new(&Base::IfNoneMatch, actor))
    }

    /// Put a trashed item back where it was. `NameExists` if the name is taken now.
    pub fn restore_trash(&self, space: &SpaceInfo, trash_id: i64, actor: &Actor) -> Result<Meta> {
        let mut conn = self.writer()?;
        let (item, orig, trel, _tsize): (i64, String, String, i64) = conn
            .query_row(
                "SELECT item,orig_path,rel,size FROM trash WHERE id=?1 AND space=?2",
                params![trash_id, space.id],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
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
        // the trash counts toward the quota, so bringing a file back only moves bytes from trash to live: no new quota check
        let meta = self.meta_dir(&space.volume).ok_or(Error::NotFound)?;
        let src = meta.join("trash").join(&trel);
        let dst = self.phys(space, &rel).ok_or(Error::InvalidName)?;
        let mut it = Intent::new(space.id, "restore", &orig, actor, None);
        it.item = Some(item);
        it.item2 = Some(trash_id);
        it.trash_rel = Some(trel);
        it.insert(&conn)?;
        crate::fault!(self, Intent);
        let steps = (|| -> Result<Meta> {
            crate::fault!(self, Rename);
            if let Err(e) = fsops::rename_beneath(None, &src, Some(&space.root), &dst, true) {
                return Err(if e.kind() == std::io::ErrorKind::AlreadyExists {
                    Error::NameExists
                } else {
                    e.into()
                });
            }
            crate::fault!(self, Renamed);
            crate::fault!(self, DirSync);
            fsops::fsync_dir(dst.parent().ok_or(Error::InvalidName)?)?;
            if let Some(d) = src.parent() {
                fsops::fsync_dir(d)?;
            }
            crate::fault!(self, DirSynced);
            let tx = conn.transaction()?;
            let m = self.finalize_restore(&tx, &it)?;
            tx.commit()?;
            Ok(m)
        })();
        match steps {
            Ok(m) => Ok(m),
            Err(e) => Err(self.settle(&mut conn, &it, e)),
        }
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
        self.trash_page(space, i64::MAX, 0)
    }

    /// One page of the trash, newest first. `limit` rows after skipping `offset`.
    pub fn trash_page(&self, space: i64, limit: i64, offset: i64) -> Result<Vec<TrashRow>> {
        self.read(|c| {
            let mut st = c.prepare_cached("SELECT id,orig_path,size,is_dir,ts FROM trash WHERE space=?1 ORDER BY ts DESC, id DESC LIMIT ?2 OFFSET ?3")?;
            let v = st
                .query_map(params![space, limit.max(0), offset.max(0)], |r| {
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
    use crate::maint::{OP_RESULT_DAYS, OpLookup};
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
    fn concurrent_uploads_never_exceed_the_quota() {
        let (_b, s, _sp) = mk();
        s.set_quota("personal-alice", Some(1000)).unwrap();
        let sp = s.space("personal-alice").unwrap();
        let s = std::sync::Arc::new(s);
        let hs: Vec<_> = (0..16)
            .map(|i| {
                let (s, sp) = (s.clone(), sp.clone());
                std::thread::spawn(move || put(&s, &sp, &format!("f{i}"), &[b'x'; 100], &Base::Any))
            })
            .collect();
        let (mut ok, mut over) = (0, 0);
        for h in hs {
            match h.join().unwrap() {
                Ok(_) => ok += 1,
                Err(Error::Quota {
                    used,
                    limit,
                    incoming,
                }) => {
                    assert_eq!((limit, incoming), (1000, 100));
                    assert!(used <= 1000);
                    over += 1;
                }
                Err(e) => panic!("{e:?}"),
            }
        }
        assert_eq!((ok, over), (10, 6));
        assert_eq!(s.usage(sp.id).unwrap(), 1000);
    }

    #[test]
    fn trash_and_versions_count_against_the_quota_and_a_restore_is_net_zero() {
        let (_b, s, _sp) = mk();
        s.set_quota("personal-alice", Some(1000)).unwrap();
        let sp = s.space("personal-alice").unwrap();
        let a = Actor::new("test");
        put(&s, &sp, "old", &[b'x'; 600], &Base::Any).unwrap();
        s.commit_delete(&sp, &rel("old"), &Base::Any, &a).unwrap();
        // the trash is NOT free: the 600 bytes still count, so the space cannot be filled meanwhile
        assert_eq!(s.quota_used(sp.id).unwrap(), 600);
        assert!(matches!(
            put(&s, &sp, "new", &[b'y'; 600], &Base::Any),
            Err(Error::Quota { .. })
        ));
        // a restore moves bytes from trash to live: it never fails on quota, and the total is unchanged
        let t = s.trash_list(sp.id).unwrap();
        s.restore_trash(&sp, t[0].0, &a).unwrap();
        assert_eq!(s.usage(sp.id).unwrap(), 600);
        assert_eq!(s.quota_used(sp.id).unwrap(), 600);
        // purging the trash frees the bytes
        s.commit_delete(&sp, &rel("old"), &Base::Any, &a).unwrap();
        let t = s.trash_list(sp.id).unwrap();
        s.purge_trash_entries(&sp, &[t[0].0], true, None).unwrap();
        assert_eq!(s.quota_used(sp.id).unwrap(), 0);
        put(&s, &sp, "new", &[b'y'; 600], &Base::Any).unwrap();
    }

    #[test]
    fn a_version_kept_by_an_overwrite_counts_against_the_quota() {
        let (_b, s, _sp) = mk();
        s.set_quota("personal-alice", Some(1000)).unwrap();
        let sp = s.space("personal-alice").unwrap();
        put(&s, &sp, "f", &[b'a'; 400], &Base::Any).unwrap();
        put(&s, &sp, "f", &[b'b'; 400], &Base::Any).unwrap();
        // live 400 + one version 400
        assert_eq!(s.quota_used(sp.id).unwrap(), 800);
        assert!(matches!(
            put(&s, &sp, "g", &[b'c'; 300], &Base::Any),
            Err(Error::Quota { .. })
        ));
    }

    #[test]
    fn open_uploads_reserve_quota_and_headroom_shrinks_with_them() {
        let (_b, s, _sp) = mk();
        s.set_quota("personal-alice", Some(1000)).unwrap();
        let sp = s.space("personal-alice").unwrap();
        put(&s, &sp, "f", &[b'a'; 300], &Base::Any).unwrap();
        assert!(s.quota_check_reserved(&sp, 0, 400, 300, 0).is_ok());
        assert!(matches!(
            s.quota_check_reserved(&sp, 0, 400, 301, 0),
            Err(Error::Quota { .. })
        ));
        assert_eq!(s.upload_headroom(&sp, 0, 0, 0).unwrap(), 700);
        assert_eq!(s.upload_headroom(&sp, 0, 500, 0).unwrap(), 200);
        assert_eq!(s.upload_headroom(&sp, 0, 5000, 0).unwrap(), 0);
        // a file that is replaced hands its size back
        assert_eq!(s.upload_headroom(&sp, 300, 0, 0).unwrap(), 1000);
    }

    #[test]
    fn a_write_waits_for_another_connection_that_holds_the_write_lock() {
        // another process (a CLI snapshot, a second tool) holds the write lock for a moment: the store waits, it does not fail
        let (base, s, sp) = mk();
        let other = rusqlite::Connection::open(base.join(".eri").join("meta.sqlite")).unwrap();
        other.execute_batch("PRAGMA busy_timeout=5000").unwrap();
        other.execute_batch("BEGIN IMMEDIATE").unwrap();
        let h = std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(400));
            other.execute_batch("COMMIT").unwrap();
        });
        let t = std::time::Instant::now();
        put(&s, &sp, "waited", b"x", &Base::Any).unwrap();
        assert!(t.elapsed() >= std::time::Duration::from_millis(300));
        h.join().unwrap();
        // and a reader is never blocked by a writer in the middle of a transaction
        assert!(s.lookup(sp.id, &rel("waited")).unwrap().is_some());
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
            item: None,
        };
        assert!(matches!(put(&s, &sp, "n", b"2", &r), Err(Error::Stale(_))));
        let r = Base::Revs {
            content: Some(m.content_rev),
            place: Some(m.place_rev),
            item: None,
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

    // ---- spec 0994 (server half): op lookup, expected item, sequence floor, trash slots ----------

    fn opc(n: u8) -> OpCtx {
        OpCtx {
            id: format!("{n:08x}-0000-4000-8000-000000000000"),
            fingerprint: format!("fp{n}"),
        }
    }

    #[test]
    fn next_seq_continues_after_compaction_emptied_the_journal() {
        let (_b, s, sp) = mk();
        put(&s, &sp, "a", b"1", &Base::Any).unwrap();
        put(&s, &sp, "b", b"2", &Base::Any).unwrap();
        let (_, head) = s.changes(sp.id, sp.epoch, 0, 100).unwrap();
        assert_eq!(head, 2);
        assert_eq!(s.compact_journal(&sp, 0).unwrap(), 2);
        // the journal is empty, the head is still where it was (not 0, not below the floor)
        let (ch, head) = s.changes(sp.id, sp.epoch, 2, 100).unwrap();
        assert!(ch.is_empty());
        assert_eq!(head, 2);
        // a client that was in sync keeps its cursor and sees the next write
        put(&s, &sp, "c", b"3", &Base::Any).unwrap();
        let (ch, head) = s.changes(sp.id, sp.epoch, 2, 100).unwrap();
        assert_eq!(ch.len(), 1);
        assert_eq!(ch[0].seq, 3, "the sequence never goes backwards");
        assert_eq!(head, 3);
        // a client behind the horizon still resyncs, once: after listing it takes `head` as cursor
        assert!(matches!(
            s.changes(sp.id, sp.epoch, 0, 100),
            Err(Error::Resync)
        ));
        // dir_rev follows the same sequence: a folder touched now carries a seq above the floor
        s.commit_mkdir(&sp, &rel("d"), &Actor::new("t")).unwrap();
        assert_eq!(s.lookup(sp.id, &rel("d")).unwrap().unwrap().dir_rev, 4);
    }

    #[test]
    fn a_file_then_a_folder_of_the_same_name_do_not_share_a_trash_slot() {
        let (_b, s, sp) = mk();
        let a = Actor::new("t");
        // deterministic part: the slot of a fixed second already holds a FILE `x`
        let meta = s.meta_dir(&sp.volume).unwrap();
        let slot = meta
            .join("trash")
            .join(&sp.name)
            .join("2026-01-01T00-00-00Z");
        std::fs::create_dir_all(&slot).unwrap();
        std::fs::write(slot.join("x"), b"f").unwrap();
        let (r, _) =
            Store::trash_target_at(&meta, &sp.name, &rel("x/y"), "2026-01-01T00-00-00Z").unwrap();
        assert!(r.contains("2026-01-01T00-00-00Z-2/"), "{r}");
        // the same name as a plain file or folder: also the next slot
        let (r, _) =
            Store::trash_target_at(&meta, &sp.name, &rel("x"), "2026-01-01T00-00-00Z").unwrap();
        assert!(r.ends_with("Z-2/x"), "{r}");
        // an unrelated name still takes the first slot
        let (r, _) =
            Store::trash_target_at(&meta, &sp.name, &rel("z/y"), "2026-01-01T00-00-00Z").unwrap();
        assert!(r.ends_with("00Z/z/y"), "{r}");

        // end to end: file x trashed, x recreated as a folder, x/y trashed (same second or not)
        put(&s, &sp, "x", b"file", &Base::Any).unwrap();
        s.commit_delete(&sp, &rel("x"), &Base::Any, &a).unwrap();
        s.commit_mkdir(&sp, &rel("x"), &a).unwrap();
        put(&s, &sp, "x/y", b"inner", &Base::Any).unwrap();
        s.commit_delete(&sp, &rel("x/y"), &Base::Any, &a).unwrap();
        s.commit_delete(&sp, &rel("x"), &Base::Any, &a).unwrap();
        assert_eq!(s.trash_list(sp.id).unwrap().len(), 3);
    }

    #[test]
    fn expected_item_refuses_a_recreated_name_and_accepts_the_right_item() {
        let (_b, s, sp) = mk();
        let a = Actor::new("t");
        let old = put(&s, &sp, "n", b"1", &Base::Any).unwrap();
        s.commit_delete(&sp, &rel("n"), &Base::Any, &a).unwrap();
        let new = put(&s, &sp, "n", b"1", &Base::Any).unwrap();
        assert_ne!(old.uid, new.uid);
        let expect = |u: [u8; 16]| Base::Revs {
            content: None,
            place: None,
            item: Some(u),
        };
        // delete and move addressed by path, expecting the OLD item: refused, nothing touched
        let r = s.commit_delete_op(&sp, &rel("n"), &expect(old.uid), &a, None, DirGuard::None);
        assert!(
            matches!(r, Err(Error::ItemMismatch(Some(ref m))) if m.uid == new.uid),
            "{r:?}"
        );
        let r = s.commit_move(&sp, &rel("n"), &rel("m"), false, &expect(old.uid), &a);
        assert!(matches!(r, Err(Error::ItemMismatch(_))), "{r:?}");
        assert!(s.lookup(sp.id, &rel("n")).unwrap().is_some());
        // the right item goes through
        s.commit_move(&sp, &rel("n"), &rel("m"), false, &expect(new.uid), &a)
            .unwrap();
        s.commit_delete_op(&sp, &rel("m"), &expect(new.uid), &a, None, DirGuard::None)
            .unwrap();
        // a missing path is still not found, not a mismatch
        let r = s.commit_delete_op(&sp, &rel("m"), &expect(new.uid), &a, None, DirGuard::None);
        assert!(matches!(r, Err(Error::NotFound)), "{r:?}");
    }

    #[test]
    fn op_lookup_returns_the_stored_result_and_survives_the_item_being_deleted() {
        let (_b, s, sp) = mk();
        let a = Actor::new("t");
        let (o1, o2) = (opc(1), opc(2));
        let st = s.stage_path(&sp);
        std::fs::write(&st, b"hello").unwrap();
        let mut p = Put::new(&Base::Any, &a);
        p.op = Some(&o1);
        let m = s.commit_put(&sp, &rel("d"), &st, &p).unwrap();
        let OpLookup::Applied(r) = s.op_lookup(sp.id, &o1.id.to_uppercase()).unwrap() else {
            panic!("applied")
        };
        assert_eq!(r.kind, "put");
        assert_eq!(r.item, m.uid_string());
        assert_eq!((r.content_rev, r.place_rev), (m.content_rev, m.place_rev));
        assert_eq!(r.hash, m.hash.as_deref().map(crate::model::hex));
        assert!(!r.deleted);
        // another writer deletes it: still 200, deleted
        s.commit_delete(&sp, &rel("d"), &Base::Any, &a).unwrap();
        let OpLookup::Applied(r) = s.op_lookup(sp.id, &o1.id).unwrap() else {
            panic!("applied")
        };
        assert!(r.deleted);
        // and when the trash is purged (the item row is gone) it is still deleted
        s.purge_trash(&sp, 0).unwrap();
        let OpLookup::Applied(r) = s.op_lookup(sp.id, &o1.id).unwrap() else {
            panic!("applied")
        };
        assert!(r.deleted);
        // an id nobody used: unknown, floor 0
        assert_eq!(
            s.op_lookup(sp.id, &o2.id).unwrap(),
            OpLookup::Unknown {
                floor_ts: 0,
                epoch: sp.epoch
            }
        );
        // a mkdir by op id: no hash
        s.commit_mkdir_op(&sp, &rel("f"), &a, Some(&o2)).unwrap();
        let OpLookup::Applied(r) = s.op_lookup(sp.id, &o2.id).unwrap() else {
            panic!("applied")
        };
        assert_eq!(
            (r.kind.as_str(), r.hash.clone(), r.deleted),
            ("mkdir", None, false)
        );
        // not visible through another space
        let other = s
            .add_space("personal-bob", "personal", "bob", "main", None)
            .unwrap();
        assert!(matches!(
            s.op_lookup(other.id, &o2.id).unwrap(),
            OpLookup::Unknown { .. }
        ));
    }

    #[test]
    fn a_purged_op_result_leaves_a_floor_so_unknown_is_not_read_as_not_applied() {
        let (_b, s, sp) = mk();
        let a = Actor::new("t");
        let o = opc(7);
        s.commit_mkdir_op(&sp, &rel("f"), &a, Some(&o)).unwrap();
        // not old enough: kept, the floor is 30 days back
        assert_eq!(s.purge_op_results(OP_RESULT_DAYS).unwrap(), 0);
        assert!(matches!(
            s.op_lookup(sp.id, &o.id).unwrap(),
            OpLookup::Applied(_)
        ));
        let before = crate::time::now_secs();
        // everything goes (0 days): the answer is now "unknown", with a floor at about now
        assert_eq!(s.purge_op_results(0).unwrap(), 1);
        let OpLookup::Unknown { floor_ts, .. } = s.op_lookup(sp.id, &o.id).unwrap() else {
            panic!("unknown")
        };
        assert!(floor_ts >= before - 1, "{floor_ts} vs {before}");
        // the floor never goes back
        s.purge_op_results(OP_RESULT_DAYS).unwrap();
        let OpLookup::Unknown { floor_ts: f2, .. } = s.op_lookup(sp.id, &o.id).unwrap() else {
            panic!("unknown")
        };
        assert_eq!(f2, floor_ts);
    }
}
