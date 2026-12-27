// SPDX-License-Identifier: MPL-2.0
//! The right to erasure and the export, against a real database (migrations 0033-0038 and the importer's tables). Invented data.
//! Needs `ERI_PIM_TEST_DSN`; without it every test is skipped.

mod common;
use common::*;
use eri_pim_core::mirror;
use eri_pim_server::mirror_writer;
use serde_json::{Value, json};

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

const ALICE: [(&str, &str); 2] = [("x-eri-person", "alice"), ("x-eri-via", "oidc")];
const SERVICE: [(&str, &str); 3] = [
    ("x-eri-person", "alice"),
    ("x-eri-actor-kind", "service"),
    ("x-eri-via", "service-token"),
];

struct W {
    db: Db,
    api: Running,
    dir: std::path::PathBuf,
    dora: i64,
    gino: i64,
}

async fn contact(api: &Running, scope: &str, first: &str) -> i64 {
    let hdr: [(&str, &str); 2] = [("x-eri-person", scope), ("x-eri-via", "oidc")];
    let (st, v) = json_http(
        api.addr,
        "POST",
        "/v1/crm/contacts",
        &hdr,
        Some(&json!({"first_name": first, "last_name": "Example", "phone": "+1 555 0101", "user_id": scope})),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    v["id"].as_i64().unwrap()
}

/// Rows in every table a person can own, for one person.
async fn seed(db: &Db, p: i64, scope: &str, tag: &str) {
    let a = &db.admin;
    a.execute(
        "INSERT INTO pim.person_note (person_id, body) VALUES ($1, $2)",
        &[&p, &format!("note about {tag}")],
    )
    .await
    .unwrap();
    let i: i64 = a.query_one("INSERT INTO pim.interaction (person_id, summary, happened_at) VALUES ($1, $2, '2026-12-01') RETURNING id", &[&p, &format!("met {tag}")]).await.unwrap().get(0);
    a.execute("INSERT INTO pim.commitment (person_id, interaction_id, text, direction) VALUES ($1, $2, 'send the book', 'owed_by_me')", &[&p, &i]).await.unwrap();
    a.execute("INSERT INTO pim.photo_link (person_id, provider_account, provider_person_id) VALUES ($1, 'acct', $2)", &[&p, &format!("pp-{tag}")]).await.unwrap();
    a.execute("INSERT INTO pim.special_date (person_id, label, on_date) VALUES ($1, 'name day', '2026-03-19')", &[&p]).await.unwrap();
    a.execute("INSERT INTO pim.reminder (person_id, title, initial_date) VALUES ($1, 'call', '2026-12-30')", &[&p]).await.unwrap();
    a.execute(
        "INSERT INTO pim.person_tag (person_id, tag) VALUES ($1, 'friend')",
        &[&p],
    )
    .await
    .unwrap();
    a.execute(
        "INSERT INTO pim.person_alias (person_id, alias, alias_norm) VALUES ($1, $2, $2)",
        &[&p, &format!("nick-{tag}")],
    )
    .await
    .unwrap();
    a.execute("INSERT INTO pim.interaction_day (person_id, day, kind, n) VALUES ($1, '2026-12-01', 'call', 1)", &[&p]).await.unwrap();
    a.execute(
        "INSERT INTO pim.device_token (person, name, token_hash) VALUES ($1, 'phone', $2)",
        &[&scope, &format!("hash-{tag}")],
    )
    .await
    .unwrap();
    // a photo on the card, a calendar event, the importer's traces
    let blob: i64 = a.query_one("INSERT INTO pim.photo_blob (media_type, data, sha256) VALUES ('image/png', $1, $2) RETURNING id", &[&vec![1u8, 2, 3], &format!("sha-{tag}")]).await.unwrap().get(0);
    a.execute(
        "UPDATE pim.card SET photo_blob_id = $2 WHERE person_id = $1",
        &[&p, &blob],
    )
    .await
    .unwrap();
    let cal: i64 = a
        .query_one(
            "SELECT id FROM pim.calendar WHERE owner_scope = $1 AND slug = 'calendar'",
            &[&scope],
        )
        .await
        .unwrap()
        .get(0);
    a.execute("INSERT INTO pim.cal_object (calendar_id, uid, href, raw, etag, component) VALUES ($1, $2, $3, $4, 'e', 'VEVENT')", &[&cal, &format!("ev-{tag}"), &format!("ev-{tag}.ics"), &b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n".to_vec()]).await.unwrap();
    let run: i64 = a
        .query_one(
            "INSERT INTO pim.import_run (source_id, mode) VALUES ('src', 'final') RETURNING id",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    a.execute("INSERT INTO pim.import_record (source_id, kind, record_key, coll_scope, target_ref, source_hash, target_hash, run_id) VALUES ('src', 'person', $1, NULL, $2, 'h', 'h', $3)", &[&format!("crm:{tag}"), &p.to_string(), &run]).await.unwrap();
    a.execute("INSERT INTO pim.import_undo (run_id, seq, kind, record_key, action, target_ref, after_hash, before_json) VALUES ($1, $2, 'person', $3, 'updated', $4, 'h', '{\"d\":\"old text\"}'::jsonb)", &[&run, &(p as i32), &format!("crm:{tag}"), &p.to_string()]).await.unwrap();
    a.execute("INSERT INTO pim.review_audit (scope, actor, action, selector, person_id, item_count) VALUES ($1, $1, 'note_confirm', 'person', $2, 1)", &[&scope, &p]).await.unwrap();
    a.execute("INSERT INTO pim.sched_inbox (person, uid, method, sender, raw) VALUES ($1, 'u', 'REQUEST', 'x@example.org', $2)", &[&scope, &b"raw".to_vec()]).await.unwrap();
}

async fn n(db: &Db, sql: &str) -> i64 {
    db.admin.query_one(sql, &[]).await.unwrap().get(0)
}

async fn world() -> W {
    let db = Db::new(true).await;
    let sql = std::fs::read_to_string(
        repo_root().join("packages/brain_core/db/migrations/0034_pim_import.sql"),
    )
    .unwrap();
    db.admin.batch_execute(&sql).await.unwrap();
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    store.provision_scope("bob").await.unwrap();
    db.admin
        .execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[])
        .await
        .unwrap();
    let dir =
        std::env::temp_dir().join(format!("eri-pim-erase-{}-{}", std::process::id(), db.name));
    let api = start(store, true, Some(dir.clone())).await;
    let dora = contact(&api, "alice", "Dora").await;
    let gino = contact(&api, "bob", "Gino").await;
    seed(&db, dora, "alice", "dora").await;
    seed(&db, gino, "bob", "gino").await;
    mirror_writer::sync_once(&api.app.store, &dir, &api.app.mirror, true)
        .await
        .unwrap();
    W {
        db,
        api,
        dir,
        dora,
        gino,
    }
}

async fn post(w: &W, path: &str, who: &[(&str, &str)], body: Value) -> (u16, Value) {
    json_http(w.api.addr, "POST", path, who, Some(&body)).await
}

async fn counts(w: &W) -> Vec<i64> {
    let mut v = Vec::new();
    for t in [
        "person",
        "person_note",
        "interaction",
        "commitment",
        "photo_link",
        "special_date",
        "reminder",
        "person_tag",
        "person_alias",
        "interaction_day",
        "card",
        "photo_blob",
        "cal_object",
        "device_token",
        "import_record",
        "import_undo",
        "sched_inbox",
        "addressbook",
        "calendar",
    ] {
        v.push(n(&w.db, &format!("SELECT count(*) FROM pim.{t}")).await);
    }
    v
}

#[tokio::test(flavor = "multi_thread")]
async fn a_dry_run_counts_and_changes_nothing() {
    need_pg!();
    let w = world().await;
    let before = counts(&w).await;
    let (st, v) = post(
        &w,
        "/v1/pim/admin/erase-scope",
        &SERVICE,
        json!({"scopes": ["alice"]}),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["dry_run"], json!(true));
    let c = &v["counts"];
    assert_eq!(
        (
            c["people"].as_i64(),
            c["notes"].as_i64(),
            c["commitments"].as_i64(),
            c["photo_links"].as_i64()
        ),
        (Some(1), Some(1), Some(1), Some(1)),
        "{v}"
    );
    assert_eq!(c["cards"].as_i64(), Some(1));
    assert_eq!(c["events"].as_i64(), Some(1));
    assert_eq!(c["device_tokens"].as_i64(), Some(1));
    assert_eq!(c["photo_blobs"].as_i64(), Some(1));
    assert_eq!(counts(&w).await, before, "a dry run must change nothing");
    assert!(w.dir.join("brain-data/alice.json").exists());
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_live_erase_removes_one_scope_everywhere_and_leaves_the_other() {
    need_pg!();
    let w = world().await;
    let (st, v) = post(
        &w,
        "/v1/pim/admin/erase-scope",
        &SERVICE,
        json!({"scopes": ["alice"], "dry_run": false}),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["mirror"], json!("written"));
    // alice has nothing, bob has all of his
    assert_eq!(
        n(
            &w.db,
            "SELECT count(*) FROM pim.person WHERE owner_scope = 'alice'"
        )
        .await,
        0
    );
    assert_eq!(
        n(
            &w.db,
            "SELECT count(*) FROM pim.addressbook WHERE owner_scope = 'alice'"
        )
        .await,
        0
    );
    assert_eq!(
        n(
            &w.db,
            "SELECT count(*) FROM pim.calendar WHERE owner_scope = 'alice'"
        )
        .await,
        0
    );
    assert_eq!(n(&w.db, "SELECT count(*) FROM pim.change_log WHERE collection_kind = 'addressbook' AND collection_id NOT IN (SELECT id FROM pim.addressbook)").await, 0);
    assert_eq!(
        n(
            &w.db,
            "SELECT count(*) FROM pim.import_undo WHERE before_json::text LIKE '%old text%'"
        )
        .await,
        1,
        "only bob's trace is left"
    );
    let b = (
        n(
            &w.db,
            "SELECT count(*) FROM pim.person WHERE owner_scope = 'bob'",
        )
        .await,
        n(&w.db, "SELECT count(*) FROM pim.person_note").await,
        n(&w.db, "SELECT count(*) FROM pim.card").await,
        n(&w.db, "SELECT count(*) FROM pim.photo_blob").await,
        n(&w.db, "SELECT count(*) FROM pim.cal_object").await,
        n(&w.db, "SELECT count(*) FROM pim.device_token").await,
    );
    assert_eq!(b, (1, 1, 1, 1, 1, 1));
    // the plain files of alice are gone, with their folders; bob's are there
    let files: Vec<String> = mirror::read_dir(&w.dir)
        .unwrap()
        .into_iter()
        .map(|f| f.path)
        .collect();
    assert!(files.iter().all(|f| !f.contains("alice")), "{files:?}");
    assert!(files.iter().any(|f| f.contains("bob")));
    assert!(!w.dir.join("addressbooks/alice").exists());
    // idempotent
    let (st, v) = post(
        &w,
        "/v1/pim/admin/erase-scope",
        &SERVICE,
        json!({"scopes": ["alice"], "dry_run": false}),
    )
    .await;
    assert_eq!((st, v["removed"].as_i64()), (200, Some(0)), "{v}");
    let _ = w.gino;
    let _ = w.dora;
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn only_the_service_may_erase_or_export() {
    need_pg!();
    let w = world().await;
    for path in ["/v1/pim/admin/erase-scope", "/v1/pim/admin/export-scope"] {
        let (st, _) = post(
            &w,
            path,
            &ALICE,
            json!({"scopes": ["alice"], "dry_run": false}),
        )
        .await;
        assert_eq!(st, 403, "{path}");
    }
    let (st, _) = post(
        &w,
        "/v1/pim/admin/erase-scope",
        &SERVICE,
        json!({"scopes": ["../x"]}),
    )
    .await;
    assert_eq!(st, 422);
    let (st, _) = post(
        &w,
        "/v1/pim/admin/erase-scope",
        &SERVICE,
        json!({"scopes": []}),
    )
    .await;
    assert_eq!(st, 422);
    assert_eq!(n(&w.db, "SELECT count(*) FROM pim.person").await, 2);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_export_is_complete_for_the_scope_and_holds_no_one_else() {
    need_pg!();
    let w = world().await;
    let (st, bytes) = http(
        w.api.addr,
        "POST",
        "/v1/pim/admin/export-scope",
        &SERVICE,
        Some(&json!({"scopes": ["alice"]})),
    )
    .await;
    assert_eq!(st, 200);
    let files = mirror::from_zip(&bytes).unwrap();
    let text = |f: &eri_pim_core::mirror::File| String::from_utf8_lossy(&f.bytes).to_string();
    let all: String = files.iter().map(text).collect::<Vec<_>>().join("\n");
    assert!(files.iter().any(|f| f.path == "brain-data/alice.json"));
    assert!(files.iter().any(|f| f.path.starts_with("addressbooks/alice/contacts/") && f.path.ends_with(".vcf")));
    assert!(files.iter().any(|f| f.path.starts_with("calendars/alice/")));
    for want in [
        "note about dora",
        "met dora",
        "send the book",
        "pp-dora",
        "name day",
        "BEGIN:VCARD",
        "Dora",
    ] {
        assert!(all.contains(want), "missing {want}");
    }
    for never in ["Gino", "gino", "hash-dora"] {
        assert!(!all.contains(never), "leaked {never}");
    }
    w.db.drop().await;
}
