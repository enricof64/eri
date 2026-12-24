// SPDX-License-Identifier: MPL-2.0
//! Microsoft Graph event JSON <-> iCalendar, deterministic in both directions.
//!
//! The engine's unit is one iCalendar object (a UID, its master and every `RECURRENCE-ID` override). Graph keeps the series master and
//! each exception as separate events and describes a recurrence as a pattern, not as an `RRULE`. This module renders a group of Graph
//! events as one object and turns one iCalendar component into the JSON body of one Graph event.
//!
//! * Times are read with `Prefer: outlook.timezone="UTC"`, so every `dateTime` is UTC; the zone an event was written in travels in an
//!   extended property (`eriTz`), else Graph's `originalStartTimeZone` (a Windows name, mapped).
//! * What Graph has no field for (alarms, categories, `X-` properties...) travels in the extended property `eriX`, a canonical
//!   mini-calendar, and is put back on the way in. What does not fit is dropped on the way out, never half of it.
//! * Read-only facts of Graph (the online-meeting link) are rendered as `X-GRAPH-*` lines and never written back: `isOnlineMeeting`
//!   and `onlineMeeting` are in no body, so a patch leaves them as they are.
//! * A recurrence that the pattern cannot say (an `RDATE`, an hourly rule, several weekdays in a monthly rule...) is an object that
//!   cannot be written (`recurrence_unmappable`): nothing is sent, and the object stays as it is on the remote.

use crate::google::convert::{
    When, line_string, parse_duration, quote, s, shift, stamp, text_line, zone_of,
};
use chrono::{DateTime, Datelike, Duration, NaiveDate, NaiveDateTime, TimeZone, Utc, Weekday};
use eri_pim_core::content::{self, Line};
use eri_pim_core::ical::{self, Calendar, Component};
use eri_pim_core::{Limits, vtzgen};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;

/// The namespace of the extended properties ERI keeps on an event (a GUID of its own).
const GUID: &str = "{6f1c0c8a-3d2e-4b57-9a41-52e0d3a7c9b1}";
pub(crate) const EXT_UID: &str = "eriUid";
pub(crate) const EXT_ECHO: &str = "eriEcho";
const EXT_X: &str = "eriX";
const EXT_TZ: &str = "eriTz";
/// the room for the extras (Graph keeps 32 KiB of text per extended property)
const EXTRA_MAX: usize = 24_000;

const MANAGED: &[&str] = &[
    "UID",
    "DTSTAMP",
    "CREATED",
    "LAST-MODIFIED",
    "SEQUENCE",
    "RECURRENCE-ID",
    "DTSTART",
    "DTEND",
    "DURATION",
    "RRULE",
    "RDATE",
    "EXDATE",
    "SUMMARY",
    "DESCRIPTION",
    "LOCATION",
    "STATUS",
    "TRANSP",
    "CLASS",
    "ORGANIZER",
    "ATTENDEE",
    "X-GRAPH-CONFERENCE",
    "X-GRAPH-ORIGINAL",
];

pub(crate) fn prop_id(name: &str) -> String {
    format!("String {GUID} Name {name}")
}

/// `$expand` that brings the extended properties of ERI with an event.
pub(crate) fn expand() -> String {
    let f: Vec<String> = [EXT_UID, EXT_ECHO, EXT_X, EXT_TZ]
        .iter()
        .map(|n| format!("id eq '{}'", prop_id(n)))
        .collect();
    format!("singleValueExtendedProperties($filter={})", f.join(" or "))
}

pub(crate) fn ext_of<'a>(ev: &'a Value, name: &str) -> Option<&'a str> {
    let id = prop_id(name);
    ev.get("singleValueExtendedProperties")?
        .as_array()?
        .iter()
        .find(|p| p.get("id").and_then(Value::as_str) == Some(id.as_str()))?
        .get("value")?
        .as_str()
        .filter(|v| !v.is_empty())
}

// ------------------------------------------------------------------------------------------------------------------ times

fn naive(v: &str) -> Option<NaiveDateTime> {
    NaiveDateTime::parse_from_str(v.trim_end_matches('Z'), "%Y-%m-%dT%H:%M:%S%.f").ok()
}

/// A Graph `dateTimeTimeZone` as an instant (or a date for an all-day event). `zone` is the zone to show a timed event in.
pub(crate) fn when_of(v: &Value, all_day: bool, zone: Option<&str>) -> Option<When> {
    let n = naive(v.get("dateTime")?.as_str()?)?;
    if all_day {
        return Some(When::Date(n.date()));
    }
    let label = v.get("timeZone").and_then(Value::as_str).unwrap_or("UTC");
    let utc = if label.eq_ignore_ascii_case("UTC") {
        n
    } else {
        // not asked in UTC: the wall time of that zone
        let tz = zone_of(label)?;
        tz.from_local_datetime(&n).earliest()?.naive_utc()
    };
    match zone
        .filter(|z| !z.eq_ignore_ascii_case("UTC"))
        .and_then(zone_of)
    {
        Some(tz) => Some(When::Zoned(
            Utc.from_utc_datetime(&utc).with_timezone(&tz).naive_local(),
            tz,
        )),
        None => Some(When::Utc(utc)),
    }
}

