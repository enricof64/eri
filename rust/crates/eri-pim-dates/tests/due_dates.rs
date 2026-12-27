// SPDX-License-Identifier: MPL-2.0
//! The task-deadlines derivation (docs/dev/eri-pim-due-calendar.md): pure, invented data, no database.

use eri_pim_dates::{DUE_SLUG, DueTask, derive_due};

/// A task object from the lines between the UID and `END:VTODO`.
fn task(uid: &str, lines: &[&str]) -> Vec<u8> {
    let mut s = format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nBEGIN:VTODO\r\nUID:{uid}\r\nDTSTAMP:20261201T000000Z\r\n"
    );
    for l in lines {
        s.push_str(l);
        s.push_str("\r\n");
    }
    s.push_str("END:VTODO\r\nEND:VCALENDAR\r\n");
    s.into_bytes()
}

fn t(list: &str, raw: Vec<u8>) -> DueTask {
    DueTask {
        list: list.into(),
        raw,
    }
}

fn paris() -> chrono_tz::Tz {
    "Europe/Paris".parse().unwrap()
}

fn text(e: &eri_pim_dates::Derived) -> String {
    String::from_utf8(e.raw.clone()).unwrap()
}

#[test]
fn slug_is_the_reserved_one() {
    assert_eq!(DUE_SLUG, eri_pim_core::mirror::DUE_CALENDAR_SLUG);
    assert!(eri_pim_core::mirror::is_derived_slug(DUE_SLUG));
    assert!(eri_pim_core::mirror::is_derived_slug("special-dates"));
    assert!(!eri_pim_core::mirror::is_derived_slug("tasks"));
}

#[test]
fn an_open_dated_task_is_one_all_day_transparent_event_without_people_or_alarms() {
    let raw = task(
        "a1@example.test",
        &[
            "SUMMARY:Pay the water bill",
            "DUE;VALUE=DATE:20270105",
            "DESCRIPTION:account 4417, call back Nova",
            "LOCATION:Desk",
            "ATTENDEE:mailto:nova@example.org",
            "ORGANIZER:mailto:luna@example.org",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "TRIGGER:-PT15M",
            "END:VALARM",
        ],
    );
    let out = derive_due(&[t("7", raw)], paris());
    assert_eq!(out.events.len(), 1);
    let e = &out.events[0];
    let s = text(e);
    assert!(e.uid.starts_with("due-") && e.href == format!("{}.ics", e.uid));
    assert!(s.contains("SUMMARY:Pay the water bill"));
    assert!(s.contains("DTSTART;VALUE=DATE:20270105") && s.contains("DTEND;VALUE=DATE:20270106"));
    assert!(
        s.contains("TRANSP:TRANSPARENT")
            && s.contains("X-ERI-NO-SCHEDULING:TRUE")
            && s.contains("X-ERI-DERIVED:due-dates")
    );
    for banned in [
        "ATTENDEE",
        "ORGANIZER",
        "VALARM",
        "DESCRIPTION",
        "LOCATION",
        "METHOD",
        "4417",
        "nova@",
        "luna@",
    ] {
        assert!(!s.contains(banned), "{banned} must not be copied");
    }
    // the bytes are a function of the data
    assert_eq!(
        derive_due(
            &[t(
                "7",
                task(
                    "a1@example.test",
                    &["SUMMARY:Pay the water bill", "DUE;VALUE=DATE:20270105"]
                )
            )],
            paris()
        )
        .events[0]
            .uid,
        e.uid
    );
    // and the object is a valid calendar object of the service
    let cal = eri_pim_core::ical::parse(&e.raw).unwrap();
    assert!(cal.index().is_ok());
}

#[test]
fn only_open_tasks_with_a_due_date_are_listed() {
    let tasks = [
        t(
            "1",
            task(
                "done@example.test",
                &["SUMMARY:x", "DUE;VALUE=DATE:20270105", "STATUS:COMPLETED"],
            ),
        ),
        t(
            "1",
            task(
                "done2@example.test",
                &[
                    "SUMMARY:x",
                    "DUE;VALUE=DATE:20270105",
                    "COMPLETED:20261220T100000Z",
                ],
            ),
        ),
        t(
            "1",
            task(
                "full@example.test",
                &[
                    "SUMMARY:x",
                    "DUE;VALUE=DATE:20270105",
                    "PERCENT-COMPLETE:100",
                ],
            ),
        ),
        t(
            "1",
            task(
                "cancelled@example.test",
                &["SUMMARY:x", "DUE;VALUE=DATE:20270105", "STATUS:CANCELLED"],
            ),
        ),
        t(
            "1",
            task(
                "nodue@example.test",
                &["SUMMARY:x", "DTSTART;VALUE=DATE:20270105"],
            ),
        ),
        t(
            "1",
            task(
                "open@example.test",
                &[
                    "SUMMARY:Open one",
                    "DUE;VALUE=DATE:20270105",
                    "STATUS:NEEDS-ACTION",
                ],
            ),
        ),
        t(
            "1",
            task(
                "started@example.test",
                &[
                    "SUMMARY:Started",
                    "DUE;VALUE=DATE:20270106",
                    "STATUS:IN-PROCESS",
                    "PERCENT-COMPLETE:40",
                ],
            ),
        ),
    ];
    let out = derive_due(&tasks, paris());
    let titles: Vec<String> = out
        .events
        .iter()
        .map(text)
        .map(|s| {
            s.lines()
                .find(|l| l.starts_with("SUMMARY"))
                .unwrap()
                .to_string()
        })
        .collect();
    assert_eq!(out.events.len(), 2, "{titles:?}");
    assert!(
        titles.contains(&"SUMMARY:Open one".to_string())
            && titles.contains(&"SUMMARY:Started".to_string())
    );
}

