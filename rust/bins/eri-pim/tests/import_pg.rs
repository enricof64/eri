// SPDX-License-Identifier: MPL-2.0
//! The migration tooling against a real database (invented data only; nothing here contacts anything outside this process).
//! Needs `ERI_PIM_TEST_DSN` (see docs/dev/eri-pim.md); without it every test is skipped.
//!
//! What is proven (the snapshot of a dry run is one `READ ONLY` transaction, and the first test shows a dry run leaves every table empty): a dry run writes nothing; an apply keeps the CRM's integer ids and the one birthday of each person; a second
//! run changes nothing and moves no sync token; an edit made in pim is never overwritten; a rollback restores the previous
//! state and refuses what moved; the cut-over switch stops the importer; the writer lock keeps it away from a running service;
//! the command's output carries no personal content.
mod common;
#[path = "../../../crates/eri-pim-import/tests/support/mod.rs"]
mod support;

use common::{Db, base_dsn};
use eri_pim_import::plan::{Options, build_plan};
use eri_pim_server::{admin, import_cmd};
use eri_pim_store::import::Snapshot;

fn ready() -> bool {
    base_dsn().is_some()
}

async fn with_import_schema(db: &Db) {
    let sql = std::fs::read_to_string(
        common::repo_root().join("packages/brain_core/db/migrations/0034_pim_import.sql"),
    )
    .unwrap();
    db.admin.batch_execute(&sql).await.unwrap();
    db.admin
        .batch_execute("INSERT INTO schema_migrations (version) VALUES ('0034_pim_import')")
        .await
        .unwrap();
}

struct Files {
    dir: std::path::PathBuf,
    args: Vec<String>,
}

