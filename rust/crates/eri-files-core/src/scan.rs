// SPDX-License-Identifier: MPL-2.0
//! Observing the tree: the scanner, `adopt`, and crash recovery.
//!
//! Anything that changes the tree without going through `commit_*` (a person in a shell, `rsync`,
//! a network scanner dropping PDFs, a crash between the rename and the SQL commit) is found here and
//! becomes journal entries with its own revision (`actor = external`). The scanner NEVER writes to
//! the tree: it reads directories and file bytes, and writes only the index.
//!
//! Plan, then apply: the walk and the hashing run without the write lock; the changes are then
//! applied in short transactions, and every one is re-checked against the revision it was planned
//! from, so a commit that landed in between is never overwritten (the next scan sees the rest).

use crate::model::{Actor, Error, Meta, Result, SpaceInfo, is_hidden_name, valid_name};
use crate::names::{name_key, search_key};
use crate::store::{ITEM_COLS, Store, dev_ino, hash_file, mtime_ns, new_uid, row_meta};
use crate::time::now_secs;
use rusqlite::{OptionalExtension, params};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::PathBuf;

#[derive(Clone, Debug)]
pub struct ScanOpts {
    /// Hash new and changed files now. `false` indexes names and sizes only (a fast adopt); the
    /// pipeline's first stage fills the missing hashes.
    pub hash: bool,
    /// Refuse to apply a mass deletion (more than 50 items and 20% of the space) found by one scan.
    pub guard: bool,
    pub actor: Actor,
    /// Scan only below this folder (space-relative); `None` = the whole space.
    pub from: Option<Vec<String>>,
    /// Queue the pipeline for what the scan found.
    pub enqueue: bool,
    /// What to do with a file whose bytes changed outside ERI Files.
    pub external: ExternalPolicy,
}

/// The fate of a content change the scanner finds in a file the index already holds with a hash.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum ExternalPolicy {
    /// Adopt the new bytes (a new revision). The default of adopt, rebuild and the CLI: there the
    /// tree IS the truth by request.
    #[default]
    Accept,
    /// Report it in `anomaly` and leave the index alone: a managed space is writable only through
    /// ERI Files, so a changed hash is something to look at, never something to accept silently.
    Report,
}

impl Default for ScanOpts {
    fn default() -> Self {
        ScanOpts {
            hash: true,
            guard: true,
            actor: Actor::new("external"),
            from: None,
            enqueue: false,
            external: ExternalPolicy::Accept,
        }
    }
}

#[derive(Clone, Debug, Default)]
pub struct ScanReport {
    pub created: u64,
    pub modified: u64,
    pub moved: u64,
    pub deleted: u64,
    pub unchanged: u64,
    pub files: u64,
    pub dirs: u64,
    pub bytes: u64,
    pub hashed_bytes: u64,
    pub symlinks_skipped: u64,
    pub non_utf8_skipped: u64,
    /// Names that collide by `casefold(NFC)` inside one folder (the first one wins).
    pub collisions: Vec<String>,
    /// Deletions the guard refused to apply (a volume that vanished must not empty the index).
    pub guard_blocked: u64,
    /// Content changes made outside ERI Files that were reported, not adopted (`ExternalPolicy::Report`).
    pub external_changes: u64,
    /// Folders that vanished while they were being listed: the traversal was not complete, so no
    /// deletion is applied by this scan.
    pub listing_gone: u64,
    /// Items changed under us by a commit meanwhile (left for the next scan).
    pub skipped_busy: u64,
}

/// A `pending` row: id, space, first path, second path, staged file.
type PendingRow = (i64, i64, String, Option<String>, Option<String>);

#[derive(Clone, Debug)]
struct Row {
    id: i64,
    parent: i64,
    name: String,
    is_dir: bool,
    size: u64,
    mtime_ns: i64,
    hash: Option<Vec<u8>>,
    dev: i64,
    ino: i64,
    content_rev: i64,
    place_rev: i64,
}

#[derive(Clone, Copy, Debug)]
enum Parent {
    Db(i64),
    New(usize),
}

struct NewEntry {
    parent: Parent,
    name: String,
    is_dir: bool,
    size: u64,
    mtime_ns: i64,
    dev: i64,
    ino: i64,
    hash: Option<Vec<u8>>,
    path: PathBuf,
}

struct Modified {
    id: i64,
    content_rev: i64,
    size: u64,
    mtime_ns: i64,
    dev: i64,
    ino: i64,
    hash: Option<Vec<u8>>,
    /// Only the stat changed, the bytes are the same: no revision.
    quiet: bool,
}

fn load_rows(c: &rusqlite::Connection, space: i64) -> Result<HashMap<i64, Row>> {
    let mut st = c.prepare(
        "SELECT id,parent,name,is_dir,size,mtime_ns,hash,dev,ino,content_rev,place_rev FROM item WHERE space=?1 AND deleted=0 AND parent<>0",
    )?;
    let rows = st
        .query_map([space], |r| {
            Ok(Row {
                id: r.get(0)?,
                parent: r.get(1)?,
                name: r.get(2)?,
                is_dir: r.get::<_, i64>(3)? != 0,
                size: u64::try_from(r.get::<_, i64>(4)?).unwrap_or(0),
                mtime_ns: r.get(5)?,
                hash: r.get(6)?,
                dev: r.get(7)?,
                ino: r.get(8)?,
                content_rev: r.get(9)?,
                place_rev: r.get(10)?,
            })
        })?
        .collect::<std::result::Result<Vec<_>, _>>()?;
    Ok(rows.into_iter().map(|r| (r.id, r)).collect())
}

