// SPDX-License-Identifier: MPL-2.0
//! Birthdays and special dates of the contacts as a read-only calendar (docs/dev/eri-pim-special-dates.md).
//!
//! [`derive`] is pure: people and their dates in, calendar objects out, byte for byte the same for the same input (a fixed
//! `DTSTAMP`, no clock, no randomness), so an ETag only changes when a date or a name does. [`reconcile`] is the one function
//! that writes them, into a read-only collection.
//!
//! What an object is, always:
//!
//! * an **all-day** `VEVENT`, yearly (`RRULE:FREQ=YEARLY`) unless it is a one-off special date;
//! * with a **stable UID** made of a kind and a database id (`birthday-12`, `anniversary-12`, `special-7`), never of a name;
//! * **transparent**, and marked `X-ERI-NO-SCHEDULING:TRUE`: a derived event is a fact about a contact, never a meeting;
//! * **without** any attendee or organiser line and without a scheduling method line: nobody is ever invited to a birthday.

mod due;
mod reconcile;

pub use due::{DUE_DISPLAY_NAME, DUE_SLUG, DueTask, derive_due};
pub use reconcile::{Stats, purge, purge_due, reconcile, reconcile_due};

use chrono::{Datelike, NaiveDate};
use eri_pim_core::content::{Line, escape_text, write_line};
use eri_pim_core::vcard;

/// The calendar's slug (reserved: a person cannot make a collection of their own with it).
pub const SLUG: &str = eri_pim_core::mirror::DERIVED_CALENDAR_SLUG;
pub const DISPLAY_NAME: &str = "Birthdays and special dates";
/// A person carrying this tag has none of their dates in the calendar.
pub const HIDE_TAG: &str = "hide-dates";
/// Year given to a date whose year is unknown: a leap year, so 29 February exists.
pub const ANCHOR_YEAR: i32 = 2000;
const DTSTAMP: &str = "20260101T000000Z";
const MAX_TEXT: usize = 200;

/// A month and day, with the year when it is known.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Day {
    pub year: Option<i32>,
    pub month: u8,
    pub day: u8,
}

/// A special date of the Brain (`pim.special_date`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Special {
    pub id: i64,
    pub label: String,
    pub on: Day,
    pub yearly: bool,
}

/// Everything the derivation reads about one person.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PersonDates {
    pub person_id: i64,
    pub name: String,
    /// false: the person is retired or hidden (`hide-dates`): nothing of theirs is derived
    pub visible: bool,
    pub birthday: Option<Day>,
    pub anniversary: Option<Day>,
    pub specials: Vec<Special>,
}

/// One calendar object.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Derived {
    pub uid: String,
    pub href: String,
    pub raw: Vec<u8>,
}

/// The birthday and the anniversary of a card. The birthday is `BDAY`; the anniversary is `ANNIVERSARY` (vCard 4.0) or the
/// Apple `X-ABDATE` whose label is the anniversary one.
pub fn card_dates(raw: &[u8]) -> (Option<Day>, Option<Day>) {
    let Ok(card) = vcard::parse(raw) else {
        return (None, None);
    };
    let birthday = card
        .index("")
        .bday
        .map(|(year, month, day)| Day { year, month, day });
    let mut anniversary = None;
    for l in &card.lines {
        let is_anniversary = match l.name.as_str() {
            "ANNIVERSARY" => true,
            "X-ABDATE" => l.group.as_ref().is_some_and(|g| {
                card.lines.iter().any(|o| {
                    o.name == "X-ABLABEL"
                        && o.group.as_deref() == Some(g.as_str())
                        && o.value.to_ascii_lowercase().contains("anniversary")
                })
            }),
            _ => false,
        };
        if is_anniversary {
            let omit = l.params.iter().any(|(n, _)| n == "X-APPLE-OMIT-YEAR");
            anniversary = parse_day(&l.value, omit);
            if anniversary.is_some() {
                break;
            }
        }
    }
    (birthday, anniversary)
}

/// `1985-03-14`, `19850314`, `--0314`, `--03-14`; a year of 1604 with the Apple "omit year" marker is no year.
pub fn parse_day(v: &str, omit_year_marker: bool) -> Option<Day> {
    let v = v.trim();
    let date = v.split('T').next().unwrap_or(v);
    let digits: String = date.chars().filter(|c| c.is_ascii_digit()).collect();
    let (year, month, day) = if date.starts_with("--") {
        if digits.len() != 4 {
            return None;
        }
        (
            None,
            digits[0..2].parse::<u8>().ok()?,
            digits[2..4].parse::<u8>().ok()?,
        )
    } else {
        if digits.len() != 8 {
            return None;
        }
        let y: i32 = digits[0..4].parse().ok()?;
        let y = if omit_year_marker && y == 1604 {
            None
        } else {
            Some(y)
        };
        (
            y,
            digits[4..6].parse::<u8>().ok()?,
            digits[6..8].parse::<u8>().ok()?,
        )
    };
    if !(1..=12).contains(&month) || !(1..=31).contains(&day) {
        return None;
    }
    Some(Day { year, month, day })
}

