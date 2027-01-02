// SPDX-License-Identifier: MPL-2.0
//! Fault injection at EVERY boundary of the commit protocol (spec 0991).
//!
//! These tests model a PROCESS death (`kill -9`, an OOM kill): the injected crash returns at the
//! boundary and no cleanup code runs; the store is dropped and reopened and `recover` runs, like
//! at start-up. They do NOT model a power cut (unsynced data lost); that needs a block-level
//! fault injector, and the protocol covers it by ordering fsyncs and `synchronous=FULL`.
//!
//! For each boundary the outcome is asserted exactly (old or new) and then the invariants every
//! outcome must keep: the index agrees with the tree, nothing is half-installed, the old bytes are
//! still reachable (live, as a version or in the trash), no stray staging or version file.

use crate::commit::DirGuard;
use crate::commit::Put;
use crate::intent::{Fault, OpCtx, Point};
use crate::model::{Actor, Base, Error, Meta, SpaceInfo};
use crate::store::{Store, StoreConfig, hash_file};
use crate::testutil::tmpdir;
use std::path::{Path, PathBuf};

fn rel(p: &str) -> Vec<String> {
    p.split('/').map(str::to_owned).collect()
}

fn open(base: &Path) -> (Store, SpaceInfo) {
    let s = Store::open(
        vec![("main".into(), base.to_path_buf())],
        StoreConfig::default(),
    )
    .unwrap();
    let sp = s.space("personal-alice").unwrap_or_else(|| {
        s.add_space("personal-alice", "personal", "alice", "main", None)
            .unwrap()
    });
    (s, sp)
}

fn put(s: &Store, sp: &SpaceInfo, path: &str, data: &[u8]) -> Result<Meta, Error> {
    put_with(s, sp, path, data, None)
}

fn put_with(
    s: &Store,
    sp: &SpaceInfo,
    path: &str,
    data: &[u8],
    op: Option<&OpCtx>,
) -> Result<Meta, Error> {
    let st = s.stage_path(sp);
    std::fs::write(&st, data).unwrap();
    let a = Actor::new("test");
    let mut o = Put::new(&Base::Any, &a);
    o.op = op;
    s.commit_put(sp, &rel(path), &st, &o)
}

fn live(base: &Path, path: &str) -> Option<Vec<u8>> {
    std::fs::read(base.join("spaces/personal-alice").join(path)).ok()
}

fn files_under(dir: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    if let Ok(rd) = std::fs::read_dir(dir) {
        for e in rd.flatten() {
            let p = e.path();
            if p.is_dir() {
                out.extend(files_under(&p));
            } else {
                out.push(p);
            }
        }
    }
    out
}

fn count(s: &Store, sql: &str) -> i64 {
    s.read(|c| Ok(c.query_row(sql, [], |r| r.get(0))?)).unwrap()
}

/// The index and the tree agree, nothing is pending, nothing is stray.
fn assert_sound(base: &Path, s: &Store, sp: &SpaceInfo) {
    assert_eq!(
        count(s, "SELECT count(*) FROM pending"),
        0,
        "an intent is left"
    );
    fn walk(base: &Path, s: &Store, id: i64, rel: &mut Vec<String>) {
        for m in s.children(id).unwrap() {
            rel.push(m.name.clone());
            let p = base.join("spaces/personal-alice").join(rel.join("/"));
            if m.is_dir {
                assert!(p.is_dir(), "{rel:?}: indexed folder missing on disk");
                walk(base, s, m.id, rel);
            } else {
                let (h, n) = hash_file(&p)
                    .unwrap_or_else(|_| panic!("{rel:?}: indexed file missing on disk"));
                assert_eq!(Some(h), m.hash, "{rel:?}: index hash differs from the file");
                assert_eq!(n, m.size, "{rel:?}: index size differs");
            }
            rel.pop();
        }
    }
    walk(base, s, sp.root_item, &mut Vec::new());
    // every version row has its file and every version file has its row
    let vroot = base.join(".eri/versions");
    let rows: Vec<String> = s
        .read(|c| {
            let mut st = c.prepare("SELECT rel FROM version")?;
            Ok(st
                .query_map([], |r| r.get::<_, String>(0))?
                .map(Result::unwrap)
                .collect())
        })
        .unwrap();
    for r in &rows {
        assert!(vroot.join(r).exists(), "version row {r} without its file");
    }
    let on_disk = files_under(&vroot);
    assert_eq!(on_disk.len(), rows.len(), "stray version file: {on_disk:?}");
    // no staging file survives a recovery
    let tmp = files_under(&base.join(".eri/tmp"));
    assert!(
        tmp.iter()
            .all(|p| !p.file_name().unwrap().to_string_lossy().starts_with("up-")),
        "stray staging file {tmp:?}"
    );
}