/// Entries of a directory as the scanner sees them: sorted, hidden/odd names filtered, collisions folded.
struct Listing {
    entries: Vec<(String, fs::Metadata, PathBuf)>,
}

fn list_dir(path: &PathBuf, rep: &mut ScanReport, shown: &str) -> Result<Listing> {
    let mut v = Vec::new();
    for e in fs::read_dir(path)? {
        let e = e?;
        let ft = e.file_type()?;
        if ft.is_symlink() {
            rep.symlinks_skipped += 1;
            continue;
        }
        if !ft.is_dir() && !ft.is_file() {
            continue;
        }
        let Some(name) = e.file_name().to_str().map(str::to_owned) else {
            rep.non_utf8_skipped += 1;
            continue;
        };
        if is_hidden_name(&name) || !valid_name(&name) {
            continue;
        }
        let md = match e.metadata() {
            Ok(m) => m,
            Err(_) => continue, // vanished while we looked
        };
        v.push((name, md, e.path()));
    }
    v.sort_by(|a, b| a.0.cmp(&b.0));
    let mut seen: HashSet<String> = HashSet::new();
    let mut out = Vec::new();
    for e in v {
        if seen.insert(name_key(&e.0)) {
            out.push(e);
        } else {
            rep.collisions.push(format!("{shown}/{}", e.0));
        }
    }
    Ok(Listing { entries: out })
}

