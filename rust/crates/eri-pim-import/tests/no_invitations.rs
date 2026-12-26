// SPDX-License-Identifier: MPL-2.0
//! THE PRIVACY GUARANTEE of the import (docs/dev/eri-pim.md, "No outbound invitations"; docs/operate/pim-migration.md):
//! importing events that have attendees must never cause an invitation, a reply or any other message to leave.
//!
//! Three layers are checked here and one elsewhere:
//!
//! 1. the connectors reach the source with read verbs only, on one origin, and the number of requests is the expected one
//!    (a recording transport double: the only way out of this crate is a `Transport`);
//! 2. planning and applying have no transport at all: they take none, so nothing can be sent while they run;
//! 3. the attendees and organisers are stored byte for byte as the source had them (plain data, never acted upon);
//! 4. (`eri-pim-core/tests/no_send_paths.rs`, which scans this crate too) no source line of the crate can send mail, speak
//!    SMTP, build a scheduling message or open a connection of its own, and no sending crate is reachable from it.
mod support;

use eri_pim_import::bundle::{Bundle, SourceKind, SrcCollection, SrcItem};
use eri_pim_import::dav::DavConnector;
use eri_pim_import::plan::{Options, build_plan};
use eri_pim_import::transport::{Auth, Method};
use eri_pim_store::import::{Op, Snapshot};
use support::*;

/// A server with one calendar of 60 invited events and nothing else.
fn invited_server(n: usize) -> FakeDav {
    FakeDav {
        log: Default::default(),
        collections: vec![(
            "/dav/calendars/alice/work/".into(),
            "Work".into(),
            false,
            vec!["VEVENT"],
            invited_events(n),
        )],
    }
}

#[test]
fn importing_invited_events_sends_nothing_anywhere() {
    const N: usize = 60;
    let server = invited_server(N);
    let bundle = DavConnector {
        source_id: "src-a".into(),
        base: ORIGIN.into(),
        start: "/dav/calendars/alice/".into(),
        auth: Auth::Basic {
            user: "alice".into(),
            pass: "pw".into(),
        },
    }
    .pull(&server, "2026-12-23T00:00:00Z")
    .unwrap();

    // (1) read verbs only, one origin, the expected number of requests: 1 discovery + 1 listing + 2 multiget batches (50 + 10)
    let log = server.log.borrow();
    assert!(
        log.iter()
            .all(|(m, _)| matches!(m, Method::Propfind | Method::Report)),
        "{log:?}"
    );
    assert!(
        log.iter()
            .all(|(_, u)| u.starts_with("http://dav.example.test/"))
    );
    assert!(log.iter().all(|(_, u)| !u.contains("mailto")
        && !u.to_lowercase().contains("schedule")
        && !u.contains("example.invalid")));
    assert_eq!(
        log.len(),
        5,
        "discovery, collection listing, item listing, two multiget batches: {log:?}"
    );

    // (2) planning and applying take no transport: run them with the double already dropped from scope of the plan
    let before = log.len();
    drop(log);
    let plan = build_plan(
        std::slice::from_ref(&bundle),
        &mapping(),
        &Snapshot::default(),
        &Options {
            dry_run: false,
            ..Default::default()
        },
    );
    let mut snap = Snapshot::default();
    apply_to_snapshot(&mut snap, &plan.ops);
    assert_eq!(
        server.log.borrow().len(),
        before,
        "planning and applying made no request"
    );
    assert_eq!(plan.report.counts["objects.with_attendees"], N as u64);
    assert_eq!(plan.report.counts["objects.with_organizer"], N as u64);

    // (3) the stored bytes carry every ATTENDEE and ORGANIZER line exactly as the source served them
    let src: std::collections::BTreeMap<String, &str> = invited_events(N)
        .into_iter()
        .map(|(_, raw)| {
            (
                raw.lines()
                    .find(|l| l.starts_with("UID:"))
                    .unwrap()
                    .to_string(),
                Box::leak(raw.into_boxed_str()) as &str,
            )
        })
        .collect();
    let mut stored = 0;
    for op in &plan.ops {
        let Op::PutItem { raw, .. } = op else {
            continue;
        };
        let text = std::str::from_utf8(raw).unwrap();
        let uid = text.lines().find(|l| l.starts_with("UID:")).unwrap();
        assert_eq!(
            text,
            *src.get(uid).unwrap(),
            "an invited event is stored untouched"
        );
        assert!(text.contains("ORGANIZER;CN=Org Anizer:mailto:organizer"));
        assert_eq!(text.matches("ATTENDEE;").count(), 2);
        assert!(!text.contains("METHOD:"));
        stored += 1;
    }
    assert_eq!(stored, N);
}

#[test]
fn an_event_that_is_a_scheduling_message_is_stored_as_plain_data() {
    // a source object that still carries METHOD (a stored invitation): the line goes, the attendees stay
    let mut b = Bundle::new("src-a", SourceKind::Dav, "2026-12-23T00:00:00Z");
    let raw = event("ev-m", "Method", "METHOD:REQUEST\r\n").replace("SUMMARY:Method", "ORGANIZER:mailto:o@example.invalid\r\nATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:a@example.invalid\r\nSUMMARY:Method");
    b.collections.push(SrcCollection {
        key: "/dav/calendars/alice/work/".into(),
        owner: "alice".into(),
        name: "Work".into(),
        book: false,
        components: vec!["VEVENT".into()],
        items: vec![SrcItem {
            id: "m.ics".into(),
            etag: None,
            raw,
        }],
    });
    let p = build_plan(&[b], &mapping(), &Snapshot::default(), &Options::default());
    let Some(Op::PutItem { raw, .. }) = p.ops.iter().find(|o| matches!(o, Op::PutItem { .. }))
    else {
        panic!("no item")
    };
    let t = std::str::from_utf8(raw).unwrap();
    assert!(
        !t.contains("METHOD")
            && t.contains("ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:a@example.invalid")
            && t.contains("ORGANIZER:mailto:o@example.invalid")
    );
}

#[test]
fn no_connector_request_can_be_a_write() {
    // the closed method type is the guarantee; this keeps the list honest if somebody adds a verb
    let all = [Method::Get, Method::Propfind, Method::Report];
    for m in all {
        assert!(["GET", "PROPFIND", "REPORT"].contains(&m.as_str()));
    }
    let src =
        std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/src/transport.rs")).unwrap();
    let enum_body = src
        .split("pub enum Method {")
        .nth(1)
        .unwrap()
        .split('}')
        .next()
        .unwrap();
    let variants: Vec<&str> = enum_body
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with("//"))
        .collect();
    assert_eq!(variants, vec!["Get,", "Propfind,", "Report,"]);
}
