// SPDX-License-Identifier: MPL-2.0
//! Guests and linked people of an event, as `/v1/calendar` writes and prints them (docs/dev/eri-pim-contract.md, 3.2).
//!
//! * **A guest is data until a person says otherwise.** `attendees: [{email, name?}]` writes `ATTENDEE` lines. Without
//!   `send_invitations: true` every NEW guest is written *held*: `SCHEDULE-AGENT=CLIENT` (RFC 6638: the server does not message them,
//!   which is also how the scheduling gate reads it) plus the private `X-ERI-HELD=TRUE`, so that a later write with the flag can tell
//!   which guests were never told. With the flag the held guests are released and the gate decides, as it always did.
//! * **A linked person is not a guest.** `linked_people: [{id, name?}]` writes `X-ERI-LINKED-PERSON:urn:eri:person:<card uid>`: not an
//!   address, never an `ATTENDEE`, never a message. The name of a request is ignored; the person is looked up by id.
//! * Every value that reaches a line is checked here: an address or a name with a line break, a `;`, `:`, `,`, `"` or `\` could forge a
//!   parameter or a second `ATTENDEE`, so it is refused (`422 calendar.bad_attendee`), never repaired.

use eri_pim_core::content::{Line, unescape_text};
use eri_pim_core::ical::Component;
use eri_pim_sched::intent::addr_of;
use serde_json::{Map, Value, json};

pub const MAX_GUESTS: usize = 200;
pub const MAX_LINKED: usize = 100;
pub const HELD: &str = "X-ERI-HELD";
const LINKED: &str = "X-ERI-LINKED-PERSON";
const LINKED_PREFIX: &str = "urn:eri:person:";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Guest {
    pub email: String,
    pub name: String,
}

pub type Bad = (&'static str, &'static str);

fn email_ok(e: &str) -> bool {
    let Some((l, d)) = e.split_once('@') else {
        return false;
    };
    e.len() <= 254
        && !l.is_empty()
        && l.len() <= 64
        && d.contains('.')
        && !d.contains('@')
        && !d.starts_with('.')
        && !d.ends_with('.')
        && e.chars().all(|c| {
            c.is_ascii_graphic()
                && !matches!(
                    c,
                    ';' | ':' | ',' | '"' | '\\' | '<' | '>' | '(' | ')' | '[' | ']'
                )
        })
}

fn name_ok(n: &str) -> bool {
    n.chars().count() <= 120
        && !n
            .chars()
            .any(|c| c.is_control() || matches!(c, '"' | '\\' | ';' | ':' | ','))
}

/// `Ok(None)`: the request does not mention guests. `Ok(Some(list))`: this is the whole list (empty clears it).
pub fn guests_of(m: &Map<String, Value>) -> Result<Option<Vec<Guest>>, Bad> {
    let bad = (
        "calendar.bad_attendee",
        "each attendee needs a plain e-mail address and, optionally, a plain name",
    );
    let Some(v) = m.get("attendees") else {
        return Ok(None);
    };
    if v.is_null() {
        return Ok(None);
    }
    let Some(a) = v.as_array() else {
        return Err(("calendar.bad_attendee", "attendees must be a list"));
    };
    if a.len() > MAX_GUESTS {
        return Err(("calendar.too_many_attendees", "too many attendees"));
    }
    let mut out: Vec<Guest> = Vec::new();
    for x in a {
        let Some(o) = x.as_object() else {
            return Err(bad);
        };
        let email = o
            .get("email")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_ascii_lowercase();
        let name = o
            .get("name")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string();
        if !email_ok(&email) || !name_ok(&name) {
            return Err(bad);
        }
        if !out.iter().any(|g| g.email == email) {
            out.push(Guest { email, name });
        }
    }
    Ok(Some(out))
}

