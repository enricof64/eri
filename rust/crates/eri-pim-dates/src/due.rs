// SPDX-License-Identifier: MPL-2.0
//! The task-deadlines calendar (docs/dev/eri-pim-due-calendar.md): every open task that has a due date, as one all-day event
//! in a read-only calendar per person.
//!
//! [`derive_due`] is pure: task objects in, calendar objects out, byte for byte the same for the same input (a fixed `DTSTAMP`,
//! no clock, no randomness). A deadline event is a view of a task, never a second copy of it:
//!
//! * the task is the truth; nothing here is ever written back to a task, and the collection is read-only for every client;
//! * the event carries the task's title and its `CLASS` and nothing else (no notes, no alarm, no attendee, no location);
//! * it is `TRANSP:TRANSPARENT` and `X-ERI-NO-SCHEDULING:TRUE`: a deadline never blocks time and nobody is ever invited;
//! * its UID and file name are a hash of (list, task UID), so they do not change when the task is renamed and the same task
//!   in two lists is two events;
//! * a task that is done, cancelled, has no due date or **repeats** is not listed (a repeating task is counted, see
//!   [`Out::skipped_recurring`]): which occurrence is "the" deadline needs the clock and a rule the
//!   person has not asked for yet.

use crate::{Derived, clean, ymd};
use chrono::{NaiveDate, NaiveDateTime, TimeZone, Utc};
use eri_pim_core::content::{Line, escape_text, unescape_text, write_line};
use eri_pim_core::{etag, ical};

/// The calendar's slug (reserved: a person cannot make a collection of their own with it).
pub const DUE_SLUG: &str = eri_pim_core::mirror::DUE_CALENDAR_SLUG;
/// The default name; a deployment sets its own with `ERI_PIM_DUE_CALENDAR_NAME`.
pub const DUE_DISPLAY_NAME: &str = "Task deadlines";
const DTSTAMP: &str = "20260101T000000Z";
const MAX_TEXT: usize = 200;

/// One stored task object and the list it lives in.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DueTask {
    /// the list's identity (its database id as text): part of the event's UID
    pub list: String,
    /// the stored bytes of the task (a `VCALENDAR` with a `VTODO` and its overrides)
    pub raw: Vec<u8>,
}

/// What a derivation produced.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Out {
    pub events: Vec<Derived>,
    /// open tasks with a due date that repeat: not listed (see the module text)
    pub skipped_recurring: usize,
}

/// The due date of a task as a calendar day. A date is itself; a date-time in UTC is the day in `tz` (the person's day); a
/// floating or zoned date-time is the day as it was written (a due time of 23:30 in its own zone is that day).
fn due_day(l: &Line, tz: chrono_tz::Tz) -> Option<NaiveDate> {
    let v = l.value.trim();
    let digits: String = v.chars().take_while(char::is_ascii_digit).collect();
    if digits.len() != 8 {
        return None;
    }
    let date = NaiveDate::parse_from_str(&digits, "%Y%m%d").ok()?;
    let is_date = l.has_param_value("VALUE", "DATE") || v.len() == 8;
    if is_date || !v.ends_with(['Z', 'z']) {
        return Some(date);
    }
    let dt = NaiveDateTime::parse_from_str(&v[..v.len() - 1], "%Y%m%dT%H%M%S").ok()?;
    Some(Utc.from_utc_datetime(&dt).with_timezone(&tz).date_naive())
}

fn open_task(master: &ical::Component) -> bool {
    if master.prop("COMPLETED").is_some() {
        return false;
    }
    if let Some(s) = master.prop("STATUS")
        && matches!(
            s.value.trim().to_ascii_uppercase().as_str(),
            "COMPLETED" | "CANCELLED"
        )
    {
        return false;
    }
    !master
        .prop("PERCENT-COMPLETE")
        .is_some_and(|p| p.value.trim() == "100")
}

fn event(uid: &str, summary: &str, class: Option<&str>, day: NaiveDate) -> Option<Derived> {
    let end = day.succ_opt()?;
    let mut s = String::new();
    let mut put = |name: &str, value: &str| write_line(&mut s, &Line::new(name, value));
    put("BEGIN", "VCALENDAR");
    put("VERSION", "2.0");
    put("PRODID", "-//ERI//PIM task deadlines//EN");
    put("BEGIN", "VEVENT");
    put("UID", uid);
    put("DTSTAMP", DTSTAMP);
    let mut l = Line::new("DTSTART", &ymd(day));
    l.params.push(("VALUE".into(), vec!["DATE".into()]));
    write_line(&mut s, &l);
    let mut l = Line::new("DTEND", &ymd(end));
    l.params.push(("VALUE".into(), vec!["DATE".into()]));
    write_line(&mut s, &l);
    write_line(&mut s, &Line::new("SUMMARY", &escape_text(summary)));
    if let Some(c) = class {
        write_line(&mut s, &Line::new("CLASS", c));
    }
    write_line(&mut s, &Line::new("TRANSP", "TRANSPARENT"));
    write_line(&mut s, &Line::new("CATEGORIES", "Deadline"));
    write_line(&mut s, &Line::new("X-ERI-DERIVED", "due-dates"));
    write_line(&mut s, &Line::new("X-ERI-NO-SCHEDULING", "TRUE"));
    write_line(&mut s, &Line::new("END", "VEVENT"));
    write_line(&mut s, &Line::new("END", "VCALENDAR"));
    Some(Derived {
        href: format!("{uid}.ics"),
        uid: uid.to_string(),
        raw: s.into_bytes(),
    })
}

/// The deadline events of a set of tasks, sorted by UID. A task that cannot be read is skipped, never an error: the next pass
/// sees it again.
pub fn derive_due(tasks: &[DueTask], tz: chrono_tz::Tz) -> Out {
    let mut out = Out::default();
    for t in tasks {
        let Ok(cal) = ical::parse(&t.raw) else {
            continue;
        };
        let items = cal.items();
        let Some(master) = items
            .iter()
            .find(|c| c.name == "VTODO" && c.prop("RECURRENCE-ID").is_none())
        else {
            continue;
        };
        if !open_task(master) {
            continue;
        }
        let Some(day) = master.prop("DUE").and_then(|l| due_day(l, tz)) else {
            continue;
        };
        if master.prop("RRULE").is_some() || master.prop("RDATE").is_some() {
            out.skipped_recurring += 1;
            continue;
        }
        let Some(task_uid) = master.prop("UID").map(|l| unescape_text(l.value.trim())) else {
            continue;
        };
        let key = etag(format!("{}\u{0}{}", t.list, task_uid).as_bytes());
        let uid = format!("due-{}", &key[1..17]);
        let title = master
            .prop("SUMMARY")
            .map(|l| clean(&unescape_text(&l.value)))
            .unwrap_or_default();
        let title = if title.is_empty() {
            "(untitled task)".to_string()
        } else {
            title.chars().take(MAX_TEXT).collect()
        };
        let class = master
            .prop("CLASS")
            .map(|l| l.value.trim().to_ascii_uppercase())
            .filter(|c| c == "PRIVATE" || c == "CONFIDENTIAL");
        if let Some(e) = event(&uid, &title, class.as_deref(), day) {
            out.events.push(e);
        }
    }
    out.events.sort_by(|a, b| a.uid.cmp(&b.uid));
    out.events.dedup_by(|a, b| a.uid == b.uid);
    out
}
