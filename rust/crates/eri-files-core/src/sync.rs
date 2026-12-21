// SPDX-License-Identifier: MPL-2.0
//! What a client must do with the files it holds after it lost the thread of the journal.
//!
//! After a `410 resync` (the cursor is older than the journal horizon, or the index was rebuilt
//! and the epoch moved) or after the loss of the client's own database, the client lists its
//! folder and asks the server what each file means. The old rule "a local file the server does
//! not have is uploaded" resurrects a file somebody deleted on purpose: the tombstone that said
//! so is exactly what expired. This module is the other rule, and it is conservative:
//!
//! * the same path with the same bytes is in sync;
//! * the same path with other bytes is a conflict (the client keeps both, nobody decides here);
//! * a file the server does not have is uploaded ONLY with evidence that it is new: it was
//!   written after the last moment the client was known to be in sync. Anything else is
//!   QUARANTINED: reported, never auto-uploaded, never deleted. A file whose bytes the server
//!   deleted on purpose (trash, a replaced version) is quarantined as such.
//!
//! Hash equality never says "this is the same file": two identical copies are two files. A local
//! file whose bytes exist elsewhere on the server is reported with that path, not merged.

use crate::model::{Result, SpaceInfo};
use crate::store::Store;
use rusqlite::params;

/// A file in the client's folder.
#[derive(Clone, Debug)]
pub struct LocalFile {
    pub path: String,
    pub hash: Vec<u8>,
    pub mtime_ns: i64,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Verdict {
    /// Same path, same bytes.
    Same,
    /// Same path, other bytes: the client keeps both.
    Conflict,
    /// New since the last known sync: upload it.
    Upload,
    /// Do not upload, do not delete: report it. The string says why.
    Quarantine(&'static str),
}

pub const WHY_DELETED: &str = "deleted_on_server";
pub const WHY_AMBIGUOUS: &str = "ambiguous_after_resync";
pub const WHY_NO_HISTORY: &str = "no_sync_history";
pub const WHY_COPY_EXISTS: &str = "same_bytes_elsewhere";

/// The decision for a file that is NOT at its path on the server. Pure.
///
/// * `deleted_evidence`: the server holds these bytes as a trashed or replaced item;
/// * `elsewhere`: a live server file has these bytes at another path;
/// * `since_ns`: the last moment the client was in sync (`None`: it has no history, its database
///   was lost); a file written after it is new, one written before it is something the journal
///   would have told about, and the journal is exactly what is missing.
pub fn classify_missing(
    mtime_ns: i64,
    since_ns: Option<i64>,
    deleted_evidence: bool,
    elsewhere: bool,
) -> Verdict {
    if deleted_evidence {
        return Verdict::Quarantine(WHY_DELETED);
    }
    match since_ns {
        None => Verdict::Quarantine(WHY_NO_HISTORY),
        Some(s) if mtime_ns <= s => Verdict::Quarantine(WHY_AMBIGUOUS),
        Some(_) if elsewhere => Verdict::Quarantine(WHY_COPY_EXISTS),
        Some(_) => Verdict::Upload,
    }
}

impl Store {
    /// Classify the files of a client folder against the space (read only). One verdict per file,
    /// in the order given.
    pub fn reconcile(
        &self,
        space: &SpaceInfo,
        files: &[LocalFile],
        since_ns: Option<i64>,
    ) -> Result<Vec<Verdict>> {
        let mut out = Vec::with_capacity(files.len());
        for f in files {
            let rel: Vec<String> = f.path.split('/').map(str::to_owned).collect();
            if let Some(m) = self.lookup(space.id, &rel)?.filter(|m| !m.is_dir) {
                out.push(if m.hash.as_deref() == Some(f.hash.as_slice()) {
                    Verdict::Same
                } else {
                    Verdict::Conflict
                });
                continue;
            }
            let (deleted, elsewhere) = self.read(|c| {
                let d: bool = c.query_row(
                    "SELECT EXISTS(SELECT 1 FROM item WHERE space=?1 AND deleted<>0 AND hash=?2)
                         OR EXISTS(SELECT 1 FROM version WHERE space=?1 AND hash=?2)
                         OR EXISTS(SELECT 1 FROM deleted_evidence WHERE space=?1 AND hash=?2)",
                    params![space.id, f.hash],
                    |r| r.get(0),
                )?;
                let e: bool = c.query_row(
                    "SELECT EXISTS(SELECT 1 FROM item WHERE space=?1 AND deleted=0 AND hash=?2)",
                    params![space.id, f.hash],
                    |r| r.get(0),
                )?;
                Ok((d, e))
            })?;
            out.push(classify_missing(f.mtime_ns, since_ns, deleted, elsewhere));
        }
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commit::tests::{mk, put};
    use crate::model::{Actor, Base, Error};

    fn lf(path: &str, data: &[u8], mtime_ns: i64) -> LocalFile {
        LocalFile {
            path: path.into(),
            hash: blake3::hash(data).as_bytes().to_vec(),
            mtime_ns,
        }
    }

    #[test]
    fn classification_is_conservative() {
        // evidence of a deliberate delete beats everything
        assert_eq!(
            classify_missing(999, Some(1), true, false),
            Verdict::Quarantine(WHY_DELETED)
        );
        // no history (the client lost its database): nothing is "new"
        assert_eq!(
            classify_missing(999, None, false, false),
            Verdict::Quarantine(WHY_NO_HISTORY)
        );
        // older than the last known sync: the journal would have said, it is gone: ambiguous
        assert_eq!(
            classify_missing(5, Some(10), false, false),
            Verdict::Quarantine(WHY_AMBIGUOUS)
        );
        assert_eq!(
            classify_missing(10, Some(10), false, false),
            Verdict::Quarantine(WHY_AMBIGUOUS)
        );
        // new since the sync: upload, unless the bytes already exist somewhere (identical copies are two files)
        assert_eq!(
            classify_missing(11, Some(10), false, false),
            Verdict::Upload
        );
        assert_eq!(
            classify_missing(11, Some(10), false, true),
            Verdict::Quarantine(WHY_COPY_EXISTS)
        );
    }

    #[test]
    fn a_file_deleted_on_purpose_is_never_resurrected_even_after_its_tombstone_expired() {
        let (_b, s, sp) = mk();
        put(&s, &sp, "keep.txt", b"keep", &Base::Any).unwrap();
        put(&s, &sp, "gone.txt", b"gone", &Base::Any).unwrap();
        let cursor_epoch = sp.epoch;
        s.commit_delete(&sp, &["gone.txt".into()], &Base::Any, &Actor::new("t"))
            .unwrap();
        // the client was offline; everything it holds predates its last sync (10)
        let local = [
            lf("keep.txt", b"keep", 5),
            lf("gone.txt", b"gone", 5),
            lf("new.txt", b"fresh", 50),
        ];
        let v = s.reconcile(&sp, &local, Some(10)).unwrap();
        assert_eq!(
            v,
            vec![
                Verdict::Same,
                Verdict::Quarantine(WHY_DELETED),
                Verdict::Upload
            ]
        );

        // the tombstone expires: journal compacted, trash purged, versions gone
        s.purge_trash(&sp, 0).unwrap();
        s.compact_journal(&sp, 0).unwrap();
        assert!(matches!(
            s.changes(sp.id, cursor_epoch, 0, 10),
            Err(Error::Resync)
        ));
        // the evidence is gone, the file is still not uploaded: it predates the last sync
        let v = s.reconcile(&sp, &local, Some(10)).unwrap();
        assert_eq!(
            v,
            vec![
                Verdict::Same,
                Verdict::Quarantine(WHY_AMBIGUOUS),
                Verdict::Upload
            ]
        );
        // and a client that lost its whole database uploads nothing on its own
        let v = s.reconcile(&sp, &local, None).unwrap();
        assert_eq!(
            v[1..],
            [
                Verdict::Quarantine(WHY_NO_HISTORY),
                Verdict::Quarantine(WHY_NO_HISTORY)
            ]
        );
    }

    #[test]
    fn identical_bytes_elsewhere_and_changed_bytes_at_the_path_are_reported_not_merged() {
        let (_b, s, sp) = mk();
        put(&s, &sp, "a.txt", b"same", &Base::Any).unwrap();
        let local = [lf("a.txt", b"changed", 99), lf("copy.txt", b"same", 99)];
        let v = s.reconcile(&sp, &local, Some(10)).unwrap();
        assert_eq!(
            v,
            vec![Verdict::Conflict, Verdict::Quarantine(WHY_COPY_EXISTS)]
        );
    }
}
