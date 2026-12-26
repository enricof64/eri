// SPDX-License-Identifier: MPL-2.0
//! Golden and contract tests of the derived special-dates calendar. All data is invented.
use chrono::{TimeZone, Utc};
use eri_pim_core::{etag, ical, recur};
use eri_pim_dates::{Day, Derived, PersonDates, SLUG, Special, card_dates, derive};

fn day(year: Option<i32>, month: u8, day: u8) -> Day {
    Day { year, month, day }
}

fn person(id: i64, name: &str) -> PersonDates {
    PersonDates {
        person_id: id,
        name: name.into(),
        visible: true,
        birthday: None,
        anniversary: None,
        specials: vec![],
    }
}

fn text(d: &Derived) -> String {
    String::from_utf8(d.raw.clone()).unwrap()
}

fn find<'a>(v: &'a [Derived], uid: &str) -> &'a Derived {
    v.iter()
        .find(|d| d.uid == uid)
        .unwrap_or_else(|| panic!("no {uid}"))
}

#[test]
fn a_birthday_is_this_exact_object() {
    let mut p = person(12, "Daria Neri");
    p.birthday = Some(day(Some(1985), 3, 14));
    let got = derive(&[p]);
    assert_eq!(got.len(), 1);
    assert_eq!(got[0].uid, "birthday-12");
    assert_eq!(got[0].href, "birthday-12.ics");
    let want = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//ERI//PIM special dates//EN\r\nBEGIN:VEVENT\r\nUID:birthday-12\r\n\
DTSTAMP:20260101T000000Z\r\nDTSTART;VALUE=DATE:19850314\r\nDTEND;VALUE=DATE:19850315\r\nRRULE:FREQ=YEARLY\r\n\
SUMMARY:Birthday: Daria Neri\r\nTRANSP:TRANSPARENT\r\nCATEGORIES:Birthday\r\nX-ERI-DERIVED:special-dates\r\n\
X-ERI-NO-SCHEDULING:TRUE\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";
    assert_eq!(text(&got[0]), want);
}

fn everyone() -> Vec<PersonDates> {
    let mut a = person(1, "Anna Rossi");
    a.birthday = Some(day(Some(1990), 6, 2));
    a.anniversary = Some(day(Some(2015), 9, 12));
    a.specials = vec![
        Special {
            id: 7,
            label: "Retirement".into(),
            on: day(Some(2030), 1, 31),
            yearly: false,
        },
        Special {
            id: 8,
            label: "Name day".into(),
            on: day(Some(2001), 5, 5),
            yearly: true,
        },
    ];
    let mut b = person(2, "Bruno, Jr; \"B\"\nsecond line ü🎉");
    b.birthday = Some(day(None, 11, 30));
    vec![a, b]
}

#[test]
fn the_same_input_gives_the_same_bytes_and_the_same_etags() {
    let (x, y) = (derive(&everyone()), derive(&everyone()));
    assert_eq!(x, y);
    for (a, b) in x.iter().zip(&y) {
        assert_eq!(etag(&a.raw), etag(&b.raw));
    }
    // sorted by uid, one object per date
    let uids: Vec<&str> = x.iter().map(|d| d.uid.as_str()).collect();
    assert_eq!(
        uids,
        [
            "anniversary-1",
            "birthday-1",
            "birthday-2",
            "special-7",
            "special-8"
        ]
    );
}

#[test]
fn every_object_is_a_valid_all_day_event_that_cannot_invite_anyone() {
    for d in derive(&everyone()) {
        let t = text(&d);
        let cal = ical::parse(&d.raw).expect("parses");
        let ix = cal.index().expect("indexes");
        assert_eq!(ix.uid, d.uid);
        assert!(ix.all_day, "{}", d.uid);
        assert_eq!(ix.attendees, 0);
        assert!(!ix.has_organizer);
        for banned in ["ATTENDEE", "ORGANIZER", "METHOD", "VALARM"] {
            assert!(!t.contains(banned), "{} carries {banned}", d.uid);
        }
        assert!(t.contains("X-ERI-NO-SCHEDULING:TRUE\r\n"));
        assert!(t.contains("TRANSP:TRANSPARENT\r\n"));
        assert!(t.ends_with("END:VCALENDAR\r\n"));
        assert!(t.lines().all(|l| l.len() <= 75), "folded at 75 octets");
    }
}

#[test]
fn names_are_escaped_and_a_hostile_one_stays_one_line() {
    let all = derive(&everyone());
    let t = text(find(&all, "birthday-2"));
    assert!(t.contains("Bruno\\, Jr\\; \"B\" second line"), "{t}");
    assert!(t.contains("ü🎉"));
    // a very long name is cut and folded, never breaks the object
    let mut p = person(3, &"x".repeat(5000));
    p.birthday = Some(day(None, 1, 1));
    let d = derive(&[p]);
    assert!(ical::parse(&d[0].raw).is_ok());
    assert!(d[0].raw.len() < 1000);
}

