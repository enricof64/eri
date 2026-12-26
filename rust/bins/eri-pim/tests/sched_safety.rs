// SPDX-License-Identifier: MPL-2.0
//! Invitations are real, and never a side effect of moving data. Every test here installs a RECORDING sender in a service whose
//! scheduling is fully on (`live`), so that anything that could send, does, and the recorder shows it. Needs `ERI_PIM_TEST_DSN`.
//!
//! The first two tests are the point of phase 6: import-like writes, a restore, a rebuild, the mirror writer and a device that
//! uploads a whole calendar send NOTHING and leave NO ledger row.

mod common;
use common::*;
use eri_pim_core::mirror;
use eri_pim_sched::gate::Mode;
use eri_pim_sched::outbound::Recorder;
use eri_pim_server::sched::{Sched, Writer};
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

const LIVE_SINCE: &str = "2026-12-01T00:00:00Z";

fn ics(uid: &str, created: &str, start: &str, summary: &str, att: &[&str], desc: &str) -> Vec<u8> {
    let mut s = format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:{created}\r\nCREATED:{created}\r\nDTSTART:{start}\r\nDTEND:{start}\r\nSUMMARY:{summary}\r\nSEQUENCE:0\r\nORGANIZER:mailto:me@home.example.test\r\n"
    );
    for a in att {
        s.push_str(&format!(
            "ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:{a}\r\n"
        ));
    }
    if !desc.is_empty() {
        s.push_str(&format!("DESCRIPTION:{desc}\r\n"));
    }
    s.push_str("END:VEVENT\r\nEND:VCALENDAR\r\n");
    s.into_bytes()
}

struct World {
    db: Db,
    store: eri_pim_store::Store,
    rec: Arc<Recorder>,
    sched: Arc<Sched>,
    cal: i64,
}

async fn world(mode: Mode, setting_on: bool) -> World {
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
            &[&json!({"enabled": setting_on, "live_since": LIVE_SINCE}).to_string()],
        )
        .await
        .unwrap();
    let rec = Arc::new(Recorder::default());
    let mut s = Sched::off(store.clone());
    s.mode = mode;
    s.hosted_domains = vec!["home.example.test".into()];
    s.outbound = rec.clone();
    s.daily_limit = 50;
    s.now = Arc::new(|| {
        chrono::DateTime::parse_from_rfc3339("2027-01-15T09:00:00Z")
            .unwrap()
            .into()
    });
    World {
        db,
        store,
        rec,
        sched: Arc::new(s),
        cal,
    }
}

async fn count(w: &World, sql: &str) -> i64 {
    w.db.admin.query_one(sql, &[]).await.unwrap().get(0)
}

fn dav_put(token: &str) -> Vec<(String, String)> {
    vec![
        ("Authorization".to_string(), basic_header("alice", token)),
        (
            "Content-Type".to_string(),
            "text/calendar; charset=utf-8".to_string(),
        ),
    ]
}

async fn put(
    _w: &World,
    addr: std::net::SocketAddr,
    token: &str,
    href: &str,
    body: Vec<u8>,
) -> u16 {
    raw_http(
        addr,
        "PUT",
        &format!("/dav/calendars/alice/calendar/{href}"),
        &dav_put(token),
        &body,
    )
    .await
    .0
}

