// SPDX-License-Identifier: MPL-2.0
//! iTIP messages (RFC 5546) built from a stored object, and read when they arrive.
//!
//! A message is built from the stored bytes by copying the components and adding `METHOD`; alarms (a private matter of the
//! organizer's calendar) never leave. An arriving message is parsed with `METHOD` allowed, which a stored object never may carry.

use crate::intent::{Intent, Method, addr_of, attendees, max_sequence};
use eri_pim_core::content::Line;
use eri_pim_core::ical::{Calendar, Component, parse_message};
use eri_pim_core::{Error, Limits};

fn with_method(cal: &Calendar, method: Method, items: Vec<Component>) -> Calendar {
    let mut root = Component {
        name: "VCALENDAR".into(),
        props: vec![],
        children: vec![],
    };
    root.props.push(Line::new("VERSION", "2.0"));
    root.props.push(Line::new("PRODID", "-//ERI//PIM//EN"));
    root.props.push(Line::new("CALSCALE", "GREGORIAN"));
    root.props.push(Line::new("METHOD", method.as_str()));
    for c in &cal.root.children {
        if c.name == "VTIMEZONE" {
            root.children.push(c.clone());
        }
    }
    root.children.extend(items);
    let mut out = Calendar { root };
    // a client without a zone database (iCloud-style) wants the rules of every `TZID` in the message: add the ones the stored
    // object did not carry. The stored bytes themselves are never touched.
    eri_pim_core::vtzgen::ensure_vtimezones(&mut out);
    out
}

fn set(c: &mut Component, name: &str, value: &str) {
    c.props.retain(|l| l.name != name);
    c.props.push(Line::new(name, value));
}

/// The message for one intent: a request carries the whole object (series and exceptions) without alarms; a cancel carries the
/// event as cancelled, to the one attendee it is for.
pub fn build(cal: &Calendar, i: &Intent, now_stamp: &str) -> Calendar {
    let mut items: Vec<Component> = Vec::new();
    for c in cal.items() {
        let mut c = c.clone();
        c.children.retain(|x| x.name != "VALARM");
        // private extensions (a person an event is merely linked to, ...) never leave: an invitee must not learn who else is linked
        c.props.retain(|l| !l.name.starts_with("X-ERI-"));
        set(&mut c, "DTSTAMP", now_stamp);
        match i.method {
            Method::Cancel => {
                set(&mut c, "STATUS", "CANCELLED");
                set(&mut c, "SEQUENCE", &i.sequence.to_string());
                c.props.retain(|l| {
                    l.name != "ATTENDEE" || addr_of(l).as_deref() == Some(i.attendee.as_str())
                });
            }
            _ => {
                if c.prop("SEQUENCE").is_none() {
                    set(&mut c, "SEQUENCE", &i.sequence.to_string());
                }
            }
        }
        items.push(c);
    }
    with_method(cal, i.method, items)
}

/// An attendee's answer (`ACCEPTED`, `DECLINED`, `TENTATIVE`) to a request.
pub fn reply(request: &Calendar, attendee: &str, partstat: &str, now_stamp: &str) -> Calendar {
    let mut items = Vec::new();
    for c in request.items() {
        let mut r = Component {
            name: c.name.clone(),
            props: vec![],
            children: vec![],
        };
        for k in [
            "UID",
            "RECURRENCE-ID",
            "SEQUENCE",
            "ORGANIZER",
            "DTSTART",
            "SUMMARY",
        ] {
            if let Some(l) = c.prop(k) {
                r.props.push(l.clone());
            }
        }
        r.props.push(Line::new("DTSTAMP", now_stamp));
        let mut a = Line::new("ATTENDEE", &format!("mailto:{attendee}"));
        a.params
            .push(("PARTSTAT".into(), vec![partstat.to_ascii_uppercase()]));
        r.props.push(a);
        items.push(r);
    }
    with_method(request, Method::Reply, items)
}

/// What arrived.
#[derive(Debug, Clone)]
pub struct Message {
    pub method: String,
    pub cal: Calendar,
}

pub fn parse(bytes: &[u8]) -> Result<Message, Error> {
    let cal = parse_message(bytes, &Limits::OBJECT)?;
    let method = cal
        .root
        .prop("METHOD")
        .map(|l| l.value.trim().to_ascii_uppercase())
        .ok_or(Error::BadLine)?;
    Ok(Message { method, cal })
}

/// Record an attendee's answer on the organizer's own object: the `PARTSTAT` of that attendee. Only when the answer names the
/// address the mail layer verified as its sender (an answer "from" somebody else changes nothing). Applying it sends nothing.
pub fn apply_reply(stored: &Calendar, reply: &Calendar, verified_sender: &str) -> Option<Calendar> {
    let sender = verified_sender.trim().to_ascii_lowercase();
    let answers: Vec<(String, String)> = attendees(reply)
        .into_iter()
        .map(|a| (a.addr, a.partstat))
        .collect();
    let (addr, partstat) = answers.into_iter().find(|(a, _)| *a == sender)?;
    if partstat.is_empty() {
        return None;
    }
    let mut out = stored.clone();
    let mut changed = false;
    for c in out
        .root
        .children
        .iter_mut()
        .filter(|c| c.name != "VTIMEZONE")
    {
        for l in c.props.iter_mut().filter(|l| l.name == "ATTENDEE") {
            if addr_of(l).as_deref() == Some(addr.as_str()) {
                l.params.retain(|(n, _)| n != "PARTSTAT" && n != "RSVP");
                l.params.push(("PARTSTAT".into(), vec![partstat.clone()]));
                changed = true;
            }
        }
    }
    changed.then_some(out)
}

pub fn sequence(cal: &Calendar) -> i64 {
    max_sequence(cal)
}