const BIRTHDAY_WORDS: &[&str] = &[
    "birthday",
    "bday",
    "birth day",
    "compleanno",
    "anniversaire",
    "geburtstag",
    "cumpleanos",
    "cumpleaños",
];
const ANNIVERSARY_WORDS: &[&str] = &[
    "anniversary",
    "anniversario",
    "wedding",
    "matrimonio",
    "mariage",
    "hochzeit",
    "boda",
];

fn says(label: &str, words: &[&str]) -> bool {
    let l = label.trim().to_lowercase();
    l.is_empty() || words.iter().any(|w| l.contains(w))
}

pub(crate) fn clean(s: &str) -> String {
    let t: String = s
        .chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .collect();
    t.split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .chars()
        .take(MAX_TEXT)
        .collect()
}

/// The start of the series: the known year, else [`ANCHOR_YEAR`]; `None` when the date does not exist in that year.
fn start_of(day: Day) -> Option<NaiveDate> {
    let year = match day.year {
        Some(y) if (1600..=9998).contains(&y) => y,
        _ => ANCHOR_YEAR,
    };
    NaiveDate::from_ymd_opt(year, u32::from(day.month), u32::from(day.day))
}

pub(crate) fn ymd(d: NaiveDate) -> String {
    format!("{:04}{:02}{:02}", d.year(), d.month(), d.day())
}

fn event(uid: String, summary: &str, kind: &str, day: Day, yearly: bool) -> Option<Derived> {
    let start = start_of(day)?;
    let end = start.succ_opt()?;
    let mut s = String::new();
    let mut put = |name: &str, value: &str| write_line(&mut s, &Line::new(name, value));
    put("BEGIN", "VCALENDAR");
    put("VERSION", "2.0");
    put("PRODID", "-//ERI//PIM special dates//EN");
    put("BEGIN", "VEVENT");
    put("UID", &uid);
    put("DTSTAMP", DTSTAMP);
    let mut l = Line::new("DTSTART", &ymd(start));
    l.params.push(("VALUE".into(), vec!["DATE".into()]));
    write_line(&mut s, &l);
    let mut l = Line::new("DTEND", &ymd(end));
    l.params.push(("VALUE".into(), vec!["DATE".into()]));
    write_line(&mut s, &l);
    if yearly {
        write_line(&mut s, &Line::new("RRULE", "FREQ=YEARLY"));
    }
    write_line(&mut s, &Line::new("SUMMARY", &escape_text(summary)));
    write_line(&mut s, &Line::new("TRANSP", "TRANSPARENT"));
    write_line(&mut s, &Line::new("CATEGORIES", &escape_text(kind)));
    write_line(&mut s, &Line::new("X-ERI-DERIVED", "special-dates"));
    write_line(&mut s, &Line::new("X-ERI-NO-SCHEDULING", "TRUE"));
    write_line(&mut s, &Line::new("END", "VEVENT"));
    write_line(&mut s, &Line::new("END", "VCALENDAR"));
    Some(Derived {
        href: format!("{uid}.ics"),
        uid,
        raw: s.into_bytes(),
    })
}

/// The objects of a set of people, sorted by UID. A person who is not visible contributes nothing. A special date that only
/// repeats the card's birthday or anniversary (same month and day, and a label that says so or is empty) is not listed twice.
pub fn derive(people: &[PersonDates]) -> Vec<Derived> {
    let mut out = Vec::new();
    for p in people.iter().filter(|p| p.visible) {
        let name = clean(&p.name);
        let name = if name.is_empty() {
            "(no name)".to_string()
        } else {
            name
        };
        let md = |d: &Day| (d.month, d.day);
        if let Some(b) = p.birthday
            && let Some(e) = event(
                format!("birthday-{}", p.person_id),
                &format!("Birthday: {name}"),
                "Birthday",
                b,
                true,
            )
        {
            out.push(e);
        }
        if let Some(a) = p.anniversary
            && let Some(e) = event(
                format!("anniversary-{}", p.person_id),
                &format!("Anniversary: {name}"),
                "Anniversary",
                a,
                true,
            )
        {
            out.push(e);
        }
        for s in &p.specials {
            let repeats_birthday =
                p.birthday.is_some_and(|b| md(&b) == md(&s.on)) && says(&s.label, BIRTHDAY_WORDS);
            let repeats_anniversary = p.anniversary.is_some_and(|a| md(&a) == md(&s.on))
                && says(&s.label, ANNIVERSARY_WORDS);
            if repeats_birthday || repeats_anniversary {
                continue;
            }
            let label = clean(&s.label);
            let label = if label.is_empty() {
                "Special date".to_string()
            } else {
                label
            };
            // a one-off needs its year: without one it cannot be placed
            if !s.yearly && s.on.year.is_none() {
                continue;
            }
            if let Some(e) = event(
                format!("special-{}", s.id),
                &format!("{label}: {name}"),
                "Special date",
                s.on,
                s.yearly,
            ) {
                out.push(e);
            }
        }
    }
    out.sort_by(|a, b| a.uid.cmp(&b.uid));
    out
}
