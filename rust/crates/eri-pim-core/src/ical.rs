// SPDX-License-Identifier: MPL-2.0
//! iCalendar (RFC 5545) as CalDAV stores it (RFC 4791 §4.1): one object per resource, one UID, one component type,
//! the master plus its `RECURRENCE-ID` exceptions, `VTIMEZONE`s alongside. No `METHOD`: a stored object is never a
//! scheduling message.

use crate::content::{self, Line};
use crate::{Error, Limits};
use chrono::{DateTime, Duration, NaiveDate, NaiveDateTime, TimeZone, Utc};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Component {
    pub name: String,
    pub props: Vec<Line>,
    pub children: Vec<Component>,
}

impl Component {
    pub fn prop(&self, name: &str) -> Option<&Line> {
        self.props.iter().find(|l| l.name == name)
    }
}

/// A parsed `VCALENDAR`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Calendar {
    pub root: Component,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Event,
    Todo,
}

impl Kind {
    pub fn as_str(self) -> &'static str {
        match self {
            Kind::Event => "VEVENT",
            Kind::Todo => "VTODO",
        }
    }
}

/// The private property that links an event to a person WITHOUT inviting them (docs/dev/eri-pim-roadmap.md, "Linked people"). Its
/// value is `urn:eri:person:<uid of the person's card>`: not an address, not an `ATTENDEE`, never read by the scheduling code and never
/// put into a message.
pub const LINKED_PERSON: &str = "X-ERI-LINKED-PERSON";
pub const LINKED_PERSON_PREFIX: &str = "urn:eri:person:";

/// What the service indexes (derived from the raw bytes; rebuildable). Recurrences are NOT expanded here: when the
/// last occurrence cannot be known without expanding, `needs_expansion` says so and `last_occurrence_utc` is `None`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ObjectIndex {
    pub uid: String,
    pub kind: Kind,
    pub summary: String,
    pub dtstart_utc: Option<DateTime<Utc>>,
    pub dtend_utc: Option<DateTime<Utc>>,
    pub last_occurrence_utc: Option<DateTime<Utc>>,
    /// RRULE with neither `COUNT` nor `UNTIL`
    pub unbounded: bool,
    /// `COUNT` or `RDATE`: the end needs the expansion engine
    pub needs_expansion: bool,
    pub all_day: bool,
    pub tzid: Option<String>,
    /// a `TZID` that is not an IANA name: read as UTC for the index, the raw bytes keep the original
    pub tz_unresolved: bool,
    pub has_rrule: bool,
    pub exdates: usize,
    pub overrides: usize,
    pub attendees: usize,
    /// card uids of the people the event is linked to (not invited): `X-ERI-LINKED-PERSON`, once each, in file order
    pub linked_persons: Vec<String>,
    pub has_organizer: bool,
    pub alarms: usize,
    pub classification: String,
}

pub fn parse(bytes: &[u8]) -> Result<Calendar, Error> {
    parse_with(bytes, &Limits::OBJECT)
}

pub fn parse_with(bytes: &[u8], lim: &Limits) -> Result<Calendar, Error> {
    let cal = parse_message(bytes, lim)?;
    if cal.root.prop("METHOD").is_some() {
        return Err(Error::MethodPresent);
    }
    Ok(cal)
}

/// As [`parse_with`] but a `METHOD` is allowed: the shape of an iTIP message (RFC 5546), which is never a stored object.
pub fn parse_message(bytes: &[u8], lim: &Limits) -> Result<Calendar, Error> {
    let text = content::decode(bytes, lim)?;
    let lines = content::parse_lines(&text, lim)?;
    let mut stack: Vec<Component> = Vec::new();
    let mut done: Option<Component> = None;
    let mut count = 0usize;
    for l in lines {
        if done.is_some() {
            return Err(if l.name == "BEGIN" {
                Error::NotACalendar
            } else {
                Error::TrailingData
            });
        }
        match l.name.as_str() {
            "BEGIN" => {
                count += 1;
                if count > lim.max_components {
                    return Err(Error::TooManyComponents);
                }
                if stack.len() >= lim.max_depth {
                    return Err(Error::TooDeep);
                }
                stack.push(Component {
                    name: l.value.trim().to_ascii_uppercase(),
                    props: vec![],
                    children: vec![],
                });
            }
            "END" => {
                let c = stack.pop().ok_or(Error::NotACalendar)?;
                if c.name != l.value.trim().to_ascii_uppercase() {
                    return Err(Error::ComponentMismatch);
                }
                match stack.last_mut() {
                    Some(p) => p.children.push(c),
                    None => done = Some(c),
                }
            }
            _ => match stack.last_mut() {
                Some(c) => c.props.push(l),
                None => return Err(Error::NotACalendar),
            },
        }
    }
    let root = done.ok_or(Error::NotACalendar)?;
    if root.name != "VCALENDAR" {
        return Err(Error::NotACalendar);
    }
    if root.prop("VERSION").map(|l| l.value.trim()) != Some("2.0") {
        return Err(Error::UnsupportedVersion);
    }
    Ok(Calendar { root })
}