/// The zone an event is shown in: what ERI wrote, else what Graph remembers.
fn zone_label(ev: &Value) -> Option<String> {
    ext_of(ev, EXT_TZ)
        .or_else(|| s(ev, "originalStartTimeZone"))
        .map(str::to_string)
}

pub(crate) fn event_when(ev: &Value, key: &str) -> Option<When> {
    let all_day = ev.get("isAllDay").and_then(Value::as_bool) == Some(true);
    when_of(ev.get(key)?, all_day, zone_label(ev).as_deref())
}

pub(crate) fn when_to_graph(w: &When) -> Value {
    match w {
        When::Date(d) => {
            json!({"dateTime": format!("{}T00:00:00.0000000", d.format("%Y-%m-%d")), "timeZone": "UTC"})
        }
        When::Utc(n) => {
            json!({"dateTime": format!("{}.0000000", n.format("%Y-%m-%dT%H:%M:%S")), "timeZone": "UTC"})
        }
        When::Zoned(n, tz) => {
            json!({"dateTime": format!("{}.0000000", n.format("%Y-%m-%dT%H:%M:%S")), "timeZone": tz.name()})
        }
    }
}

/// `startDateTime` / `endDateTime` of a listing
pub(crate) fn query_time(t: DateTime<Utc>) -> String {
    t.format("%Y-%m-%dT%H:%M:%SZ").to_string()
}

pub(crate) fn master_start(master: &Value) -> Option<When> {
    event_when(master, "start")
}

/// The UID the engine sees for a group: the one ERI wrote, else Graph's `iCalUId`.
pub(crate) fn uid_of(master: &Value) -> Option<String> {
    ext_of(master, EXT_UID)
        .or_else(|| s(master, "iCalUId"))
        .map(str::to_string)
}

// ------------------------------------------------------------------------------------------------------------------ recurrence

const DAYS: [(&str, &str); 7] = [
    ("MO", "monday"),
    ("TU", "tuesday"),
    ("WE", "wednesday"),
    ("TH", "thursday"),
    ("FR", "friday"),
    ("SA", "saturday"),
    ("SU", "sunday"),
];

fn day_name(code: &str) -> Option<&'static str> {
    DAYS.iter().find(|(c, _)| *c == code).map(|(_, n)| *n)
}

fn day_code(name: &str) -> Option<&'static str> {
    DAYS.iter().find(|(_, n)| *n == name).map(|(c, _)| *c)
}

const INDEX: [(&str, i32); 5] = [
    ("first", 1),
    ("second", 2),
    ("third", 3),
    ("fourth", 4),
    ("last", -1),
];

fn weekday_code(d: Weekday) -> &'static str {
    DAYS[d.num_days_from_monday() as usize].0
}

fn rule_parts(v: &str) -> Option<Vec<(String, String)>> {
    v.split(';')
        .map(|p| {
            let (k, x) = p.split_once('=')?;
            Some((k.trim().to_ascii_uppercase(), x.trim().to_string()))
        })
        .collect()
}

fn part<'a>(p: &'a [(String, String)], k: &str) -> Option<&'a str> {
    p.iter().find(|(n, _)| n == k).map(|(_, v)| v.as_str())
}

/// `BYDAY=2TU` or `BYDAY=TU` + `BYSETPOS=2` as (index, weekday code)
fn nth_day(p: &[(String, String)]) -> Result<(i32, String), &'static str> {
    let by = part(p, "BYDAY").ok_or("recurrence_unmappable")?;
    if by.contains(',') {
        return Err("recurrence_unmappable");
    }
    let split = by
        .find(|c: char| c.is_ascii_alphabetic())
        .ok_or("recurrence_unmappable")?;
    let (n, code) = by.split_at(split);
    let idx: i32 = if n.is_empty() {
        part(p, "BYSETPOS")
            .and_then(|x| x.parse().ok())
            .ok_or("recurrence_unmappable")?
    } else {
        n.parse().map_err(|_| "recurrence_unmappable")?
    };
    if INDEX.iter().all(|(_, i)| *i != idx) {
        return Err("recurrence_unmappable");
    }
    Ok((idx, code.to_string()))
}

