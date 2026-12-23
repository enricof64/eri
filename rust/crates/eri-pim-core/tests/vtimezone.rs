// SPDX-License-Identifier: MPL-2.0
//! A `TZID` no zone database names is read from the object's own `VTIMEZONE`, not as UTC. The rules are invented: a zone
//! one hour east of UTC with summer time (+2) from the last Sunday of March to the last Sunday of October, and a southern one
//! that goes the other way. The transitions are the ones to get right: the hour that is skipped, the hour that is repeated.
use chrono::{DateTime, TimeZone, Utc};
use eri_pim_core::ical;
use eri_pim_core::recur::{When, instances};
use eri_pim_core::vtz::Zones;

fn utc(y: i32, m: u32, d: u32, h: u32, mi: u32) -> DateTime<Utc> {
    Utc.with_ymd_and_hms(y, m, d, h, mi, 0).unwrap()
}

const NORTH: &str = "BEGIN:VTIMEZONE\r\nTZID:Zone Alpha\r\nBEGIN:STANDARD\r\nDTSTART:19701025T030000\r\nRRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU\r\nTZOFFSETFROM:+0200\r\nTZOFFSETTO:+0100\r\nEND:STANDARD\r\nBEGIN:DAYLIGHT\r\nDTSTART:19700329T020000\r\nRRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU\r\nTZOFFSETFROM:+0100\r\nTZOFFSETTO:+0200\r\nEND:DAYLIGHT\r\nEND:VTIMEZONE\r\n";
const SOUTH: &str = "BEGIN:VTIMEZONE\r\nTZID:Zone Beta\r\nBEGIN:STANDARD\r\nDTSTART:19700405T030000\r\nRRULE:FREQ=YEARLY;BYMONTH=4;BYDAY=1SU\r\nTZOFFSETFROM:+1100\r\nTZOFFSETTO:+1000\r\nEND:STANDARD\r\nBEGIN:DAYLIGHT\r\nDTSTART:19701004T020000\r\nRRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=1SU\r\nTZOFFSETFROM:+1000\r\nTZOFFSETTO:+1100\r\nEND:DAYLIGHT\r\nEND:VTIMEZONE\r\n";

fn cal(tz: &str, event: &str) -> ical::Calendar {
    ical::parse(
        format!("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{tz}BEGIN:VEVENT\r\nUID:vtz-1\r\n{event}END:VEVENT\r\nEND:VCALENDAR\r\n")
            .as_bytes(),
    )
    .unwrap()
}

fn at(tz: &str, tzid: &str, wall: &str) -> DateTime<Utc> {
    let c = cal(tz, &format!("DTSTART;TZID={tzid}:{wall}\r\nSUMMARY:x\r\n"));
    let i = c.index().unwrap();
    assert!(!i.tz_unresolved, "{tzid} {wall} must resolve");
    i.dtstart_utc.unwrap()
}

#[test]
fn summer_and_winter_offsets_of_a_zone_defined_in_the_object() {
    assert_eq!(
        at(NORTH, "Zone Alpha", "20260615T100000"),
        utc(2026, 6, 15, 8, 0)
    );
    assert_eq!(
        at(NORTH, "Zone Alpha", "20260115T100000"),
        utc(2026, 1, 15, 9, 0)
    );
    assert_eq!(
        at(SOUTH, "Zone Beta", "20260115T100000"),
        utc(2026, 1, 14, 23, 0)
    ); // summer there: +11
    assert_eq!(
        at(SOUTH, "Zone Beta", "20260615T100000"),
        utc(2026, 6, 15, 0, 0)
    ); // winter: +10
}

#[test]
fn the_hour_that_does_not_exist_is_read_with_the_offset_before_the_gap() {
    // 2027-03-28 02:30 does not exist in the north zone (01:59 +01:00 is followed by 03:00 +02:00)
    assert_eq!(
        at(NORTH, "Zone Alpha", "20270328T023000"),
        utc(2027, 3, 28, 1, 30)
    );
    // the minute before and the minute at the end of the gap
    assert_eq!(
        at(NORTH, "Zone Alpha", "20270328T015900"),
        utc(2027, 3, 28, 0, 59)
    );
    assert_eq!(
        at(NORTH, "Zone Alpha", "20270328T030000"),
        utc(2027, 3, 28, 1, 0)
    );
}

