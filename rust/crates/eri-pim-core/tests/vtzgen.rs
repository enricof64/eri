// SPDX-License-Identifier: MPL-2.0
//! Generated `VTIMEZONE`s: the rules written for a zone the build knows, read back with the module that reads a client's own.
use chrono::{Duration, NaiveDate, NaiveDateTime, Offset, TimeZone};
use chrono_tz::Tz;
use eri_pim_core::ical::{self, Component};
use eri_pim_core::{vtz, vtzgen};

fn prop(c: &Component, k: &str) -> String {
    c.prop(k).map(|l| l.value.clone()).unwrap_or_default()
}

fn child<'a>(c: &'a Component, kind: &str) -> &'a Component {
    c.children.iter().find(|x| x.name == kind).expect(kind)
}

fn real_offset(tz: Tz, utc: NaiveDateTime) -> i64 {
    i64::from(tz.offset_from_utc_datetime(&utc).fix().local_minus_utc())
}

#[test]
fn a_northern_zone_gets_two_observances_with_a_yearly_rule() {
    let z = vtzgen::generate("Zone Alpha", chrono_tz::Europe::Rome, 2026);
    assert_eq!(prop(&z, "TZID"), "Zone Alpha");
    let d = child(&z, "DAYLIGHT");
    assert_eq!(prop(d, "DTSTART"), "20260329T020000");
    assert_eq!(prop(d, "RRULE"), "FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU");
    assert_eq!(
        (prop(d, "TZOFFSETFROM"), prop(d, "TZOFFSETTO")),
        ("+0100".into(), "+0200".into())
    );
    let s = child(&z, "STANDARD");
    assert_eq!(prop(s, "DTSTART"), "20261025T030000");
    assert_eq!(prop(s, "RRULE"), "FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU");
}

#[test]
fn nth_weekday_rules_are_not_mistaken_for_last() {
    let z = vtzgen::generate("Zone Beta", chrono_tz::America::New_York, 2026);
    assert_eq!(
        prop(child(&z, "DAYLIGHT"), "RRULE"),
        "FREQ=YEARLY;BYMONTH=3;BYDAY=2SU"
    );
    assert_eq!(
        prop(child(&z, "STANDARD"), "RRULE"),
        "FREQ=YEARLY;BYMONTH=11;BYDAY=1SU"
    );
}

#[test]
fn a_zone_without_summer_time_is_one_fixed_standard() {
    let z = vtzgen::generate("Zone Gamma", chrono_tz::Asia::Tokyo, 2026);
    assert_eq!(z.children.len(), 1);
    let s = child(&z, "STANDARD");
    assert_eq!(
        (prop(s, "TZOFFSETFROM"), prop(s, "TZOFFSETTO")),
        ("+0900".into(), "+0900".into())
    );
    assert!(s.prop("RRULE").is_none());
}

#[test]
fn irregular_rules_fall_back_to_one_observance_per_change_and_no_rrule() {
    let z = vtzgen::generate("Zone Delta", chrono_tz::Africa::Casablanca, 2026);
    assert!(z.children.len() >= 3, "{}", z.children.len());
    assert!(
        z.children
            .iter()
            .all(|c| c.prop("RRULE").is_none() && c.prop("DTSTART").is_some())
    );
}

#[test]
fn what_is_written_is_what_the_reader_understands() {
    let zones: [Tz; 6] = [
        chrono_tz::Europe::Rome,
        chrono_tz::America::New_York,
        chrono_tz::Australia::Sydney,
        chrono_tz::Australia::Lord_Howe,
        chrono_tz::Asia::Tokyo,
        chrono_tz::Asia::Kolkata,
    ];
    for tz in zones {
        let c = vtz::read(&vtzgen::generate("Zone X", tz, 2026))
            .unwrap_or_else(|| panic!("{tz} not readable"));
        let mut t = NaiveDate::from_ymd_opt(2026, 1, 1)
            .unwrap()
            .and_hms_opt(0, 0, 0)
            .unwrap();
        while t.date().year_ce().1 == 2026 {
            assert_eq!(c.offset_at(t), real_offset(tz, t), "{tz} at {t}");
            t += Duration::hours(7);
        }
    }
}

use chrono::Datelike;

fn cal(extra_tz: &str, dtstart: &str) -> ical::Calendar {
    ical::parse(
        format!("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{extra_tz}BEGIN:VEVENT\r\nUID:g-1\r\n{dtstart}\r\nSUMMARY:x\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").as_bytes(),
    )
    .unwrap()
}

#[test]
fn ensure_adds_the_zones_an_object_uses_and_does_not_define() {
    let mut c = cal(
        "",
        "DTSTART;TZID=Europe/Rome:20261224T093000\r\nDTEND;TZID=Europe/Rome:20261224T103000",
    );
    vtzgen::ensure_vtimezones(&mut c);
    let tzs: Vec<_> = c
        .root
        .children
        .iter()
        .filter(|x| x.name == "VTIMEZONE")
        .collect();
    assert_eq!(tzs.len(), 1);
    assert_eq!(prop(tzs[0], "TZID"), "Europe/Rome");
    assert_eq!(
        c.root.children.first().unwrap().name,
        "VTIMEZONE",
        "before the event"
    );
    let once = c.to_string_canonical();
    vtzgen::ensure_vtimezones(&mut c);
    assert_eq!(c.to_string_canonical(), once, "idempotent");
    let back = ical::parse(once.as_bytes()).unwrap();
    assert!(back.index().is_ok());
}

#[test]
fn ensure_leaves_defined_unknown_and_utc_alone() {
    let own = "BEGIN:VTIMEZONE\r\nTZID:Europe/Rome\r\nBEGIN:STANDARD\r\nDTSTART:19701025T030000\r\nTZOFFSETFROM:+0200\r\nTZOFFSETTO:+0100\r\nEND:STANDARD\r\nEND:VTIMEZONE\r\n";
    for c0 in [
        cal(own, "DTSTART;TZID=Europe/Rome:20261224T093000"),
        cal("", "DTSTART;TZID=Nowhere/Land:20261224T093000"),
        cal("", "DTSTART:20261224T093000Z"),
        cal("", "DTSTART;VALUE=DATE:20261224"),
    ] {
        let mut c = c0.clone();
        vtzgen::ensure_vtimezones(&mut c);
        assert_eq!(c, c0);
    }
}

#[test]
fn a_windows_zone_name_gets_a_component_under_its_own_name() {
    let mut c = cal("", "DTSTART;TZID=W. Europe Standard Time:20260715T090000");
    vtzgen::ensure_vtimezones(&mut c);
    let z = c
        .root
        .children
        .iter()
        .find(|x| x.name == "VTIMEZONE")
        .expect("generated");
    assert_eq!(prop(z, "TZID"), "W. Europe Standard Time");
    assert_eq!(prop(child(z, "DAYLIGHT"), "TZOFFSETTO"), "+0200");
}
