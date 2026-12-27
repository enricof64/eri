// SPDX-License-Identifier: MPL-2.0
//! The task-deadlines calendar against a real database (invented data). Needs `ERI_PIM_TEST_DSN`; without it every test is skipped.
//!
//! Proven: a pass writes one read-only event per open dated task, of the lists a person owns and of the lists shared with them;
//! a second pass changes nothing and moves no sync token; completing a task removes exactly its event (a tombstone for the
//! devices); one person never sees another's tasks; a calendar a person made with the same slug is never touched; the flag-off
//! purge removes only the derived deadline calendar (the birthday one stays); the plain-file mirror carries the files and
//! `rebuild` does not restore them; the calendar is not a place a sync link can be made.
mod common;

use common::{Db, base_dsn};
use eri_pim_core::mirror;
use eri_pim_dates::{DUE_SLUG, purge_due, reconcile_due};
use eri_pim_server::admin;

fn ready() -> bool {
    base_dsn().is_some()
}

fn tz() -> chrono_tz::Tz {
    "Europe/Paris".parse().unwrap()
}

fn vtodo(uid: &str, lines: &str) -> String {
    format!(
        "BEGIN:VCALENDAR\\r\\nVERSION:2.0\\r\\nPRODID:-//Fixture//EN\\r\\nBEGIN:VTODO\\r\\nUID:{uid}\\r\\nDTSTAMP:20261201T000000Z\\r\\n{lines}END:VTODO\\r\\nEND:VCALENDAR\\r\\n"
    )
}

async fn seed(db: &Db) {
    let rows = [
        (
            "alice",
            "open1",
            "SUMMARY:Pay the bill\\r\\nDUE;VALUE=DATE:20270105\\r\\n",
        ),
        (
            "alice",
            "done1",
            "SUMMARY:Done thing\\r\\nDUE;VALUE=DATE:20270106\\r\\nSTATUS:COMPLETED\\r\\n",
        ),
        ("alice", "nodue1", "SUMMARY:Someday\\r\\n"),
        (
            "family",
            "fam1",
            "SUMMARY:Book the trip\\r\\nDUE;VALUE=DATE:20270110\\r\\n",
        ),
        (
            "bob",
            "bob1",
            "SUMMARY:Bob thing\\r\\nDUE;VALUE=DATE:20270111\\r\\n",
        ),
    ];
    db.admin
        .batch_execute(
            "INSERT INTO pim.calendar (owner_scope, slug, display_name, components, shared) VALUES
               ('alice', 'tasks', 'Tasks', '{VTODO}', false), ('family', 'tasks', 'Family tasks', '{VTODO}', true),
               ('bob', 'tasks', 'Tasks', '{VTODO}', false), ('alice', 'calendar', 'Personal', '{VEVENT}', false);
             INSERT INTO pim.calendar_acl (calendar_id, user_id, role)
               SELECT id, u, r FROM pim.calendar, (VALUES ('alice', 'write'), ('bob', 'read')) AS v(u, r) WHERE owner_scope = 'family' AND slug = 'tasks';",
        )
        .await
        .unwrap();
    for (scope, uid, lines) in rows {
        let cal: i64 = db
            .admin
            .query_one(
                "SELECT id FROM pim.calendar WHERE owner_scope = $1 AND slug = 'tasks'",
                &[&scope],
            )
            .await
            .unwrap()
            .get(0);
        let raw = vtodo(&format!("{uid}@example.test"), lines);
        db.admin
            .batch_execute(&format!(
                "INSERT INTO pim.cal_object (calendar_id, uid, href, raw, etag, component)
                 VALUES ({cal}, '{uid}@example.test', '{uid}.ics', convert_to(E'{raw}', 'UTF8'), 'e-{uid}', 'VTODO')"
            ))
            .await
            .unwrap();
    }
}

async fn count(db: &Db, scope: &str) -> i64 {
    db.admin
        .query_one(
            "SELECT count(*) FROM pim.cal_object o JOIN pim.calendar c ON c.id = o.calendar_id WHERE c.owner_scope = $1 AND c.slug = $2",
            &[&scope, &DUE_SLUG],
        )
        .await
        .unwrap()
        .get(0)
}

async fn seq(db: &Db, scope: &str) -> i64 {
    db.admin
        .query_one(
            "SELECT sync_seq FROM pim.calendar WHERE owner_scope = $1 AND slug = $2",
            &[&scope, &DUE_SLUG],
        )
        .await
        .unwrap()
        .get(0)
}