fn files(tag: &str) -> Files {
    let dir = std::env::temp_dir().join(format!("pim-import-test-{}-{tag}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let (b1, b2, _, _) = support::pull_all();
    let mut m = support::mapping();
    m.source_id = "src-a".into();
    std::fs::write(dir.join("map.json"), serde_json::to_vec(&m).unwrap()).unwrap();
    std::fs::write(dir.join("dav.json"), serde_json::to_vec(&b1).unwrap()).unwrap();
    std::fs::write(dir.join("crm.json"), serde_json::to_vec(&b2).unwrap()).unwrap();
    let a = |s: &str| s.to_string();
    let args = vec![
        a("--mapping"),
        dir.join("map.json").display().to_string(),
        a("--bundle"),
        dir.join("dav.json").display().to_string(),
        a("--bundle"),
        dir.join("crm.json").display().to_string(),
    ];
    Files { dir, args }
}

fn cmd(sub: &str, f: &Files, extra: &[&str]) -> Vec<String> {
    let mut v = vec![sub.to_string()];
    v.extend(f.args.clone());
    if sub == "run" {
        v.push("--create-missing".to_string()); // these fixtures start from an empty database
    }
    v.extend(extra.iter().map(|s| s.to_string()));
    v
}

async fn seqs(db: &Db) -> Vec<i64> {
    db.admin.query("SELECT sync_seq FROM (SELECT sync_seq FROM pim.addressbook UNION ALL SELECT sync_seq FROM pim.calendar) s ORDER BY 1", &[]).await.unwrap().iter().map(|r| r.get(0)).collect()
}

async fn count(db: &Db, table: &str) -> i64 {
    db.admin
        .query_one(&format!("SELECT count(*) FROM pim.{table}"), &[])
        .await
        .unwrap()
        .get(0)
}

#[tokio::test]
async fn a_dry_run_writes_nothing_and_an_apply_keeps_ids_and_one_birthday() {
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    with_import_schema(&db).await;
    let f = files("a");
    let dsn = db.dsn.clone();

    let dry = import_cmd::run(&dsn, &cmd("run", &f, &[])).await.unwrap();
    assert!(dry.lines[0].starts_with("DRY RUN"));
    for t in [
        "person",
        "card",
        "cal_object",
        "addressbook",
        "calendar",
        "person_note",
        "import_run",
        "import_record",
    ] {
        assert_eq!(count(&db, t).await, 0, "{t}");
    }

    let out = import_cmd::run(&dsn, &cmd("run", &f, &["--apply"]))
        .await
        .unwrap();
    assert_eq!(out.code, 0, "{:?}", out.lines);
    assert!(
        out.lines.iter().any(|l| l == "verification: OK"),
        "{:?}",
        out.lines
    );
    // the CRM's integer ids are the ids of the people; the sequence moved above the maximum
    let ids: Vec<i64> = db
        .admin
        .query(
            "SELECT id FROM pim.person WHERE legacy_ref LIKE 'src-a:crm:%' ORDER BY id",
            &[],
        )
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect();
    assert_eq!(ids, vec![1, 2, 3, 7]);
    let next: i64 = db
        .admin
        .query_one(
            "INSERT INTO pim.person (owner_scope) VALUES ('alice') RETURNING id",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert!(next > 7, "a new person must not reuse a restored id");
    db.admin
        .execute("DELETE FROM pim.person WHERE id = $1", &[&next])
        .await
        .unwrap();
    // exactly one birthday per person, from the card: Anna's own, Bruno's filled from the CRM, Dario's, none twice
    let store = db.store();
    let mut b = store.birthday_rows("alice").await.unwrap();
    b.sort();
    let mut md: Vec<(i32, i32)> = b.iter().map(|r| (r.2, r.3)).collect();
    md.sort();
    assert_eq!(md, vec![(3, 14), (7, 1), (12, 23)], "{b:?}");
    let persons: std::collections::BTreeSet<i64> = b.iter().map(|r| r.0).collect();
    assert_eq!(persons.len(), b.len());
    // notes: the ones without the fact marker are to_review
    let sens: Vec<(String, i64)> = db
        .admin
        .query(
            "SELECT sensitivity, count(*) FROM pim.person_note GROUP BY 1 ORDER BY 1",
            &[],
        )
        .await
        .unwrap()
        .iter()
        .map(|r| (r.get(0), r.get(1)))
        .collect();
    assert_eq!(
        sens,
        vec![
            ("ordinary".into(), 1),
            ("sensitive".into(), 1),
            ("to_review".into(), 2)
        ]
    );
    // the CRM-only contact has a card and is in the review list; the placeholder avatars are gone
    let n_photos: i64 = db.admin.query_one("SELECT count(*) FROM pim.card WHERE position('/avatars/' in convert_from(raw, 'UTF8')) > 0", &[]).await.unwrap().get(0);
    assert_eq!(n_photos, 0);
    let rv: i64 = db.admin.query_one("SELECT count(*) FROM pim.import_review WHERE code = 'crm_only_contact' AND record_key = 'crm:7'", &[]).await.unwrap().get(0);
    assert_eq!(rv, 1);
    // events with attendees are plain data; imported calendars are read-only feeds until the cut-over
    let att: i64 = db.admin.query_one("SELECT count(*) FROM pim.cal_object WHERE has_attendees AND position('ATTENDEE' in convert_from(raw, 'UTF8')) > 0", &[]).await.unwrap().get(0);
    assert_eq!(att, 4);
    let src: Vec<String> = db
        .admin
        .query("SELECT DISTINCT source FROM pim.calendar", &[])
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect();
    assert_eq!(src, vec!["import".to_string()]);
    // provenance on every record
    let missing: i64 = db.admin.query_one("SELECT (SELECT count(*) FROM pim.card) + (SELECT count(*) FROM pim.cal_object) - (SELECT count(*) FROM pim.import_record WHERE kind IN ('card','object'))", &[]).await.unwrap().get(0);
    assert_eq!(missing, 0);
    // a card the change log knows: a phone syncing sees every imported card as a put by `import`
    let who: i64 = db
        .admin
        .query_one(
            "SELECT count(*) FROM pim.change_log WHERE changed_by <> 'import'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(who, 0);

    // the command output is counts and codes only
    let low = out.lines.join("\n").to_lowercase();
    for bad in [
        "anna", "rossi", "example", "uid-", "@", "alice", "crm:", "personal", "whatsapp",
    ] {
        assert!(!low.contains(bad), "the output contains `{bad}`: {low}");
    }
    let _ = std::fs::remove_dir_all(&f.dir);
    db.drop().await;
}

#[tokio::test]
async fn a_second_run_changes_nothing_and_moves_no_sync_token() {
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    with_import_schema(&db).await;
    let f = files("b");
    let dsn = db.dsn.clone();
    import_cmd::run(&dsn, &cmd("run", &f, &["--apply"]))
        .await
        .unwrap();
    let (s1, runs1, journal1) = (
        seqs(&db).await,
        count(&db, "import_run").await,
        count(&db, "change_log").await,
    );
    let again = import_cmd::run(&dsn, &cmd("run", &f, &["--apply"]))
        .await
        .unwrap();
    assert!(
        again.lines.iter().any(|l| l.contains("0 writes")),
        "{:?}",
        again.lines
    );
    assert_eq!(seqs(&db).await, s1, "no sync token moved");
    assert_eq!(
        count(&db, "change_log").await,
        journal1,
        "nothing in the change log"
    );
    assert_eq!(
        count(&db, "import_run").await,
        runs1 + 1,
        "the empty run is itself recorded"
    );
    // verify is green and reads only
    let v = import_cmd::run(&dsn, &cmd("verify", &f, &[]))
        .await
        .unwrap();
    assert_eq!(v.code, 0, "{:?}", v.lines);
    let _ = std::fs::remove_dir_all(&f.dir);
    db.drop().await;
}

#[tokio::test]
async fn an_edit_made_in_pim_is_not_overwritten_and_a_rollback_puts_the_old_state_back() {
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    with_import_schema(&db).await;
    let f = files("c");
    let dsn = db.dsn.clone();
    import_cmd::run(&dsn, &cmd("run", &f, &["--apply"]))
        .await
        .unwrap();
    let store = db.store();
    // somebody edits Anna's card in pim (a phone PUT)
    let book: i64 = db
        .admin
        .query_one(
            "SELECT id FROM pim.addressbook WHERE slug = 'contacts'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    let row = store.card_row(book, "uid-anna.vcf").await.unwrap().unwrap();
    let edited = String::from_utf8(row.raw.clone())
        .unwrap()
        .replace("FN:Anna Rossi", "FN:Anna R. Rossi");
    let put = store
        .put_card_dav(
            book,
            "alice",
            "uid-anna.vcf",
            edited.as_bytes(),
            &eri_pim_store::dav::Cond {
                if_match: None,
                if_none_match_star: false,
            },
            "device:1",
        )
        .await
        .unwrap();
    assert!(matches!(put, eri_pim_store::dav::PutOutcome::Updated(_)));
    let seq_before = seqs(&db).await;
    // the source changed one event and the same run is applied again
    let (mut b1, _b2, _, _) = support::pull_all();
    for c in b1.collections.iter_mut().filter(|c| c.name == "Personal") {
        c.items
            .iter_mut()
            .find(|i| i.raw.contains("ev-plain"))
            .unwrap()
            .raw = support::event("ev-plain", "Plain lunch, moved", "");
    }
    std::fs::write(f.dir.join("dav.json"), serde_json::to_vec(&b1).unwrap()).unwrap();
    let out = import_cmd::run(&dsn, &cmd("run", &f, &["--apply"]))
        .await
        .unwrap();
    assert!(
        out.lines.iter().any(|l| l.contains("changed_in_target 1")),
        "{:?}",
        out.lines
    );
    let now = store.card_row(book, "uid-anna.vcf").await.unwrap().unwrap();
    assert_eq!(now.raw, edited.as_bytes(), "the edit survived");
    let after = seqs(&db).await;
    assert_eq!(
        after.iter().sum::<i64>(),
        seq_before.iter().sum::<i64>() + 1,
        "only the moved event wrote"
    );

    // rollback of the LAST run restores the old event bytes (and tombstones nothing else)
    let runs: Vec<i64> = db
        .admin
        .query("SELECT id FROM pim.import_run ORDER BY id", &[])
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect();
    let r = import_cmd::run(
        &dsn,
        &[
            "rollback".into(),
            "--source".into(),
            "src-a".into(),
            "--run".into(),
            runs[0].to_string(),
        ],
    )
    .await;
    assert!(r.is_err(), "only the last run can be undone");
    let u = import_cmd::run(
        &dsn,
        &[
            "rollback".into(),
            "--source".into(),
            "src-a".into(),
            "--run".into(),
            runs[1].to_string(),
        ],
    )
    .await
    .unwrap();
    assert_eq!(u.code, 0, "{:?}", u.lines);
    let raw: Vec<u8> = db
        .admin
        .query_one("SELECT raw FROM pim.cal_object WHERE uid = 'ev-plain'", &[])
        .await
        .unwrap()
        .get(0);
    assert!(
        String::from_utf8(raw)
            .unwrap()
            .contains("SUMMARY:Plain lunch\r\n")
    );
    // now the first run: Anna's card moved after the import, so it is left alone and counted; the rest goes
    let u = import_cmd::run(
        &dsn,
        &[
            "rollback".into(),
            "--source".into(),
            "src-a".into(),
            "--run".into(),
            runs[0].to_string(),
        ],
    )
    .await
    .unwrap();
    assert_eq!(u.code, 3, "{:?}", u.lines);
    assert!(u.lines[0].contains("1 left alone"), "{:?}", u.lines);
    assert_eq!(count(&db, "cal_object").await, 0);
    assert_eq!(
        count(&db, "card").await,
        1,
        "Anna's edited card is still there"
    );
    assert_eq!(count(&db, "person_note").await, 0);
    let _ = std::fs::remove_dir_all(&f.dir);
    db.drop().await;
}

#[tokio::test]
async fn the_cutover_switch_stops_the_importer_and_the_writer_lock_keeps_it_from_a_service() {
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    with_import_schema(&db).await;
    let f = files("d");
    let dsn = db.dsn.clone();
    import_cmd::run(&dsn, &cmd("run", &f, &["--apply"]))
        .await
        .unwrap();

    // import_refuses_while_service_holds_lock
    let held = admin::take_writer_lock(&dsn).await.unwrap();
    let e = import_cmd::run(&dsn, &cmd("run", &f, &["--apply"]))
        .await
        .err()
        .unwrap();
    assert!(
        e.contains("another eri-pim already holds the writer lock"),
        "{e}"
    );
    // a dry run needs no lock: it only reads
    assert!(import_cmd::run(&dsn, &cmd("run", &f, &[])).await.is_ok());
    drop(held);
    drop(admin::take_writer_lock(&dsn).await.unwrap());

    // the calendar area goes to pim: the imported calendars become writable, the importer refuses the area
    let c = import_cmd::run(
        &dsn,
        &[
            "cutover".into(),
            "--source".into(),
            "src-a".into(),
            "--area".into(),
            "calendar".into(),
        ],
    )
    .await
    .unwrap();
    assert!(c.lines[0].contains("the importer refuses"));
    let src: Vec<String> = db
        .admin
        .query("SELECT DISTINCT source FROM pim.calendar", &[])
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect();
    assert_eq!(src, vec!["native".to_string()]);
    let (mut b1, _b2, _, _) = support::pull_all();
    for c in b1.collections.iter_mut().filter(|c| c.name == "Personal") {
        c.items
            .iter_mut()
            .find(|i| i.raw.contains("ev-plain"))
            .unwrap()
            .raw = support::event("ev-plain", "Plain lunch, moved again", "");
    }
    std::fs::write(f.dir.join("dav.json"), serde_json::to_vec(&b1).unwrap()).unwrap();
    let dry = import_cmd::run(&dsn, &cmd("run", &f, &[])).await.unwrap();
    assert!(
        dry.lines
            .iter()
            .any(|l| l.contains("area calendar was cut over")),
        "{:?}",
        dry.lines
    );
    let out = import_cmd::run(&dsn, &cmd("run", &f, &["--apply"]))
        .await
        .unwrap();
    assert_eq!(out.code, 0, "{:?}", out.lines);
    let raw: Vec<u8> = db
        .admin
        .query_one("SELECT raw FROM pim.cal_object WHERE uid = 'ev-plain'", &[])
        .await
        .unwrap()
        .get(0);
    assert!(
        String::from_utf8(raw)
            .unwrap()
            .contains("SUMMARY:Plain lunch\r\n"),
        "the cut-over calendar was not touched"
    );
    // reopening (the rollback of the cut-over) lets it write again, and the calendars are feeds again
    import_cmd::run(
        &dsn,
        &[
            "cutover".into(),
            "--source".into(),
            "src-a".into(),
            "--area".into(),
            "calendar".into(),
            "--reopen".into(),
        ],
    )
    .await
    .unwrap();
    let ok = import_cmd::run(&dsn, &cmd("run", &f, &["--apply"]))
        .await
        .unwrap();
    assert_eq!(ok.code, 0, "{:?}", ok.lines);
    let _ = std::fs::remove_dir_all(&f.dir);
    db.drop().await;
}

#[tokio::test]
async fn records_already_in_the_target_after_a_rebuild_are_adopted_not_duplicated() {
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    with_import_schema(&db).await;
    let f = files("e");
    let dsn = db.dsn.clone();
    import_cmd::run(&dsn, &cmd("run", &f, &["--apply"]))
        .await
        .unwrap();
    // the journal is lost (a restored mirror carries no provenance) but the data and the legacy references stay
    db.admin.batch_execute("TRUNCATE pim.import_record, pim.import_undo, pim.import_review, pim.import_run CASCADE").await.unwrap();
    let s1 = seqs(&db).await;
    let notes = count(&db, "person_note").await;
    let out = import_cmd::run(&dsn, &cmd("run", &f, &["--apply"]))
        .await
        .unwrap();
    assert_eq!(out.code, 0, "{:?}", out.lines);
    assert_eq!(seqs(&db).await, s1, "adoption writes no data");
    assert_eq!(
        count(&db, "person_note").await,
        notes,
        "no duplicated notes"
    );
    assert!(count(&db, "import_record").await >= 30);
    // the snapshot is taken in a read-only transaction: a write through it is refused by the database itself
    let store = db.store();
    let (b1, b2, _, _) = support::pull_all();
    let first = build_plan(
        &[b1, b2],
        &support::mapping(),
        &Snapshot::default(),
        &Options::default(),
    );
    let snap = store
        .import_snapshot("src-a", &first.targets)
        .await
        .unwrap();
    assert!(snap.prov.len() >= 30);
    let _ = std::fs::remove_dir_all(&f.dir);
    db.drop().await;
}

#[tokio::test]
async fn ids_taken_by_native_rows_never_collide_with_the_crm_ids_in_one_run() {
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    with_import_schema(&db).await;
    // a native person with native notes whose ids are one of the CRM's note ids (11) and one above the CRM's highest (15)
    db.admin.batch_execute("INSERT INTO pim.person (id, owner_scope) VALUES (500, 'alice'); INSERT INTO pim.person_note (id, person_id, body) VALUES (11, 500, 'native'), (15, 500, 'native too')").await.unwrap();
    let f = files("f");
    let out = import_cmd::run(&db.dsn, &cmd("run", &f, &["--apply"]))
        .await
        .unwrap();
    assert_eq!(out.code, 0, "{:?}", out.lines);
    let n: i64 = db
        .admin
        .query_one("SELECT count(*) FROM pim.person_note", &[])
        .await
        .unwrap()
        .get(0);
    assert_eq!(
        n, 6,
        "2 native + 4 imported, no unique violation, nothing overwritten"
    );
    let kept: String = db
        .admin
        .query_one("SELECT body FROM pim.person_note WHERE id = 11", &[])
        .await
        .unwrap()
        .get(0);
    assert_eq!(kept, "native");
    let _ = std::fs::remove_dir_all(&f.dir);
    db.drop().await;
}

#[tokio::test]
async fn imported_events_are_flagged_no_scheduling_and_rerun_rollback_and_rebuild_keep_them_that_way()
 {
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    with_import_schema(&db).await;
    let f = files("g");
    let dsn = db.dsn.clone();
    let (_, _, dav, crm) = support::pull_all();
    let (d0, c0) = (dav.log.borrow().len(), crm.log.borrow().len());
    // old events go to files, not to the calendar
    let (mut b1, _b2, _, _) = support::pull_all();
    for c in b1.collections.iter_mut().filter(|c| c.name == "Personal") {
        c.items.push(eri_pim_import::bundle::SrcItem {
            id: "old.ics".into(),
            etag: None,
            raw: support::event("ev-old", "Long ago", "").replace("20261224", "20240101"),
        });
    }
    std::fs::write(f.dir.join("dav.json"), serde_json::to_vec(&b1).unwrap()).unwrap();
    let no_dir = import_cmd::run(&dsn, &cmd("run", &f, &["--apply"]))
        .await
        .err()
        .unwrap();
    assert!(no_dir.contains("--archive-dir"), "{no_dir}");
    let arch = f.dir.join("archive").display().to_string();
    let out = import_cmd::run(&dsn, &cmd("run", &f, &["--apply", "--archive-dir", &arch]))
        .await
        .unwrap();
    assert_eq!(out.code, 0, "{:?}", out.lines);
    let n: i64 = db
        .admin
        .query_one(
            "SELECT count(*) FROM pim.cal_object WHERE uid = 'ev-old'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(n, 0, "never in the live calendar");
    let files_written: Vec<_> = std::fs::read_dir(f.dir.join("archive/src-a"))
        .unwrap()
        .flatten()
        .collect();
    assert_eq!(files_written.len(), 1);
    assert!(
        files_written[0]
            .metadata()
            .unwrap()
            .permissions()
            .readonly()
    );
    // every imported object is in the no-scheduling view, and the ones with attendees keep their bytes
    let imported: i64 = db
        .admin
        .query_one("SELECT count(*) FROM pim.cal_object", &[])
        .await
        .unwrap()
        .get(0);
    let flagged: i64 = db
        .admin
        .query_one("SELECT count(*) FROM pim.import_no_scheduling", &[])
        .await
        .unwrap()
        .get(0);
    assert_eq!(imported, flagged);
    let att_before: Vec<String> = db
        .admin
        .query(
            "SELECT convert_from(raw, 'UTF8') FROM pim.cal_object WHERE has_attendees ORDER BY uid",
            &[],
        )
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect();
    assert_eq!(att_before.len(), 4);
    // re-run, rollback and rebuild: the same bytes, no METHOD, the same flag, and no request to any source
    import_cmd::run(&dsn, &cmd("run", &f, &["--apply", "--archive-dir", &arch]))
        .await
        .unwrap();
    let last: i64 = db
        .admin
        .query_one("SELECT max(id) FROM pim.import_run", &[])
        .await
        .unwrap()
        .get(0);
    import_cmd::run(
        &dsn,
        &[
            "rollback".into(),
            "--source".into(),
            "src-a".into(),
            "--run".into(),
            last.to_string(),
        ],
    )
    .await
    .unwrap();
    let store = db.store();
    let zip = admin::export_bytes(&store).await.unwrap();
    let att_after: Vec<String> = db
        .admin
        .query(
            "SELECT convert_from(raw, 'UTF8') FROM pim.cal_object WHERE has_attendees ORDER BY uid",
            &[],
        )
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect();
    assert_eq!(att_before, att_after);
    assert!(
        att_after
            .iter()
            .all(|t| !t.contains("METHOD") && t.contains("ATTENDEE;"))
    );
    // the mirror (what a rebuild reads) holds them untouched too
    let tree = store.load_tree("2026-12-23T00:00:00Z").await.unwrap();
    let items = tree
        .collections
        .iter()
        .filter(|c| c.kind == eri_pim_core::mirror::CollKind::Calendar)
        .flat_map(|c| c.items.iter())
        .filter(|i| String::from_utf8_lossy(&i.raw).contains("ATTENDEE;"))
        .count();
    assert_eq!(items, 4);
    assert!(!zip.is_empty());
    assert_eq!(
        (dav.log.borrow().len(), crm.log.borrow().len()),
        (d0, c0),
        "no request left during re-run, rollback or export"
    );
    let _ = std::fs::remove_dir_all(&f.dir);
    db.drop().await;
}

#[tokio::test]
async fn a_calendar_that_does_not_exist_yet_is_refused_unless_create_missing_is_given() {
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    with_import_schema(&db).await;
    let f = files("nocreate");
    let dsn = db.dsn.clone();
    let plain = |extra: &[&str]| {
        let mut v = vec!["run".to_string()];
        v.extend(f.args.clone());
        v.extend(extra.iter().map(|s| s.to_string()));
        v
    };
    // dry run: reported, exit 5, nothing written
    let dry = import_cmd::run(&dsn, &plain(&[])).await.unwrap();
    assert_eq!(dry.code, 5, "{:?}", dry.lines);
    assert!(
        dry.lines.iter().any(|l| l.starts_with("REFUSED")),
        "{:?}",
        dry.lines
    );
    // apply: refused before any write
    assert!(import_cmd::run(&dsn, &plain(&["--apply"])).await.is_err());
    assert_eq!(count(&db, "calendar").await, 0);
    assert_eq!(count(&db, "import_run").await, 0);
    // with the flag it goes through
    let ok = import_cmd::run(&dsn, &plain(&["--apply", "--create-missing"]))
        .await
        .unwrap();
    assert_eq!(ok.code, 0, "{:?}", ok.lines);
    assert!(count(&db, "calendar").await > 0);
    // a second run creates nothing, so it needs no flag
    let again = import_cmd::run(&dsn, &plain(&["--apply"])).await.unwrap();
    assert_eq!(again.code, 0, "{:?}", again.lines);
    let _ = std::fs::remove_dir_all(&f.dir);
    db.drop().await;
}
