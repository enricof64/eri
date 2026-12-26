// SPDX-License-Identifier: MPL-2.0
//! Recurrence: the occurrences of a calendar object inside a window, with `RRULE`, `RDATE`, `EXDATE` and `RECURRENCE-ID`
//! overrides, in the right zone (a `TZID`, UTC, a floating time read in the viewer's zone, or an all-day date).
//!
//! The rule engine is the `rrule` crate (MIT OR Apache-2.0; its tree is `chrono`, `chrono-tz`, `regex`, `log`, `thiserror`, all
//! already pinned here). What this module adds is what a calendar server needs around it: reading the properties of a
//! component into zones, wall-time recurrence across a DST change, overrides replacing generated occurrences, cancelled
//! occurrences, and free/busy. Nothing here sends anything.

use crate::Error;
use crate::ical::{Calendar, Component, parse_duration};
use crate::vtz::{Custom, Zones};
use chrono::{DateTime, Duration, NaiveDate, NaiveDateTime, TimeZone, Utc};
use chrono_tz::Tz as Named;
use rrule::{RRule, RRuleSet, Tz as RTz, Unvalidated};

/// How a date-time property is anchored.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Zone {
    /// `VALUE=DATE`: a whole day of the viewer's calendar
    Date,
    /// no zone: the wall clock of whoever reads it
    Floating,
    Utc,
    Named(Named),
    /// a zone the object defines itself in a `VTIMEZONE`
    Custom(Custom),
}

/// A date-time as the file wrote it: a wall time and its anchor.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct When {
    pub zone: Zone,
    pub naive: NaiveDateTime,
}

/// The zone a `TZID` names: an IANA name, an IANA name behind a path prefix (`/mozilla.org/20070129_1/Europe/Rome`,
/// `/softwarestudio.org/Tzfile/Europe/Rome`), or a Windows zone name (`W. Europe Standard Time`, mapped by the CLDR table). A
/// name that is none of these is not a zone this server can resolve: the caller reads it as UTC (the bytes keep the original, and
/// the index says `tz_unresolved`). Rules inside a `VTIMEZONE` are not interpreted.
pub fn zone_for(tzid: &str) -> Option<Named> {
    let t = tzid.trim().trim_matches('"').trim();
    if let Ok(z) = t.parse::<Named>() {
        return Some(z);
    }
    if t.starts_with('/') {
        let parts: Vec<&str> = t.split('/').filter(|p| !p.is_empty()).collect();
        for i in 0..parts.len() {
            if let Ok(z) = parts[i..].join("/").parse::<Named>() {
                return Some(z);
            }
        }
    }
    crate::winzones::iana_of(t).and_then(|n| n.parse::<Named>().ok())
}

/// A wall time in `tz`; one inside a DST gap is read with the offset in force before the gap (RFC 5545 3.3.5).
fn resolve(tz: Named, naive: NaiveDateTime) -> DateTime<Utc> {
    match tz.from_local_datetime(&naive).earliest() {
        Some(d) => d.with_timezone(&Utc),
        None => tz
            .from_local_datetime(&(naive + Duration::hours(1)))
            .earliest()
            .map_or_else(|| Utc.from_utc_datetime(&naive), |d| d.with_timezone(&Utc)),
    }
}

impl When {
    /// Parse the value of a property (`DTSTART`, `EXDATE` item...) with its parameters.
    pub fn parse(value: &str, tzid: Option<&str>, date_value: bool) -> Option<When> {
        When::parse_with(value, tzid, date_value, &Zones::none())
    }

    /// As [`When::parse`], with the zones the object itself defines (a `TZID` no database names is read from its `VTIMEZONE`).
    pub fn parse_with(
        value: &str,
        tzid: Option<&str>,
        date_value: bool,
        zones: &Zones,
    ) -> Option<When> {
        let v = value.trim();
        if date_value || (v.len() == 8 && !v.contains('T')) {
            let d = NaiveDate::parse_from_str(&v[..8.min(v.len())], "%Y%m%d").ok()?;
            return Some(When {
                zone: Zone::Date,
                naive: d.and_hms_opt(0, 0, 0)?,
            });
        }
        let zulu = v.ends_with('Z');
        let naive = NaiveDateTime::parse_from_str(v.trim_end_matches('Z'), "%Y%m%dT%H%M%S").ok()?;
        let zone = if zulu {
            Zone::Utc
        } else {
            match tzid {
                Some(t) => zone_for(t)
                    .map(Zone::Named)
                    .or_else(|| zones.get(t).map(Zone::Custom))
                    .unwrap_or(Zone::Utc), // an unresolvable TZID is read as UTC (the bytes keep it)
                None => Zone::Floating,
            }
        };
        Some(When { zone, naive })
    }

