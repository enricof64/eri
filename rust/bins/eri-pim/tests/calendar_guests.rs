// SPDX-License-Identifier: MPL-2.0
//! `/v1/calendar` guests and linked people: written held, invited only with `send_invitations`, never duplicated on a calendar a remote
//! server schedules. Every test runs with a RECORDING sender in a service whose scheduling is fully `live`, so anything that could send
//! does, and the recorder shows it. Invented addresses. Needs `ERI_PIM_TEST_DSN`.

mod common;
use common::*;
use eri_pim_sched::gate::Mode;
use eri_pim_sched::outbound::Recorder;
use eri_pim_server::sched::Sched;
use serde_json::{Value, json};
use std::sync::Arc;

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

const PERSON: [(&str, &str); 2] = [("x-eri-person", "alice"), ("x-eri-via", "oidc")];
const LIVE_SINCE: &str = "2026-12-01T00:00:00Z";
const ME: &str = "alice@home.example.test";
const ADA: &str = "ada@home.example.test";
const BEN: &str = "ben@home.example.test";

struct W {
    db: Db,
    api: Running,
    rec: Arc<Recorder>,
    cal: i64,
}

async fn world() -> W {
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let cal = store
        .calendar_at("alice", "alice", "calendar")
        .await
        .unwrap()
        .unwrap()
        .id;
    db.admin
        .execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[])
        .await
        .unwrap();
    db.admin
        .execute(
            "UPDATE brain_settings SET value = $1::text::jsonb WHERE key = 'pim.scheduling'",
            &[&json!({"enabled": true, "live_since": LIVE_SINCE}).to_string()],
        )
        .await
        .unwrap();
    let rec = Arc::new(Recorder::default());
    let mut s = Sched::off(store.clone());
    s.mode = Mode::Live;
    s.hosted_domains = vec!["home.example.test".into()];
    s.outbound = rec.clone();
    s.now = Arc::new(|| {
        chrono::DateTime::parse_from_rfc3339("2027-01-15T09:00:00Z")
            .unwrap()
            .into()
    });
    let api = start_full(store, true, None, 300.0, Arc::new(s)).await;
    W { db, api, rec, cal }
}

async fn call(w: &W, m: &str, path: &str, b: Option<Value>) -> (u16, Value) {
    json_http(w.api.addr, m, path, &PERSON, b.as_ref()).await
}

fn ev(extra: Value) -> Value {
    let mut b = json!({"summary": "Studio review", "start": "2027-03-02T10:00:00Z", "end": "2027-03-02T11:00:00Z", "user_id": "alice"});
    for (k, v) in extra.as_object().unwrap() {
        b[k] = v.clone();
    }
    b
}

async fn raw_of(w: &W, uid: &str) -> String {
    let r: Vec<u8> =
        w.db.admin
            .query_one("SELECT raw FROM pim.cal_object WHERE uid = $1", &[&uid])
            .await
            .unwrap()
            .get(0);
    String::from_utf8(r).unwrap()
}

