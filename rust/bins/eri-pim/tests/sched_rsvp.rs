// SPDX-License-Identifier: MPL-2.0
//! The answer an attendee sends from ERI (`POST /v1/pim/sched/rsvp`): their own copy records it as data, and one iTIP REPLY goes to the
//! organizer through the ledger and the same switches as an invitation. A recording sender is installed: it shows exactly what left.
//! Invented data. Needs `ERI_PIM_TEST_DSN`.

mod common;
use common::*;
use eri_pim_sched::gate::Mode;
use eri_pim_sched::imip;
use eri_pim_sched::outbound::Recorder;
use eri_pim_server::sched::Sched;
use eri_pim_store::dav::Cond;
use serde_json::json;
use std::sync::Arc;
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
const SVC: [(&str, &str); 2] = [("x-eri-person", "mailer"), ("x-eri-actor-kind", "service")];

struct W {
    db: Db,
    store: eri_pim_store::Store,
    rec: Arc<Recorder>,
    sched: Arc<Sched>,
    cal: i64,
}

async fn world(mode: Mode) -> W {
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
        .execute(
            "UPDATE brain_settings SET value = $1::text::jsonb WHERE key = 'pim.scheduling'",
            &[&json!({"enabled": true, "live_since": "2026-12-01T00:00:00Z"}).to_string()],
        )
        .await
        .unwrap();
    let rec = Arc::new(Recorder::default());
    let mut s = Sched::off(store.clone());
    s.mode = mode;
    s.hosted_domains = vec!["home.example.test".into()];
    s.addresses = vec![("alice".into(), "alice@home.example.test".into())];
    s.outbound = rec.clone();
    s.now = Arc::new(|| {
        chrono::DateTime::parse_from_rfc3339("2027-01-15T09:00:00Z")
            .unwrap()
            .into()
    });
    W {
        db,
        store,
        rec,
        sched: Arc::new(s),
        cal,
    }
}

fn invitation(uid: &str, org: &str, attendee: &str) -> Vec<u8> {
    format!("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20270110T080000Z\r\nCREATED:20270110T080000Z\r\nDTSTART:20270301T100000Z\r\nDTEND:20270301T110000Z\r\nSUMMARY:Planning\r\nSEQUENCE:0\r\nORGANIZER:mailto:{org}\r\nATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:{attendee}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").into_bytes()
}

/// An event an outsider invited alice to, already accepted into her calendar (so the organizer is a correspondent).
async fn held(w: &W, uid: &str, org: &str) {
    w.store
        .put_object(
            w.cal,
            &format!("{uid}.ics"),
            &invitation(uid, org, "alice@home.example.test"),
            &Cond::default(),
            "itip:test",
        )
        .await
        .unwrap();
    let id = w
        .store
        .inbox_insert("alice", uid, "REQUEST", org, b"x")
        .await
        .unwrap();
    assert!(w.store.inbox_close("alice", id, "applied").await.unwrap());
}

async fn rsvp(
    api: &Running,
    who: &[(&str, &str)],
    uid: &str,
    partstat: &str,
) -> (u16, serde_json::Value) {
    json_http(
        api.addr,
        "POST",
        "/v1/pim/sched/rsvp",
        who,
        Some(&json!({"uid": uid, "partstat": partstat})),
    )
    .await
}

async fn n(w: &W, sql: &str) -> i64 {
    w.db.admin.query_one(sql, &[]).await.unwrap().get(0)
}