impl Store {
    /// Scan a space (or a folder of it) and bring the index in line with the tree.
    pub fn scan_space(&self, space: &SpaceInfo, o: &ScanOpts) -> Result<ScanReport> {
        let root = fs::metadata(&space.root).map_err(|e| {
            Error::Other(format!(
                "space root is not readable ({e}): scan refused, nothing deleted"
            ))
        })?;
        if !root.is_dir() {
            return Err(Error::Other("space root is not a directory".into()));
        }
        let mut rep = ScanReport::default();
        let start_id = self.scan_start(space, o.from.as_deref())?;
        let start_rel = self.path_of(start_id)?;
        let mut rows = self.read(|c| load_rows(c, space.id))?;
        let mut children: HashMap<i64, Vec<i64>> = HashMap::new();
        for r in rows.values() {
            children.entry(r.parent).or_default().push(r.id);
        }

        // Phase 1: walk what the index already knows; find folder moves by inode and apply them.
        let mut passes = 0;
        let (new_top, modified, seen, gone_roots) = loop {
            passes += 1;
            let mut pass_rep = ScanReport::default();
            let (new_top, modified, seen, gone_roots) = self.walk_known(
                space,
                start_id,
                &start_rel,
                &rows,
                &children,
                o,
                &mut pass_rep,
            )?;
            // keep the walk-only counters from the LAST pass
            rep.symlinks_skipped = pass_rep.symlinks_skipped;
            rep.non_utf8_skipped = pass_rep.non_utf8_skipped;
            rep.collisions = pass_rep.collisions.clone();
            rep.unchanged = pass_rep.unchanged;
            rep.listing_gone = pass_rep.listing_gone;
            rep.external_changes = pass_rep.external_changes;
            let gone_dirs: HashMap<(i64, i64), i64> = gone_roots
                .iter()
                .filter_map(|id| rows.get(id))
                .filter(|r| r.is_dir && r.ino != 0)
                .map(|r| ((r.dev, r.ino), r.id))
                .collect();
            let mut moved_dirs = 0;
            for ne in new_top.iter().filter(|n| n.is_dir) {
                if let (Some(&gid), Parent::Db(pid)) = (gone_dirs.get(&(ne.dev, ne.ino)), ne.parent)
                    && self.apply_move(space, &rows[&gid], pid, &ne.name, &o.actor)?
                {
                    moved_dirs += 1;
                }
            }
            if moved_dirs == 0 || passes >= 4 {
                break (new_top, modified, seen, gone_roots);
            }
            rep.moved += moved_dirs;
            rows = self.read(|c| load_rows(c, space.id))?;
            children.clear();
            for r in rows.values() {
                children.entry(r.parent).or_default().push(r.id);
            }
        };

        // Phase 2: descend into the new folders (everything below is new, or a moved file).
        let mut all_new: Vec<NewEntry> = Vec::new();
        let mut stack: Vec<usize> = Vec::new();
        for ne in new_top {
            let is_dir = ne.is_dir;
            all_new.push(ne);
            if is_dir {
                stack.push(all_new.len() - 1);
            }
        }
        while let Some(i) = stack.pop() {
            let path = all_new[i].path.clone();
            let shown = path.display().to_string();
            let l = list_dir(&path, &mut rep, &shown)?;
            for (name, md, p) in l.entries {
                let (dev, ino) = dev_ino(&md);
                let is_dir = md.is_dir();
                all_new.push(NewEntry {
                    parent: Parent::New(i),
                    name,
                    is_dir,
                    size: if is_dir { 0 } else { md.len() },
                    mtime_ns: mtime_ns(&md),
                    dev,
                    ino,
                    hash: None,
                    path: p,
                });
                if is_dir {
                    stack.push(all_new.len() - 1);
                }
            }
        }

        // Phase 3: match vanished files with new ones (a move): same inode and size, else same hash.
        let gone_files: Vec<i64> = {
            let mut v = Vec::new();
            let mut st: Vec<i64> = gone_roots.clone();
            while let Some(id) = st.pop() {
                match rows.get(&id) {
                    Some(r) if r.is_dir => {
                        st.extend(children.get(&id).cloned().unwrap_or_default())
                    }
                    Some(_) => v.push(id),
                    None => {}
                }
            }
            v
        };
        let mut gone_by_ino: HashMap<(i64, i64, u64), i64> = HashMap::new();
        let mut gone_by_hash: HashMap<Vec<u8>, i64> = HashMap::new();
        for id in &gone_files {
            let r = &rows[id];
            if r.ino != 0 {
                gone_by_ino.insert((r.dev, r.ino, r.size), r.id);
            }
            if let Some(h) = &r.hash {
                gone_by_hash.insert(h.clone(), r.id);
            }
        }
        let mut file_moves: Vec<(usize, i64)> = Vec::new();
        let mut matched_gone: HashSet<i64> = HashSet::new();
        for (i, ne) in all_new.iter_mut().enumerate() {
            if ne.is_dir {
                continue;
            }
            if let Some(&gid) = gone_by_ino.get(&(ne.dev, ne.ino, ne.size))
                && !matched_gone.contains(&gid)
            {
                matched_gone.insert(gid);
                file_moves.push((i, gid));
                continue;
            }
            if o.hash && !gone_by_hash.is_empty() && ne.size > 0 {
                let (h, n) = hash_file(&ne.path)?;
                rep.hashed_bytes += n;
                let hit = gone_by_hash
                    .get(&h)
                    .copied()
                    .filter(|g| !matched_gone.contains(g));
                ne.hash = Some(h);
                if let Some(gid) = hit {
                    matched_gone.insert(gid);
                    file_moves.push((i, gid));
                }
            }
        }
        let moved_idx: HashSet<usize> = file_moves.iter().map(|(i, _)| *i).collect();

        // Hash the remaining new files (streamed, one at a time).
        if o.hash {
            for (i, ne) in all_new.iter_mut().enumerate() {
                if !ne.is_dir && ne.hash.is_none() && !moved_idx.contains(&i) {
                    match hash_file(&ne.path) {
                        Ok((h, n)) => {
                            rep.hashed_bytes += n;
                            ne.size = n;
                            ne.hash = Some(h);
                        }
                        Err(_) => continue, // vanished: the next scan decides
                    }
                }
            }
        }

        // Phase 4: apply. Deletions first (they free names), then moves, creations, modifications.
        let live = rows.len() as u64;
        let gone_total: u64 = {
            let mut n = 0_u64;
            let mut st: Vec<i64> = gone_roots.clone();
            while let Some(id) = st.pop() {
                if !matched_gone.contains(&id) {
                    n += 1;
                }
                st.extend(children.get(&id).cloned().unwrap_or_default());
            }
            n
        };
        // circuit breaker: an incomplete traversal, or more disappearances than the configured
        // count AND ratio, applies nothing (a vanished volume must not empty the index)
        let guard_hit = o.guard
            && gone_total > 0
            && (rep.listing_gone > 0
                || (gone_total > self.cfg.stale_max_count
                    && (gone_total as f64) > self.cfg.stale_max_ratio * (live as f64)));
        if guard_hit {
            rep.guard_blocked = gone_total;
        } else {
            for id in &gone_roots {
                if matched_gone.contains(id) {
                    continue;
                }
                rep.deleted +=
                    self.apply_vanished(space, *id, &matched_gone, &rows, &children, &o.actor)?;
            }
        }
        for (i, gid) in &file_moves {
            let ne = &all_new[*i];
            if let Parent::Db(pid) = ne.parent
                && self.apply_move(space, &rows[gid], pid, &ne.name, &o.actor)?
            {
                rep.moved += 1;
            }
        }
        let mut created_ids: Vec<Option<i64>> = vec![None; all_new.len()];
        // moves into folders created by this very scan need the folder id first: create folders in order
        for (idx, ne) in all_new.iter().enumerate() {
            if !ne.is_dir {
                continue;
            }
            let pid = match ne.parent {
                Parent::Db(p) => Some(p),
                Parent::New(j) => created_ids[j],
            };
            let Some(pid) = pid else { continue };
            if let Some(id) = self.apply_create(space, pid, ne, &o.actor)? {
                created_ids[idx] = Some(id);
                rep.created += 1;
                rep.dirs += 1;
            }
        }
        for (i, gid) in &file_moves {
            let ne = &all_new[*i];
            if let Parent::New(j) = ne.parent
                && let Some(pid) = created_ids[j]
                && self.apply_move(space, &rows[gid], pid, &ne.name, &o.actor)?
            {
                rep.moved += 1;
            }
        }
        for (idx, ne) in all_new.iter().enumerate() {
            if ne.is_dir || moved_idx.contains(&idx) {
                continue;
            }
            let pid = match ne.parent {
                Parent::Db(p) => Some(p),
                Parent::New(j) => created_ids[j],
            };
            let Some(pid) = pid else { continue };
            if let Some(id) = self.apply_create(space, pid, ne, &o.actor)? {
                created_ids[idx] = Some(id);
                rep.created += 1;
                rep.files += 1;
                rep.bytes += ne.size;
                if o.enqueue
                    && let Some(h) = &ne.hash
                {
                    self.enqueue(id, "dedup", h)?;
                }
            }
        }
        for m in modified {
            if self.apply_modify(space, &m, &o.actor)? {
                if !m.quiet {
                    rep.modified += 1;
                    if o.enqueue
                        && let Some(h) = &m.hash
                    {
                        self.enqueue(m.id, "dedup", h)?;
                    }
                }
            } else {
                rep.skipped_busy += 1;
            }
        }
        let _ = seen;
        rep.files += rep.unchanged;
        Ok(rep)
    }

