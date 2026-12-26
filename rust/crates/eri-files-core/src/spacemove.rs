// SPDX-License-Identifier: MPL-2.0
//! `space-move`: re-home a space on another volume, OFFLINE (the server is stopped, like `space-add`).
//!
//! What moves: the tree (`<volume>/spaces/<name>`), and the space's slice of the volume's `.eri`:
//! `versions/<name>`, `trash/<name>`, and the content-addressed caches (`text/<hash>.txt`,
//! `thumbs/ab/<hash>-<edge>.jpg`) of the hashes the space holds. `meta.sqlite` stays where it is.
//!
//! Protocol (every step is inert for the server until the last one):
//!  1. refuse when the target is unknown, is the current volume, has foreign data at the destination
//!     paths, or the space has an unfinished intent (`pending`);
//!  2. write a marker `<target>/.eri/tmp/space-move-<name>.marker`: what is below the destination paths
//!     is ours from here on (a re-run resumes, and prunes what the source no longer has);
//!  3. copy every file to `.eri-space-move.part` next to its final name, hash the source stream while
//!     writing, `fsync`, hash the copy again, compare size and BLAKE3, set mode/owner/mtime, rename
//!     over the final name; directories get their times last, parents are `fsync`ed;
//!  4. ONE SQLite transaction (`BEGIN IMMEDIATE`): re-check that the space did not change since step 1,
//!     point `space.volume` at the target, clear `root_path`, and refresh `item.dev`/`item.ino` of the
//!     live items from the copy;
//!  5. the old tree and the old slice of `.eri` are left untouched. Rollback = put the old
//!     `volume`/`root_path` back (docs/dev/eri-files.md).
//!
//! The database rows that name files (`version.rel`, `trash.rel`) are relative to `.eri/versions` and
//! `.eri/trash`, and the copy keeps the layout, so they stay valid. Shares, the journal, identities,
//! members and docs refer to item ids, which do not change.

use crate::fsops;
use crate::model::{Error, Result};
use crate::store::{Store, hash_file};
use rusqlite::{OptionalExtension, TransactionBehavior, params};
use std::collections::HashMap;
use std::fmt;
use std::fs::{self, File, FileTimes};
use std::io::{Read, Write};
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::path::Path;
use std::time::{Duration, UNIX_EPOCH};

const PART: &str = ".eri-space-move.part";

#[derive(Clone, Copy, Debug, Default)]
pub struct MoveOpts {
    /// Count what would be copied; touch nothing.
    pub dry_run: bool,
    /// After the copy, compare both trees entry by entry, re-hashing every file on both sides.
    pub verify: bool,
}

/// Counts only: no name, no path.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct MoveReport {
    pub dry_run: bool,
    pub dirs: u64,
    pub files: u64,
    pub symlinks: u64,
    pub skipped_special: u64,
    pub bytes: u64,
    /// Files a previous, interrupted run had already copied (same size and mtime).
    pub resumed: u64,
    pub versions_files: u64,
    pub trash_files: u64,
    pub text_files: u64,
    pub thumbs_files: u64,
    /// Entries at the destination the source does not have (removed on a resume).
    pub pruned: u64,
    pub items_refreshed: u64,
    /// Live items without a file in the copy (they were missing in the source too).
    pub items_missing: u64,
    pub verified_files: u64,
}

impl fmt::Display for MoveReport {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "dry_run={} dirs={} files={} symlinks={} special_skipped={} bytes={} resumed={} versions={} trash={} text={} thumbs={} pruned={} items_refreshed={} items_missing={} verified={}",
            self.dry_run,
            self.dirs,
            self.files,
            self.symlinks,
            self.skipped_special,
            self.bytes,
            self.resumed,
            self.versions_files,
            self.trash_files,
            self.text_files,
            self.thumbs_files,
            self.pruned,
            self.items_refreshed,
            self.items_missing,
            self.verified_files
        )
    }
}

fn other(s: impl Into<String>) -> Error {
    Error::Other(s.into())
}

/// Which counter a tree walk feeds.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Part {
    Tree,
    Versions,
    Trash,
}

struct Ctx<'a> {
    #[cfg_attr(not(test), allow(dead_code))]
    store: &'a Store,
    dry: bool,
    rep: MoveReport,
}

