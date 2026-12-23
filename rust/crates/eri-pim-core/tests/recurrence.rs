// SPDX-License-Identifier: MPL-2.0
//! The recurrence spike, kept as a test: the `rrule` crate behind `eri_pim_core::recur`, held to hand-computed answers on the
//! invented corpus and on the cases that go wrong in real calendars (DST, leap days, exceptions, floating time, all-day).
mod common;
use chrono::{DateTime, TimeZone, Utc};
use chrono_tz::Tz;
use common::get;
use eri_pim_core::ical;
use eri_pim_core::recur::{busy, instances};

const ROME: Tz = chrono_tz::Europe::Rome;

fn utc(y: i32, m: u32, d: u32, h: u32, mi: u32) -> DateTime<Utc> {
    Utc.with_ymd_and_hms(y, m, d, h, mi, 0).unwrap()
}

fn cal(body: &str) -> ical::Calendar {
    ical::parse(format!("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{body}END:VCALENDAR\r\n").as_bytes())
        .unwrap()
}

fn starts(
    c: &ical::Calendar,
    from: DateTime<Utc>,
    to: DateTime<Utc>,
    local: Tz,
) -> Vec<DateTime<Utc>> {
    instances(c, from, to, local, 5000)
        .unwrap()
        .into_iter()
        .map(|i| i.start_utc)
        .collect()
}

#[test]
fn a_weekly_series_with_exdates_and_two_overrides_across_the_end_of_summer_time() {
    let c = ical::parse(&get("ev_weekly_exceptions.ics")).unwrap();
    let got = instances(
        &c,
        utc(2026, 10, 1, 0, 0),
        utc(2027, 1, 1, 0, 0),
        ROME,
        5000,
    )
    .unwrap();
    let want = [
        utc(2026, 10, 5, 16, 0), // Monday 18:00 Rome, summer time (+02:00)
        utc(2026, 10, 12, 16, 0),
        // 19 and 26 October are EXDATEs; summer time ends on the 25th
        utc(2026, 11, 3, 17, 0), // the 2 November occurrence moved to the 3rd (override)
        utc(2026, 11, 9, 17, 0), // the same wall time, one hour later in UTC
        utc(2026, 11, 16, 17, 0),
        utc(2026, 11, 23, 17, 0),
        utc(2026, 11, 30, 17, 0),
        utc(2026, 12, 7, 17, 0),
        utc(2026, 12, 14, 17, 0),
        utc(2026, 12, 21, 17, 0),
        utc(2026, 12, 30, 17, 0), // the 28 December occurrence (the last the rule allows) moved past the rule's end
    ];
    assert_eq!(got.iter().map(|i| i.start_utc).collect::<Vec<_>>(), want);
    assert!(got[2].overridden_from.is_some() && got[0].overridden_from.is_none());
    assert_eq!(got[2].summary, "Weekly yoga (moved)");
    assert!(
        got.iter()
            .all(|i| i.end_utc - i.start_utc == chrono::Duration::hours(1))
    );
    // a narrow window only asks for what overlaps it
    assert_eq!(
        starts(&c, utc(2026, 11, 9, 0, 0), utc(2026, 11, 10, 0, 0), ROME),
        vec![utc(2026, 11, 9, 17, 0)]
    );
    // an event that began before the window and is still running at its start counts
    assert_eq!(
        starts(&c, utc(2026, 11, 9, 17, 30), utc(2026, 11, 9, 20, 0), ROME),
        vec![utc(2026, 11, 9, 17, 0)]
    );
    assert!(starts(&c, utc(2026, 11, 9, 18, 0), utc(2026, 11, 9, 20, 0), ROME).is_empty());
}

