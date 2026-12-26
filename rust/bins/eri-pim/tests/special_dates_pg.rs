// SPDX-License-Identifier: MPL-2.0
//! The special-dates calendar against a real database (invented data). Needs `ERI_PIM_TEST_DSN`; without it every test is skipped.
//!
//! Proven: a pass writes one read-only event per date and a second pass changes nothing and moves no sync token; an edited
//! date moves exactly its object; a hidden person and a retired one leave the calendar with a tombstone; one person never
//! sees another's dates; a calendar a person made with the same slug is never touched; the flag-off purge removes only the
//! derived calendar; the plain-file mirror carries the `.ics` files and `rebuild` + `restore_tree` do not restore them.
mod common;

use common::{Db, base_dsn};
use eri_pim_core::mirror;
use eri_pim_dates::{SLUG, purge, reconcile};
use eri_pim_server::admin;

fn ready() -> bool {
    base_dsn().is_some()
}

async fn seed(db: &Db) {
    db.admin
        .batch_execute(
            "INSERT INTO pim.person (id, owner_scope, kind, display_name_idx) OVERRIDING SYSTEM VALUE VALUES
               (1, 'alice', 'external', 'Anna Rossi'), (2, 'alice', 'external', 'Bruno Neri'), (3, 'bob', 'external', 'Carla Verdi');
             INSERT INTO pim.addressbook (id, owner_scope, slug, display_name) OVERRIDING SYSTEM VALUE VALUES (1, 'alice', 'contacts', 'Contacts'), (2, 'bob', 'contacts', 'Contacts');
             INSERT INTO pim.card (book_id, person_id, uid, href, raw, etag, vcard_version, fn) VALUES
               (1, 1, 'u1', 'u1.vcf', convert_to(E'BEGIN:VCARD\\r\\nVERSION:4.0\\r\\nFN:Anna Rossi\\r\\nBDAY:19900602\\r\\nANNIVERSARY:20150912\\r\\nEND:VCARD\\r\\n', 'UTF8'), 'e1', '4.0', 'Anna Rossi'),
               (1, 2, 'u2', 'u2.vcf', convert_to(E'BEGIN:VCARD\\r\\nVERSION:4.0\\r\\nFN:Bruno Neri\\r\\nBDAY:--1130\\r\\nEND:VCARD\\r\\n', 'UTF8'), 'e2', '4.0', 'Bruno Neri'),
               (2, 3, 'u3', 'u3.vcf', convert_to(E'BEGIN:VCARD\\r\\nVERSION:4.0\\r\\nFN:Carla Verdi\\r\\nBDAY:19700101\\r\\nEND:VCARD\\r\\n', 'UTF8'), 'e3', '4.0', 'Carla Verdi');
             INSERT INTO pim.special_date (person_id, label, on_date, yearly) VALUES
               (1, 'Name day', '2001-05-05', true), (1, 'Birthday', '1990-06-02', true), (2, 'Retirement', '2030-01-31', false);", // privacy-guard: allow (invented data)
        )
        .await
        .unwrap();
}

async fn hrefs(db: &Db, scope: &str) -> Vec<String> {
    db.admin
        .query(
            "SELECT o.href FROM pim.cal_object o JOIN pim.calendar c ON c.id = o.calendar_id WHERE c.owner_scope = $1 AND c.slug = $2 ORDER BY 1",
            &[&scope, &SLUG],
        )
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect()
}

async fn seq(db: &Db, scope: &str) -> i64 {
    db.admin
        .query_one(
            "SELECT sync_seq FROM pim.calendar WHERE owner_scope = $1 AND slug = $2",
            &[&scope, &SLUG],
        )
        .await
        .unwrap()
        .get(0)
}