    /// The instant, with floating times and dates read in `local`.
    pub fn instant(&self, local: Named) -> DateTime<Utc> {
        match self.zone {
            Zone::Utc => Utc.from_utc_datetime(&self.naive),
            Zone::Named(tz) => resolve(tz, self.naive),
            Zone::Custom(c) => Utc.from_utc_datetime(&c.to_utc(self.naive)),
            Zone::Floating | Zone::Date => resolve(local, self.naive),
        }
    }

    /// ISO 8601 as the Brain's routes print it: a date for an all-day value, the event's own zone for a `TZID`, the
    /// viewer's zone for UTC, no offset for a floating time.
    pub fn iso(&self, local: Named) -> String {
        match self.zone {
            Zone::Date => self.naive.format("%Y-%m-%d").to_string(),
            Zone::Floating => self.naive.format("%Y-%m-%dT%H:%M:%S").to_string(),
            Zone::Named(tz) => self.instant(local).with_timezone(&tz).to_rfc3339(),
            Zone::Custom(c) => {
                let u = self.instant(local).naive_utc();
                chrono::FixedOffset::east_opt(c.offset_at(u) as i32)
                    .unwrap_or_else(|| chrono::FixedOffset::east_opt(0).unwrap())
                    .from_utc_datetime(&u)
                    .to_rfc3339()
            }
            Zone::Utc => self.instant(local).with_timezone(&local).to_rfc3339(),
        }
    }
}

pub fn when_of(c: &Component, name: &str, zs: &Zones) -> Option<When> {
    let l = c.prop(name)?;
    When::parse_with(
        &l.value,
        l.param("TZID").as_deref(),
        l.has_param_value("VALUE", "DATE"),
        zs,
    )
}

/// One occurrence of an object.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Instance {
    pub uid: String,
    pub start: When,
    pub end: When,
    pub start_utc: DateTime<Utc>,
    pub end_utc: DateTime<Utc>,
    pub all_day: bool,
    /// `Some(original start)` for an occurrence that a `RECURRENCE-ID` component replaced
    pub overridden_from: Option<DateTime<Utc>>,
    pub transparent: bool,
    /// `TRANSP:OPAQUE` written explicitly (the only way an all-day event counts as busy)
    pub opaque: bool,
    /// a derived event (birthdays, special dates): a fact about a contact, never busy, whatever `TRANSP` says
    pub derived: bool,
    pub summary: String,
    pub location: String,
    pub description: String,
}

fn text(c: &Component, k: &str) -> String {
    c.prop(k)
        .map(|l| crate::content::unescape_text(&l.value))
        .unwrap_or_default()
}

/// start, end and length of a component's own times
fn span(c: &Component, local: Named, zs: &Zones) -> Option<(When, When, Duration)> {
    let start = when_of(c, "DTSTART", zs)?;
    let end = when_of(c, "DTEND", zs)
        .or_else(|| when_of(c, "DUE", zs))
        .unwrap_or_else(|| {
            let dur = c.prop("DURATION").and_then(|l| parse_duration(&l.value));
            match (dur, start.zone) {
                (Some(d), _) => When {
                    zone: start.zone,
                    naive: start.naive + d,
                },
                (None, Zone::Date) => When {
                    zone: Zone::Date,
                    naive: start.naive + Duration::days(1),
                },
                (None, _) => start,
            }
        });
    let len = match (start.zone, end.zone) {
        (Zone::Date, Zone::Date) => end.naive - start.naive,
        _ => end.instant(local) - start.instant(local),
    };
    Some((start, end, len.max(Duration::zero())))
}