/// An `RRULE` as a Graph `patternedRecurrence`. `start` is the series' first start.
pub(crate) fn recurrence_of_rrule(rrule: &str, start: &When) -> Result<Value, &'static str> {
    let p = rule_parts(rrule).ok_or("recurrence_unmappable")?;
    // every part of the rule must be one that its frequency's pattern can say
    let allowed: &[&str] = match part(&p, "FREQ") {
        Some("DAILY") => &["FREQ", "INTERVAL", "COUNT", "UNTIL"],
        Some("WEEKLY") => &["FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "WKST"],
        Some("MONTHLY") => &[
            "FREQ",
            "INTERVAL",
            "COUNT",
            "UNTIL",
            "BYDAY",
            "BYMONTHDAY",
            "BYSETPOS",
        ],
        Some("YEARLY") => &[
            "FREQ",
            "INTERVAL",
            "COUNT",
            "UNTIL",
            "BYDAY",
            "BYMONTHDAY",
            "BYMONTH",
            "BYSETPOS",
        ],
        _ => return Err("recurrence_unmappable"),
    };
    if p.iter().any(|(k, _)| !allowed.contains(&k.as_str()))
        || (part(&p, "BYDAY").is_some() && part(&p, "BYMONTHDAY").is_some())
    {
        return Err("recurrence_unmappable");
    }
    let interval: u32 = part(&p, "INTERVAL")
        .map_or(Some(1), |v| v.parse().ok())
        .filter(|n| *n >= 1)
        .ok_or("recurrence_unmappable")?;
    let date = match start {
        When::Date(d) => *d,
        When::Utc(n) | When::Zoned(n, _) => n.date(),
    };
    let wkst = part(&p, "WKST").and_then(day_name).unwrap_or("monday");
    let pattern = match part(&p, "FREQ") {
        Some("DAILY") if part(&p, "BYDAY").is_none() => {
            json!({"type": "daily", "interval": interval})
        }
        Some("WEEKLY") => {
            let days: Vec<&str> = match part(&p, "BYDAY") {
                Some(by) => by
                    .split(',')
                    .map(day_name)
                    .collect::<Option<Vec<_>>>()
                    .ok_or("recurrence_unmappable")?,
                None => vec![day_name(weekday_code(date.weekday())).unwrap_or("monday")],
            };
            json!({"type": "weekly", "interval": interval, "daysOfWeek": days, "firstDayOfWeek": wkst})
        }
        Some("MONTHLY") if part(&p, "BYDAY").is_some() => {
            let (idx, code) = nth_day(&p)?;
            let name = INDEX.iter().find(|(_, i)| *i == idx).map(|(n, _)| *n);
            json!({"type": "relativeMonthly", "interval": interval, "daysOfWeek": [day_name(&code).ok_or("recurrence_unmappable")?], "index": name})
        }
        Some("MONTHLY") => {
            let dom: u32 = match part(&p, "BYMONTHDAY") {
                Some(v) => v.parse().map_err(|_| "recurrence_unmappable")?,
                None => date.day(),
            };
            if !(1..=31).contains(&dom) {
                return Err("recurrence_unmappable");
            }
            json!({"type": "absoluteMonthly", "interval": interval, "dayOfMonth": dom})
        }
        Some("YEARLY") if part(&p, "BYDAY").is_some() => {
            let (idx, code) = nth_day(&p)?;
            let month: u32 = part(&p, "BYMONTH")
                .and_then(|v| v.parse().ok())
                .ok_or("recurrence_unmappable")?;
            let name = INDEX.iter().find(|(_, i)| *i == idx).map(|(n, _)| *n);
            json!({"type": "relativeYearly", "interval": interval, "month": month, "daysOfWeek": [day_name(&code).ok_or("recurrence_unmappable")?], "index": name})
        }
        Some("YEARLY") => {
            let month: u32 = match part(&p, "BYMONTH") {
                Some(v) => v.parse().map_err(|_| "recurrence_unmappable")?,
                None => date.month(),
            };
            let dom: u32 = match part(&p, "BYMONTHDAY") {
                Some(v) => v.parse().map_err(|_| "recurrence_unmappable")?,
                None => date.day(),
            };
            json!({"type": "absoluteYearly", "interval": interval, "month": month, "dayOfMonth": dom})
        }
        _ => return Err("recurrence_unmappable"),
    };
    let sd = date.format("%Y-%m-%d").to_string();
    let range = match (part(&p, "COUNT"), part(&p, "UNTIL")) {
        (Some(_), Some(_)) => return Err("recurrence_unmappable"),
        (Some(c), None) => {
            let n: u32 = c.parse().map_err(|_| "recurrence_unmappable")?;
            json!({"type": "numbered", "startDate": sd, "numberOfOccurrences": n})
        }
        (None, Some(u)) => {
            let d = NaiveDate::parse_from_str(u.get(..8).ok_or("recurrence_unmappable")?, "%Y%m%d")
                .map_err(|_| "recurrence_unmappable")?;
            json!({"type": "endDate", "startDate": sd, "endDate": d.format("%Y-%m-%d").to_string()})
        }
        (None, None) => json!({"type": "noEnd", "startDate": sd}),
    };
    Ok(json!({"pattern": pattern, "range": range}))
}

