// SPDX-License-Identifier: MPL-2.0
//! Merging two people into one: `POST /v1/pim/people/merge` against a real database (migrations 0033-0036). Invented names.
//! Needs `ERI_PIM_TEST_DSN`.

mod common;
use common::*;
use eri_pim_core::mirror;
use serde_json::{Value, json};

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

struct W {
    db: Db,
    api: Running,
    /// the survivor
    dora: i64,
    /// the one merged into it
    dorina: i64,
    gino: i64,
}

async fn contact(api: &Running, first: &str, last: &str, extra: Value) -> i64 {
    let mut b = json!({"first_name": first, "last_name": last, "user_id": "alice"});
    for (k, v) in extra.as_object().unwrap() {
        b[k] = v.clone();
    }
    let (st, v) = json_http(api.addr, "POST", "/v1/crm/contacts", &PERSON, Some(&b)).await;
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
    db.admin
        .execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[])
        .await
        .unwrap();
    if on {
        set_flag(&db, "pim.relations", true).await;
        set_flag(&db, "pim.interactions", true).await;
    }
    let api = start(store, true, None).await;
    let dora = contact(
        &api,
        "Dora",
        "Moretti",
        json!({"email": "dora@example.test"}),
    )
    .await;
    let dorina = contact(
        &api,
        "Dorina",
        "Moretti",
        json!({"email": "dorina@example.test", "phone": "+1 555 0100"}),
    )
    .await;
    let gino = contact(&api, "Gino", "Rossi", json!({})).await;
    W {
        db,
        api,
        dora,
        dorina,
        gino,
    }
}

async fn call(w: &W, m: &str, who: &[(&str, &str)], path: &str, b: Option<Value>) -> (u16, Value) {
    json_http(w.api.addr, m, path, who, b.as_ref()).await
}

async fn merge(w: &W, confirm: bool) -> (u16, Value) {
    call(
        w,
        "POST",
        &PERSON,
        "/v1/pim/people/merge",
        Some(json!({"winner_id": w.dora, "loser_id": w.dorina, "confirm": confirm, "user_id": "alice"})),
    )
    .await
}

async fn count(w: &W, sql: &str, id: i64) -> i64 {
    w.db.admin.query_one(sql, &[&id]).await.unwrap().get(0)
}

/// What the two people own, in a shape that must not change by a preview.
async fn fingerprint(w: &W) -> String {
    let mut out = String::new();
    for t in [
        "card",
        "person_note",
        "interaction",
        "commitment",
        "person_alias",
        "relationship",
        "person_tag",
        "photo_link",
        "change_log",
    ] {
        let n: i64 =
            w.db.admin
                .query_one(&format!("SELECT count(*) FROM pim.{t}"), &[])
                .await
                .unwrap()
                .get(0);
        out.push_str(&format!("{t}={n};"));
    }
    let p: i64 =
        w.db.admin
            .query_one(
                "SELECT count(*) FROM pim.person WHERE deleted_at IS NULL",
                &[],
            )
            .await
            .unwrap()
            .get(0);
    out.push_str(&format!("live={p}"));
    out
}

