// SPDX-License-Identifier: MPL-2.0
//! `VTIMEZONE` emission: the rules of a zone this build knows, written as a component a client can read.
//!
//! Some calendar clients refuse (or silently shift) an event whose `DTSTART;TZID=Europe/Rome` has no `VTIMEZONE` beside it: they
//! do not carry a zone database and want the rules in the message. A stored object is never rewritten (raw bytes are the truth),
//! so this is used only where ERI *writes* a calendar of its own: the iTIP message of an invitation. Pure functions, no clock.
//!
//! What is written, for the year an event falls in (`year`):
//! * a zone with one summer-time period a year that follows one rule (the n-th or last weekday of a month, the same wall time,
//!   the same offsets, in `year - 1`, `year` and `year + 1`): a `STANDARD` and a `DAYLIGHT` observance with a yearly `RRULE`;
//! * a zone without transitions: one `STANDARD` observance with the fixed offset;
//! * anything else (rules that move from year to year, more than two changes a year): one observance per change in the three
//!   years, each with its own `DTSTART` and no `RRULE`.
//!
//! It is the inverse of [`crate::vtz::read`], and the tests read every generated component back with it.

use crate::content::Line;
use crate::ical::{Calendar, Component};
use chrono::{Datelike, Duration, NaiveDate, NaiveDateTime, Offset, TimeZone, Weekday};
use chrono_tz::{OffsetName, Tz};

/// Total offset (seconds east of UTC) of `tz` at a UTC instant given as seconds since the Unix epoch.
fn offset_at(tz: Tz, utc_secs: i64) -> i64 {
    let Some(dt) = chrono::DateTime::from_timestamp(utc_secs, 0) else {
        return 0;
    };
    i64::from(
        tz.offset_from_utc_datetime(&dt.naive_utc())
            .fix()
            .local_minus_utc(),
    )
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Change {
    /// the first UTC instant with the new offset
    at: i64,
    before: i64,
    after: i64,
}

impl Change {
    fn wall_before(&self) -> NaiveDateTime {
        chrono::DateTime::from_timestamp(self.at + self.before, 0)
            .map(|d| d.naive_utc())
            .unwrap_or_default()
    }
}

/// The offset changes of `tz` during calendar year `year` (UTC), found by a daily scan and a bisection.
fn changes(tz: Tz, year: i32) -> Vec<Change> {
    let (Some(a), Some(b)) = (
        NaiveDate::from_ymd_opt(year, 1, 1),
        NaiveDate::from_ymd_opt(year + 1, 1, 1),
    ) else {
        return vec![];
    };
    let start = a
        .and_hms_opt(0, 0, 0)
        .unwrap_or_default()
        .and_utc()
        .timestamp();
    let end = b
        .and_hms_opt(0, 0, 0)
        .unwrap_or_default()
        .and_utc()
        .timestamp();
    let mut out = Vec::new();
    let mut t = start;
    let mut prev = offset_at(tz, t);
    while t < end {
        let next = (t + 86_400).min(end);
        let o = offset_at(tz, next);
        if o != prev {
            // the change is in (t, next]: first instant whose offset is not `prev`
            let (mut lo, mut hi) = (t, next);
            while hi - lo > 1 {
                let mid = lo + (hi - lo) / 2;
                if offset_at(tz, mid) == prev {
                    lo = mid;
                } else {
                    hi = mid;
                }
            }
            out.push(Change {
                at: hi,
                before: prev,
                after: offset_at(tz, hi),
            });
            prev = offset_at(tz, next);
        }
        t = next;
    }
    out
}

fn fmt_offset(secs: i64) -> String {
    let sign = if secs < 0 { '-' } else { '+' };
    let a = secs.abs();
    let (h, m, s) = (a / 3600, a % 3600 / 60, a % 60);
    if s == 0 {
        format!("{sign}{h:02}{m:02}")
    } else {
        format!("{sign}{h:02}{m:02}{s:02}")
    }
}

fn fmt_local(d: NaiveDateTime) -> String {
    d.format("%Y%m%dT%H%M%S").to_string()
}

/// The n-th (`1..=4`) or last (`-1`) `wd` of a month.
fn rule_date(year: i32, month: u32, wd: Weekday, n: i8) -> Option<NaiveDate> {
    if n > 0 {
        return NaiveDate::from_weekday_of_month_opt(year, month, wd, n as u8);
    }
    let first_next = if month == 12 {
        NaiveDate::from_ymd_opt(year + 1, 1, 1)?
    } else {
        NaiveDate::from_ymd_opt(year, month + 1, 1)?
    };
    let mut d = first_next - Duration::days(1);
    while d.weekday() != wd {
        d -= Duration::days(1);
    }
    Some(d)
}

fn byday(wd: Weekday) -> &'static str {
    match wd {
        Weekday::Mon => "MO",
        Weekday::Tue => "TU",
        Weekday::Wed => "WE",
        Weekday::Thu => "TH",
        Weekday::Fri => "FR",
        Weekday::Sat => "SA",
        Weekday::Sun => "SU",
    }
}

fn observance(c: &Change, rrule: Option<String>, name: Option<&str>) -> Component {
    let dst = c.after > c.before;
    let mut props = vec![Line::new("DTSTART", &fmt_local(c.wall_before()))];
    if let Some(r) = rrule {
        props.push(Line::new("RRULE", &r));
    }
    props.push(Line::new("TZOFFSETFROM", &fmt_offset(c.before)));
    props.push(Line::new("TZOFFSETTO", &fmt_offset(c.after)));
    if let Some(n) =
        name.filter(|n| !n.is_empty() && n.len() <= 6 && n.chars().all(|c| c.is_ascii_alphabetic()))
    {
        props.push(Line::new("TZNAME", n));
    }
    Component {
        name: if dst { "DAYLIGHT" } else { "STANDARD" }.into(),
        props,
        children: vec![],
    }
}