fn rtz(zone: Zone, local: Named) -> RTz {
    match zone {
        Zone::Utc | Zone::Date | Zone::Custom(_) => RTz::UTC,
        Zone::Floating => RTz::Tz(local),
        Zone::Named(t) => RTz::Tz(t),
    }
}

/// The wall time of a series in the zone its rule runs in (an all-day series runs on UTC midnights: no DST).
fn anchor(w: &When, local: Named) -> Option<DateTime<RTz>> {
    let tz = rtz(w.zone, local);
    match w.zone {
        Zone::Date | Zone::Utc | Zone::Custom(_) => tz.from_local_datetime(&w.naive).single(),
        _ => tz.from_local_datetime(&w.naive).earliest().or_else(|| {
            tz.from_local_datetime(&(w.naive + Duration::hours(1)))
                .earliest()
                .map(|d| d - Duration::hours(1))
        }),
    }
}

/// A rule that would make the engine walk an enormous number of steps before it reaches the window (`FREQ=SECONDLY` from 1970,
/// or any rule whose first occurrence is decades of fine steps away). Such a rule is not expanded: the object answers with its
/// first occurrence only. Real calendars never write these; a hostile device could, to stall every query that touches the object.
const MAX_STEPS_BEFORE_WINDOW: i64 = 50_000;

fn too_far(rule: &str, start: DateTime<Utc>, from: DateTime<Utc>) -> bool {
    let part = |k: &str| {
        rule.split(';')
            .find_map(|p| p.trim().strip_prefix(k).and_then(|v| v.strip_prefix('=')))
    };
    if part("COUNT")
        .and_then(|c| c.parse::<i64>().ok())
        .is_some_and(|c| c <= MAX_STEPS_BEFORE_WINDOW)
    {
        return false;
    }
    let unit: i64 = match part("FREQ").map(str::to_ascii_uppercase).as_deref() {
        Some("SECONDLY") => 1,
        Some("MINUTELY") => 60,
        Some("HOURLY") => 3600,
        Some("DAILY") => 86_400,
        Some("WEEKLY") => 7 * 86_400,
        Some("MONTHLY") => 28 * 86_400,
        _ => 365 * 86_400,
    };
    let interval = part("INTERVAL")
        .and_then(|v| v.parse::<i64>().ok())
        .unwrap_or(1)
        .clamp(1, 1_000_000);
    let mut end = from;
    if let Some(u) = part("UNTIL")
        .and_then(|v| NaiveDate::parse_from_str(v.get(..8)?, "%Y%m%d").ok())
        .and_then(|d| d.and_hms_opt(23, 59, 59))
    {
        end = end.min(Utc.from_utc_datetime(&u));
    }
    (end - start).num_seconds().max(0) / (unit * interval) > MAX_STEPS_BEFORE_WINDOW
}

fn normalise_rule(rule: &str, custom: Option<Custom>) -> String {
    // an all-day series may end with `UNTIL=20261231` (a date): the engine wants a date-time
    rule.split(';')
        .map(|p| match p.split_once('=') {
            Some(("UNTIL", v)) if v.len() == 8 => {
                format!("UNTIL={v}T235959Z")
            }
            // a series in a zone of the object's own runs on its wall clock read as UTC: an UNTIL written in UTC is moved onto that clock
            Some(("UNTIL", v)) if v.len() == 16 && v.ends_with('Z') && custom.is_some() => {
                match (
                    NaiveDateTime::parse_from_str(&v[..15], "%Y%m%dT%H%M%S"),
                    custom,
                ) {
                    (Ok(u), Some(c)) => format!("UNTIL={}Z", c.to_local(u).format("%Y%m%dT%H%M%S")),
                    _ => p.to_string(),
                }
            }
            _ => p.to_string(),
        })
        .collect::<Vec<_>>()
        .join(";")
}

fn dates_of(c: &Component, name: &str, zs: &Zones) -> Vec<When> {
    let mut out = Vec::new();
    for l in c.props.iter().filter(|l| l.name == name) {
        let tzid = l.param("TZID");
        let is_date = l.has_param_value("VALUE", "DATE");
        for v in l.value.split(',') {
            // a PERIOD (`start/end`) counts by its start
            let v = v.split('/').next().unwrap_or(v);
            if let Some(w) = When::parse_with(v, tzid.as_deref(), is_date, zs) {
                out.push(w);
            }
        }
    }
    out
}

