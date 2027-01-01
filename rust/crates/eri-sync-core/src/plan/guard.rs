// SPDX-License-Identifier: MPL-2.0
//! The mass-delete guard: a large set of deletions is held as ONE set, described (count, share, names, digest) and applied
//! or undone only when a person answers for exactly that set.
//!
//! When it trips (deletions on the server and here are counted together, and reported separately):
//!
//! * more than `mass_min` files (10) in the round AND more than `mass_pct`% (20) of the files the folder knows, or more than
//!   `mass_cap` files (200) whatever the share: a big folder does not lose 19% in one go. This holds on the very first round
//!   as much as on any other, because it does not depend on the 24-hour log;
//! * the 24-hour window: what this client already deleted without a confirmation in the last day plus this round's, against
//!   `window_min` (10) and the same share and cap (a slow trickle, or a small folder, is not waved through round by round);
//! * a resync (the database was lost or the server's history was reset): every deletion it would make from absence is held,
//!   whatever its size, since absence after a lost database is weak evidence.
//!
//! When it trips nothing of the set is applied (not a part of it): every deletion of the round waits, the rest of the plan
//! goes on. `Plan::mass` describes the set; its `digest` is a BLAKE3 of a canonical text of the set (one line per deletion:
//! side, item, path, revisions, kind, files), so it is the same across processes and builds and changes when the set does.
//!
//! The answer (`PlanCfg::mass_decision`) names a digest. It applies only when the set planned now is exactly that set (or,
//! later in the same pass, a part of the set already approved: what the first round could not finish). `Confirm` lets the
//! deletions through; `Restore` undoes them instead: a file deleted here comes back from the server (downloaded), a file
//! the server deleted goes back to it (uploaded as a new file). A restore is a person's explicit undo, so it runs whatever
//! the folder's direction would do on its own (an upload-only mirror gets its files back, a download-only copy sends its
//! files back), and it never overwrites: a download lands only on a free name.

use super::{Item, Kind, Op, P, UpBase};
use crate::names::{is_under, join};
use crate::types::{Hash, Rid};
use std::collections::BTreeSet;

/// How many names `MassHeld::paths` carries at most (the count says how many there are).
pub const MASS_LIST_MAX: usize = 50;

/// Why the guard held the set.
pub const MASS_WHY_SHARE: &str = "share";
pub const MASS_WHY_CAP: &str = "cap";
pub const MASS_WHY_WINDOW: &str = "window";
pub const MASS_WHY_RESYNC: &str = "resync";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MassAction {
    /// Apply the held deletions.
    Confirm,
    /// Undo them: bring the files back where they were deleted.
    Restore,
}

/// A person's answer for one held set.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct MassDecision {
    pub digest: String,
    pub action: MassAction,
    /// The keys of the set once it matched, without revisions (`loose_key`; filled by the engine for the rest of the pass,
    /// so what the first round could not finish still counts as answered). Empty until then.
    pub approved: BTreeSet<String>,
}

impl MassDecision {
    pub fn new(digest: &str, action: MassAction) -> MassDecision {
        MassDecision {
            digest: digest.trim().to_owned(),
            action,
            approved: BTreeSet::new(),
        }
    }
}

/// One deletion of a held set, as a person reads it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct MassPath {
    pub path: String,
    /// `server`: the file is gone here and would be deleted on the server; `here`: the server deleted it and the copy here
    /// would go to the sync trash.
    pub side: &'static str,
    pub is_dir: bool,
    /// Files this deletion carries (a folder: every file below it).
    pub files: usize,
}

/// The set the guard holds (or, with `Plan::mass_applied`, the set a person's answer was applied to).
#[derive(Clone, Debug, PartialEq, Eq, Default)]
pub struct MassHeld {
    pub digest: String,
    /// Files in the set (both sides).
    pub count: usize,
    /// Files that would be deleted on the server.
    pub on_server: usize,
    /// Files that would be deleted here (to the sync trash).
    pub here: usize,
    /// Files the folder knows (the share is counted against this).
    pub known: usize,
    /// `count` as a share of `known`, in whole percent (at most 100).
    pub percent: u32,
    /// What the 24-hour window held before this round (0 when the round alone trips).
    pub recent: usize,
    /// `share`, `cap`, `window` or `resync`.
    pub why: &'static str,
    /// The first `MASS_LIST_MAX` deletions, sorted by path (a folder inside another deleted folder is not listed apart).
    pub paths: Vec<MassPath>,
    /// How many deletions a full list would have (`paths` holds the first of them).
    pub entries: usize,
    /// Every key of the set (what the digest is made of).
    pub keys: BTreeSet<String>,
}

