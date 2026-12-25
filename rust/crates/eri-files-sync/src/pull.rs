// SPDX-License-Identifier: MPL-2.0
//! One-way mirror of the index into a directory: the `pull` command.
//!
//! The server is the only authority and the directory is a copy of it, but a copy never destroys a byte it
//! did not write: a file `pull` did not create is left alone (`exists_untracked`), a file `pull` created and
//! the person edited is left alone (`locally_modified`), and only a file whose bytes are still exactly what
//! `pull` recorded is replaced or removed. Names are never rewritten; one that cannot be a name here, or that
//! collides with a sibling on a case-folding volume, is reported (`blocked`) and skipped.

use crate::fetch::{FetchErr, fetch_to};
use crate::index::Index;
use eri_sync_core::names;
use eri_sync_core::transport::Transport;
use eri_sync_core::types::{Hash, RItem, Rid};
use eri_sync_fs::dirfs::hash_file;
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

pub const STATE_DIR: &str = ".eri-files-sync";

#[derive(Debug, Default)]
pub struct Report {
    pub fetched: usize,
    pub unchanged: usize,
    pub moved: usize,
    pub removed: usize,
    /// (path, reason): `invalid_name`, `name_collision`, `exists_untracked`, `locally_modified`, `fetch_failed`,
    /// `kept_modified` (a file the server removed that was edited here)
    pub blocked: Vec<(String, String)>,
    /// A deletion pass that would remove too much waits for a person.
    pub guard: Option<String>,
}

pub struct Opts {
    pub case_insensitive: bool,
    pub confirm_mass_delete: bool,
}

fn name_ok(n: &str) -> bool {
    !n.is_empty()
        && n != "."
        && n != ".."
        && !n.contains(['/', '\0'])
        && n.len() <= 255
        && !n.ends_with(".eri-part")
        && n != STATE_DIR
}

struct Entry {
    item: RItem,
    rel: String,
}

/// Walk the index from the root; returns (dirs, files) with their relative paths.
fn layout(ix: &Index, root: &Rid, o: &Opts, rep: &mut Report) -> (Vec<Entry>, Vec<Entry>) {
    let (mut dirs, mut files) = (vec![], vec![]);
    let mut stack = vec![(root.clone(), String::new())];
    while let Some((id, base)) = stack.pop() {
        let mut keys = BTreeSet::new();
        for it in ix.children(&id) {
            let rel = if base.is_empty() {
                it.name.clone()
            } else {
                format!("{base}/{}", it.name)
            };
            if !name_ok(&it.name) {
                rep.blocked.push((rel, "invalid_name".into()));
                continue;
            }
            let k = if o.case_insensitive {
                names::key(&it.name)
            } else {
                it.name.clone()
            };
            if !keys.insert(k) {
                rep.blocked.push((rel, "name_collision".into()));
                continue;
            }
            if it.is_dir {
                stack.push((it.id.clone(), rel.clone()));
                dirs.push(Entry { item: it, rel });
            } else {
                files.push(Entry { item: it, rel });
            }
        }
    }
    dirs.sort_by(|a, b| a.rel.cmp(&b.rel));
    files.sort_by(|a, b| a.rel.cmp(&b.rel));
    (dirs, files)
}

fn abs(dir: &Path, rel: &str) -> PathBuf {
    rel.split('/').fold(dir.to_path_buf(), |p, s| p.join(s))
}

fn hash_of(p: &Path) -> Option<Hash> {
    if p.is_file() { hash_file(p).ok() } else { None }
}