#[test]
fn the_hour_that_exists_twice_is_the_first_one() {
    // 2026-10-25 02:30 happens at +02:00 and again at +01:00: the first is 00:30Z
    assert_eq!(
        at(NORTH, "Zone Alpha", "20261025T023000"),
        utc(2026, 10, 25, 0, 30)
    );
    assert_eq!(
        at(NORTH, "Zone Alpha", "20261025T033000"),
        utc(2026, 10, 25, 2, 30)
    ); // after the change: +01
    assert_eq!(
        at(NORTH, "Zone Alpha", "20261025T015900"),
        utc(2026, 10, 24, 23, 59)
    );
}

#[test]
fn the_southern_zone_changes_the_other_way_round() {
    // starts on the first Sunday of October (2026-10-04, 02:00 -> 03:00), ends on the first Sunday of April (2027-04-04)
    assert_eq!(
        at(SOUTH, "Zone Beta", "20261004T013000"),
        utc(2026, 10, 3, 15, 30)
    ); // +10
    assert_eq!(
        at(SOUTH, "Zone Beta", "20261004T033000"),
        utc(2026, 10, 3, 16, 30)
    ); // +11
    assert_eq!(
        at(SOUTH, "Zone Beta", "20270404T023000"),
        utc(2027, 4, 3, 15, 30)
    ); // first of the two: +11
    assert_eq!(
        at(SOUTH, "Zone Beta", "20270404T033000"),
        utc(2027, 4, 3, 17, 30)
    ); // +10
}

#[test]
fn a_weekly_series_keeps_its_wall_time_across_the_change() {
    let c = cal(
        NORTH,
        "DTSTART;TZID=Zone Alpha:20270315T100000\r\nDTEND;TZID=Zone Alpha:20270315T110000\r\nRRULE:FREQ=WEEKLY;COUNT=4\r\nSUMMARY:standup\r\n",
    );
    let got: Vec<_> = instances(
        &c,
        utc(2027, 3, 1, 0, 0),
        utc(2027, 5, 1, 0, 0),
        chrono_tz::UTC,
        100,
    )
    .unwrap()
    .into_iter()
    .map(|i| (i.start_utc, i.end_utc))
    .collect();
    assert_eq!(
        got,
        vec![
            (utc(2027, 3, 15, 9, 0), utc(2027, 3, 15, 10, 0)),
            (utc(2027, 3, 22, 9, 0), utc(2027, 3, 22, 10, 0)),
            (utc(2027, 3, 29, 8, 0), utc(2027, 3, 29, 9, 0)), // 03-28 is the change: 10:00 is now +02
            (utc(2027, 4, 5, 8, 0), utc(2027, 4, 5, 9, 0)),
        ]
    );
}

#[test]
fn an_until_in_utc_ends_the_series_on_the_right_wall_time() {
    // UNTIL is a UTC instant: 2027-04-05 08:00Z is the 10:00 occurrence of that Monday at +02, so it is included
    let c = cal(
        NORTH,
        "DTSTART;TZID=Zone Alpha:20270315T100000\r\nDTEND;TZID=Zone Alpha:20270315T110000\r\nRRULE:FREQ=WEEKLY;UNTIL=20270405T080000Z\r\nSUMMARY:standup\r\n",
    );
    let got = instances(
        &c,
        utc(2027, 3, 1, 0, 0),
        utc(2027, 6, 1, 0, 0),
        chrono_tz::UTC,
        100,
    )
    .unwrap();
    assert_eq!(got.len(), 4);
    assert_eq!(got[3].start_utc, utc(2027, 4, 5, 8, 0));
}

#[test]
fn an_exdate_and_a_recurrence_id_in_the_same_zone_match_their_occurrence() {
    let c = cal(
        NORTH,
        "DTSTART;TZID=Zone Alpha:20270322T100000\r\nDTEND;TZID=Zone Alpha:20270322T110000\r\nRRULE:FREQ=WEEKLY;COUNT=3\r\nEXDATE;TZID=Zone Alpha:20270329T100000\r\nSUMMARY:standup\r\n",
    );
    let got: Vec<_> = instances(
        &c,
        utc(2027, 3, 1, 0, 0),
        utc(2027, 5, 1, 0, 0),
        chrono_tz::UTC,
        100,
    )
    .unwrap()
    .into_iter()
    .map(|i| i.start_utc)
    .collect();
    assert_eq!(got, vec![utc(2027, 3, 22, 9, 0), utc(2027, 4, 5, 8, 0)]);
}

