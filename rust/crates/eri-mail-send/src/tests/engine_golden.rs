// SPDX-License-Identifier: MPL-2.0
//! The golden cases of docs/dev/eri-mail-send-contract.md section 6 (those that need the engine), plus limits, kill switch, dry run
//! and the internal interface. Time is a fake clock; providers are scripted fakes.
use super::*;
use crate::engine::{AllowList, Later, SendReq};
use crate::schedule;
use chrono::NaiveDate;
use serde_json::Value;

fn setup(
    name: &str,
) -> (
    std::path::PathBuf,
    FakeClock,
    Arc<FakeSender>,
    Arc<TestDir>,
    Engine,
) {
    let dir = tmp(name);
    let clock = FakeClock::new(T0);
    let s = Arc::new(FakeSender::default());
    let d = TestDir::with(s.clone());
    let e = engine_on(&dir, d.clone(), &clock, Mode::Live);
    (dir, clock, s, d, e)
}

fn card(e: &Engine) -> String {
    e.create_card("alice", "box1", draft(), "").unwrap()["id"]
        .as_str()
        .unwrap()
        .to_string()
}

fn state(e: &Engine, id: &str) -> String {
    e.get("alice", id).unwrap()["state"]
        .as_str()
        .unwrap()
        .to_string()
}

fn now_send(e: &Engine, id: &str) -> Value {
    e.send("alice", id, SendReq::default()).unwrap()
}

#[tokio::test]
async fn happy_path_waits_out_the_undo_window_then_sends_once() {
    let (_d, clock, s, _dir, e) = setup("happy");
    let id = card(&e);
    let v = now_send(&e, &id);
    assert_eq!(
        (v["state"].as_str(), v["undo_left_s"].as_i64()),
        (Some("sending"), Some(10))
    );
    clock.advance(5);
    assert_eq!(e.tick().await.unwrap(), 0);
    assert_eq!(s.count(), 0);
    clock.advance(5);
    e.tick().await.unwrap();
    assert_eq!((state(&e, &id), s.count()), ("sent".to_string(), 1));
    e.tick().await.unwrap();
    assert_eq!(s.count(), 1);
    let p = s.calls.lock().unwrap()[0].clone();
    assert!(
        p.message_id.starts_with("<eri.")
            && p.rfc822
                .windows(p.message_id.len())
                .any(|w| w == p.message_id.as_bytes())
    );
    assert_eq!(p.rcpt, vec!["bob@example.com"]);
    assert_eq!(p.mail_from, "alice@example.com");
}

#[tokio::test]
async fn golden_8_undo_inside_the_window_sends_nothing_and_after_it_is_refused() {
    let (_d, clock, s, _dir, e) = setup("undo");
    let id = card(&e);
    now_send(&e, &id);
    clock.advance(3);
    assert_eq!(e.undo("alice", &id).unwrap()["state"], "undone");
    clock.advance(60);
    e.tick().await.unwrap();
    assert_eq!(s.count(), 0);
    now_send(&e, &id); // a new attempt
    clock.advance(10);
    e.tick().await.unwrap();
    let late = e.undo("alice", &id).unwrap();
    assert_eq!(
        (late["state"].as_str(), late["undo_refused"].as_str()),
        (Some("sent"), Some("mail.too_late"))
    );
    assert_eq!(s.count(), 1);
}

#[tokio::test]
async fn undo_window_is_per_mailbox_and_clamped() {
    let (_d, _c, _s, dir, e) = setup("window");
    for (want, got) in [(1, 5), (12, 12), (99, 30)] {
        dir.boxes
            .lock()
            .unwrap()
            .values_mut()
            .for_each(|b| b.undo_s = want);
        let id = card(&e);
        assert_eq!(now_send(&e, &id)["undo_left_s"].as_i64(), Some(got));
    }
}