/// The person ids of `linked_people`. `Ok(None)`: not mentioned.
pub fn linked_ids_of(m: &Map<String, Value>) -> Result<Option<Vec<i64>>, Bad> {
    let Some(v) = m.get("linked_people") else {
        return Ok(None);
    };
    if v.is_null() {
        return Ok(None);
    }
    let Some(a) = v.as_array() else {
        return Err(("calendar.bad_linked_person", "linked_people must be a list"));
    };
    if a.len() > MAX_LINKED {
        return Err(("calendar.bad_linked_person", "too many linked people"));
    }
    let mut out: Vec<i64> = Vec::new();
    for x in a {
        let Some(id) = x.get("id").and_then(Value::as_i64) else {
            return Err((
                "calendar.bad_linked_person",
                "each linked person needs the id of a contact",
            ));
        };
        if !out.contains(&id) {
            out.push(id);
        }
    }
    Ok(Some(out))
}

/// `organizer`: the address invitations are sent FROM (the scheduling gate only sends for an organizer hosted here). Absent: unchanged.
pub fn organizer_of(m: &Map<String, Value>) -> Result<Option<String>, Bad> {
    match m.get("organizer") {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(e)) => {
            let e = e.trim().to_ascii_lowercase();
            if email_ok(&e) {
                Ok(Some(e))
            } else {
                Err((
                    "calendar.bad_organizer",
                    "organizer must be a plain e-mail address",
                ))
            }
        }
        Some(_) => Err((
            "calendar.bad_organizer",
            "organizer must be a plain e-mail address",
        )),
    }
}

pub fn set_organizer(c: &mut Component, email: &str) {
    c.props.retain(|l| l.name != "ORGANIZER");
    c.props
        .push(Line::new("ORGANIZER", &format!("mailto:{email}")));
}

/// `send_invitations`: absent is false; anything but a boolean is refused.
pub fn send_of(m: &Map<String, Value>) -> Result<Option<bool>, Bad> {
    match m.get("send_invitations") {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Bool(b)) => Ok(Some(*b)),
        Some(_) => Err((
            "calendar.bad_send_invitations",
            "send_invitations must be true or false",
        )),
    }
}

fn is_held(l: &Line) -> bool {
    l.has_param_value(HELD, "TRUE")
}

fn guest_line(g: &Guest, held: bool) -> Line {
    let mut l = Line::new("ATTENDEE", &format!("mailto:{}", g.email));
    if !g.name.is_empty() {
        l.params
            .push(("CN".into(), vec![format!("\"{}\"", g.name)]));
    }
    l.params
        .push(("PARTSTAT".into(), vec!["NEEDS-ACTION".into()]));
    l.params.push(("RSVP".into(), vec!["TRUE".into()]));
    if held {
        l.params
            .push(("SCHEDULE-AGENT".into(), vec!["CLIENT".into()]));
        l.params.push((HELD.into(), vec!["TRUE".into()]));
    }
    l
}

/// Make the master's guests exactly `guests`: a guest that stays keeps its line (answer, parameters); a new one is held unless `send`.
pub fn apply_guests(c: &mut Component, guests: &[Guest], send: bool) {
    let old: Vec<Line> = c
        .props
        .iter()
        .filter(|l| l.name == "ATTENDEE")
        .cloned()
        .collect();
    c.props.retain(|l| l.name != "ATTENDEE");
    for g in guests {
        match old
            .iter()
            .find(|l| addr_of(l).as_deref() == Some(g.email.as_str()))
        {
            Some(l) => c.props.push(l.clone()),
            None => c.props.push(guest_line(g, !send)),
        }
    }
}

/// The guests that were written held become ordinary ones: the next write of the object may invite them (once).
pub fn release_held(c: &mut Component) {
    for l in c
        .props
        .iter_mut()
        .filter(|l| l.name == "ATTENDEE" && is_held(l))
    {
        l.params.retain(|(n, _)| {
            !n.eq_ignore_ascii_case(HELD) && !n.eq_ignore_ascii_case("SCHEDULE-AGENT")
        });
    }
}