impl MassHeld {
    pub fn sentence(&self) -> String {
        match self.why {
            MASS_WHY_WINDOW => format!(
                "{} deletions of {} files in the last 24 hours ({} on the server, {} here): confirm before more are applied (set {})",
                self.recent + self.count,
                self.known,
                self.on_server,
                self.here,
                self.digest
            ),
            MASS_WHY_RESYNC => format!(
                "{} deletions after a resync ({} on the server, {} here): confirm before they are applied (set {})",
                self.count, self.on_server, self.here, self.digest
            ),
            _ => format!(
                "{} deletions of {} files ({}%: {} on the server, {} here): confirm before they are applied (set {})",
                self.count, self.known, self.percent, self.on_server, self.here, self.digest
            ),
        }
    }
}

/// The digest of a set of keys: BLAKE3 of the sorted keys, one per line, first 16 hex digits.
pub fn digest_of(keys: &BTreeSet<String>) -> String {
    let mut text = String::new();
    for k in keys {
        text.push_str(k);
        text.push('\n');
    }
    Hash::of(text.as_bytes()).hex()[..16].to_owned()
}

/// A key without the server revisions it was planned against: what "the same deletion" means for the rest of a pass once a
/// person answered (a folder delete refused because its revision moved, and planned again with the new one, is still the
/// deletion they confirmed: the same item, path, kind and files). The digest itself always uses the full key.
pub fn loose_key(k: &str) -> String {
    let f: Vec<&str> = k.split('|').collect();
    if f.first() == Some(&"server") && f.len() >= 7 {
        let n = f.len();
        // server|rid|path...|content_rev|dir_rev|kind|files (a path may hold '|')
        let mut out: Vec<&str> = f[..n - 4].to_vec();
        out.extend_from_slice(&f[n - 2..]);
        out.join("|")
    } else {
        k.to_owned()
    }
}

/// Remove the items at these (ascending) indices.
fn drop_at(items: &mut Vec<Item>, idx: &[usize]) {
    let drop: BTreeSet<usize> = idx.iter().copied().collect();
    let mut i = 0;
    items.retain(|_| {
        i += 1;
        !drop.contains(&(i - 1))
    });
}

fn opt(v: Option<i64>) -> String {
    v.map_or_else(|| "-".into(), |v| v.to_string())
}

impl<'a> P<'a> {
    /// The deletion the item stands for, if it counts: (its key in the digest, what a person reads).
    fn mass_entry(&self, it: &Item) -> Option<(String, MassPath)> {
        match &it.op {
            // an item that LEFT the folder (moved out, still alive elsewhere) is not a deletion: its local copy goes to the
            // sync trash all the same, but it never trips the guard
            Op::DeleteLocal { rid: Some(r), .. } if self.st.left.contains(r) => None,
            Op::DeleteRemote {
                rid,
                rpath,
                base_content_rev,
                base_dir_rev,
                is_dir,
            } => {
                let files = if *is_dir { self.files_below(rid) } else { 1 };
                Some((
                    format!(
                        "server|{}|{rpath}|{}|{}|{}|{files}",
                        rid.0,
                        opt(*base_content_rev),
                        opt(*base_dir_rev),
                        if *is_dir { "dir" } else { "file" },
                    ),
                    MassPath {
                        path: rpath.clone(),
                        side: "server",
                        is_dir: *is_dir,
                        files,
                    },
                ))
            }
            Op::DeleteLocal {
                rid,
                lpath,
                expect,
                is_dir,
            } => {
                let files = usize::from(!*is_dir);
                Some((
                    format!(
                        "here|{}|{lpath}|{}|{}|{files}",
                        rid.as_ref().map_or("-", |r| r.0.as_str()),
                        expect.map_or_else(|| "-".into(), |h| h.hex()),
                        if *is_dir { "dir" } else { "file" },
                    ),
                    MassPath {
                        path: lpath.clone(),
                        side: "here",
                        is_dir: *is_dir,
                        files,
                    },
                ))
            }
            _ => None,
        }
    }