#[tokio::test(flavor = "multi_thread")]
async fn import_restore_rebuild_and_the_mirror_send_nothing_with_a_live_sender_installed() {
    need_pg!();
    let w = world(Mode::Live, true).await;
    // both listeners are up with the live sender: anything that could send, would
    let _api = start_full(w.store.clone(), true, None, 300.0, w.sched.clone()).await;
    let _dav = start_dav_sched(w.store.clone(), 1000, w.sched.clone()).await;
    // what an importer does: the store's own writes, events with attendees, future and past
    for i in 0..20 {
        w.store
            .put_object(
                w.cal,
                &format!("i{i}.ics"),
                &ics(
                    &format!("imp-{i}"),
                    "20200101T000000Z",
                    if i % 2 == 0 {
                        "20270601T100000Z"
                    } else {
                        "20190601T100000Z"
                    },
                    "Imported",
                    &["kin@home.example.test", "far@example.test"],
                    "",
                ),
                &Cond::default(),
                "import:test",
            )
            .await
            .unwrap();
    }
    // a restore of the whole corpus and a rebuild of an empty database from the export
    let src = Db::new(true).await;
    let st = src.store();
    seed_golden(&src, &st).await;
    let zip = eri_pim_server::admin::export_bytes(&w.store).await.unwrap();
    let files = mirror::from_zip(&zip).unwrap();
    let fresh = Db::new(true).await;
    eri_pim_server::admin::rebuild(&fresh.store(), &files, false, false)
        .await
        .unwrap();
    // the mirror writer reads the whole database and writes files
    let dir = std::env::temp_dir().join(format!("eri-pim-sched-mirror-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let app = start_full(
        w.store.clone(),
        true,
        Some(dir.clone()),
        300.0,
        w.sched.clone(),
    )
    .await;
    eri_pim_server::mirror_writer::sync_once(&w.store, &dir, &app.app.mirror, true)
        .await
        .unwrap();
    assert!(w.rec.sent().is_empty(), "the data path sent something");
    assert_eq!(count(&w, "SELECT count(*) FROM pim.sched_ledger").await, 0);
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.cal_object WHERE sched_mode <> 'none'"
        )
        .await,
        0
    );
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.cal_object WHERE has_attendees"
        )
        .await,
        20
    );
    let rebuilt: i64 = fresh
        .admin
        .query_one(
            "SELECT count(*) FROM pim.cal_object WHERE has_attendees",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(rebuilt, 20);
    assert_eq!(
        fresh
            .admin
            .query_one("SELECT count(*) FROM pim.sched_ledger", &[])
            .await
            .unwrap()
            .get::<_, i64>(0),
        0
    );
    assert_eq!(
        fresh
            .admin
            .query_one(
                "SELECT count(*) FROM pim.cal_object WHERE sched_mode <> 'none'",
                &[]
            )
            .await
            .unwrap()
            .get::<_, i64>(0),
        0
    );
    let _ = std::fs::remove_dir_all(&dir);
    src.drop().await;
    fresh.drop().await;
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_device_that_uploads_a_whole_calendar_again_invites_nobody() {
    need_pg!();
    let w = world(Mode::Live, true).await;
    let dav = start_dav_sched(w.store.clone(), 1000, w.sched.clone()).await;
    let (_, tok) = make_token(&w.store, "alice", "phone").await;
    // events it already had (made before go-live), some of them in the future, plus ones with no CREATED date that are old
    for i in 0..25 {
        let s = put(
            &w,
            dav.addr,
            &tok,
            &format!("d{i}.ics"),
            ics(
                &format!("dev-{i}"),
                "20261001T000000Z",
                "20270601T100000Z",
                "Held",
                &["kin@home.example.test", "far@example.test"],
                "",
            ),
        )
        .await;
        assert_eq!(s, 201);
    }
    // the same device uploads them again, a little changed (its own clock, a reordering of lines, a new time)
    for i in 0..25 {
        let s = put(
            &w,
            dav.addr,
            &tok,
            &format!("d{i}.ics"),
            ics(
                &format!("dev-{i}"),
                "20261001T000000Z",
                "20270602T100000Z",
                "Held",
                &["kin@home.example.test", "far@example.test"],
                "re-uploaded",
            ),
        )
        .await;
        assert!(s == 204 || s == 201);
    }
    // and a new event dated wholly in the past, made now
    put(
        &w,
        dav.addr,
        &tok,
        "past.ics",
        ics(
            "past-1",
            "20270115T080000Z",
            "20270110T100000Z",
            "Done",
            &["kin@home.example.test"],
            "",
        ),
    )
    .await;
    assert!(w.rec.sent().is_empty());
    assert_eq!(count(&w, "SELECT count(*) FROM pim.sched_ledger").await, 0);
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.cal_object WHERE sched_mode <> 'none'"
        )
        .await,
        0
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_event_a_person_makes_after_go_live_invites_once_and_only_for_real_changes() {
    need_pg!();
    let w = world(Mode::Live, true).await;
    let dav = start_dav_sched(w.store.clone(), 1000, w.sched.clone()).await;
    let (_, tok) = make_token(&w.store, "alice", "laptop").await;
    let mk = |start: &str, desc: &str, att: &[&str]| {
        ics("new-1", "20270115T080000Z", start, "Planning", att, desc)
    };
    assert_eq!(
        put(
            &w,
            dav.addr,
            &tok,
            "n1.ics",
            mk("20270301T100000Z", "", &["kin@home.example.test"])
        )
        .await,
        201
    );
    assert_eq!(w.rec.sent().len(), 1);
    assert_eq!(
        w.rec.sent()[0].envelope_to,
        vec!["kin@home.example.test".to_string()]
    );
    let text = String::from_utf8(w.rec.sent()[0].mime.clone()).unwrap();
    assert!(text.contains("method=REQUEST") && text.contains("From: me@home.example.test"));
    // the same bytes again, and a cosmetic edit: nothing more
    put(
        &w,
        dav.addr,
        &tok,
        "n1.ics",
        mk("20270301T100000Z", "", &["kin@home.example.test"]),
    )
    .await;
    put(
        &w,
        dav.addr,
        &tok,
        "n1.ics",
        mk(
            "20270301T100000Z",
            "bring notes",
            &["kin@home.example.test"],
        ),
    )
    .await;
    assert_eq!(w.rec.sent().len(), 1);
    // a new time: an update
    put(
        &w,
        dav.addr,
        &tok,
        "n1.ics",
        mk(
            "20270302T100000Z",
            "bring notes",
            &["kin@home.example.test"],
        ),
    )
    .await;
    assert_eq!(w.rec.sent().len(), 2);
    // the first invitation to an outside address waits for a yes
    put(
        &w,
        dav.addr,
        &tok,
        "n1.ics",
        mk(
            "20270302T100000Z",
            "bring notes",
            &["kin@home.example.test", "far@example.test"],
        ),
    )
    .await;
    assert_eq!(w.rec.sent().len(), 2);
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.sched_ledger WHERE status = 'pending_confirmation'"
        )
        .await,
        1
    );
    // after the person confirms it and saves again (a change), it goes
    w.store
        .confirm_address("alice", "far@example.test")
        .await
        .unwrap();
    put(
        &w,
        dav.addr,
        &tok,
        "n1.ics",
        mk(
            "20270303T100000Z",
            "bring notes",
            &["kin@home.example.test", "far@example.test"],
        ),
    )
    .await;
    assert_eq!(w.rec.sent().len(), 4);
    // deleting it cancels for everybody
    let (s, _, _) = raw_http(
        dav.addr,
        "DELETE",
        "/dav/calendars/alice/calendar/n1.ics",
        &dav_put(&tok),
        b"",
    )
    .await;
    assert_eq!(s, 204);
    let sent = w.rec.sent();
    assert_eq!(sent.len(), 6);
    assert!(
        sent[4..]
            .iter()
            .all(|m| String::from_utf8_lossy(&m.mime).contains("method=CANCEL"))
    );
    // every message is in the ledger once, with its key
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.sched_ledger WHERE status = 'sent'"
        )
        .await,
        6
    );
    assert_eq!(
        count(&w, "SELECT count(DISTINCT idem_key) FROM pim.sched_ledger").await,
        count(&w, "SELECT count(*) FROM pim.sched_ledger").await
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_switches_and_dry_run() {
    need_pg!();
    let mk = |t: &str| {
        ics(
            "sw-1",
            "20270115T080000Z",
            t,
            "Switches",
            &["kin@home.example.test"],
            "",
        )
    };
    // setting off
    let w = world(Mode::Live, false).await;
    let dav = start_dav_sched(w.store.clone(), 1000, w.sched.clone()).await;
    let (_, tok) = make_token(&w.store, "alice", "p").await;
    put(&w, dav.addr, &tok, "s.ics", mk("20270301T100000Z")).await;
    assert!(w.rec.sent().is_empty());
    assert_eq!(count(&w, "SELECT count(*) FROM pim.sched_ledger").await, 0);
    w.db.drop().await;
    // the kill switch wins over a live mode and an enabled setting
    let w = world(Mode::Live, true).await;
    w.sched.kill.store(true, Ordering::SeqCst);
    let dav = start_dav_sched(w.store.clone(), 1000, w.sched.clone()).await;
    let (_, tok) = make_token(&w.store, "alice", "p").await;
    put(&w, dav.addr, &tok, "s.ics", mk("20270301T100000Z")).await;
    assert!(w.rec.sent().is_empty());
    assert_eq!(count(&w, "SELECT count(*) FROM pim.sched_ledger").await, 0);
    w.db.drop().await;
    // dry run: the message is rendered and recorded, nothing leaves
    let w = world(Mode::DryRun, true).await;
    let dav = start_dav_sched(w.store.clone(), 1000, w.sched.clone()).await;
    let (_, tok) = make_token(&w.store, "alice", "p").await;
    put(&w, dav.addr, &tok, "s.ics", mk("20270301T100000Z")).await;
    assert!(w.rec.sent().is_empty());
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.sched_ledger WHERE status = 'dry_run' AND message_hash <> ''"
        )
        .await,
        1
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_daily_limit_counts_messages_not_events() {
    need_pg!();
    let mut w = world(Mode::Live, true).await;
    Arc::get_mut(&mut w.sched).unwrap().daily_limit = 3;
    let dav = start_dav_sched(w.store.clone(), 1000, w.sched.clone()).await;
    let (_, tok) = make_token(&w.store, "alice", "p").await;
    let att: Vec<String> = (0..8).map(|i| format!("p{i}@home.example.test")).collect();
    let refs: Vec<&str> = att.iter().map(String::as_str).collect();
    put(
        &w,
        dav.addr,
        &tok,
        "big.ics",
        ics(
            "big-1",
            "20270115T080000Z",
            "20270301T100000Z",
            "Everyone",
            &refs,
            "",
        ),
    )
    .await;
    assert_eq!(w.rec.sent().len(), 3);
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.sched_ledger WHERE status = 'suppressed'"
        )
        .await,
        5
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_imported_event_stays_silent_until_a_person_enables_it() {
    need_pg!();
    let w = world(Mode::Live, true).await;
    let dav = start_dav_sched(w.store.clone(), 1000, w.sched.clone()).await;
    let api = start_full(w.store.clone(), true, None, 300.0, w.sched.clone()).await;
    let (_, tok) = make_token(&w.store, "alice", "p").await;
    let mk = |t: &str| {
        ics(
            "old-1",
            "20250101T000000Z",
            t,
            "Imported",
            &["kin@home.example.test"],
            "",
        )
    };
    w.store
        .put_object(
            w.cal,
            "old.ics",
            &mk("20270601T100000Z"),
            &Cond::default(),
            "import:test",
        )
        .await
        .unwrap();
    // a person edits it on a phone: nothing is sent, however much changed
    put(&w, dav.addr, &tok, "old.ics", mk("20270602T100000Z")).await;
    assert!(w.rec.sent().is_empty());
    // an agent cannot enable it; a person can
    let (s, _) = json_http(
        api.addr,
        "POST",
        "/v1/pim/sched/enable",
        &[("x-eri-person", "alice"), ("x-eri-via", "mcp-token")],
        Some(&json!({"uid": "old-1"})),
    )
    .await;
    assert_eq!(s, 403);
    let (s, _) = json_http(
        api.addr,
        "POST",
        "/v1/pim/sched/enable",
        &[("x-eri-person", "alice"), ("x-eri-via", "oidc")],
        Some(&json!({"uid": "old-1"})),
    )
    .await;
    assert_eq!(s, 200);
    assert!(w.rec.sent().is_empty(), "enabling sends nothing by itself");
    put(&w, dav.addr, &tok, "old.ics", mk("20270603T100000Z")).await;
    assert_eq!(w.rec.sent().len(), 1);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_agent_only_proposes_and_a_person_approves() {
    need_pg!();
    let w = world(Mode::Live, true).await;
    let api = start_full(w.store.clone(), true, None, 300.0, w.sched.clone()).await;
    // an agent's write reaches the gate
    let raw = ics(
        "prop-1",
        "20270115T080000Z",
        "20270301T100000Z",
        "Proposed",
        &["kin@home.example.test"],
        "",
    );
    w.store
        .put_object(w.cal, "p.ics", &raw, &Cond::default(), "api:alice")
        .await
        .unwrap();
    let cal = eri_pim_core::ical::parse(&raw).unwrap();
    let agent = Writer {
        person: "alice".into(),
        via: "mcp-token".into(),
        impersonator: String::new(),
        service: false,
        source: "api:alice".into(),
    };
    let out = w
        .sched
        .after_write(&agent, w.cal, "p.ics", None, Some(&cal), Default::default())
        .await;
    assert_eq!((out.sent, out.proposed), (0, 1));
    assert!(w.rec.sent().is_empty());
    // an impersonated session and a service credential are not persons either
    let imp = Writer {
        via: "oidc".into(),
        impersonator: "admin".into(),
        ..agent.clone()
    };
    assert_eq!(
        w.sched
            .after_write(&imp, w.cal, "p.ics", None, Some(&cal), Default::default())
            .await
            .proposed,
        1
    );
    let id: i64 =
        w.db.admin
            .query_one("SELECT min(id) FROM pim.sched_proposal", &[])
            .await
            .unwrap()
            .get(0);
    // the agent cannot approve its own proposal; the person can
    let (s, _) = json_http(
        api.addr,
        "POST",
        &format!("/v1/pim/sched/proposals/{id}/approve"),
        &[("x-eri-person", "alice"), ("x-eri-via", "mcp-token")],
        Some(&json!({})),
    )
    .await;
    assert_eq!(s, 403);
    let (s, b) = json_http(
        api.addr,
        "POST",
        &format!("/v1/pim/sched/proposals/{id}/approve"),
        &[("x-eri-person", "alice"), ("x-eri-via", "oidc")],
        Some(&json!({})),
    )
    .await;
    assert_eq!((s, b["sent"].clone()), (200, json!(1)));
    assert_eq!(w.rec.sent().len(), 1);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_answer_by_mail_is_recorded_and_sends_nothing_and_a_forged_one_goes_to_the_inbox() {
    need_pg!();
    let w = world(Mode::Live, true).await;
    let api = start_full(w.store.clone(), true, None, 300.0, w.sched.clone()).await;
    let raw = ics(
        "rep-1",
        "20270115T080000Z",
        "20270301T100000Z",
        "Answer me",
        &["kin@home.example.test"],
        "",
    );
    w.store
        .put_object(w.cal, "r.ics", &raw, &Cond::default(), "api:alice")
        .await
        .unwrap();
    let stored = eri_pim_core::ical::parse(&raw).unwrap();
    let reply = eri_pim_sched::itip::reply(
        &stored,
        "kin@home.example.test",
        "ACCEPTED",
        "20270116T000000Z",
    )
    .to_string_canonical();
    let svc = [("x-eri-person", "mailer"), ("x-eri-actor-kind", "service")];
    let (s, b) = json_http(
        api.addr,
        "POST",
        "/v1/pim/sched/inbound",
        &svc,
        Some(&json!({"user_id": "alice", "sender": "kin@home.example.test", "ics": reply})),
    )
    .await;
    assert_eq!((s, b["applied"].clone()), (200, json!(true)));
    let now: String = String::from_utf8(
        w.db.admin
            .query_one("SELECT raw FROM pim.cal_object WHERE uid = 'rep-1'", &[])
            .await
            .unwrap()
            .get::<_, Vec<u8>>(0),
    )
    .unwrap();
    assert!(now.contains("PARTSTAT=ACCEPTED"));
    // the same answer from a different verified sender: an inbox item, nothing changed
    let (_, b) = json_http(
        api.addr,
        "POST",
        "/v1/pim/sched/inbound",
        &svc,
        Some(&json!({"user_id": "alice", "sender": "other@example.test", "ics": reply})),
    )
    .await;
    assert_eq!(b["applied"], json!(false));
    // a person cannot use the door
    let (s, _) = json_http(
        api.addr,
        "POST",
        "/v1/pim/sched/inbound",
        &[("x-eri-person", "alice")],
        Some(&json!({"user_id": "alice", "sender": "x@example.test", "ics": reply})),
    )
    .await;
    assert_eq!(s, 403);
    assert!(w.rec.sent().is_empty());
    assert_eq!(count(&w, "SELECT count(*) FROM pim.sched_ledger").await, 0);
    assert_eq!(count(&w, "SELECT count(*) FROM pim.sched_inbox").await, 1);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_person_linked_to_an_event_is_never_written_to() {
    need_pg!();
    let w = world(Mode::Live, true).await;
    let dav = start_dav_sched(w.store.clone(), 1000, w.sched.clone()).await;
    let (_, tok) = make_token(&w.store, "alice", "laptop").await;
    let book = w.store.default_book("alice").await.unwrap().unwrap();
    let card = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:card-dora\r\nFN:Dora Fixture\r\nN:Fixture;Dora;;;\r\nEND:VCARD\r\n";
    w.store
        .put_card_dav(
            book,
            "alice",
            "dora.vcf",
            card.as_bytes(),
            &Cond::default(),
            "t",
        )
        .await
        .unwrap();
    let with_link = |uid: &str, att: &[&str]| {
        let base = String::from_utf8(ics(
            uid,
            "20270115T080000Z",
            "20270301T100000Z",
            "Lunch",
            att,
            "",
        ))
        .unwrap();
        base.replace("END:VEVENT", "X-ERI-LINKED-PERSON:urn:eri:person:card-dora\r\nX-ERI-LINKED-PERSON:urn:eri:person:card-nobody\r\nEND:VEVENT").into_bytes()
    };
    // a person, after go-live, makes events that name people only as links: it is the case that WOULD send if a link were an invitation
    assert_eq!(
        put(&w, dav.addr, &tok, "l1.ics", with_link("link-1", &[])).await,
        201
    );
    assert_eq!(
        put(&w, dav.addr, &tok, "l1.ics", {
            let s = String::from_utf8(with_link("link-1", &[]))
                .unwrap()
                .replace("20270301", "20270305");
            s.into_bytes()
        })
        .await,
        204
    );
    assert!(w.rec.sent().is_empty(), "a linked person was written to");
    assert_eq!(count(&w, "SELECT count(*) FROM pim.sched_ledger").await, 0);
    // the link is there: it is indexed for the person's page, and it is the only thing that happened
    assert_eq!(
        count(&w, "SELECT count(*) FROM pim.event_person_link").await,
        1
    );
    // an event with a link AND an invitation: one message, to the invited person, and it does not say who else is linked
    assert_eq!(
        put(
            &w,
            dav.addr,
            &tok,
            "l2.ics",
            with_link("link-2", &["kin@home.example.test"])
        )
        .await,
        201
    );
    let sent = w.rec.sent();
    assert_eq!(sent.len(), 1);
    assert_eq!(
        sent[0].envelope_to,
        vec!["kin@home.example.test".to_string()]
    );
    let text = String::from_utf8_lossy(&sent[0].mime).to_string();
    assert!(!text.contains("card-dora") && !text.contains("X-ERI"));
    // the message is base64 inside the MIME: look inside it too
    let body = text
        .split("Content-Transfer-Encoding: base64")
        .nth(2)
        .unwrap_or("")
        .lines()
        .skip(2)
        .take_while(|l| !l.starts_with("--"))
        .collect::<String>();
    let decoded = String::from_utf8_lossy(&decode_b64(&body)).to_string();
    assert!(
        decoded.contains("METHOD:REQUEST")
            && !decoded.contains("card-dora")
            && !decoded.contains("X-ERI-LINKED"),
        "{decoded}"
    );
    // import-like writes of linked events (the data path) with the live sender installed: nothing, nothing in the ledger
    for i in 0..10 {
        w.store
            .put_object(
                w.cal,
                &format!("imp{i}.ics"),
                &with_link(&format!("imp-{i}"), &["a@example.test"]),
                &Cond::default(),
                "import:test",
            )
            .await
            .unwrap();
    }
    assert_eq!(w.rec.sent().len(), 1);
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.sched_ledger WHERE uid LIKE 'imp-%'"
        )
        .await,
        0
    );
    w.db.drop().await;
}

fn decode_b64(s: &str) -> Vec<u8> {
    const T: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = Vec::new();
    let (mut acc, mut bits) = (0u32, 0);
    for c in s.bytes().filter(|c| *c != b'=') {
        if let Some(v) = T.iter().position(|t| *t == c) {
            acc = (acc << 6) | v as u32;
            bits += 6;
            if bits >= 8 {
                bits -= 8;
                out.push((acc >> bits) as u8);
                acc &= (1 << bits) - 1;
            }
        }
    }
    out
}
