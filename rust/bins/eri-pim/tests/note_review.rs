// SPDX-License-Identifier: MPL-2.0
//! `/v1/pim/note-review` and `/v1/pim/import-review/dismiss`: a person settles imported notes and import review items.
//! Invented data (the golden dataset). Needs `ERI_PIM_TEST_DSN` (see common.rs).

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

const ME: [(&str, &str); 2] = [("x-eri-person", "alice"), ("x-eri-via", "oidc")];

async fn setup() -> (Db, Running) {
    let db = Db::new(true).await;
    let store = db.store();
    seed_golden(&db, &store).await;
    let import = std::fs::read_to_string(
        repo_root().join("packages/brain_core/db/migrations/0034_pim_import.sql"),
    )
    .unwrap();
    db.admin.batch_execute(&import).await.unwrap();
    let run = start(store, true, None).await;
    (db, run)
}

async fn add_note(db: &Db, person: i64, body: &str, sens: &str) -> i64 {
    db.admin
        .query_one(
            "INSERT INTO pim.person_note (person_id, body, sensitivity) VALUES ($1, $2, $3) RETURNING id",
            &[&person, &body, &sens],
        )
        .await
        .unwrap()
        .get(0)
}

async fn sens(db: &Db, id: i64) -> String {
    db.admin
        .query_one(
            "SELECT sensitivity FROM pim.person_note WHERE id = $1",
            &[&id],
        )
        .await
        .unwrap()
        .get(0)
}

async fn post(run: &Running, path: &str, body: Value) -> (u16, Value) {
    json_http(run.addr, "POST", path, &ME, Some(&body)).await
}

