// SPDX-License-Identifier: MPL-2.0
//! What a change of an event means for its attendees.
//!
//! The rules are deliberately narrow, because the cost of a wrong message is an e-mail to a real person:
//! - a new event invites every attendee; a deleted or cancelled one cancels for every attendee;
//! - an added attendee is invited, a removed one is cancelled;
//! - a change of what an attendee plans around (time, recurrence, place, status, title) updates the attendees who stay;
//! - anything else (a description, an alarm, a colour, the same bytes again) implies nothing.
//!
//! An attendee marked `SCHEDULE-AGENT=CLIENT` (RFC 6638 7.1) or `NONE` is never messaged by the server, and neither is the
//! organizer. Every intent carries an idempotency key: the same intention is never carried out twice.

use eri_pim_core::content::Line;
use eri_pim_core::ical::{Calendar, Component};
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Method {
    Request,
    Cancel,
    Reply,
    Counter,
}

impl Method {
    pub fn as_str(self) -> &'static str {
        match self {
            Method::Request => "REQUEST",
            Method::Cancel => "CANCEL",
            Method::Reply => "REPLY",
            Method::Counter => "COUNTER",
        }
    }
}

/// One message to one attendee.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Intent {
    pub method: Method,
    pub uid: String,
    /// empty: the whole object (the series and its exceptions travel together)
    pub recurrence_id: String,
    /// the lowercase address, without `mailto:`
    pub attendee: String,
    pub sequence: i64,
    /// a hash of what the attendee plans around, at the time of the message
    pub state_hash: String,
}

impl Intent {
    /// The idempotency key. Same person, calendar, event, attendee, kind of message, sequence and state: same key.
    pub fn key(&self, person: &str, calendar_id: i64) -> String {
        let mut h = Sha256::new();
        for part in [
            "eri-pim-sched-v1",
            person,
            &calendar_id.to_string(),
            &self.uid,
            &self.recurrence_id,
            &self.attendee,
            self.method.as_str(),
            &self.sequence.to_string(),
            &self.state_hash,
        ] {
            h.update(part.as_bytes());
            h.update([0]);
        }
        h.finalize().iter().map(|b| format!("{b:02x}")).collect()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Att {
    pub addr: String,
    /// `SCHEDULE-AGENT` is `CLIENT` or `NONE`: the server leaves this attendee alone
    pub client_agent: bool,
    pub partstat: String,
}

/// `mailto:A@B.example` to `a@b.example`; anything that is not a mail address is not an attendee we can reach.
pub fn addr_of(l: &Line) -> Option<String> {
    let v = l.value.trim();
    let (scheme, rest) = v.split_once(':')?;
    if !scheme.eq_ignore_ascii_case("mailto") {
        return None;
    }
    let a = rest.trim().to_ascii_lowercase();
    (a.contains('@') && !a.contains(char::is_whitespace)).then_some(a)
}

fn master<'a>(cal: &'a Calendar) -> Option<&'a Component> {
    let items = cal.items();
    items
        .iter()
        .copied()
        .find(|c| c.prop("RECURRENCE-ID").is_none())
        .or_else(|| items.first().copied())
}

pub fn organizer(cal: &Calendar) -> Option<String> {
    cal.items()
        .iter()
        .find_map(|c| c.prop("ORGANIZER").and_then(addr_of))
}

/// The attendees of the object (the master's, then any an exception adds), once each.
pub fn attendees(cal: &Calendar) -> Vec<Att> {
    let mut out: Vec<Att> = Vec::new();
    let mut items = cal.items();
    if let Some(m) = master(cal) {
        items.retain(|c| !std::ptr::eq(*c, m));
        items.insert(0, m);
    }
    for c in items {
        for l in c.props.iter().filter(|l| l.name == "ATTENDEE") {
            let Some(addr) = addr_of(l) else { continue };
            if out.iter().any(|a| a.addr == addr) {
                continue;
            }
            let agent = l
                .param("SCHEDULE-AGENT")
                .unwrap_or_default()
                .to_ascii_uppercase();
            out.push(Att {
                addr,
                client_agent: agent == "CLIENT" || agent == "NONE",
                partstat: l.param("PARTSTAT").unwrap_or_default().to_ascii_uppercase(),
            });
        }
    }
    out
}