#[test]
fn count_rules_and_the_last_occurrence() {
    let c = ical::parse(&get("ev_count_rule.ics")).unwrap();
    let all = starts(&c, utc(2026, 11, 1, 0, 0), utc(2027, 2, 1, 0, 0), ROME);
    assert_eq!(all.len(), 10);
    assert_eq!(
        (all[0], all[9]),
        (utc(2026, 12, 1, 7, 0), utc(2026, 12, 10, 7, 0))
    );
    // an unbounded rule is cut by the window, not by a count
    let b = ical::parse(&get("ev_unbounded_birthday.ics")).unwrap();
    let years = instances(&b, utc(2026, 1, 1, 0, 0), utc(2029, 1, 1, 0, 0), ROME, 100).unwrap();
    assert_eq!(years.len(), 3);
    assert!(
        years
            .iter()
            .all(|i| i.all_day && i.start.naive.format("%m-%d").to_string() == "03-14")
    );
}

#[test]
fn last_friday_of_the_month() {
    let c = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART;TZID=Europe/Rome:20260130T100000\r\nDTEND;TZID=Europe/Rome:20260130T110000\r\nRRULE:FREQ=MONTHLY;BYDAY=-1FR;COUNT=12\r\nEND:VEVENT\r\n",
    );
    let got = starts(&c, utc(2026, 1, 1, 0, 0), utc(2027, 1, 1, 0, 0), ROME);
    assert_eq!(got.len(), 12);
    // 30 Jan, 27 Feb, 27 Mar (summer time starts on the 29th), 24 Apr ... 25 Dec
    assert_eq!(got[0], utc(2026, 1, 30, 9, 0));
    assert_eq!(got[2], utc(2026, 3, 27, 9, 0));
    assert_eq!(got[3], utc(2026, 4, 24, 8, 0));
    assert_eq!(got[11], utc(2026, 12, 25, 9, 0));
}

#[test]
fn a_leap_day_only_comes_back_on_leap_years() {
    let c = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART;VALUE=DATE:20240229\r\nRRULE:FREQ=YEARLY\r\nEND:VEVENT\r\n",
    );
    let got = instances(
        &c,
        utc(2024, 1, 1, 0, 0),
        utc(2033, 1, 1, 0, 0),
        chrono_tz::UTC,
        100,
    )
    .unwrap();
    let days: Vec<String> = got.iter().map(|i| i.start.iso(chrono_tz::UTC)).collect();
    assert_eq!(days, ["2024-02-29", "2028-02-29", "2032-02-29"]);
}

#[test]
fn wall_time_holds_across_a_dst_change_and_the_gap_is_read_before_the_gap() {
    // a weekly 09:30 Rome series over the March change (28 March 2027)
    let c = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART;TZID=Europe/Rome:20270321T093000\r\nDTEND;TZID=Europe/Rome:20270321T100000\r\nRRULE:FREQ=WEEKLY;COUNT=3\r\nEND:VEVENT\r\n",
    );
    assert_eq!(
        starts(&c, utc(2027, 3, 1, 0, 0), utc(2027, 5, 1, 0, 0), ROME),
        vec![
            utc(2027, 3, 21, 8, 30),
            utc(2027, 3, 28, 7, 30),
            utc(2027, 4, 4, 7, 30)
        ]
    );
    // a 02:30 series: on the 28th that wall time does not exist
    let g = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART;TZID=Europe/Rome:20270321T023000\r\nDTEND;TZID=Europe/Rome:20270321T033000\r\nRRULE:FREQ=WEEKLY;COUNT=3\r\nEND:VEVENT\r\n",
    );
    let got = starts(&g, utc(2027, 3, 1, 0, 0), utc(2027, 5, 1, 0, 0), ROME);
    assert_eq!(
        got.len(),
        3,
        "the occurrence in the gap is not lost: {got:?}"
    );
    assert_eq!(got[0], utc(2027, 3, 21, 1, 30));
    assert_eq!(
        got[1],
        utc(2027, 3, 28, 1, 30),
        "read with the offset before the gap"
    );
    assert_eq!(got[2], utc(2027, 4, 4, 0, 30));
}