fn is_empty_dir(p: &Path) -> Result<bool> {
    match fs::read_dir(p) {
        Ok(mut rd) => Ok(rd.next().is_none()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(true),
        Err(e) => Err(e.into()),
    }
}

fn systime(sec: i64, nsec: i64) -> Option<std::time::SystemTime> {
    let n = u32::try_from(nsec).ok()?;
    if sec >= 0 {
        UNIX_EPOCH.checked_add(Duration::new(u64::try_from(sec).ok()?, n))
    } else {
        UNIX_EPOCH
            .checked_sub(Duration::from_secs(sec.unsigned_abs()))?
            .checked_add(Duration::from_nanos(u64::from(n)))
    }
}

/// Owner (best effort: needs privilege), mode and times of `md` onto `f` / `path`.
fn apply_meta(f: &File, path: &Path, md: &fs::Metadata) -> std::io::Result<()> {
    let _ = std::os::unix::fs::chown(path, Some(md.uid()), Some(md.gid()));
    fs::set_permissions(path, fs::Permissions::from_mode(md.mode() & 0o7777))?;
    let mut t = FileTimes::new();
    if let Some(m) = systime(md.mtime(), md.mtime_nsec()) {
        t = t.set_modified(m);
    }
    if let Some(a) = systime(md.atime(), md.atime_nsec()) {
        t = t.set_accessed(a);
    }
    f.set_times(t)
}

fn same_size_mtime(a: &fs::Metadata, b: &fs::Metadata) -> bool {
    a.len() == b.len() && a.mtime() == b.mtime() && a.mtime_nsec() == b.mtime_nsec()
}

/// Copy one regular file crash-safely. Returns the bytes copied.
fn copy_file(src: &Path, dst: &Path, md: &fs::Metadata) -> Result<u64> {
    let dir = dst.parent().ok_or(Error::InvalidName)?;
    let part = dir.join(PART);
    let _ = fs::remove_file(&part);
    let mut input = File::open(src)?;
    let mut out = File::options().write(true).create_new(true).open(&part)?;
    let mut h = blake3::Hasher::new();
    let mut buf = vec![0_u8; 256 * 1024];
    let mut n = 0_u64;
    loop {
        let k = input.read(&mut buf)?;
        if k == 0 {
            break;
        }
        h.update(&buf[..k]);
        out.write_all(&buf[..k])?;
        n += k as u64;
    }
    apply_meta(&out, &part, md)?;
    out.sync_all()?;
    drop(out);
    let (got, len) = hash_file(&part)?;
    if len != n || got.as_slice() != h.finalize().as_bytes() {
        let _ = fs::remove_file(&part);
        return Err(other(
            "a copied file does not match its source (size or hash)",
        ));
    }
    fs::rename(&part, dst)?;
    Ok(n)
}

impl Ctx<'_> {
    fn bump(&mut self, part: Part) {
        match part {
            Part::Tree => self.rep.files += 1,
            Part::Versions => self.rep.versions_files += 1,
            Part::Trash => self.rep.trash_files += 1,
        }
    }

    /// Copy `src` over `dst` (both directories; `dst` may be missing). `prune`: remove what the source
    /// does not have (only ever under the marker, i.e. a destination that is ours).
    fn tree(&mut self, src: &Path, dst: &Path, part: Part, prune: bool) -> Result<()> {
        let smd = fs::symlink_metadata(src)?;
        if !smd.is_dir() {
            return Err(other("a space directory is not a directory"));
        }
        if !self.dry {
            match fs::create_dir(dst) {
                Ok(()) => {
                    if let Some(p) = dst.parent() {
                        fsops::fsync_dir(p)?;
                    }
                }
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists && dst.is_dir() => {}
                Err(e) => return Err(e.into()),
            }
        }
        if part == Part::Tree {
            self.rep.dirs += 1;
        }
        let mut names: Vec<_> = fs::read_dir(src)?
            .map(|e| e.map(|e| e.file_name()))
            .collect::<std::io::Result<_>>()?;
        names.sort();
        if names.iter().any(|n| n == PART) {
            return Err(other(
                "the source holds a file with the reserved name of the move",
            ));
        }
        for name in &names {
            let (s, d) = (src.join(name), dst.join(name));
            let md = fs::symlink_metadata(&s)?;
            let ft = md.file_type();
            if ft.is_dir() {
                if !self.dry
                    && let Ok(dmd) = fs::symlink_metadata(&d)
                    && !dmd.is_dir()
                {
                    fs::remove_file(&d)?;
                }
                self.tree(&s, &d, part, prune)?;
            } else if ft.is_symlink() {
                self.rep.symlinks += 1;
                if !self.dry {
                    let want = fs::read_link(&s)?;
                    if fs::read_link(&d).ok().as_deref() != Some(want.as_path()) {
                        remove_any(&d)?;
                        std::os::unix::fs::symlink(&want, &d)?;
                    }
                }
            } else if ft.is_file() {
                self.bump(part);
                self.rep.bytes += md.len();
                if self.dry {
                    continue;
                }
                match fs::symlink_metadata(&d) {
                    Ok(dmd) if dmd.is_file() && same_size_mtime(&md, &dmd) => {
                        self.rep.resumed += 1;
                        continue;
                    }
                    Ok(dmd) if dmd.is_dir() => remove_any(&d)?,
                    _ => {}
                }
                crate::fault!(self.store, MoveCopy);
                copy_file(&s, &d, &md)?;
            } else {
                self.rep.skipped_special += 1;
            }
        }
        if self.dry {
            return Ok(());
        }
        if prune {
            for e in fs::read_dir(dst)? {
                let e = e?;
                if !names.iter().any(|n| *n == e.file_name()) {
                    remove_any(&e.path())?;
                    self.rep.pruned += 1;
                }
            }
        }
        fsops::fsync_dir(dst)?;
        // after the children: creating them changed the directory's own times
        let f = File::open(dst)?;
        apply_meta(&f, dst, &smd)?;
        Ok(())
    }
}