pub fn held_count(c: &Component) -> usize {
    c.props
        .iter()
        .filter(|l| l.name == "ATTENDEE" && is_held(l))
        .count()
}

/// The guests as the routes print them. `held`: written but not invited yet.
pub fn guests_json(c: &Component) -> Vec<Value> {
    c.props
        .iter()
        .filter(|l| l.name == "ATTENDEE")
        .filter_map(|l| {
            let email = addr_of(l)?;
            Some(
                json!({"email": email, "name": l.param("CN").unwrap_or_default(),
                        "status": l.param("PARTSTAT").unwrap_or_default().to_ascii_lowercase(),
                        "held": is_held(l)}),
            )
        })
        .collect()
}

/// Card uids named by `X-ERI-LINKED-PERSON` on a component.
pub fn linked_uids(c: &Component) -> Vec<String> {
    let mut v: Vec<String> = Vec::new();
    for l in c.props.iter().filter(|l| l.name == LINKED) {
        if let Some(u) = l
            .value
            .trim()
            .strip_prefix(LINKED_PREFIX)
            .filter(|u| !u.is_empty())
            && !v.iter().any(|x| x == u)
        {
            v.push(unescape_text(u));
        }
    }
    v
}

pub fn set_linked(c: &mut Component, card_uids: &[String]) {
    c.props.retain(|l| l.name != LINKED);
    for u in card_uids {
        c.props
            .push(Line::new(LINKED, &format!("{LINKED_PREFIX}{u}")));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn m(v: Value) -> Map<String, Value> {
        v.as_object().unwrap().clone()
    }

    #[test]
    fn addresses_and_names_that_could_forge_a_line_are_refused() {
        for bad in [
            json!({"attendees": [{"email": "a@b.example\r\nATTENDEE:mailto:x@y.example"}]}),
            json!({"attendees": [{"email": "a@b.example", "name": "Eve\";SCHEDULE-AGENT=SERVER"}]}),
            json!({"attendees": [{"email": "a;b@c.example"}]}),
            json!({"attendees": [{"email": "no-at-sign"}]}),
            json!({"attendees": [{"email": "a@b.example", "name": "x\ny"}]}),
            json!({"attendees": "a@b.example"}),
        ] {
            assert!(guests_of(&m(bad.clone())).is_err(), "{bad}");
        }
        let ok = guests_of(&m(json!({"attendees": [{"email": " Ada@Kestrel.Example ", "name": "Ada"}, {"email": "ada@kestrel.example"}]}))).unwrap().unwrap();
        assert_eq!(
            ok,
            vec![Guest {
                email: "ada@kestrel.example".into(),
                name: "Ada".into()
            }]
        );
        assert_eq!(guests_of(&m(json!({}))).unwrap(), None);
        assert_eq!(
            guests_of(&m(json!({"attendees": []}))).unwrap(),
            Some(vec![])
        );
    }

    #[test]
    fn a_new_guest_is_held_and_a_released_one_is_not() {
        let mut c = Component {
            name: "VEVENT".into(),
            props: vec![],
            children: vec![],
        };
        let g = vec![Guest {
            email: "ada@kestrel.example".into(),
            name: "Ada".into(),
        }];
        apply_guests(&mut c, &g, false);
        assert_eq!(held_count(&c), 1);
        let held = c.props.iter().find(|l| l.name == "ATTENDEE").unwrap();
        assert!(held.has_param_value("SCHEDULE-AGENT", "CLIENT"));
        release_held(&mut c);
        assert_eq!(held_count(&c), 0);
        assert!(
            c.props
                .iter()
                .find(|l| l.name == "ATTENDEE")
                .unwrap()
                .param("SCHEDULE-AGENT")
                .is_none()
        );
        // a guest that stays keeps its line, a removed one goes
        apply_guests(&mut c, &g, false);
        assert_eq!(held_count(&c), 0);
        apply_guests(&mut c, &[], false);
        assert!(guests_json(&c).is_empty());
    }
}