const CRASH_POINTS_PUT: &[(Point, bool)] = &[
    // (where, the NEW content must be the outcome)
    (Point::StagedSync, false),
    (Point::Intent, false),
    (Point::VersionCopy, false),
    (Point::VersionDone, false),
    (Point::Rename, false),
    (Point::Renamed, true),
    (Point::DirSync, true),
    (Point::DirSynced, true),
    (Point::Finalize, true),
];

#[test]
fn replace_crash_at_every_boundary_gives_old_or_new_never_neither() {
    for &(pt, new) in CRASH_POINTS_PUT {
        let base = tmpdir("crash-put");
        let (s, sp) = open(&base);
        put(&s, &sp, "a.txt", b"old bytes").unwrap();
        s.arm(pt, Fault::Crash);
        let r = put(&s, &sp, "a.txt", b"new bytes!");
        assert!(
            matches!(&r, Err(Error::Other(m)) if m == crate::intent::CRASH),
            "{pt:?}: {r:?}"
        );
        drop(s);

        let (s, sp) = open(&base);
        let n = s.recover().unwrap();
        let want: &[u8] = if new { b"new bytes!" } else { b"old bytes" };
        assert_eq!(live(&base, "a.txt").as_deref(), Some(want), "{pt:?}");
        let m = s.lookup(sp.id, &rel("a.txt")).unwrap().unwrap();
        assert_eq!(m.content_rev, if new { 2 } else { 1 }, "{pt:?}");
        assert_sound(&base, &s, &sp);
        if new {
            // the old bytes are kept as a version
            let v = s.versions(m.id).unwrap();
            assert_eq!(v.len(), 1, "{pt:?}");
            let vp = s.version_path(&sp, v[0].0).unwrap();
            assert_eq!(std::fs::read(vp).unwrap(), b"old bytes", "{pt:?}");
        } else {
            assert!(s.versions(m.id).unwrap().is_empty(), "{pt:?}");
        }
        // before the intent there is nothing to recover
        let expect_n = usize::from(pt != Point::StagedSync);
        assert_eq!(n, expect_n, "{pt:?}");
        assert_eq!(count(&s, "SELECT count(*) FROM anomaly"), 0, "{pt:?}");
        // idempotent: a second recovery finds nothing and changes nothing
        assert_eq!(s.recover().unwrap(), 0);
        assert_eq!(live(&base, "a.txt").as_deref(), Some(want));
        // and the store keeps working
        put(&s, &sp, "a.txt", b"third").unwrap();
        assert_sound(&base, &s, &sp);
    }
}

#[test]
fn create_crash_at_every_boundary_gives_nothing_or_the_file() {
    for &(pt, new) in CRASH_POINTS_PUT {
        if matches!(pt, Point::VersionCopy | Point::VersionDone) {
            continue; // a create has no version
        }
        let base = tmpdir("crash-create");
        let (s, sp) = open(&base);
        s.arm(pt, Fault::Crash);
        assert!(put(&s, &sp, "n.txt", b"fresh").is_err());
        drop(s);
        let (s, sp) = open(&base);
        s.recover().unwrap();
        assert_eq!(live(&base, "n.txt").is_some(), new, "{pt:?}");
        assert_eq!(
            s.lookup(sp.id, &rel("n.txt")).unwrap().is_some(),
            new,
            "{pt:?}"
        );
        assert_sound(&base, &s, &sp);
        assert_eq!(s.recover().unwrap(), 0);
    }
}