/// A Graph `patternedRecurrence` as an `RRULE` line.
fn rrule_of_recurrence(rec: &Value) -> Result<Line, &'static str> {
    let pat = rec.get("pattern").ok_or("bad_recurrence")?;
    let rng = rec.get("range").ok_or("bad_recurrence")?;
    let n = |k: &str| pat.get(k).and_then(Value::as_u64);
    let interval = n("interval").unwrap_or(1).max(1);
    let days = |pat: &Value| -> Result<Vec<&'static str>, &'static str> {
        pat.get("daysOfWeek")
            .and_then(Value::as_array)
            .ok_or("bad_recurrence")?
            .iter()
            .map(|d| d.as_str().and_then(day_code).ok_or("bad_recurrence"))
            .collect()
    };
    let nth = |pat: &Value| -> Result<i32, &'static str> {
        let name = pat.get("index").and_then(Value::as_str).unwrap_or("first");
        INDEX
            .iter()
            .find(|(n, _)| *n == name)
            .map(|(_, i)| *i)
            .ok_or("bad_recurrence")
    };
    let mut r = match pat.get("type").and_then(Value::as_str) {
        Some("daily") => format!("FREQ=DAILY;INTERVAL={interval}"),
        Some("weekly") => {
            let mut x = format!(
                "FREQ=WEEKLY;INTERVAL={interval};BYDAY={}",
                days(pat)?.join(",")
            );
            if let Some(f) = pat
                .get("firstDayOfWeek")
                .and_then(Value::as_str)
                .and_then(day_code)
                .filter(|c| *c != "MO")
            {
                x.push_str(&format!(";WKST={f}"));
            }
            x
        }
        Some("absoluteMonthly") => format!(
            "FREQ=MONTHLY;INTERVAL={interval};BYMONTHDAY={}",
            n("dayOfMonth").ok_or("bad_recurrence")?
        ),
        Some("relativeMonthly") => {
            let d = days(pat)?;
            format!(
                "FREQ=MONTHLY;INTERVAL={interval};BYDAY={}{}",
                nth(pat)?,
                d.first().ok_or("bad_recurrence")?
            )
        }
        Some("absoluteYearly") => format!(
            "FREQ=YEARLY;INTERVAL={interval};BYMONTH={};BYMONTHDAY={}",
            n("month").ok_or("bad_recurrence")?,
            n("dayOfMonth").ok_or("bad_recurrence")?
        ),
        Some("relativeYearly") => {
            let d = days(pat)?;
            format!(
                "FREQ=YEARLY;INTERVAL={interval};BYMONTH={};BYDAY={}{}",
                n("month").ok_or("bad_recurrence")?,
                nth(pat)?,
                d.first().ok_or("bad_recurrence")?
            )
        }
        _ => return Err("bad_recurrence"),
    };
    match rng.get("type").and_then(Value::as_str) {
        Some("numbered") => r.push_str(&format!(
            ";COUNT={}",
            rng.get("numberOfOccurrences")
                .and_then(Value::as_u64)
                .ok_or("bad_recurrence")?
        )),
        Some("endDate") => {
            let d = rng
                .get("endDate")
                .and_then(Value::as_str)
                .and_then(|d| NaiveDate::parse_from_str(d, "%Y-%m-%d").ok())
                .ok_or("bad_recurrence")?;
            r.push_str(&format!(";UNTIL={}", d.format("%Y%m%d")));
        }
        _ => {}
    }
    // `UNTIL` of a timed series is a date here: Graph's range end is a date, and an all-day style UNTIL is read as "through that day"
    Ok(Line::new("RRULE", &r))
}

// ------------------------------------------------------------------------------------------------------------------ Graph -> iCalendar

fn partstat(status: &str) -> &'static str {
    match status {
        "accepted" | "organizer" => "ACCEPTED",
        "declined" => "DECLINED",
        "tentativelyAccepted" => "TENTATIVE",
        _ => "NEEDS-ACTION",
    }
}

fn extras_of_event(ev: &Value) -> Option<Component> {
    let text = ext_of(ev, EXT_X)?;
    let cal = ical::parse_message(text.as_bytes(), &Limits::OBJECT).ok()?;
    cal.root.children.into_iter().next()
}

/// The text of a body: plain text as it is, HTML as the text between its tags (read only: an unchanged description is never written).
fn body_text(ev: &Value) -> Option<String> {
    let b = ev.get("body")?;
    let c = b.get("content")?.as_str()?;
    let t = if b.get("contentType").and_then(Value::as_str) == Some("html") {
        let mut o = String::new();
        let mut in_tag = false;
        for ch in c.chars() {
            match ch {
                '<' => in_tag = true,
                '>' => in_tag = false,
                _ if !in_tag => o.push(ch),
                _ => {}
            }
        }
        o.replace("&nbsp;", " ")
            .replace("&amp;", "&")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&quot;", "\"")
            .trim()
            .to_string()
    } else {
        c.trim_end_matches(['\r', '\n']).to_string()
    };
    (!t.is_empty()).then_some(t)
}

pub(crate) fn is_cancelled(ev: &Value) -> bool {
    ev.get("isCancelled").and_then(Value::as_bool) == Some(true)
}

