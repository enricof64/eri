// SPDX-License-Identifier: MPL-2.0
//! The calendar migration rules, on INVENTED ICS fixtures (recurrences with `EXDATE` and `RDATE`, all-day events, time zones,
//! attendees that exist in the source and must never be invited): what goes to the live calendar, what goes to the read-only
//! archive, what the report says (counts only), that a second run changes nothing, and that a Google-hosted calendar stays on Google.
//!
//! `now` is 2026-12-23T00:00:00Z, so the window opens at 2026-11-23T00:00:00Z.
mod support;

use eri_pim_import::bundle::{
    Bundle, GoogleMode, SourceKind, SrcCollection, SrcItem, Target, is_google,
};
use eri_pim_import::plan::{Options, Plan, build_plan, verify};
use eri_pim_store::import::{Op, Snapshot};
use support::*;

const NOW: &str = "2026-12-23T00:00:00Z";
const WORK: &str = "/dav/calendars/alice/work/";

fn ics(uid: &str, body: &str) -> String {
    format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//invented//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20261201T000000Z\r\n{body}SUMMARY:Invented {uid}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
}

/// (uid, ics, expected: kept in the live calendar?)
fn fixtures() -> Vec<(&'static str, String, bool)> {
    vec![
        // ── plain and all-day ─────────────────────────────────────────────────────────────────────────────────────────
        (
            "old-single",
            ics(
                "old-single",
                "DTSTART:20261001T100000Z\r\nDTEND:20261001T110000Z\r\n",
            ),
            false,
        ),
        (
            "recent-single",
            ics(
                "recent-single",
                "DTSTART:20261201T100000Z\r\nDTEND:20261201T110000Z\r\n",
            ),
            true,
        ),
        (
            "future-single",
            ics(
                "future-single",
                "DTSTART:20270201T100000Z\r\nDTEND:20270201T110000Z\r\n",
            ),
            true,
        ),
        // an all-day event's DTEND is the day AFTER (exclusive): this one ended at 2026-11-22T00:00Z, before the window
        (
            "allday-old",
            ics("allday-old", "DTSTART;VALUE=DATE:20261121\r\n"),
            false,
        ),
        // 22 Nov is a whole day that ends exactly when the window opens: it is not before it, so it stays
        (
            "allday-edge",
            ics(
                "allday-edge",
                "DTSTART;VALUE=DATE:20261122\r\nDTEND;VALUE=DATE:20261123\r\n",
            ),
            true,
        ),
        (
            "allday-multi-straddle",
            ics(
                "allday-multi-straddle",
                "DTSTART;VALUE=DATE:20261120\r\nDTEND;VALUE=DATE:20261125\r\n",
            ),
            true,
        ),
        // ── time zones ────────────────────────────────────────────────────────────────────────────────────────────────
        // Paris is UTC+1 in November: 22 Nov 23:30-23:50 local = 22:30-22:50Z, before the window
        (
            "tz-paris-old",
            ics(
                "tz-paris-old",
                "DTSTART;TZID=Europe/Paris:20261122T233000\r\nDTEND;TZID=Europe/Paris:20261122T235000\r\n",
            ),
            false,
        ),
        // 23 Nov 00:30-01:30 local = 23:30Z (22nd) - 00:30Z (23rd): it ends after the window opens
        (
            "tz-paris-straddle",
            ics(
                "tz-paris-straddle",
                "DTSTART;TZID=Europe/Paris:20261123T003000\r\nDTEND;TZID=Europe/Paris:20261123T013000\r\n",
            ),
            true,
        ),
        (
            "tz-newyork-old",
            ics(
                "tz-newyork-old",
                "DTSTART;TZID=America/New_York:20261101T090000\r\nDTEND;TZID=America/New_York:20261101T100000\r\n",
            ),
            false,
        ),
        // ── recurrences ───────────────────────────────────────────────────────────────────────────────────────────────
        (
            "weekly-open",
            ics(
                "weekly-open",
                "DTSTART:20250105T100000Z\r\nDTEND:20250105T110000Z\r\nRRULE:FREQ=WEEKLY\r\n",
            ),
            true,
        ),
        (
            "weekly-until-past",
            ics(
                "weekly-until-past",
                "DTSTART:20250105T100000Z\r\nDTEND:20250105T110000Z\r\nRRULE:FREQ=WEEKLY;UNTIL=20250601T000000Z\r\n",
            ),
            false,
        ),
        (
            "weekly-until-future",
            ics(
                "weekly-until-future",
                "DTSTART:20250105T100000Z\r\nDTEND:20250105T110000Z\r\nRRULE:FREQ=WEEKLY;UNTIL=20270601T000000Z\r\n",
            ),
            true,
        ),
        // COUNT ends 4 weeks after 1 Oct: over long ago
        (
            "count-done",
            ics(
                "count-done",
                "DTSTART:20261001T100000Z\r\nDTEND:20261001T110000Z\r\nRRULE:FREQ=WEEKLY;COUNT=4\r\n",
            ),
            false,
        ),
        // ten weekly occurrences from 1 Oct end on 3 Dec: inside the window of "now", so kept
        (
            "count-continues",
            ics(
                "count-continues",
                "DTSTART:20261001T100000Z\r\nDTEND:20261001T110000Z\r\nRRULE:FREQ=WEEKLY;COUNT=10\r\n",
            ),
            true,
        ),
        // EXDATE removes occurrences; the series still runs into the future
        (
            "weekly-exdate",
            ics(
                "weekly-exdate",
                "DTSTART:20261001T100000Z\r\nDTEND:20261001T110000Z\r\nRRULE:FREQ=WEEKLY;UNTIL=20270301T000000Z\r\nEXDATE:20261008T100000Z,20261015T100000Z\r\n",
            ),
            true,
        ),
        // an RDATE in the future keeps an old single event alive (the extra date is a real occurrence)
        (
            "rdate-future",
            ics(
                "rdate-future",
                "DTSTART:20261001T100000Z\r\nDTEND:20261001T110000Z\r\nRDATE:20270110T100000Z\r\n",
            ),
            true,
        ),
        (
            "rdate-past",
            ics(
                "rdate-past",
                "DTSTART:20261001T100000Z\r\nDTEND:20261001T110000Z\r\nRDATE:20261010T100000Z\r\n",
            ),
            false,
        ),
        // a zoned weekly series with a local UNTIL and an EXDATE, ending long ago
        (
            "tz-weekly-done",
            ics(
                "tz-weekly-done",
                "DTSTART;TZID=Europe/Paris:20260105T180000\r\nDTEND;TZID=Europe/Paris:20260105T190000\r\nRRULE:FREQ=WEEKLY;UNTIL=20260301T000000Z\r\nEXDATE;TZID=Europe/Paris:20260112T180000\r\n",
            ),
            false,
        ),
        // ── attendees: they exist in the source, nobody is invited ───────────────────────────────────────────────────
        (
            "invited-new",
            ics(
                "invited-new",
                "DTSTART:20270115T100000Z\r\nDTEND:20270115T110000Z\r\nORGANIZER;CN=Org Anizer:mailto:org@example.invalid\r\nATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:guest-one@example.invalid\r\nATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:guest-two@example.invalid\r\n",
            ),
            true,
        ),
        (
            "invited-old",
            ics(
                "invited-old",
                "DTSTART:20260301T100000Z\r\nDTEND:20260301T110000Z\r\nORGANIZER;CN=Org Anizer:mailto:org@example.invalid\r\nATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:guest-one@example.invalid\r\n",
            ),
            false,
        ),
        (
            "invited-series",
            ics(
                "invited-series",
                "DTSTART:20260105T100000Z\r\nDTEND:20260105T110000Z\r\nRRULE:FREQ=MONTHLY\r\nORGANIZER:mailto:org@example.invalid\r\nATTENDEE;RSVP=TRUE:mailto:guest-three@example.invalid\r\n",
            ),
            true,
        ),
    ]
}