#[test]
fn a_crash_inside_recovery_is_recovered_the_same_way() {
    let base = tmpdir("crash-recover");
    let (s, sp) = open(&base);
    put(&s, &sp, "a.txt", b"old bytes").unwrap();
    s.arm(Point::Renamed, Fault::Crash);
    assert!(put(&s, &sp, "a.txt", b"new bytes!").is_err());
    drop(s);
    // recovery dies in its own finalize transaction
    let (s, _) = open(&base);
    s.arm(Point::Finalize, Fault::Crash);
    assert!(s.recover().is_err());
    drop(s);
    let (s, sp) = open(&base);
    assert_eq!(s.recover().unwrap(), 1);
    assert_eq!(live(&base, "a.txt").as_deref(), Some(&b"new bytes!"[..]));
    assert_eq!(
        s.lookup(sp.id, &rel("a.txt")).unwrap().unwrap().content_rev,
        2
    );
    assert_sound(&base, &s, &sp);
}

#[test]
fn io_errors_at_every_boundary_leave_a_sound_store_without_a_restart() {
    // (point, errno, the call must fail with)
    let cases: &[(Point, i32)] = &[
        (Point::StagedSync, 5),   // EIO: a failed fsync of the staged bytes
        (Point::VersionCopy, 28), // ENOSPC while copying the version
        (Point::Rename, 28),
        (Point::DirSync, 5), // a failed fsync of the directory after the rename
    ];
    for &(pt, errno) in cases {
        let base = tmpdir("errno");
        let (s, sp) = open(&base);
        put(&s, &sp, "a.txt", b"old bytes").unwrap();
        s.arm(pt, Fault::Errno(errno));
        let r = put(&s, &sp, "a.txt", b"new bytes!");
        let e = r.expect_err("the injected error must surface");
        if errno == 28 {
            assert!(matches!(e, Error::NoSpace), "{pt:?}: {e:?}");
        } else {
            assert!(matches!(e, Error::Io(_)), "{pt:?}: {e:?}");
        }
        // whatever it decided, it decided it consistently: old or new, never a mix
        let l = live(&base, "a.txt").unwrap();
        assert!(l == b"old bytes" || l == b"new bytes!", "{pt:?}");
        assert_sound(&base, &s, &sp);
        // a retry succeeds
        put(&s, &sp, "a.txt", b"new bytes!").unwrap();
        assert_eq!(live(&base, "a.txt").as_deref(), Some(&b"new bytes!"[..]));
        assert_sound(&base, &s, &sp);
        drop(s);
        let (s, sp) = open(&base);
        assert_eq!(
            s.recover().unwrap(),
            0,
            "{pt:?}: nothing left for a restart"
        );
        assert_sound(&base, &s, &sp);
    }
}

#[test]
fn delete_crash_at_every_boundary_keeps_the_bytes_reachable() {
    let points: &[(Point, bool)] = &[
        (Point::Intent, false),
        (Point::Rename, false),
        (Point::Renamed, true),
        (Point::DirSync, true),
        (Point::DirSynced, true),
        (Point::Finalize, true),
    ];
    for &(pt, deleted) in points {
        let base = tmpdir("crash-delete");
        let (s, sp) = open(&base);
        put(&s, &sp, "a.txt", b"precious").unwrap();
        s.arm(pt, Fault::Crash);
        assert!(
            s.commit_delete(&sp, &rel("a.txt"), &Base::Any, &Actor::new("t"))
                .is_err()
        );
        drop(s);
        let (s, sp) = open(&base);
        assert_eq!(s.recover().unwrap(), 1, "{pt:?}");
        assert_eq!(live(&base, "a.txt").is_none(), deleted, "{pt:?}");
        assert_eq!(
            s.lookup(sp.id, &rel("a.txt")).unwrap().is_none(),
            deleted,
            "{pt:?}"
        );
        assert_sound(&base, &s, &sp);
        if deleted {
            // not lost: the trash row exists, restoring brings the same bytes back
            let t = s.trash_list(sp.id).unwrap();
            assert_eq!(t.len(), 1, "{pt:?}");
            s.restore_trash(&sp, t[0].0, &Actor::new("t")).unwrap();
            assert_eq!(live(&base, "a.txt").as_deref(), Some(&b"precious"[..]));
        }
        assert_sound(&base, &s, &sp);
    }
}