fn component(
    ev: &Value,
    uid: &str,
    rid: Option<Line>,
    exdates: &[Line],
) -> Result<Component, &'static str> {
    let mut p: Vec<Line> = vec![Line::new("UID", &content::escape_text(uid))];
    let upd = s(ev, "lastModifiedDateTime").and_then(stamp);
    p.push(Line::new(
        "DTSTAMP",
        upd.as_deref().unwrap_or("19700101T000000Z"),
    ));
    if let Some(c) = s(ev, "createdDateTime").and_then(stamp) {
        p.push(Line::new("CREATED", &c));
    }
    if let Some(u) = &upd {
        p.push(Line::new("LAST-MODIFIED", u));
    }
    if let Some(r) = rid {
        p.push(r);
    }
    let start = event_when(ev, "start").ok_or("bad_time")?;
    p.push(start.line("DTSTART"));
    if let Some(e) = event_when(ev, "end") {
        p.push(e.line("DTEND"));
    }
    if let Some(rec) = ev.get("recurrence").filter(|r| !r.is_null()) {
        p.push(rrule_of_recurrence(rec)?);
    }
    let ex: BTreeSet<String> = exdates.iter().map(line_string).collect();
    for e in ex {
        let mut ls = content::parse_lines(&e, &Limits::OBJECT).map_err(|_| "bad_recurrence")?;
        p.append(&mut ls);
    }
    text_line(&mut p, "SUMMARY", s(ev, "subject"));
    text_line(&mut p, "DESCRIPTION", body_text(ev).as_deref());
    text_line(
        &mut p,
        "LOCATION",
        ev.pointer("/location/displayName")
            .and_then(Value::as_str)
            .filter(|x| !x.is_empty()),
    );
    if is_cancelled(ev) {
        p.push(Line::new("STATUS", "CANCELLED"));
    } else if s(ev, "showAs") == Some("tentative") {
        p.push(Line::new("STATUS", "TENTATIVE"));
    }
    if s(ev, "showAs") == Some("free") {
        p.push(Line::new("TRANSP", "TRANSPARENT"));
    }
    match s(ev, "sensitivity") {
        Some("personal" | "private") => p.push(Line::new("CLASS", "PRIVATE")),
        Some("confidential") => p.push(Line::new("CLASS", "CONFIDENTIAL")),
        _ => {}
    }
    let guests = ev
        .get("attendees")
        .and_then(Value::as_array)
        .map_or(&[][..], Vec::as_slice);
    if !guests.is_empty()
        && let Some(o) = ev
            .pointer("/organizer/emailAddress/address")
            .and_then(Value::as_str)
            .filter(|e| !e.is_empty())
    {
        let mut l = Line::new("ORGANIZER", &format!("mailto:{o}"));
        if let Some(cn) = ev
            .pointer("/organizer/emailAddress/name")
            .and_then(Value::as_str)
            .filter(|n| !n.is_empty())
        {
            l.params.push(("CN".into(), vec![quote(cn)]));
        }
        p.push(l);
    }
    for g in guests {
        let Some(email) = g
            .pointer("/emailAddress/address")
            .and_then(Value::as_str)
            .filter(|e| !e.is_empty())
        else {
            continue;
        };
        let mut l = Line::new("ATTENDEE", &format!("mailto:{email}"));
        if let Some(cn) = g
            .pointer("/emailAddress/name")
            .and_then(Value::as_str)
            .filter(|n| !n.is_empty())
        {
            l.params.push(("CN".into(), vec![quote(cn)]));
        }
        l.params.push((
            "PARTSTAT".into(),
            vec![
                partstat(
                    g.pointer("/status/response")
                        .and_then(Value::as_str)
                        .unwrap_or(""),
                )
                .into(),
            ],
        ));
        match g.get("type").and_then(Value::as_str) {
            Some("optional") => l
                .params
                .push(("ROLE".into(), vec!["OPT-PARTICIPANT".into()])),
            Some("resource") => l.params.push(("CUTYPE".into(), vec!["RESOURCE".into()])),
            _ => {}
        }
        p.push(l);
    }
    if let Some(u) = ev.pointer("/onlineMeeting/joinUrl").and_then(Value::as_str) {
        p.push(Line::new("X-GRAPH-CONFERENCE", u));
    }
    let mut children = vec![];
    if let Some(x) = extras_of_event(ev) {
        p.extend(x.props);
        children = x.children;
    }
    Ok(Component {
        name: "VEVENT".into(),
        props: p,
        children,
    })
}

/// The key of an exception inside its series: the instant it replaces, in the form of the master's start.
pub(crate) fn exception_key(x: &Value, mstart: &When) -> Option<String> {
    original_start(x, mstart).map(|o| o.key())
}

/// `originalStart` of an exception (Graph says it in UTC), in the form of the master's start.
pub(crate) fn original_start(x: &Value, mstart: &When) -> Option<When> {
    let o = x.get("originalStart")?.as_str()?;
    let utc = DateTime::parse_from_rfc3339(o)
        .ok()
        .map(|d| d.with_timezone(&Utc).naive_utc())
        .or_else(|| naive(o))?;
    Some(match mstart {
        When::Date(_) => When::Date(utc.date()),
        other => When::Utc(utc).like(other),
    })
}

pub(crate) type Components = (String, Vec<(String, Component)>);

/// A group as its components, master first (key `""`), then the live exceptions by instant; `cancelled` are the instants of the series
/// that no longer have an occurrence, as `EXDATE`s of the master.
pub(crate) fn group_components(
    master: &Value,
    exceptions: &[Value],
    cancelled: &[When],
) -> Result<Components, &'static str> {
    let uid = uid_of(master).ok_or("no_uid")?;
    let mstart = master_start(master).ok_or("bad_time")?;
    let mut live: Vec<(String, Component)> = vec![];
    for x in exceptions {
        let Some(orig) = original_start(x, &mstart) else {
            continue;
        };
        if is_cancelled(x) {
            continue;
        }
        let c = component(x, &uid, Some(orig.line("RECURRENCE-ID")), &[])?;
        live.push((orig.key(), c));
    }
    live.sort_by(|a, b| a.0.cmp(&b.0));
    let ex: Vec<Line> = cancelled.iter().map(|w| w.line("EXDATE")).collect();
    let mut items = vec![(String::new(), component(master, &uid, None, &ex)?)];
    items.extend(live);
    Ok((uid, items))
}

