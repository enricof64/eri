// SPDX-License-Identifier: MPL-2.0
//! The per-mailbox schema migrations (the DDL exception): v1 -> v2, one transaction, backup first, invented copies only.
mod common;
use common::tmp;
use eri_mail_core::schema::{self, INVENTED_MARKER, MigrateError};
use rusqlite::Connection;
use std::path::PathBuf;

/// A store at schema v1 (what the Python store wrote before M2a), next to its `keys.json`, marked as an invented copy.
fn v1_store(marker: bool) -> PathBuf {
    let dir = tmp().join("person").join("mailbox");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(
        dir.parent().unwrap().join("keys.json"),
        b"{\"key_id\":\"x\",\"mailboxes\":{}}",
    )
    .unwrap();
    if marker {
        std::fs::write(dir.join(INVENTED_MARKER), b"test").unwrap();
    }
    let c = Connection::open(dir.join("meta.db")).unwrap();
    let _: String = c
        .query_row("PRAGMA journal_mode=WAL", [], |r| r.get(0))
        .unwrap();
    assert_eq!(schema::migrate_to(&c, 1).unwrap(), vec![1]);
    for (mid, thread, date) in [("g:1", "T1", 100), ("i:2", "", 200), ("i:3", "", 300)] {
        c.execute("INSERT INTO message(mid, thread, date, seen, flagged, has_att, own, label, sender_hash, enc) VALUES (?,?,?,0,0,0,0,'unknown','',x'00')", rusqlite::params![mid, thread, date]).unwrap();
    }
    c.execute(
        "INSERT INTO membership(row, container) VALUES (1,'INBOX'),(2,'INBOX'),(3,'SENT')",
        [],
    )
    .unwrap();
    dir
}

#[test]
fn v1_becomes_v2_with_a_backup_made_first() {
    let dir = v1_store(true);
    let bak = schema::migrate_store(&dir, 1_796_169_600)
        .unwrap()
        .expect("a migration was needed");
    // the backup is a consistent v1 copy, with the key table next to it
    let b = Connection::open(bak.join("meta.db")).unwrap();
    assert_eq!(schema::version(&b).unwrap(), 1);
    assert_eq!(
        b.query_row("SELECT COUNT(*) FROM message", [], |r| r.get::<_, i64>(0))
            .unwrap(),
        3
    );
    assert!(bak.join("keys.json").is_file());
    // the store is v2: keys derived as the oracle does, conversations rebuilt
    let c = Connection::open(dir.join("meta.db")).unwrap();
    assert_eq!(schema::version(&c).unwrap(), 2);
    let keys: Vec<String> = c
        .prepare("SELECT ckey FROM message ORDER BY row")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .map(Result::unwrap)
        .collect();
    assert_eq!(keys, ["p:T1", "i:i:2", "i:i:3"]);
    assert_eq!(
        c.query_row("SELECT COUNT(*) FROM conv", [], |r| r.get::<_, i64>(0))
            .unwrap(),
        3
    );
    let ctr: i64 = c
        .query_row("SELECT COUNT(*) FROM conv_ctr", [], |r| r.get(0))
        .unwrap();
    assert_eq!(ctr, 3);
    // idempotent: a second run does nothing and takes no second backup
    assert!(
        schema::migrate_store(&dir, 1_796_169_700)
            .unwrap()
            .is_none()
    );
}

#[test]
fn a_store_without_the_invented_marker_is_refused_and_untouched() {
    let dir = v1_store(false);
    assert!(matches!(
        schema::migrate_store(&dir, 1),
        Err(MigrateError::NotInvented)
    ));
    let c = Connection::open(dir.join("meta.db")).unwrap();
    assert_eq!(schema::version(&c).unwrap(), 1);
    assert!(!dir.join("backup-1").exists());
}

