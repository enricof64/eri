// SPDX-License-Identifier: MPL-2.0
//! Round trips on the invented corpus, the indexes it must produce, and hostile input.
mod common;
use chrono::{TimeZone, Utc};
use common::{corpus, get};
use eri_pim_core::vcard::Photo;
use eri_pim_core::{Error, ical, vcard};
use proptest::prelude::*;

fn utc(y: i32, m: u32, d: u32, h: u32, mi: u32) -> chrono::DateTime<Utc> {
    Utc.with_ymd_and_hms(y, m, d, h, mi, 0).unwrap()
}

#[test]
fn every_card_round_trips_through_the_canonical_writer() {
    let mut n = 0;
    for (name, raw) in corpus().into_iter().filter(|(n, _)| n.starts_with("card_")) {
        let a = vcard::parse(&raw).unwrap_or_else(|e| panic!("{name}: {e}"));
        let text = a.to_string_canonical();
        let b =
            vcard::parse(text.as_bytes()).unwrap_or_else(|e| panic!("{name} (second pass): {e}"));
        assert_eq!(a, b, "{name}");
        // X- properties, groups and parameters survive
        assert_eq!(a.index("39").x_props, b.index("39").x_props, "{name}");
        // every folded line stays within 75 octets
        assert!(
            text.split("\r\n").all(|l| l.len() <= 75),
            "{name}: a line is longer than 75 octets"
        );
        n += 1;
    }
    assert!(n >= 8);
}

#[test]
fn every_calendar_object_round_trips_through_the_canonical_writer() {
    let mut n = 0;
    for (name, raw) in corpus().into_iter().filter(|(n, _)| n.ends_with(".ics")) {
        let a = ical::parse(&raw).unwrap_or_else(|e| panic!("{name}: {e}"));
        let b = ical::parse(a.to_string_canonical().as_bytes()).unwrap();
        assert_eq!(a, b, "{name}");
        assert_eq!(a.index().unwrap(), b.index().unwrap(), "{name}");
        n += 1;
    }
    assert!(n >= 10);
}

#[test]
fn a_4_0_rendering_says_the_same_as_the_card() {
    for (name, raw) in corpus().into_iter().filter(|(n, _)| n.starts_with("card_")) {
        let a = vcard::parse(&raw).unwrap();
        let r = a.to_v4();
        assert_eq!(r.version, vcard::Version::V4, "{name}");
        // the rendering is itself a valid, round-tripping card
        let text = r.to_string_canonical();
        assert!(text.contains("VERSION:4.0"), "{name}");
        assert_eq!(vcard::parse(text.as_bytes()).unwrap(), r, "{name}");
        let (mut x, mut y) = (a.index("39"), r.index("39"));
        (x.x_props, y.x_props) = (0, 0); // the Apple group properties become KIND/MEMBER
        assert_eq!(x, y, "{name}");
        // no 3.0-only syntax is left
        assert!(
            !text.contains("ENCODING=") && !text.contains("X-APPLE-OMIT-YEAR"),
            "{name}"
        );
    }
    // the details that matter to a phone
    let t = vcard::parse(&get("card_v3_ios.vcf"))
        .unwrap()
        .to_v4()
        .to_string_canonical();
    assert!(
        t.contains("TEL;TYPE=cell,voice;PREF=1:+39 345 000 0001")
            || t.contains("TYPE=cell,voice;PREF=1"),
        "{t}"
    );
    assert!(
        t.contains("EMAIL;TYPE=home:Anna.Rossi@Example.Test") || t.contains("EMAIL;TYPE=home"),
        "{t}"
    );
    let p = vcard::parse(&get("card_v3_photo_inline.vcf"))
        .unwrap()
        .to_v4()
        .to_string_canonical()
        .replace("\r\n ", "");
    assert!(p.contains("PHOTO:data:image/jpeg;base64,"), "{p}");
    let b = vcard::parse(&get("card_omit_year.vcf"))
        .unwrap()
        .to_v4()
        .to_string_canonical();
    assert!(b.contains("BDAY:--0704"), "{b}");
    let g = vcard::parse(&get("card_group_apple.vcf"))
        .unwrap()
        .to_v4()
        .to_string_canonical();
    assert!(
        g.contains("KIND:group") && g.contains("MEMBER:urn:uuid:"),
        "{g}"
    );
    // a 4.0 card is returned unchanged
    let v4 = vcard::parse(&get("card_v4_full.vcf")).unwrap();
    assert_eq!(v4.to_v4(), v4);
}