#[tokio::test]
async fn golden_3_a_429_retries_with_backoff_and_the_same_message_id() {
    let (_d, clock, s, _dir, e) = setup("r429");
    s.push(Err(SendError::retry("mail.rate_limited", 120)));
    let id = card(&e);
    now_send(&e, &id);
    clock.advance(10);
    e.tick().await.unwrap();
    let v = e.get("alice", &id).unwrap();
    assert_eq!(
        (v["state"].as_str(), v["retry_at"].as_i64()),
        (Some("sending"), Some(T0 + 10 + 120))
    );
    clock.advance(60);
    e.tick().await.unwrap();
    assert_eq!(s.count(), 1); // Retry-After wins over the 60 s backoff
    clock.advance(60);
    e.tick().await.unwrap();
    assert_eq!((state(&e, &id), s.count()), ("sent".to_string(), 2));
    let c = s.calls.lock().unwrap();
    assert_eq!(c[0].message_id, c[1].message_id);
    drop(c);
    // not undoable while retrying: only the window can be undone
}

#[tokio::test]
async fn retries_are_bounded() {
    let (_d, clock, s, _dir, e) = setup("bound");
    for _ in 0..10 {
        s.push(Err(SendError::retry("mail.unreachable", 1)));
    }
    let id = card(&e);
    now_send(&e, &id);
    for _ in 0..12 {
        clock.advance(4000);
        e.tick().await.unwrap();
    }
    assert_eq!((state(&e, &id), s.count()), ("failed".to_string(), 5));
    assert_eq!(e.get("alice", &id).unwrap()["result"], "mail.unreachable");
}

#[tokio::test]
async fn golden_4_a_5xx_is_unknown_and_only_a_clean_not_found_allows_one_retry() {
    let (_d, clock, s, _dir, e) = setup("unk");
    s.push(Err(SendError::unknown("mail.unknown")));
    s.push_found(Some(false));
    let id = card(&e);
    now_send(&e, &id);
    clock.advance(10);
    e.tick().await.unwrap();
    assert_eq!(state(&e, &id), "unknown");
    clock.advance(30);
    e.tick().await.unwrap();
    assert_eq!((state(&e, &id), s.count()), ("unknown".to_string(), 1)); // still settling
    clock.advance(40);
    e.tick().await.unwrap();
    assert_eq!((state(&e, &id), s.count()), ("sent".to_string(), 2));
    {
        let c = s.calls.lock().unwrap();
        assert_eq!(c[0].message_id, c[1].message_id);
    }
    // it was in the sent mail all along: no second send
    let id2 = card(&e);
    s.push(Err(SendError::unknown("mail.unknown")));
    s.push_found(Some(true));
    now_send(&e, &id2);
    clock.advance(10);
    e.tick().await.unwrap();
    clock.advance(100);
    e.tick().await.unwrap();
    assert_eq!((state(&e, &id2), s.count()), ("sent".to_string(), 3));
    // the provider cannot tell: it stays unknown for the person, never retried
    let id3 = card(&e);
    s.push(Err(SendError::unknown("mail.unknown")));
    now_send(&e, &id3);
    clock.advance(10);
    e.tick().await.unwrap();
    for _ in 0..3 {
        clock.advance(700);
        e.tick().await.unwrap();
    }
    assert_eq!((state(&e, &id3), s.count()), ("unknown".to_string(), 4));
}

#[tokio::test]
async fn golden_5_a_token_revoked_mid_send_is_failed_and_final() {
    let (_d, clock, s, _dir, e) = setup("revoked");
    s.push(Err(SendError::not_sent("mail.needs_reauth")));
    let id = card(&e);
    now_send(&e, &id);
    clock.advance(10);
    e.tick().await.unwrap();
    assert_eq!((state(&e, &id), s.count()), ("failed".to_string(), 1));
    clock.advance(10_000);
    e.tick().await.unwrap();
    assert_eq!(s.count(), 1);
    // the person can fix the connection and send again: a NEW attempt, a new Message-ID
    now_send(&e, &id);
    clock.advance(10);
    e.tick().await.unwrap();
    let c = s.calls.lock().unwrap();
    assert_eq!(c.len(), 2);
    assert_ne!(c[0].message_id, c[1].message_id);
}