#[test]
fn moves_crash_at_every_boundary() {
    // plain move, replacing a file, replacing a folder
    for kind in ["plain", "replace_file", "replace_dir"] {
        let pts: Vec<(Point, bool)> = {
            let mut v = vec![
                (Point::Intent, false),
                (Point::Rename, false),
                (Point::Renamed, true),
                (Point::DirSync, true),
                (Point::DirSynced, true),
                (Point::Finalize, true),
            ];
            if kind == "replace_file" {
                v.push((Point::VersionCopy, false));
                v.push((Point::VersionDone, false));
            }
            if kind == "replace_dir" {
                v.push((Point::MidMove, false));
            }
            v
        };
        for (pt, moved) in pts {
            let base = tmpdir("crash-move");
            let (s, sp) = open(&base);
            let a = Actor::new("t");
            let (src, dst) = if kind == "replace_dir" {
                s.commit_mkdir(&sp, &rel("src"), &a).unwrap();
                put(&s, &sp, "src/x.txt", b"from src").unwrap();
                s.commit_mkdir(&sp, &rel("dst"), &a).unwrap();
                put(&s, &sp, "dst/y.txt", b"from dst").unwrap();
                ("src", "dst")
            } else {
                put(&s, &sp, "src.txt", b"from src").unwrap();
                if kind == "replace_file" {
                    put(&s, &sp, "dst.txt", b"from dst").unwrap();
                }
                ("src.txt", "dst.txt")
            };
            s.arm(pt, Fault::Crash);
            let r = s.commit_move(&sp, &rel(src), &rel(dst), kind != "plain", &Base::Any, &a);
            assert!(r.is_err(), "{kind} {pt:?}");
            drop(s);
            let (s, sp) = open(&base);
            assert_eq!(s.recover().unwrap(), 1, "{kind} {pt:?}");
            assert_sound(&base, &s, &sp);
            let at_src = s.lookup(sp.id, &rel(src)).unwrap().is_some();
            assert_eq!(at_src, !moved, "{kind} {pt:?}");
            if kind == "replace_dir" {
                // the target folder is either still in place or in the trash, never missing
                if moved {
                    assert_eq!(
                        live(&base, "dst/x.txt").as_deref(),
                        Some(&b"from src"[..]),
                        "{pt:?}"
                    );
                    assert_eq!(s.trash_list(sp.id).unwrap().len(), 1, "{pt:?}");
                } else {
                    assert_eq!(
                        live(&base, "dst/y.txt").as_deref(),
                        Some(&b"from dst"[..]),
                        "{pt:?}"
                    );
                    assert_eq!(
                        live(&base, "src/x.txt").as_deref(),
                        Some(&b"from src"[..]),
                        "{pt:?}"
                    );
                    assert!(s.trash_list(sp.id).unwrap().is_empty(), "{pt:?}");
                }
            }
            if kind == "replace_file" {
                let t = s.lookup(sp.id, &rel("dst.txt")).unwrap().unwrap();
                if moved {
                    assert_eq!(live(&base, "dst.txt").as_deref(), Some(&b"from src"[..]));
                    // the replaced target is a version of ITS item, with its real bytes
                    let old = count(&s, "SELECT count(*) FROM version WHERE size=8");
                    assert_eq!(old, 1);
                } else {
                    assert_eq!(live(&base, "dst.txt").as_deref(), Some(&b"from dst"[..]));
                    assert!(s.versions(t.id).unwrap().is_empty());
                }
            }
        }
    }
}

