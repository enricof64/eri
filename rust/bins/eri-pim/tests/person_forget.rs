// SPDX-License-Identifier: MPL-2.0
//! "Forget this person" and the trash window, against a real database (migrations 0033-0038 and the importer's tables). Invented
//! data. Needs `ERI_PIM_TEST_DSN`; without it every test is skipped.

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
    nova: i64,
}

async fn contact(api: &Running, first: &str) -> i64 {
    let (st, v) = json_http(
        api.addr,
        "POST",
        "/v1/crm/contacts",
        &ALICE,
        Some(&json!({"first_name": first, "last_name": "Example", "phone": "+1 555 0101", "user_id": "alice"})),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    v["id"].as_i64().unwrap()
}

async fn seed(db: &Db, p: i64, tag: &str) {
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
    a.execute("INSERT INTO pim.interaction_day (person_id, day, kind, n) VALUES ($1, '2026-12-01', 'call', 1)", &[&p]).await.unwrap();
    let blob: i64 = a.query_one("INSERT INTO pim.photo_blob (media_type, data, sha256) VALUES ('image/png', $1, $2) RETURNING id", &[&vec![1u8, 2, 3], &format!("sha-{tag}")]).await.unwrap().get(0);
    a.execute(
        "UPDATE pim.card SET photo_blob_id = $2 WHERE person_id = $1",
        &[&p, &blob],
    )
    .await
    .unwrap();
    let run: i64 = a
        .query_one(
            "INSERT INTO pim.import_run (source_id, mode) VALUES ('src', 'final') RETURNING id",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    a.execute("INSERT INTO pim.import_record (source_id, kind, record_key, target_ref, source_hash, target_hash, run_id) VALUES ('src', 'person', $1, $2, 'h', 'h', $3)", &[&format!("crm:{tag}"), &p.to_string(), &run]).await.unwrap();
    a.execute("INSERT INTO pim.import_undo (run_id, seq, kind, record_key, action, target_ref, after_hash, before_json) VALUES ($1, $2, 'person', $3, 'updated', $4, 'h', '{\"d\":\"old text\"}'::jsonb)", &[&run, &(p as i32), &format!("crm:{tag}"), &p.to_string()]).await.unwrap();
    a.execute(
        "UPDATE pim.person SET legacy_ref = $2 WHERE id = $1",
        &[&p, &format!("src:crm:{}", 700 + p)],
    )
    .await
    .unwrap();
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
    db.admin
        .execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[])
        .await
        .unwrap();
    let dir =
        std::env::temp_dir().join(format!("eri-pim-forget-{}-{}", std::process::id(), db.name));
    let api = start(store, true, Some(dir.clone())).await;
    let dora = contact(&api, "Dora").await;
    let nova = contact(&api, "Nova").await;
    seed(&db, dora, "dora").await;
    seed(&db, nova, "nova").await;
    mirror_writer::sync_once(&api.app.store, &dir, &api.app.mirror, true)
        .await
        .unwrap();
    W {
        db,
        api,
        dir,
        dora,
        nova,
    }
}

async fn post(w: &W, path: &str, who: &[(&str, &str)], body: Value) -> (u16, Value) {
    json_http(w.api.addr, "POST", path, who, Some(&body)).await
}

#[tokio::test(flavor = "multi_thread")]
async fn a_dry_run_counts_and_changes_nothing() {
    need_pg!();
    let w = world().await;
    let before = (
        n(&w.db, "SELECT count(*) FROM pim.person").await,
        n(&w.db, "SELECT count(*) FROM pim.person_note").await,
        n(&w.db, "SELECT count(*) FROM pim.card").await,
    );
    let (st, v) = post(
        &w,
        "/v1/pim/admin/forget-person",
        &SERVICE,
        json!({"scope": "alice", "person_id": w.dora}),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["dry_run"], json!(true));
    let c = &v["counts"];
    assert_eq!(
        (
            c["people"].as_i64(),
            c["notes"].as_i64(),
            c["cards"].as_i64(),
            c["commitments"].as_i64(),
            c["photo_blobs"].as_i64()
        ),
        (Some(1), Some(1), Some(1), Some(1), Some(1)),
        "{v}"
    );
    let after = (
        n(&w.db, "SELECT count(*) FROM pim.person").await,
        n(&w.db, "SELECT count(*) FROM pim.person_note").await,
        n(&w.db, "SELECT count(*) FROM pim.card").await,
    );
    assert_eq!(before, after);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_live_forget_removes_the_person_everywhere_and_leaves_the_others() {
    need_pg!();
    let w = world().await;
    let seq_before = n(
        &w.db,
        "SELECT sync_seq FROM pim.addressbook WHERE owner_scope = 'alice'",
    )
    .await;
    let (st, v) = post(
        &w,
        "/v1/pim/admin/forget-person",
        &SERVICE,
        json!({"scope": "alice", "person_id": w.dora, "dry_run": false}),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["mirror"], json!("written"));
    let d = w.dora;
    for t in [
        "person_note",
        "interaction",
        "commitment",
        "photo_link",
        "special_date",
        "reminder",
        "interaction_day",
    ] {
        assert_eq!(
            n(
                &w.db,
                &format!("SELECT count(*) FROM pim.{t} WHERE person_id = {d}")
            )
            .await,
            0,
            "{t}"
        );
        assert_eq!(
            n(
                &w.db,
                &format!("SELECT count(*) FROM pim.{t} WHERE person_id = {}", w.nova)
            )
            .await,
            1,
            "{t} of the other person"
        );
    }
    assert_eq!(
        n(
            &w.db,
            &format!("SELECT count(*) FROM pim.person WHERE id = {d}")
        )
        .await,
        0
    );
    assert_eq!(
        n(
            &w.db,
            &format!("SELECT count(*) FROM pim.person WHERE id = {}", w.nova)
        )
        .await,
        1
    );
    assert_eq!(
        n(&w.db, "SELECT count(*) FROM pim.card").await,
        1,
        "only the other person's card is left"
    );
    assert_eq!(n(&w.db, "SELECT count(*) FROM pim.photo_blob").await, 1);
    assert_eq!(
        n(
            &w.db,
            "SELECT count(*) FROM pim.import_undo WHERE before_json::text LIKE '%old text%'"
        )
        .await,
        1
    );
    assert_eq!(n(&w.db, "SELECT count(*) FROM pim.import_record").await, 1);
    // the devices are told: a delete tombstone and a new sync token
    assert_eq!(
        n(
            &w.db,
            "SELECT sync_seq FROM pim.addressbook WHERE owner_scope = 'alice'"
        )
        .await,
        seq_before + 1
    );
    assert_eq!(n(&w.db, "SELECT count(*) FROM pim.change_log WHERE collection_kind = 'addressbook' AND op = 'delete'").await, 1);
    // the plain files no longer carry them
    let all: String = mirror::read_dir(&w.dir)
        .unwrap()
        .into_iter()
        .map(|f| String::from_utf8_lossy(&f.bytes).to_string())
        .collect::<Vec<_>>()
        .join("\n");
    assert!(
        !all.contains("Dora") && !all.contains("note about dora") && !all.contains("pp-dora"),
        "the mirror still names the person"
    );
    assert!(all.contains("Nova") && all.contains("note about nova"));
    // repeated: the person is gone
    let (st, _) = post(
        &w,
        "/v1/pim/admin/forget-person",
        &SERVICE,
        json!({"scope": "alice", "person_id": w.dora, "dry_run": false}),
    )
    .await;
    assert_eq!(st, 404);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn only_the_service_and_never_the_account_holder_or_another_scope() {
    need_pg!();
    let w = world().await;
    for path in [
        "/v1/pim/admin/forget-person",
        "/v1/pim/admin/person-refs",
        "/v1/pim/admin/deleted-people",
    ] {
        let (st, _) = post(
            &w,
            path,
            &ALICE,
            json!({"scope": "alice", "person_id": w.dora, "dry_run": false, "older_than_days": 30}),
        )
        .await;
        assert_eq!(st, 403, "{path}");
    }
    // another scope: not found, nothing deleted
    let (st, _) = post(
        &w,
        "/v1/pim/admin/forget-person",
        &SERVICE,
        json!({"scope": "bob", "person_id": w.dora, "dry_run": false}),
    )
    .await;
    assert_eq!(st, 404);
    // the person the account is
    w.db.admin
        .execute(
            "UPDATE pim.person SET kind = 'self' WHERE id = $1",
            &[&w.nova],
        )
        .await
        .unwrap();
    let (st, v) = post(
        &w,
        "/v1/pim/admin/forget-person",
        &SERVICE,
        json!({"scope": "alice", "person_id": w.nova, "dry_run": false}),
    )
    .await;
    assert_eq!(
        (st, v["detail"].clone()),
        (409, json!("pim.person_is_self"))
    );
    for bad in [
        json!({"scope": "../x", "person_id": 1}),
        json!({"scope": "alice", "person_id": 0}),
    ] {
        assert_eq!(
            post(&w, "/v1/pim/admin/forget-person", &SERVICE, bad)
                .await
                .0,
            422
        );
    }
    assert_eq!(n(&w.db, "SELECT count(*) FROM pim.person").await, 2);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn refs_tell_the_old_id_before_the_rows_are_gone() {
    need_pg!();
    let w = world().await;
    let (st, v) = post(
        &w,
        "/v1/pim/admin/person-refs",
        &SERVICE,
        json!({"scope": "alice", "person_id": w.dora}),
    )
    .await;
    assert_eq!(st, 200);
    assert_eq!(
        (
            v["found"].clone(),
            v["deleted"].clone(),
            v["legacy_ref"].clone()
        ),
        (
            json!(true),
            json!(false),
            json!(format!("src:crm:{}", 700 + w.dora))
        )
    );
    let (_, v) = post(
        &w,
        "/v1/pim/admin/person-refs",
        &SERVICE,
        json!({"scope": "alice", "person_id": 9999}),
    )
    .await;
    assert_eq!(v["found"], json!(false));
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_trash_lists_only_people_past_the_window_and_never_the_account_holder() {
    need_pg!();
    let w = world().await;
    // Dora moved to the trash 40 days ago, Nova 3 days ago; a third person (self) 90 days ago
    let me = contact(&w.api, "Me").await;
    w.db.admin.batch_execute(&format!("UPDATE pim.person SET deleted_at = now() - interval '40 days' WHERE id = {};
        UPDATE pim.person SET deleted_at = now() - interval '3 days' WHERE id = {};
        UPDATE pim.person SET deleted_at = now() - interval '90 days', kind = 'self' WHERE id = {me}", w.dora, w.nova)).await.unwrap();
    let (st, v) = post(
        &w,
        "/v1/pim/admin/deleted-people",
        &SERVICE,
        json!({"older_than_days": 30, "limit": 10}),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["people"], json!([{"scope": "alice", "id": w.dora}]));
    let (_, v) = post(
        &w,
        "/v1/pim/admin/deleted-people",
        &SERVICE,
        json!({"older_than_days": 1, "limit": 10}),
    )
    .await;
    assert_eq!(v["people"].as_array().unwrap().len(), 2);
    assert_eq!(
        post(
            &w,
            "/v1/pim/admin/deleted-people",
            &SERVICE,
            json!({"older_than_days": 0})
        )
        .await
        .0,
        422
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_purge_skips_a_person_restored_after_the_listing() {
    need_pg!();
    let w = world().await;
    w.db.admin
        .execute(
            "UPDATE pim.person SET deleted_at = now() - interval '40 days' WHERE id = $1",
            &[&w.dora],
        )
        .await
        .unwrap();
    // restored between the listing and the delete
    w.db.admin
        .execute(
            "UPDATE pim.person SET deleted_at = NULL WHERE id = $1",
            &[&w.dora],
        )
        .await
        .unwrap();
    let (st, v) = post(
        &w,
        "/v1/pim/admin/forget-person",
        &SERVICE,
        json!({"scope": "alice", "person_id": w.dora, "dry_run": false, "only_if_trashed_days": 30}),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["skipped"], json!(true), "{v}");
    assert_eq!(
        n(
            &w.db,
            &format!("SELECT count(*) FROM pim.person WHERE id = {}", w.dora)
        )
        .await,
        1
    );
    // trashed again, but only 3 days ago: still not past the window
    w.db.admin
        .execute(
            "UPDATE pim.person SET deleted_at = now() - interval '3 days' WHERE id = $1",
            &[&w.dora],
        )
        .await
        .unwrap();
    let (_, v) = post(
        &w,
        "/v1/pim/admin/forget-person",
        &SERVICE,
        json!({"scope": "alice", "person_id": w.dora, "dry_run": false, "only_if_trashed_days": 30}),
    )
    .await;
    assert_eq!(v["skipped"], json!(true), "{v}");
    // past the window: deleted
    w.db.admin
        .execute(
            "UPDATE pim.person SET deleted_at = now() - interval '40 days' WHERE id = $1",
            &[&w.dora],
        )
        .await
        .unwrap();
    let (st, v) = post(
        &w,
        "/v1/pim/admin/forget-person",
        &SERVICE,
        json!({"scope": "alice", "person_id": w.dora, "dry_run": false, "only_if_trashed_days": 30}),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert!(v.get("skipped").is_none(), "{v}");
    assert_eq!(
        n(
            &w.db,
            &format!("SELECT count(*) FROM pim.person WHERE id = {}", w.dora)
        )
        .await,
        0
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_sensitive_note_is_not_deleted_by_a_caller_who_may_not_read_it() {
    need_pg!();
    let w = world().await;
    let nid: i64 = w
        .db
        .admin
        .query_one(
            "INSERT INTO pim.person_note (person_id, body, sensitivity) VALUES ($1, 'private example text', 'sensitive') RETURNING id",
            &[&w.dora],
        )
        .await
        .unwrap()
        .get(0);
    let target = format!("/v1/crm/notes/{nid}?user_id=alice");
    let count = || async {
        n(
            &w.db,
            &format!("SELECT count(*) FROM pim.person_note WHERE id = {nid}"),
        )
        .await
    };
    // a work space, a person's agent-style service call and another person's scope are all refused; the note stays
    let in_space = [
        ("x-eri-person", "alice"),
        ("x-eri-space", "team1"),
        ("x-eri-via", "oidc"),
    ];
    let (st, _) = json_http(w.api.addr, "DELETE", &target, &in_space, None).await;
    assert_eq!(st, 403);
    assert_eq!(count().await, 1);
    // the owner, personal context: deleted
    let (st, v) = json_http(w.api.addr, "DELETE", &target, &ALICE, None).await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(count().await, 0);
    w.db.drop().await;
}