pub(crate) fn render_group(
    master: &Value,
    exceptions: &[Value],
    cancelled: &[When],
) -> Result<Vec<u8>, &'static str> {
    let (_, items) = group_components(master, exceptions, cancelled)?;
    let mut cal = Calendar {
        root: Component {
            name: "VCALENDAR".into(),
            props: vec![
                Line::new("VERSION", "2.0"),
                Line::new("PRODID", "-//ERI//Microsoft Graph calendar sync//EN"),
            ],
            children: items.into_iter().map(|(_, c)| c).collect(),
        },
    };
    vtzgen::ensure_vtimezones(&mut cal);
    Ok(cal.to_string_canonical().into_bytes())
}

/// The series as it must be expanded to find the occurrences Graph no longer lists: in the zone its rule lives in
/// (`recurrenceTimeZone` of the range, else the zone the event was written in). An occurrence that crosses a clock change keeps its
/// wall time in that zone, so expanding in another one (UTC, because the zone's name did not resolve) would call every occurrence after
/// the change missing. `None` when the zone is not known: then nothing is called cancelled.
pub(crate) fn series_for_expansion(master: &Value) -> Option<Value> {
    let label = master
        .pointer("/recurrence/range/recurrenceTimeZone")
        .and_then(Value::as_str)
        .filter(|z| !z.is_empty())
        .map(str::to_string)
        .or_else(|| zone_label(master));
    let Some(label) = label else {
        return Some(master.clone());
    };
    if label.eq_ignore_ascii_case("UTC") {
        return Some(master.clone());
    }
    zone_of(&label)?;
    let mut m = master.clone();
    m["originalStartTimeZone"] = json!(label);
    // the zone ERI wrote must not outrank the one of the rule
    if let Some(a) = m
        .get_mut("singleValueExtendedProperties")
        .and_then(Value::as_array_mut)
    {
        let id = prop_id(EXT_TZ);
        a.retain(|p| p.get("id").and_then(Value::as_str) != Some(id.as_str()));
    }
    Some(m)
}

/// The master of a group as a calendar of its own without exception dates and overrides: what the series would be if nobody had
/// touched an occurrence. The adapter expands it to find the occurrences Graph no longer has.
pub(crate) fn bare_series(master: &Value) -> Result<Calendar, &'static str> {
    let uid = uid_of(master).ok_or("no_uid")?;
    let c = component(master, &uid, None, &[])?;
    let mut cal = Calendar {
        root: Component {
            name: "VCALENDAR".into(),
            props: vec![Line::new("VERSION", "2.0")],
            children: vec![c],
        },
    };
    vtzgen::ensure_vtimezones(&mut cal);
    Ok(cal)
}

// ------------------------------------------------------------------------------------------------------------------ iCalendar -> Graph

fn ext_value(name: &str, v: Option<&str>) -> Value {
    json!({"id": prop_id(name), "value": v.unwrap_or("")})
}

