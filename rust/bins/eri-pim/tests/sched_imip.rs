// SPDX-License-Identifier: MPL-2.0
//! The sending side of iMIP through a scripted mail layer (what the ledger records for each outcome), and the receiving side: a
//! scheduling mail becomes an inbox item that only a person accepts, and nothing it does sends anything. Needs `ERI_PIM_TEST_DSN`.

mod common;
use common::*;
use eri_pim_sched::gate::Mode;
use eri_pim_sched::imip;
use eri_pim_sched::outbound::{OutMessage, Outbound, SendError, SendFuture};
use eri_pim_server::sched::Sched;
use eri_pim_store::dav::Cond;
use serde_json::json;
use std::collections::VecDeque;
use std::sync::{Arc, Mutex};

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

/// A mail layer that answers from a script and keeps what it got.
#[derive(Default)]
struct Scripted {
    script: Mutex<VecDeque<Result<(), SendError>>>,
    got: Mutex<Vec<OutMessage>>,
}

impl Outbound for Scripted {
    fn send<'a>(&'a self, m: &'a OutMessage) -> SendFuture<'a> {
        Box::pin(async move {
            self.got.lock().unwrap().push(m.clone());
            self.script.lock().unwrap().pop_front().unwrap_or(Ok(()))
        })
    }
}

const LIVE_SINCE: &str = "2026-12-01T00:00:00Z";

fn event(uid: &str, seq: u32, start: &str, org: &str, att: &[&str]) -> String {
    let mut s = format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20270115T080000Z\r\nCREATED:20270115T080000Z\r\nDTSTART:{start}\r\nDTEND:{start}\r\nSUMMARY:Planning\r\nSEQUENCE:{seq}\r\nORGANIZER:mailto:{org}\r\n"
    );
    for a in att {
        s.push_str(&format!(
            "ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:{a}\r\n"
        ));
    }
    s.push_str("X-ERI-PERSON:injected\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n");
    s
}

fn with_method(ics: &str, method: &str) -> String {
    ics.replacen(
        "VERSION:2.0\r\n",
        &format!("VERSION:2.0\r\nMETHOD:{method}\r\n"),
        1,
    )
}

/// A mail carrying the calendar part the way a calendar program makes it: multipart/alternative, base64.
fn mail(ics: &str, method: &str, announced: &str) -> String {
    let b64 = {
        const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        let b = ics.as_bytes();
        let mut o = String::new();
        for c in b.chunks(3) {
            let n = (u32::from(c[0]) << 16)
                | (u32::from(*c.get(1).unwrap_or(&0)) << 8)
                | u32::from(*c.get(2).unwrap_or(&0));
            for k in 0..4 {
                if k <= c.len() {
                    o.push(T[((n >> (18 - 6 * k)) & 63) as usize] as char);
                } else {
                    o.push('=');
                }
            }
        }
        o
    };
    let _ = method;
    format!(
        "From: org@example.test\r\nTo: alice@home.example.test\r\nSubject: Invitation: Planning\r\nMIME-Version: 1.0\r\nContent-Type: multipart/alternative; boundary=\"bb1\"\r\n\r\n--bb1\r\nContent-Type: text/plain; charset=UTF-8\r\n\r\nYou are invited.\r\n--bb1\r\nContent-Type: text/calendar; charset=UTF-8; method={announced}\r\nContent-Transfer-Encoding: base64\r\n\r\n{b64}\r\n--bb1--\r\n"
    )
}

struct World {
    db: Db,
    store: eri_pim_store::Store,
    out: Arc<Scripted>,
    sched: Arc<Sched>,
}

async fn world(mode: Mode) -> World {
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    db.admin
        .execute(
            "UPDATE brain_settings SET value = $1::text::jsonb WHERE key = 'pim.scheduling'",
            &[&json!({"enabled": true, "live_since": LIVE_SINCE}).to_string()],
        )
        .await
        .unwrap();
    let out = Arc::new(Scripted::default());
    let mut s = Sched::off(store.clone());
    s.mode = mode;
    s.hosted_domains = vec!["home.example.test".into()];
    s.outbound = out.clone();
    s.now = Arc::new(|| {
        chrono::DateTime::parse_from_rfc3339("2027-01-15T09:00:00Z")
            .unwrap()
            .into()
    });
    World {
        db,
        store,
        out,
        sched: Arc::new(s),
    }
}

async fn count(w: &World, sql: &str) -> i64 {
    w.db.admin.query_one(sql, &[]).await.unwrap().get(0)
}

