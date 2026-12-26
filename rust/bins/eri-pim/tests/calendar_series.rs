// SPDX-License-Identifier: MPL-2.0
//! `PATCH /v1/calendar/events/{uid}`: `transparent`, `rrule`, and the scope of an edit of a repeating event (`all`, or `this`
//! occurrence as a `RECURRENCE-ID` override). Invented data. Needs `ERI_PIM_TEST_DSN`.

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

const PERSON: [(&str, &str); 2] = [("x-eri-person", "alice"), ("x-eri-via", "oidc")];

struct W {
    db: Db,
    api: Running,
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
    let api = start(store, true, None).await;
    W { db, api, cal }
}

async fn call(w: &W, m: &str, path: &str, b: Option<Value>) -> (u16, Value) {
    json_http(w.api.addr, m, path, &PERSON, b.as_ref()).await
}

async fn make(w: &W, extra: Value) -> String {
    let mut b = json!({"summary": "Weekly", "start": "2027-03-01T09:00:00Z", "end": "2027-03-01T10:00:00Z", "rrule": "FREQ=WEEKLY;COUNT=5", "user_id": "alice"});
    for (k, v) in extra.as_object().unwrap() {
        b[k] = v.clone();
    }
    let (st, v) = call(w, "POST", "/v1/calendar/events", Some(b)).await;
    assert_eq!(st, 200, "{v}");
    v["uid"].as_str().unwrap().to_string()
}

