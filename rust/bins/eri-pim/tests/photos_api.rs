// SPDX-License-Identifier: MPL-2.0
//! Phase C4: the link to a person of the photo service and the days of photos together, against a real database (migrations
//! 0033-0036). Invented names and ids. Needs `ERI_PIM_TEST_DSN`.

mod common;
use common::*;
use eri_pim_core::mirror;
use serde_json::{Value, json};
use std::sync::atomic::Ordering;

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

const PERSON: [(&str, &str); 2] = [("x-eri-person", "alice"), ("x-eri-via", "oidc")];
const AGENT: [(&str, &str); 2] = [("x-eri-person", "alice"), ("x-eri-via", "mcp-token")];
const SPACE: [(&str, &str); 3] = [
    ("x-eri-person", "alice"),
    ("x-eri-via", "oidc"),
    ("x-eri-space", "work1"),
];
const PP: &str = "7a1e0c52-3b4d-4f0a-9c11-0123456789ab";

struct W {
    db: Db,
    api: Running,
    dora: i64,
    gino: i64,
}

async fn contact(api: &Running, first: &str) -> i64 {
    let (st, v) = json_http(
        api.addr,
        "POST",
        "/v1/crm/contacts",
        &PERSON,
        Some(&json!({"first_name": first, "last_name": "Example", "user_id": "alice"})),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    v["id"].as_i64().unwrap()
}

async fn set_flag(db: &Db, key: &str, on: bool) {
    db.admin
        .execute(
            "INSERT INTO brain_settings (key, value) VALUES ($1, jsonb_build_object('enabled', $2::boolean))
             ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            &[&key, &on],
        )
        .await
        .unwrap();
}

async fn world(on: bool) -> W {
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    store.provision_scope("bob").await.unwrap();
    db.admin
        .execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[])
        .await
        .unwrap();
    if on {
        set_flag(&db, "pim.photos", true).await;
        set_flag(&db, "pim.interactions", true).await;
    }
    let api = start(store, true, None).await;
    let dora = contact(&api, "Dora").await;
    let gino = contact(&api, "Gino").await;
    W {
        db,
        api,
        dora,
        gino,
    }
}

async fn call(w: &W, m: &str, who: &[(&str, &str)], path: &str, b: Option<Value>) -> (u16, Value) {
    json_http(w.api.addr, m, path, who, b.as_ref()).await
}

fn links(p: i64) -> String {
    format!("/v1/pim/people/{p}/photo-links")
}

fn days(p: i64) -> String {
    format!("/v1/pim/people/{p}/photo-days")
}

fn writes(w: &W) -> u64 {
    w.api.app.mirror.brain_writes.load(Ordering::SeqCst)
}

async fn count(w: &W, table: &str) -> i64 {
    w.db.admin
        .query_one(&format!("SELECT count(*) FROM pim.{table}"), &[])
        .await
        .unwrap()
        .get(0)
}