#[test]
fn a_year_less_date_starts_in_a_leap_year_and_recurs_every_year() {
    let all = derive(&everyone());
    let t = text(find(&all, "birthday-2"));
    assert!(t.contains("DTSTART;VALUE=DATE:20001130"));
    assert!(t.contains("RRULE:FREQ=YEARLY"));
}

#[test]
fn twenty_ninth_of_february_is_listed_only_in_leap_years() {
    let mut p = person(5, "Leap Person");
    p.birthday = Some(day(None, 2, 29));
    let d = derive(&[p]);
    let t = text(&d[0]);
    assert!(t.contains("DTSTART;VALUE=DATE:20000229"));
    let cal = ical::parse(&d[0].raw).unwrap();
    let from = Utc.with_ymd_and_hms(2027, 1, 1, 0, 0, 0).unwrap();
    let to = Utc.with_ymd_and_hms(2033, 1, 1, 0, 0, 0).unwrap();
    let got: Vec<String> = recur::instances(&cal, from, to, chrono_tz::UTC, 100)
        .unwrap()
        .iter()
        .map(|i| i.start_utc.format("%Y-%m-%d").to_string())
        .collect();
    assert_eq!(got, ["2028-02-29", "2032-02-29"]);
    // a known year that is not a leap year does not exist: nothing is made up
    let mut q = person(6, "Impossible");
    q.birthday = Some(day(Some(1985), 2, 29));
    assert!(derive(&[q]).is_empty());
}

#[test]
fn a_one_off_special_date_has_no_recurrence_and_a_yearly_one_has() {
    let all = derive(&everyone());
    let once = text(find(&all, "special-7"));
    assert!(!once.contains("RRULE"));
    assert!(once.contains("SUMMARY:Retirement: Anna Rossi"));
    assert!(once.contains("DTSTART;VALUE=DATE:20300131"));
    let yearly = text(find(&all, "special-8"));
    assert!(yearly.contains("RRULE:FREQ=YEARLY"));
    assert!(yearly.contains("CATEGORIES:Special date"));
}

#[test]
fn a_special_date_that_repeats_the_card_is_listed_once() {
    let mut p = person(1, "Anna Rossi");
    p.birthday = Some(day(Some(1990), 6, 2));
    p.anniversary = Some(day(Some(2015), 9, 12));
    p.specials = vec![
        Special {
            id: 1,
            label: "Compleanno".into(),
            on: day(Some(1990), 6, 2),
            yearly: true,
        },
        Special {
            id: 2,
            label: "".into(),
            on: day(Some(1990), 6, 2),
            yearly: true,
        },
        Special {
            id: 3,
            label: "Wedding anniversary".into(),
            on: day(Some(2015), 9, 12),
            yearly: true,
        },
        // the same day as the birthday, but something else
        Special {
            id: 4,
            label: "Graduation".into(),
            on: day(Some(2012), 6, 2),
            yearly: true,
        },
    ];
    let uids: Vec<String> = derive(&[p]).into_iter().map(|d| d.uid).collect();
    assert_eq!(uids, ["anniversary-1", "birthday-1", "special-4"]);
}

#[test]
fn a_person_who_is_not_visible_has_no_date_in_the_calendar() {
    let mut people = everyone();
    people[0].visible = false;
    let uids: Vec<String> = derive(&people).into_iter().map(|d| d.uid).collect();
    assert_eq!(uids, ["birthday-2"]);
    people[1].visible = false;
    assert!(derive(&people).is_empty());
}

#[test]
fn the_cards_say_birthday_and_anniversary() {
    let v3_omit = b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Daria Neri\r\nBDAY;X-APPLE-OMIT-YEAR=1604:1604-07-04\r\nEND:VCARD\r\n";
    assert_eq!(card_dates(v3_omit), (Some(day(None, 7, 4)), None));
    let v4 = b"BEGIN:VCARD\r\nVERSION:4.0\r\nFN:A B\r\nBDAY:--0314\r\nANNIVERSARY:20100605\r\nEND:VCARD\r\n";
    assert_eq!(
        card_dates(v4),
        (Some(day(None, 3, 14)), Some(day(Some(2010), 6, 5)))
    );
    let apple = b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:A B\r\nitem1.X-ABDATE;type=pref:2011-08-20\r\nitem1.X-ABLABEL:_$!<Anniversary>!$_\r\nitem2.X-ABDATE:2001-01-01\r\nitem2.X-ABLABEL:Other\r\nEND:VCARD\r\n";
    assert_eq!(card_dates(apple), (None, Some(day(Some(2011), 8, 20))));
    assert_eq!(card_dates(b"not a card"), (None, None));
    assert_eq!(
        card_dates(b"BEGIN:VCARD\r\nVERSION:4.0\r\nFN:A\r\nBDAY:text\r\nEND:VCARD\r\n"),
        (None, None)
    );
}

#[test]
fn the_slug_is_the_one_the_mirror_knows() {
    assert_eq!(SLUG, eri_pim_core::mirror::DERIVED_CALENDAR_SLUG);
}