#[tokio::test]
async fn golden_6_double_click_and_double_dispatch_send_once() {
    let (_d, clock, s, _dir, e) = setup("double");
    let id = card(&e);
    now_send(&e, &id);
    let again = now_send(&e, &id); // second click: same attempt
    assert_eq!(again["attempt"], 1);
    clock.advance(10);
    let (a, b) = (e.dispatch(&id).await, e.dispatch(&id).await);
    assert_eq!((a.as_str(), b.as_str()), ("sent", "sent"));
    assert_eq!(s.count(), 1);
}

#[tokio::test]
async fn golden_7_a_crash_between_the_claim_and_the_provider_is_resolved_not_resent() {
    let (dir, clock, s, _d, e) = setup("crash");
    let id = card(&e);
    now_send(&e, &id);
    clock.advance(10);
    // the process dies after the claim, before (or during) the provider call
    e.out
        .with(|db| {
            db.execute(
                "UPDATE cards SET state='dispatching', lease_until=?1 WHERE id=?2",
                rusqlite::params![T0 + 200, id],
            )
        })
        .unwrap();
    e.out.idem_claim(&format!("card:{id}:1"), T0).unwrap();
    drop(e);
    let s2 = Arc::new(FakeSender::default());
    let d2 = TestDir::with(s2.clone());
    let e2 = engine_on(&dir, d2, &clock, Mode::Live);
    assert_eq!(e2.recover().unwrap(), 1);
    assert_eq!(state(&e2, &id), "unknown");
    // right after the restart the provider's sent index may not show the message yet: nobody asks, nobody resends
    s2.push_found(Some(false));
    e2.tick().await.unwrap();
    assert_eq!(
        (state(&e2, &id), s2.count(), s.count()),
        ("unknown".to_string(), 0, 0)
    );
    // after the settle time, «cannot tell» keeps it unknown for the person
    s2.found.lock().unwrap().clear();
    s2.push_found(None);
    clock.advance(61);
    e2.tick().await.unwrap();
    assert_eq!((state(&e2, &id), s2.count()), ("unknown".to_string(), 0));
    s2.push_found(Some(true));
    clock.advance(700);
    e2.tick().await.unwrap();
    assert_eq!((state(&e2, &id), s2.count()), ("sent".to_string(), 0));
}

#[tokio::test]
async fn a_crash_then_not_found_is_retried_only_after_the_settle_time_with_the_same_message_id() {
    let (dir, clock, _s, _d, e) = setup("crash2");
    let id = card(&e);
    now_send(&e, &id);
    clock.advance(10);
    e.out
        .with(|db| {
            db.execute(
                "UPDATE cards SET state='dispatching', lease_until=?1 WHERE id=?2",
                rusqlite::params![T0 + 700, id],
            )
        })
        .unwrap();
    drop(e);
    let s2 = Arc::new(FakeSender::default());
    let e2 = engine_on(&dir, TestDir::with(s2.clone()), &clock, Mode::Live);
    e2.recover().unwrap();
    s2.push_found(Some(false));
    s2.push_found(Some(false));
    e2.tick().await.unwrap();
    assert_eq!((state(&e2, &id), s2.count()), ("unknown".to_string(), 0)); // too early to trust a «no»
    clock.advance(61);
    e2.tick().await.unwrap();
    assert_eq!((state(&e2, &id), s2.count()), ("sent".to_string(), 1));
}

#[tokio::test]
async fn a_restart_inside_the_window_fails_closed() {
    let (dir, clock, _s, _d, e) = setup("restart");
    let id = card(&e);
    now_send(&e, &id);
    drop(e);
    let s2 = Arc::new(FakeSender::default());
    let e2 = engine_on(&dir, TestDir::with(s2.clone()), &clock, Mode::Live);
    e2.recover().unwrap();
    clock.advance(100);
    e2.tick().await.unwrap();
    assert_eq!((state(&e2, &id), s2.count()), ("draft".to_string(), 0));
}