#[test]
fn mkdir_and_restore_crash_at_every_boundary() {
    for (pt, made) in [
        (Point::Intent, false),
        (Point::Rename, false),
        (Point::Renamed, true),
        (Point::DirSync, true),
        (Point::Finalize, true),
    ] {
        let base = tmpdir("crash-mkdir");
        let (s, sp) = open(&base);
        s.arm(pt, Fault::Crash);
        assert!(s.commit_mkdir(&sp, &rel("d"), &Actor::new("t")).is_err());
        drop(s);
        let (s, sp) = open(&base);
        assert_eq!(s.recover().unwrap(), 1);
        assert_eq!(
            base.join("spaces/personal-alice/d").is_dir(),
            made,
            "{pt:?}"
        );
        assert_eq!(
            s.lookup(sp.id, &rel("d")).unwrap().is_some(),
            made,
            "{pt:?}"
        );
        assert_sound(&base, &s, &sp);
    }
    for (pt, restored) in [
        (Point::Intent, false),
        (Point::Rename, false),
        (Point::Renamed, true),
        (Point::Finalize, true),
    ] {
        let base = tmpdir("crash-restore");
        let (s, sp) = open(&base);
        let a = Actor::new("t");
        put(&s, &sp, "a.txt", b"back").unwrap();
        s.commit_delete(&sp, &rel("a.txt"), &Base::Any, &a).unwrap();
        let tid = s.trash_list(sp.id).unwrap()[0].0;
        s.arm(pt, Fault::Crash);
        assert!(s.restore_trash(&sp, tid, &a).is_err());
        drop(s);
        let (s, sp) = open(&base);
        assert_eq!(s.recover().unwrap(), 1);
        assert_eq!(live(&base, "a.txt").is_some(), restored, "{pt:?}");
        assert_eq!(
            s.lookup(sp.id, &rel("a.txt")).unwrap().is_some(),
            restored,
            "{pt:?}"
        );
        assert_eq!(
            s.trash_list(sp.id).unwrap().len(),
            usize::from(!restored),
            "{pt:?}"
        );
        assert_sound(&base, &s, &sp);
    }
}

#[test]
fn an_out_of_band_write_during_a_crash_is_reported_never_accepted() {
    let base = tmpdir("crash-oob");
    let (s, sp) = open(&base);
    put(&s, &sp, "a.txt", b"old bytes").unwrap();
    s.arm(Point::Renamed, Fault::Crash);
    assert!(put(&s, &sp, "a.txt", b"new bytes!").is_err());
    drop(s);
    // somebody on SMB overwrites the file before the server comes back
    std::fs::write(base.join("spaces/personal-alice/a.txt"), b"third party").unwrap();
    let (s, sp) = open(&base);
    s.recover().unwrap();
    // the foreign bytes are untouched, the index did not adopt them, the report says so
    assert_eq!(live(&base, "a.txt").as_deref(), Some(&b"third party"[..]));
    let m = s.lookup(sp.id, &rel("a.txt")).unwrap().unwrap();
    assert_eq!(m.content_rev, 1);
    assert_eq!(
        count(
            &s,
            "SELECT count(*) FROM anomaly WHERE kind='intent_unresolved' AND resolved=0"
        ),
        1
    );
    assert_eq!(count(&s, "SELECT count(*) FROM pending"), 0);
    // the old bytes survive as the version copy the intent had written
    assert_eq!(files_under(&base.join(".eri/versions")).len(), 1);
}

#[test]
fn an_external_change_blocks_the_commit_and_leaves_the_bytes_alone() {
    let base = tmpdir("external");
    let (s, sp) = open(&base);
    put(&s, &sp, "a.txt", b"old bytes").unwrap();
    // an SMB writer truncates and rewrites: same size on purpose, different bytes
    std::fs::write(base.join("spaces/personal-alice/a.txt"), b"EVIL bytes").unwrap();
    let r = put(&s, &sp, "a.txt", b"new bytes!");
    assert!(
        matches!(r, Err(Error::ExternalChange(ref p)) if p == "a.txt"),
        "{r:?}"
    );
    assert_eq!(live(&base, "a.txt").as_deref(), Some(&b"EVIL bytes"[..]));
    assert_eq!(
        count(
            &s,
            "SELECT count(*) FROM anomaly WHERE kind='external_change' AND resolved=0"
        ),
        1
    );
    // reporting twice does not pile up rows
    let _ = put(&s, &sp, "a.txt", b"new bytes!");
    assert_eq!(
        count(
            &s,
            "SELECT count(*) FROM anomaly WHERE kind='external_change'"
        ),
        1
    );
    // a move that would replace such a file is refused too
    put(&s, &sp, "b.txt", b"b").unwrap();
    let r = s.commit_move(
        &sp,
        &rel("b.txt"),
        &rel("a.txt"),
        true,
        &Base::Any,
        &Actor::new("t"),
    );
    assert!(matches!(r, Err(Error::ExternalChange(_))));
    // a touch (mtime moves, bytes identical) is not an external change
    let base2 = tmpdir("external-touch");
    let (s2, sp2) = open(&base2);
    put(&s2, &sp2, "a.txt", b"old bytes").unwrap();
    std::fs::write(base2.join("spaces/personal-alice/a.txt"), b"old bytes").unwrap();
    put(&s2, &sp2, "a.txt", b"new bytes!").unwrap();
    assert_eq!(count(&s2, "SELECT count(*) FROM anomaly"), 0);
}

