// SPDX-License-Identifier: MPL-2.0
//! Tasks: the RFC 4791 9.9 table, the sub-task tree, completing a task or one occurrence. Invented data.

use chrono::{DateTime, TimeZone, Utc};
use chrono_tz::Europe::Rome;
use eri_pim_core::ical;
use eri_pim_core::tasks::{self, Node};

fn todo(lines: &[&str]) -> ical::Calendar {
    let mut s = String::from(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nBEGIN:VTODO\r\nUID:t1@example.test\r\nDTSTAMP:20261201T000000Z\r\n",
    );
    for l in lines {
        s.push_str(l);
        s.push_str("\r\n");
    }
    s.push_str("END:VTODO\r\nEND:VCALENDAR\r\n");
    ical::parse(s.as_bytes()).unwrap()
}

fn t(y: i32, m: u32, d: u32, h: u32) -> DateTime<Utc> {
    Utc.with_ymd_and_hms(y, m, d, h, 0, 0).unwrap()
}

/// the window is 2027-01-10 00:00 .. 2027-01-11 00:00 UTC
fn win(cal: &ical::Calendar) -> bool {
    tasks::in_range(cal, t(2027, 1, 10, 0), t(2027, 1, 11, 0), Rome)
}

#[test]
fn the_time_range_table_of_rfc_4791_9_9() {
    // DUE only: from < DUE <= to
    assert!(win(&todo(&["DUE:20270110T120000Z"])));
    assert!(!win(&todo(&["DUE:20270109T120000Z"])));
    assert!(win(&todo(&["DUE:20270111T000000Z"])), "DUE == end counts");
    assert!(
        !win(&todo(&["DUE:20270110T000000Z"])),
        "DUE == start does not"
    );
    // DTSTART only: from <= DTSTART < to
    assert!(win(&todo(&["DTSTART:20270110T000000Z"])));
    assert!(!win(&todo(&["DTSTART:20270111T000000Z"])));
    // DTSTART and DUE: the task spans the window
    assert!(win(&todo(&[
        "DTSTART:20270105T000000Z",
        "DUE:20270120T000000Z"
    ])));
    assert!(!win(&todo(&[
        "DTSTART:20270101T000000Z",
        "DUE:20270105T000000Z"
    ])));
    // DTSTART and DURATION
    assert!(win(&todo(&["DTSTART:20270109T200000Z", "DURATION:PT10H"])));
    assert!(!win(&todo(&["DTSTART:20270108T200000Z", "DURATION:PT10H"])));
    // COMPLETED only, CREATED only, both
    assert!(win(&todo(&["COMPLETED:20270110T100000Z"])));
    assert!(
        !win(&todo(&["COMPLETED:20261201T100000Z"])),
        "a task done last month is not in today"
    );
    assert!(
        win(&todo(&["CREATED:20261201T000000Z"])),
        "created before the end: still there"
    );
    assert!(!win(&todo(&["CREATED:20270201T000000Z"])));
    assert!(
        !win(&todo(&[
            "CREATED:20261201T000000Z",
            "COMPLETED:20261202T000000Z"
        ])),
        "made and done in December"
    );
    assert!(win(&todo(&[
        "CREATED:20261201T000000Z",
        "COMPLETED:20270110T050000Z"
    ])));
    // nothing: always
    assert!(win(&todo(&[])));
    // an all-day due date: the day it names, in the viewer's day
    assert!(win(&todo(&["DUE;VALUE=DATE:20270110"])) || win(&todo(&["DUE;VALUE=DATE:20270111"])));
}

#[test]
fn a_recurring_task_is_inside_when_an_occurrence_is() {
    let weekly = todo(&[
        "DTSTART:20261201T090000Z",
        "DUE:20261201T100000Z",
        "RRULE:FREQ=WEEKLY;BYDAY=TU",
    ]);
    // 2027-01-12 is a Tuesday: the window of the 12th has one, the 10th does not
    assert!(tasks::in_range(
        &weekly,
        t(2027, 1, 12, 0),
        t(2027, 1, 13, 0),
        Rome
    ));
    assert!(!tasks::in_range(
        &weekly,
        t(2027, 1, 10, 0),
        t(2027, 1, 11, 0),
        Rome
    ));
}