#[tokio::test]
async fn golden_9_send_later_survives_a_restart_runs_once_with_two_workers_and_cancels() {
    let (dir, clock, s, _d, e) = setup("later");
    let tz = schedule::parse_tz("Europe/Paris").unwrap();
    let now = schedule::local_to_utc(
        tz,
        NaiveDate::from_ymd_opt(2027, 3, 27)
            .unwrap()
            .and_hms_opt(22, 0, 0)
            .unwrap(),
    );
    clock.set(now);
    let id = card(&e);
    let v = e
        .send(
            "alice",
            &id,
            SendReq {
                draft: None,
                later: Some(Later {
                    due_utc: None,
                    preset: Some("tomorrow".into()),
                    tz: "Europe/Paris".into(),
                }),
            },
        )
        .unwrap();
    // Saturday 22:00 CET -> «tomorrow 08:00» is Sunday 08:00 CEST (the clocks went forward in between) = 06:00 UTC
    let want = schedule::local_to_utc(
        schedule::parse_tz("UTC").unwrap(),
        NaiveDate::from_ymd_opt(2027, 3, 28)
            .unwrap()
            .and_hms_opt(6, 0, 0)
            .unwrap(),
    );
    assert_eq!(
        (v["state"].as_str(), v["due_utc"].as_i64()),
        (Some("scheduled"), Some(want))
    );
    // a second card, cancelled before it is due
    let id2 = card(&e);
    e.send(
        "alice",
        &id2,
        SendReq {
            draft: None,
            later: Some(Later {
                due_utc: Some(want),
                preset: None,
                tz: "UTC".into(),
            }),
        },
    )
    .unwrap();
    assert_eq!(e.cancel("alice", &id2).unwrap()["state"], "draft");
    // restart before it is due: still scheduled, nothing sent
    drop(e);
    let (sa, sb) = (
        Arc::new(FakeSender::default()),
        Arc::new(FakeSender::default()),
    );
    let a = engine_on(&dir, TestDir::with(sa.clone()), &clock, Mode::Live);
    a.recover().unwrap();
    clock.set(want - 1);
    a.tick().await.unwrap();
    assert_eq!(sa.count(), 0);
    assert_eq!(state(&a, &id), "scheduled");
    // two workers on the same file, at the due time: exactly one send
    let b = engine_on(&dir, TestDir::with(sb.clone()), &clock, Mode::Live);
    clock.set(want);
    let (ra, rb) = tokio::join!(a.tick(), b.tick());
    ra.unwrap();
    rb.unwrap();
    assert_eq!(sa.count() + sb.count(), 1);
    assert_eq!(state(&a, &id), "sent");
    assert_eq!(state(&a, &id2), "draft");
    assert_eq!(s.count(), 0);
}

#[tokio::test]
async fn send_later_refuses_bad_times_and_too_many() {
    let (_d, _c, _s, _dir, e) = setup("badtime");
    let id = card(&e);
    for l in [
        Later {
            due_utc: Some(T0 - 5),
            preset: None,
            tz: "UTC".into(),
        },
        Later {
            due_utc: Some(T0 + 400 * 86_400),
            preset: None,
            tz: "UTC".into(),
        },
        Later {
            due_utc: Some(T0 + 60),
            preset: None,
            tz: "Mars/Base".into(),
        },
        Later {
            due_utc: None,
            preset: Some("someday".into()),
            tz: "UTC".into(),
        },
    ] {
        assert_eq!(
            e.send(
                "alice",
                &id,
                SendReq {
                    draft: None,
                    later: Some(l)
                }
            )
            .unwrap_err()
            .status,
            422
        );
    }
}