fn instance(
    c: &Component,
    uid: &str,
    start: When,
    len: Duration,
    local: Named,
    overridden_from: Option<DateTime<Utc>>,
) -> Instance {
    let all_day = start.zone == Zone::Date;
    let end = When {
        zone: start.zone,
        naive: if all_day {
            start.naive + len
        } else if let Zone::Custom(c) = start.zone {
            c.to_local((start.instant(local) + len).naive_utc())
        } else {
            (start.instant(local) + len)
                .with_timezone(&zone_tz(start.zone, local))
                .naive_local()
        },
    };
    let s = start.instant(local);
    Instance {
        uid: uid.to_string(),
        start,
        end,
        start_utc: s,
        end_utc: if all_day { end.instant(local) } else { s + len },
        all_day,
        overridden_from,
        transparent: c
            .prop("TRANSP")
            .is_some_and(|l| l.value.trim().eq_ignore_ascii_case("TRANSPARENT")),
        opaque: c
            .prop("TRANSP")
            .is_some_and(|l| l.value.trim().eq_ignore_ascii_case("OPAQUE")),
        derived: c.prop("X-ERI-DERIVED").is_some()
            || c.prop("X-ERI-NO-SCHEDULING")
                .is_some_and(|l| l.value.trim().eq_ignore_ascii_case("TRUE")),
        summary: text(c, "SUMMARY"),
        location: text(c, "LOCATION"),
        description: text(c, "DESCRIPTION"),
    }
}

fn zone_tz(z: Zone, local: Named) -> Named {
    match z {
        Zone::Named(t) => t,
        Zone::Utc | Zone::Custom(_) => chrono_tz::UTC,
        Zone::Floating | Zone::Date => local,
    }
}