fn bundle(origin: &str, key: &str) -> Bundle {
    let mut b = Bundle::new("src-a", SourceKind::Dav, NOW);
    b.origin = origin.into();
    b.collections.push(SrcCollection {
        key: key.into(),
        owner: "alice".into(),
        name: "Work".into(),
        book: false,
        components: vec!["VEVENT".into()],
        items: fixtures()
            .into_iter()
            .map(|(uid, raw, _)| SrcItem {
                id: format!("{uid}.ics"),
                etag: None,
                raw,
            })
            .collect(),
    });
    b
}

fn opt() -> Options {
    Options {
        window_days: Some(30),
        now: NOW.into(),
        salt: "s".into(),
        ..Default::default()
    }
}

fn count(p: &Plan, k: &str) -> u64 {
    p.report.counts.get(k).copied().unwrap_or(0)
}

fn kept(p: &Plan) -> Vec<String> {
    p.ops
        .iter()
        .filter_map(|o| match o {
            Op::PutItem { uid, .. } => Some(uid.clone()),
            _ => None,
        })
        .collect()
}

#[test]
fn the_window_keeps_what_is_current_or_future_and_archives_the_rest() {
    let p = build_plan(
        &[bundle("http://dav.example.test", WORK)],
        &mapping(),
        &Snapshot::default(),
        &opt(),
    );
    let kept = kept(&p);
    let mut wrong = vec![];
    for (uid, _, want) in fixtures() {
        if kept.iter().any(|k| k == uid) != want {
            wrong.push((uid, want));
        }
    }
    assert!(wrong.is_empty(), "wrong side of the window: {wrong:?}");
    let want_archived = fixtures().iter().filter(|f| !f.2).count() as u64;
    assert_eq!(count(&p, "objects.archived"), want_archived);
    assert_eq!(p.archive.len() as u64, want_archived);
    // the archive holds the source bytes, untouched (a read-only copy, not a re-serialisation)
    for (_, raw) in &p.archive {
        assert!(
            fixtures().iter().any(|f| &f.1 == raw),
            "an archived file is not the source's bytes"
        );
    }
    // every kept event is marked "no scheduling" and not one has been turned into anything but stored bytes
    assert_eq!(count(&p, "objects.no_scheduling"), kept.len() as u64);
}