#[test]
fn a_3_0_rendering_says_the_same_as_the_card() {
    for (name, raw) in corpus().into_iter().filter(|(n, _)| n.starts_with("card_")) {
        let a = vcard::parse(&raw).unwrap();
        let r = a.to_v3();
        assert_eq!(r.version, vcard::Version::V3, "{name}");
        let text = r.to_string_canonical();
        assert!(text.contains("VERSION:3.0"), "{name}");
        assert_eq!(vcard::parse(text.as_bytes()).unwrap(), r, "{name}");
        let (mut x, mut y) = (a.index("39"), r.index("39"));
        (x.x_props, y.x_props) = (0, 0);
        assert_eq!(x, y, "{name}");
        // and through 4.0 and back, the card still says the same
        let mut z = a.to_v4().to_v3().index("39");
        z.x_props = 0;
        assert_eq!(x, z, "{name}: 3.0 -> 4.0 -> 3.0");
    }
    let g = vcard::parse(&get("card_group_v4.vcf"))
        .unwrap()
        .to_v3()
        .to_string_canonical();
    assert!(
        g.contains("X-ADDRESSBOOKSERVER-KIND:group") && g.contains("X-ADDRESSBOOKSERVER-MEMBER:"),
        "{g}"
    );
    let p = vcard::parse(&get("card_v4_full.vcf"))
        .unwrap()
        .to_v3()
        .to_string_canonical()
        .replace("\r\n ", "");
    assert!(p.contains("PHOTO;TYPE=PNG;ENCODING=b:"), "{p}");
    let b = vcard::parse(&get("card_v4_full.vcf"))
        .unwrap()
        .to_v3()
        .to_string_canonical();
    assert!(b.contains("BDAY;X-APPLE-OMIT-YEAR=1604:1604-02-29"), "{b}");
}

#[test]
fn card_indexes() {
    let ix = vcard::parse(&get("card_v3_ios.vcf")).unwrap().index("39");
    assert_eq!(
        ix.uid.as_deref(),
        Some("11111111-0000-4000-8000-000000000001")
    );
    assert_eq!(
        (ix.fn_.as_str(), ix.family.as_str(), ix.given.as_str()),
        ("Anna Rossi", "Rossi", "Anna")
    );
    assert_eq!(ix.org, "Example Studio");
    // grouped property, spaces, a national number with the default country code
    assert_eq!(
        ix.phones_e164,
        vec!["+393450000001".to_string(), "+393450000002".to_string()]
    );
    assert_eq!(
        ix.emails,
        vec![
            "anna.rossi@example.test".to_string(),
            "anna@example.test".to_string()
        ]
    );
    assert_eq!(ix.bday, Some((Some(1985), 3, 14)));
    assert_eq!(ix.x_props, 2); // X-ABLabel (grouped) and X-CUSTOM-FLAG
    assert!(ix.photo.is_none() && !ix.is_group);

    let v4 = vcard::parse(&get("card_v4_full.vcf")).unwrap();
    assert_eq!(v4.version, vcard::Version::V4);
    let ix = v4.index("33");
    assert_eq!(
        ix.phones_e164,
        vec!["+33100000002".to_string(), "+33100000003".to_string()]
    );
    assert_eq!(ix.bday, Some((None, 2, 29)));
    assert!(matches!(ix.photo, Some(Photo::Inline { approx_bytes }) if approx_bytes == 200));

    let ix = vcard::parse(&get("card_v3_photo_inline.vcf"))
        .unwrap()
        .index("39");
    assert!(matches!(ix.photo, Some(Photo::Inline { approx_bytes }) if approx_bytes == 200));

    let g = vcard::parse(&get("card_group_apple.vcf"))
        .unwrap()
        .index("39");
    assert!(g.is_group && g.member_count == 2);
    let g = vcard::parse(&get("card_group_v4.vcf")).unwrap().index("39");
    assert!(g.is_group && g.member_count == 1);

    assert_eq!(
        vcard::parse(&get("card_omit_year.vcf"))
            .unwrap()
            .index("39")
            .bday,
        Some((None, 7, 4))
    );
    let u = vcard::parse(&get("card_unicode_folded.vcf"))
        .unwrap()
        .index("39");
    assert_eq!(u.fn_, "Émilie Dupont-Müller 🎉");
    assert!(
        vcard::parse(&get("card_lf_only_no_uid.vcf"))
            .unwrap()
            .index("39")
            .uid
            .is_none()
    );
}