/// Every occurrence that overlaps `[from, to)`, oldest first. `limit` bounds a runaway rule (an unbounded series asked for a
/// huge window): the result is cut there, never an error.
pub fn instances(
    cal: &Calendar,
    from: DateTime<Utc>,
    to: DateTime<Utc>,
    local: Named,
    limit: usize,
) -> Result<Vec<Instance>, Error> {
    let items = cal.items();
    let zs = Zones::of(cal);
    let Some(first) = items.first() else {
        return Ok(vec![]);
    };
    let uid = text(first, "UID");
    let master = items
        .iter()
        .copied()
        .find(|c| c.prop("RECURRENCE-ID").is_none());
    let overrides: Vec<&&Component> = items
        .iter()
        .filter(|c| c.prop("RECURRENCE-ID").is_some())
        .collect();
    let mut out: Vec<Instance> = Vec::new();
    let overlaps = |s: DateTime<Utc>, e: DateTime<Utc>| {
        if e > s {
            s < to && e > from
        } else {
            s >= from && s < to
        }
    };

    let mut replaced: Vec<DateTime<Utc>> = overrides
        .iter()
        .filter_map(|c| when_of(c, "RECURRENCE-ID", &zs).map(|w| w.instant(local)))
        .collect();
    if let Some(m) = master
        && let Some((start, _end, len)) = span(m, local, &zs)
    {
        let rule = m.prop("RRULE");
        let rdates = dates_of(m, "RDATE", &zs);
        if rule.is_none() && rdates.is_empty() {
            let i = instance(m, &uid, start, len, local, None);
            if overlaps(i.start_utc, i.end_utc) && !replaced.contains(&i.start_utc) {
                out.push(i);
            }
        } else if rule.is_some_and(|r| too_far(&r.value, start.instant(local), from)) {
            // a rule that would stall the query: the first occurrence only
            let i = instance(m, &uid, start, len, local, None);
            if overlaps(i.start_utc, i.end_utc) && !replaced.contains(&i.start_utc) {
                out.push(i);
            }
        } else if let Some(a) = anchor(&start, local) {
            let mut set = RRuleSet::new(a);
            if let Some(r) = rule {
                let parsed: RRule<Unvalidated> = normalise_rule(
                    &r.value,
                    match start.zone {
                        Zone::Custom(c) => Some(c),
                        _ => None,
                    },
                )
                .parse()
                .map_err(|_| Error::BadLine)?;
                set = set.rrule(parsed.validate(a).map_err(|_| Error::BadLine)?);
            }
            // a UTC date given against a series in a zone the object defines is moved onto that zone's wall clock
            let wall = |w: When| match (start.zone, w.zone) {
                (Zone::Custom(c), Zone::Utc) => When {
                    zone: start.zone,
                    naive: c.to_local(w.naive),
                },
                _ => w,
            };
            for w in rdates {
                if let Some(d) = anchor(&wall(w), local) {
                    set = set.rdate(d);
                }
            }
            for w in dates_of(m, "EXDATE", &zs) {
                if let Some(d) = anchor(&wall(w), local) {
                    set = set.exdate(d);
                } else {
                    continue;
                }
            }
            // generate a little wider than asked and filter exactly
            let pad = len + Duration::days(2);
            let (lo, hi) = (from - pad, to + Duration::days(2));
            let tzs = a.timezone();
            let result = set
                .after(lo.with_timezone(&tzs))
                .before(hi.with_timezone(&tzs))
                .all(limit.min(60_000) as u16);
            for d in result.dates {
                let wall = When {
                    zone: start.zone,
                    naive: d.naive_local(),
                };
                let i = instance(m, &uid, wall, len, local, None);
                if overlaps(i.start_utc, i.end_utc) && !replaced.contains(&i.start_utc) {
                    out.push(i);
                }
            }
        }
    }
    for c in overrides {
        if c.prop("STATUS")
            .is_some_and(|l| l.value.trim().eq_ignore_ascii_case("CANCELLED"))
        {
            continue;
        }
        let Some((start, _, len)) = span(c, local, &zs) else {
            continue;
        };
        let rid = when_of(c, "RECURRENCE-ID", &zs).map(|w| w.instant(local));
        let i = instance(c, &uid, start, len, local, rid);
        if overlaps(i.start_utc, i.end_utc) {
            out.push(i);
        }
    }
    replaced.clear();
    out.sort_by_key(|i| (i.start_utc, i.end_utc));
    out.truncate(limit);
    Ok(out)
}

impl Instance {
    /// Does this occurrence count as busy? Transparent and derived (birthday) occurrences never do. An all-day occurrence is
    /// free unless it says `TRANSP:OPAQUE` explicitly (a holiday or a "Mario is away" banner must not block the day); a timed one
    /// is busy unless transparent.
    pub fn is_busy(&self) -> bool {
        if self.transparent || self.derived {
            return false;
        }
        !self.all_day || self.opaque
    }
}

/// A busy period: start and end.
pub type Period = (DateTime<Utc>, DateTime<Utc>);

/// The busy periods (start, end) of some objects inside a window, merged: what a `free-busy-query` answers. Transparent,
/// derived and cancelled occurrences do not count, and neither does an all-day one unless it is explicitly `TRANSP:OPAQUE`
/// (see [`Instance::is_busy`]).
pub fn busy(
    cals: &[&Calendar],
    from: DateTime<Utc>,
    to: DateTime<Utc>,
    local: Named,
) -> Result<Vec<Period>, Error> {
    let mut spans = Vec::new();
    for c in cals {
        let cancelled = c.items().first().is_some_and(|m| {
            m.prop("STATUS")
                .is_some_and(|l| l.value.trim().eq_ignore_ascii_case("CANCELLED"))
                && m.prop("RECURRENCE-ID").is_none()
        });
        if cancelled {
            continue;
        }
        for i in instances(c, from, to, local, 5000)? {
            if i.is_busy() {
                spans.push((
                    i.start_utc.max(from),
                    i.end_utc.min(to).max(i.start_utc.max(from)),
                ));
            }
        }
    }
    spans.sort();
    let mut merged: Vec<Period> = Vec::new();
    for (s, e) in spans {
        match merged.last_mut() {
            Some(l) if s <= l.1 => l.1 = l.1.max(e),
            _ => merged.push((s, e)),
        }
    }
    Ok(merged)
}