#[test]
fn an_operation_id_makes_a_retry_idempotent_even_across_a_crash() {
    let base = tmpdir("op");
    let (s, sp) = open(&base);
    let op = OpCtx {
        id: "11111111-1111-4111-8111-111111111111".into(),
        fingerprint: "put a.txt h1".into(),
    };
    let m1 = put_with(&s, &sp, "a.txt", b"v1", Some(&op)).unwrap();
    // the client lost the answer and retries with the same id: no second revision
    let m2 = put_with(&s, &sp, "a.txt", b"v1", Some(&op)).unwrap();
    assert_eq!((m1.id, m1.content_rev), (m2.id, m2.content_rev));
    // even if the content differs the stored result wins only for the SAME request; another request is refused
    let other = OpCtx {
        fingerprint: "put a.txt h2".into(),
        ..op.clone()
    };
    assert!(matches!(
        put_with(&s, &sp, "a.txt", b"v2", Some(&other)),
        Err(Error::OpIdReused)
    ));
    assert_eq!(
        s.lookup(sp.id, &rel("a.txt")).unwrap().unwrap().content_rev,
        1
    );

    // crash after the rename: the server comes back, recovery finalizes AND stores the op result,
    // the client's retry returns it instead of writing a second revision
    let op2 = OpCtx {
        id: "22222222-2222-4222-8222-222222222222".into(),
        fingerprint: "put a.txt h3".into(),
    };
    s.arm(Point::Renamed, Fault::Crash);
    assert!(put_with(&s, &sp, "a.txt", b"v3", Some(&op2)).is_err());
    drop(s);
    let (s, sp) = open(&base);
    s.recover().unwrap();
    let rev = s.lookup(sp.id, &rel("a.txt")).unwrap().unwrap().content_rev;
    assert_eq!(rev, 2);
    let again = put_with(&s, &sp, "a.txt", b"v3", Some(&op2)).unwrap();
    assert_eq!(again.content_rev, rev);
    assert_eq!(
        s.lookup(sp.id, &rel("a.txt")).unwrap().unwrap().content_rev,
        rev
    );

    // delete is idempotent by operation id too
    let d = OpCtx {
        id: "33333333-3333-4333-8333-333333333333".into(),
        fingerprint: "del a.txt".into(),
    };
    let a = Actor::new("t");
    s.commit_delete_op(&sp, &rel("a.txt"), &Base::Any, &a, Some(&d), DirGuard::None)
        .unwrap();
    s.commit_delete_op(&sp, &rel("a.txt"), &Base::Any, &a, Some(&d), DirGuard::None)
        .unwrap();
    assert_eq!(s.trash_list(sp.id).unwrap().len(), 1);
}