#[test]
fn utc_floating_and_all_day_times() {
    let utc_ev = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART:20261224T090000Z\r\nDTEND:20261224T100000Z\r\nEND:VEVENT\r\n",
    );
    assert_eq!(
        starts(
            &utc_ev,
            utc(2026, 12, 24, 0, 0),
            utc(2026, 12, 25, 0, 0),
            ROME
        ),
        vec![utc(2026, 12, 24, 9, 0)]
    );
    let i = &instances(
        &utc_ev,
        utc(2026, 12, 24, 0, 0),
        utc(2026, 12, 25, 0, 0),
        ROME,
        10,
    )
    .unwrap()[0];
    assert_eq!(
        i.start.iso(ROME),
        "2026-12-24T10:00:00+01:00",
        "a UTC event is shown in the viewer's zone"
    );
    // floating: the viewer's wall clock
    let fl = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART:20261224T090000\r\nDTEND:20261224T100000\r\nEND:VEVENT\r\n",
    );
    assert_eq!(
        starts(&fl, utc(2026, 12, 24, 0, 0), utc(2026, 12, 25, 0, 0), ROME),
        vec![utc(2026, 12, 24, 8, 0)]
    );
    assert_eq!(
        starts(
            &fl,
            utc(2026, 12, 24, 0, 0),
            utc(2026, 12, 25, 0, 0),
            chrono_tz::UTC
        ),
        vec![utc(2026, 12, 24, 9, 0)]
    );
    assert_eq!(
        instances(
            &fl,
            utc(2026, 12, 24, 0, 0),
            utc(2026, 12, 25, 0, 0),
            ROME,
            10
        )
        .unwrap()[0]
            .start
            .iso(ROME),
        "2026-12-24T09:00:00"
    );
    // a multi-day all-day series: each occurrence keeps its length and never drifts with DST
    let ad = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART;VALUE=DATE:20261025\r\nDTEND;VALUE=DATE:20261027\r\nRRULE:FREQ=WEEKLY;COUNT=3;UNTIL=20261231\r\nEND:VEVENT\r\n",
    );
    let got = instances(
        &ad,
        utc(2026, 10, 1, 0, 0),
        utc(2026, 12, 31, 0, 0),
        ROME,
        10,
    )
    .unwrap();
    assert_eq!(got.len(), 3);
    assert_eq!(
        got.iter()
            .map(|i| (i.start.iso(ROME), i.end.iso(ROME)))
            .collect::<Vec<_>>(),
        [
            ("2026-10-25".into(), "2026-10-27".into()),
            ("2026-11-01".into(), "2026-11-03".into()),
            ("2026-11-08".into(), "2026-11-10".into())
        ]
    );
}

#[test]
fn rdates_and_cancelled_occurrences() {
    let c = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART;TZID=Europe/Rome:20261207T180000\r\nDTEND;TZID=Europe/Rome:20261207T190000\r\nRRULE:FREQ=WEEKLY;COUNT=3\r\nRDATE;TZID=Europe/Rome:20261224T180000\r\nEXDATE;TZID=Europe/Rome:20261214T180000\r\nEND:VEVENT\r\n\
                 BEGIN:VEVENT\r\nUID:a\r\nRECURRENCE-ID;TZID=Europe/Rome:20261221T180000\r\nDTSTART;TZID=Europe/Rome:20261221T180000\r\nDTEND;TZID=Europe/Rome:20261221T190000\r\nSTATUS:CANCELLED\r\nEND:VEVENT\r\n",
    );
    // 7, (14 excluded), 21 (cancelled by its override), plus the extra date on the 24th
    assert_eq!(
        starts(&c, utc(2026, 12, 1, 0, 0), utc(2027, 1, 1, 0, 0), ROME),
        vec![utc(2026, 12, 7, 17, 0), utc(2026, 12, 24, 17, 0)]
    );
}