fn abbr(tz: Tz, c: &Change) -> String {
    chrono::DateTime::from_timestamp(c.at, 0)
        .and_then(|d| {
            tz.offset_from_utc_datetime(&d.naive_utc())
                .abbreviation()
                .map(str::to_string)
        })
        .unwrap_or_default()
}

/// A `RRULE` that reproduces `c` in `year - 1`, `year` and `year + 1`, or `None`.
fn yearly_rule(tz: Tz, c: &Change, year: i32) -> Option<String> {
    let w = c.wall_before();
    let (month, wd, day) = (w.month(), w.weekday(), w.day());
    let mut candidates = Vec::new();
    if rule_date(year, month, wd, -1).map(|d| d.day()) == Some(day) {
        candidates.push(-1i8);
    }
    candidates.push(((day - 1) / 7 + 1) as i8);
    'enc: for n in candidates {
        for y in [year - 1, year, year + 1] {
            let Some(want) = rule_date(y, month, wd, n) else {
                continue 'enc;
            };
            let found = changes(tz, y).into_iter().find(|x| {
                x.before == c.before && x.after == c.after && x.wall_before().date() == want
            });
            match found {
                Some(x) if x.wall_before().time() == w.time() => {}
                _ => continue 'enc,
            }
        }
        let by = if n == -1 {
            format!("-1{}", byday(wd))
        } else {
            format!("{n}{}", byday(wd))
        };
        return Some(format!("FREQ=YEARLY;BYMONTH={month};BYDAY={by}"));
    }
    None
}

/// The `VTIMEZONE` named `label` (the `TZID` as the event writes it) with the rules of `tz` around `year`.
pub fn generate(label: &str, tz: Tz, year: i32) -> Component {
    let mut tzc = Component {
        name: "VTIMEZONE".into(),
        props: vec![Line::new("TZID", label)],
        children: vec![],
    };
    let now = changes(tz, year);
    if now.is_empty() && changes(tz, year - 1).is_empty() && changes(tz, year + 1).is_empty() {
        let off = offset_at(
            tz,
            NaiveDate::from_ymd_opt(year, 6, 1)
                .unwrap_or_default()
                .and_hms_opt(0, 0, 0)
                .unwrap_or_default()
                .and_utc()
                .timestamp(),
        );
        let c = Change {
            at: 0,
            before: off,
            after: off,
        };
        let mut o = observance(&c, None, None);
        o.name = "STANDARD".into();
        o.props[0] = Line::new("DTSTART", "19700101T000000");
        tzc.children.push(o);
        return tzc;
    }
    let paired = now.len() == 2 && (now[0].after > now[0].before) != (now[1].after > now[1].before);
    if paired {
        let rules: Vec<Option<String>> = now.iter().map(|c| yearly_rule(tz, c, year)).collect();
        if rules.iter().all(Option::is_some) {
            for (c, r) in now.iter().zip(rules) {
                tzc.children.push(observance(c, r, Some(&abbr(tz, c))));
            }
            return tzc;
        }
    }
    let mut all: Vec<Change> = [year - 1, year, year + 1]
        .into_iter()
        .flat_map(|y| changes(tz, y))
        .collect();
    all.sort_by_key(|c| c.at);
    for c in &all {
        tzc.children.push(observance(c, None, Some(&abbr(tz, c))));
    }
    tzc
}

fn year_of(value: &str) -> Option<i32> {
    value.get(..4)?.parse().ok()
}

/// The zones an object's items use through a `TZID` parameter and does not define itself, with the first year they are used in.
/// A zone this build cannot resolve is left out (nothing is invented for it).
pub fn missing(cal: &Calendar) -> Vec<(String, Tz, i32)> {
    let defined: Vec<String> = cal
        .root
        .children
        .iter()
        .filter(|c| c.name == "VTIMEZONE")
        .filter_map(|c| {
            c.prop("TZID")
                .map(|l| l.value.trim().trim_matches('"').to_string())
        })
        .collect();
    let mut out: Vec<(String, Tz, i32)> = Vec::new();
    for item in cal.items() {
        for l in &item.props {
            let Some(tzid) = l.param("TZID") else {
                continue;
            };
            if defined.iter().any(|d| d == &tzid) {
                continue;
            }
            let Some(tz) = crate::recur::zone_for(&tzid) else {
                continue;
            };
            let Some(y) = year_of(&l.value) else { continue };
            match out.iter_mut().find(|(n, _, _)| *n == tzid) {
                Some(e) => e.2 = e.2.min(y),
                None => out.push((tzid, tz, y)),
            }
        }
    }
    out
}

/// Add a generated `VTIMEZONE` for every zone the items use and the object does not define. Already-defined zones are untouched.
/// New components go in front of the items, as clients expect.
pub fn ensure_vtimezones(cal: &mut Calendar) {
    let add: Vec<Component> = missing(cal)
        .into_iter()
        .map(|(label, tz, y)| generate(&label, tz, y))
        .collect();
    if add.is_empty() {
        return;
    }
    let at = cal
        .root
        .children
        .iter()
        .rposition(|c| c.name == "VTIMEZONE")
        .map_or(0, |i| i + 1);
    for (k, c) in add.into_iter().enumerate() {
        cal.root.children.insert(at + k, c);
    }
}