pub fn max_sequence(cal: &Calendar) -> i64 {
    cal.items()
        .iter()
        .filter_map(|c| {
            c.prop("SEQUENCE")
                .and_then(|l| l.value.trim().parse::<i64>().ok())
        })
        .max()
        .unwrap_or(0)
}

pub fn is_cancelled(cal: &Calendar) -> bool {
    master(cal)
        .and_then(|m| m.prop("STATUS"))
        .is_some_and(|l| l.value.trim().eq_ignore_ascii_case("CANCELLED"))
}

/// What an attendee plans around. A change here is a reason to write to them; nothing else is.
const RELEVANT: &[&str] = &[
    "DTSTART",
    "DTEND",
    "DURATION",
    "DUE",
    "RRULE",
    "RDATE",
    "EXDATE",
    "LOCATION",
    "STATUS",
    "SUMMARY",
    "RECURRENCE-ID",
];

/// A hash of the relevant properties of every component (exceptions included, in a fixed order), without the attendee list.
pub fn state_hash(cal: &Calendar) -> String {
    let mut rows: Vec<String> = Vec::new();
    for c in cal.items() {
        let mut parts: Vec<String> = c
            .props
            .iter()
            .filter(|l| RELEVANT.contains(&l.name.as_str()))
            .map(|l| {
                let mut ps: Vec<String> = l
                    .params
                    .iter()
                    .map(|(n, v)| format!("{n}={}", v.join(",")))
                    .collect();
                ps.sort();
                format!("{};{};{}", l.name, ps.join(";"), l.value.trim())
            })
            .collect();
        parts.sort();
        rows.push(parts.join("\n"));
    }
    rows.sort();
    let mut h = Sha256::new();
    h.update(rows.join("\n--\n").as_bytes());
    h.finalize().iter().map(|b| format!("{b:02x}")).collect()
}

/// The messages a change implies. `old` is the stored object (None: a new one), `new` the object after the write (None: deleted).
pub fn plan(old: Option<&Calendar>, new: Option<&Calendar>) -> Vec<Intent> {
    let uid_of = |c: &Calendar| {
        master(c)
            .and_then(|m| m.prop("UID"))
            .map(|l| l.value.trim().to_string())
            .unwrap_or_default()
    };
    let reachable = |c: &Calendar| -> Vec<Att> {
        let org = organizer(c);
        attendees(c)
            .into_iter()
            .filter(|a| !a.client_agent && Some(&a.addr) != org.as_ref())
            .collect()
    };
    let mk = |method: Method, cal: &Calendar, addr: &str, seq: i64| Intent {
        method,
        uid: uid_of(cal),
        recurrence_id: String::new(),
        attendee: addr.to_string(),
        sequence: seq,
        state_hash: state_hash(cal),
    };
    let mut out = Vec::new();
    match (old, new) {
        (None, None) => {}
        (None, Some(n)) => {
            if !is_cancelled(n) {
                for a in reachable(n) {
                    out.push(mk(Method::Request, n, &a.addr, max_sequence(n)));
                }
            }
        }
        (Some(o), None) => {
            if !is_cancelled(o) {
                for a in reachable(o) {
                    out.push(mk(Method::Cancel, o, &a.addr, max_sequence(o) + 1));
                }
            }
        }
        (Some(o), Some(n)) => {
            let (ro, rn) = (reachable(o), reachable(n));
            if is_cancelled(n) {
                if !is_cancelled(o) {
                    for a in &rn {
                        out.push(mk(
                            Method::Cancel,
                            n,
                            &a.addr,
                            max_sequence(n).max(max_sequence(o) + 1),
                        ));
                    }
                }
                return out;
            }
            let was: BTreeSet<&str> = ro.iter().map(|a| a.addr.as_str()).collect();
            let is: BTreeSet<&str> = rn.iter().map(|a| a.addr.as_str()).collect();
            let changed = state_hash(o) != state_hash(n) || is_cancelled(o);
            for a in &rn {
                if !was.contains(a.addr.as_str()) || changed {
                    out.push(mk(Method::Request, n, &a.addr, max_sequence(n)));
                }
            }
            for a in &ro {
                if !is.contains(a.addr.as_str()) {
                    out.push(mk(Method::Cancel, o, &a.addr, max_sequence(o) + 1));
                }
            }
        }
    }
    out.sort_by(|a, b| (&a.attendee, a.method).cmp(&(&b.attendee, b.method)));
    out
}