pub fn pull(ix: &Index, t: &mut dyn Transport, dir: &Path, o: &Opts) -> Result<Report, String> {
    let root = ix.root().ok_or("the index has no root: refresh it first")?;
    let mut rep = Report::default();
    let (dirs, files) = layout(ix, &root, o, &mut rep);

    for d in &dirs {
        let p = abs(dir, &d.rel);
        if p.exists() && !p.is_dir() {
            rep.blocked.push((d.rel.clone(), "exists_untracked".into()));
        } else {
            std::fs::create_dir_all(&p).map_err(|e| format!("{}: {e}", d.rel))?;
        }
    }

    let mut wanted: BTreeSet<Rid> = BTreeSet::new();
    for f in &files {
        wanted.insert(f.item.id.clone());
        let target = abs(dir, &f.rel);
        if let Some(parent) = target.parent() {
            if parent.exists() && !parent.is_dir() {
                rep.blocked.push((f.rel.clone(), "exists_untracked".into()));
                continue;
            }
            std::fs::create_dir_all(parent).map_err(|e| format!("{}: {e}", f.rel))?;
        }
        let want = f.item.hash;
        let tracked = ix.local_get(&f.item.id);
        // 1. a rename or move on the server: follow it if the old file is still exactly what we wrote
        if let Some((old_rel, old_hash)) = &tracked
            && old_rel != &f.rel
        {
            {
                let old = abs(dir, old_rel);
                if old.is_file()
                    && !target.exists()
                    && hash_of(&old).map(|h| h.hex()).as_deref() == Some(old_hash.as_str())
                {
                    std::fs::rename(&old, &target).map_err(|e| format!("{}: {e}", f.rel))?;
                    ix.local_set(
                        &f.item.id,
                        &f.rel,
                        &Hash::from_hex(old_hash).unwrap_or(Hash([0; 32])),
                    )?;
                    rep.moved += 1;
                }
            }
        }
        let tracked = ix.local_get(&f.item.id);
        let here = hash_of(&target);
        match (&tracked, here) {
            (_, Some(h)) if Some(h) == want => {
                ix.local_set(&f.item.id, &f.rel, &h)?;
                rep.unchanged += 1;
                continue;
            }
            (Some((rel, recorded)), Some(h)) if rel == &f.rel && h.hex() != *recorded => {
                rep.blocked.push((f.rel.clone(), "locally_modified".into()));
                continue;
            }
            (None, Some(_)) => {
                rep.blocked.push((f.rel.clone(), "exists_untracked".into()));
                continue;
            }
            (_, None) if target.exists() => {
                rep.blocked.push((f.rel.clone(), "exists_untracked".into()));
                continue;
            }
            _ => {}
        }
        match fetch_to(t, &f.item, &target) {
            Ok(h) => {
                ix.local_set(&f.item.id, &f.rel, &h)?;
                rep.fetched += 1;
            }
            Err(FetchErr::Changed) => rep
                .blocked
                .push((f.rel.clone(), "fetch_failed: changed while fetching".into())),
            Err(e) => rep
                .blocked
                .push((f.rel.clone(), format!("fetch_failed: {e:?}"))),
        }
    }

    // What the server no longer has: remove only what we wrote and nobody touched.
    let gone: Vec<(Rid, String, String)> = ix
        .local_all()
        .into_iter()
        .filter(|(id, _, _)| !wanted.contains(id))
        .collect();
    let tracked_total = ix.local_all().len();
    // an empty list for a mirror that holds files is what an outage or a wrong scope looks like: it never wipes, however small
    let empty_list = wanted.is_empty() && tracked_total > 0;
    if ((gone.len() * 5 > tracked_total && gone.len() > 50) || empty_list) && !o.confirm_mass_delete
    {
        rep.guard = Some(format!(
            "{} of {tracked_total} mirrored files are gone on the server: nothing removed, run again with --confirm-mass-delete",
            gone.len()
        ));
        return Ok(rep);
    }
    for (id, rel, recorded) in gone {
        let p = abs(dir, &rel);
        if !p.exists() {
            ix.local_del(&id)?;
        } else if hash_of(&p).map(|h| h.hex()).as_deref() == Some(recorded.as_str()) {
            std::fs::remove_file(&p).map_err(|e| format!("{rel}: {e}"))?;
            ix.local_del(&id)?;
            rep.removed += 1;
            let mut q = p.parent().map(Path::to_path_buf);
            while let Some(d) = q {
                if d == dir || std::fs::remove_dir(&d).is_err() {
                    break; // not empty, or the root: stop
                }
                q = d.parent().map(Path::to_path_buf);
            }
        } else {
            rep.blocked.push((rel, "kept_modified".into()));
            ix.local_del(&id)?;
        }
    }
    Ok(rep)
}