fn write_component(out: &mut String, c: &Component) {
    content::write_line(out, &Line::new("BEGIN", &c.name));
    for l in &c.props {
        content::write_line(out, l);
    }
    for ch in &c.children {
        write_component(out, ch);
    }
    content::write_line(out, &Line::new("END", &c.name));
}

impl Calendar {
    /// Canonical text (CRLF, folded). Tests and the combined export only: stored bytes are served as they are.
    pub fn to_string_canonical(&self) -> String {
        let mut out = String::new();
        write_component(&mut out, &self.root);
        out
    }

    /// The `VEVENT`/`VTODO` components (everything but `VTIMEZONE`).
    pub fn items(&self) -> Vec<&Component> {
        self.root
            .children
            .iter()
            .filter(|c| c.name != "VTIMEZONE")
            .collect()
    }

    pub fn index(&self) -> Result<ObjectIndex, Error> {
        let items = self.items();
        let zs = crate::vtz::Zones::of(self);
        let first = items.first().ok_or(Error::UnsupportedComponent)?;
        let kind = match first.name.as_str() {
            "VEVENT" => Kind::Event,
            "VTODO" => Kind::Todo,
            _ => return Err(Error::UnsupportedComponent),
        };
        let mut uid: Option<String> = None;
        for c in &items {
            if c.name != first.name {
                return Err(Error::MixedObject);
            }
            let u = c
                .prop("UID")
                .map(|l| content::unescape_text(l.value.trim()))
                .filter(|s| !s.is_empty())
                .ok_or(Error::MissingUid)?;
            match &uid {
                None => uid = Some(u),
                Some(p) if *p != u => return Err(Error::MixedObject),
                _ => {}
            }
        }
        let master = items
            .iter()
            .find(|c| c.prop("RECURRENCE-ID").is_none())
            .copied()
            .unwrap_or(first);
        let overrides = items
            .iter()
            .filter(|c| c.prop("RECURRENCE-ID").is_some())
            .count();

        let start_line = master.prop("DTSTART");
        let (start, all_day, tzid, unresolved) = match start_line {
            Some(l) => to_utc(l, &zs),
            None => (None, false, None, false),
        };
        let end_line = master.prop("DTEND").or_else(|| master.prop("DUE"));
        let dur = master
            .prop("DURATION")
            .and_then(|l| parse_duration(&l.value));
        let end = match (end_line, start, dur) {
            (Some(l), _, _) => to_utc(l, &zs).0,
            (None, Some(s), Some(d)) => Some(s + d),
            (None, Some(s), None) => Some(if all_day { s + Duration::days(1) } else { s }),
            _ => None,
        };
        let rrule = master.prop("RRULE");
        let has_rrule = rrule.is_some();
        let rdate = master.prop("RDATE").is_some();
        let (mut unbounded, mut needs_expansion, mut until) = (false, rdate, None);
        if let Some(r) = rrule {
            let up = r.value.to_ascii_uppercase();
            let part = |k: &str| {
                up.split(';')
                    .find_map(|p| p.strip_prefix(k).map(|v| v.to_string()))
            };
            if part("COUNT=").is_some() {
                needs_expansion = true;
            } else if let Some(u) = part("UNTIL=") {
                until = parse_value_time(&u, all_day, None, &zs).0;
                if until.is_none() {
                    needs_expansion = true;
                }
            } else {
                unbounded = true;
            }
        }
        let span = match (start, end) {
            (Some(s), Some(e)) if e >= s => e - s,
            _ => Duration::zero(),
        };
        let mut last = if unbounded || needs_expansion {
            None
        } else {
            until.map(|u| u + span).or(end)
        };
        if !unbounded && !needs_expansion {
            // exceptions can move an occurrence past the rule's end
            for c in items.iter().filter(|c| c.prop("RECURRENCE-ID").is_some()) {
                let e = c
                    .prop("DTEND")
                    .or_else(|| c.prop("DUE"))
                    .or_else(|| c.prop("DTSTART"))
                    .and_then(|l| to_utc(l, &zs).0);
                if let (Some(e), Some(cur)) = (e, last)
                    && e > cur
                {
                    last = Some(e);
                }
            }
        }
        // COUNT and RDATE: the engine says where the series ends (an unbounded rule stays unbounded)
        if needs_expansion
            && !unbounded
            && let Some(s) = start
        {
            let found = crate::recur::instances(
                self,
                s - Duration::days(2),
                s + Duration::days(366 * 150),
                chrono_tz::UTC,
                5000,
            );
            if let Ok(v) = found
                && v.len() < 5000
                && let Some(m) = v.iter().map(|i| i.end_utc).max()
            {
                last = Some(m);
                needs_expansion = false;
            }
        }
        let exdates = master
            .props
            .iter()
            .filter(|l| l.name == "EXDATE")
            .map(|l| l.value.split(',').filter(|s| !s.trim().is_empty()).count())
            .sum();
        Ok(ObjectIndex {
            uid: uid.unwrap_or_default(),
            kind,
            summary: master
                .prop("SUMMARY")
                .map(|l| content::unescape_text(&l.value))
                .unwrap_or_default(),
            dtstart_utc: start,
            dtend_utc: end,
            last_occurrence_utc: last,
            unbounded,
            needs_expansion,
            all_day,
            tzid,
            tz_unresolved: unresolved,
            has_rrule,
            exdates,
            overrides,
            linked_persons: {
                let mut v: Vec<String> = Vec::new();
                for l in items
                    .iter()
                    .flat_map(|c| c.props.iter())
                    .filter(|l| l.name == LINKED_PERSON)
                {
                    if let Some(u) = l
                        .value
                        .trim()
                        .strip_prefix(LINKED_PERSON_PREFIX)
                        .filter(|u| !u.is_empty())
                        && !v.iter().any(|x| x == u)
                    {
                        v.push(u.to_string());
                    }
                }
                v
            },
            attendees: items
                .iter()
                .map(|c| c.props.iter().filter(|l| l.name == "ATTENDEE").count())
                .sum(),
            has_organizer: items.iter().any(|c| c.prop("ORGANIZER").is_some()),
            alarms: items
                .iter()
                .map(|c| c.children.iter().filter(|x| x.name == "VALARM").count())
                .sum(),
            classification: master
                .prop("CLASS")
                .map(|l| l.value.trim().to_ascii_uppercase())
                .unwrap_or_else(|| "PUBLIC".into()),
        })
    }
}

