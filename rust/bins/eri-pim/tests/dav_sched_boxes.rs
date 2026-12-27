// SPDX-License-Identifier: MPL-2.0
//! The CalDAV scheduling collections (RFC 6638 inbox and outbox): present only while scheduling is on, read-only in effect, and
//! never a way to send. A recording sender is installed in a `live` service: it must stay empty and the ledger must stay empty.
//! Invented data. Needs `ERI_PIM_TEST_DSN`.

mod common;
use common::*;
use eri_pim_sched::gate::Mode;
use eri_pim_sched::outbound::Recorder;
use eri_pim_server::sched::Sched;
use eri_pim_store::dav::Cond;
use serde_json::json;
use std::sync::Arc;

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

const HOME: &str = "/dav/calendars/alice/";
const NS: &str = "xmlns:D=\"DAV:\" xmlns:CAL=\"urn:ietf:params:xml:ns:caldav\"";

struct W {
    db: Db,
    dav: DavRun,
    rec: Arc<Recorder>,
    tok: String,
    cal: i64,
}

async fn world(mode: Mode, setting_on: bool, kill: bool) -> W {
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    store.provision_scope("bob").await.unwrap();
    let cal = store
        .calendar_at("alice", "alice", "calendar")
        .await
        .unwrap()
        .unwrap()
        .id;
    db.admin
        .execute(
            "UPDATE brain_settings SET value = $1::text::jsonb WHERE key = 'pim.scheduling'",
            &[&json!({"enabled": setting_on, "live_since": "2026-12-01T00:00:00Z"}).to_string()],
        )
        .await
        .unwrap();
    let rec = Arc::new(Recorder::default());
    let mut s = Sched::off(store.clone());
    s.mode = mode;
    s.kill = kill.into();
    s.hosted_domains = vec!["home.example.test".into()];
    s.addresses = vec![
        ("alice".into(), "alice@home.example.test".into()),
        ("bob".into(), "bob@home.example.test".into()),
    ];
    s.outbound = rec.clone();
    let (_, tok) = make_token(&store, "alice", "phone").await;
    let dav = start_dav_sched(store, 1000, Arc::new(s)).await;
    W {
        db,
        dav,
        rec,
        tok,
        cal,
    }
}

fn auth(w: &W) -> Vec<(String, String)> {
    vec![
        ("Authorization".into(), basic_header("alice", &w.tok)),
        ("Content-Type".into(), "application/xml".into()),
    ]
}

async fn call(w: &W, m: &str, path: &str, extra: &[(&str, &str)], body: &[u8]) -> (u16, String) {
    let mut h = auth(w);
    for (k, v) in extra {
        h.push((k.to_string(), v.to_string()));
    }
    let (s, _, b) = raw_http(w.dav.addr, m, path, &h, body).await;
    (s, String::from_utf8_lossy(&b).into_owned())
}

fn propfind(props: &str) -> Vec<u8> {
    format!("<?xml version=\"1.0\"?><D:propfind {NS}><D:prop>{props}</D:prop></D:propfind>")
        .into_bytes()
}

async fn nothing_left_the_building(w: &W) {
    assert!(w.rec.sent().is_empty(), "something was sent");
    let n: i64 =
        w.db.admin
            .query_one("SELECT count(*) FROM pim.sched_ledger", &[])
            .await
            .unwrap()
            .get(0);
    assert_eq!(n, 0, "a ledger row exists");
    let n: i64 =
        w.db.admin
            .query_one(
                "SELECT count(*) FROM pim.cal_object WHERE sched_mode <> 'none'",
                &[],
            )
            .await
            .unwrap()
            .get(0);
    assert_eq!(n, 0, "an event got the mark");
}

const REQ_ICS: &[u8] = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\nUID:in-1\r\nDTSTAMP:20261220T000000Z\r\nDTSTART:20270301T100000Z\r\nDTEND:20270301T110000Z\r\nSUMMARY:Lunch\r\nORGANIZER:mailto:carol@elsewhere.example.test\r\nATTENDEE:mailto:alice@home.example.test\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";