    fn scan_start(&self, space: &SpaceInfo, from: Option<&[String]>) -> Result<i64> {
        let Some(rel) = from else {
            return Ok(space.root_item);
        };
        let mut cut = rel.len();
        loop {
            if let Some(m) = self.lookup(space.id, &rel[..cut])?
                && m.is_dir
            {
                return Ok(m.id);
            }
            if cut == 0 {
                return Ok(space.root_item);
            }
            cut -= 1;
        }
    }

    /// Walk the folders the index knows. Returns (new entries directly under known folders,
    /// modified files, ids seen, roots of vanished subtrees).
    #[allow(clippy::type_complexity)]
    #[allow(clippy::too_many_arguments)]
    fn walk_known(
        &self,
        space: &SpaceInfo,
        start: i64,
        start_rel: &[String],
        rows: &HashMap<i64, Row>,
        children: &HashMap<i64, Vec<i64>>,
        o: &ScanOpts,
        rep: &mut ScanReport,
    ) -> Result<(Vec<NewEntry>, Vec<Modified>, HashSet<i64>, Vec<i64>)> {
        let mut new_top = Vec::new();
        let mut modified = Vec::new();
        let mut seen: HashSet<i64> = HashSet::new();
        let mut gone_roots = Vec::new();
        let mut stack: Vec<(i64, PathBuf)> = vec![(
            start,
            self.phys(space, start_rel).ok_or(Error::InvalidName)?,
        )];
        while let Some((dir_id, path)) = stack.pop() {
            let shown = format!("dir#{dir_id}");
            let listing = match list_dir(&path, rep, &shown) {
                Ok(l) => l,
                Err(Error::Io(e)) if e.kind() == std::io::ErrorKind::NotFound => {
                    // the folder is gone from the tree: its whole subtree vanished (handled by the
                    // parent). The traversal is no longer provably complete: no deletions this scan.
                    rep.listing_gone += 1;
                    continue;
                }
                Err(e) => return Err(e),
            };
            let kids = children.get(&dir_id).map(Vec::as_slice).unwrap_or_default();
            let mut by_key: HashMap<String, &Row> = HashMap::new();
            for k in kids {
                if let Some(r) = rows.get(k) {
                    by_key.insert(name_key(&r.name), r);
                }
            }
            let mut matched: HashSet<i64> = HashSet::new();
            for (name, md, p) in listing.entries {
                let (dev, ino) = dev_ino(&md);
                let key = name_key(&name);
                match by_key.get(&key) {
                    Some(r) if r.is_dir == md.is_dir() => {
                        matched.insert(r.id);
                        seen.insert(r.id);
                        if r.name != name {
                            // case / Unicode-form rename done outside: a move of the same item
                            let _ = self.apply_move(space, r, dir_id, &name, &o.actor)?;
                        }
                        if md.is_dir() {
                            stack.push((r.id, p));
                        } else if r.size == md.len()
                            && r.mtime_ns == mtime_ns(&md)
                            && r.ino == ino
                            && r.dev == dev
                            && (r.hash.is_some() || !o.hash)
                        {
                            rep.unchanged += 1;
                        } else if o.hash || r.hash.is_some() {
                            let (h, n) = match hash_file(&p) {
                                Ok(x) => x,
                                Err(_) => continue,
                            };
                            rep.hashed_bytes += n;
                            let same = r.hash.as_deref() == Some(h.as_slice());
                            if !same && o.external == ExternalPolicy::Report && r.hash.is_some() {
                                let shown =
                                    self.path_of(r.id).map(|p| p.join("/")).unwrap_or_default();
                                let c = self.writer()?;
                                Self::record_anomaly(
                                    &c,
                                    &crate::intent::Anomaly {
                                        space: space.id,
                                        kind: "external_change",
                                        path: &shown,
                                        item: Some(r.id),
                                        expected: r.hash.as_deref(),
                                        found: Some(&h),
                                        detail: "the content changed outside ERI Files; not adopted",
                                    },
                                )?;
                                rep.external_changes += 1;
                                continue;
                            }
                            modified.push(Modified {
                                id: r.id,
                                content_rev: r.content_rev,
                                size: n,
                                mtime_ns: mtime_ns(&md),
                                dev,
                                ino,
                                hash: Some(h),
                                quiet: same,
                            });
                        } else {
                            modified.push(Modified {
                                id: r.id,
                                content_rev: r.content_rev,
                                size: md.len(),
                                mtime_ns: mtime_ns(&md),
                                dev,
                                ino,
                                hash: None,
                                quiet: false,
                            });
                        }
                    }
                    other => {
                        if let Some(r) = other {
                            // same name, other kind: the old one vanished, a new one appeared
                            matched.insert(r.id);
                            gone_roots.push(r.id);
                        }
                        new_top.push(NewEntry {
                            parent: Parent::Db(dir_id),
                            name,
                            is_dir: md.is_dir(),
                            size: if md.is_dir() { 0 } else { md.len() },
                            mtime_ns: mtime_ns(&md),
                            dev,
                            ino,
                            hash: None,
                            path: p,
                        });
                    }
                }
            }
            for k in kids {
                if !matched.contains(k) {
                    gone_roots.push(*k);
                }
            }
        }
        Ok((new_top, modified, seen, gone_roots))
    }