#[tokio::test(flavor = "multi_thread")]
async fn the_routes_are_off_until_the_setting_is_on() {
    need_pg!();
    let w = world(false).await;
    for (m, path, body) in [
        ("GET", links(w.dora), None),
        (
            "POST",
            links(w.dora),
            Some(json!({"provider_person_id": PP})),
        ),
        ("GET", "/v1/pim/photo-links".to_string(), None),
        ("DELETE", "/v1/pim/photo-links/1".to_string(), None),
        ("PUT", days(w.dora), Some(json!({"days": []}))),
    ] {
        let (st, v) = call(&w, m, &PERSON, &path, body).await;
        assert_eq!(
            (st, v["detail"].as_str()),
            (404, Some("pim.photos_disabled")),
            "{m} {path}"
        );
    }
    assert_eq!(count(&w, "photo_link").await, 0);
    // switched on, the other phases' switches are still their own
    set_flag(&w.db, "pim.photos", true).await;
    assert_eq!(call(&w, "GET", &PERSON, &links(w.dora), None).await.0, 200);
    set_flag(&w.db, "pim.photos", false).await;
    assert_eq!(call(&w, "GET", &PERSON, &links(w.dora), None).await.0, 404);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_person_links_a_contact_to_a_person_of_the_photo_service_and_only_the_link_is_kept() {
    need_pg!();
    let w = world(true).await;
    let before = writes(&w);
    let (st, v) = call(
        &w,
        "POST",
        &PERSON,
        &links(w.dora),
        Some(json!({"provider_person_id": PP})),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["created"], true);
    let l = &v["link"];
    assert_eq!(
        (
            l["person_id"].as_i64(),
            l["provider"].as_str(),
            l["provider_account"].as_str(),
            l["provider_person_id"].as_str(),
            l["linked_by"].as_str()
        ),
        (
            Some(w.dora),
            Some("immich"),
            Some("alice"),
            Some(PP),
            Some("person")
        )
    );
    assert!(writes(&w) > before, "a link wakes the plain-file mirror");
    // the same link again: the row that is there, nothing written
    let mid = writes(&w);
    let (st, v2) = call(
        &w,
        "POST",
        &PERSON,
        &links(w.dora),
        Some(json!({"provider_person_id": PP})),
    )
    .await;
    assert_eq!(
        (st, v2["created"].clone(), v2["link"]["id"].clone()),
        (200, json!(false), l["id"].clone())
    );
    assert_eq!(writes(&w), mid);
    assert_eq!(count(&w, "photo_link").await, 1);
    // that person of the photo service is already someone else's
    let (st, v) = call(
        &w,
        "POST",
        &PERSON,
        &links(w.gino),
        Some(json!({"provider_person_id": PP})),
    )
    .await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (409, Some("pim.photo_person_taken"))
    );
    // another account of the same service has its own id space
    let (st, _) = call(
        &w,
        "POST",
        &PERSON,
        &links(w.gino),
        Some(json!({"provider_person_id": PP, "provider_account": "chiara"})),
    )
    .await;
    assert_eq!(st, 200);
    // listing
    let (_, mine) = call(&w, "GET", &PERSON, &links(w.dora), None).await;
    assert_eq!(mine["links"].as_array().unwrap().len(), 1);
    let (_, all) = call(&w, "GET", &PERSON, "/v1/pim/photo-links", None).await;
    assert_eq!(all["links"].as_array().unwrap().len(), 2);
    let (_, by) = call(
        &w,
        "GET",
        &PERSON,
        &format!("/v1/pim/photo-links?provider_person_id={PP}"),
        None,
    )
    .await;
    assert_eq!(by["links"].as_array().unwrap().len(), 2);
    let (_, none) = call(
        &w,
        "GET",
        &PERSON,
        "/v1/pim/photo-links?provider_person_id=other-id",
        None,
    )
    .await;
    assert!(none["links"].as_array().unwrap().is_empty());
    // the table holds the link and nothing of a photo
    let cols: Vec<String> = w.db.admin
        .query("SELECT column_name FROM information_schema.columns WHERE table_schema = 'pim' AND table_name = 'photo_link' ORDER BY ordinal_position", &[])
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect();
    assert_eq!(
        cols,
        [
            "id",
            "person_id",
            "provider",
            "provider_account",
            "provider_person_id",
            "linked_by",
            "created_at"
        ]
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn who_is_in_a_photo_is_a_persons_to_say_and_what_is_refused_is_refused_plainly() {
    need_pg!();
    let w = world(true).await;
    // an agent, a service or an impersonation does not link
    let (st, v) = call(
        &w,
        "POST",
        &AGENT,
        &links(w.dora),
        Some(json!({"provider_person_id": PP})),
    )
    .await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (403, Some("pim.person_required"))
    );
    assert_eq!(count(&w, "photo_link").await, 0);
    for (body, code) in [
        (json!({}), "pim.bad_photo_id"),
        (json!({"provider_person_id": ""}), "pim.bad_photo_id"),
        (json!({"provider_person_id": "a b"}), "pim.bad_photo_id"),
        (json!({"provider_person_id": "../x"}), "pim.bad_photo_id"),
        (
            json!({"provider_person_id": "x".repeat(65)}),
            "pim.bad_photo_id",
        ),
        (
            json!({"provider_person_id": PP, "provider_account": "a/b"}),
            "pim.bad_photo_id",
        ),
        (
            json!({"provider_person_id": PP, "provider": "other-service"}),
            "pim.bad_provider",
        ),
    ] {
        let (st, v) = call(&w, "POST", &PERSON, &links(w.dora), Some(body.clone())).await;
        assert_eq!((st, v["detail"].as_str()), (422, Some(code)), "{body}");
    }
    assert_eq!(
        call(&w, "POST", &PERSON, &links(w.dora), Some(json!([1])))
            .await
            .0,
        422
    );
    // removing is a person's too, and only inside the scope
    let (_, l) = call(
        &w,
        "POST",
        &PERSON,
        &links(w.dora),
        Some(json!({"provider_person_id": PP})),
    )
    .await;
    let id = l["link"]["id"].as_i64().unwrap();
    let (st, v) = call(
        &w,
        "DELETE",
        &AGENT,
        &format!("/v1/pim/photo-links/{id}"),
        None,
    )
    .await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (403, Some("pim.person_required"))
    );
    assert_eq!(count(&w, "photo_link").await, 1);
    let (st, v) = call(
        &w,
        "DELETE",
        &PERSON,
        &format!("/v1/pim/photo-links/{id}"),
        None,
    )
    .await;
    assert_eq!((st, v["deleted"].as_i64()), (200, Some(1)));
    assert_eq!(
        call(
            &w,
            "DELETE",
            &PERSON,
            &format!("/v1/pim/photo-links/{id}"),
            None
        )
        .await
        .0,
        404
    );
    assert_eq!(count(&w, "photo_link").await, 0);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn scope_and_visibility() {
    need_pg!();
    let w = world(true).await;
    let bob: i64 = w
        .db
        .admin
        .query_one(
            "INSERT INTO pim.person (owner_scope, kind) VALUES ('bob', 'external') RETURNING id",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    for (m, path, body) in [
        ("GET", links(bob), None),
        ("POST", links(bob), Some(json!({"provider_person_id": PP}))),
        ("PUT", days(bob), Some(json!({"days": []}))),
    ] {
        assert_eq!(call(&w, m, &PERSON, &path, body).await.0, 404, "{m} {path}");
    }
    let (st, v) = call(&w, "GET", &PERSON, "/v1/pim/photo-links?user_id=bob", None).await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (403, Some("pim.scope_not_allowed"))
    );
    // a link of bob's is invisible and cannot be removed by id
    let bl: i64 = w.db.admin
        .query_one("INSERT INTO pim.photo_link (person_id, provider_account, provider_person_id) VALUES ($1, 'bob', 'bob-face') RETURNING id", &[&bob])
        .await
        .unwrap()
        .get(0);
    assert_eq!(
        call(
            &w,
            "DELETE",
            &PERSON,
            &format!("/v1/pim/photo-links/{bl}"),
            None
        )
        .await
        .0,
        404
    );
    let (_, all) = call(&w, "GET", &PERSON, "/v1/pim/photo-links", None).await;
    assert!(all["links"].as_array().unwrap().is_empty());
    assert_eq!(count(&w, "photo_link").await, 1);
    // alice's id of the service is free for her even though bob uses the same text
    let (st, _) = call(
        &w,
        "POST",
        &PERSON,
        &links(w.dora),
        Some(json!({"provider_person_id": "bob-face", "provider_account": "bob"})),
    )
    .await;
    assert_eq!(st, 200);
    // a work space sees none of it, read or write
    for (m, path, body) in [
        ("GET", links(w.dora), None),
        (
            "POST",
            links(w.dora),
            Some(json!({"provider_person_id": PP})),
        ),
        ("GET", "/v1/pim/photo-links".to_string(), None),
        ("PUT", days(w.dora), Some(json!({"days": []}))),
    ] {
        let (st, v) = call(&w, m, &SPACE, &path, body).await;
        assert_eq!(
            (st, v["detail"].as_str()),
            (403, Some("pim.space_not_allowed")),
            "{m} {path}"
        );
    }
    w.db.drop().await;
}

fn heat_photo(v: &Value) -> Vec<(String, i64)> {
    v["days"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|d| {
            d["counts"]["photo"]
                .as_i64()
                .map(|n| (d["day"].as_str().unwrap().to_string(), n))
        })
        .collect()
}

#[tokio::test(flavor = "multi_thread")]
async fn photo_days_are_counts_from_the_service_and_the_only_way_a_photo_counts() {
    need_pg!();
    let w = world(true).await;
    // no link, no days
    let (st, v) = call(
        &w,
        "PUT",
        &PERSON,
        &days(w.dora),
        Some(json!({"days": [{"day": "2026-12-20", "n": 2}]})),
    )
    .await;
    assert_eq!((st, v["detail"].as_str()), (409, Some("pim.no_photo_link")));
    call(
        &w,
        "POST",
        &PERSON,
        &links(w.dora),
        Some(json!({"provider_person_id": PP})),
    )
    .await;
    let (st, v) = call(&w, "PUT", &PERSON, &days(w.dora), Some(json!({"days": [{"day": "2026-12-20", "n": 2}, {"day": "2026-12-21", "n": 5}, {"day": "2026-12-22", "n": 0}]}))).await;
    assert_eq!((st, v["days"].as_i64()), (200, Some(2)));
    let hp = format!("/v1/pim/people/{}/heatmap?year=2026", w.dora);
    let (_, h) = call(&w, "GET", &PERSON, &hp, None).await;
    assert_eq!(
        heat_photo(&h),
        [("2026-12-20".to_string(), 2), ("2026-12-21".to_string(), 5)]
    );
    assert_eq!(h["summary"]["last_contact"], "2026-12-21");
    // the heatmap carries counts only
    assert!(!h.to_string().contains(PP));
    // a photo-source interaction is a timeline pointer and does not count (phase C2): the days above are the only photo days
    let (st, _) = call(&w, "POST", &PERSON, &format!("/v1/pim/people/{}/interactions", w.dora), Some(json!({"summary": "photos together", "source": "photo", "external_ref": "asset-1", "date": "2026-12-10"}))).await;
    assert_eq!(st, 200);
    let (_, h) = call(&w, "GET", &PERSON, &hp, None).await;
    assert_eq!(
        heat_photo(&h),
        [("2026-12-20".to_string(), 2), ("2026-12-21".to_string(), 5)]
    );
    // a second sync replaces what the first said (a photo taken out of the service stops counting), and the other kinds are untouched
    call(
        &w,
        "POST",
        &PERSON,
        &format!("/v1/pim/people/{}/interactions", w.dora),
        Some(json!({"summary": "a call", "source": "call_note", "date": "2026-12-15"})),
    )
    .await;
    call(
        &w,
        "PUT",
        &PERSON,
        &days(w.dora),
        Some(json!({"days": [{"day": "2026-12-21", "n": 4}]})),
    )
    .await;
    let (_, h) = call(&w, "GET", &PERSON, &hp, None).await;
    assert_eq!(heat_photo(&h), [("2026-12-21".to_string(), 4)]);
    assert!(
        h["days"]
            .as_array()
            .unwrap()
            .iter()
            .any(|d| d["day"] == "2026-12-15" && d["counts"]["call"] == 1)
    );
    // refused input is refused plainly
    for (body, code) in [
        (json!({}), "pim.bad_field"),
        (json!({"days": "x"}), "pim.bad_field"),
        (
            json!({"days": [{"day": "2026-13-40", "n": 1}]}),
            "pim.bad_date",
        ),
        (
            json!({"days": [{"day": "2026-12-20", "n": -1}]}),
            "pim.bad_field",
        ),
        (
            json!({"days": [{"day": "2026-12-20", "n": 100001}]}),
            "pim.bad_field",
        ),
        (json!({"days": [{"day": "2026-12-20"}]}), "pim.bad_field"),
        (
            json!({"days": (0..4001).map(|i| json!({"day": "2026-12-20", "n": i % 3})).collect::<Vec<_>>()}),
            "pim.too_many_days",
        ),
    ] {
        let (st, v) = call(&w, "PUT", &PERSON, &days(w.dora), Some(body.clone())).await;
        assert_eq!(
            (st, v["detail"].as_str()),
            (422, Some(code)),
            "{}",
            body.to_string().chars().take(80).collect::<String>()
        );
    }
    let (_, h) = call(&w, "GET", &PERSON, &hp, None).await;
    assert_eq!(
        heat_photo(&h),
        [("2026-12-21".to_string(), 4)],
        "a refused request changed nothing"
    );
    // a sync is the service's job, not only a person's: an agent (or the connector's service call) may write the counts
    let (st, _) = call(
        &w,
        "PUT",
        &AGENT,
        &days(w.dora),
        Some(json!({"days": [{"day": "2026-12-22", "n": 1}]})),
    )
    .await;
    assert_eq!(st, 200);
    // removing the last link takes its days with it
    let (_, l) = call(&w, "GET", &PERSON, &links(w.dora), None).await;
    let id = l["links"][0]["id"].as_i64().unwrap();
    call(
        &w,
        "DELETE",
        &PERSON,
        &format!("/v1/pim/photo-links/{id}"),
        None,
    )
    .await;
    let (_, h) = call(&w, "GET", &PERSON, &hp, None).await;
    assert!(heat_photo(&h).is_empty());
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_plain_files_carry_the_links_and_a_rebuild_gives_the_same_answers() {
    need_pg!();
    let w = world(true).await;
    call(
        &w,
        "POST",
        &PERSON,
        &links(w.dora),
        Some(json!({"provider_person_id": PP})),
    )
    .await;
    call(
        &w,
        "POST",
        &PERSON,
        &links(w.gino),
        Some(json!({"provider_person_id": "gino-face", "provider_account": "chiara"})),
    )
    .await;
    let (_, before) = call(&w, "GET", &PERSON, "/v1/pim/photo-links", None).await;
    let tree =
        w.db.store()
            .load_tree("2026-12-23T10:00:00Z")
            .await
            .unwrap();
    let files = mirror::export(&tree).unwrap();
    // nothing of the photo service but the link travels
    let text: String = files
        .iter()
        .map(|f| String::from_utf8_lossy(&f.bytes).into_owned())
        .collect();
    assert!(text.contains(PP));
    let (back, rep) = mirror::rebuild(&files, false).unwrap();
    assert!(rep.derived_skipped.is_empty(), "{:?}", rep.derived_skipped);
    w.db.drop().await;

    let db2 = Db::new(true).await;
    db2.store().restore_tree(&back).await.unwrap();
    db2.admin.execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[]).await.unwrap();
    set_flag(&db2, "pim.photos", true).await;
    let api2 = start(db2.store(), true, None).await;
    let w2 = W {
        db: db2,
        api: api2,
        dora: 0,
        gino: 0,
    };
    let (_, after) = call(&w2, "GET", &PERSON, "/v1/pim/photo-links", None).await;
    // the mirror carries who is linked to whom, not when the row was made
    let bare = |v: &Value| {
        v["links"]
            .as_array()
            .unwrap()
            .iter()
            .map(|l| {
                let mut l = l.clone();
                l.as_object_mut().unwrap().remove("created_at");
                l
            })
            .collect::<Vec<_>>()
    };
    assert_eq!(bare(&after), bare(&before));
    assert_eq!(bare(&after).len(), 2);
    w2.db.drop().await;
}