async fn fill(w: &W) {
    let (d, r, g) = (w.dora, w.dorina, w.gino);
    // notes, an interaction pointer both have, one only the merged one has, a commitment, an alias, a tag
    for p in [d, r] {
        let (st, v) = call(
            w,
            "POST",
            &PERSON,
            "/v1/crm/notes",
            Some(json!({"contact_id": p, "body": format!("note of {p}"), "user_id": "alice"})),
        )
        .await;
        assert_eq!(st, 200, "{v}");
    }
    for (p, rf) in [(d, "mail-1"), (r, "mail-1"), (r, "mail-2")] {
        let (st, v) = call(w, "POST", &PERSON, &format!("/v1/pim/people/{p}/interactions"),
            Some(json!({"summary": "mail about the lease", "source": "mail", "external_ref": rf, "date": "2026-12-21"}))).await;
        assert_eq!(st, 200, "{v}");
    }
    let (st, v) = call(
        w,
        "POST",
        &PERSON,
        &format!("/v1/pim/people/{r}/commitments"),
        Some(json!({"text": "send the lease copy", "direction": "owed_by_me"})),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    for (p, a) in [(r, "Dodo"), (r, "Dora Moretti"), (d, "Dodo")] {
        let (st, v) = call(
            w,
            "POST",
            &PERSON,
            &format!("/v1/pim/people/{p}/aliases"),
            Some(json!({"alias": a})),
        )
        .await;
        // the same alias on the survivor, or the name of the survivor itself: a conflict or an alias, both fine here
        assert!(st == 200 || st == 409, "{st} {v}");
    }
    // relations: merged -> Gino, survivor <-> merged (a loop once merged)
    for (a, b, t) in [(r, g, "friend"), (d, r, "sibling")] {
        let (st, v) = call(
            w,
            "POST",
            &PERSON,
            "/v1/pim/relations",
            Some(json!({"person_id": a, "other_id": b, "type": t})),
        )
        .await;
        assert_eq!(st, 200, "{v}");
    }
    w.db.admin.execute("INSERT INTO pim.person_tag (person_id, tag) VALUES ($1, 'family'), ($2, 'family'), ($2, 'neighbour')", &[&d, &r]).await.unwrap();
    w.db.admin.execute("INSERT INTO pim.photo_link (person_id, provider_account, provider_person_id) VALUES ($1, 'alice', 'face-1')", &[&r]).await.unwrap();
}

async fn card_uid(w: &W, p: i64) -> String {
    w.db.admin
        .query_one("SELECT uid FROM pim.card WHERE person_id = $1", &[&p])
        .await
        .unwrap()
        .get(0)
}

#[tokio::test(flavor = "multi_thread")]
async fn it_is_off_until_the_setting_is_on_and_a_person_only() {
    need_pg!();
    let w = world(false).await;
    let (st, v) = merge(&w, false).await;
    assert_eq!(
        (st, v["detail"].as_str()),
        (404, Some("pim.relations_disabled"))
    );
    set_flag(&w.db, "pim.relations", true).await;
    let body = json!({"winner_id": w.dora, "loser_id": w.dorina, "confirm": true});
    // an agent, an impersonation (a service credential likewise) and a work space never merge people
    for who in [&AGENT[..], &SPACE[..]] {
        let (st, v) = call(&w, "POST", who, "/v1/pim/people/merge", Some(body.clone())).await;
        assert!(st == 403, "{st} {v}");
    }
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.person WHERE deleted_at IS NOT NULL AND id <> $1",
            0
        )
        .await,
        0
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn bad_requests_are_refused_without_touching_anything() {
    need_pg!();
    let w = world(true).await;
    let me: i64 =
        w.db.admin
            .query_one(
                "SELECT id FROM pim.person WHERE kind = 'self' AND owner_scope = 'alice'",
                &[],
            )
            .await
            .map(|r| r.get(0))
            .unwrap_or(-1);
    let before = fingerprint(&w).await;
    for (b, st, code) in [
        (
            json!({"winner_id": w.dora, "loser_id": w.dora, "confirm": true}),
            422,
            "pim.merge_same_person",
        ),
        (
            json!({"winner_id": w.dora, "loser_id": 99999, "confirm": true}),
            404,
            "pim.person_not_found",
        ),
        (json!({"winner_id": w.dora}), 422, ""),
        (
            json!({"winner_id": w.dora, "loser_id": w.dorina, "confirm": "yes"}),
            422,
            "",
        ),
    ] {
        let (s, v) = call(&w, "POST", &PERSON, "/v1/pim/people/merge", Some(b)).await;
        assert_eq!(s, st, "{v}");
        let _ = code;
    }
    if me > 0 {
        let (s, _) = call(
            &w,
            "POST",
            &PERSON,
            "/v1/pim/people/merge",
            Some(json!({"winner_id": w.dora, "loser_id": me, "confirm": true})),
        )
        .await;
        assert_eq!(s, 409);
    }
    assert_eq!(fingerprint(&w).await, before);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_preview_changes_nothing_and_a_confirmed_merge_moves_everything() {
    need_pg!();
    let w = world(true).await;
    fill(&w).await;
    let (d, r, g) = (w.dora, w.dorina, w.gino);
    let r_uid = card_uid(&w, r).await;
    let before = fingerprint(&w).await;

    // the preview says what would happen, and nothing happened
    let (st, p) = merge(&w, false).await;
    assert_eq!(st, 200, "{p}");
    assert_eq!(
        (p["dry_run"].clone(), p["merged"].clone()),
        (json!(true), json!(false))
    );
    assert_eq!(p["moved"]["notes"], 1);
    assert_eq!(p["moved"]["interactions"], 1, "mail-2 moves");
    assert_eq!(
        p["dropped"]["interactions"], 1,
        "mail-1 is the survivor's already"
    );
    assert_eq!(p["moved"]["commitments"], 1);
    assert_eq!(p["dropped"]["loop_relations"], 1);
    assert_eq!(p["moved"]["relations"], 1);
    assert_eq!(p["moved"]["tags"], 1);
    assert_eq!(p["dropped"]["tags"], 1);
    assert_eq!(p["moved"]["photo_links"], 1);
    assert_eq!(p["card"]["deleted"], 1);
    assert_eq!(p["card"]["emails_added"], 1);
    assert_eq!(p["card"]["phones_added"], 1);
    assert_eq!(p["card"]["redirects"], json!([r_uid.clone()]));
    assert_eq!(p["undo"]["supported"], false);
    assert_eq!(fingerprint(&w).await, before, "a preview writes nothing");

    // the merge
    let (st, m) = merge(&w, true).await;
    assert_eq!(st, 200, "{m}");
    assert_eq!(
        (m["dry_run"].clone(), m["merged"].clone()),
        (json!(false), json!(true))
    );
    for (k, sub) in [
        ("moved", "notes"),
        ("moved", "interactions"),
        ("moved", "relations"),
        ("dropped", "loop_relations"),
    ] {
        assert_eq!(
            m[k][sub], p[k][sub],
            "the preview and the merge say the same: {k}.{sub}"
        );
    }
    // nothing is left on the merged person; the survivor has it all
    for t in [
        "person_note",
        "interaction",
        "commitment",
        "person_alias",
        "person_tag",
        "photo_link",
    ] {
        assert_eq!(
            count(
                &w,
                &format!("SELECT count(*) FROM pim.{t} WHERE person_id = $1"),
                r
            )
            .await,
            0,
            "{t}"
        );
    }
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.relationship WHERE person_id = $1 OR other_id = $1",
            r
        )
        .await,
        0
    );
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.person_note WHERE person_id = $1",
            d
        )
        .await,
        2
    );
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.interaction WHERE person_id = $1",
            d
        )
        .await,
        2
    );
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.commitment WHERE person_id = $1",
            d
        )
        .await,
        1
    );
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.person_tag WHERE person_id = $1",
            d
        )
        .await,
        2
    );
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.photo_link WHERE person_id = $1",
            d
        )
        .await,
        1
    );
    let looped: i64 = w.db.admin.query_one("SELECT count(*) FROM pim.relationship WHERE person_id = other_id OR (person_id = $1 AND other_id = $2) OR (person_id = $2 AND other_id = $1)", &[&d, &r]).await.unwrap().get(0);
    assert_eq!(looped, 0, "no relation of a person to themselves");
    let friend: i64 = w.db.admin.query_one("SELECT count(*) FROM pim.relationship WHERE (person_id = $1 AND other_id = $2) OR (person_id = $2 AND other_id = $1)", &[&d, &g]).await.unwrap().get(0);
    assert_eq!(
        friend, 1,
        "the friendship of the merged person is the survivor's now"
    );
    // the aliases are kept (no duplicate of Dodo), and the merged person's name is one of them
    let aliases: Vec<String> =
        w.db.admin
            .query(
                "SELECT alias_norm FROM pim.person_alias WHERE person_id = $1 ORDER BY 1",
                &[&d],
            )
            .await
            .unwrap()
            .iter()
            .map(|x| x.get(0))
            .collect();
    assert!(aliases.contains(&"dodo".to_string()), "{aliases:?}");
    assert!(
        aliases.contains(&"dorina moretti".to_string()),
        "{aliases:?}"
    );
    assert_eq!(aliases.iter().filter(|a| *a == "dodo").count(), 1);
    // the merged person is soft-deleted, not dropped
    let gone: bool =
        w.db.admin
            .query_one(
                "SELECT deleted_at IS NOT NULL FROM pim.person WHERE id = $1",
                &[&r],
            )
            .await
            .unwrap()
            .get(0);
    assert!(gone);

    // the card: the merged one is deleted with a tombstone for the devices; the survivor's carries the redirect, the e-mail and the number
    assert_eq!(
        count(&w, "SELECT count(*) FROM pim.card WHERE person_id = $1", r).await,
        0
    );
    let tomb: i64 = w.db.admin.query_one("SELECT count(*) FROM pim.change_log WHERE collection_kind = 'addressbook' AND op = 'delete' AND href = $1", &[&format!("{r_uid}.vcf")]).await.unwrap().get(0);
    assert_eq!(tomb, 1, "a phone sees the card go");
    let raw: Vec<u8> =
        w.db.admin
            .query_one("SELECT raw FROM pim.card WHERE person_id = $1", &[&d])
            .await
            .unwrap()
            .get(0);
    let text = String::from_utf8(raw).unwrap();
    assert!(
        text.contains(&format!("X-ERI-MERGED-UID:{r_uid}")),
        "{text}"
    );
    assert!(
        text.contains("dorina@example.test") && text.contains("dora@example.test"),
        "{text}"
    );
    assert!(
        text.contains("555 0100") || text.contains("5550100"),
        "{text}"
    );
    // the contact route no longer lists the merged person
    let (_, l) = call(&w, "GET", &PERSON, "/v1/crm/contacts?user_id=alice", None).await;
    let ids: Vec<i64> = l["contacts"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|c| c["id"].as_i64())
        .collect();
    assert!(ids.contains(&d) && !ids.contains(&r), "{ids:?}");
    // a second merge of the same two people is a plain 404, not a second effect
    let (st, _) = merge(&w, true).await;
    assert_eq!(st, 404);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_event_that_names_the_old_card_follows_the_survivor_also_after_a_reindex() {
    need_pg!();
    let w = world(true).await;
    let r_uid = card_uid(&w, w.dorina).await;
    let store = w.db.store();
    let cal = store
        .calendars_for("alice")
        .await
        .unwrap()
        .into_iter()
        .find(|c| c.writable())
        .unwrap();
    let ics = format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:lunch-0001\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20261230T110000Z\r\nDTEND:20261230T120000Z\r\nSUMMARY:Lunch\r\nX-ERI-LINKED-PERSON:urn:eri:person:{r_uid}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    );
    store
        .put_object(
            cal.id,
            "lunch-0001.ics",
            ics.as_bytes(),
            &eri_pim_store::dav::Cond::default(),
            "api:alice",
        )
        .await
        .unwrap();
    let linked = |p: i64| {
        let db = &w.db;
        async move {
            db.admin
                .query_one(
                    "SELECT count(*) FROM pim.event_person_link WHERE person_id = $1",
                    &[&p],
                )
                .await
                .unwrap()
                .get::<_, i64>(0)
        }
    };
    assert_eq!(linked(w.dorina).await, 1);
    let (st, m) = merge(&w, true).await;
    assert_eq!(st, 200, "{m}");
    assert_eq!((linked(w.dorina).await, linked(w.dora).await), (0, 1));
    // the event's bytes were never rewritten, and a re-index (what a rebuild ends with) finds the survivor through the redirect
    let raw: Vec<u8> =
        w.db.admin
            .query_one(
                "SELECT raw FROM pim.cal_object WHERE uid = 'lunch-0001'",
                &[],
            )
            .await
            .unwrap()
            .get(0);
    assert_eq!(raw, ics.as_bytes());
    store.reindex_event_links().await.unwrap();
    assert_eq!((linked(w.dorina).await, linked(w.dora).await), (0, 1));
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_plain_files_of_a_merged_scope_rebuild_to_the_same_tree() {
    need_pg!();
    let w = world(true).await;
    fill(&w).await;
    let (st, m) = merge(&w, true).await;
    assert_eq!(st, 200, "{m}");
    let tree =
        w.db.store()
            .load_tree("2026-12-24T10:00:00Z")
            .await
            .unwrap();
    let files = mirror::export(&tree).unwrap();
    let (back, rep) = mirror::rebuild(&files, false).unwrap();
    assert!(rep.derived_skipped.is_empty(), "{:?}", rep.derived_skipped);
    assert_eq!(back, tree, "rebuild(export(t)) == t after a merge");
    w.db.drop().await;
}
