// SPDX-License-Identifier: MPL-2.0
//! Reading the calendar part of a mail (invented data), and that what we render reads back.

use eri_pim_core::ical;
use eri_pim_sched::imip::{self, Mail};
use eri_pim_sched::intent::{Intent, Method};
use eri_pim_sched::itip;

const ICS: &str = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\nUID:x-1@example.test\r\nDTSTAMP:20270115T080000Z\r\nDTSTART:20270301T100000Z\r\nSUMMARY:Caf\u{e9} planning\r\nORGANIZER:mailto:org@example.test\r\nATTENDEE:mailto:alice@home.example.test\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";

#[test]
fn what_we_render_reads_back() {
    let stored = ical::parse(ICS.replace("METHOD:REQUEST\r\n", "").as_bytes()).unwrap();
    let i = Intent {
        method: Method::Request,
        uid: "x-1@example.test".into(),
        recurrence_id: String::new(),
        attendee: "alice@home.example.test".into(),
        sequence: 0,
        state_hash: "h".into(),
    };
    let body = itip::build(&stored, &i, "20270115T090000Z");
    let mime = imip::render(
        &Mail {
            from: "org@example.test",
            to: "alice@home.example.test",
            subject: "Invitation",
            text: "hi",
            method: "REQUEST",
            message_id: "m1@eri-pim",
            date: "Fri, 15 Jan 2027 09:00:00 +0000",
        },
        &body,
    );
    let text = String::from_utf8(mime.clone()).unwrap();
    assert!(text.contains("method=REQUEST; component=VEVENT"));
    assert!(text.contains("Auto-Submitted: auto-generated"));
    assert!(text.lines().all(|l| l.len() <= 998));
    let f = imip::extract(&mime).unwrap();
    assert_eq!(f.announced_method, "REQUEST");
    let m = itip::parse(&f.ics).unwrap();
    assert_eq!(m.method, "REQUEST");
    assert_eq!(
        m.cal.to_string_canonical(),
        body.to_string_canonical(),
        "the calendar part comes back byte for byte"
    );
}

#[test]
fn quoted_printable_nested_multipart_and_an_ics_attachment() {
    let qp = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nMETHOD:CANCEL\r\nBEGIN:VEVENT\r\nUID:q=3D1\r\nSUMMARY:a long long long long long long long long long long long long long long l=\r\nine\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";
    let mail = format!(
        "Content-Type: multipart/mixed; boundary=\"outer\"\r\n\r\n--outer\r\nContent-Type: multipart/alternative; boundary=\"inner\"\r\n\r\n--inner\r\nContent-Type: text/plain\r\n\r\nhi\r\n--inner\r\nContent-Type: text/calendar; method=CANCEL\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\n{qp}--inner--\r\n--outer--\r\n"
    );
    let f = imip::extract(mail.as_bytes()).unwrap();
    assert_eq!(f.announced_method, "CANCEL");
    let s = String::from_utf8(f.ics).unwrap();
    assert!(s.contains("UID:q=1") && s.contains("long l") && s.contains("long line"));
    // an .ics attached under a generic type
    let m2 = "Content-Type: multipart/mixed; boundary=b\r\n\r\n--b\r\nContent-Type: text/plain\r\n\r\nsee attached\r\n--b\r\nContent-Type: application/octet-stream; name=\"invite.ics\"\r\n\r\nBEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n--b--\r\n";
    assert!(imip::extract(m2.as_bytes()).is_some());
}

#[test]
fn hostile_mails_yield_nothing_or_stay_bounded() {
    assert!(imip::extract(b"").is_none());
    assert!(imip::extract(b"Subject: x\r\n\r\nplain").is_none());
    // no boundary, an empty boundary, a boundary that never appears
    assert!(imip::extract(b"Content-Type: multipart/alternative\r\n\r\nx").is_none());
    assert!(
        imip::extract(b"Content-Type: multipart/alternative; boundary=\"\"\r\n\r\nx").is_none()
    );
    assert!(imip::extract(b"Content-Type: multipart/alternative; boundary=zz\r\n\r\nx").is_none());
    // deep nesting stops
    let mut m = String::new();
    for d in 0..20 {
        m.push_str(&format!(
            "Content-Type: multipart/mixed; boundary=\"b{d}\"\r\n\r\n--b{d}\r\n"
        ));
    }
    m.push_str("Content-Type: text/calendar\r\n\r\nBEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n");
    assert!(imip::extract(m.as_bytes()).is_none());
    // over the size limit
    let big = vec![b'a'; 5 * 1024 * 1024];
    assert!(imip::extract(&big).is_none());
    // broken base64 and a truncated escape do not panic
    let _ = imip::extract(
        b"Content-Type: text/calendar\r\nContent-Transfer-Encoding: base64\r\n\r\n!!!@@@===\r\n",
    );
    let _ = imip::extract(b"Content-Type: text/calendar\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\n=\r\n=4");
}
