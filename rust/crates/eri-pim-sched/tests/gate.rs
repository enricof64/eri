// SPDX-License-Identifier: MPL-2.0
//! The gate, one reason at a time, in the order it checks them. Invented addresses only.
use chrono::{TimeZone, Utc};
use eri_pim_sched::gate::*;
use eri_pim_sched::imip;
use eri_pim_sched::intent::{Intent, Method};

fn policy(mode: Mode) -> Policy {
    Policy {
        mode,
        setting_on: true,
        kill: false,
        hosted_domains: vec!["home.example.test".into()],
        daily_limit: 3,
        burst_limit: 5,
    }
}

fn intent(to: &str) -> Intent {
    Intent {
        method: Method::Request,
        uid: "u1".into(),
        recurrence_id: String::new(),
        attendee: to.into(),
        sequence: 0,
        state_hash: "h".into(),
    }
}

fn ask<'a>(
    p: &'a Policy,
    who: Who,
    marked: bool,
    org: Option<&'a str>,
    i: &'a Intent,
    f: &'a Facts,
) -> Verdict {
    decide(&Ask {
        policy: p,
        who,
        event_marked: marked,
        organizer: org,
        intent: i,
        key: "k1",
        facts: f,
    })
}

fn facts() -> Facts {
    let mut f = Facts::default();
    f.internal.insert("kin@home.example.test".into());
    f.confirmed.insert("friend@example.test".into());
    f
}

const ORG: Option<&str> = Some("me@home.example.test");

#[test]
fn the_three_switches_and_the_default_are_off() {
    let i = intent("kin@home.example.test");
    let f = facts();
    for p in [
        Policy {
            kill: true,
            ..policy(Mode::Live)
        },
        Policy {
            setting_on: false,
            ..policy(Mode::Live)
        },
        policy(Mode::Off),
        policy(Mode::parse("")),
        policy(Mode::parse("yes please")),
    ] {
        assert_eq!(
            ask(&p, Who::Person, true, ORG, &i, &f),
            Verdict::Suppress(Reason::Off)
        );
    }
    assert_eq!(
        ask(&policy(Mode::Live), Who::Person, true, ORG, &i, &f),
        Verdict::Send
    );
    assert_eq!(
        ask(&policy(Mode::DryRun), Who::Person, true, ORG, &i, &f),
        Verdict::DryRun
    );
}

#[test]
fn only_a_person_sends_and_an_agent_only_proposes() {
    assert_eq!(who("oidc", "", false), Who::Person);
    assert_eq!(who("device", "", false), Who::Person);
    for (via, imp, svc) in [
        ("mcp-token", "", false),
        ("service-token", "", true),
        ("oidc", "admin", false),
        ("impersonation", "", false),
        ("anonymous", "", false),
        ("", "", false),
        ("lan", "", false),
    ] {
        assert_eq!(who(via, imp, svc), Who::Other, "{via}");
    }
    let i = intent("kin@home.example.test");
    assert_eq!(
        ask(&policy(Mode::Live), Who::Other, true, ORG, &i, &facts()),
        Verdict::Propose
    );
}

#[test]
fn an_unmarked_event_and_a_foreign_organizer_never_send() {
    let i = intent("kin@home.example.test");
    let p = policy(Mode::Live);
    assert_eq!(
        ask(&p, Who::Person, false, ORG, &i, &facts()),
        Verdict::Suppress(Reason::EventNotMarked)
    );
    for org in [
        Some("someone@gmail.example"),
        Some("me@home.example.test.evil.example"),
        None,
    ] {
        assert_eq!(
            ask(&p, Who::Person, true, org, &i, &facts()),
            Verdict::Suppress(Reason::OrganizerNotHosted),
            "{org:?}"
        );
    }
}

#[test]
fn a_message_is_planned_once_and_the_limits_hold() {
    let i = intent("kin@home.example.test");
    let p = policy(Mode::Live);
    let mut f = facts();
    f.known_keys.insert("k1".into());
    assert_eq!(ask(&p, Who::Person, true, ORG, &i, &f), Verdict::Duplicate);
    let mut f = facts();
    f.planned_today = 3;
    assert_eq!(
        ask(&p, Who::Person, true, ORG, &i, &f),
        Verdict::Suppress(Reason::DailyLimit)
    );
    let mut f = facts();
    f.recent_burst = 5;
    assert_eq!(
        ask(&p, Who::Person, true, ORG, &i, &f),
        Verdict::PendingConfirmation
    );
}

#[test]
fn the_first_invitation_to_a_new_external_address_waits_for_a_yes() {
    let p = policy(Mode::Live);
    let f = facts();
    assert_eq!(
        ask(&p, Who::Person, true, ORG, &intent("new@example.test"), &f),
        Verdict::PendingConfirmation
    );
    assert_eq!(
        ask(
            &p,
            Who::Person,
            true,
            ORG,
            &intent("friend@example.test"),
            &f
        ),
        Verdict::Send
    );
    assert_eq!(
        ask(
            &p,
            Who::Person,
            true,
            ORG,
            &intent("kin@home.example.test"),
            &f
        ),
        Verdict::Send
    );
}

#[test]
fn a_new_event_may_invite_only_if_it_is_new_future_and_made_after_go_live() {
    let t = |d: u32| Utc.with_ymd_and_hms(2027, 3, d, 9, 0, 0).unwrap();
    let live = Some(t(10));
    let now = t(12);
    // new, in the future, created after go-live
    assert!(may_invite_when_created(
        live,
        Some(t(11)),
        Some(t(20)),
        false,
        now,
        false
    ));
    // go-live never switched on
    assert!(!may_invite_when_created(
        None,
        Some(t(11)),
        Some(t(20)),
        false,
        now,
        false
    ));
    // a device uploading what it had since before go-live
    assert!(!may_invite_when_created(
        live,
        Some(t(2)),
        Some(t(20)),
        false,
        now,
        false
    ));
    // wholly in the past
    assert!(!may_invite_when_created(
        live,
        Some(t(11)),
        Some(t(11)),
        false,
        now,
        false
    ));
    // a series with no end is not "in the past"
    assert!(may_invite_when_created(
        live,
        Some(t(11)),
        Some(t(11)),
        true,
        now,
        false
    ));
    // the UID is already known
    assert!(!may_invite_when_created(
        live,
        Some(t(11)),
        Some(t(20)),
        false,
        now,
        true
    ));
}

#[test]
fn a_title_cannot_add_a_header_to_the_mail() {
    let cal = eri_pim_core::ical::parse(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:u\r\nDTSTAMP:20270101T000000Z\r\nDTSTART:20270310T100000Z\r\nSUMMARY:x\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").unwrap();
    let mail = imip::Mail {
        from: "me@home.example.test",
        to: "a@example.test",
        subject: "Invitation: x\r\nBcc: spy@example.test",
        text: "You are invited",
        method: "REQUEST",
        message_id: "id1@home.example.test",
        date: "Mon, 1 Mar 2027 09:00:00 +0000",
    };
    let m = String::from_utf8(imip::render(&mail, &cal)).unwrap();
    assert!(!m.lines().any(|l| l.starts_with("Bcc:")));
    assert!(m.contains("method=REQUEST") && m.contains("multipart/alternative"));
}