#[test]
fn free_busy_merges_and_skips_transparent_and_cancelled() {
    let a = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART:20261224T090000Z\r\nDTEND:20261224T100000Z\r\nEND:VEVENT\r\n",
    );
    let b = cal(
        "BEGIN:VEVENT\r\nUID:b\r\nDTSTART:20261224T093000Z\r\nDTEND:20261224T110000Z\r\nEND:VEVENT\r\n",
    );
    let t = cal(
        "BEGIN:VEVENT\r\nUID:t\r\nDTSTART:20261224T130000Z\r\nDTEND:20261224T140000Z\r\nTRANSP:TRANSPARENT\r\nEND:VEVENT\r\n",
    );
    let x = cal(
        "BEGIN:VEVENT\r\nUID:x\r\nDTSTART:20261224T150000Z\r\nDTEND:20261224T160000Z\r\nSTATUS:CANCELLED\r\nEND:VEVENT\r\n",
    );
    let got = busy(
        &[&a, &b, &t, &x],
        utc(2026, 12, 24, 0, 0),
        utc(2026, 12, 25, 0, 0),
        ROME,
    )
    .unwrap();
    assert_eq!(
        got,
        vec![(utc(2026, 12, 24, 9, 0), utc(2026, 12, 24, 11, 0))]
    );
}

#[test]
fn all_day_events_are_free_unless_explicitly_opaque() {
    let ev = |extra: &str| {
        cal(&format!(
            "BEGIN:VEVENT\r\nUID:d\r\nDTSTART;VALUE=DATE:20261224\r\nDTEND;VALUE=DATE:20261225\r\n{extra}END:VEVENT\r\n"
        ))
    };
    let from = utc(2026, 12, 24, 0, 0);
    let to = utc(2026, 12, 26, 0, 0);
    let one = |c: &ical::Calendar| busy(&[c], from, to, ROME).unwrap();
    assert!(one(&ev("")).is_empty(), "no TRANSP: free");
    assert!(one(&ev("TRANSP:TRANSPARENT\r\n")).is_empty());
    assert!(
        !one(&ev("TRANSP:OPAQUE\r\n")).is_empty(),
        "explicit OPAQUE: busy"
    );
    assert!(
        one(&ev("TRANSP:OPAQUE\r\nX-ERI-DERIVED:special-dates\r\n")).is_empty(),
        "derived is always free"
    );
    // a timed event without TRANSP stays busy
    let t = cal(
        "BEGIN:VEVENT\r\nUID:t\r\nDTSTART:20261224T090000Z\r\nDTEND:20261224T100000Z\r\nEND:VEVENT\r\n",
    );
    assert_eq!(one(&t).len(), 1);
}

#[test]
fn hostile_rules_never_panic_or_run_away() {
    for rule in [
        "FREQ=SECONDLY",
        "FREQ=DAILY;INTERVAL=0",
        "FREQ=NONSENSE",
        "FREQ=DAILY;COUNT=99999999999",
        "FREQ=YEARLY;BYMONTH=13",
        "garbage",
        "FREQ=DAILY;UNTIL=nope",
    ] {
        let c = cal(&format!(
            "BEGIN:VEVENT\r\nUID:a\r\nDTSTART:20261224T090000Z\r\nDTEND:20261224T100000Z\r\nRRULE:{rule}\r\nEND:VEVENT\r\n"
        ));
        let r = std::panic::catch_unwind(|| {
            instances(&c, utc(2026, 1, 1, 0, 0), utc(2060, 1, 1, 0, 0), ROME, 300)
        });
        assert!(r.is_ok(), "{rule}");
        if let Ok(Ok(v)) = r {
            assert!(v.len() <= 300, "{rule}: {}", v.len());
        }
    }
}

#[test]
fn an_all_day_event_overlaps_the_window_that_touches_its_first_local_midnight() {
    let c = ical::parse(&get("ev_allday.ics")).unwrap();
    // 25 December 00:00 in Rome is 24 December 23:00 UTC
    let got = instances(
        &c,
        utc(2026, 12, 24, 0, 0),
        utc(2026, 12, 25, 0, 0),
        ROME,
        5,
    )
    .unwrap();
    assert_eq!(got.len(), 1, "{got:?}");
    assert_eq!(got[0].start_utc, utc(2026, 12, 24, 23, 0));
    assert_eq!(got[0].end_utc, utc(2026, 12, 26, 23, 0));
}