#[test]
fn event_indexes() {
    let ix = |n: &str| ical::parse(&get(n)).unwrap().index().unwrap();

    // 09:30 in Rome on 24 Dec is UTC+1
    let e = ix("ev_simple.ics");
    assert_eq!(e.dtstart_utc, Some(utc(2026, 12, 24, 8, 30)));
    assert_eq!(e.dtend_utc, Some(utc(2026, 12, 24, 9, 30)));
    assert_eq!(e.last_occurrence_utc, e.dtend_utc);
    assert_eq!(
        (
            e.summary.as_str(),
            e.tzid.as_deref(),
            e.all_day,
            e.has_rrule
        ),
        ("Planning, with commas", Some("Europe/Rome"), false, false)
    );

    let e = ix("ev_allday.ics");
    assert!(e.all_day);
    assert_eq!(
        (e.dtstart_utc, e.dtend_utc),
        (Some(utc(2026, 12, 25, 0, 0)), Some(utc(2026, 12, 27, 0, 0)))
    );
    // an all-day event with no DTEND lasts one day (RFC 5545 §3.6.1)
    assert_eq!(
        ix("ev_allday_no_end.ics").dtend_utc,
        Some(utc(2027, 1, 1, 0, 0))
    );

    // weekly rule with UNTIL, two EXDATEs, and two exceptions: the later one moved PAST the rule's end
    let e = ix("ev_weekly_exceptions.ics");
    assert!(e.has_rrule && !e.unbounded && !e.needs_expansion);
    assert_eq!((e.exdates, e.overrides), (2, 2));
    assert_eq!(e.last_occurrence_utc, Some(utc(2026, 12, 30, 18, 0))); // 19:00 Rome = 18:00 UTC

    let e = ix("ev_count_rule.ics");
    // COUNT=10 daily from 1 December 08:00 (Rome): the engine finds the end, 10 December 08:30 local = 07:30 UTC
    assert!(!e.needs_expansion && !e.unbounded);
    assert_eq!(e.last_occurrence_utc, Some(utc(2026, 12, 10, 7, 30)));
    let e = ix("ev_unbounded_birthday.ics");
    assert!(e.unbounded && e.last_occurrence_utc.is_none() && e.all_day);

    // 02:30 on 2027-03-28 does not exist in Rome: the instant is still defined (not a panic, not None)
    let e = ix("ev_dst_gap.ics");
    // read with the offset before the gap (+01:00): 02:30 -> 01:30 UTC
    assert_eq!(e.dtstart_utc, Some(utc(2027, 3, 28, 1, 30)));
    assert_eq!(
        e.dtend_utc.unwrap() - e.dtstart_utc.unwrap(),
        chrono::Duration::hours(1)
    );

    let e = ix("ev_unknown_tz_floating.ics");
    assert!(e.tz_unresolved && e.dtstart_utc == Some(utc(2026, 12, 24, 9, 0)));

    // attendees are DATA: counted, never acted on
    let e = ix("ev_attendees_alarm.ics");
    assert_eq!((e.attendees, e.has_organizer, e.alarms), (2, true, 1));
    assert_eq!(e.classification, "CONFIDENTIAL");

    let t = ix("todo_simple.ics");
    assert_eq!(t.kind, ical::Kind::Todo);
    assert_eq!(t.dtend_utc, Some(utc(2026, 12, 30, 0, 0))); // DUE
}

fn cal(body: &str) -> Vec<u8> {
    format!("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{body}END:VCALENDAR\r\n").into_bytes()
}