    /// Hold, apply or undo the round's deletions (called by `finish`, after the direction filter).
    pub(super) fn mass_guard(&mut self, items: &mut Vec<Item>) {
        let known = self.st.base.values().filter(|b| !b.is_dir).count();
        let total = known.max(1);
        let mut keys = BTreeSet::new();
        let mut list: Vec<MassPath> = Vec::new();
        let (mut on_server, mut here) = (0usize, 0usize);
        let mut idx: Vec<usize> = Vec::new();
        // a folder deleted on the server inside another one deleted with it: its files are the outer folder's already
        let server_dirs: Vec<String> = items
            .iter()
            .filter_map(|it| match &it.op {
                Op::DeleteRemote {
                    rpath,
                    is_dir: true,
                    ..
                } => Some(rpath.clone()),
                _ => None,
            })
            .collect();
        let nested = |p: &str| server_dirs.iter().any(|d| d != p && is_under(p, d));
        for (i, it) in items.iter().enumerate() {
            if let Some((k, m)) = self.mass_entry(it) {
                keys.insert(k);
                idx.push(i);
                if m.side == "server" && nested(&m.path) {
                    continue; // in the set (and its digest), not counted nor listed twice
                }
                if m.side == "server" {
                    on_server += m.files;
                } else {
                    here += m.files;
                }
                list.push(m);
            }
        }
        if keys.is_empty() {
            return;
        }
        let cfg = self.cfg;
        let dels = on_server + here;
        let recent = cfg.recent_deletes;
        let window = recent + dels;
        let over = |n: usize, floor: usize| {
            n > floor && (n * 100 > total * cfg.mass_pct || n > cfg.mass_cap)
        };
        let why = if self.st.resync.is_some() && cfg.hold_resync_deletes {
            Some(MASS_WHY_RESYNC)
        } else if over(dels, cfg.mass_min) {
            Some(if dels * 100 > total * cfg.mass_pct {
                MASS_WHY_SHARE
            } else {
                MASS_WHY_CAP
            })
        } else if dels > 0 && recent > 0 && over(window, cfg.window_min) {
            Some(MASS_WHY_WINDOW)
        } else {
            None
        };
        let Some(why) = why else {
            return;
        };
        if cfg.confirm_mass {
            return; // the core's blind yes (tests and the simulation); never reachable from the command line
        }
        list.sort_by(|a, b| a.path.cmp(&b.path));
        let entries = list.len();
        list.truncate(MASS_LIST_MAX);
        let digest = digest_of(&keys);
        let held = MassHeld {
            digest: digest.clone(),
            count: dels,
            on_server,
            here,
            known,
            percent: u32::try_from((dels * 100 / total).min(100)).unwrap_or(100),
            recent: if why == MASS_WHY_WINDOW { recent } else { 0 },
            why,
            paths: list,
            entries,
            keys: keys.clone(),
        };
        let answered = cfg.mass_decision.as_ref().filter(|d| {
            d.digest == digest
                || (!d.approved.is_empty()
                    && keys.iter().all(|k| d.approved.contains(&loose_key(k))))
        });
        match answered.map(|d| d.action) {
            Some(MassAction::Confirm) => {
                self.out.mass_applied = Some(MassAction::Confirm);
                self.out.mass = Some(held);
            }
            Some(MassAction::Restore) => {
                // (a folder inside another restored folder comes back with it)
                let held_ops: Vec<Op> = idx
                    .iter()
                    .map(|i| items[*i].op.clone())
                    .filter(|op| !matches!(op, Op::DeleteRemote { rpath, .. } if nested(rpath)))
                    .collect();
                drop_at(items, &idx);
                let base = self.items.len();
                for op in &held_ops {
                    self.restore(op);
                }
                for mut it in self.items.drain(base..) {
                    it.order += 1_000_000; // after everything planned before the guard
                    items.push(it);
                }
                self.out.mass_applied = Some(MassAction::Restore);
                self.out.mass = Some(held);
            }
            None => {
                self.out.guard = Some(held.sentence());
                self.out.mass = Some(held);
                drop_at(items, &idx);
            }
        }
    }

