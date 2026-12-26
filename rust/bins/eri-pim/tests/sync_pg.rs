// SPDX-License-Identifier: MPL-2.0
//! Two-way calendar sync, the native side, against a real database (invented data). Needs `ERI_PIM_TEST_DSN`; without it every test is
//! skipped. Proven: the change journal names who made each change and fails closed (an import, an unlabelled writer and an agent are
//! never a person); a delete still names its UID; remote changes the runner applies carry the origin `sync`, conflict copies `conflict`;
//! the routes are off until the switch is on, person-only for links and service-only for the runner; a link starts disabled, read-only
//! and in preview, and can be set to write only after a preview has run; one person never sees another's link.
mod common;

use common::{Db, base_dsn, json_http, start};
use eri_pim_store::dav::Cond;
use serde_json::{Value, json};

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

fn event(uid: &str, summary: &str) -> Vec<u8> {
    format!("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//example.test//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20270105T100000Z\r\nDTEND:20270105T110000Z\r\nSUMMARY:{summary}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").into_bytes()
}

async fn cal_of(db: &Db, who: &str) -> i64 {
    db.admin
        .query_one(
            "SELECT id FROM pim.calendar WHERE owner_scope = $1 AND slug = 'calendar'",
            &[&who],
        )
        .await
        .unwrap()
        .get(0)
}

const ALICE: &[(&str, &str)] = &[("x-eri-person", "alice")];
const BOB: &[(&str, &str)] = &[("x-eri-person", "bob")];
const RUNNER: &[(&str, &str)] = &[("x-eri-person", "runner"), ("x-eri-actor-kind", "service")];
const AGENT: &[(&str, &str)] = &[("x-eri-person", "alice"), ("x-eri-via", "mcp-token")];

async fn flag(db: &Db, on: bool) {
    db.admin
        .execute(
            "UPDATE brain_settings SET value = jsonb_build_object('enabled', $1::boolean) WHERE key = 'pim.sync'",
            &[&on],
        )
        .await
        .unwrap();
}