#[test]
fn attendees_are_stored_as_data_and_nobody_is_invited() {
    let p = build_plan(
        &[bundle("http://dav.example.test", WORK)],
        &mapping(),
        &Snapshot::default(),
        &opt(),
    );
    // the plan is writes into the store and a report: it has no verb that could send (the crate has no transport at all
    // when planning), and the invited events are stored byte for byte
    let stored: Vec<String> = p
        .ops
        .iter()
        .filter_map(|o| match o {
            Op::PutItem { raw, .. } => Some(String::from_utf8_lossy(raw).into_owned()),
            _ => None,
        })
        .collect();
    for uid in ["invited-new", "invited-series"] {
        let src = &fixtures().into_iter().find(|f| f.0 == uid).unwrap().1;
        assert!(
            stored.iter().any(|r| r == src),
            "{uid} was not stored as it was"
        );
    }
    assert_eq!(
        count(&p, "objects.with_attendees"),
        2,
        "the old invited event is archived, not counted as live"
    );
    assert_eq!(count(&p, "objects.with_organizer"), 2);
    // an old invited event never reaches the live calendar, so nothing about it can ever be sent
    assert!(!kept(&p).iter().any(|k| k == "invited-old"));
    assert!(
        p.archive
            .iter()
            .any(|(_, r)| r.contains("guest-one@example.invalid"))
    );
}

#[test]
fn a_second_run_changes_nothing_and_the_archive_is_the_same() {
    let b = bundle("http://dav.example.test", WORK);
    let mut snap = Snapshot::default();
    let first = build_plan(std::slice::from_ref(&b), &mapping(), &snap, &opt());
    apply_to_snapshot(&mut snap, &first.ops);
    let second = build_plan(std::slice::from_ref(&b), &mapping(), &snap, &opt());
    assert!(
        second.ops.is_empty(),
        "second run planned {} writes",
        second.ops.len()
    );
    assert_eq!(count(&second, "objects.created"), 0);
    assert!(verify(&second, &snap).ok);
    // the archive is a pure function of the source: file names and bytes are the same, so a re-run writes nothing new
    let mut a = first.archive.clone();
    let mut c = second.archive.clone();
    a.sort();
    c.sort();
    assert_eq!(a, c);
    assert_eq!(
        first.plan_hash,
        build_plan(&[b], &mapping(), &Snapshot::default(), &opt()).plan_hash
    );
}

#[test]
fn the_report_is_counts_only() {
    let p = build_plan(
        &[bundle("http://dav.example.test", WORK)],
        &mapping(),
        &Snapshot::default(),
        &opt(),
    );
    let json = p.report.to_json();
    for (uid, raw, _) in fixtures() {
        assert!(!json.contains(uid), "the report names {uid}");
        assert!(!json.contains(&format!("Invented {uid}")));
        let _ = raw;
    }
    for bad in [
        "example",
        "mailto",
        "guest",
        "Org Anizer",
        "Paris",
        WORK,
        "Work",
    ] {
        assert!(!json.contains(bad), "the report holds `{bad}`");
    }
}