    /// Re-point an item to `(parent, name)`. `false` if it changed meanwhile or the name is taken.
    fn apply_move(
        &self,
        space: &SpaceInfo,
        row: &Row,
        parent: i64,
        name: &str,
        actor: &Actor,
    ) -> Result<bool> {
        let mut c = self.writer()?;
        let tx = c.transaction()?;
        let cur: Option<Meta> = tx
            .query_row(
                &format!("SELECT {ITEM_COLS} FROM item WHERE id=?1 AND deleted=0"),
                [row.id],
                row_meta,
            )
            .optional()?;
        let Some(cur) = cur else { return Ok(false) };
        if cur.place_rev != row.place_rev {
            return Ok(false);
        }
        let taken: Option<i64> = tx
            .query_row(
                "SELECT id FROM item WHERE parent=?1 AND name_key=?2 AND deleted=0 AND id<>?3",
                params![parent, name_key(name), row.id],
                |r| r.get(0),
            )
            .optional()?;
        if taken.is_some() {
            return Ok(false);
        }
        tx.execute(
            "UPDATE item SET parent=?1,name=?2,name_key=?3,search_key=?5,place_rev=place_rev+1 WHERE id=?4",
            params![parent, name, name_key(name), row.id, search_key(name)],
        )?;
        let m: Meta = tx.query_row(
            &format!("SELECT {ITEM_COLS} FROM item WHERE id=?1"),
            [row.id],
            row_meta,
        )?;
        Self::journal_from(
            &tx,
            &m,
            "move",
            actor,
            &[parent, cur.parent],
            Some(cur.parent),
        )?;
        tx.commit()?;
        let _ = space;
        Ok(true)
    }

    fn apply_create(
        &self,
        space: &SpaceInfo,
        parent: i64,
        ne: &NewEntry,
        actor: &Actor,
    ) -> Result<Option<i64>> {
        let mut c = self.writer()?;
        let tx = c.transaction()?;
        let r = tx.execute(
            "INSERT INTO item(uid,space,parent,name,name_key,search_key,is_dir,size,mtime_ns,hash,dev,ino) VALUES(?1,?2,?3,?4,?5,?12,?6,?7,?8,?9,?10,?11)",
            params![
                new_uid().as_slice(),
                space.id,
                parent,
                ne.name,
                name_key(&ne.name),
                i64::from(ne.is_dir),
                i64::try_from(ne.size).unwrap_or(i64::MAX),
                ne.mtime_ns,
                ne.hash,
                ne.dev,
                ne.ino,
                search_key(&ne.name)
            ],
        );
        match r {
            Ok(_) => {}
            Err(rusqlite::Error::SqliteFailure(f, _))
                if f.code == rusqlite::ErrorCode::ConstraintViolation =>
            {
                return Ok(None); // a commit created the same name meanwhile
            }
            Err(e) => return Err(e.into()),
        }
        let id = tx.last_insert_rowid();
        let m: Meta = tx.query_row(
            &format!("SELECT {ITEM_COLS} FROM item WHERE id=?1"),
            [id],
            row_meta,
        )?;
        Self::journal(&tx, &m, "create", actor, &[parent, id])?;
        tx.commit()?;
        Ok(Some(id))
    }