async fn contact(w: &W, first: &str) -> i64 {
    let (st, v) = call(
        w,
        "POST",
        "/v1/crm/contacts",
        Some(json!({"first_name": first, "last_name": "Example", "user_id": "alice"})),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    v["id"].as_i64().unwrap()
}

#[tokio::test(flavor = "multi_thread")]
async fn guests_are_written_held_and_invited_only_when_the_flag_says_so_once() {
    need_pg!();
    let w = world().await;
    let (st, v) = call(
        &w,
        "POST",
        "/v1/calendar/events",
        Some(ev(
            json!({"organizer": ME, "attendees": [{"email": ADA, "name": "Ada"}, {"email": BEN}]}),
        )),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    let uid = v["uid"].as_str().unwrap().to_string();
    // no flag: nothing left, the answer says so, the guests are listed and marked as not invited
    assert!(w.rec.sent().is_empty());
    assert_eq!(
        (
            v["send_invitations"].clone(),
            v["invitations"]["held"].clone(),
            v["invitations"]["sent"].clone()
        ),
        (json!(false), json!(2), json!(0))
    );
    assert_eq!(v["attendees"].as_array().unwrap().len(), 2);
    assert_eq!(v["attendees"][0]["email"], ADA);
    assert_eq!(v["attendees"][0]["name"], "Ada");
    assert_eq!(v["attendees"][0]["held"], true);
    let raw = raw_of(&w, &uid).await;
    assert_eq!(raw.matches("SCHEDULE-AGENT=CLIENT").count(), 2, "{raw}");
    // the list shows them too
    let (_, l) = call(
        &w,
        "GET",
        "/v1/calendar/events?start=2027-03-01&end=2027-03-05&user_id=alice",
        None,
    )
    .await;
    let e = l["events"]
        .as_array()
        .unwrap()
        .iter()
        .find(|e| e["uid"] == uid.as_str())
        .unwrap();
    assert_eq!(e["attendees"].as_array().unwrap().len(), 2);
    // an edit without the flag tells nobody either
    let (st, v) = call(&w, "PATCH", &format!("/v1/calendar/events/{uid}"), Some(json!({"summary": "Studio review (moved)", "start": "2027-03-02T14:00:00Z", "end": "2027-03-02T15:00:00Z", "user_id": "alice"}))).await;
    assert_eq!(st, 200, "{v}");
    assert!(w.rec.sent().is_empty());
    // the flag releases the held guests: each is invited exactly once
    let (st, v) = call(
        &w,
        "PATCH",
        &format!("/v1/calendar/events/{uid}"),
        Some(json!({"send_invitations": true, "user_id": "alice"})),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(
        (
            v["send_invitations"].clone(),
            v["invitations"]["sent"].clone(),
            v["invitations"]["held"].clone()
        ),
        (json!(true), json!(2), json!(0))
    );
    assert_eq!(w.rec.sent().len(), 2);
    assert!(!raw_of(&w, &uid).await.contains("SCHEDULE-AGENT"));
    // the same request again sends nothing more
    let (st, _) = call(
        &w,
        "PATCH",
        &format!("/v1/calendar/events/{uid}"),
        Some(json!({"send_invitations": true, "user_id": "alice"})),
    )
    .await;
    assert_eq!(st, 200);
    assert_eq!(w.rec.sent().len(), 2);
    // a guest added later without the flag is held again; removing one without the flag sends no cancellation
    let (st, v) = call(&w, "PATCH", &format!("/v1/calendar/events/{uid}"), Some(json!({"attendees": [{"email": ADA}, {"email": "cleo@home.example.test"}], "user_id": "alice"}))).await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["invitations"]["held"], 1);
    assert_eq!(w.rec.sent().len(), 2);
    let statuses: Vec<(String, bool)> = v["attendees"]
        .as_array()
        .unwrap()
        .iter()
        .map(|a| {
            (
                a["email"].as_str().unwrap().into(),
                a["held"].as_bool().unwrap(),
            )
        })
        .collect();
    assert_eq!(
        statuses,
        vec![(ADA.into(), false), ("cleo@home.example.test".into(), true)]
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_new_event_with_the_flag_invites_at_once_and_a_linked_person_never_does() {
    need_pg!();
    let w = world().await;
    let dora = contact(&w, "Dora").await;
    let (st, v) = call(&w, "POST", "/v1/calendar/events", Some(ev(json!({"organizer": ME, "send_invitations": true, "attendees": [{"email": ADA}], "linked_people": [{"id": dora, "name": "ignored by the server"}]})))).await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["invitations"]["sent"], 1);
    let sent = w.rec.sent();
    assert_eq!(sent.len(), 1);
    assert_eq!(
        sent[0].envelope_to,
        vec![ADA.to_string()],
        "the linked person got nothing"
    );
    // the person is named by the card, not by the request; the event carries a link, not an ATTENDEE
    assert_eq!(v["linked_people"][0]["id"], dora);
    assert_eq!(v["linked_people"][0]["name"], "Dora Example");
    let uid = v["uid"].as_str().unwrap();
    let raw = raw_of(&w, uid).await;
    assert!(raw.contains("X-ERI-LINKED-PERSON:urn:eri:person:"), "{raw}");
    assert_eq!(raw.matches("ATTENDEE").count(), 1);
    // the derived index was kept by the write
    let n: i64 =
        w.db.admin
            .query_one(
                "SELECT count(*) FROM pim.event_person_link WHERE person_id = $1",
                &[&dora],
            )
            .await
            .unwrap()
            .get(0);
    assert_eq!(n, 1);
    // linking alone (with the flag too) is not an invitation
    let (st, v) = call(
        &w,
        "POST",
        "/v1/calendar/events",
        Some(ev(
            json!({"organizer": ME, "send_invitations": true, "linked_people": [{"id": dora}]}),
        )),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(w.rec.sent().len(), 1);
    // somebody who is not a contact is refused, not skipped; a list that is replaced with [] unlinks
    let (st, _) = call(
        &w,
        "POST",
        "/v1/calendar/events",
        Some(ev(json!({"linked_people": [{"id": 99999}]}))),
    )
    .await;
    assert_eq!(st, 422);
    let uid2 = v["uid"].as_str().unwrap();
    let (st, v) = call(
        &w,
        "PATCH",
        &format!("/v1/calendar/events/{uid2}"),
        Some(json!({"linked_people": [], "user_id": "alice"})),
    )
    .await;
    assert_eq!(st, 200);
    assert_eq!(v["linked_people"], json!([]));
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn bad_guests_and_flags_are_refused_and_nothing_is_written() {
    need_pg!();
    let w = world().await;
    for b in [
        json!({"attendees": [{"email": "ada@home.example.test\r\nATTENDEE:mailto:evil@home.example.test"}]}),
        json!({"attendees": [{"email": ADA, "name": "Ada\";SCHEDULE-AGENT=SERVER;X=\""}]}),
        json!({"attendees": [{"email": "no-address"}]}),
        json!({"attendees": "ada"}),
        json!({"send_invitations": "yes"}),
        json!({"organizer": "a b"}),
    ] {
        let (st, v) = call(&w, "POST", "/v1/calendar/events", Some(ev(b.clone()))).await;
        assert_eq!(st, 422, "{b} {v}");
    }
    let n: i64 =
        w.db.admin
            .query_one("SELECT count(*) FROM pim.cal_object", &[])
            .await
            .unwrap()
            .get(0);
    assert_eq!(n, 0);
    assert!(w.rec.sent().is_empty());
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_calendar_a_remote_server_schedules_is_never_invited_from_here() {
    need_pg!();
    let w = world().await;
    let store = w.db.store();
    store
        .sync_link_create(&eri_pim_store::sync::NewLink {
            id: "lnk-test-1".into(),
            calendar_id: w.cal,
            owner_scope: "alice".into(),
            kind: "google".into(),
            remote_ref: "remote-1".into(),
            account_ref: "acct-1".into(),
            base_url: String::new(),
        })
        .await
        .unwrap();
    let patch = |notify: &str| eri_pim_store::sync::LinkPatch {
        enabled: Some(true),
        direction: Some("both".into()),
        notify: Some(notify.into()),
        ..Default::default()
    };
    store
        .sync_link_patch("lnk-test-1", &patch("suppress"))
        .await
        .unwrap();
    // the remote is told to stay quiet: guests are written held, and even the flag makes no message HERE (the remote schedules)
    let (st, v) = call(
        &w,
        "POST",
        "/v1/calendar/events",
        Some(ev(
            json!({"organizer": ME, "send_invitations": true, "attendees": [{"email": ADA}]}),
        )),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(
        (
            v["invitations"]["remote_schedules"].clone(),
            v["invitations"]["sent"].clone()
        ),
        (json!(true), json!(0))
    );
    assert!(w.rec.sent().is_empty());
    // a link that lets the remote notify: new guests without the flag are refused (the remote would write to them)
    store
        .sync_link_patch("lnk-test-1", &patch("remote_schedules"))
        .await
        .unwrap();
    let (st, v) = call(
        &w,
        "POST",
        "/v1/calendar/events",
        Some(ev(json!({"attendees": [{"email": BEN}]}))),
    )
    .await;
    assert_eq!(st, 409, "{v}");
    let n: i64 =
        w.db.admin
            .query_one("SELECT count(*) FROM pim.cal_object", &[])
            .await
            .unwrap()
            .get(0);
    assert_eq!(n, 1);
    // with no guests nothing changes
    let (st, _) = call(
        &w,
        "POST",
        "/v1/calendar/events",
        Some(ev(json!({"summary": "Solo"}))),
    )
    .await;
    assert_eq!(st, 200);
    assert!(w.rec.sent().is_empty());
    w.db.drop().await;
}