#[tokio::test]
async fn a_pass_is_idempotent_scoped_and_follows_the_tasks() {
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    seed(&db).await;
    let pool = admin::pool(&db.dsn, 2).unwrap();

    let s = reconcile_due(&pool, "Deadlines", tz()).await.unwrap();
    // alice: own open task + the family one; bob: his own + the family one; family: its own
    assert_eq!(
        (s.scopes, s.put, s.deleted, s.skipped_recurring),
        (3, 5, 0, 0)
    );
    assert_eq!(count(&db, "alice").await, 2);
    assert_eq!(count(&db, "bob").await, 2);
    assert_eq!(count(&db, "family").await, 1);
    let name: String = db
        .admin
        .query_one(
            "SELECT display_name FROM pim.calendar WHERE owner_scope = 'alice' AND slug = $1",
            &[&DUE_SLUG],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(name, "Deadlines");
    let before = seq(&db, "alice").await;

    // the same data again: nothing is written and no token moves
    let s = reconcile_due(&pool, "Deadlines", tz()).await.unwrap();
    assert_eq!((s.put, s.deleted), (0, 0));
    assert_eq!(seq(&db, "alice").await, before);

    // completing a task removes exactly its event, with a tombstone in the log
    db.admin
        .batch_execute(
            "UPDATE pim.cal_object SET raw = convert_to(replace(convert_from(raw, 'UTF8'), E'DUE;VALUE=DATE:20270105\\r\\n', E'DUE;VALUE=DATE:20270105\\r\\nSTATUS:COMPLETED\\r\\n'), 'UTF8') WHERE uid = 'open1@example.test'",
        )
        .await
        .unwrap();
    let s = reconcile_due(&pool, "Deadlines", tz()).await.unwrap();
    assert_eq!((s.put, s.deleted), (0, 1));
    assert_eq!(count(&db, "alice").await, 1);
    assert_eq!(seq(&db, "alice").await, before + 1);
    let tombs: i64 = db.admin.query_one("SELECT count(*) FROM pim.change_log WHERE collection_kind = 'calendar' AND op = 'delete' AND changed_by = 'due-dates'", &[]).await.unwrap().get(0);
    assert_eq!(tombs, 1);

    // a new due date moves exactly its object
    db.admin
        .batch_execute("UPDATE pim.cal_object SET raw = convert_to(replace(convert_from(raw, 'UTF8'), '20270110', '20270112'), 'UTF8') WHERE uid = 'fam1@example.test'")
        .await
        .unwrap();
    let s = reconcile_due(&pool, "Deadlines", tz()).await.unwrap();
    assert_eq!(
        (s.put, s.deleted),
        (3, 0),
        "the family task is shown to family, alice and bob"
    );

    // sharing is the ACL: bob loses the share, his copy of the family deadline goes
    db.admin
        .batch_execute("DELETE FROM pim.calendar_acl WHERE user_id = 'bob'")
        .await
        .unwrap();
    let s = reconcile_due(&pool, "Deadlines", tz()).await.unwrap();
    assert_eq!((s.put, s.deleted), (0, 1));
    assert_eq!(count(&db, "bob").await, 1);

    // nobody can write into it through the store's own rule, and no sync link can be made on it
    let cals = db.store().calendars_for("alice").await.unwrap();
    let c = cals.iter().find(|c| c.slug == DUE_SLUG).unwrap();
    assert!(!c.writable());
    assert_eq!(c.source, "import");
    db.drop().await;
}

#[tokio::test]
async fn a_calendar_a_person_made_with_that_slug_is_left_alone_and_the_purge_removes_only_ours() {
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    seed(&db).await;
    db.admin
        .batch_execute("INSERT INTO pim.calendar (owner_scope, slug, display_name, components) VALUES ('alice', 'due-dates', 'Mine', '{VEVENT}')")
        .await
        .unwrap();
    // the birthday calendar of bob exists and must survive the deadline purge
    db.admin
        .batch_execute("INSERT INTO pim.calendar (owner_scope, slug, display_name, components, source) VALUES ('bob', 'special-dates', 'Birthdays', '{VEVENT}', 'import')")
        .await
        .unwrap();
    let pool = admin::pool(&db.dsn, 2).unwrap();
    let s = reconcile_due(&pool, "Deadlines", tz()).await.unwrap();
    assert_eq!(
        s.put, 3,
        "alice's own calendar with that name was not written; bob and family were"
    );
    assert_eq!(count(&db, "alice").await, 0);
    assert_eq!(
        purge_due(&pool).await.unwrap(),
        2,
        "bob's and family's derived calendars are gone"
    );
    let mine: i64 = db
        .admin
        .query_one(
            "SELECT count(*) FROM pim.calendar WHERE owner_scope = 'alice' AND slug = 'due-dates'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(mine, 1);
    let bdays: i64 = db
        .admin
        .query_one(
            "SELECT count(*) FROM pim.calendar WHERE slug = 'special-dates'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(bdays, 1);
    db.drop().await;
}

#[tokio::test]
async fn the_mirror_carries_the_files_and_the_restore_does_not() {
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    seed(&db).await;
    let pool = admin::pool(&db.dsn, 2).unwrap();
    reconcile_due(&pool, "Deadlines", tz()).await.unwrap();
    let tree = db.store().load_tree("2026-12-23T10:00:00Z").await.unwrap();
    let files = mirror::export(&tree).unwrap();
    assert!(
        files
            .iter()
            .any(|f| f.path.starts_with("calendars/alice/due-dates/due-")
                && f.path.ends_with(".ics"))
    );
    assert!(
        files
            .iter()
            .any(|f| f.path == "calendars/alice/due-dates/_all.ics")
    );
    let (back, rep) = mirror::rebuild(&files, false).unwrap();
    assert_eq!(rep.derived_skipped.len(), 3, "one per scope");
    assert!(back.collections.iter().all(|c| c.slug != DUE_SLUG));
    // the tasks themselves are restored, so the next pass makes the calendar again
    assert!(back.collections.iter().any(|c| c.slug == "tasks"));
    db.drop().await;
}