#[test]
fn what_the_lists_show() {
    let c = todo(&[
        "SUMMARY:Renew\\, then file",
        "STATUS:IN-PROCESS",
        "PERCENT-COMPLETE:40",
        "PRIORITY:1",
        "DUE:20270110T120000Z",
        "RELATED-TO:parent-1@example.test",
        "RELATED-TO;RELTYPE=CHILD:kid-1@example.test",
        "RELATED-TO;RELTYPE=SIBLING:sib@example.test",
    ]);
    let i = tasks::info(&c, Rome).unwrap();
    assert_eq!(i.summary, "Renew, then file");
    assert_eq!(
        (i.status.as_str(), i.percent, i.priority),
        ("IN-PROCESS", Some(40), 1)
    );
    assert_eq!(i.parents, vec!["parent-1@example.test"]);
    assert_eq!(i.children, vec!["kid-1@example.test"]);
    assert!(!i.is_closed() && !i.recurring);
    // no status says needs-action; out-of-range numbers are not believed
    let j = tasks::info(&todo(&["PRIORITY:12", "PERCENT-COMPLETE:250"]), Rome).unwrap();
    assert_eq!(
        (j.status.as_str(), j.priority, j.percent),
        ("NEEDS-ACTION", 0, None)
    );
    // an event is not a task
    let ev = ical::parse(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:e\r\nDTSTART:20270101T000000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").unwrap();
    assert!(tasks::info(&ev, Rome).is_none());
}

fn task(uid: &str, parents: &[&str], children: &[&str]) -> tasks::Task {
    tasks::Task {
        uid: uid.into(),
        summary: String::new(),
        status: "NEEDS-ACTION".into(),
        percent: None,
        priority: 0,
        start: None,
        due: None,
        completed: None,
        created: None,
        parents: parents.iter().map(|s| s.to_string()).collect(),
        children: children.iter().map(|s| s.to_string()).collect(),
        recurring: false,
    }
}

fn shape(n: &Node) -> String {
    if n.children.is_empty() {
        n.uid.clone()
    } else {
        format!(
            "{}({})",
            n.uid,
            n.children.iter().map(shape).collect::<Vec<_>>().join(",")
        )
    }
}

#[test]
fn the_sub_task_tree_survives_dangling_links_and_cycles() {
    let list = vec![
        task("a", &[], &[]),
        task("b", &["a"], &[]),
        task("c", &["a"], &[]),
        task("d", &["b"], &[]),
        task("e", &["gone"], &[]), // its parent is not in this list: a root, never hidden
        task("f", &[], &["g"]),    // the parent names the child
        task("g", &[], &[]),
        task("h", &["i"], &[]), // two tasks naming each other
        task("i", &["h"], &[]),
        task("j", &["j"], &[]), // itself
    ];
    let roots: Vec<String> = tasks::tree(&list).iter().map(shape).collect();
    assert_eq!(roots, vec!["a(b(d),c)", "e", "f(g)", "h(i)", "j"]);
}

#[test]
fn a_task_cannot_be_its_own_parent_or_have_due_and_duration() {
    assert!(tasks::check(&todo(&["DUE:20270110T120000Z"])).is_ok());
    assert!(tasks::check(&todo(&["DUE:20270110T120000Z", "DURATION:PT1H"])).is_err());
    assert!(tasks::check(&todo(&["RELATED-TO:t1@example.test"])).is_err());
    assert!(tasks::check(&todo(&["RELATED-TO;RELTYPE=CHILD:t1@example.test"])).is_err());
    assert!(tasks::check(&todo(&["RELATED-TO:other@example.test"])).is_ok());
}

#[test]
fn completing_a_plain_task() {
    let now = t(2027, 1, 10, 9);
    let done = tasks::complete(
        &todo(&["SUMMARY:x", "STATUS:NEEDS-ACTION", "SEQUENCE:2"]),
        None,
        now,
        Rome,
    )
    .unwrap();
    let s = done.to_string_canonical();
    assert!(
        s.contains("STATUS:COMPLETED")
            && s.contains("PERCENT-COMPLETE:100")
            && s.contains("COMPLETED:20270110T090000Z")
    );
    assert!(s.contains("SEQUENCE:3"));
    assert_eq!(
        s.matches("STATUS:").count(),
        1,
        "the old status is replaced, not repeated"
    );
    let i = tasks::info(&done, Rome).unwrap();
    assert!(i.is_closed());
}

#[test]
fn completing_one_occurrence_of_a_series_leaves_the_series() {
    let weekly = todo(&[
        "SUMMARY:Water the plants",
        "DTSTART;TZID=Europe/Rome:20261201T090000",
        "DUE;TZID=Europe/Rome:20261201T100000",
        "RRULE:FREQ=WEEKLY;BYDAY=TU",
    ]);
    let now = t(2027, 1, 12, 8);
    // a series is not done as a whole
    assert!(tasks::complete(&weekly, None, now, Rome).is_err());
    // 2027-01-12 09:00 Rome = 08:00 UTC
    let done = tasks::complete(&weekly, Some(t(2027, 1, 12, 8)), now, Rome).unwrap();
    let s = done.to_string_canonical();
    assert!(
        s.contains("RECURRENCE-ID;TZID=Europe/Rome:20270112T090000"),
        "{s}"
    );
    assert_eq!(s.matches("BEGIN:VTODO").count(), 2);
    assert_eq!(s.matches("RRULE:").count(), 1, "only the master repeats");
    // the occurrence is done, the next Tuesday is not
    let expand = |from: DateTime<Utc>, to: DateTime<Utc>| {
        eri_pim_core::recur::instances(&done, from, to, Rome, 10)
            .unwrap()
            .len()
    };
    assert_eq!(
        expand(t(2027, 1, 12, 0), t(2027, 1, 13, 0)),
        1,
        "the override replaces it, once"
    );
    assert_eq!(expand(t(2027, 1, 19, 0), t(2027, 1, 20, 0)), 1);
    // an instant that is not an occurrence is refused
    assert!(tasks::complete(&weekly, Some(t(2027, 1, 13, 8)), now, Rome).is_err());
    // doing it again completes the same override instead of adding a third component
    let again = tasks::complete(&done, Some(t(2027, 1, 12, 8)), t(2027, 1, 12, 9), Rome).unwrap();
    assert_eq!(
        again.to_string_canonical().matches("BEGIN:VTODO").count(),
        2
    );
    // and it survives the codec: what we write, we read back
    assert!(ical::parse(done.to_string_canonical().as_bytes()).is_ok());
}