#[test]
fn without_a_window_everything_is_imported() {
    let o = Options {
        window_days: None,
        ..opt()
    };
    let p = build_plan(
        &[bundle("http://dav.example.test", WORK)],
        &mapping(),
        &Snapshot::default(),
        &o,
    );
    assert_eq!(kept(&p).len(), fixtures().len());
    assert!(p.archive.is_empty());
}

#[test]
fn each_calendar_goes_where_the_mapping_says_and_an_unmapped_one_waits_for_review() {
    let mut b = bundle("http://dav.example.test", WORK);
    let mut second = b.collections[0].clone();
    second.key = "/dav/calendars/alice/family/".into();
    second.name = "Family".into();
    second.items.truncate(2);
    let mut third = second.clone();
    third.key = "/dav/calendars/bob/other/".into();
    third.owner = "bob".into();
    third.name = "Other".into();
    b.collections.push(second);
    b.collections.push(third);
    let mut m = mapping();
    m.calendars.insert(
        WORK.into(),
        Target {
            slug: "job".into(),
            ..Default::default()
        },
    );
    let p = build_plan(&[b], &m, &Snapshot::default(), &opt());
    let slugs: std::collections::BTreeSet<String> = p
        .ops
        .iter()
        .filter_map(|o| match o {
            Op::PutItem { c, .. } => Some(c.slug.clone()),
            _ => None,
        })
        .collect();
    assert!(
        slugs.contains("job") && slugs.contains("family"),
        "{slugs:?}"
    );
    assert_eq!(
        count(&p, "collections.unmapped"),
        1,
        "bob's calendar has no owner mapping"
    );
    assert!(p.reviews.iter().any(|r| r.code == "unmapped_collection"));
}

#[test]
fn a_google_calendar_stays_on_google_unless_a_read_only_copy_is_asked_for() {
    let g = bundle(
        "http://apidata.googleusercontent.com",
        "/caldav/v2/alice-cal/events/",
    );
    let p = build_plan(
        std::slice::from_ref(&g),
        &mapping(),
        &Snapshot::default(),
        &opt(),
    );
    assert!(
        p.ops.is_empty(),
        "a Google calendar was imported by default"
    );
    assert!(p.archive.is_empty(), "nothing of it is exported either");
    assert_eq!(count(&p, "google.skipped"), 1);
    assert!(p.reviews.iter().any(|r| r.code == "google_stays_on_google"));

    let mut m = mapping();
    m.google = GoogleMode::Mirror;
    m.calendars.insert(
        "/caldav/v2/alice-cal/events/".into(),
        Target {
            slug: "google-mirror".into(),
            ..Default::default()
        },
    );
    let p = build_plan(&[g], &m, &Snapshot::default(), &opt());
    assert_eq!(count(&p, "google.mirrored"), 1);
    assert!(!kept(&p).is_empty());
    // a mirror is still no-scheduling, and the same window applies
    assert_eq!(count(&p, "objects.no_scheduling"), kept(&p).len() as u64);
    assert!(count(&p, "objects.archived") > 0);

    // another origin is untouched by the rule
    let p = build_plan(
        &[bundle("http://dav.example.test", WORK)],
        &mapping(),
        &Snapshot::default(),
        &opt(),
    );
    assert_eq!(count(&p, "google.skipped"), 0);
}

#[test]
fn google_is_recognised_by_its_origin() {
    for yes in [
        "https://apidata.googleusercontent.com",
        "http://www.google.com",
        "http://calendar.google.com:443",
        "http://x.googleapis.com/",
    ] {
        assert!(is_google(yes, "/x/"), "{yes}");
    }
    for no in [
        "http://dav.example.test",
        "http://notgoogle.com",
        "http://google.com.example.test",
        "http://192.168.1.5:8080",
    ] {
        assert!(!is_google(no, "/x/"), "{no}");
    }
    // an old bundle without an origin: Google's path shapes
    assert!(is_google("", "/caldav/v2/someone/events/"));
    assert!(!is_google("", "/dav/calendars/alice/work/"));
}
