// SPDX-License-Identifier: MPL-2.0
//! `auto_vacuum=INCREMENTAL` at creation, and the opt-in conversion of an older store (invented copies only).
mod common;
use common::{env, master, tmp};
use eri_mail_core::schema::{self, INVENTED_MARKER, MigrateError};
use eri_mail_core::writer::Writer;
use rusqlite::Connection;
use std::path::PathBuf;

fn mode(p: PathBuf) -> i64 {
    Connection::open(p)
        .unwrap()
        .query_row("PRAGMA auto_vacuum", [], |r| r.get(0))
        .unwrap()
}

fn store_dir(root: &std::path::Path) -> PathBuf {
    std::fs::read_dir(root)
        .unwrap()
        .flat_map(|e| std::fs::read_dir(e.unwrap().path()).into_iter().flatten())
        .map(|e| e.unwrap().path())
        .find(|p| p.join("meta.db").is_file())
        .expect("a store directory")
}

#[test]
fn a_new_store_is_incremental_in_both_databases() {
    let root = tmp();
    let w = Writer::create(
        &root,
        &master(),
        "erin",
        "box",
        &["owner@example.test".to_string()],
    )
    .unwrap();
    w.upsert(&env("i:1", 0).0, None).unwrap();
    drop(w);
    let d = store_dir(&root);
    assert_eq!(mode(d.join("meta.db")), 2);
    assert_eq!(mode(d.join("fts.db")), 2);
}

#[test]
fn an_older_store_is_converted_only_on_request_and_keeps_its_data() {
    let root = tmp();
    let w = Writer::create(
        &root,
        &master(),
        "erin",
        "box",
        &["owner@example.test".to_string()],
    )
    .unwrap();
    w.upsert(&env("i:1", 0).0, None).unwrap();
    drop(w);
    let d = store_dir(&root);
    // make it look like a store from before the change: auto_vacuum off, rebuilt by a VACUUM
    for n in ["meta.db", "fts.db"] {
        Connection::open(d.join(n))
            .unwrap()
            .execute_batch("PRAGMA auto_vacuum=NONE; VACUUM;")
            .unwrap();
        assert_eq!(mode(d.join(n)), 0);
    }
    // reopening it by the writer does NOT convert it
    drop(
        Writer::create(
            &root,
            &master(),
            "erin",
            "box",
            &["owner@example.test".to_string()],
        )
        .unwrap(),
    );
    assert_eq!(mode(d.join("meta.db")), 0);
    // without the invented-copy marker the library refuses
    assert!(matches!(
        schema::enable_incremental_vacuum(&d),
        Err(MigrateError::NotInvented)
    ));
    std::fs::write(d.join(INVENTED_MARKER), b"test").unwrap();
    assert_eq!(
        schema::enable_incremental_vacuum(&d).unwrap(),
        vec!["meta.db", "fts.db"]
    );
    assert_eq!(mode(d.join("meta.db")), 2);
    assert_eq!(mode(d.join("fts.db")), 2);
    let n: i64 = Connection::open(d.join("meta.db"))
        .unwrap()
        .query_row("SELECT COUNT(*) FROM message", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, 1);
    assert!(schema::enable_incremental_vacuum(&d).unwrap().is_empty());
}
