// SPDX-License-Identifier: MPL-2.0
//! The service around the routes: the flag, the placeholder authorisation, the single-writer lock, the mirror writer and
//! its freshness check, the zip export and the rebuild. Needs `ERI_PIM_TEST_DSN` (see common.rs).

mod common;
use common::*;
use eri_pim_core::mirror;
use eri_pim_server::{admin, mirror_writer};
use serde_json::{Value, json};

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

fn tmp(name: &str) -> std::path::PathBuf {
    let p = std::env::temp_dir().join(format!("eri-pim-{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&p);
    p
}

#[tokio::test(flavor = "multi_thread")]
async fn the_flag_is_off_and_the_caller_is_checked() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    seed_golden(&db, &store).await;
    // flag off: every route but /health says so
    let off = start(store.clone(), false, None).await;
    let (s, b) = json_http(
        off.addr,
        "GET",
        "/v1/crm/contacts",
        &[("x-eri-person", "alice")],
        None,
    )
    .await;
    assert_eq!((s, b["detail"].clone()), (404, json!("pim.disabled")));
    assert_eq!(
        json_http(off.addr, "GET", "/health", &[], None).await.0,
        200
    );
    // flag on
    let on = start(store, true, None).await;
    // no caller: refused; another person's scope: refused; a service caller may act for the person
    assert_eq!(
        json_http(on.addr, "GET", "/v1/crm/contacts", &[], None)
            .await
            .0,
        403
    );
    assert_eq!(
        json_http(
            on.addr,
            "GET",
            "/v1/crm/contacts?user_id=alice",
            &[("x-eri-person", "bob")],
            None
        )
        .await
        .0,
        403
    );
    let (s, b) = json_http(
        on.addr,
        "GET",
        "/v1/crm/contacts?user_id=alice",
        &[("x-eri-person", "gateway"), ("x-eri-actor-kind", "service")],
        None,
    )
    .await;
    assert_eq!((s, b["total"].clone()), (200, json!(6)));
    // a person without a book has no contacts service
    assert_eq!(
        json_http(
            on.addr,
            "GET",
            "/v1/crm/contacts",
            &[("x-eri-person", "carol")],
            None
        )
        .await
        .0,
        503
    );
    // the DAV placeholder is not wired to the store
    let dav = axum_dav().await;
    assert_eq!(
        json_http(dav, "GET", "/dav/", &[], None).await,
        (501, json!({"detail": "pim.dav_not_built"}))
    );
    db.drop().await;
}

async fn axum_dav() -> std::net::SocketAddr {
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let a = l.local_addr().unwrap();
    tokio::spawn(async move {
        let _ = axum::serve(l, eri_pim_server::dav_placeholder()).await;
    });
    a
}

#[tokio::test(flavor = "multi_thread")]
async fn only_one_writer_at_a_time() {
    need_pg!();
    let db = Db::new(true).await;
    let first = admin::take_writer_lock(&db.dsn)
        .await
        .expect("the first writer gets the lock");
    assert!(first.alive().await);
    let second = admin::take_writer_lock(&db.dsn).await;
    assert!(
        second.err().is_some_and(|e| e.contains("another eri-pim")),
        "a second writer must be refused"
    );
    drop(first);
    // the lock goes with the connection
    tokio::time::sleep(std::time::Duration::from_millis(300)).await;
    assert!(admin::take_writer_lock(&db.dsn).await.is_ok());
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_mirror_follows_the_database_and_says_when_it_does_not() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    seed_golden(&db, &store).await;
    let dir = tmp("mirror");
    let run = start_with_lag(store.clone(), true, Some(dir.clone()), 1.0).await;
    let alice = [("x-eri-person", "alice")];

    // nothing written yet: the files are behind (never exported) and, past the limit, the health is red
    tokio::time::sleep(std::time::Duration::from_millis(1300)).await;
    let (s, b) = json_http(run.addr, "GET", "/health", &[], None).await;
    assert_eq!(s, 503, "{b}");
    assert_eq!(b["status"], "degraded");
    assert!(b["export"]["pending"].as_i64().unwrap() >= 2);

    // the writer catches up: files exist, health is green, lag is zero
    assert!(
        mirror_writer::sync_once(&store, &dir, &run.app.mirror, true)
            .await
            .unwrap()
    );
    let (s, b) = json_http(run.addr, "GET", "/health", &[], None).await;
    assert_eq!(
        (
            s,
            b["export"]["pending"].clone(),
            b["export"]["lag_seconds"].clone()
        ),
        (200, json!(0), json!(0.0)),
        "{b}"
    );
    assert!(b["export"]["last_success_seconds_ago"].as_f64().is_some());
    let files = mirror::read_dir(&dir).unwrap();
    assert!(
        files
            .iter()
            .any(|f| f.path == "addressbooks/alice/contacts/manifest.json")
    );
    assert!(files.iter().any(|f| f.path == "brain-data/alice.json"));
    // nothing changed: the next pass writes nothing
    assert!(
        !mirror_writer::sync_once(&store, &dir, &run.app.mirror, false)
            .await
            .unwrap()
    );

    // a card write moves the sync token and lands in the files
    let (s, c) = json_http(run.addr, "POST", "/v1/crm/contacts", &alice, Some(&json!({"first_name": "Gina", "last_name": "Rosa", "phone": "+1 555 0100", "user_id": "alice"}))).await;
    assert_eq!((s, c["id"].clone()), (200, json!(7)));
    let (_, b) = json_http(run.addr, "GET", "/health", &[], None).await;
    assert!(b["export"]["pending"].as_i64().unwrap() >= 1, "{b}");
    assert!(
        mirror_writer::sync_once(&store, &dir, &run.app.mirror, false)
            .await
            .unwrap()
    );
    let all =
        String::from_utf8(std::fs::read(dir.join("addressbooks/alice/contacts/_all.vcf")).unwrap())
            .unwrap();
    assert!(all.contains("Gina") && all.contains("+1 555 0100"));
    // a Brain-data write (a note) is mirrored too, and a note never reaches a card
    let (s, _) = json_http(
        run.addr,
        "POST",
        "/v1/crm/notes",
        &alice,
        Some(&json!({"contact_id": 7, "body": "Allergic to nuts", "user_id": "alice"})),
    )
    .await;
    assert_eq!(s, 200);
    assert!(
        mirror_writer::sync_once(&store, &dir, &run.app.mirror, false)
            .await
            .unwrap()
    );
    let brain = std::fs::read_to_string(dir.join("brain-data/alice.json")).unwrap();
    assert!(brain.contains("Allergic to nuts"));
    assert!(
        !std::fs::read_to_string(dir.join("addressbooks/alice/contacts/_all.vcf"))
            .unwrap()
            .contains("Allergic")
    );
    let (s, b) = json_http(run.addr, "GET", "/health", &[], None).await;
    assert_eq!((s, b["export"]["pending"].clone()), (200, json!(0)), "{b}");
    // the dashboard of the files: every file is current, so a rebuild from them equals the database
    let tree_db = store.load_tree("t").await.unwrap();
    let (tree_files, rep) = mirror::rebuild(&mirror::read_dir(&dir).unwrap(), false).unwrap();
    assert_eq!(
        rep,
        mirror::Report {
            restored: tree_db.collections.iter().map(|c| c.items.len()).sum(),
            ..Default::default()
        }
    );
    assert_eq!(tree_files.collections, tree_db.collections);
    assert_eq!(tree_files.brain_data, tree_db.brain_data);
    let _ = std::fs::remove_dir_all(&dir);
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn export_zip_then_rebuild_in_an_empty_database_gives_back_everything() {
    need_pg!();
    let a = Db::new(true).await;
    let store_a = a.store();
    seed_golden(&a, &store_a).await;
    let run = start(store_a.clone(), true, None).await;

    // the endpoint: service callers only
    assert_eq!(
        json_http(
            run.addr,
            "GET",
            "/v1/pim/export.zip",
            &[("x-eri-person", "alice")],
            None
        )
        .await
        .0,
        403
    );
    let (s, zip) = http(
        run.addr,
        "GET",
        "/v1/pim/export.zip",
        &[("x-eri-person", "gateway"), ("x-eri-actor-kind", "service")],
        None,
    )
    .await;
    assert_eq!(s, 200);
    let files = mirror::from_zip(&zip).unwrap();
    assert!(files.iter().any(|f| f.path == "README.txt"));

    // a fresh, empty database with the same schema
    let b = Db::new(true).await;
    let store_b = b.store();
    let dry = admin::rebuild(&store_b, &files, false, true).await.unwrap();
    assert!(!dry.needs_attention && dry.items == 6);
    assert_eq!(
        store_b
            .load_tree("t")
            .await
            .unwrap()
            .collections
            .iter()
            .map(|c| c.items.len())
            .sum::<usize>(),
        0,
        "a dry run writes nothing"
    );
    let out = admin::rebuild(&store_b, &files, false, false)
        .await
        .unwrap();
    assert_eq!(
        (out.people, out.collections, out.items, out.needs_attention),
        (6, 2, 6, false),
        "{:?}",
        out.report_lines
    );
    let (ta, tb) = (
        store_a.load_tree("t").await.unwrap(),
        store_b.load_tree("t").await.unwrap(),
    );
    assert_eq!(ta.collections, tb.collections, "cards, shares, tokens");
    assert_eq!(
        ta.brain_data, tb.brain_data,
        "notes, interactions, reminders, tags, relationships"
    );
    // identities were moved above the maximum: the next ids do not reuse a restored one
    db_assert_next_id(&b, "person_note", 15).await;
    // a restore never merges into data
    assert!(
        admin::rebuild(&store_b, &files, false, false)
            .await
            .is_err()
    );

    // damage is listed file by file and flagged, and the rest is still restored
    let c = Db::new(true).await;
    let mut damaged = files.clone();
    let i = damaged
        .iter()
        .position(|f| {
            f.path.starts_with("addressbooks/alice/contacts/urn")
                && f.path.ends_with(".vcf")
                && !f.path.contains("_all")
        })
        .unwrap();
    damaged[i].bytes = String::from_utf8(damaged[i].bytes.clone())
        .unwrap()
        .replace("END:VCARD", "X-EDITED:1\r\nEND:VCARD")
        .into_bytes();
    let out = admin::rebuild(&c.store(), &damaged, false, false)
        .await
        .unwrap();
    assert!(
        out.needs_attention && out.items == 5,
        "{:?}",
        out.report_lines
    );
    assert!(
        out.report_lines
            .iter()
            .any(|l| l.contains("edited") && l.contains(&damaged[i].path)),
        "{:?}",
        out.report_lines
    );
    for d in [a, b, c] {
        d.drop().await;
    }
}

async fn db_assert_next_id(db: &Db, table: &str, expect: i64) {
    let r = db
        .admin
        .query_one(
            &format!("SELECT nextval(pg_get_serial_sequence('pim.{table}', 'id'))"),
            &[],
        )
        .await
        .unwrap();
    assert_eq!(r.get::<_, i64>(0), expect);
}

#[tokio::test(flavor = "multi_thread")]
async fn the_service_refuses_a_database_without_the_migration() {
    need_pg!();
    let db = Db::new(false).await;
    db.admin
        .batch_execute("CREATE TABLE schema_migrations (version text PRIMARY KEY)")
        .await
        .unwrap();
    let err = db.store().check_schema().await.unwrap_err().to_string();
    assert!(err.contains("0033_pim_schema"), "{err}");
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_note_to_review_is_withheld_like_a_sensitive_one() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    seed_golden(&db, &store).await;
    let run = start(store, true, None).await;
    db.admin.execute("INSERT INTO pim.person_note (person_id, body, sensitivity) VALUES (3, 'Imported, no marker', 'to_review')", &[]).await.unwrap();
    let alice = [("x-eri-person", "alice")];
    let notes = |v: &Value| {
        v["notes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|n| n["body"].as_str().unwrap().to_string())
            .collect::<Vec<_>>()
    };
    // not by default, not for a work space, yes for the person who asks in the personal space
    let (_, d) = json_http(run.addr, "GET", "/v1/crm/contacts/3", &alice, None).await;
    assert!(notes(&d).is_empty());
    let (_, d) = json_http(
        run.addr,
        "GET",
        "/v1/crm/contacts/3?include_sensitive=true",
        &[("x-eri-person", "alice"), ("x-eri-space", "work")],
        None,
    )
    .await;
    assert!(notes(&d).is_empty());
    let (_, d) = json_http(
        run.addr,
        "GET",
        "/v1/crm/contacts/3?include_sensitive=true",
        &alice,
        None,
    )
    .await;
    assert_eq!(notes(&d), vec!["Imported, no marker".to_string()]);
    let id = d["notes"][0]["id"].as_i64().unwrap();
    // editing needs the same right, and an edit does not review it
    let edit = json!({"text": "Reviewed text", "user_id": "alice"});
    let (s, _) = json_http(
        run.addr,
        "PATCH",
        &format!("/v1/crm/notes/{id}"),
        &[("x-eri-person", "alice"), ("x-eri-space", "work")],
        Some(&edit),
    )
    .await;
    assert_eq!(s, 403);
    let (s, _) = json_http(
        run.addr,
        "PATCH",
        &format!("/v1/crm/notes/{id}"),
        &alice,
        Some(&edit),
    )
    .await;
    assert_eq!(s, 200);
    let r = db
        .admin
        .query_one(
            "SELECT sensitivity FROM pim.person_note WHERE id = $1",
            &[&id],
        )
        .await
        .unwrap();
    assert_eq!(r.get::<_, String>(0), "to_review");
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_export_beside_a_running_service_is_one_consistent_snapshot() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    seed_golden(&db, &store).await;
    // a lock held by "the service" does not stop the read-only export, and writes during it never tear the tree
    let _held = admin::take_writer_lock(&db.dsn).await.unwrap();
    let run = start(store.clone(), true, None).await;
    let alice = [("x-eri-person", "alice")];
    let writer = {
        let addr = run.addr;
        tokio::spawn(async move {
            for i in 0..15 {
                let b = json!({"first_name": format!("Temp{i}"), "user_id": "alice"});
                json_http(
                    addr,
                    "POST",
                    "/v1/crm/contacts",
                    &[("x-eri-person", "alice")],
                    Some(&b),
                )
                .await;
            }
        })
    };
    for _ in 0..15 {
        let t = store.load_tree("t").await.unwrap();
        let ids: std::collections::BTreeSet<i64> = t
            .brain_data
            .iter()
            .flat_map(|b| b.persons.iter().map(|p| p.id))
            .collect();
        for c in &t.collections {
            for it in &c.items {
                assert!(
                    it.person_id.is_none_or(|p| ids.contains(&p)),
                    "a card points at a person that is not in the same snapshot"
                );
            }
        }
    }
    writer.await.unwrap();
    let _ = alice;
    db.drop().await;
}