/// The JSON body of one Graph event for one component. `master` is true for the series master (or a single event): only it carries
/// `recurrence`. Nothing here names `isOnlineMeeting`, `onlineMeeting`, `reminder*`, `organizer` or any field Graph owns.
pub(crate) fn body_of(c: &Component, uid: &str, master: bool) -> Result<Value, &'static str> {
    let text = |n: &str| {
        c.prop(n)
            .map(|l| content::unescape_text(&l.value))
            .unwrap_or_default()
    };
    let start = When::from_line(c.prop("DTSTART").ok_or("bad_time")?)?;
    let end = match (c.prop("DTEND"), c.prop("DURATION")) {
        (Some(l), _) => When::from_line(l)?,
        (None, Some(d)) => shift(&start, parse_duration(&d.value).ok_or("bad_time")?),
        (None, None) => match start {
            When::Date(_) => shift(&start, Duration::days(1)),
            _ => start.clone(),
        },
    };
    let all_day = matches!(start, When::Date(_));
    let mut b = Map::new();
    b.insert("subject".into(), json!(text("SUMMARY")));
    b.insert(
        "body".into(),
        json!({"contentType": "text", "content": text("DESCRIPTION")}),
    );
    b.insert("location".into(), json!({"displayName": text("LOCATION")}));
    b.insert("isAllDay".into(), json!(all_day));
    b.insert("start".into(), when_to_graph(&start));
    b.insert("end".into(), when_to_graph(&end));
    if master {
        if c.prop("RDATE").is_some() {
            return Err("recurrence_unmappable");
        }
        let rrules: Vec<&Line> = c.props.iter().filter(|l| l.name == "RRULE").collect();
        b.insert(
            "recurrence".into(),
            match rrules.as_slice() {
                [] => Value::Null,
                [r] => recurrence_of_rrule(&r.value, &start)?,
                _ => return Err("recurrence_unmappable"),
            },
        );
    }
    let status = c
        .prop("STATUS")
        .map(|l| l.value.trim().to_ascii_uppercase());
    let transparent = c
        .prop("TRANSP")
        .is_some_and(|l| l.value.trim().eq_ignore_ascii_case("TRANSPARENT"));
    b.insert(
        "showAs".into(),
        json!(if transparent {
            "free"
        } else if status.as_deref() == Some("TENTATIVE") {
            "tentative"
        } else {
            "busy"
        }),
    );
    b.insert(
        "sensitivity".into(),
        json!(
            match c.prop("CLASS").map(|l| l.value.trim().to_ascii_uppercase()) {
                Some(x) if x == "PRIVATE" => "private",
                Some(x) if x == "CONFIDENTIAL" => "confidential",
                _ => "normal",
            }
        ),
    );
    let mut guests: Vec<Value> = vec![];
    for l in c.props.iter().filter(|l| l.name == "ATTENDEE") {
        let v = l.value.trim();
        let email = v
            .get(..7)
            .filter(|p| p.eq_ignore_ascii_case("mailto:"))
            .map(|_| &v[7..]);
        let Some(email) = email.filter(|e| !e.is_empty()) else {
            continue;
        };
        let mut addr = Map::new();
        addr.insert("address".into(), json!(email));
        if let Some(cn) = l.param("CN") {
            addr.insert("name".into(), json!(cn));
        }
        let kind = if l.has_param_value("CUTYPE", "RESOURCE") {
            "resource"
        } else if l.has_param_value("ROLE", "OPT-PARTICIPANT") {
            "optional"
        } else {
            "required"
        };
        // `status` is the guest's own answer: Graph owns it, and a write does not carry it
        guests.push(json!({"emailAddress": Value::Object(addr), "type": kind}));
    }
    guests.sort_by_key(|g| {
        g["emailAddress"]["address"]
            .as_str()
            .unwrap_or("")
            .to_ascii_lowercase()
    });
    b.insert("attendees".into(), Value::Array(guests));
    // the private properties: the UID, the zone, and the extras (all or nothing)
    let extra = extras_text(c);
    let extra = (extra.chars().count() <= EXTRA_MAX).then_some(extra);
    let tz = match &start {
        When::Zoned(_, tz) => Some(tz.name()),
        _ => None,
    };
    b.insert(
        "singleValueExtendedProperties".into(),
        Value::Array(vec![
            ext_value(EXT_UID, Some(uid)),
            ext_value(EXT_TZ, tz),
            ext_value(EXT_X, extra.as_deref().filter(|e| !e.is_empty())),
        ]),
    );
    Ok(Value::Object(b))
}

fn extras_text(c: &Component) -> String {
    let props: Vec<Line> = c
        .props
        .iter()
        .filter(|l| !MANAGED.contains(&l.name.as_str()))
        .cloned()
        .collect();
    if props.is_empty() && c.children.is_empty() {
        return String::new();
    }
    Calendar {
        root: Component {
            name: "VCALENDAR".into(),
            props: vec![Line::new("VERSION", "2.0")],
            children: vec![Component {
                name: "VEVENT".into(),
                props,
                children: c.children.clone(),
            }],
        },
    }
    .to_string_canonical()
}