#[tokio::test(flavor = "multi_thread")]
async fn the_journal_names_who_wrote_and_fails_closed() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let cal = cal_of(&db, "alice").await;
    let c = Cond::default();
    for (href, who) in [
        ("p.ics", "api:alice"),
        ("d.ics", "device:t1"),
        ("a.ics", "agent:alice"),
        ("i.ics", "import"),
        ("t.ics", "itip:someone"),
        ("x.ics", "whatever"),
    ] {
        store
            .put_object(
                cal,
                href,
                &event(&href.replace(".ics", "@example.test"), "E"),
                &c,
                who,
            )
            .await
            .unwrap();
    }
    store
        .delete_object(cal, "p.ics", None, "api:alice")
        .await
        .unwrap();
    store
        .sync_apply_upsert(
            cal,
            "new@example.test",
            &event("new@example.test", "From remote"),
            "lnk-1",
        )
        .await
        .unwrap();
    store
        .sync_conflict_copy(
            cal,
            "copy@example.test",
            &event("copy@example.test", "Conflict copy: E"),
            "lnk-1",
        )
        .await
        .unwrap();
    let j = store.sync_journal(cal, 0, 100).await.unwrap();
    let o: Vec<(&str, &str, &str)> = j
        .iter()
        .map(|r| (r.uid.as_str(), r.op.as_str(), r.origin.as_str()))
        .collect();
    assert_eq!(
        o,
        vec![
            ("p@example.test", "put", "person"),
            ("d@example.test", "put", "person"),
            ("a@example.test", "put", "agent"),
            ("i@example.test", "put", "import"),
            ("t@example.test", "put", "import"),
            ("x@example.test", "put", "import"),
            ("p@example.test", "delete", "person"),
            ("new@example.test", "put", "sync"),
            ("copy@example.test", "put", "conflict"),
        ]
    );
    // a tombstone has no bytes and still names what was deleted; a later read starts after a position
    assert!(j[6].raw.is_none() && j[7].raw.is_some());
    assert_eq!(
        store.sync_journal(cal, j[7].seq, 100).await.unwrap().len(),
        1
    );
    // applying a remote delete is a `sync` change, a missing object is a success
    store
        .sync_apply_delete(cal, "new@example.test", "lnk-1")
        .await
        .unwrap();
    store
        .sync_apply_delete(cal, "never@example.test", "lnk-1")
        .await
        .unwrap();
    let last = store.sync_journal(cal, j[8].seq, 100).await.unwrap();
    assert_eq!(
        (last.len(), last[0].origin.as_str(), last[0].uid.as_str()),
        (1, "sync", "new@example.test")
    );
    assert_eq!(
        store.sync_conflict_copies(cal).await.unwrap().len(),
        0,
        "no X-ERI-CONFLICT-OF marker in these bytes"
    );
    // a history that existed before the migration is never pushed: its default is `import`
    let n: i64 = db
        .admin
        .query_one(
            "SELECT count(*) FROM pim.change_log WHERE origin = 'person'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(n, 3);
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_agent_calling_the_calendar_api_is_tagged_agent_and_a_person_person() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let api = start(store.clone(), true, None).await;
    let body = |s: &str| json!({"summary": s, "start": "2027-01-05T10:00", "end": "2027-01-05T11:00", "user_id": "alice"});
    let (s, _) = json_http(
        api.addr,
        "POST",
        "/v1/calendar/events",
        ALICE,
        Some(&body("By a person")),
    )
    .await;
    assert_eq!(s / 100, 2);
    let (s, _) = json_http(
        api.addr,
        "POST",
        "/v1/calendar/events",
        AGENT,
        Some(&body("By an agent")),
    )
    .await;
    assert_eq!(s / 100, 2);
    let cal = cal_of(&db, "alice").await;
    let origins: Vec<String> = store
        .sync_journal(cal, 0, 10)
        .await
        .unwrap()
        .into_iter()
        .map(|r| r.origin)
        .collect();
    assert_eq!(origins, vec!["person", "agent"]);
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_routes_are_off_person_only_and_service_only_and_a_link_starts_safe() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    store.provision_scope("bob").await.unwrap();
    let api = start(store.clone(), true, None).await;
    let a = api.addr;
    // off by default
    let (s, v) = json_http(a, "GET", "/v1/pim/sync/links", ALICE, None).await;
    assert_eq!((s, v["detail"].as_str()), (404, Some("pim.sync_disabled")));
    flag(&db, true).await;
    let new =
        json!({"kind": "google", "remote_ref": "work@group.example.test", "account_ref": "acc-1"});
    // a service, an agent token: not a person
    assert_eq!(
        json_http(a, "POST", "/v1/pim/sync/links", RUNNER, Some(&new))
            .await
            .0,
        403
    );
    assert_eq!(
        json_http(a, "POST", "/v1/pim/sync/links", AGENT, Some(&new))
            .await
            .0,
        403
    );
    // a person creates one: disabled, read, quiet, held, in preview
    let (s, l) = json_http(a, "POST", "/v1/pim/sync/links", ALICE, Some(&new)).await;
    assert_eq!(s, 201, "{l}");
    let id = l["id"].as_str().unwrap().to_string();
    assert_eq!(
        (
            l["enabled"].as_bool(),
            l["direction"].as_str(),
            l["notify"].as_str(),
            l["invited"].as_str(),
            l["dry_run"].as_bool()
        ),
        (
            Some(false),
            Some("read"),
            Some("suppress"),
            Some("hold"),
            Some(true)
        )
    );
    assert!(l.to_string().find("secret").is_none() && l.to_string().find("token").is_none());
    assert_eq!(
        json_http(a, "POST", "/v1/pim/sync/links", ALICE, Some(&new))
            .await
            .0,
        409,
        "the same remote twice"
    );
    assert_eq!(
        json_http(
            a,
            "POST",
            "/v1/pim/sync/links",
            ALICE,
            Some(&json!({"kind": "ftp", "remote_ref": "x"}))
        )
        .await
        .0,
        422
    );
    // another person never sees it, and cannot touch it
    let (_, v) = json_http(a, "GET", "/v1/pim/sync/links", BOB, None).await;
    assert_eq!(v["links"].as_array().unwrap().len(), 0);
    assert_eq!(
        json_http(
            a,
            "PATCH",
            &format!("/v1/pim/sync/links/{id}"),
            BOB,
            Some(&json!({"enabled": true}))
        )
        .await
        .0,
        404
    );
    // the runner sees only enabled links; a person is not the runner
    assert_eq!(
        json_http(a, "GET", "/v1/pim/sync/runner/links", ALICE, None)
            .await
            .0,
        403
    );
    let (_, v) = json_http(a, "GET", "/v1/pim/sync/runner/links", RUNNER, None).await;
    assert_eq!(v["links"].as_array().unwrap().len(), 0);
    let (s, _) = json_http(
        a,
        "PATCH",
        &format!("/v1/pim/sync/links/{id}"),
        ALICE,
        Some(&json!({"enabled": true})),
    )
    .await;
    assert_eq!(s, 200);
    let (_, v) = json_http(a, "GET", "/v1/pim/sync/runner/links", RUNNER, None).await;
    assert_eq!(v["links"].as_array().unwrap().len(), 1);
    // write only after a preview has run
    let (s, v) = json_http(
        a,
        "PATCH",
        &format!("/v1/pim/sync/links/{id}"),
        ALICE,
        Some(&json!({"direction": "both"})),
    )
    .await;
    assert_eq!(
        (s, v["detail"].as_str()),
        (409, Some("pim.sync.dry_run_first"))
    );
    let (s, v) = json_http(
        a,
        "PATCH",
        &format!("/v1/pim/sync/links/{id}"),
        ALICE,
        Some(&json!({"dry_run": false})),
    )
    .await;
    assert_eq!(
        (s, v["detail"].as_str()),
        (409, Some("pim.sync.dry_run_first"))
    );
    let rep = json!({"mode": "dry_run", "report": {"created": 2, "updated": 1}, "error": null});
    assert_eq!(
        json_http(
            a,
            "POST",
            &format!("/v1/pim/sync/runner/{id}/runs"),
            RUNNER,
            Some(&rep)
        )
        .await
        .0,
        200
    );
    let (s, v) = json_http(
        a,
        "PATCH",
        &format!("/v1/pim/sync/links/{id}"),
        ALICE,
        Some(&json!({"direction": "both", "notify": "suppress"})),
    )
    .await;
    assert_eq!((s, v["direction"].as_str()), (200, Some("both")));
    assert_eq!(
        json_http(
            a,
            "PATCH",
            &format!("/v1/pim/sync/links/{id}"),
            ALICE,
            Some(&json!({"direction": "sideways"}))
        )
        .await
        .0,
        422
    );
    // the state the runner keeps, and what the person sees of it
    let st = json!({"first_sync_done": true, "objects": {"u1": {}, "u2": {}}, "failures": 0, "not_before": null});
    assert_eq!(
        json_http(
            a,
            "PUT",
            &format!("/v1/pim/sync/runner/{id}/state"),
            RUNNER,
            Some(&st)
        )
        .await
        .0,
        200
    );
    let (_, back) = json_http(
        a,
        "GET",
        &format!("/v1/pim/sync/runner/{id}/state"),
        RUNNER,
        None,
    )
    .await;
    assert_eq!(back["state"]["objects"].as_object().unwrap().len(), 2);
    let (s, v) = json_http(a, "GET", &format!("/v1/pim/sync/links/{id}"), ALICE, None).await;
    assert_eq!(s, 200);
    assert_eq!(
        (
            v["state"]["objects"].as_u64(),
            v["runs"][0]["report"]["created"].as_u64()
        ),
        (Some(2), Some(2))
    );
    assert_eq!(
        json_http(a, "GET", &format!("/v1/pim/sync/links/{id}"), BOB, None)
            .await
            .0,
        404
    );
    // a held invitation is confirmed by the person, for that very change
    assert_eq!(
        json_http(
            a,
            "POST",
            &format!("/v1/pim/sync/links/{id}/confirm"),
            ALICE,
            Some(&json!({"uid": "u1", "what": "abc"}))
        )
        .await
        .0,
        200
    );
    let (_, v) = json_http(
        a,
        "GET",
        &format!("/v1/pim/sync/runner/{id}/confirmed"),
        RUNNER,
        None,
    )
    .await;
    assert_eq!(v["confirmed"], json!([["u1", "abc"]]));
    // the journal port: the runner reads, with origins; a person does not
    let cal = cal_of(&db, "alice").await;
    store
        .put_object(
            cal,
            "e.ics",
            &event("e@example.test", "Standup"),
            &Cond::default(),
            "api:alice",
        )
        .await
        .unwrap();
    assert_eq!(
        json_http(
            a,
            "GET",
            &format!("/v1/pim/sync/runner/{id}/journal?after=0"),
            ALICE,
            None
        )
        .await
        .0,
        403
    );
    let (_, v) = json_http(
        a,
        "GET",
        &format!("/v1/pim/sync/runner/{id}/journal?after=0"),
        RUNNER,
        None,
    )
    .await;
    let c = &v["changes"][0];
    assert_eq!(
        (c["uid"].as_str(), c["origin"].as_str(), c["op"].as_str()),
        (Some("e@example.test"), Some("person"), Some("put"))
    );
    assert!(c["ics"].as_str().unwrap().contains("Standup"));
    let (_, v) = json_http(
        a,
        "GET",
        &format!("/v1/pim/sync/runner/{id}/objects/e%40example.test"),
        RUNNER,
        None,
    )
    .await;
    assert!(v["ics"].as_str().unwrap().contains("UID:e@example.test"));
    // switched off again: everything answers 404
    flag(&db, false).await;
    assert_eq!(
        json_http(a, "GET", "/v1/pim/sync/runner/links", RUNNER, None)
            .await
            .0,
        404
    );
    // deleting a link takes its state and audit with it
    flag(&db, true).await;
    assert_eq!(
        json_http(
            a,
            "DELETE",
            &format!("/v1/pim/sync/links/{id}"),
            ALICE,
            None
        )
        .await
        .0,
        200
    );
    let n: i64 = db.admin.query_one("SELECT (SELECT count(*) FROM pim.sync_state) + (SELECT count(*) FROM pim.sync_run) + (SELECT count(*) FROM pim.sync_confirm)", &[]).await.unwrap().get(0);
    assert_eq!(n, 0);
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn conflict_copies_are_listed_for_the_person() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let api = start(store.clone(), true, None).await;
    flag(&db, true).await;
    let (_, l) = json_http(
        api.addr,
        "POST",
        "/v1/pim/sync/links",
        ALICE,
        Some(&json!({"kind": "google", "remote_ref": "w"})),
    )
    .await;
    let id = l["id"].as_str().unwrap();
    let cal = cal_of(&db, "alice").await;
    let mut copy =
        String::from_utf8(event("copy-1@example.test", "Conflict copy: Standup")).unwrap();
    copy = copy.replace(
        "END:VEVENT",
        "X-ERI-CONFLICT-OF:orig@example.test\r\nX-ERI-NO-SYNC:TRUE\r\nEND:VEVENT",
    );
    store
        .sync_conflict_copy(cal, "copy-1@example.test", copy.as_bytes(), id)
        .await
        .unwrap();
    let (_, v) = json_http(
        api.addr,
        "GET",
        &format!("/v1/pim/sync/links/{id}"),
        ALICE,
        None,
    )
    .await;
    assert_eq!(
        v["conflict_copies"],
        json!([{"uid": "copy-1@example.test", "of": "orig@example.test"}])
    );
    let _: Value = v;
    db.drop().await;
}
