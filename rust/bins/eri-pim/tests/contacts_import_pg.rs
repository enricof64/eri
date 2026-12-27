// SPDX-License-Identifier: MPL-2.0
//! A vCard file into the address book, against a real database: preview first, duplicates shown not merged, nothing written until
//! `apply`, a second run adds nothing. Invented people. Needs `ERI_PIM_TEST_DSN`.

mod common;
use common::*;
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
const BOB: [(&str, &str); 2] = [("x-eri-person", "bob"), ("x-eri-via", "oidc")];

const FILE: &str = "BEGIN:VCARD\r\nVERSION:3.0\r\nN:Okoye;Luna;;;\r\nFN:Luna Okoye\r\nTEL;TYPE=CELL:+33 6 00 00 00 11\r\nPHOTO;ENCODING=b;TYPE=JPEG:AAAA\r\nEND:VCARD\r\n\
BEGIN:VCARD\r\nVERSION:4.0\r\nFN:Kai Ito\r\nEMAIL:kai@example.org\r\nEND:VCARD\r\n\
BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Nova Lindqvist\r\nEMAIL:Nova@Example.org\r\nEND:VCARD\r\n\
BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Kai Ito (again)\r\nEMAIL:kai@example.org\r\nEND:VCARD\r\n\
BEGIN:VCARD\r\nVERSION:2.1\r\nFN:Old Format\r\nEND:VCARD\r\n";

async fn world() -> (Db, Running) {
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    store.provision_scope("bob").await.unwrap();
    db.admin
        .execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[])
        .await
        .unwrap();
    let api = start(store, true, None).await;
    (db, api)
}

async fn people(db: &Db) -> i64 {
    db.admin
        .query_one(
            "SELECT count(*) FROM pim.person WHERE deleted_at IS NULL",
            &[],
        )
        .await
        .unwrap()
        .get(0)
}

async fn import(api: &Running, who: &[(&str, &str)], apply: Option<bool>) -> (u16, Value) {
    let mut b = json!({"user_id": "alice", "vcf": FILE});
    if let Some(a) = apply {
        b["apply"] = json!(a);
    }
    json_http(api.addr, "POST", "/v1/crm/contacts-import", who, Some(&b)).await
}

#[tokio::test(flavor = "multi_thread")]
async fn the_preview_writes_nothing_and_apply_adds_only_the_new_ones_once() {
    need_pg!();
    let (db, api) = world().await;
    // Nova is already in the book (same email, another case)
    let (st, v) = json_http(api.addr, "POST", "/v1/crm/contacts", &ALICE, Some(&json!({"first_name": "Nova", "last_name": "Lindqvist", "email": "nova@example.org", "user_id": "alice"}))).await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(people(&db).await, 1);

    // the preview (the default) counts and writes nothing
    let (st, p) = import(&api, &ALICE, None).await;
    assert_eq!(st, 200, "{p}");
    assert_eq!(p["dry_run"], json!(true));
    assert_eq!(
        (
            p["total"].as_u64(),
            p["new"].as_u64(),
            p["duplicates"].as_u64(),
            p["repeats_in_file"].as_u64(),
            p["invalid"].as_u64()
        ),
        (Some(5), Some(2), Some(1), Some(1), Some(1)),
        "{p}"
    );
    let dup = p["preview"]
        .as_array()
        .unwrap()
        .iter()
        .find(|r| r["status"] == "duplicate")
        .unwrap();
    assert_eq!(dup["by"], json!("email"));
    assert_eq!(dup["matches"]["name"], json!("Nova Lindqvist"));
    assert_eq!(people(&db).await, 1, "a preview never writes");
    let (_, p2) = import(&api, &ALICE, Some(false)).await;
    assert_eq!(p2["created"], json!(0));

    // apply: only Luna and Kai come in, without the picture
    let (st, a) = import(&api, &ALICE, Some(true)).await;
    assert_eq!(st, 200, "{a}");
    assert_eq!(
        (
            a["dry_run"].clone(),
            a["created"].clone(),
            a["failed"].clone()
        ),
        (json!(false), json!(2), json!(0))
    );
    assert_eq!(people(&db).await, 3);
    let named: i64 = db
        .admin
        .query_one(
            "SELECT count(*) FROM pim.card WHERE convert_from(raw, 'UTF8') ~ 'FN:(Luna Okoye|Kai Ito)'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(named, 2);
    let raw: i64 = db
        .admin
        .query_one(
            "SELECT count(*) FROM pim.card WHERE convert_from(raw, 'UTF8') LIKE '%PHOTO%'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(raw, 0);

    // the same file again adds nothing
    let (_, again) = import(&api, &ALICE, Some(true)).await;
    assert_eq!(
        (again["created"].clone(), again["new"].clone()),
        (json!(0), json!(0)),
        "{again}"
    );
    assert_eq!(people(&db).await, 3);
    drop(api);
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn only_the_persons_own_book_and_a_sane_request() {
    need_pg!();
    let (db, api) = world().await;
    let (st, _) = import(&api, &BOB, Some(true)).await;
    assert_eq!(st, 403, "bob cannot write into alice's book");
    assert_eq!(people(&db).await, 0);
    let (st, _) = json_http(
        api.addr,
        "POST",
        "/v1/crm/contacts-import",
        &ALICE,
        Some(&json!({"user_id": "alice", "vcf": "   "})),
    )
    .await;
    assert_eq!(st, 422);
    let (st, p) = json_http(
        api.addr,
        "POST",
        "/v1/crm/contacts-import",
        &ALICE,
        Some(&json!({"user_id": "alice", "vcf": "not a vcard at all"})),
    )
    .await;
    assert_eq!(
        (st, p["total"].clone(), p["created"].clone()),
        (200, json!(0), json!(0))
    );
    drop(api);
    db.drop().await;
}