    fn apply_modify(&self, space: &SpaceInfo, m: &Modified, actor: &Actor) -> Result<bool> {
        let mut c = self.writer()?;
        let tx = c.transaction()?;
        let cur: Option<Meta> = tx
            .query_row(
                &format!("SELECT {ITEM_COLS} FROM item WHERE id=?1 AND deleted=0"),
                [m.id],
                row_meta,
            )
            .optional()?;
        let Some(cur) = cur else { return Ok(false) };
        if cur.content_rev != m.content_rev {
            return Ok(false);
        }
        if m.quiet {
            tx.execute(
                "UPDATE item SET mtime_ns=?1,dev=?2,ino=?3,size=?4 WHERE id=?5",
                params![
                    m.mtime_ns,
                    m.dev,
                    m.ino,
                    i64::try_from(m.size).unwrap_or(i64::MAX),
                    m.id
                ],
            )?;
        } else if m.hash.is_none() {
            // not hashing: record the stat, the bytes are unknown until the pipeline hashes them
            tx.execute(
                "UPDATE item SET mtime_ns=?1,dev=?2,ino=?3,size=?4,hash=NULL,content_rev=content_rev+1 WHERE id=?5",
                params![m.mtime_ns, m.dev, m.ino, i64::try_from(m.size).unwrap_or(i64::MAX), m.id],
            )?;
        } else {
            tx.execute(
                "UPDATE item SET mtime_ns=?1,dev=?2,ino=?3,size=?4,hash=?5,content_rev=content_rev+1 WHERE id=?6",
                params![m.mtime_ns, m.dev, m.ino, i64::try_from(m.size).unwrap_or(i64::MAX), m.hash, m.id],
            )?;
        }
        if !m.quiet {
            let nm: Meta = tx.query_row(
                &format!("SELECT {ITEM_COLS} FROM item WHERE id=?1"),
                [m.id],
                row_meta,
            )?;
            Self::journal(&tx, &nm, "content", actor, &[nm.parent])?;
        }
        tx.commit()?;
        let _ = space;
        Ok(true)
    }

    /// Mark a vanished subtree deleted (`deleted = -2`: gone from the tree, nothing in the trash).
    fn apply_vanished(
        &self,
        _space: &SpaceInfo,
        root: i64,
        keep: &HashSet<i64>,
        rows: &HashMap<i64, Row>,
        children: &HashMap<i64, Vec<i64>>,
        actor: &Actor,
    ) -> Result<u64> {
        let mut ids = Vec::new();
        let mut st = vec![root];
        while let Some(id) = st.pop() {
            if keep.contains(&id) {
                continue;
            }
            ids.push(id);
            st.extend(children.get(&id).cloned().unwrap_or_default());
        }
        let mut c = self.writer()?;
        let tx = c.transaction()?;
        let mut n = 0;
        let Some(r) = rows.get(&root) else {
            return Ok(0);
        };
        let cur: Option<Meta> = tx
            .query_row(
                &format!("SELECT {ITEM_COLS} FROM item WHERE id=?1 AND deleted=0"),
                [root],
                row_meta,
            )
            .optional()?;
        let Some(cur) = cur else { return Ok(0) };
        if cur.place_rev != r.place_rev || cur.content_rev != r.content_rev {
            return Ok(0);
        }
        for id in &ids {
            Self::drop_folder_grants_of(&tx, *id)?;
            n += tx.execute("UPDATE item SET deleted=-2 WHERE id=?1 AND deleted=0", [id])?;
        }
        Self::journal(&tx, &cur, "delete", actor, &[cur.parent])?;
        tx.commit()?;
        Ok(n as u64)
    }

    // ---- crash recovery -------------------------------------------------------------------