/// The marker stored beside the UID: a short hash of the component text ERI wrote.
pub(crate) fn echo_marker(c: &Component) -> String {
    let text = Calendar {
        root: Component {
            name: "VCALENDAR".into(),
            props: vec![Line::new("VERSION", "2.0")],
            children: vec![c.clone()],
        },
    }
    .to_string_canonical();
    Sha256::digest(text.as_bytes())
        .iter()
        .take(8)
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// The body with the echo marker added (never part of what an event says).
pub(crate) fn stamped(mut body: Value, marker: &str) -> Value {
    if let Some(a) = body
        .get_mut("singleValueExtendedProperties")
        .and_then(Value::as_array_mut)
    {
        a.push(ext_value(EXT_ECHO, Some(marker)));
    }
    body
}

/// The fields of `new` that differ from `cur` (both bodies of `body_of`): what a PATCH sends. `null` when nothing differs. The
/// extended properties go together, and with the echo marker, whenever any field differs.
pub(crate) fn changed_fields(cur: &Value, new: &Value, marker: &str) -> Option<Value> {
    let (Some(c), Some(n)) = (cur.as_object(), new.as_object()) else {
        return None;
    };
    let mut out = Map::new();
    for (k, v) in n {
        if c.get(k) != Some(v) {
            out.insert(k.clone(), v.clone());
        }
    }
    if out.is_empty() {
        return None;
    }
    if let Some(ext) = n.get("singleValueExtendedProperties") {
        out.insert(
            "singleValueExtendedProperties".into(),
            stamped(
                json!({"singleValueExtendedProperties": ext.clone()}),
                marker,
            )["singleValueExtendedProperties"]
                .clone(),
        );
    }
    Some(Value::Object(out))
}

/// A body for a create: no `null` fields.
pub(crate) fn strip_nulls(v: &mut Value) {
    if let Value::Object(m) = v {
        m.retain(|_, x| !x.is_null());
        for x in m.values_mut() {
            strip_nulls(x);
        }
    }
}

/// A deterministic `transactionId` for a create (Graph answers a repeated one with the event it already made).
pub(crate) fn transaction_id(uid: &str) -> String {
    Sha256::digest(uid.as_bytes())
        .iter()
        .take(16)
        .map(|b| format!("{b:02x}"))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn start() -> When {
        When::Utc(
            NaiveDate::from_ymd_opt(2027, 1, 5)
                .unwrap()
                .and_hms_opt(9, 0, 0)
                .unwrap(),
        )
    }

    /// An `RRULE` goes to a pattern and comes back as the same rule (the defaults of the pattern written out).
    #[test]
    fn the_rules_graph_can_say_round_trip() {
        for (rule, back) in [
            ("FREQ=DAILY;INTERVAL=2", "FREQ=DAILY;INTERVAL=2"),
            ("FREQ=DAILY", "FREQ=DAILY;INTERVAL=1"),
            (
                "FREQ=WEEKLY;BYDAY=MO,WE;COUNT=6",
                "FREQ=WEEKLY;INTERVAL=1;BYDAY=MO,WE;COUNT=6",
            ),
            (
                "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU;WKST=SU",
                "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU;WKST=SU",
            ),
            ("FREQ=WEEKLY", "FREQ=WEEKLY;INTERVAL=1;BYDAY=TU"),
            (
                "FREQ=MONTHLY;BYMONTHDAY=15;UNTIL=20271231T000000Z",
                "FREQ=MONTHLY;INTERVAL=1;BYMONTHDAY=15;UNTIL=20271231",
            ),
            ("FREQ=MONTHLY", "FREQ=MONTHLY;INTERVAL=1;BYMONTHDAY=5"),
            (
                "FREQ=MONTHLY;BYDAY=2TU",
                "FREQ=MONTHLY;INTERVAL=1;BYDAY=2TU",
            ),
            (
                "FREQ=MONTHLY;BYDAY=FR;BYSETPOS=-1",
                "FREQ=MONTHLY;INTERVAL=1;BYDAY=-1FR",
            ),
            (
                "FREQ=YEARLY;BYMONTH=3;BYMONTHDAY=9",
                "FREQ=YEARLY;INTERVAL=1;BYMONTH=3;BYMONTHDAY=9",
            ),
            (
                "FREQ=YEARLY",
                "FREQ=YEARLY;INTERVAL=1;BYMONTH=1;BYMONTHDAY=5",
            ),
            (
                "FREQ=YEARLY;BYMONTH=11;BYDAY=4TH",
                "FREQ=YEARLY;INTERVAL=1;BYMONTH=11;BYDAY=4TH",
            ),
        ] {
            let rec = recurrence_of_rrule(rule, &start()).unwrap_or_else(|e| panic!("{rule}: {e}"));
            assert_eq!(rrule_of_recurrence(&rec).unwrap().value, back, "{rule}");
        }
    }

    #[test]
    fn the_rules_it_cannot_say_are_refused_and_never_approximated() {
        for rule in [
            "FREQ=HOURLY",
            "FREQ=MONTHLY;BYDAY=MO,TU",
            "FREQ=MONTHLY;BYDAY=TU;BYSETPOS=5",
            "FREQ=WEEKLY;BYSETPOS=1",
            "FREQ=YEARLY;BYWEEKNO=3",
            "FREQ=DAILY;COUNT=3;UNTIL=20270201",
            "FREQ=DAILY;BYDAY=MO",
            "FREQ=WEEKLY;INTERVAL=0",
            "nonsense",
        ] {
            assert_eq!(
                recurrence_of_rrule(rule, &start()),
                Err("recurrence_unmappable"),
                "{rule}"
            );
        }
    }

    #[test]
    fn the_range_says_where_a_series_starts_and_ends() {
        let r = recurrence_of_rrule("FREQ=DAILY;COUNT=3", &start()).unwrap();
        assert_eq!(
            r["range"],
            json!({"type": "numbered", "startDate": "2027-01-05", "numberOfOccurrences": 3})
        );
        let r = recurrence_of_rrule("FREQ=DAILY", &start()).unwrap();
        assert_eq!(
            r["range"],
            json!({"type": "noEnd", "startDate": "2027-01-05"})
        );
    }

    #[test]
    fn times_are_read_in_utc_and_shown_in_the_zone_they_were_written_in() {
        let v = json!({"dateTime": "2027-01-05T09:00:00.0000000", "timeZone": "UTC"});
        assert!(matches!(when_of(&v, false, None), Some(When::Utc(_))));
        let w = when_of(&v, false, Some("Europe/Paris")).unwrap();
        assert_eq!(w.line("DTSTART").value, "20270105T100000");
        let w = when_of(&v, false, Some("Romance Standard Time")).unwrap();
        assert_eq!(w.line("DTSTART").value, "20270105T100000");
        assert!(matches!(when_of(&v, true, None), Some(When::Date(_))));
    }
}