#[tokio::test(flavor = "multi_thread")]
async fn off_the_collections_do_not_exist_and_the_names_are_reserved() {
    need_pg!();
    for (mode, setting, kill) in [
        (Mode::Off, true, false),
        (Mode::Live, false, false),
        (Mode::Live, true, true),
    ] {
        let w = world(mode, setting, kill).await;
        for p in ["inbox/", "outbox/", "inbox/1.ics"] {
            assert_eq!(
                call(
                    &w,
                    "PROPFIND",
                    &format!("{HOME}{p}"),
                    &[],
                    &propfind("<D:resourcetype/>")
                )
                .await
                .0,
                404,
                "{p}"
            );
        }
        assert_eq!(
            call(&w, "POST", &format!("{HOME}outbox/"), &[], b"x")
                .await
                .0,
            404
        );
        // the principal does not point anywhere
        let (s, b) = call(
            &w,
            "PROPFIND",
            "/dav/principals/alice/",
            &[],
            &propfind("<CAL:schedule-inbox-URL/><CAL:calendar-user-address-set/>"),
        )
        .await;
        assert_eq!(s, 207);
        assert!(b.contains("404") && !b.contains("/inbox/"), "{b}");
        // the home does not list them
        let (_, b) = call(
            &w,
            "PROPFIND",
            HOME,
            &[("Depth", "1")],
            &propfind("<D:resourcetype/>"),
        )
        .await;
        assert!(!b.contains("inbox"), "{b}");
        // and a calendar can never be given those names
        let (s, _) = call(&w, "MKCALENDAR", &format!("{HOME}inbox/"), &[], b"").await;
        assert_eq!(s, 403);
        nothing_left_the_building(&w).await;
        w.db.drop().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn on_the_principal_points_to_the_collections_and_the_home_lists_them() {
    need_pg!();
    let w = world(Mode::DryRun, true, false).await;
    let (s, b) = call(
        &w,
        "PROPFIND",
        "/dav/principals/alice/",
        &[],
        &propfind(
            "<CAL:schedule-inbox-URL/><CAL:schedule-outbox-URL/><CAL:calendar-user-address-set/>",
        ),
    )
    .await;
    assert_eq!(s, 207, "{b}");
    assert!(
        b.contains("/dav/calendars/alice/inbox/") && b.contains("/dav/calendars/alice/outbox/"),
        "{b}"
    );
    assert!(b.contains("mailto:alice@home.example.test"), "{b}");
    assert!(!b.contains("bob@"), "another person's address leaked: {b}");
    assert!(!b.contains("404"), "{b}");
    let (_, b) = call(
        &w,
        "PROPFIND",
        HOME,
        &[("Depth", "1")],
        &propfind("<D:resourcetype/>"),
    )
    .await;
    assert!(
        b.contains("<CAL:schedule-inbox/>") && b.contains("<CAL:schedule-outbox/>"),
        "{b}"
    );
    nothing_left_the_building(&w).await;
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_inbox_lists_reads_and_dismisses_and_belongs_to_its_owner() {
    need_pg!();
    let w = world(Mode::Live, true, false).await;
    let id = w
        .dav
        .app
        .store
        .inbox_insert(
            "alice",
            "in-1",
            "REQUEST",
            "carol@elsewhere.example.test",
            REQ_ICS,
        )
        .await
        .unwrap();
    let href = format!("{HOME}inbox/{id}.ics");
    let (s, b) = call(
        &w,
        "PROPFIND",
        &format!("{HOME}inbox/"),
        &[("Depth", "1")],
        &propfind("<D:getetag/><D:getcontenttype/>"),
    )
    .await;
    assert_eq!(s, 207, "{b}");
    assert!(b.contains(&href) && b.contains("method=REQUEST"), "{b}");
    let (s, b) = call(&w, "GET", &href, &[], b"").await;
    assert_eq!(s, 200);
    assert_eq!(b.as_bytes(), REQ_ICS);
    // somebody else's inbox is not readable
    let (_, tok_b) = make_token(&w.dav.app.store, "bob", "tablet").await;
    let (s, _, _) = raw_http(
        w.dav.addr,
        "GET",
        &href,
        &[("Authorization".into(), basic_header("bob", &tok_b))],
        b"",
    )
    .await;
    assert_eq!(s, 403);
    // a stale If-Match does nothing; the right one dismisses; a second delete is a 404
    assert_eq!(
        call(&w, "DELETE", &href, &[("If-Match", "\"nope\"")], b"")
            .await
            .0,
        412
    );
    assert_eq!(call(&w, "DELETE", &href, &[], b"").await.0, 204);
    assert_eq!(call(&w, "DELETE", &href, &[], b"").await.0, 404);
    assert_eq!(call(&w, "GET", &href, &[], b"").await.0, 404);
    let st: String =
        w.db.admin
            .query_one("SELECT status FROM pim.sched_inbox WHERE id = $1", &[&id])
            .await
            .unwrap()
            .get(0);
    assert_eq!(st, "dismissed");
    // an inbox resource cannot be written
    assert_eq!(
        call(&w, "PUT", &format!("{HOME}inbox/9.ics"), &[], REQ_ICS)
            .await
            .0,
        403
    );
    nothing_left_the_building(&w).await;
    w.db.drop().await;
}

fn fb_request(organizer: &str, attendees: &[&str], start: &str, end: &str) -> Vec<u8> {
    let mut s = format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nMETHOD:REQUEST\r\nBEGIN:VFREEBUSY\r\nUID:fb-1\r\nDTSTAMP:20261220T000000Z\r\nDTSTART:{start}\r\nDTEND:{end}\r\nORGANIZER:mailto:{organizer}\r\n"
    );
    for a in attendees {
        s.push_str(&format!("ATTENDEE:mailto:{a}\r\n"));
    }
    s.push_str("END:VFREEBUSY\r\nEND:VCALENDAR\r\n");
    s.into_bytes()
}

#[tokio::test(flavor = "multi_thread")]
async fn the_outbox_answers_free_busy_for_what_the_caller_may_read_and_sends_nothing() {
    need_pg!();
    let w = world(Mode::Live, true, false).await;
    let ev = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:busy-1\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20270201T100000Z\r\nDTEND:20270201T110000Z\r\nSUMMARY:Secret title\r\nATTENDEE:mailto:someone@elsewhere.example.test\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";
    w.dav
        .app
        .store
        .put_object(w.cal, "b1.ics", ev, &Cond::default(), "test")
        .await
        .unwrap();
    let out = format!("{HOME}outbox/");
    let body = fb_request(
        "alice@home.example.test",
        &[
            "alice@home.example.test",
            "bob@home.example.test",
            "carol@elsewhere.example.test",
            "not-a-mail",
        ],
        "20270201T000000Z",
        "20270202T000000Z",
    );
    let (s, b) = call(
        &w,
        "POST",
        &out,
        &[("Content-Type", "text/calendar")],
        &body,
    )
    .await;
    assert_eq!(s, 200, "{b}");
    assert!(b.contains("20270201T100000Z/20270201T110000Z"), "{b}");
    assert!(
        !b.contains("Secret title") && !b.contains("someone@"),
        "free/busy carries no detail: {b}"
    );
    assert!(
        b.contains("3.8;No authority"),
        "bob's calendar is not shared with alice: {b}"
    );
    assert!(b.contains("5.3;No scheduling support for user"), "{b}");
    assert!(b.contains("3.7;Invalid calendar user"), "{b}");
    // somebody else as organizer, a message that is not a free/busy request, a huge window: refused, nothing computed
    let (s, b) = call(
        &w,
        "POST",
        &out,
        &[],
        &fb_request(
            "bob@home.example.test",
            &["alice@home.example.test"],
            "20270201T000000Z",
            "20270202T000000Z",
        ),
    )
    .await;
    assert_eq!(s, 403);
    assert!(b.contains("organizer-allowed"), "{b}");
    assert_eq!(call(&w, "POST", &out, &[], REQ_ICS).await.0, 403);
    assert_eq!(
        call(
            &w,
            "POST",
            &out,
            &[],
            &fb_request(
                "alice@home.example.test",
                &["alice@home.example.test"],
                "20200101T000000Z",
                "20300101T000000Z"
            )
        )
        .await
        .0,
        403
    );
    assert_eq!(call(&w, "POST", &out, &[], b"garbage").await.0, 403);
    // POST anywhere else is not a thing
    assert_eq!(
        call(&w, "POST", &format!("{HOME}calendar/"), &[], &body)
            .await
            .0,
        405
    );
    nothing_left_the_building(&w).await;
    w.db.drop().await;
}