    /// Resolve the intents (`pending` rows) a crash left, BEFORE anything is served (spec 0991).
    /// Intents written by this build are decided by `intent.rs` (roll back, roll forward or report
    /// an anomaly); rows from F1, which carry no hashes, fall back to re-reading their folders (the
    /// tree is the truth). Returns how many were resolved. Also drops orphan staging files.
    pub fn recover(&self) -> Result<usize> {
        let (done, legacy) = self.recover_intents()?;
        let rows: Vec<PendingRow> = legacy
            .iter()
            .map(|i| (i.id, i.space, i.p1.clone(), i.p2.clone(), i.staged.clone()))
            .collect();
        for (id, space_id, p1, p2, staged) in &rows {
            if let Some(space) = self.space_by_id(*space_id) {
                for p in std::iter::once(p1).chain(p2.iter()) {
                    let rel: Vec<String> = p.split('/').map(str::to_owned).collect();
                    let parent: Vec<String> = rel[..rel.len().saturating_sub(1)].to_vec();
                    let o = ScanOpts {
                        actor: Actor::new("recovery"),
                        from: Some(parent),
                        enqueue: self.cfg.auto_jobs,
                        guard: false,
                        ..ScanOpts::default()
                    };
                    self.scan_space(&space, &o)?;
                }
            }
            if let Some(s) = staged {
                let _ = fs::remove_file(s);
            }
            let c = self.writer()?;
            c.execute("DELETE FROM pending WHERE id=?1", [id])?;
        }
        let rows_len = rows.len() + done;
        // staging files nobody refers to: nothing is running yet at start-up
        for (name, _) in self.volumes() {
            if let Some(m) = self.meta_dir(&name)
                && let Ok(rd) = fs::read_dir(m.join("tmp"))
            {
                for e in rd.flatten() {
                    if e.file_name().to_string_lossy().starts_with("up-") {
                        let _ = fs::remove_file(e.path());
                    }
                }
            }
        }
        let _ = now_secs();
        Ok(rows_len)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commit::tests::{mk, put};
    use crate::model::Base;

    fn rel(p: &str) -> Vec<String> {
        p.split('/').map(str::to_owned).collect()
    }

    #[test]
    fn adopt_then_external_changes_are_found_and_nothing_in_the_tree_changes() {
        let (base, s, sp) = mk();
        let root = base.join("spaces/personal-alice");
        fs::create_dir_all(root.join("Docs/Sub")).unwrap();
        fs::write(root.join("Docs/a.txt"), b"alpha").unwrap();
        fs::write(root.join("Docs/Sub/b.txt"), b"beta").unwrap();
        fs::write(root.join("top.txt"), b"gamma").unwrap();
        let snap = snapshot(&root);
        let r = s.scan_space(&sp, &ScanOpts::default()).unwrap();
        assert_eq!((r.created, r.files, r.dirs), (5, 3, 2));
        assert_eq!(snapshot(&root), snap, "adopt must not touch the tree");
        assert_eq!(
            s.names_inconsistent().unwrap(),
            0,
            "the scanner writes the search key too"
        );
        // second scan: nothing to do
        let r = s.scan_space(&sp, &ScanOpts::default()).unwrap();
        assert_eq!((r.created, r.modified, r.moved, r.deleted), (0, 0, 0, 0));

        // external edits: modify, add, rename file, rename folder, delete
        fs::write(root.join("Docs/a.txt"), b"alpha-2").unwrap();
        fs::write(root.join("new.txt"), b"fresh").unwrap();
        fs::rename(root.join("top.txt"), root.join("renamed.txt")).unwrap();
        fs::rename(root.join("Docs/Sub"), root.join("Moved")).unwrap();
        let uid_b = s
            .lookup(sp.id, &rel("Docs/Sub/b.txt"))
            .unwrap()
            .unwrap()
            .uid;
        let uid_top = s.lookup(sp.id, &rel("top.txt")).unwrap().unwrap().uid;
        let r = s.scan_space(&sp, &ScanOpts::default()).unwrap();
        assert_eq!((r.modified, r.created, r.deleted), (1, 1, 0), "{r:?}");
        assert_eq!(r.moved, 2, "{r:?}");
        // ids survive the moves
        assert_eq!(
            s.lookup(sp.id, &rel("Moved/b.txt")).unwrap().unwrap().uid,
            uid_b
        );
        assert_eq!(
            s.lookup(sp.id, &rel("renamed.txt")).unwrap().unwrap().uid,
            uid_top
        );
        assert!(s.lookup(sp.id, &rel("top.txt")).unwrap().is_none());
        assert_eq!(
            s.lookup(sp.id, &rel("Docs/a.txt"))
                .unwrap()
                .unwrap()
                .content_rev,
            2
        );

        fs::remove_file(root.join("new.txt")).unwrap();
        let r = s.scan_space(&sp, &ScanOpts::default()).unwrap();
        assert_eq!(r.deleted, 1);
        assert!(s.lookup(sp.id, &rel("new.txt")).unwrap().is_none());
    }

    fn snapshot(root: &std::path::Path) -> Vec<(String, u64, i64, u64)> {
        use std::os::unix::fs::MetadataExt;
        let mut v = Vec::new();
        let mut st = vec![root.to_path_buf()];
        while let Some(d) = st.pop() {
            for e in fs::read_dir(&d).unwrap().flatten() {
                let md = e.metadata().unwrap();
                v.push((
                    e.path().display().to_string(),
                    md.ino(),
                    md.mtime_nsec(),
                    md.len(),
                ));
                if md.is_dir() {
                    st.push(e.path());
                }
            }
        }
        v.sort();
        v
    }

    #[test]
    fn a_vanished_volume_never_empties_the_index() {
        let (base, s, sp) = mk();
        let root = base.join("spaces/personal-alice");
        for i in 0..80 {
            fs::write(root.join(format!("f{i}.txt")), format!("content {i}")).unwrap();
        }
        s.scan_space(&sp, &ScanOpts::default()).unwrap();
        // the directory content disappears (a volume that was not mounted)
        for e in fs::read_dir(&root).unwrap().flatten() {
            fs::remove_file(e.path()).unwrap();
        }
        let r = s.scan_space(&sp, &ScanOpts::default()).unwrap();
        assert_eq!(r.deleted, 0);
        assert_eq!(r.guard_blocked, 80);
        assert_eq!(s.count_items().unwrap(), 80);
        // and a missing root is an error, not a deletion
        fs::remove_dir(&root).unwrap();
        assert!(s.scan_space(&sp, &ScanOpts::default()).is_err());
        assert_eq!(s.count_items().unwrap(), 80);
    }

    #[test]
    fn recovery_reads_the_tree_after_a_crash_between_rename_and_commit() {
        let (base, s, sp) = mk();
        put(&s, &sp, "doc.txt", b"v1", &Base::Any).unwrap();
        // simulate the crash: pending row written, new bytes renamed in, SQL transaction never ran
        {
            let c = s.writer().unwrap();
            c.execute(
                "INSERT INTO pending(space,op,p1,ts) VALUES(?1,'put','doc.txt',0)",
                [sp.id],
            )
            .unwrap();
        }
        fs::write(base.join("spaces/personal-alice/doc.txt"), b"v2 landed").unwrap();
        fs::write(base.join(".eri/tmp/up-orphan"), b"x").unwrap();
        assert_eq!(s.recover().unwrap(), 1);
        let m = s.lookup(sp.id, &rel("doc.txt")).unwrap().unwrap();
        assert_eq!(m.size, 9);
        assert_eq!(m.content_rev, 2);
        assert!(!base.join(".eri/tmp/up-orphan").exists());
        assert_eq!(s.stats().unwrap()["pending_commits"], 0);
    }

    #[test]
    fn name_collisions_are_reported_never_renamed() {
        let (base, s, sp) = mk();
        let root = base.join("spaces/personal-alice");
        fs::write(root.join("Report.pdf"), b"1").unwrap();
        fs::write(root.join("report.pdf"), b"2").unwrap();
        let r = s.scan_space(&sp, &ScanOpts::default()).unwrap();
        assert_eq!(r.created, 1);
        assert_eq!(r.collisions.len(), 1);
        assert!(root.join("Report.pdf").exists() && root.join("report.pdf").exists());
    }

    #[test]
    fn a_managed_scan_reports_changed_bytes_and_never_adopts_them() {
        let (base, s, sp) = mk();
        put(&s, &sp, "a.txt", b"original", &Base::Any).unwrap();
        let live = base.join("spaces/personal-alice/a.txt");
        fs::write(&live, b"tampered!").unwrap();
        let o = ScanOpts {
            external: ExternalPolicy::Report,
            ..ScanOpts::default()
        };
        let r = s.scan_space(&sp, &o).unwrap();
        assert_eq!((r.modified, r.external_changes), (0, 1), "{r:?}");
        let m = s.lookup(sp.id, &rel("a.txt")).unwrap().unwrap();
        assert_eq!(m.content_rev, 1, "the index did not adopt the new bytes");
        assert_eq!(m.size, 8);
        // the report is deduplicated across scans and visible
        s.scan_space(&sp, &o).unwrap();
        let an = s.anomalies(sp.id).unwrap();
        assert_eq!(an.len(), 1);
        assert_eq!(
            (an[0].1.as_str(), an[0].2.as_str()),
            ("external_change", "a.txt")
        );
        // a commit over it is refused as well
        assert!(put(&s, &sp, "a.txt", b"x", &Base::Any).is_err());
        // a person accepts: now it is a revision and the report closes
        s.accept_anomaly(&sp, an[0].0, &Actor::new("alice"))
            .unwrap();
        let m = s.lookup(sp.id, &rel("a.txt")).unwrap().unwrap();
        assert_eq!((m.content_rev, m.size), (2, 9));
        assert!(s.anomalies(sp.id).unwrap().is_empty());
        // a plain touch is not a change
        fs::write(&live, b"tampered!").unwrap();
        let r = s.scan_space(&sp, &o).unwrap();
        assert_eq!(r.external_changes, 0);
        // and the adopt/CLI default still adopts
        fs::write(&live, b"again....").unwrap();
        let r = s.scan_space(&sp, &ScanOpts::default()).unwrap();
        assert_eq!(r.modified, 1);
    }

    #[test]
    fn the_deletion_breaker_follows_the_configured_thresholds() {
        let base = crate::testutil::tmpdir("breaker");
        let cfg = crate::store::StoreConfig {
            stale_max_count: 3,
            stale_max_ratio: 0.5,
            ..crate::store::StoreConfig::default()
        };
        let s = Store::open(vec![("main".into(), base.clone())], cfg).unwrap();
        let sp = s
            .add_space("personal-alice", "personal", "alice", "main", None)
            .unwrap();
        let root = base.join("spaces/personal-alice");
        for i in 0..10 {
            fs::write(root.join(format!("f{i}.txt")), format!("{i}")).unwrap();
        }
        s.scan_space(&sp, &ScanOpts::default()).unwrap();
        // 3 files vanish: not above the count (3), applied
        for i in 0..3 {
            fs::remove_file(root.join(format!("f{i}.txt"))).unwrap();
        }
        assert_eq!(s.scan_space(&sp, &ScanOpts::default()).unwrap().deleted, 3);
        // 5 of the remaining 7 vanish: above the count AND above half: refused
        for i in 3..8 {
            fs::remove_file(root.join(format!("f{i}.txt"))).unwrap();
        }
        let r = s.scan_space(&sp, &ScanOpts::default()).unwrap();
        assert_eq!((r.deleted, r.guard_blocked), (0, 5));
        assert_eq!(
            s.count_items().unwrap(),
            7,
            "the 7 remaining files stay indexed"
        );
    }

    #[test]
    fn a_complete_traversal_applies_all_its_deletions() {
        let (base, s, sp) = mk();
        let root = base.join("spaces/personal-alice");
        fs::create_dir(root.join("d")).unwrap();
        fs::write(root.join("d/x.txt"), b"x").unwrap();
        fs::write(root.join("gone.txt"), b"g").unwrap();
        s.scan_space(&sp, &ScanOpts::default()).unwrap();
        fs::remove_file(root.join("gone.txt")).unwrap();
        fs::remove_dir_all(root.join("d")).unwrap();
        let r = s.scan_space(&sp, &ScanOpts::default()).unwrap();
        // `d` is gone from its parent's listing, so every listing succeeded: the traversal was complete
        assert_eq!(r.listing_gone, 0);
        assert_eq!(r.deleted, 3);
    }
}