#[tokio::test]
async fn golden_10_gates_aliases_and_the_kill_switch_move_no_byte() {
    let (_d, clock, s, dir, e) = setup("gates");
    let mut bad = draft();
    bad.from = "mallory@example.org".into();
    assert_eq!(
        e.create_card("alice", "box1", bad, "").unwrap_err().code,
        "mail.from_alias"
    );
    let mut ok = draft();
    ok.from = "alice.work@example.com".into();
    assert!(e.create_card("alice", "box1", ok, "").is_ok());
    assert_eq!(
        e.create_card("bob", "box1", draft(), "").unwrap_err().code,
        "mail.mailbox"
    );
    let id = card(&e);
    dir.set_send(false);
    let r = e.send("alice", &id, SendReq::default()).unwrap_err();
    assert_eq!((r.status, r.code), (403, "mail.write_off"));
    dir.set_send(true);
    e.set_mode(Mode::Off);
    assert_eq!(
        e.send("alice", &id, SendReq::default()).unwrap_err().code,
        "mail.write_disabled"
    );
    e.set_mode(Mode::Live);
    now_send(&e, &id);
    e.set_mode(Mode::Off); // the switch is thrown while the card waits
    clock.advance(100);
    assert_eq!(e.tick().await.unwrap(), 0);
    assert_eq!((state(&e, &id), s.count()), ("sending".to_string(), 0));
    e.set_mode(Mode::Live);
    e.tick().await.unwrap();
    assert_eq!((state(&e, &id), s.count()), ("sent".to_string(), 1));
    // turning the person's switch off after a card is scheduled stops it at dispatch time
    let id2 = card(&e);
    now_send(&e, &id2);
    dir.set_send(false);
    clock.advance(20);
    e.tick().await.unwrap();
    assert_eq!((state(&e, &id2), s.count()), ("failed".to_string(), 1));
}

#[tokio::test]
async fn dry_run_runs_everything_but_the_provider() {
    let (_d, clock, s, _dir, e) = setup("dry");
    e.set_mode(Mode::DryRun);
    let id = card(&e);
    now_send(&e, &id);
    clock.advance(10);
    e.tick().await.unwrap();
    let v = e.get("alice", &id).unwrap();
    assert_eq!(
        (v["state"].as_str(), v["result"].as_str(), s.count()),
        (Some("sent"), Some("dry_run"), 0)
    );
}

#[tokio::test]
async fn limits_per_minute_per_recipient_and_per_provider() {
    let (_d, clock, _s, _dir, mut e) = setup("limits");
    e.cfg.per_min = 3;
    for _ in 0..3 {
        let id = card(&e);
        now_send(&e, &id);
    }
    let id = card(&e);
    let r = e.send("alice", &id, SendReq::default()).unwrap_err();
    assert_eq!((r.status, r.code), (429, "mail.rate"));
    clock.advance(61);
    assert!(e.send("alice", &id, SendReq::default()).is_ok());
    e.cfg.per_min = 100;
    e.cfg.per_recipient_day = 2;
    for i in 0..3 {
        let mut d = draft();
        d.to = vec!["dana@example.com".into()];
        let id = e.create_card("alice", "box1", d, "").unwrap()["id"]
            .as_str()
            .unwrap()
            .to_string();
        let r = e.send("alice", &id, SendReq::default());
        if i < 2 {
            assert!(r.is_ok())
        } else {
            assert_eq!(r.unwrap_err().code, "mail.rate_recipient")
        }
    }
    e.cfg.per_recipient_day = 100;
    e.cfg.provider_day = 1;
    let id = card(&e);
    let r = e.send("alice", &id, SendReq::default());
    assert!(r.is_ok());
    let id = card(&e);
    assert_eq!(
        e.send("alice", &id, SendReq::default()).unwrap_err().code,
        "mail.rate"
    );
}

#[tokio::test]
async fn a_refused_send_consumes_no_token_and_leaves_the_card_a_draft() {
    let (_d, _c, _s, _dir, mut e) = setup("limits-atomic");
    e.cfg.per_min = 2;
    e.cfg.per_recipient_day = 1;
    let mk = |e: &Engine| {
        let mut d = draft();
        d.to = vec!["dana@example.com".into()];
        e.create_card("alice", "box1", d, "").unwrap()["id"]
            .as_str()
            .unwrap()
            .to_string()
    };
    let first = mk(&e);
    now_send(&e, &first);
    // the per-recipient bucket is full: the refusal must not spend one of the two per-minute tokens
    for _ in 0..3 {
        let id = mk(&e);
        let r = e.send("alice", &id, SendReq::default()).unwrap_err();
        assert_eq!((r.status, r.code), (429, "mail.rate_recipient"));
        assert_eq!(state(&e, &id), "draft");
    }
    let other = card(&e); // bob: one minute token is left
    assert!(e.send("alice", &other, SendReq::default()).is_ok());
}