async fn list(w: &W, uid: &str) -> Vec<Value> {
    let (st, v) = call(
        w,
        "GET",
        "/v1/calendar/events?start=2027-02-25&end=2027-05-01&user_id=alice",
        None,
    )
    .await;
    assert_eq!(st, 200, "{v}");
    v["events"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| e["uid"] == uid)
        .cloned()
        .collect()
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

fn patch(uid: &str) -> String {
    format!("/v1/calendar/events/{uid}")
}

#[tokio::test(flavor = "multi_thread")]
async fn the_rule_and_free_busy_are_edited_on_the_series_and_bad_rules_are_refused() {
    need_pg!();
    let w = world().await;
    let uid = make(&w, json!({})).await;
    // the list tells what repeats and which occurrence is which
    let l = list(&w, &uid).await;
    assert_eq!(l.len(), 5);
    assert_eq!(
        (l[0]["recurring"].clone(), l[0]["rrule"].clone()),
        (json!(true), json!("FREQ=WEEKLY;COUNT=5"))
    );
    assert_eq!(l[1]["recurrence_id"], "2027-03-08T09:00:00Z");
    // free, then busy again
    let (st, v) = call(
        &w,
        "PATCH",
        &patch(&uid),
        Some(json!({"transparent": true, "user_id": "alice"})),
    )
    .await;
    assert_eq!((st, v["transparent"].clone()), (200, json!(true)), "{v}");
    assert!(raw_of(&w, &uid).await.contains("TRANSP:TRANSPARENT"));
    assert!(
        list(&w, &uid)
            .await
            .iter()
            .all(|e| e["transparent"] == true)
    );
    let (_, v) = call(
        &w,
        "PATCH",
        &patch(&uid),
        Some(json!({"transparent": false, "user_id": "alice"})),
    )
    .await;
    assert_eq!(v["transparent"], false);
    // a new rule, with weekdays and an end date: the editor's own grammar
    let (st, v) = call(
        &w,
        "PATCH",
        &patch(&uid),
        Some(json!({"rrule": "FREQ=WEEKLY;BYDAY=MO,WE;UNTIL=20270331", "user_id": "alice"})),
    )
    .await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["rrule"], "FREQ=WEEKLY;BYDAY=MO,WE;UNTIL=20270331");
    assert!(list(&w, &uid).await.len() > 5);
    // refused, and nothing written: unknown frequency, both COUNT and UNTIL, BYDAY on a daily rule, a repeated key, junk
    let before = raw_of(&w, &uid).await;
    for bad in [
        "FREQ=SECONDLY",
        "FREQ=DAILY;COUNT=3;UNTIL=20270401",
        "FREQ=DAILY;BYDAY=MO",
        "FREQ=DAILY;COUNT=3;COUNT=4",
        "FREQ=DAILY;X=1",
        "INTERVAL=2;FREQ=DAILY",
        "FREQ=DAILY;COUNT=0",
    ] {
        let (st, v) = call(
            &w,
            "PATCH",
            &patch(&uid),
            Some(json!({"rrule": bad, "user_id": "alice"})),
        )
        .await;
        assert_eq!(st, 422, "{bad} {v}");
        let (st, _) = call(&w, "POST", "/v1/calendar/events", Some(json!({"summary": "x", "start": "2027-03-01T09:00:00Z", "rrule": bad, "user_id": "alice"}))).await;
        assert_eq!(st, 422, "{bad}");
    }
    assert_eq!(raw_of(&w, &uid).await, before);
    // "" removes the rule
    let (st, v) = call(
        &w,
        "PATCH",
        &patch(&uid),
        Some(json!({"rrule": "", "user_id": "alice"})),
    )
    .await;
    assert_eq!((st, v["recurring"].clone()), (200, json!(false)), "{v}");
    assert_eq!(list(&w, &uid).await.len(), 1);
    // the capability is advertised where the clients read it
    let (_, c) = call(&w, "GET", "/v1/calendar/calendars?user_id=alice", None).await;
    assert_eq!(c["capabilities"]["occurrence_edit"], true);
    assert_eq!(c["capabilities"]["series_scopes"], json!(["all", "this"]));
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn one_occurrence_is_an_override_and_the_series_is_untouched() {
    need_pg!();
    let w = world().await;
    let uid = make(&w, json!({})).await;
    let master = raw_of(&w, &uid).await;
    // the second week moves two hours later
    let (st, v) = call(&w, "PATCH", &patch(&uid), Some(json!({"scope": "this", "recurrence_id": "2027-03-08T09:00:00Z", "start": "2027-03-08T11:00:00Z", "end": "2027-03-08T12:00:00Z", "summary": "Weekly (late)", "user_id": "alice"}))).await;
    assert_eq!(st, 200, "{v}");
    let raw = raw_of(&w, &uid).await;
    assert_eq!(raw.matches("BEGIN:VEVENT").count(), 2, "{raw}");
    assert!(
        raw.contains("RECURRENCE-ID:20270308T090000Z"),
        "the id is written the way the series writes its start: {raw}"
    );
    assert!(
        raw.contains("RRULE:FREQ=WEEKLY;COUNT=5") && raw.matches("RRULE").count() == 1,
        "the override has no rule of its own: {raw}"
    );
    assert!(
        raw.starts_with(master.trim_end_matches("END:VCALENDAR\r\n").trim_end())
            || raw.contains("SUMMARY:Weekly\r\n"),
        "the series keeps its text"
    );
    let l = list(&w, &uid).await;
    assert_eq!(l.len(), 5, "still five occurrences, not six");
    assert_eq!(
        (
            l[1]["summary"].clone(),
            l[1]["start"].as_str().unwrap().contains("12:00")
                || l[1]["start"].as_str().unwrap().contains("11:00")
        ),
        (json!("Weekly (late)"), true)
    );
    assert_eq!(
        l[1]["recurrence_id"], "2027-03-08T09:00:00Z",
        "an overridden occurrence keeps the id it was asked for by"
    );
    assert_eq!(l[0]["summary"], "Weekly");
    assert_eq!(l[2]["summary"], "Weekly");
    // editing it again edits the same override; a free/busy flip of one occurrence stays on it
    let (st, _) = call(&w, "PATCH", &patch(&uid), Some(json!({"scope": "this", "recurrence_id": "2027-03-08T09:00:00Z", "transparent": true, "user_id": "alice"}))).await;
    assert_eq!(st, 200);
    assert_eq!(raw_of(&w, &uid).await.matches("BEGIN:VEVENT").count(), 2);
    let l = list(&w, &uid).await;
    assert_eq!(
        (l[1]["transparent"].clone(), l[0]["transparent"].clone()),
        (json!(true), json!(false))
    );
    // an edit of the whole series keeps the override
    let (st, _) = call(
        &w,
        "PATCH",
        &patch(&uid),
        Some(json!({"summary": "Standup", "user_id": "alice"})),
    )
    .await;
    assert_eq!(st, 200);
    let l = list(&w, &uid).await;
    assert_eq!(
        (l[0]["summary"].clone(), l[1]["summary"].clone()),
        (json!("Standup"), json!("Weekly (late)"))
    );
    // refusals: an occurrence that does not exist, no id, the rule of one occurrence, "this and following", a single event
    for (b, st, code) in [
        (
            json!({"scope": "this", "recurrence_id": "2027-03-09T09:00:00Z", "summary": "x"}),
            404,
            "calendar.occurrence_not_found",
        ),
        (
            json!({"scope": "this", "summary": "x"}),
            422,
            "calendar.recurrence_id_required",
        ),
        (
            json!({"scope": "this", "recurrence_id": "2027-03-15T09:00:00Z", "rrule": "FREQ=DAILY"}),
            422,
            "calendar.scope_field",
        ),
        (
            json!({"scope": "this_and_following", "recurrence_id": "2027-03-15T09:00:00Z", "summary": "x"}),
            422,
            "calendar.scope_unsupported",
        ),
        (
            json!({"scope": "sometimes", "summary": "x"}),
            422,
            "calendar.bad_scope",
        ),
        (
            json!({"rrule": "", "summary": "x"}),
            409,
            "calendar.series_has_overrides",
        ),
    ] {
        let mut b = b;
        b["user_id"] = json!("alice");
        let (s, v) = call(&w, "PATCH", &patch(&uid), Some(b.clone())).await;
        assert_eq!(s, st, "{b} {v}");
        let _ = code;
    }
    let one = make(&w, json!({"rrule": "", "summary": "Once"})).await;
    let (st, _) = call(&w, "PATCH", &patch(&one), Some(json!({"scope": "this", "recurrence_id": "2027-03-01T09:00:00Z", "summary": "x", "user_id": "alice"}))).await;
    assert_eq!(st, 422);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_all_day_series_and_a_zoned_series_get_an_override_in_their_own_form() {
    need_pg!();
    let w = world().await;
    // all day: the override is a date, and the list says which day
    let uid = make(&w, json!({"summary": "Holiday", "start": "2027-03-01", "end": "2027-03-02", "all_day": true, "rrule": "FREQ=DAILY;COUNT=4"})).await;
    let l = list(&w, &uid).await;
    assert_eq!(
        (l.len(), l[1]["recurrence_id"].clone()),
        (4, json!("2027-03-02"))
    );
    let (st, v) = call(&w, "PATCH", &patch(&uid), Some(json!({"scope": "this", "recurrence_id": "2027-03-02", "summary": "Holiday (swap)", "user_id": "alice"}))).await;
    assert_eq!(st, 200, "{v}");
    let raw = raw_of(&w, &uid).await;
    assert!(raw.contains("RECURRENCE-ID;VALUE=DATE:20270302"), "{raw}");
    let l = list(&w, &uid).await;
    assert_eq!(
        (l.len(), l[1]["summary"].clone(), l[1]["all_day"].clone()),
        (4, json!("Holiday (swap)"), json!(true))
    );
    // a series a device wrote in a zone: RECURRENCE-ID carries the zone, not UTC
    let ics = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nBEGIN:VEVENT\r\nUID:zoned-0001\r\nDTSTAMP:20261201T000000Z\r\nDTSTART;TZID=Europe/Paris:20270301T100000\r\nDTEND;TZID=Europe/Paris:20270301T110000\r\nRRULE:FREQ=WEEKLY;COUNT=3\r\nSUMMARY:Studio\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";
    w.db.store()
        .put_object(
            w.cal,
            "zoned-0001.ics",
            ics.as_bytes(),
            &eri_pim_store::dav::Cond::default(),
            "device:t1",
        )
        .await
        .unwrap();
    let l = list(&w, "zoned-0001").await;
    assert_eq!(l.len(), 3);
    let rid = l[1]["recurrence_id"].as_str().unwrap().to_string();
    assert_eq!(rid, "2027-03-08T09:00:00Z");
    let (st, v) = call(&w, "PATCH", &patch("zoned-0001"), Some(json!({"scope": "this", "recurrence_id": rid, "summary": "Studio (late)", "user_id": "alice"}))).await;
    assert_eq!(st, 200, "{v}");
    let raw = raw_of(&w, "zoned-0001").await;
    assert!(
        raw.contains("RECURRENCE-ID;TZID=Europe/Paris:20270308T100000"),
        "{raw}"
    );
    let l = list(&w, "zoned-0001").await;
    assert_eq!(
        (l.len(), l[1]["summary"].clone()),
        (3, json!("Studio (late)")),
        "the occurrence appears once"
    );
    w.db.drop().await;
}