#[test]
fn hostile_input_is_refused_with_a_stable_code() {
    // not UTF-8, NUL, empty, truncated
    assert_eq!(
        vcard::parse(b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:\xff\xfe\r\nEND:VCARD\r\n").unwrap_err(),
        Error::NotUtf8
    );
    assert_eq!(
        vcard::parse(b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:a\0b\r\nEND:VCARD\r\n").unwrap_err(),
        Error::Nul
    );
    assert_eq!(vcard::parse(b"").unwrap_err(), Error::NotACard);
    assert_eq!(
        vcard::parse(b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:x\r\n").unwrap_err(),
        Error::NotACard
    );
    assert_eq!(
        ical::parse(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n").unwrap_err(),
        Error::NotACalendar
    );
    // version, two cards, junk after END
    assert_eq!(
        vcard::parse(b"BEGIN:VCARD\r\nVERSION:2.1\r\nFN:x\r\nEND:VCARD\r\n").unwrap_err(),
        Error::UnsupportedVersion
    );
    assert_eq!(vcard::parse(b"BEGIN:VCARD\r\nVERSION:3.0\r\nEND:VCARD\r\nBEGIN:VCARD\r\nVERSION:3.0\r\nEND:VCARD\r\n").unwrap_err(), Error::MultipleCards);
    assert_eq!(
        vcard::parse(b"BEGIN:VCARD\r\nVERSION:3.0\r\nEND:VCARD\r\nFN:x\r\n").unwrap_err(),
        Error::TrailingData
    );
    // lines without a colon, an unterminated quote, a bad property name
    assert_eq!(
        vcard::parse(b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN\r\nEND:VCARD\r\n").unwrap_err(),
        Error::BadLine
    );
    assert_eq!(
        vcard::parse(b"BEGIN:VCARD\r\nVERSION:3.0\r\nTEL;TYPE=\"cell:+1\r\nEND:VCARD\r\n")
            .unwrap_err(),
        Error::BadLine
    );
    assert_eq!(
        vcard::parse(b"BEGIN:VCARD\r\nVERSION:3.0\r\nF N:x\r\nEND:VCARD\r\n").unwrap_err(),
        Error::BadLine
    );
    // an iTIP message is not a stored object
    let e = cal(
        "METHOD:REQUEST\r\nBEGIN:VEVENT\r\nUID:a\r\nDTSTART:20261224T090000Z\r\nEND:VEVENT\r\n",
    );
    assert_eq!(ical::parse(&e).unwrap_err(), Error::MethodPresent);
    // mismatched END, two UIDs in one object, two component types, a journal, no UID
    assert_eq!(
        ical::parse(&cal("BEGIN:VEVENT\r\nUID:a\r\nEND:VTODO\r\n")).unwrap_err(),
        Error::ComponentMismatch
    );
    let two = cal("BEGIN:VEVENT\r\nUID:a\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nUID:b\r\nEND:VEVENT\r\n");
    assert_eq!(
        ical::parse(&two).unwrap().index().unwrap_err(),
        Error::MixedObject
    );
    let mixed = cal("BEGIN:VEVENT\r\nUID:a\r\nEND:VEVENT\r\nBEGIN:VTODO\r\nUID:a\r\nEND:VTODO\r\n");
    assert_eq!(
        ical::parse(&mixed).unwrap().index().unwrap_err(),
        Error::MixedObject
    );
    assert_eq!(
        ical::parse(&cal("BEGIN:VJOURNAL\r\nUID:a\r\nEND:VJOURNAL\r\n"))
            .unwrap()
            .index()
            .unwrap_err(),
        Error::UnsupportedComponent
    );
    assert_eq!(
        ical::parse(&cal("BEGIN:VEVENT\r\nSUMMARY:x\r\nEND:VEVENT\r\n"))
            .unwrap()
            .index()
            .unwrap_err(),
        Error::MissingUid
    );
}

#[test]
fn limits_hold() {
    // one huge field, a megabyte of NOTE: over the cap
    let mut big = b"BEGIN:VCARD\r\nVERSION:3.0\r\nNOTE:".to_vec();
    big.extend(std::iter::repeat_n(b'a', 1 << 20));
    big.extend_from_slice(b"\r\nEND:VCARD\r\n");
    assert_eq!(vcard::parse(&big).unwrap_err(), Error::TooLarge);
    // just under the cap is fine
    let mut ok = b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:x\r\nNOTE:".to_vec();
    ok.extend(std::iter::repeat_n(b'a', 900_000));
    ok.extend_from_slice(b"\r\nEND:VCARD\r\n");
    assert!(vcard::parse(&ok).is_ok());
    // a card folded into hundreds of thousands of tiny pieces is one line, not 400k lines
    let mut folded = b"BEGIN:VCARD\r\nVERSION:3.0\r\nNOTE:a".to_vec();
    for _ in 0..200_000 {
        folded.extend_from_slice(b"\r\n b");
    }
    folded.extend_from_slice(b"\r\nEND:VCARD\r\n");
    assert!(folded.len() <= 1 << 20);
    assert!(vcard::parse(&folded).is_ok());
    // too many lines
    let mut many = b"BEGIN:VCARD\r\nVERSION:3.0\r\n".to_vec();
    for _ in 0..25_000 {
        many.extend_from_slice(b"X-A:b\r\n");
    }
    many.extend_from_slice(b"END:VCARD\r\n");
    assert_eq!(vcard::parse(&many).unwrap_err(), Error::TooManyLines);
    // nesting: a VCALENDAR of 50 nested components
    let mut deep = String::from("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n");
    for _ in 0..50 {
        deep.push_str("BEGIN:X-N\r\n");
    }
    assert_eq!(ical::parse(deep.as_bytes()).unwrap_err(), Error::TooDeep);
    // a flat flood of components
    let mut flat = String::from("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n");
    for _ in 0..3_000 {
        flat.push_str("BEGIN:X-N\r\nEND:X-N\r\n");
    }
    assert_eq!(
        ical::parse(flat.as_bytes()).unwrap_err(),
        Error::TooManyComponents
    );
    // a thousand parameters on one line is fine and does not blow up
    let params: String = (0..1000).map(|i| format!(";X-P{i}=v")).collect();
    assert!(
        vcard::parse(
            format!("BEGIN:VCARD\r\nVERSION:3.0\r\nTEL{params}:+390000000000\r\nEND:VCARD\r\n")
                .as_bytes()
        )
        .is_ok()
    );
}

#[test]
fn odd_but_legal_input_parses() {
    // BOM, lowercase names, bare LF, a bare flag parameter (vCard 2.1 style)
    let c = b"\xEF\xBB\xBFbegin:vcard\nversion:3.0\ntel;home:+390000000000\nfn:x\nend:vcard\n";
    let ix = vcard::parse(c).unwrap().index("39");
    assert_eq!(ix.phones_e164, vec!["+390000000000".to_string()]);
    // a mailto: attendee with odd casing and a quoted CN holding ':' and ','
    let e = cal(
        "BEGIN:VEVENT\r\nUID:a\r\nDTSTART:20261224T090000Z\r\nATTENDEE;CN=\"Doe, J: the third\":MAILTO:j@example.invalid\r\nEND:VEVENT\r\n",
    );
    assert_eq!(ical::parse(&e).unwrap().index().unwrap().attendees, 1);
}

proptest! {
    #![proptest_config(ProptestConfig { cases: 512, ..ProptestConfig::default() })]

    /// Whatever the bytes, no entry point panics.
    #[test]
    fn arbitrary_bytes_never_panic(b in proptest::collection::vec(any::<u8>(), 0..2048)) {
        let r = std::panic::catch_unwind(|| {
            if let Ok(c) = vcard::parse(&b) { let _ = c.index("39"); let _ = c.to_string_canonical(); }
            if let Ok(c) = ical::parse(&b) { let _ = c.index(); let _ = c.to_string_canonical(); }
        });
        prop_assert!(r.is_ok());
    }

    /// Mutating a real object (flip, drop, repeat bytes) never panics, and whatever still parses still round-trips.
    #[test]
    fn mutated_corpus_never_panics_and_still_round_trips(idx in 0usize..64, pos in any::<usize>(), op in 0u8..3, byte in any::<u8>()) {
        let all = corpus();
        let raw = &all[idx % all.len()].1;
        let mut m = raw.clone();
        if !m.is_empty() {
            let p = pos % m.len();
            match op { 0 => m[p] = byte, 1 => { m.remove(p); }, _ => { let b = m[p]; m.insert(p, b); } }
        }
        let r = std::panic::catch_unwind(|| {
            if let Ok(c) = vcard::parse(&m) {
                let _ = c.index("39");
                assert_eq!(vcard::parse(c.to_string_canonical().as_bytes()).unwrap(), c);
            }
            if let Ok(c) = ical::parse(&m) {
                let _ = c.index();
                assert_eq!(ical::parse(c.to_string_canonical().as_bytes()).unwrap(), c);
            }
        });
        prop_assert!(r.is_ok());
    }
}