#[tokio::test]
async fn a_lost_state_race_consumes_no_token() {
    let (_d, _c, _s, _dir, mut e) = setup("limits-race");
    e.cfg.per_min = 1;
    let id = card(&e);
    now_send(&e, &id);
    // the card is already sending: a second plain send is a no-op view, and a scheduled one is a 409
    let later = SendReq {
        later: Some(crate::engine::Later {
            preset: None,
            due_utc: Some(T0 + 3600),
            tz: "UTC".into(),
        }),
        ..Default::default()
    };
    let r = e.send("alice", &id, later).unwrap_err();
    assert_eq!(r.status, 409);
    e.undo("alice", &id).unwrap();
    // the undone card sends again: the one per-minute token was spent once, so this one is refused, not double-spent
    let r = e.send("alice", &id, SendReq::default()).unwrap_err();
    assert_eq!((r.status, r.code), (429, "mail.rate"));
    assert_eq!(state(&e, &id), "undone");
}

#[tokio::test]
async fn new_recipient_and_external_domain_are_hints_not_blocks() {
    let (_d, _c, _s, _dir, e) = setup("hint");
    let mut d = draft();
    d.to = vec!["stranger@example.net".into(), "bob@example.com".into()];
    let v = e.create_card("alice", "box1", d, "").unwrap();
    let w = v["warnings"].as_array().unwrap();
    assert_eq!(w.len(), 1);
    assert_eq!(
        (w[0]["address"].as_str(), w[0]["new"].as_bool()),
        (Some("stranger@example.net"), Some(true))
    );
    assert!(
        e.send("alice", v["id"].as_str().unwrap(), SendReq::default())
            .is_ok()
    );
}

#[tokio::test]
async fn another_persons_card_is_not_found() {
    let (_d, _c, _s, _dir, e) = setup("owner");
    let id = card(&e);
    assert_eq!(e.get("bob", &id).unwrap_err().status, 404);
    assert_eq!(
        e.send("bob", &id, SendReq::default()).unwrap_err().status,
        404
    );
    assert_eq!(e.undo("bob", &id).unwrap_err().status, 404);
}

#[tokio::test]
async fn internal_interface_holds_the_message_to_the_callers_allow_list() {
    let (_d, _c, s, _dir, e) = setup("prepared");
    let allow = AllowList::new(["bob@example.com", "carol@example.com"]);
    let mk = |rcpt: Vec<&str>, hdr_extra: &str| {
        Prepared {
        mailbox: "box1".into(), mail_from: "alice@example.com".into(), rcpt: rcpt.iter().map(|s| s.to_string()).collect(),
        message_id: "<i1@example.com>".into(), thread_id: String::new(),
        rfc822: format!("From: alice@example.com\r\nTo: bob@example.com\r\n{hdr_extra}Subject: Invitation\r\n\r\nbody\r\n").into_bytes(),
    }
    };
    // an envelope recipient outside the list
    let e1 = e
        .send_prepared(
            "alice",
            &mk(vec!["bob@example.com", "eve@example.org"], ""),
            "k1",
            &allow,
        )
        .await
        .unwrap_err();
    assert_eq!(e1.code, "mail.recipient_not_allowed");
    // a Bcc smuggled into the headers
    let e2 = e
        .send_prepared(
            "alice",
            &mk(vec!["bob@example.com"], "Bcc: eve@example.org\r\n"),
            "k2",
            &allow,
        )
        .await
        .unwrap_err();
    assert_eq!(e2.code, "mail.recipient_not_allowed");
    assert_eq!(
        e.send_prepared("alice", &mk(vec![], ""), "k3", &allow)
            .await
            .unwrap_err()
            .code,
        "mail.recipient_not_allowed"
    );
    assert_eq!(s.count(), 0);
    // the good one, twice under one key: one send
    let good = mk(vec!["bob@example.com"], "");
    assert!(e.send_prepared("alice", &good, "k4", &allow).await.is_ok());
    assert_eq!(
        e.send_prepared("alice", &good, "k4", &allow)
            .await
            .unwrap()
            .note,
        "replay"
    );
    assert_eq!(s.count(), 1);
    // a failure that left nothing can be offered again under the same key; an unknown one cannot
    s.push(Err(SendError::retry("mail.rate_limited", 60)));
    assert!(e.send_prepared("alice", &good, "k5", &allow).await.is_err());
    assert!(e.send_prepared("alice", &good, "k5", &allow).await.is_ok());
    s.push(Err(SendError::unknown("mail.unknown")));
    assert_eq!(
        e.send_prepared("alice", &good, "k6", &allow)
            .await
            .unwrap_err()
            .outcome,
        crate::error::Outcome::Unknown
    );
    assert_eq!(
        e.send_prepared("alice", &good, "k6", &allow)
            .await
            .unwrap_err()
            .outcome,
        crate::error::Outcome::Unknown
    );
    assert_eq!(s.count(), 4);
    // kill switch and the person's switch apply here too
    e.set_mode(Mode::Off);
    assert_eq!(
        e.send_prepared("alice", &good, "k7", &allow)
            .await
            .unwrap_err()
            .code,
        "mail.write_disabled"
    );
}