#[tokio::test]
async fn a_pass_is_idempotent_scoped_and_follows_the_data() {
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    seed(&db).await;
    let pool = admin::pool(&db.dsn, 2).unwrap();

    let s = reconcile(&pool).await.unwrap();
    assert_eq!((s.scopes, s.put, s.deleted), (2, 6, 0));
    assert_eq!(
        hrefs(&db, "alice").await,
        [
            "anniversary-1.ics",
            "birthday-1.ics",
            "birthday-2.ics",
            "special-1.ics",
            "special-3.ics"
        ]
    );
    // one person never sees another's dates
    assert_eq!(hrefs(&db, "bob").await, ["birthday-3.ics"]);
    let before = seq(&db, "alice").await;

    // the same data again: nothing is written, no token moves
    let s = reconcile(&pool).await.unwrap();
    assert_eq!((s.put, s.deleted), (0, 0));
    assert_eq!(seq(&db, "alice").await, before);

    // an edited date moves exactly its object
    db.admin
        .batch_execute(
            "UPDATE pim.special_date SET on_date = '2030-02-01' WHERE label = 'Retirement'",
        )
        .await
        .unwrap();
    let s = reconcile(&pool).await.unwrap();
    assert_eq!((s.put, s.deleted), (1, 0));
    assert_eq!(seq(&db, "alice").await, before + 1);

    // hidden, then retired: the objects leave and the log says so
    db.admin
        .batch_execute("INSERT INTO pim.person_tag (person_id, tag) VALUES (2, 'hide-dates')")
        .await
        .unwrap();
    let s = reconcile(&pool).await.unwrap();
    assert_eq!((s.put, s.deleted), (0, 2));
    assert!(
        !hrefs(&db, "alice")
            .await
            .iter()
            .any(|h| h.ends_with("-2.ics") || h == "special-3.ics")
    );
    let tombs: i64 = db
        .admin
        .query_one("SELECT count(*) FROM pim.change_log WHERE collection_kind = 'calendar' AND op = 'delete' AND changed_by = 'special-dates'", &[])
        .await
        .unwrap()
        .get(0);
    assert_eq!(tombs, 2);
    db.admin
        .batch_execute("UPDATE pim.person SET deleted_at = now() WHERE id = 1")
        .await
        .unwrap();
    reconcile(&pool).await.unwrap();
    assert!(hrefs(&db, "alice").await.is_empty());

    // a scope whose last person is retired is still visited: its calendar empties
    db.admin
        .batch_execute("UPDATE pim.person SET deleted_at = now() WHERE owner_scope = 'bob'")
        .await
        .unwrap();
    assert_eq!(hrefs(&db, "bob").await, ["birthday-3.ics"]);
    let s = reconcile(&pool).await.unwrap();
    assert_eq!(s.deleted, 1);
    assert!(hrefs(&db, "bob").await.is_empty());

    // nobody can write into it through the store's own rule
    let cals = db.store().calendars_for("alice").await.unwrap();
    let c = cals.iter().find(|c| c.slug == SLUG).unwrap();
    assert!(!c.writable());
    assert_eq!(c.source, "import");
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
    reconcile(&pool).await.unwrap();
    let store = db.store();
    let tree = store.load_tree("2026-12-23T10:00:00Z").await.unwrap();
    let files = mirror::export(&tree).unwrap();
    assert!(
        files
            .iter()
            .any(|f| f.path == "calendars/alice/special-dates/birthday-1.ics")
    );
    assert!(
        files
            .iter()
            .any(|f| f.path == "calendars/alice/special-dates/_all.ics")
    );
    let (back, rep) = mirror::rebuild(&files, false).unwrap();
    assert_eq!(rep.derived_skipped.len(), 2);
    assert!(back.collections.iter().all(|c| c.slug != SLUG));
    db.drop().await;

    // restore into an empty schema, then the generator makes the calendar again from the restored cards and dates
    let db2 = Db::new(true).await;
    let st = db2.store().restore_tree(&back).await.unwrap();
    assert!(st.people >= 3);
    let pool2 = admin::pool(&db2.dsn, 2).unwrap();
    reconcile(&pool2).await.unwrap();
    assert_eq!(hrefs(&db2, "bob").await, ["birthday-3.ics"]);
    assert_eq!(hrefs(&db2, "alice").await.len(), 5);
    db2.drop().await;
}

#[tokio::test]
async fn a_calendar_made_by_a_person_with_that_slug_is_left_alone_and_the_purge_removes_only_ours()
{
    if !ready() {
        return;
    }
    let db = Db::new(true).await;
    seed(&db).await;
    db.admin
        .batch_execute("INSERT INTO pim.calendar (owner_scope, slug, display_name, components) VALUES ('alice', 'special-dates', 'Mine', '{VEVENT}')")
        .await
        .unwrap();
    let pool = admin::pool(&db.dsn, 2).unwrap();
    let s = reconcile(&pool).await.unwrap();
    assert_eq!(s.put, 1, "only bob's calendar was written");
    assert!(hrefs(&db, "alice").await.is_empty());
    assert_eq!(
        purge(&pool).await.unwrap(),
        1,
        "bob's derived calendar is gone"
    );
    let mine: i64 = db.admin.query_one("SELECT count(*) FROM pim.calendar WHERE owner_scope = 'alice' AND slug = 'special-dates'", &[]).await.unwrap().get(0);
    assert_eq!(mine, 1);
    db.drop().await;
}