#[tokio::test(flavor = "multi_thread")]
async fn only_a_person_in_the_personal_space_on_their_own_data() {
    need_pg!();
    let (db, run) = setup().await;
    let body = json!({"action": "confirm", "all": true, "dry_run": true});
    for (h, want) in [
        (
            vec![("x-eri-person", "alice"), ("x-eri-via", "mcp-token")],
            "pim.person_required",
        ),
        (
            vec![("x-eri-person", "alice"), ("x-eri-actor-kind", "service")],
            "pim.person_required",
        ),
        (
            vec![
                ("x-eri-person", "alice"),
                ("x-eri-via", "oidc"),
                ("x-eri-space", "work"),
            ],
            "pim.space_not_allowed",
        ),
    ] {
        let (s, d) = json_http(run.addr, "POST", "/v1/pim/note-review", &h, Some(&body)).await;
        assert_eq!(s, 403, "{want}");
        assert_eq!(d["detail"], want);
        let (s, _) = json_http(run.addr, "GET", "/v1/pim/note-review", &h, None).await;
        assert_eq!(s, 403, "reading is the person's too");
        let (s, _) = json_http(run.addr, "GET", "/v1/pim/note-review/notes", &h, None).await;
        assert_eq!(s, 403);
        let (s, _) = json_http(
            run.addr,
            "POST",
            "/v1/pim/import-review/dismiss",
            &h,
            Some(&json!({"code": "crm_only_contact"})),
        )
        .await;
        assert_eq!(s, 403);
    }
    // another person's scope is not theirs to review
    let (s, d) = post(
        &run,
        "/v1/pim/note-review",
        json!({"action": "confirm", "all": true, "user_id": "bob"}),
    )
    .await;
    assert_eq!(
        (s, d["detail"].as_str()),
        (403, Some("pim.scope_not_allowed"))
    );
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn notes_are_confirmed_or_kept_private_singly_per_person_and_in_bulk() {
    need_pg!();
    let (db, run) = setup().await;
    let a1 = add_note(&db, 3, "Nova likes tea", "to_review").await;
    let a2 = add_note(&db, 3, "Nova moved to Luna Street", "to_review").await;
    let b1 = add_note(&db, 4, "Met at the fair", "to_review").await;
    let b2 = add_note(&db, 4, "Already fine", "ordinary").await;

    // what waits, and the text to read before deciding
    let (s, d) = json_http(run.addr, "GET", "/v1/pim/note-review", &ME, None).await;
    assert_eq!(s, 200);
    assert_eq!(d["notes_to_review"], 3);
    assert_eq!(d["people"].as_array().unwrap().len(), 2);
    assert_eq!(d["people"][0]["count"], 2);
    let (_, d) = json_http(
        run.addr,
        "GET",
        "/v1/pim/note-review/notes?person_id=3",
        &ME,
        None,
    )
    .await;
    let bodies: Vec<&str> = d["notes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|n| n["body"].as_str().unwrap())
        .collect();
    assert_eq!(bodies, vec!["Nova likes tea", "Nova moved to Luna Street"]);
    assert_eq!(d["notes"][0]["person_id"], 3);
    let (_, d) = json_http(
        run.addr,
        "GET",
        "/v1/pim/note-review/notes?limit=2",
        &ME,
        None,
    )
    .await;
    assert_eq!(
        (d["notes"].as_array().unwrap().len(), d["more"].clone()),
        (2, json!(true))
    );

    // a preview writes nothing
    let (s, d) = post(
        &run,
        "/v1/pim/note-review",
        json!({"action": "confirm", "all": true, "dry_run": true}),
    )
    .await;
    assert_eq!(
        (
            s,
            d["count"].clone(),
            d["applied"].clone(),
            d["dry_run"].clone()
        ),
        (200, json!(3), json!(false), json!(true))
    );
    assert_eq!(sens(&db, a1).await, "to_review");

    // exactly one selector, a known action
    for bad in [
        json!({"action": "confirm"}),
        json!({"action": "confirm", "all": true, "person_id": 3}),
        json!({"action": "nope", "all": true}),
        json!({"action": "confirm", "note_ids": []}),
    ] {
        let (s, _) = post(&run, "/v1/pim/note-review", bad).await;
        assert_eq!(s, 422);
    }

    // one note, with an ineligible one beside it (skipped, never rewritten)
    let (s, d) = post(
        &run,
        "/v1/pim/note-review",
        json!({"action": "confirm", "note_ids": [a1, b2, 999999]}),
    )
    .await;
    assert_eq!(
        (
            s,
            d["count"].clone(),
            d["skipped"].clone(),
            d["applied"].clone()
        ),
        (200, json!(1), json!(2), json!(true))
    );
    assert_eq!(sens(&db, a1).await, "ordinary");

    // it now shows in the card without asking for sensitive notes
    let (_, c) = json_http(
        run.addr,
        "GET",
        "/v1/crm/contacts/3",
        &[("x-eri-person", "alice")],
        None,
    )
    .await;
    let shown: Vec<&str> = c["notes"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|n| n["body"].as_str())
        .collect();
    assert!(
        shown.contains(&"Nova likes tea") && !shown.contains(&"Nova moved to Luna Street"),
        "{shown:?}"
    );

    // one person, kept private: stays out
    let (_, d) = post(
        &run,
        "/v1/pim/note-review",
        json!({"action": "keep_private", "person_id": 3}),
    )
    .await;
    assert_eq!(d["count"], 1);
    assert_eq!(sens(&db, a2).await, "sensitive");
    let (s, _) = post(
        &run,
        "/v1/pim/note-review",
        json!({"action": "keep_private", "person_id": 424242}),
    )
    .await;
    assert_eq!(s, 404);

    // all, with the count that was shown: a different count writes nothing
    let (s, d) = post(
        &run,
        "/v1/pim/note-review",
        json!({"action": "confirm", "all": true, "expect_count": 5}),
    )
    .await;
    assert_eq!(
        (s, d["detail"].as_str()),
        (409, Some("pim.review_count_changed"))
    );
    assert_eq!(sens(&db, b1).await, "to_review");
    let (s, d) = post(
        &run,
        "/v1/pim/note-review",
        json!({"action": "confirm", "all": true, "expect_count": 1}),
    )
    .await;
    assert_eq!((s, d["count"].clone()), (200, json!(1)));
    assert_eq!(sens(&db, b1).await, "ordinary");
    // nothing left to do is not an error
    let (_, d) = post(
        &run,
        "/v1/pim/note-review",
        json!({"action": "confirm", "all": true}),
    )
    .await;
    assert_eq!(
        (d["count"].clone(), d["applied"].clone()),
        (json!(0), json!(false))
    );

    // one audit row per applied action, ids and counts only
    let rows = db
        .admin
        .query(
            "SELECT action, selector, item_count, item_ids FROM pim.review_audit ORDER BY id",
            &[],
        )
        .await
        .unwrap();
    let got: Vec<(String, String, i32, Vec<i64>)> = rows
        .iter()
        .map(|r| (r.get(0), r.get(1), r.get(2), r.get(3)))
        .collect();
    assert_eq!(
        got,
        vec![
            ("note_confirm".into(), "ids".into(), 1, vec![a1]),
            ("note_keep_private".into(), "person".into(), 1, vec![a2]),
            ("note_confirm".into(), "all".into(), 1, vec![b1]),
        ]
    );
    let leak: i64 = db.admin.query_one("SELECT count(*) FROM pim.review_audit WHERE to_jsonb(review_audit)::text ~* 'nova|tea|fair'", &[]).await.unwrap().get(0);
    assert_eq!(leak, 0, "the audit never holds a text");
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_crm_only_contact_review_is_dismissed_singly_or_in_bulk() {
    need_pg!();
    let (db, run) = setup().await;
    let run_id: i64 = db
        .admin
        .query_one("INSERT INTO pim.import_run (source_id, mode) VALUES ('crm-test', 'shadow') RETURNING id", &[])
        .await
        .unwrap()
        .get(0);
    for (code, key) in [
        ("crm_only_contact", "crm:3"),
        ("crm_only_contact", "crm:4"),
        ("ambiguous_match", "crm:4"),
        ("crm_only_contact", "crm:99999"),
        ("crm_only_contact", "not-a-person"),
    ] {
        db.admin
            .execute("INSERT INTO pim.import_review (run_id, source_id, code, kind, record_key) VALUES ($1, 'crm-test', $2, 'person', $3)", &[&run_id, &code, &key])
            .await
            .unwrap();
    }
    let (_, d) = json_http(run.addr, "GET", "/v1/pim/note-review", &ME, None).await;
    let imp: Vec<(String, i64, bool)> = d["import_reviews"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| {
            (
                r["code"].as_str().unwrap().to_string(),
                r["count"].as_i64().unwrap(),
                r["dismissable"].as_bool().unwrap(),
            )
        })
        .collect();
    assert_eq!(
        imp,
        vec![
            ("ambiguous_match".into(), 1, false),
            ("crm_only_contact".into(), 2, true)
        ]
    );
    let (_, d) = json_http(
        run.addr,
        "GET",
        "/v1/pim/note-review/notes?person_id=4",
        &ME,
        None,
    )
    .await;
    assert_eq!(d["import_reviews"].as_array().unwrap().len(), 2);

    // only the code a person can settle by looking at the card
    let (s, _) = post(
        &run,
        "/v1/pim/import-review/dismiss",
        json!({"code": "ambiguous_match"}),
    )
    .await;
    assert_eq!(s, 422);
    let (_, d) = post(
        &run,
        "/v1/pim/import-review/dismiss",
        json!({"code": "crm_only_contact", "dry_run": true}),
    )
    .await;
    assert_eq!(
        (d["count"].clone(), d["applied"].clone()),
        (json!(2), json!(false))
    );
    let (s, d) = post(
        &run,
        "/v1/pim/import-review/dismiss",
        json!({"code": "crm_only_contact", "expect_count": 7}),
    )
    .await;
    assert_eq!(
        (s, d["detail"].as_str()),
        (409, Some("pim.review_count_changed"))
    );
    let (_, d) = post(
        &run,
        "/v1/pim/import-review/dismiss",
        json!({"code": "crm_only_contact", "person_id": 3}),
    )
    .await;
    assert_eq!(
        (d["count"].clone(), d["applied"].clone()),
        (json!(1), json!(true))
    );
    let (_, d) = post(
        &run,
        "/v1/pim/import-review/dismiss",
        json!({"code": "crm_only_contact", "expect_count": 1}),
    )
    .await;
    assert_eq!(d["count"], 1);
    // the item of a person who is not in this scope, and the one that names nothing, stay as they were
    let open: i64 = db
        .admin
        .query_one(
            "SELECT count(*) FROM pim.import_review WHERE resolved_at IS NULL",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(open, 3);
    let audit: Vec<(String, String, i32)> = db
        .admin
        .query(
            "SELECT action, selector, item_count FROM pim.review_audit ORDER BY id",
            &[],
        )
        .await
        .unwrap()
        .iter()
        .map(|r| (r.get(0), r.get(1), r.get(2)))
        .collect();
    assert_eq!(
        audit,
        vec![
            ("import_dismiss".into(), "person".into(), 1),
            ("import_dismiss".into(), "all".into(), 1)
        ]
    );
    db.drop().await;
}
