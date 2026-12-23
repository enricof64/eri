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
}

/// A date-time as the file wrote it: a wall time and its anchor.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct When {
    pub zone: Zone,
    pub naive: NaiveDateTime,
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
            match tzid.map(|t| t.trim_matches('"')) {
                Some(t) => t.parse::<Named>().map_or(Zone::Utc, Zone::Named), // an unknown TZID is read as UTC (the bytes keep it)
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
            Zone::Utc => self.instant(local).with_timezone(&local).to_rfc3339(),
        }
    }
}

fn when_of(c: &Component, name: &str) -> Option<When> {
    let l = c.prop(name)?;
    When::parse(
        &l.value,
        l.param("TZID").as_deref(),
        l.has_param_value("VALUE", "DATE"),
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
fn span(c: &Component, local: Named) -> Option<(When, When, Duration)> {
    let start = when_of(c, "DTSTART")?;
    let end = when_of(c, "DTEND")
        .or_else(|| when_of(c, "DUE"))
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
        Zone::Utc | Zone::Date => RTz::UTC,
        Zone::Floating => RTz::Tz(local),
        Zone::Named(t) => RTz::Tz(t),
    }
}

/// The wall time of a series in the zone its rule runs in (an all-day series runs on UTC midnights: no DST).
fn anchor(w: &When, local: Named) -> Option<DateTime<RTz>> {
    let tz = rtz(w.zone, local);
    match w.zone {
        Zone::Date | Zone::Utc => tz.from_local_datetime(&w.naive).single(),
        _ => tz.from_local_datetime(&w.naive).earliest().or_else(|| {
            tz.from_local_datetime(&(w.naive + Duration::hours(1)))
                .earliest()
                .map(|d| d - Duration::hours(1))
        }),
    }
}

fn normalise_rule(rule: &str) -> String {
    // an all-day series may end with `UNTIL=20261231` (a date): the engine wants a date-time
    rule.split(';')
        .map(|p| match p.split_once('=') {
            Some(("UNTIL", v)) if v.len() == 8 => {
                format!("UNTIL={v}T235959Z")
            }
            _ => p.to_string(),
        })
        .collect::<Vec<_>>()
        .join(";")
}

fn dates_of(c: &Component, name: &str) -> Vec<When> {
    let mut out = Vec::new();
    for l in c.props.iter().filter(|l| l.name == name) {
        let tzid = l.param("TZID");
        let is_date = l.has_param_value("VALUE", "DATE");
        for v in l.value.split(',') {
            // a PERIOD (`start/end`) counts by its start
            let v = v.split('/').next().unwrap_or(v);
            if let Some(w) = When::parse(v, tzid.as_deref(), is_date) {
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
        summary: text(c, "SUMMARY"),
        location: text(c, "LOCATION"),
        description: text(c, "DESCRIPTION"),
    }
}

fn zone_tz(z: Zone, local: Named) -> Named {
    match z {
        Zone::Named(t) => t,
        Zone::Utc => chrono_tz::UTC,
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
        .filter_map(|c| when_of(c, "RECURRENCE-ID").map(|w| w.instant(local)))
        .collect();
    if let Some(m) = master
        && let Some((start, _end, len)) = span(m, local)
    {
        let rule = m.prop("RRULE");
        let rdates = dates_of(m, "RDATE");
        if rule.is_none() && rdates.is_empty() {
            let i = instance(m, &uid, start, len, local, None);
            if overlaps(i.start_utc, i.end_utc) && !replaced.contains(&i.start_utc) {
                out.push(i);
            }
        } else if let Some(a) = anchor(&start, local) {
            let mut set = RRuleSet::new(a);
            if let Some(r) = rule {
                let parsed: RRule<Unvalidated> = normalise_rule(&r.value)
                    .parse()
                    .map_err(|_| Error::BadLine)?;
                set = set.rrule(parsed.validate(a).map_err(|_| Error::BadLine)?);
            }
            for w in rdates {
                if let Some(d) = anchor(&w, local) {
                    set = set.rdate(d);
                }
            }
            for w in dates_of(m, "EXDATE") {
                if let Some(d) = anchor(&w, local) {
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
        let Some((start, _, len)) = span(c, local) else {
            continue;
        };
        let rid = when_of(c, "RECURRENCE-ID").map(|w| w.instant(local));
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

/// The busy periods (start, end) of some objects inside a window, merged: what a `free-busy-query` answers. Transparent and
/// cancelled occurrences do not count.
/// A busy period: start and end.
pub type Period = (DateTime<Utc>, DateTime<Utc>);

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
            if !i.transparent {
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