fn remove_any(p: &Path) -> std::io::Result<()> {
    match fs::symlink_metadata(p) {
        Ok(m) if m.is_dir() => fs::remove_dir_all(p),
        Ok(_) => fs::remove_file(p),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e),
    }
}

/// Entry-by-entry comparison, hashing every file on both sides. Returns the number of files compared.
fn verify_tree(a: &Path, b: &Path) -> Result<u64> {
    let mut n = 0;
    let mut na: Vec<_> = fs::read_dir(a)?
        .map(|e| e.map(|e| e.file_name()))
        .collect::<std::io::Result<_>>()?;
    let mut nb: Vec<_> = fs::read_dir(b)?
        .map(|e| e.map(|e| e.file_name()))
        .collect::<std::io::Result<_>>()?;
    na.sort();
    nb.sort();
    if na != nb {
        return Err(other("verify: a directory differs between source and copy"));
    }
    for name in na {
        let (x, y) = (a.join(&name), b.join(&name));
        let (mx, my) = (fs::symlink_metadata(&x)?, fs::symlink_metadata(&y)?);
        if mx.is_dir() && my.is_dir() {
            n += verify_tree(&x, &y)?;
        } else if mx.is_file() && my.is_file() {
            if !same_size_mtime(&mx, &my)
                || mx.mode() & 0o7777 != my.mode() & 0o7777
                || hash_file(&x)? != hash_file(&y)?
            {
                return Err(other("verify: a file differs between source and copy"));
            }
            n += 1;
        } else if mx.is_symlink() && my.is_symlink() {
            if fs::read_link(&x)? != fs::read_link(&y)? {
                return Err(other("verify: a symlink differs between source and copy"));
            }
        } else if !(mx.file_type().is_dir() || mx.is_file() || mx.is_symlink()) {
            // a special file the copy skipped on purpose
            continue;
        } else {
            return Err(other("verify: an entry has another kind in the copy"));
        }
    }
    Ok(n)
}

/// Copy `src` to `dst` when it exists and `dst` does not match (size + mtime). Caches only.
fn copy_cache_file(src: &Path, dst: &Path, dry: bool) -> Result<Option<u64>> {
    let Ok(md) = fs::symlink_metadata(src) else {
        return Ok(None);
    };
    if !md.is_file() {
        return Ok(None);
    }
    if let Ok(d) = fs::symlink_metadata(dst)
        && d.is_file()
        && same_size_mtime(&md, &d)
    {
        return Ok(Some(0));
    }
    if dry {
        return Ok(Some(md.len()));
    }
    if let Some(dir) = dst.parent() {
        fs::create_dir_all(dir)?;
    }
    let n = copy_file(src, dst, &md)?;
    if let Some(dir) = dst.parent() {
        fsops::fsync_dir(dir)?;
    }
    Ok(Some(n))
}

struct Row {
    parent: i64,
    name: String,
    is_dir: bool,
}

