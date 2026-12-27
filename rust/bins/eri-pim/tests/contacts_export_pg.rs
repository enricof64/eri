// SPDX-License-Identifier: MPL-2.0
//! The whole address book as files, against a real database. Invented people. Needs `ERI_PIM_TEST_DSN`.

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

async fn post(api: &Running, who: &[(&str, &str)], path: &str, b: Value) -> (u16, Value) {
    json_http(api.addr, "POST", path, who, Some(&b)).await
}

#[tokio::test(flavor = "multi_thread")]
async fn every_contact_is_in_both_files_and_only_confirmed_notes_leave() {
    need_pg!();
    let (db, api) = world().await;
    let (st, nova) = post(&api, &ALICE, "/v1/crm/contacts", json!({"first_name": "Nova", "last_name": "Lindqvist", "email": "nova@example.org", "phone": "+33 6 00 00 00 01", "birthdate": "1991-08-21", "user_id": "alice"})).await;
    assert_eq!(st, 200, "{nova}");
    let nova = nova["id"].as_i64().unwrap();
    let (st, luna) = post(
        &api,
        &ALICE,
        "/v1/crm/contacts",
        json!({"first_name": "Luna", "last_name": "Okoye", "user_id": "alice"}),
    )
    .await;
    assert_eq!(st, 200, "{luna}");
    let secret = eri_pim_core::facts::format_note(
        "f-1",
        "a private matter",
        &["sensibile".to_string()],
        "test",
        "2026-12-27",
        true,
    );
    for body in ["likes lemon tea".to_string(), secret] {
        let (st, n) = post(
            &api,
            &ALICE,
            "/v1/crm/notes",
            json!({"contact_id": nova, "body": body, "user_id": "alice"}),
        )
        .await;
        assert_eq!(st, 200, "{n}");
    }
    let (st, out) = json_http(
        api.addr,
        "GET",
        "/v1/crm/contacts-export?user_id=alice",
        &ALICE,
        None,
    )
    .await;
    assert_eq!(st, 200, "{out}");
    assert_eq!(out["count"], json!(2), "{out}");
    let (vcf, csv) = (out["vcf"].as_str().unwrap(), out["csv"].as_str().unwrap());
    assert_eq!(vcf.matches("BEGIN:VCARD").count(), 2, "{vcf}");
    for must in [
        "VERSION:4.0",
        "Nova",
        "nova@example.org",
        "+33 6 00 00 00 01",
        "BDAY:1991-08-21",
        "likes lemon tea",
    ] {
        assert!(vcf.contains(must), "{must} in {vcf}");
    }
    assert!(
        csv.contains("Nova Lindqvist") && csv.contains("likes lemon tea"),
        "{csv}"
    );
    for out_ in ["a private matter", "PHOTO"] {
        assert!(
            !vcf.contains(out_) && !csv.contains(out_),
            "{out_} must not leave"
        );
    }
    // another person's book is another file: bob has none of alice's contacts
    let (st, bob) = json_http(
        api.addr,
        "GET",
        "/v1/crm/contacts-export?user_id=bob",
        &BOB,
        None,
    )
    .await;
    assert_eq!(st, 200, "{bob}");
    assert_eq!(bob["count"], json!(0));
    // and cannot ask for alice's
    let (st, _) = json_http(
        api.addr,
        "GET",
        "/v1/crm/contacts-export?user_id=alice",
        &BOB,
        None,
    )
    .await;
    assert_eq!(st, 403);
    drop(api);
    db.drop().await;
}