/// (instant, all_day, TZID as written, TZID not resolvable)
fn to_utc(l: &Line, zs: &crate::vtz::Zones) -> (Option<DateTime<Utc>>, bool, Option<String>, bool) {
    let date_only =
        l.has_param_value("VALUE", "DATE") || (l.value.trim().len() == 8 && !l.value.contains('T'));
    let tzid = l.param("TZID");
    let (t, unresolved) = parse_value_time(l.value.trim(), date_only, tzid.as_deref(), zs);
    (t, date_only, tzid, unresolved)
}

/// `20261224T093000Z`, `20261224T093000` (with a TZID, or floating = read as UTC), `20261224`.
fn parse_value_time(
    v: &str,
    date_only: bool,
    tzid: Option<&str>,
    zs: &crate::vtz::Zones,
) -> (Option<DateTime<Utc>>, bool) {
    let v = v.trim();
    if date_only || (v.len() == 8 && !v.contains('T')) {
        let d = NaiveDate::parse_from_str(v, "%Y%m%d")
            .ok()
            .and_then(|d| d.and_hms_opt(0, 0, 0));
        return (d.map(|n| Utc.from_utc_datetime(&n)), false);
    }
    let zulu = v.ends_with('Z');
    let body = v.trim_end_matches('Z');
    let Some(naive) = NaiveDateTime::parse_from_str(body, "%Y%m%dT%H%M%S").ok() else {
        return (None, false);
    };
    if zulu {
        return (Some(Utc.from_utc_datetime(&naive)), false);
    }
    match tzid {
        Some(name) => match crate::recur::zone_for(name).ok_or(()) {
            // a wall time that does not exist (spring forward) or exists twice (fall back): the earlier instant
            Ok(tz) => {
                let at = tz
                    .from_local_datetime(&naive)
                    .earliest()
                    .map(|d| d.with_timezone(&Utc))
                    .or_else(|| {
                        // inside the gap: RFC 5545 §3.3.5 reads it with the offset in force BEFORE the gap
                        // (the same instant as `naive` at the old offset is `naive + 1h` at the new one)
                        tz.from_local_datetime(&(naive + Duration::hours(1)))
                            .earliest()
                            .map(|d| d.with_timezone(&Utc))
                    });
                (at, false)
            }
            Err(_) => match zs.get(name) {
                // a zone the object defines itself, in its VTIMEZONE
                Some(c) => (Some(Utc.from_utc_datetime(&c.to_utc(naive))), false),
                None => (Some(Utc.from_utc_datetime(&naive)), true),
            },
        },
        None => (Some(Utc.from_utc_datetime(&naive)), false),
    }
}

/// `P1W`, `P1DT2H30M`, `-PT15M`.
pub(crate) fn parse_duration(v: &str) -> Option<Duration> {
    let v = v.trim();
    let (neg, v) = match v.strip_prefix('-') {
        Some(r) => (true, r),
        None => (false, v.strip_prefix('+').unwrap_or(v)),
    };
    let v = v.strip_prefix('P')?;
    let mut total = Duration::zero();
    let mut num = String::new();
    let mut in_time = false;
    for c in v.chars() {
        match c {
            'T' => in_time = true,
            '0'..='9' => num.push(c),
            'W' | 'D' | 'H' | 'M' | 'S' => {
                let n: i64 = num.parse().ok()?;
                num.clear();
                let d = match (c, in_time) {
                    ('W', _) => Duration::try_weeks(n)?,
                    ('D', _) => Duration::try_days(n)?,
                    ('H', true) => Duration::try_hours(n)?,
                    ('M', true) => Duration::try_minutes(n)?,
                    ('S', true) => Duration::try_seconds(n)?,
                    _ => return None,
                };
                total = total.checked_add(&d)?;
            }
            _ => return None,
        }
    }
    if !num.is_empty() {
        return None;
    }
    Some(if neg { -total } else { total })
}