#[tokio::test]
async fn golden_11_privacy_canary_nothing_personal_in_audit_errors_or_the_file() {
    let (dir, clock, s, _d, e) = setup("canary");
    let mut d = draft();
    d.subject = "CANARY-SUBJECT-91".into();
    d.to = vec!["canary-91@example.com".into()];
    d.body = "CANARY-BODY-91".into();
    let mut seen = String::new(); // what the person's own API answers show
    let mut internal = String::new(); // audit rows and errors: nothing of the person at all
    for script in [
        Ok(SendResult::default()),
        Err(SendError::not_sent("mail.rejected")),
        Err(SendError::unknown("mail.unknown")),
        Err(SendError::retry("mail.rate_limited", 5)),
    ] {
        s.push(script);
        let v = e.create_card("alice", "box1", d.clone(), "").unwrap();
        let id = v["id"].as_str().unwrap().to_string();
        seen += &v.to_string();
        seen += &now_send(&e, &id).to_string();
        clock.advance(11);
        e.tick().await.unwrap();
        seen += &e.get("alice", &id).unwrap().to_string();
    }
    let allow = AllowList::new(["nobody@example.com"]);
    let p = Prepared {
        mailbox: "box1".into(),
        mail_from: "alice@example.com".into(),
        rcpt: vec!["canary-91@example.com".into()],
        message_id: "<c@example.com>".into(),
        thread_id: String::new(),
        rfc822: b"Subject: CANARY-SUBJECT-91\r\n\r\nx".to_vec(),
    };
    internal += &format!(
        "{:?}",
        e.send_prepared("alice", &p, "ck", &allow)
            .await
            .unwrap_err()
    );
    internal += &format!(
        "{}",
        e.send("alice", "mc_nope", SendReq::default()).unwrap_err()
    );
    internal += &e
        .out
        .with(|db| {
            let mut st = db.prepare(
                "SELECT ts, card_ref, mailbox_ref, attempt, state, code, size_class FROM audit",
            )?;
            let rows = st.query_map([], |r| {
                Ok(format!(
                    "{:?}",
                    (
                        r.get::<_, i64>(0)?,
                        r.get::<_, String>(1)?,
                        r.get::<_, String>(2)?,
                        r.get::<_, i64>(3)?,
                        r.get::<_, String>(4)?,
                        r.get::<_, String>(5)?,
                        r.get::<_, String>(6)?
                    )
                ))
            })?;
            Ok(rows.collect::<Result<Vec<_>, _>>()?.join("\n"))
        })
        .unwrap();
    assert!(!seen.to_lowercase().contains("canary"), "{seen}");
    let lower = internal.to_lowercase();
    assert!(
        !lower.contains("canary") && !lower.contains("alice") && !lower.contains("example.com"),
        "{internal}"
    );
    assert!(internal.contains("sent") && internal.contains("unknown"));
    drop(e);
    for f in std::fs::read_dir(&dir).unwrap() {
        let b = std::fs::read(f.unwrap().path()).unwrap();
        assert!(
            !b.windows(6).any(|w| w.eq_ignore_ascii_case(b"canary")),
            "plaintext content in the outbox file"
        );
    }
}