impl Store {
    /// Re-home `space` on volume `to`. See the module doc. Offline only.
    pub fn move_space(&self, space: &str, to: &str, opts: MoveOpts) -> Result<MoveReport> {
        let sp = self.space(space).ok_or(Error::NotFound)?;
        let dst_vol = self
            .volume_path(to)
            .ok_or_else(|| other(format!("unknown volume `{to}`")))?
            .to_owned();
        if sp.volume == to {
            return Err(other(format!(
                "space `{space}` is already on volume `{to}`"
            )));
        }
        let src_meta = self
            .meta_dir(&sp.volume)
            .ok_or_else(|| other("the source volume is not configured"))?;
        let dst_meta = dst_vol.join(".eri");
        let (src_tree, dst_tree) = (sp.root.clone(), dst_vol.join("spaces").join(&sp.name));
        if src_tree.starts_with(&dst_tree) || dst_tree.starts_with(&src_tree) {
            return Err(other("the source and the destination trees overlap"));
        }
        let pairs = |m: &Path| {
            (
                m.join("versions").join(&sp.name),
                m.join("trash").join(&sp.name),
            )
        };
        let ((src_ver, src_trash), (dst_ver, dst_trash)) = (pairs(&src_meta), pairs(&dst_meta));
        let marker = dst_meta
            .join("tmp")
            .join(format!("space-move-{}.marker", sp.name));
        let ours = marker.exists();
        if !ours {
            for d in [&dst_tree, &dst_ver, &dst_trash] {
                if !is_empty_dir(d)? {
                    return Err(other(
                        "the destination already holds data that is not from an interrupted move: refusing to touch it",
                    ));
                }
            }
        }
        let unfinished: i64 = self.read(|c| {
            Ok(c.query_row(
                "SELECT count(*) FROM pending WHERE space=?1",
                [sp.id],
                |r| r.get(0),
            )?)
        })?;
        if unfinished > 0 {
            return Err(other(
                "the space has unfinished operations: start the server once (it recovers them), stop it, retry",
            ));
        }
        let fp = |s: &Store| -> Result<(i64, i64, i64)> {
            s.read(|c| {
                let (n, m): (i64, i64) = c.query_row(
                    "SELECT count(*), COALESCE(max(id),0) FROM item WHERE space=?1",
                    [sp.id],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )?;
                Ok((Self::head_in(c, sp.id)?, n, m))
            })
        };
        let before = fp(self)?;

        let mut cx = Ctx {
            store: self,
            dry: opts.dry_run,
            rep: MoveReport {
                dry_run: opts.dry_run,
                ..MoveReport::default()
            },
        };
        if !opts.dry_run {
            fs::create_dir_all(dst_meta.join("tmp"))?;
            if !ours {
                let mut f = File::create(&marker)?;
                writeln!(f, "space {} from {}", sp.name, sp.volume)?;
                f.sync_all()?;
                fsops::fsync_dir(&dst_meta.join("tmp"))?;
            }
            fs::create_dir_all(dst_meta.join("versions"))?;
            fs::create_dir_all(dst_meta.join("trash"))?;
            fs::create_dir_all(dst_vol.join("spaces"))?;
        }
        cx.tree(&src_tree, &dst_tree, Part::Tree, true)?;
        for (s, d, part) in [
            (&src_ver, &dst_ver, Part::Versions),
            (&src_trash, &dst_trash, Part::Trash),
        ] {
            if fs::symlink_metadata(s).is_ok_and(|m| m.is_dir()) {
                cx.tree(s, d, part, true)?;
            }
        }

        // the caches keyed by content: only what this space's items hold
        let hashes: Vec<Vec<u8>> = self.read(|c| {
            let mut st = c.prepare(
                "SELECT DISTINCT hash FROM item WHERE space=?1 AND deleted=0 AND is_dir=0 AND hash IS NOT NULL",
            )?;
            Ok(st
                .query_map([sp.id], |r| r.get::<_, Vec<u8>>(0))?
                .collect::<std::result::Result<_, _>>()?)
        })?;
        for h in &hashes {
            let hx = crate::model::hex(h);
            let name = format!("{hx}.txt");
            if copy_cache_file(
                &src_meta.join("text").join(&name),
                &dst_meta.join("text").join(&name),
                opts.dry_run,
            )?
            .is_some()
            {
                cx.rep.text_files += 1;
            }
            let ab = &hx[..2.min(hx.len())];
            if let Ok(rd) = fs::read_dir(src_meta.join("thumbs").join(ab)) {
                for e in rd.flatten() {
                    let n = e.file_name();
                    if n.to_string_lossy().starts_with(&format!("{hx}-"))
                        && copy_cache_file(
                            &e.path(),
                            &dst_meta.join("thumbs").join(ab).join(&n),
                            opts.dry_run,
                        )?
                        .is_some()
                    {
                        cx.rep.thumbs_files += 1;
                    }
                }
            }
        }

        let mut rep = cx.rep;
        if opts.dry_run {
            rep.items_refreshed = self.read(|c| {
                Ok(c.query_row(
                    "SELECT count(*) FROM item WHERE space=?1 AND deleted=0",
                    [sp.id],
                    |r| r.get::<_, i64>(0),
                )?)
            })? as u64;
            return Ok(rep);
        }
        if opts.verify {
            rep.verified_files += verify_tree(&src_tree, &dst_tree)?;
            if src_ver.is_dir() {
                rep.verified_files += verify_tree(&src_ver, &dst_ver)?;
            }
            if src_trash.is_dir() {
                rep.verified_files += verify_tree(&src_trash, &dst_trash)?;
            }
        }

        // dev/ino of every live item, read from the copy
        let rows: HashMap<i64, Row> = self.read(|c| {
            let mut st =
                c.prepare("SELECT id,parent,name,is_dir FROM item WHERE space=?1 AND deleted=0")?;
            Ok(st
                .query_map([sp.id], |r| {
                    Ok((
                        r.get::<_, i64>(0)?,
                        Row {
                            parent: r.get(1)?,
                            name: r.get(2)?,
                            is_dir: r.get::<_, i64>(3)? != 0,
                        },
                    ))
                })?
                .collect::<std::result::Result<_, _>>()?)
        })?;
        let mut stamps: Vec<(i64, i64, i64)> = Vec::with_capacity(rows.len());
        for (id, row) in &rows {
            let mut rel = Vec::new();
            let mut cur = (*id, row);
            let mut ok = true;
            while cur.0 != sp.root_item {
                rel.push(cur.1.name.as_str());
                match rows.get(&cur.1.parent) {
                    Some(p) if rel.len() < 4096 => cur = (cur.1.parent, p),
                    _ => {
                        ok = false;
                        break;
                    }
                }
            }
            let mut p = dst_tree.clone();
            for c in rel.iter().rev() {
                p.push(c);
            }
            match fs::symlink_metadata(&p) {
                Ok(md) if ok && md.is_dir() == row.is_dir => {
                    let (dev, ino) = crate::store::dev_ino(&md);
                    stamps.push((*id, dev, ino));
                }
                _ => rep.items_missing += 1,
            }
        }

        {
            let mut c = self.writer()?;
            let tx = c.transaction_with_behavior(TransactionBehavior::Immediate)?;
            let still: Option<String> = tx
                .query_row("SELECT volume FROM space WHERE id=?1", [sp.id], |r| {
                    r.get(0)
                })
                .optional()?;
            let now: (i64, i64, i64) = {
                let (n, m): (i64, i64) = tx.query_row(
                    "SELECT count(*), COALESCE(max(id),0) FROM item WHERE space=?1",
                    [sp.id],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )?;
                (Self::head_in(&tx, sp.id)?, n, m)
            };
            if still.as_deref() != Some(sp.volume.as_str()) || now != before {
                return Err(other(
                    "the space changed while it was being copied (is the server running?): nothing was switched",
                ));
            }
            {
                let mut up = tx.prepare("UPDATE item SET dev=?2, ino=?3 WHERE id=?1")?;
                for (id, dev, ino) in &stamps {
                    up.execute(params![id, dev, ino])?;
                }
            }
            rep.items_refreshed = stamps.len() as u64;
            tx.execute(
                "UPDATE space SET volume=?2, root_path=NULL WHERE id=?1",
                params![sp.id, to],
            )?;
            crate::fault!(self, MoveCommit);
            tx.commit()?;
        }
        self.reload_spaces_inner()?;
        let _ = fs::remove_file(&marker);
        let _ = fsops::fsync_dir(&dst_meta.join("tmp"));
        Ok(rep)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commit::Put;
    use crate::intent::{Fault, Point};
    use crate::model::{Actor, Base, SpaceInfo};
    use crate::store::{StoreConfig, mtime_ns};
    use crate::testutil::tmpdir;
    use std::path::PathBuf;

    fn rel(p: &str) -> Vec<String> {
        p.split('/').map(str::to_owned).collect()
    }

    /// Two volumes: `cache` (hosts meta.sqlite) and `array`. Invented data only.
    fn open(a: &Path, b: &Path) -> Store {
        Store::open(
            vec![
                ("cache".into(), a.to_path_buf()),
                ("array".into(), b.to_path_buf()),
            ],
            StoreConfig::default(),
        )
        .unwrap()
    }

    fn put(s: &Store, sp: &SpaceInfo, path: &str, data: &[u8]) {
        let st = s.stage_path(sp);
        fs::write(&st, data).unwrap();
        let a = Actor::new("test");
        s.commit_put(sp, &rel(path), &st, &Put::new(&Base::Any, &a))
            .unwrap();
    }

    fn count(s: &Store, sql: &str) -> i64 {
        s.read(|c| Ok(c.query_row(sql, [], |r| r.get(0))?)).unwrap()
    }

    /// A space with files, a folder, a version, a trashed file, caches, a member, an identity, a share.
    fn fixture() -> (Store, SpaceInfo, PathBuf, PathBuf) {
        let (a, b) = (tmpdir("mv-cache"), tmpdir("mv-array"));
        let s = open(&a, &b);
        let sp = s
            .add_space("family-docs", "family", "family", "cache", None)
            .unwrap();
        put(&s, &sp, "letter.txt", b"first draft");
        put(&s, &sp, "letter.txt", b"second draft, longer"); // -> one version
        let act0 = Actor::new("test");
        s.commit_mkdir(&sp, &rel("folder"), &act0).unwrap();
        s.commit_mkdir(&sp, &rel("folder/deep"), &act0).unwrap();
        put(&s, &sp, "folder/note.txt", b"a note");
        put(&s, &sp, "folder/deep/pic.bin", &[7_u8; 5000]);
        put(&s, &sp, "gone.txt", b"to be trashed");
        let act = Actor::new("test");
        s.commit_delete(&sp, &rel("gone.txt"), &Base::Any, &act)
            .unwrap();
        let m = s.lookup(sp.id, &rel("letter.txt")).unwrap().unwrap();
        s.identity_add(m.id, "paperless", "alice", "doc/1", "family")
            .unwrap();
        s.set_member(sp.id, "family", "bob", crate::members::Role::Read, "family")
            .unwrap();
        s.share_insert(
            &crate::sharelink::ShareRow {
                id: "sh1".into(),
                producer: "alice".into(),
                owner: "alice".into(),
                space: Some(sp.id),
                title: "t".into(),
                created: 1,
                expires: 9_999_999_999,
                state: "active".into(),
                bytes: 1,
                entries: 1,
                max_downloads: None,
                mode: "view".into(),
                ended: None,
                scan: "clean".into(),
            },
            "alice",
        )
        .unwrap();
        // caches keyed by content
        let h = crate::model::hex(&m.hash.clone().unwrap());
        fs::write(a.join(".eri/text").join(format!("{h}.txt")), "extracted").unwrap();
        fs::create_dir_all(a.join(".eri/thumbs").join(&h[..2])).unwrap();
        fs::write(
            a.join(".eri/thumbs")
                .join(&h[..2])
                .join(format!("{h}-256.jpg")),
            "jpg",
        )
        .unwrap();
        // a file with a special mode and an old mtime
        let pic = sp.root.join("folder/deep/pic.bin");
        fs::set_permissions(&pic, fs::Permissions::from_mode(0o640)).unwrap();
        File::options()
            .write(true)
            .open(&pic)
            .unwrap()
            .set_modified(UNIX_EPOCH + Duration::new(1_500_000_000, 123_456_789))
            .unwrap();
        let sp = s.space("family-docs").unwrap();
        s.scan_space(&sp, &crate::scan::ScanOpts::default())
            .unwrap();
        (s, sp, a, b)
    }

    /// Every row of the tables a move must not touch, as text.
    fn untouched(s: &Store) -> String {
        let mut out = String::new();
        for t in [
            "journal",
            "share_link",
            "doc_identity",
            "space_member",
            "version",
            "trash",
            "doc",
            "job",
        ] {
            let rows: Vec<String> = s
                .read(|c| {
                    let mut st = c.prepare(&format!("SELECT * FROM {t}"))?;
                    let n = st.column_count();
                    Ok(st
                        .query_map([], |r| {
                            Ok((0..n)
                                .map(|i| format!("{:?}", r.get_ref(i).unwrap()))
                                .collect::<Vec<_>>()
                                .join("|"))
                        })?
                        .collect::<std::result::Result<_, _>>()?)
                })
                .unwrap();
            out.push_str(&format!("{t}:{}\n", rows.join("\n")));
        }
        out
    }

    fn items(s: &Store) -> Vec<(i64, i64, i64)> {
        s.read(|c| {
            let mut st = c.prepare("SELECT id,dev,ino FROM item ORDER BY id")?;
            Ok(st
                .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
                .collect::<std::result::Result<_, _>>()?)
        })
        .unwrap()
    }

    #[test]
    fn moves_everything_and_refreshes_the_index() {
        let (s, sp, a, b) = fixture();
        let before = untouched(&s);
        let old_items = items(&s);
        let r = s
            .move_space(
                "family-docs",
                "array",
                MoveOpts {
                    dry_run: false,
                    verify: true,
                },
            )
            .unwrap();
        assert!(!r.dry_run);
        assert_eq!((r.files, r.versions_files, r.trash_files), (3, 1, 1));
        assert_eq!((r.text_files, r.thumbs_files), (1, 1));
        assert_eq!(r.items_missing, 0);
        assert!(r.verified_files >= 5);

        let sp2 = s.space("family-docs").unwrap();
        assert_eq!(sp2.volume, "array");
        assert_eq!(sp2.root, b.join("spaces/family-docs"));
        assert_eq!(
            fs::read(sp2.root.join("letter.txt")).unwrap(),
            b"second draft, longer"
        );
        assert!(b.join(".eri/text").read_dir().unwrap().next().is_some());
        // the old tree and slice are left as they were
        assert_eq!(
            fs::read(sp.root.join("letter.txt")).unwrap(),
            b"second draft, longer"
        );
        assert!(a.join(".eri/versions/family-docs").is_dir());
        // mode and mtime preserved
        let (o, n) = (
            fs::metadata(sp.root.join("folder/deep/pic.bin")).unwrap(),
            fs::metadata(sp2.root.join("folder/deep/pic.bin")).unwrap(),
        );
        assert_eq!(n.mode() & 0o7777, 0o640);
        assert_eq!(mtime_ns(&n), mtime_ns(&o));
        assert_eq!(mtime_ns(&n), 1_500_000_000_123_456_789);
        // dev/ino come from the copy, for every live item
        for (id, _, _) in old_items.iter().filter(|(id, _, _)| *id != 0) {
            let m = s.get(*id).unwrap();
            let Some(m) = m else { continue };
            let p = s.phys(&sp2, &s.path_of(*id).unwrap()).unwrap();
            let md = fs::metadata(&p).unwrap();
            assert_eq!((m.dev, m.ino), crate::store::dev_ino(&md), "{p:?}");
        }
        // everything that is not a location is byte-identical
        assert_eq!(untouched(&s), before);
        // versions and trash work from the new volume
        let m = s.lookup(sp2.id, &rel("letter.txt")).unwrap().unwrap();
        let vs = s.versions(m.id).unwrap();
        assert_eq!(vs.len(), 1);
        let act = Actor::new("test");
        s.restore_version(&sp2, vs[0].0, &act).unwrap();
        assert_eq!(
            fs::read(sp2.root.join("letter.txt")).unwrap(),
            b"first draft"
        );
        let t = s.trash_list(sp2.id).unwrap();
        assert_eq!(t.len(), 1);
        s.restore_trash(&sp2, t[0].0, &act).unwrap();
        assert_eq!(
            fs::read(sp2.root.join("gone.txt")).unwrap(),
            b"to be trashed"
        );
        // the marker is gone, a scan finds nothing to change
        assert!(!b.join(".eri/tmp/space-move-family-docs.marker").exists());
        let sc = s
            .scan_space(&sp2, &crate::scan::ScanOpts::default())
            .unwrap();
        assert_eq!(
            (sc.created, sc.modified, sc.moved, sc.deleted),
            (0, 0, 0, 0)
        );
    }

    #[test]
    fn a_new_run_after_success_is_refused_and_so_are_bad_targets() {
        let (s, _sp, _a, b) = fixture();
        let e = s
            .move_space("family-docs", "nowhere", MoveOpts::default())
            .unwrap_err();
        assert!(e.to_string().contains("unknown volume"), "{e}");
        let e = s
            .move_space("family-docs", "cache", MoveOpts::default())
            .unwrap_err();
        assert!(e.to_string().contains("already on volume"), "{e}");
        assert!(
            s.move_space("missing", "array", MoveOpts::default())
                .is_err()
        );
        // foreign data at the destination: refused, untouched
        fs::create_dir_all(b.join("spaces/family-docs")).unwrap();
        fs::write(b.join("spaces/family-docs/other.txt"), "x").unwrap();
        let e = s
            .move_space("family-docs", "array", MoveOpts::default())
            .unwrap_err();
        assert!(
            e.to_string().contains("not from an interrupted move"),
            "{e}"
        );
        assert_eq!(s.space("family-docs").unwrap().volume, "cache");
        assert!(b.join("spaces/family-docs/other.txt").exists());
        fs::remove_file(b.join("spaces/family-docs/other.txt")).unwrap();
        s.move_space("family-docs", "array", MoveOpts::default())
            .unwrap();
        let e = s
            .move_space("family-docs", "array", MoveOpts::default())
            .unwrap_err();
        assert!(e.to_string().contains("already on volume"), "{e}");
    }

    #[test]
    fn dry_run_counts_and_touches_nothing() {
        let (s, _sp, a, b) = fixture();
        let (before, items0) = (untouched(&s), items(&s));
        let r = s
            .move_space(
                "family-docs",
                "array",
                MoveOpts {
                    dry_run: true,
                    verify: false,
                },
            )
            .unwrap();
        assert!(r.dry_run);
        assert_eq!((r.files, r.versions_files, r.trash_files), (3, 1, 1));
        assert!(r.bytes > 5000 && r.items_refreshed >= 4);
        assert_eq!(s.space("family-docs").unwrap().volume, "cache");
        assert_eq!(untouched(&s), before);
        assert_eq!(items(&s), items0);
        assert!(b.join("spaces").read_dir().unwrap().next().is_none());
        assert!(b.join(".eri/tmp").read_dir().unwrap().all(|e| {
            !e.unwrap()
                .file_name()
                .to_string_lossy()
                .contains("space-move")
        }));
        assert!(b.join(".eri/versions").read_dir().unwrap().next().is_none());
        assert!(a.join("spaces/family-docs").is_dir());
    }

    #[test]
    fn a_crash_mid_copy_changes_nothing_and_a_rerun_finishes() {
        let (s, _sp, _a, b) = fixture();
        let (before, items0) = (untouched(&s), items(&s));
        s.arm(Point::MoveCopy, Fault::Crash);
        let e = s
            .move_space("family-docs", "array", MoveOpts::default())
            .unwrap_err();
        assert!(crate::intent::is_crash(&e));
        assert_eq!(s.space("family-docs").unwrap().volume, "cache");
        assert_eq!((untouched(&s), items(&s)), (before.clone(), items0));
        // debris of the dead run: a half file and a stranger, both pruned by the re-run
        let tree = b.join("spaces/family-docs");
        assert!(b.join(".eri/tmp/space-move-family-docs.marker").exists());
        fs::write(tree.join(PART), "half").unwrap();
        fs::write(tree.join("stray.txt"), "left over").unwrap();
        let r = s
            .move_space("family-docs", "array", MoveOpts::default())
            .unwrap();
        assert!(r.pruned >= 1, "{r}"); // the half file may be replaced by the copy itself
        assert!(!tree.join("stray.txt").exists() && !tree.join(PART).exists());
        assert_eq!(s.space("family-docs").unwrap().volume, "array");
        assert_eq!(untouched(&s), before);
    }

    #[test]
    fn a_crash_before_the_switch_is_resumed_without_recopying() {
        let (s, _sp, _a, _b) = fixture();
        let (before, items0) = (untouched(&s), items(&s));
        s.arm(Point::MoveCommit, Fault::Crash);
        let e = s
            .move_space("family-docs", "array", MoveOpts::default())
            .unwrap_err();
        assert!(crate::intent::is_crash(&e));
        // the transaction was dropped: volume, root_path and dev/ino are as before
        assert_eq!(s.space("family-docs").unwrap().volume, "cache");
        assert_eq!(items(&s), items0);
        assert_eq!(untouched(&s), before);
        let r = s
            .move_space("family-docs", "array", MoveOpts::default())
            .unwrap();
        assert_eq!(r.resumed, 3 + 1 + 1, "{r}");
        assert_eq!(s.space("family-docs").unwrap().volume, "array");
        assert_ne!(items(&s), items0);
    }

    #[test]
    fn unfinished_operations_and_a_changed_space_stop_the_move() {
        let (s, _sp, _a, _b) = fixture();
        {
            let c = s.writer().unwrap();
            c.execute(
                "INSERT INTO pending(space,op,p1,ts) VALUES((SELECT id FROM space WHERE name='family-docs'),'put','x',1)",
                [],
            )
            .unwrap();
        }
        let e = s
            .move_space("family-docs", "array", MoveOpts::default())
            .unwrap_err();
        assert!(e.to_string().contains("unfinished"), "{e}");
        assert_eq!(
            count(&s, "SELECT count(*) FROM space WHERE volume='cache'"),
            1
        );
    }

    #[test]
    fn an_explicit_root_path_is_cleared_and_the_copy_lands_under_spaces() {
        let (a, b) = (tmpdir("mv-cache"), tmpdir("mv-array"));
        let s = open(&a, &b);
        let own = a.join("elsewhere");
        let sp = s
            .add_space_at("adopted", "personal", "alice", "cache", None, Some(&own))
            .unwrap();
        put(&s, &sp, "x.txt", b"invented");
        s.move_space("adopted", "array", MoveOpts::default())
            .unwrap();
        let sp = s.space("adopted").unwrap();
        assert_eq!(sp.root, b.join("spaces/adopted"));
        assert_eq!(
            count(&s, "SELECT count(*) FROM space WHERE root_path IS NOT NULL"),
            0
        );
        assert_eq!(fs::read(sp.root.join("x.txt")).unwrap(), b"invented");
        assert!(own.join("x.txt").exists());
    }
}