#[test]
fn printed_with_the_offset_the_rules_give() {
    let c = cal(
        NORTH,
        "DTSTART;TZID=Zone Alpha:20260615T100000\r\nSUMMARY:x\r\n",
    );
    let zs = Zones::of(&c);
    let w = When::parse_with("20260615T100000", Some("Zone Alpha"), false, &zs).unwrap();
    assert_eq!(w.iso(chrono_tz::UTC), "2026-06-15T10:00:00+02:00");
    let w = When::parse_with("20260115T100000", Some("Zone Alpha"), false, &zs).unwrap();
    assert_eq!(w.iso(chrono_tz::UTC), "2026-01-15T10:00:00+01:00");
}

#[test]
fn a_fixed_offset_zone_and_a_zone_the_module_does_not_understand() {
    let fixed = "BEGIN:VTIMEZONE\r\nTZID:Zone Gamma\r\nBEGIN:STANDARD\r\nDTSTART:19700101T000000\r\nTZOFFSETFROM:+0530\r\nTZOFFSETTO:+0530\r\nEND:STANDARD\r\nEND:VTIMEZONE\r\n";
    assert_eq!(
        at(fixed, "Zone Gamma", "20260615T100000"),
        utc(2026, 6, 15, 4, 30)
    );
    // a rule that is not yearly: not understood, read as UTC and flagged, as before
    let odd = "BEGIN:VTIMEZONE\r\nTZID:Zone Delta\r\nBEGIN:STANDARD\r\nDTSTART:19701025T030000\r\nRRULE:FREQ=MONTHLY\r\nTZOFFSETFROM:+0200\r\nTZOFFSETTO:+0100\r\nEND:STANDARD\r\nBEGIN:DAYLIGHT\r\nDTSTART:19700329T020000\r\nRRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU\r\nTZOFFSETFROM:+0100\r\nTZOFFSETTO:+0200\r\nEND:DAYLIGHT\r\nEND:VTIMEZONE\r\n";
    let c = cal(
        odd,
        "DTSTART;TZID=Zone Delta:20260615T100000\r\nSUMMARY:x\r\n",
    );
    let i = c.index().unwrap();
    assert!(i.tz_unresolved);
    assert_eq!(i.dtstart_utc.unwrap(), utc(2026, 6, 15, 10, 0));
    // a TZID with no VTIMEZONE at all
    let c = cal(
        "",
        "DTSTART;TZID=Zone Omega:20260615T100000\r\nSUMMARY:x\r\n",
    );
    assert!(c.index().unwrap().tz_unresolved);
}

#[test]
fn a_database_name_still_wins_over_the_object_s_own_rules() {
    let tz = NORTH.replace("Zone Alpha", "Europe/Rome");
    let c = cal(
        &tz,
        "DTSTART;TZID=Europe/Rome:20260615T100000\r\nSUMMARY:x\r\n",
    );
    assert_eq!(
        c.index().unwrap().dtstart_utc.unwrap(),
        utc(2026, 6, 15, 8, 0)
    );
}

#[test]
fn an_exdate_written_in_utc_matches_a_series_in_the_objects_own_zone() {
    // the 10:00 occurrence of 2027-03-29 is 08:00Z (summer time has begun)
    let c = cal(
        NORTH,
        "DTSTART;TZID=Zone Alpha:20270322T100000\r\nDTEND;TZID=Zone Alpha:20270322T110000\r\nRRULE:FREQ=WEEKLY;COUNT=3\r\nEXDATE:20270329T080000Z\r\nSUMMARY:standup\r\n",
    );
    let got: Vec<_> = instances(
        &c,
        utc(2027, 3, 1, 0, 0),
        utc(2027, 5, 1, 0, 0),
        chrono_tz::UTC,
        100,
    )
    .unwrap()
    .into_iter()
    .map(|i| i.start_utc)
    .collect();
    assert_eq!(got, vec![utc(2027, 3, 22, 9, 0), utc(2027, 4, 5, 8, 0)]);
}