const SVC: [(&str, &str); 2] = [("x-eri-person", "mailer"), ("x-eri-actor-kind", "service")];
const PERSON: [(&str, &str); 2] = [("x-eri-person", "alice"), ("x-eri-via", "oidc")];
const AGENT: [(&str, &str); 2] = [("x-eri-person", "alice"), ("x-eri-via", "mcp-token")];

#[tokio::test(flavor = "multi_thread")]
async fn what_the_mail_layer_says_is_what_the_ledger_keeps() {
    need_pg!();
    let w = world(Mode::Live).await;
    let dav = start_dav_sched(w.store.clone(), 1000, w.sched.clone()).await;
    let (_, tok) = make_token(&w.store, "alice", "laptop").await;
    let put = |uid: &'static str, to: &'static str| {
        let body = event(uid, 0, "20270301T100000Z", "alice@home.example.test", &[to]).into_bytes();
        let tok = tok.clone();
        let addr = dav.addr;
        async move {
            raw_http(
                addr,
                "PUT",
                &format!("/dav/calendars/alice/calendar/{uid}.ics"),
                &[
                    ("Authorization".to_string(), basic_header("alice", &tok)),
                    (
                        "Content-Type".to_string(),
                        "text/calendar; charset=utf-8".to_string(),
                    ),
                ],
                &body,
            )
            .await
            .0
        }
    };
    {
        let mut s = w.out.script.lock().unwrap();
        s.push_back(Ok(()));
        s.push_back(Err(SendError::Unknown("mail.unknown".into())));
        s.push_back(Err(SendError::Held("mail.write_off".into())));
        s.push_back(Err(SendError::Transient("mail.rate_limited".into())));
        s.push_back(Err(SendError::Refused("mail.rejected".into())));
    }
    for (uid, to) in [
        ("s1", "a1@home.example.test"),
        ("s2", "a2@home.example.test"),
        ("s3", "a3@home.example.test"),
        ("s4", "a4@home.example.test"),
        ("s5", "a5@home.example.test"),
    ] {
        assert_eq!(put(uid, to).await, 201);
    }
    let got = w.out.got.lock().unwrap().clone();
    assert_eq!(got.len(), 5);
    // the message the mail layer receives is whole: person, mailbox, key, envelope and an iMIP body
    assert_eq!(got[0].person, "alice");
    assert_eq!(got[0].mailbox, "alice@home.example.test");
    assert_eq!(got[0].envelope_from, "alice@home.example.test");
    assert_eq!(got[0].envelope_to, vec!["a1@home.example.test".to_string()]);
    assert!(!got[0].idempotency_key.is_empty());
    let found = imip::extract(&got[0].mime).expect("the calendar part is there");
    assert_eq!(found.announced_method, "REQUEST");
    let text = String::from_utf8(found.ics).unwrap();
    assert!(
        text.contains("METHOD:REQUEST")
            && text.contains("ORGANIZER:mailto:alice@home.example.test")
    );
    // a private extension never leaves
    assert!(!text.contains("X-ERI-"));
    let status = |uid: &'static str| {
        let w = &w;
        async move {
            let r =
                w.db.admin
                    .query_one(
                        "SELECT status, reason FROM pim.sched_ledger WHERE uid = $1",
                        &[&uid],
                    )
                    .await
                    .unwrap();
            (r.get::<_, String>(0), r.get::<_, String>(1))
        }
    };
    assert_eq!(status("s1").await.0, "sent");
    let (st, why) = status("s2").await;
    assert_eq!(st, "failed");
    assert!(why.contains("do not resend"));
    assert_eq!(status("s3").await.0, "suppressed");
    let (st, why) = status("s4").await;
    assert_eq!(
        (st.as_str(), why.starts_with("transient")),
        ("failed", true)
    );
    assert_eq!(status("s5").await.0, "failed");
    // saving the first event again sends nothing more: the ledger holds its key
    assert_eq!(put("s1", "a1@home.example.test").await, 204);
    assert_eq!(w.out.got.lock().unwrap().len(), 5);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_mail_with_an_invitation_waits_for_a_person_and_sends_nothing() {
    need_pg!();
    let w = world(Mode::Live).await;
    let api = start_full(w.store.clone(), true, None, 300.0, w.sched.clone()).await;
    let ev = event(
        "in-1",
        0,
        "20270401T100000Z",
        "org@example.test",
        &["alice@home.example.test"],
    );
    let req = with_method(&ev, "REQUEST");
    let m = mail(&req, "REQUEST", "REQUEST");
    let (s, b) = json_http(
        api.addr,
        "POST",
        "/v1/pim/sched/inbound",
        &SVC,
        Some(&json!({"user_id": "alice", "sender": "org@example.test", "mime": m})),
    )
    .await;
    assert_eq!((s, b["applied"].clone()), (200, json!(false)));
    let id = b["inbox"].as_i64().unwrap();
    // delivered twice: one item
    let (_, b2) = json_http(
        api.addr,
        "POST",
        "/v1/pim/sched/inbound",
        &SVC,
        Some(&json!({"user_id": "alice", "sender": "org@example.test", "mime": m})),
    )
    .await;
    assert_eq!(
        (b2["inbox"].as_i64(), b2["duplicate"].clone()),
        (Some(id), json!(true))
    );
    assert_eq!(count(&w, "SELECT count(*) FROM pim.sched_inbox").await, 1);
    // nothing in the calendar yet
    assert_eq!(
        count(&w, "SELECT count(*) FROM pim.cal_object WHERE uid = 'in-1'").await,
        0
    );
    // the person sees it; an agent and a service cannot accept
    let (s, b) = json_http(api.addr, "GET", "/v1/pim/sched/inbox", &PERSON, None).await;
    assert_eq!(s, 200);
    assert_eq!(b["items"][0]["title"], json!("Planning"));
    assert_eq!(b["items"][0]["organizer_is_sender"], json!(true));
    for h in [&AGENT, &SVC] {
        let (s, _) = json_http(
            api.addr,
            "POST",
            &format!("/v1/pim/sched/inbox/{id}/accept"),
            h,
            Some(&json!({})),
        )
        .await;
        assert_eq!(s, 403);
    }
    // the person accepts: the event exists, unmarked for invitations, METHOD and private extensions gone
    let (s, b) = json_http(
        api.addr,
        "POST",
        &format!("/v1/pim/sched/inbox/{id}/accept"),
        &PERSON,
        Some(&json!({})),
    )
    .await;
    assert_eq!((s, b["applied"].clone()), (200, json!(true)));
    let r =
        w.db.admin
            .query_one(
                "SELECT raw, sched_mode FROM pim.cal_object WHERE uid = 'in-1'",
                &[],
            )
            .await
            .unwrap();
    let raw = String::from_utf8(r.get::<_, Vec<u8>>(0)).unwrap();
    assert!(!raw.contains("METHOD:") && !raw.contains("X-ERI-"));
    assert_eq!(r.get::<_, String>(1), "none");
    // twice is not twice
    let (s, _) = json_http(
        api.addr,
        "POST",
        &format!("/v1/pim/sched/inbox/{id}/accept"),
        &PERSON,
        Some(&json!({})),
    )
    .await;
    assert_eq!(s, 409);
    assert_eq!(
        count(&w, "SELECT count(*) FROM pim.cal_object WHERE uid = 'in-1'").await,
        1
    );
    // an update: a higher sequence replaces; the same or a lower one is stale
    let upd = with_method(
        &event(
            "in-1",
            1,
            "20270402T100000Z",
            "org@example.test",
            &["alice@home.example.test"],
        ),
        "REQUEST",
    );
    let (_, b) = json_http(api.addr, "POST", "/v1/pim/sched/inbound", &SVC, Some(&json!({"user_id": "alice", "sender": "org@example.test", "mime": mail(&upd, "REQUEST", "REQUEST")}))).await;
    let id2 = b["inbox"].as_i64().unwrap();
    let (s, _) = json_http(
        api.addr,
        "POST",
        &format!("/v1/pim/sched/inbox/{id2}/accept"),
        &PERSON,
        Some(&json!({})),
    )
    .await;
    assert_eq!(s, 200);
    assert_eq!(count(&w, "SELECT count(*) FROM pim.cal_object WHERE uid = 'in-1' AND convert_from(raw, 'UTF8') LIKE '%DTSTART:20270402T100000Z%'").await, 1);
    let old = with_method(
        &event(
            "in-1",
            1,
            "20270409T100000Z",
            "org@example.test",
            &["alice@home.example.test"],
        ),
        "REQUEST",
    );
    let (_, b) = json_http(
        api.addr,
        "POST",
        "/v1/pim/sched/inbound",
        &SVC,
        Some(&json!({"user_id": "alice", "sender": "org@example.test", "ics": old})),
    )
    .await;
    let id3 = b["inbox"].as_i64().unwrap();
    let (s, _) = json_http(
        api.addr,
        "POST",
        &format!("/v1/pim/sched/inbox/{id3}/accept"),
        &PERSON,
        Some(&json!({})),
    )
    .await;
    assert_eq!(s, 409);
    // a cancellation from the organizer marks the event cancelled and keeps it
    let can = with_method(
        &event(
            "in-1",
            2,
            "20270402T100000Z",
            "org@example.test",
            &["alice@home.example.test"],
        ),
        "CANCEL",
    );
    let (_, b) = json_http(
        api.addr,
        "POST",
        "/v1/pim/sched/inbound",
        &SVC,
        Some(&json!({"user_id": "alice", "sender": "org@example.test", "ics": can})),
    )
    .await;
    let id4 = b["inbox"].as_i64().unwrap();
    let (s, _) = json_http(
        api.addr,
        "POST",
        &format!("/v1/pim/sched/inbox/{id4}/accept"),
        &PERSON,
        Some(&json!({})),
    )
    .await;
    assert_eq!(s, 200);
    let raw = String::from_utf8(
        w.db.admin
            .query_one("SELECT raw FROM pim.cal_object WHERE uid = 'in-1'", &[])
            .await
            .unwrap()
            .get::<_, Vec<u8>>(0),
    )
    .unwrap();
    assert!(raw.contains("STATUS:CANCELLED") && raw.contains("SEQUENCE:2"));
    // through all of this: nothing was sent, nothing planned
    assert!(w.out.got.lock().unwrap().is_empty());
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
async fn a_forged_or_confused_invitation_cannot_be_accepted() {
    need_pg!();
    let w = world(Mode::Live).await;
    let api = start_full(w.store.clone(), true, None, 300.0, w.sched.clone()).await;
    // the mail layer verified `mallory`, the calendar says the organizer is `boss`
    let forged = with_method(
        &event(
            "f-1",
            0,
            "20270501T100000Z",
            "boss@example.test",
            &["alice@home.example.test"],
        ),
        "REQUEST",
    );
    let (_, b) = json_http(api.addr, "POST", "/v1/pim/sched/inbound", &SVC, Some(&json!({"user_id": "alice", "sender": "mallory@example.test", "mime": mail(&forged, "REQUEST", "REQUEST")}))).await;
    let id = b["inbox"].as_i64().unwrap();
    let (_, l) = json_http(api.addr, "GET", "/v1/pim/sched/inbox", &PERSON, None).await;
    assert_eq!(l["items"][0]["organizer_is_sender"], json!(false));
    let (s, _) = json_http(
        api.addr,
        "POST",
        &format!("/v1/pim/sched/inbox/{id}/accept"),
        &PERSON,
        Some(&json!({})),
    )
    .await;
    assert_eq!(s, 409);
    // the part announces CANCEL, the calendar says REQUEST: refused at the door
    let (s, _) = json_http(api.addr, "POST", "/v1/pim/sched/inbound", &SVC, Some(&json!({"user_id": "alice", "sender": "boss@example.test", "mime": mail(&forged, "REQUEST", "CANCEL")}))).await;
    assert_eq!(s, 422);
    // a mail with no calendar part
    let (s, _) = json_http(api.addr, "POST", "/v1/pim/sched/inbound", &SVC, Some(&json!({"user_id": "alice", "sender": "boss@example.test", "mime": "From: a@example.test\r\nSubject: hi\r\n\r\nhello\r\n"}))).await;
    assert_eq!(s, 422);
    // a cancellation for an event nobody has, and a counter-proposal: not acceptable, dismissable
    let counter = with_method(
        &event(
            "f-2",
            0,
            "20270501T100000Z",
            "alice@home.example.test",
            &["boss@example.test"],
        ),
        "COUNTER",
    );
    let (_, b) = json_http(
        api.addr,
        "POST",
        "/v1/pim/sched/inbound",
        &SVC,
        Some(&json!({"user_id": "alice", "sender": "boss@example.test", "ics": counter})),
    )
    .await;
    let cid = b["inbox"].as_i64().unwrap();
    let (s, _) = json_http(
        api.addr,
        "POST",
        &format!("/v1/pim/sched/inbox/{cid}/accept"),
        &PERSON,
        Some(&json!({})),
    )
    .await;
    assert_eq!(s, 422);
    let (s, _) = json_http(
        api.addr,
        "POST",
        &format!("/v1/pim/sched/inbox/{cid}/dismiss"),
        &PERSON,
        Some(&json!({})),
    )
    .await;
    assert_eq!(s, 200);
    // another person's inbox is not reachable
    let (s, _) = json_http(
        api.addr,
        "POST",
        &format!("/v1/pim/sched/inbox/{id}/accept"),
        &[("x-eri-person", "bob"), ("x-eri-via", "oidc")],
        Some(&json!({})),
    )
    .await;
    assert_eq!(s, 404);
    assert_eq!(
        count(
            &w,
            "SELECT count(*) FROM pim.cal_object WHERE uid LIKE 'f-%'"
        )
        .await,
        0
    );
    assert!(w.out.got.lock().unwrap().is_empty());
    let _ = Cond::default();
    w.db.drop().await;
}