#[test]
fn a_failing_migration_rolls_back_the_columns_and_the_version() {
    let dir = v1_store(true);
    let c = Connection::open(dir.join("meta.db")).unwrap();
    // a foreign `conv` table that the rebuild cannot fill
    c.execute_batch("CREATE TABLE conv (crow INTEGER PRIMARY KEY, x TEXT)")
        .unwrap();
    assert!(schema::migrate(&c).is_err());
    assert_eq!(schema::version(&c).unwrap(), 1);
    let cols: Vec<String> = c
        .prepare("PRAGMA table_info(message)")
        .unwrap()
        .query_map([], |r| r.get(1))
        .unwrap()
        .map(Result::unwrap)
        .collect();
    assert!(
        !cols.iter().any(|c| c == "ckey"),
        "ALTER TABLE was rolled back with the rest"
    );
}

#[test]
fn a_v0_store_that_already_has_tables_is_adopted() {
    let c = Connection::open_in_memory().unwrap();
    c.execute_batch("CREATE TABLE state (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        .unwrap();
    assert_eq!(schema::migrate(&c).unwrap(), vec![1, 2]);
    assert_eq!(schema::version(&c).unwrap(), 2);
}

/// Local cross-check against the Python oracle, run by hand on COPIES of an invented v1 store (docs/dev/eri-mail.md); you place the marker file on the copy:
/// `ERI_MAIL_V1_COPY=<mailbox dir of the copy> cargo test -p eri-mail-core --test migrate -- --ignored`.
#[test]
#[ignore = "manual: needs a copy of an invented v1 store"]
fn migrates_a_copy_of_a_python_v1_store() {
    let dir = PathBuf::from(std::env::var("ERI_MAIL_V1_COPY").expect("ERI_MAIL_V1_COPY"));
    assert!(
        dir.join(INVENTED_MARKER).is_file(),
        "place the INVENTED-COPY marker on the copy yourself"
    );
    let bak = schema::migrate_store(&dir, 1_796_169_600)
        .unwrap()
        .expect("a v1 store");
    assert!(bak.join("meta.db").is_file() && bak.join("keys.json").is_file());
}

#[test]
fn the_writer_does_not_create_or_migrate_an_existing_old_store() {
    use eri_mail_core::writer::Writer;
    // a v1 store laid out exactly where the writer would look for it
    let base = tmp();
    let m = common::master();
    let w = Writer::create(&base, &m, "erin", "box", &[]).unwrap();
    let dir = w.dir.clone();
    drop(w);
    let c = Connection::open(dir.join("meta.db")).unwrap();
    c.execute_batch("PRAGMA user_version = 1").unwrap(); // pretend it is old
    drop(c);
    let before = std::fs::read_dir(&dir).unwrap().count();
    assert!(Writer::create(&base, &m, "erin", "box", &[]).is_err());
    assert_eq!(
        schema::version(&Connection::open(dir.join("meta.db")).unwrap()).unwrap(),
        1
    );
    assert_eq!(
        std::fs::read_dir(&dir).unwrap().count(),
        before,
        "no backup, no new file"
    );
}

#[test]
fn the_writer_rebuilds_visibly_a_search_index_from_before_the_recipients_column() {
    use eri_mail_core::writer::Writer;
    let base = tmp();
    let m = common::master();
    let w = Writer::create(&base, &m, "erin", "box", &[]).unwrap();
    let dir = w.dir.clone();
    drop(w);
    let f = Connection::open(dir.join("fts.db")).unwrap();
    f.execute_batch("DROP TABLE fts; CREATE VIRTUAL TABLE fts USING fts5(subject, sender, snippet, atts, content='', contentless_delete=1)").unwrap();
    drop(f);
    // derived data: dropped and recreated with the column, and the state says the index is not rebuilt yet (`to:` falls back)
    let w = Writer::create(&base, &m, "erin", "box", &[]).unwrap();
    assert_eq!(w.state("fts_rcpt"), "0");
    let f = Connection::open(dir.join("fts.db")).unwrap();
    let cols: Vec<String> = f
        .prepare("PRAGMA table_info(fts)")
        .unwrap()
        .query_map([], |r| r.get::<_, String>(1))
        .unwrap()
        .map(|r| r.unwrap())
        .collect();
    assert!(cols.iter().any(|c| c == "rcpt"));
}