#[test]
fn zone_names_from_other_clients_are_resolved() {
    use eri_pim_core::recur::zone_for;
    // an Outlook / Exchange invitation names its zone the Windows way
    let outlook = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART;TZID=\"W. Europe Standard Time\":20261224T090000\r\nDTEND;TZID=\"W. Europe Standard Time\":20261224T100000\r\nEND:VEVENT\r\n",
    );
    assert_eq!(
        starts(
            &outlook,
            utc(2026, 12, 24, 0, 0),
            utc(2026, 12, 25, 0, 0),
            chrono_tz::UTC
        ),
        vec![utc(2026, 12, 24, 8, 0)]
    );
    assert_eq!(
        outlook.index().unwrap().dtstart_utc,
        Some(utc(2026, 12, 24, 8, 0)),
        "the index agrees with the expansion"
    );
    // an older client writes the zone behind a path
    let old = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART;TZID=/mozilla.org/20070129_1/Europe/Rome:20260701T090000\r\nDTEND;TZID=/mozilla.org/20070129_1/Europe/Rome:20260701T100000\r\nEND:VEVENT\r\n",
    );
    assert_eq!(
        starts(
            &old,
            utc(2026, 7, 1, 0, 0),
            utc(2026, 7, 2, 0, 0),
            chrono_tz::UTC
        ),
        vec![utc(2026, 7, 1, 7, 0)],
        "summer time in Rome is +02:00"
    );
    assert_eq!(
        zone_for("/softwarestudio.org/Tzfile/America/New_York"),
        Some(chrono_tz::America::New_York)
    );
    assert_eq!(
        zone_for("Pacific Standard Time"),
        Some(chrono_tz::America::Los_Angeles)
    );
    // a name that is none of these is not guessed
    assert_eq!(zone_for("Office Time"), None);
    assert!(ical::parse(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:a\r\nDTSTART;TZID=Office Time:20261224T090000\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").unwrap().index().unwrap().tz_unresolved);
}

#[test]
fn every_windows_zone_of_the_table_is_a_zone_the_engine_knows() {
    for (w, i) in eri_pim_core::winzones::WINDOWS_ZONES {
        assert!(i.parse::<Tz>().is_ok(), "{w} -> {i}");
    }
    assert!(eri_pim_core::winzones::WINDOWS_ZONES.len() > 100);
}

#[test]
fn a_rule_that_would_stall_the_query_does_not() {
    let started = std::time::Instant::now();
    for rule in [
        "FREQ=SECONDLY",
        "FREQ=MINUTELY",
        "FREQ=MINUTELY;INTERVAL=2",
        "FREQ=HOURLY",
        "FREQ=SECONDLY;UNTIL=19710101",
    ] {
        let c = cal(&format!(
            "BEGIN:VEVENT\r\nUID:a\r\nDTSTART:19700101T000000Z\r\nDTEND:19700101T000100Z\r\nRRULE:{rule}\r\nEND:VEVENT\r\n"
        ));
        let got = instances(
            &c,
            utc(2026, 12, 1, 0, 0),
            utc(2026, 12, 2, 0, 0),
            ROME,
            5000,
        )
        .unwrap();
        assert!(
            got.len() <= 1,
            "{rule}: the first occurrence at most, got {}",
            got.len()
        );
    }
    assert!(
        started.elapsed() < std::time::Duration::from_secs(2),
        "took {:?}",
        started.elapsed()
    );
    // a sensible fine-grained rule still works
    let c = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART:20261201T000000Z\r\nDTEND:20261201T003000Z\r\nRRULE:FREQ=HOURLY;INTERVAL=6\r\nEND:VEVENT\r\n",
    );
    assert_eq!(
        starts(&c, utc(2026, 12, 2, 0, 0), utc(2026, 12, 3, 0, 0), ROME).len(),
        4
    );
}