    /// The operations that undo one held deletion.
    fn restore(&mut self, op: &Op) {
        match op {
            Op::DeleteRemote {
                rid, rpath, is_dir, ..
            } => {
                let Some(r) = self.remote_item(rid) else {
                    return;
                };
                let lpath = self.target_lpath(r).unwrap_or_else(|| rpath.clone());
                if self.local_by_key(&lpath).is_some() {
                    return; // something stands there now: nothing is overwritten, the next round decides
                }
                // the base forgets what it knew first, in one commit before any operation (`Plan::forget`): if the pass is cut before every file is back, the next one sees items
                // it never had here (brought down again, or left on the server by a mirror), never known files to delete
                let mut forget = vec![rid.clone()];
                if *is_dir {
                    let mut st = vec![rid.clone()];
                    while let Some(d) = st.pop() {
                        for c in self.rkids.get(&d).into_iter().flatten() {
                            forget.push(c.id.clone());
                            if c.is_dir {
                                st.push(c.id.clone());
                            }
                        }
                    }
                }
                for f in forget {
                    if self.st.base.contains_key(&f) {
                        self.out.forget.push(f);
                    }
                }
                if !*is_dir {
                    self.push(
                        Op::Download {
                            rid: rid.clone(),
                            lpath: lpath.clone(),
                            replace: None,
                        },
                        Kind::Create,
                        4,
                        vec![lpath, rpath.clone()],
                    );
                    return;
                }
                // the folder and everything below it, parents first
                let mut stack: Vec<(Rid, String)> = vec![(rid.clone(), lpath)];
                while let Some((d, dl)) = stack.pop() {
                    self.push(
                        Op::MkdirLocal {
                            rid: d.clone(),
                            lpath: dl.clone(),
                        },
                        Kind::Create,
                        1,
                        vec![dl.clone()],
                    );
                    let kids: Vec<(Rid, String, bool)> = self
                        .rkids
                        .get(&d)
                        .into_iter()
                        .flatten()
                        .map(|c| (c.id.clone(), c.name.clone(), c.is_dir))
                        .collect();
                    for (cid, name, cdir) in kids.into_iter().rev() {
                        let cl = join(&dl, &name);
                        if cdir {
                            stack.push((cid, cl));
                        } else {
                            self.push(
                                Op::Download {
                                    rid: cid,
                                    lpath: cl.clone(),
                                    replace: None,
                                },
                                Kind::Create,
                                4,
                                vec![cl],
                            );
                        }
                    }
                }
            }
            Op::DeleteLocal {
                rid,
                lpath,
                expect,
                is_dir,
            } => {
                let Some(l) = self.local.get(lpath.as_str()).copied() else {
                    return;
                };
                let Some(rpath) = self.target_rpath(lpath) else {
                    return;
                };
                if let Some(rid) = rid {
                    self.out.forget.push(rid.clone());
                }
                if *is_dir {
                    self.push(
                        Op::Mkdir {
                            lpath: lpath.clone(),
                            rpath: rpath.clone(),
                        },
                        Kind::Create,
                        1,
                        vec![rpath],
                    );
                } else if let Some(h) = expect.or(l.hash) {
                    // released first: if the pass is cut before the upload, the next one uploads it as the person decided
                    // instead of quarantining bytes the server has in its trash
                    self.out.quarantine.push((
                        lpath.clone(),
                        crate::state::Quarantined {
                            hash: Some(h),
                            why: super::WHY_RELEASED.to_owned(),
                        },
                    ));
                    self.push(
                        Op::Upload {
                            lpath: lpath.clone(),
                            rpath: rpath.clone(),
                            hash: h,
                            size: l.size,
                            base: UpBase::Create,
                        },
                        Kind::Create,
                        4,
                        vec![rpath],
                    );
                }
            }
            _ => {}
        }
    }
}