#[test]
fn a_repeating_task_is_counted_and_not_listed() {
    let tasks = [
        t(
            "1",
            task(
                "w@example.test",
                &[
                    "SUMMARY:Weekly",
                    "DTSTART;VALUE=DATE:20270105",
                    "DUE;VALUE=DATE:20270105",
                    "RRULE:FREQ=WEEKLY",
                ],
            ),
        ),
        t(
            "1",
            task(
                "one@example.test",
                &["SUMMARY:Once", "DUE;VALUE=DATE:20270105"],
            ),
        ),
    ];
    let out = derive_due(&tasks, paris());
    assert_eq!((out.events.len(), out.skipped_recurring), (1, 1));
}

#[test]
fn the_due_day_follows_the_person_for_utc_and_the_text_for_the_rest() {
    let tasks = [
        // 23:30 UTC on 5 January is already 6 January in Paris
        t(
            "1",
            task("utc@example.test", &["SUMMARY:u", "DUE:20270105T233000Z"]),
        ),
        // a zoned or floating time keeps the day it was written
        t(
            "1",
            task(
                "zone@example.test",
                &["SUMMARY:z", "DUE;TZID=America/New_York:20270105T233000"],
            ),
        ),
        t(
            "1",
            task("float@example.test", &["SUMMARY:f", "DUE:20270105T233000"]),
        ),
    ];
    let out = derive_due(&tasks, paris());
    let day = |name: &str| -> String {
        let e = out
            .events
            .iter()
            .find(|e| text(e).contains(&format!("SUMMARY:{name}")))
            .unwrap();
        text(e)
            .lines()
            .find(|l| l.starts_with("DTSTART"))
            .unwrap()
            .to_string()
    };
    assert_eq!(day("u"), "DTSTART;VALUE=DATE:20270106");
    assert_eq!(day("z"), "DTSTART;VALUE=DATE:20270105");
    assert_eq!(day("f"), "DTSTART;VALUE=DATE:20270105");
}

#[test]
fn identity_is_the_list_and_the_task_not_the_title() {
    let a = derive_due(
        &[t(
            "1",
            task(
                "same@example.test",
                &["SUMMARY:Old name", "DUE;VALUE=DATE:20270105"],
            ),
        )],
        paris(),
    );
    let b = derive_due(
        &[t(
            "1",
            task(
                "same@example.test",
                &["SUMMARY:New name", "DUE;VALUE=DATE:20270105"],
            ),
        )],
        paris(),
    );
    let c = derive_due(
        &[t(
            "2",
            task(
                "same@example.test",
                &["SUMMARY:Old name", "DUE;VALUE=DATE:20270105"],
            ),
        )],
        paris(),
    );
    assert_eq!(
        a.events[0].uid, b.events[0].uid,
        "a rename keeps the identity"
    );
    assert_ne!(
        a.events[0].uid, c.events[0].uid,
        "the same task id in another list is another event"
    );
    assert_ne!(a.events[0].raw, b.events[0].raw);
}

#[test]
fn a_private_task_stays_private_and_text_is_cleaned() {
    let long = "x".repeat(500);
    let tasks = [
        t(
            "1",
            task(
                "p@example.test",
                &[
                    "SUMMARY:Secret thing",
                    "DUE;VALUE=DATE:20270105",
                    "CLASS:PRIVATE",
                ],
            ),
        ),
        t(
            "1",
            task(
                "pub@example.test",
                &[
                    "SUMMARY:Public thing",
                    "DUE;VALUE=DATE:20270105",
                    "CLASS:PUBLIC",
                ],
            ),
        ),
        t(
            "1",
            task(
                "long@example.test",
                &[&format!("SUMMARY:{long}"), "DUE;VALUE=DATE:20270105"],
            ),
        ),
        t(
            "1",
            task(
                "blank@example.test",
                &["SUMMARY:", "DUE;VALUE=DATE:20270105"],
            ),
        ),
    ];
    let out = derive_due(&tasks, paris());
    let by = |needle: &str| {
        text(
            out.events
                .iter()
                .find(|e| text(e).contains(needle))
                .unwrap(),
        )
    };
    assert!(by("Secret thing").contains("CLASS:PRIVATE"));
    assert!(!by("Public thing").contains("CLASS:"));
    assert!(by("(untitled task)").contains("TRANSP:TRANSPARENT"));
    let l = by("xxxx");
    let s = l.lines().find(|l| l.starts_with("SUMMARY")).unwrap();
    assert!(s.len() <= "SUMMARY:".len() + 200);
}

#[test]
fn garbage_is_skipped_and_order_is_stable() {
    let tasks = [
        t("1", b"not a calendar".to_vec()),
        t(
            "1",
            task("b@example.test", &["SUMMARY:B", "DUE;VALUE=DATE:20270105"]),
        ),
        t(
            "1",
            task("a@example.test", &["SUMMARY:A", "DUE;VALUE=DATE:20270105"]),
        ),
        t(
            "1",
            task("bad@example.test", &["SUMMARY:Bad", "DUE;VALUE=DATE:2027"]),
        ),
    ];
    let out = derive_due(&tasks, paris());
    assert_eq!(out.events.len(), 2);
    assert!(out.events[0].uid < out.events[1].uid);
    let rev: Vec<_> = tasks.iter().rev().cloned().collect();
    assert_eq!(
        derive_due(&rev, paris()),
        out,
        "input order does not change the result"
    );
}