#[tokio::test(flavor = "multi_thread")]
async fn an_answer_is_recorded_and_sent_once_to_the_organizer_only() {
    need_pg!();
    let w = world(Mode::Live).await;
    let api = start_full(w.store.clone(), true, None, 300.0, w.sched.clone()).await;
    held(&w, "r-1", "org@example.test").await;
    // an agent and a service never answer for a person; bad input is refused
    for h in [&AGENT[..], &SVC[..]] {
        assert_eq!(rsvp(&api, h, "r-1", "ACCEPTED").await.0, 403);
    }
    assert_eq!(rsvp(&api, &PERSON, "r-1", "MAYBE").await.0, 422);
    assert_eq!(rsvp(&api, &PERSON, "nope", "ACCEPTED").await.0, 404);
    assert!(w.rec.sent().is_empty());

    let (s, b) = rsvp(&api, &PERSON, "r-1", "accepted").await;
    assert_eq!((s, b["answer"].clone()), (200, json!("sent")), "{b}");
    let sent = w.rec.sent();
    assert_eq!(sent.len(), 1);
    assert_eq!(sent[0].envelope_to, vec!["org@example.test".to_string()]);
    assert_eq!(sent[0].envelope_from, "alice@home.example.test");
    let found = imip::extract(&sent[0].mime).expect("a calendar part");
    assert_eq!(found.announced_method, "REPLY");
    let ics = String::from_utf8(found.ics).unwrap();
    assert!(
        ics.contains("METHOD:REPLY")
            && ics.contains("PARTSTAT=ACCEPTED")
            && ics.contains("mailto:alice@home.example.test"),
        "{ics}"
    );
    // her own copy records it, and it is not marked for invitations
    let r =
        w.db.admin
            .query_one(
                "SELECT raw, sched_mode FROM pim.cal_object WHERE uid = 'r-1'",
                &[],
            )
            .await
            .unwrap();
    assert!(
        String::from_utf8(r.get::<_, Vec<u8>>(0))
            .unwrap()
            .contains("PARTSTAT=ACCEPTED")
    );
    assert_eq!(r.get::<_, String>(1), "none");
    assert_eq!(n(&w, "SELECT count(*) FROM pim.sched_ledger WHERE method = 'REPLY' AND status = 'sent' AND attendee = 'org@example.test'").await, 1);
    // the same answer again is one message; a changed answer is a new one
    assert_eq!(
        rsvp(&api, &PERSON, "r-1", "ACCEPTED").await.1["answer"],
        json!("duplicate")
    );
    assert_eq!(w.rec.sent().len(), 1);
    assert_eq!(
        rsvp(&api, &PERSON, "r-1", "DECLINED").await.1["answer"],
        json!("sent")
    );
    assert_eq!(w.rec.sent().len(), 2);
    // the kill switch: her copy still records the answer, nothing leaves
    w.sched.kill.store(true, Ordering::SeqCst);
    let (s, b) = rsvp(&api, &PERSON, "r-1", "TENTATIVE").await;
    assert_eq!((s, b["answer"].clone()), (200, json!("suppressed")), "{b}");
    assert_eq!(w.rec.sent().len(), 2);
    let raw: Vec<u8> =
        w.db.admin
            .query_one("SELECT raw FROM pim.cal_object WHERE uid = 'r-1'", &[])
            .await
            .unwrap()
            .get(0);
    assert!(
        String::from_utf8(raw)
            .unwrap()
            .contains("PARTSTAT=TENTATIVE")
    );
    w.sched.kill.store(false, Ordering::SeqCst);
    // a device uploading the very same event again (a re-added account) invites nobody and answers nobody
    let (_, tok) = make_token(&w.store, "alice", "phone").await;
    let dav = start_dav_sched(w.store.clone(), 1000, w.sched.clone()).await;
    let raw: Vec<u8> =
        w.db.admin
            .query_one("SELECT raw FROM pim.cal_object WHERE uid = 'r-1'", &[])
            .await
            .unwrap()
            .get(0);
    let (st, _, _) = raw_http(
        dav.addr,
        "PUT",
        "/dav/calendars/alice/calendar/r-1.ics",
        &[("Authorization".into(), basic_header("alice", &tok))],
        &raw,
    )
    .await;
    assert!([201, 204].contains(&st));
    assert_eq!(w.rec.sent().len(), 2);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_stranger_organizer_waits_for_confirmation_and_dry_run_sends_nothing() {
    need_pg!();
    // unknown organizer: the answer waits
    let w = world(Mode::Live).await;
    let api = start_full(w.store.clone(), true, None, 300.0, w.sched.clone()).await;
    w.store
        .put_object(
            w.cal,
            "r-2.ics",
            &invitation("r-2", "stranger@example.test", "alice@home.example.test"),
            &Cond::default(),
            "itip:test",
        )
        .await
        .unwrap();
    let (s, b) = rsvp(&api, &PERSON, "r-2", "ACCEPTED").await;
    assert_eq!(
        (s, b["answer"].clone()),
        (200, json!("pending_confirmation")),
        "{b}"
    );
    assert!(w.rec.sent().is_empty());
    let (s, _) = json_http(
        api.addr,
        "POST",
        "/v1/pim/sched/confirm",
        &PERSON,
        Some(&json!({"address": "stranger@example.test"})),
    )
    .await;
    assert_eq!(s, 200);
    assert_eq!(
        rsvp(&api, &PERSON, "r-2", "ACCEPTED").await.1["answer"],
        json!("sent")
    );
    assert_eq!(w.rec.sent().len(), 1);
    // not her event to answer: no such attendee, or she is the organizer
    w.store
        .put_object(
            w.cal,
            "r-3.ics",
            &invitation("r-3", "org@example.test", "someone@example.test"),
            &Cond::default(),
            "itip:test",
        )
        .await
        .unwrap();
    assert_eq!(rsvp(&api, &PERSON, "r-3", "ACCEPTED").await.0, 409);
    w.store
        .put_object(
            w.cal,
            "r-4.ics",
            &invitation("r-4", "alice@home.example.test", "alice@home.example.test"),
            &Cond::default(),
            "itip:test",
        )
        .await
        .unwrap();
    assert_eq!(rsvp(&api, &PERSON, "r-4", "ACCEPTED").await.0, 409);
    w.db.drop().await;

    // dry run: rendered and recorded, nothing leaves
    let w = world(Mode::DryRun).await;
    let api = start_full(w.store.clone(), true, None, 300.0, w.sched.clone()).await;
    held(&w, "r-5", "org@example.test").await;
    assert_eq!(
        rsvp(&api, &PERSON, "r-5", "ACCEPTED").await.1["answer"],
        json!("dry_run")
    );
    assert!(w.rec.sent().is_empty());
    assert_eq!(
        n(
            &w,
            "SELECT count(*) FROM pim.sched_ledger WHERE method = 'REPLY' AND status = 'dry_run'"
        )
        .await,
        1
    );
    w.db.drop().await;

    // off: her copy records it, the answer is suppressed
    let w = world(Mode::Off).await;
    let api = start_full(w.store.clone(), true, None, 300.0, w.sched.clone()).await;
    held(&w, "r-6", "org@example.test").await;
    let (s, b) = rsvp(&api, &PERSON, "r-6", "DECLINED").await;
    assert_eq!((s, b["answer"].clone()), (200, json!("suppressed")), "{b}");
    assert!(w.rec.sent().is_empty());
    assert_eq!(n(&w, "SELECT count(*) FROM pim.sched_ledger").await, 0);
    w.db.drop().await;
}

/// The hard rule: import, restore, rebuild, replay and sync move data; an answer that changes on the way (the person's own
/// `PARTSTAT`) is data too. No path but the person's explicit call produces a `REPLY`.
#[tokio::test(flavor = "multi_thread")]
async fn a_changed_answer_moved_as_data_sends_no_reply_by_any_path() {
    use eri_pim_core::mirror;
    need_pg!();
    let w = world(Mode::Live).await;
    let api_dir = std::env::temp_dir().join(format!("eri-pim-rsvp-mirror-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&api_dir);
    let api = start_full(
        w.store.clone(),
        true,
        Some(api_dir.clone()),
        300.0,
        w.sched.clone(),
    )
    .await;
    let dav = start_dav_sched(w.store.clone(), 1000, w.sched.clone()).await;
    let (_, tok) = make_token(&w.store, "alice", "phone").await;
    let with = |uid: &str, ps: &str| {
        String::from_utf8(invitation(
            uid,
            "org@example.test",
            "alice@home.example.test",
        ))
        .unwrap()
        .replace("PARTSTAT=NEEDS-ACTION", &format!("PARTSTAT={ps}"))
        .into_bytes()
    };
    for i in 0..6 {
        let uid = format!("mv-{i}");
        // import (then the same event with the answer changed), the restore origin, and a sync apply
        w.store
            .put_object(
                w.cal,
                &format!("{uid}.ics"),
                &with(&uid, "NEEDS-ACTION"),
                &Cond::default(),
                "import:test",
            )
            .await
            .unwrap();
        w.store
            .put_object(
                w.cal,
                &format!("{uid}.ics"),
                &with(&uid, "ACCEPTED"),
                &Cond::default(),
                "import:test",
            )
            .await
            .unwrap();
        w.store
            .put_object(
                w.cal,
                &format!("{uid}.ics"),
                &with(&uid, "DECLINED"),
                &Cond::default(),
                "replay:test",
            )
            .await
            .unwrap();
    }
    w.store
        .sync_apply_upsert(w.cal, "mv-sync", &with("mv-sync", "ACCEPTED"), "lnk")
        .await
        .unwrap();
    // a device that re-uploads the answered events
    for i in 0..6 {
        let uid = format!("mv-{i}");
        let (s, _, _) = raw_http(
            dav.addr,
            "PUT",
            &format!("/dav/calendars/alice/calendar/{uid}.ics"),
            &[("Authorization".into(), basic_header("alice", &tok))],
            &with(&uid, "TENTATIVE"),
        )
        .await;
        assert!([201, 204].contains(&s));
    }
    // export, rebuild into an empty database, and the mirror writer
    let zip = eri_pim_server::admin::export_bytes(&w.store).await.unwrap();
    let files = mirror::from_zip(&zip).unwrap();
    let fresh = Db::new(true).await;
    eri_pim_server::admin::rebuild(&fresh.store(), &files, false, false)
        .await
        .unwrap();
    eri_pim_server::mirror_writer::sync_once(&w.store, &api_dir, &api.app.mirror, true)
        .await
        .unwrap();
    assert!(w.rec.sent().is_empty(), "the data path sent something");
    assert_eq!(n(&w, "SELECT count(*) FROM pim.sched_ledger").await, 0);
    let rebuilt: i64 = fresh
        .admin
        .query_one("SELECT count(*) FROM pim.sched_ledger", &[])
        .await
        .unwrap()
        .get(0);
    assert_eq!(rebuilt, 0);
    fresh.drop().await;
    w.db.drop().await;
}