#[test]
fn a_recursive_delete_needs_the_folder_revision() {
    let base = tmpdir("dirguard");
    let (s, sp) = open(&base);
    let a = Actor::new("t");
    s.commit_mkdir(&sp, &rel("d"), &a).unwrap();
    put(&s, &sp, "d/x.txt", b"x").unwrap();
    // native API without a revision: refused while the folder is not empty
    let r = s.commit_delete_op(
        &sp,
        &rel("d"),
        &Base::Any,
        &a,
        None,
        DirGuard::Required(None),
    );
    assert!(matches!(r, Err(Error::DirRevRequired)), "{r:?}");
    // with the revision the caller saw: a file arrived since, so the revision is stale
    let seen = s.lookup(sp.id, &rel("d")).unwrap().unwrap().dir_rev;
    put(&s, &sp, "d/y.txt", b"y").unwrap();
    let r = s.commit_delete_op(
        &sp,
        &rel("d"),
        &Base::Any,
        &a,
        None,
        DirGuard::Required(Some(seen)),
    );
    assert!(matches!(r, Err(Error::Stale(_))), "{r:?}");
    assert!(live(&base, "d/y.txt").is_some());
    // the current revision deletes
    let now = s.lookup(sp.id, &rel("d")).unwrap().unwrap().dir_rev;
    s.commit_delete_op(
        &sp,
        &rel("d"),
        &Base::Any,
        &a,
        None,
        DirGuard::Required(Some(now)),
    )
    .unwrap();
    assert!(live(&base, "d/x.txt").is_none());
    // WebDAV DELETE (no guard) is unchanged
    s.commit_mkdir(&sp, &rel("e"), &a).unwrap();
    put(&s, &sp, "e/x.txt", b"x").unwrap();
    s.commit_delete(&sp, &rel("e"), &Base::Any, &a).unwrap();
}

#[test]
fn a_recursive_delete_as_of_refuses_what_changed_after_the_position_and_leaves_everything() {
    let base = tmpdir("dirguard-since");
    let (s, sp) = open(&base);
    let a = Actor::new("t");
    s.commit_mkdir(&sp, &rel("d"), &a).unwrap();
    put(&s, &sp, "d/x.txt", b"x").unwrap();
    let seq = s.journal_head(sp.id).unwrap();
    let since = DirGuard::Since {
        seen: None,
        epoch: sp.epoch,
        seq,
    };
    // a file added after the position: refused, and it is the only one named
    put(&s, &sp, "d/y.txt", b"y").unwrap();
    let r = s.commit_delete_op(&sp, &rel("d"), &Base::Any, &a, None, since);
    match r {
        Err(Error::ChangedSince { count, ids }) => assert_eq!((count, ids.len()), (1, 1)),
        other => panic!("{other:?}"),
    }
    assert!(live(&base, "d/x.txt").is_some() && live(&base, "d/y.txt").is_some());
    assert_eq!(count(&s, "SELECT count(*) FROM trash"), 0);
    // a position from another epoch cannot be judged
    let r = s.commit_delete_op(
        &sp,
        &rel("d"),
        &Base::Any,
        &a,
        None,
        DirGuard::Since {
            seen: None,
            epoch: sp.epoch + 1,
            seq,
        },
    );
    assert!(matches!(r, Err(Error::Resync)), "{r:?}");
    // the position now current: nothing changed since, so a non-empty folder goes
    let seq = s.journal_head(sp.id).unwrap();
    s.commit_delete_op(
        &sp,
        &rel("d"),
        &Base::Any,
        &a,
        None,
        DirGuard::Since {
            seen: None,
            epoch: sp.epoch,
            seq,
        },
    )
    .unwrap();
    assert!(live(&base, "d/x.txt").is_none());
}

#[test]
fn mkdir_over_an_untracked_folder_is_a_conflict_and_adopts_nothing() {
    let base = tmpdir("mkdir-untracked");
    let (s, sp) = open(&base);
    std::fs::create_dir(base.join("spaces/personal-alice/foreign")).unwrap();
    let before = count(&s, "SELECT count(*) FROM journal");
    let r = s.commit_mkdir(&sp, &rel("foreign"), &Actor::new("t"));
    assert!(matches!(r, Err(Error::NameExists)), "{r:?}");
    assert!(
        s.lookup(sp.id, &rel("foreign")).unwrap().is_none(),
        "not indexed"
    );
    assert_eq!(
        count(&s, "SELECT count(*) FROM journal"),
        before,
        "nothing journaled"
    );
    assert_eq!(count(&s, "SELECT count(*) FROM pending"), 0);
    assert_eq!(count(&s, "SELECT count(*) FROM op_result"), 0);
}
