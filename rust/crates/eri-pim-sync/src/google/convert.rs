// SPDX-License-Identifier: MPL-2.0
//! Google event JSON <-> iCalendar, deterministic in both directions.
//!
//! The engine's unit is one iCalendar object (a UID, its master and every `RECURRENCE-ID` override). Google keeps the master and each
//! exception as separate events. This module renders a group of Google events as one object and turns one iCalendar component into
//! the JSON body of one Google event.
//!
//! * What Google has a field for is mapped (summary, description, location, times, recurrence, guests, status, transparency,
//!   visibility). Rendering is a pure function of the JSON: the same group always gives the same bytes, so an echo of our own write
//!   compares equal.
//! * What Google has no field for (alarms, `X-ERI-LINKED-PERSON`, categories, url, ...) travels in `extendedProperties.private`, as a
//!   canonical mini-calendar cut into pieces, and is put back on the way in: a remote edit does not strip it from the local object.
//!   The room is bounded (`EXTRA_PIECES` of `PIECE` characters); what does not fit is dropped on the way out.
//! * Read-only facts of Google (conference links, event type) are rendered as `X-GOOGLE-*` lines and never written back. The
//!   `conferenceData` of an event is never sent, so a patch leaves it untouched.

use chrono::{DateTime, Duration, NaiveDate, NaiveDateTime, TimeZone, Utc};
use chrono_tz::Tz;
use eri_pim_core::content::{self, Line};
use eri_pim_core::ical::{self, Calendar, Component};
use eri_pim_core::{Limits, vtzgen, winzones};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;

pub(crate) const KEY_UID: &str = "eriUid";
pub(crate) const KEY_ECHO: &str = "eriEcho";
const KEY_EXTRA: &str = "eriX";
/// `extendedProperties.private` values are limited by Google (1024 characters each, 32 KiB in all)
const PIECE: usize = 900;
const EXTRA_PIECES: usize = 8;

/// Properties this module maps itself, or that are Google's own (never carried as extras).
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
    "X-GOOGLE-CONFERENCE",
    "X-GOOGLE-EVENT-TYPE",
    "X-GOOGLE-ORIGINAL",
];

// ------------------------------------------------------------------------------------------------------------------ times

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) enum When {
    Date(NaiveDate),
    Utc(NaiveDateTime),
    Zoned(NaiveDateTime, Tz),
}

pub(crate) fn zone_of(label: &str) -> Option<Tz> {
    label
        .parse::<Tz>()
        .ok()
        .or_else(|| winzones::iana_of(label).and_then(|n| n.parse::<Tz>().ok()))
}

impl When {
    pub(crate) fn from_google(v: &Value) -> Option<When> {
        if let Some(d) = v.get("date").and_then(Value::as_str) {
            return NaiveDate::parse_from_str(d, "%Y-%m-%d")
                .ok()
                .map(When::Date);
        }
        let dt = DateTime::parse_from_rfc3339(v.get("dateTime")?.as_str()?).ok()?;
        let utc = dt.with_timezone(&Utc);
        match v.get("timeZone").and_then(Value::as_str) {
            Some(z) if z != "UTC" => {
                let tz = zone_of(z)?;
                Some(When::Zoned(utc.with_timezone(&tz).naive_local(), tz))
            }
            _ => Some(When::Utc(utc.naive_utc())),
        }
    }

    pub(crate) fn from_line(l: &Line) -> Result<When, &'static str> {
        let v = l.value.trim();
        if l.has_param_value("VALUE", "DATE") || (v.len() == 8 && !v.contains('T')) {
            return NaiveDate::parse_from_str(v, "%Y%m%d")
                .map(When::Date)
                .map_err(|_| "bad_time");
        }
        if let Some(z) = v.strip_suffix('Z') {
            return NaiveDateTime::parse_from_str(z, "%Y%m%dT%H%M%S")
                .map(When::Utc)
                .map_err(|_| "bad_time");
        }
        let n = NaiveDateTime::parse_from_str(v, "%Y%m%dT%H%M%S").map_err(|_| "bad_time")?;
        let tz = l
            .param("TZID")
            .and_then(|z| zone_of(&z))
            .ok_or("tz_unmapped")?;
        // a local time that does not exist (the hour skipped by a clock change) cannot be written
        tz.from_local_datetime(&n).earliest().ok_or("tz_unmapped")?;
        Ok(When::Zoned(n, tz))
    }

    /// The same moment in the form of `like` (a master's start): the `RECURRENCE-ID` and `EXDATE` of a series are written the way
    /// its `DTSTART` is.
    pub(crate) fn like(&self, like: &When) -> When {
        let Some(utc) = self.utc() else {
            return self.clone();
        };
        match like {
            When::Zoned(_, tz) => When::Zoned(
                Utc.from_utc_datetime(&utc).with_timezone(tz).naive_local(),
                *tz,
            ),
            When::Utc(_) => When::Utc(utc),
            When::Date(_) => self.clone(),
        }
    }

    pub(crate) fn utc(&self) -> Option<NaiveDateTime> {
        match self {
            When::Date(_) => None,
            When::Utc(n) => Some(*n),
            When::Zoned(n, tz) => tz.from_local_datetime(n).earliest().map(|d| d.naive_utc()),
        }
    }

    /// The identity of an instant, whatever zone it is written in.
    pub(crate) fn key(&self) -> String {
        match self {
            When::Date(d) => format!("D{}", d.format("%Y%m%d")),
            _ => self
                .utc()
                .map_or_else(String::new, |u| format!("T{}", u.format("%Y%m%dT%H%M%SZ"))),
        }
    }

    pub(crate) fn line(&self, name: &str) -> Line {
        let mut l = Line::new(name, "");
        match self {
            When::Date(d) => {
                l.params.push(("VALUE".into(), vec!["DATE".into()]));
                l.value = d.format("%Y%m%d").to_string();
            }
            When::Utc(n) => l.value = format!("{}Z", n.format("%Y%m%dT%H%M%S")),
            When::Zoned(n, tz) => {
                l.params.push(("TZID".into(), vec![tz.name().into()]));
                l.value = n.format("%Y%m%dT%H%M%S").to_string();
            }
        }
        l
    }

    pub(crate) fn to_google(&self) -> Value {
        match self {
            When::Date(d) => json!({"date": d.format("%Y-%m-%d").to_string()}),
            When::Utc(n) => {
                json!({"dateTime": format!("{}Z", n.format("%Y-%m-%dT%H:%M:%S")), "timeZone": "UTC"})
            }
            When::Zoned(n, tz) => {
                let at = tz
                    .from_local_datetime(n)
                    .earliest()
                    .map_or_else(String::new, |d| d.to_rfc3339());
                json!({"dateTime": at, "timeZone": tz.name()})
            }
        }
    }

    /// `originalStart` of `instances.list`
    pub(crate) fn rfc3339(&self) -> String {
        match self {
            When::Date(d) => format!("{}T00:00:00Z", d.format("%Y-%m-%d")),
            _ => self.utc().map_or_else(String::new, |u| {
                format!("{}Z", u.format("%Y-%m-%dT%H:%M:%S"))
            }),
        }
    }
}

pub(crate) fn parse_duration(v: &str) -> Option<Duration> {
    let v = v.trim();
    let (neg, v) = match v.strip_prefix('-') {
        Some(r) => (true, r),
        None => (false, v.strip_prefix('+').unwrap_or(v)),
    };
    let v = v.strip_prefix('P')?;
    let (mut secs, mut num, mut time) = (0i64, String::new(), false);
    for c in v.chars() {
        match c {
            'T' => time = true,
            '0'..='9' => num.push(c),
            'W' | 'D' | 'H' | 'M' | 'S' => {
                let n: i64 = num.parse().ok()?;
                num.clear();
                secs += n * match (c, time) {
                    ('W', _) => 604_800,
                    ('D', _) => 86_400,
                    ('H', _) => 3_600,
                    ('M', true) => 60,
                    ('S', _) => 1,
                    _ => return None,
                };
            }
            _ => return None,
        }
    }
    Some(Duration::seconds(if neg { -secs } else { secs }))
}

pub(crate) fn shift(w: &When, d: Duration) -> When {
    match w {
        When::Date(x) => When::Date(*x + d),
        When::Utc(n) => When::Utc(*n + d),
        When::Zoned(n, tz) => {
            let utc = tz.from_local_datetime(n).earliest().map(|x| x.naive_utc());
            utc.map_or_else(
                || w.clone(),
                |u| {
                    When::Zoned(
                        (Utc.from_utc_datetime(&(u + d)))
                            .with_timezone(tz)
                            .naive_local(),
                        *tz,
                    )
                },
            )
        }
    }
}

pub(crate) fn stamp(s: &str) -> Option<String> {
    DateTime::parse_from_rfc3339(s)
        .ok()
        .map(|d| d.with_timezone(&Utc).format("%Y%m%dT%H%M%SZ").to_string())
}

// ------------------------------------------------------------------------------------------------------------------ Google -> iCalendar

pub(crate) fn s<'a>(ev: &'a Value, k: &str) -> Option<&'a str> {
    ev.get(k).and_then(Value::as_str).filter(|x| !x.is_empty())
}

pub(crate) fn text_line(out: &mut Vec<Line>, name: &str, v: Option<&str>) {
    if let Some(v) = v {
        out.push(Line::new(name, &content::escape_text(v)));
    }
}

pub(crate) fn line_string(l: &Line) -> String {
    let mut o = l.name.clone();
    for (n, vs) in &l.params {
        o.push(';');
        o.push_str(n);
        if !vs.is_empty() {
            o.push('=');
            o.push_str(&vs.join(","));
        }
    }
    o.push(':');
    o.push_str(&l.value);
    o
}

/// The iCalendar `PARTSTAT` of a Google `responseStatus` and back.
fn partstat(rs: &str) -> &'static str {
    match rs {
        "accepted" => "ACCEPTED",
        "declined" => "DECLINED",
        "tentative" => "TENTATIVE",
        _ => "NEEDS-ACTION",
    }
}

fn response_status(ps: &str) -> &'static str {
    match ps.to_ascii_uppercase().as_str() {
        "ACCEPTED" => "accepted",
        "DECLINED" => "declined",
        "TENTATIVE" => "tentative",
        _ => "needsAction",
    }
}

/// Private extended properties of an event as the extras they carry.
fn extras_of_event(ev: &Value) -> Option<Component> {
    let p = ev.pointer("/extendedProperties/private")?.as_object()?;
    let mut text = String::new();
    for i in 0..EXTRA_PIECES {
        match p.get(&format!("{KEY_EXTRA}{i}")).and_then(Value::as_str) {
            Some(piece) => text.push_str(piece),
            None => break,
        }
    }
    if text.is_empty() {
        return None;
    }
    let cal = ical::parse_message(text.as_bytes(), &Limits::OBJECT).ok()?;
    cal.root.children.into_iter().next()
}

pub(crate) fn private_uid(ev: &Value) -> Option<&str> {
    ev.pointer("/extendedProperties/private")?
        .get(KEY_UID)?
        .as_str()
        .filter(|u| !u.is_empty())
}

/// The UID the engine sees for a group: the one ERI wrote, else Google's `iCalUID`.
pub(crate) fn uid_of(master: &Value) -> Option<String> {
    private_uid(master)
        .or_else(|| s(master, "iCalUID"))
        .map(str::to_string)
}

pub(crate) fn master_start(master: &Value) -> Option<When> {
    When::from_google(master.get("start")?)
}

fn component(
    ev: &Value,
    uid: &str,
    rid: Option<Line>,
    master: Option<&Value>,
    exdates: &[Line],
) -> Result<Component, &'static str> {
    let mut p: Vec<Line> = vec![Line::new("UID", &content::escape_text(uid))];
    let upd = s(ev, "updated").and_then(stamp);
    p.push(Line::new(
        "DTSTAMP",
        upd.as_deref().unwrap_or("19700101T000000Z"),
    ));
    if let Some(c) = s(ev, "created").and_then(stamp) {
        p.push(Line::new("CREATED", &c));
    }
    if let Some(u) = &upd {
        p.push(Line::new("LAST-MODIFIED", u));
    }
    if let Some(n) = ev.get("sequence").and_then(Value::as_u64) {
        p.push(Line::new("SEQUENCE", &n.to_string()));
    }
    if let Some(r) = rid {
        p.push(r);
    }
    let start = When::from_google(ev.get("start").ok_or("bad_time")?).ok_or("bad_time")?;
    p.push(start.line("DTSTART"));
    if let Some(e) = ev.get("end").and_then(When::from_google) {
        p.push(e.line("DTEND"));
    }
    // a series: the rules as Google keeps them, EXDATE lines merged with the cancelled instances (sorted, once each)
    let mut ex: BTreeSet<String> = exdates.iter().map(line_string).collect();
    if let Some(rec) = ev.get("recurrence").and_then(Value::as_array) {
        for r in rec.iter().filter_map(Value::as_str) {
            let lines = content::parse_lines(r, &Limits::OBJECT).map_err(|_| "bad_recurrence")?;
            for l in lines {
                match l.name.as_str() {
                    "EXDATE" => {
                        ex.insert(line_string(&l));
                    }
                    "RRULE" | "RDATE" => p.push(l),
                    _ => {}
                }
            }
        }
    }
    for e in ex {
        let mut ls = content::parse_lines(&e, &Limits::OBJECT).map_err(|_| "bad_recurrence")?;
        p.append(&mut ls);
    }
    text_line(&mut p, "SUMMARY", s(ev, "summary"));
    text_line(&mut p, "DESCRIPTION", s(ev, "description"));
    text_line(&mut p, "LOCATION", s(ev, "location"));
    match s(ev, "status") {
        Some("tentative") => p.push(Line::new("STATUS", "TENTATIVE")),
        Some("confirmed") => p.push(Line::new("STATUS", "CONFIRMED")),
        _ => {}
    }
    if s(ev, "transparency") == Some("transparent") {
        p.push(Line::new("TRANSP", "TRANSPARENT"));
    }
    match s(ev, "visibility") {
        Some("public") => p.push(Line::new("CLASS", "PUBLIC")),
        Some("private") => p.push(Line::new("CLASS", "PRIVATE")),
        Some("confidential") => p.push(Line::new("CLASS", "CONFIDENTIAL")),
        _ => {}
    }
    let guests = ev
        .get("attendees")
        .and_then(Value::as_array)
        .map_or(&[][..], Vec::as_slice);
    if !guests.is_empty()
        && let Some(o) = ev
            .pointer("/organizer/email")
            .and_then(Value::as_str)
            .filter(|e| !e.is_empty())
    {
        let mut l = Line::new("ORGANIZER", &format!("mailto:{o}"));
        if let Some(cn) = ev.pointer("/organizer/displayName").and_then(Value::as_str) {
            l.params.push(("CN".into(), vec![quote(cn)]));
        }
        p.push(l);
    }
    for g in guests {
        let Some(email) = g.get("email").and_then(Value::as_str) else {
            continue;
        };
        let mut l = Line::new("ATTENDEE", &format!("mailto:{email}"));
        if let Some(cn) = g.get("displayName").and_then(Value::as_str) {
            l.params.push(("CN".into(), vec![quote(cn)]));
        }
        l.params.push((
            "PARTSTAT".into(),
            vec![
                partstat(
                    g.get("responseStatus")
                        .and_then(Value::as_str)
                        .unwrap_or(""),
                )
                .into(),
            ],
        ));
        if g.get("optional").and_then(Value::as_bool) == Some(true) {
            l.params
                .push(("ROLE".into(), vec!["OPT-PARTICIPANT".into()]));
        }
        if g.get("resource").and_then(Value::as_bool) == Some(true) {
            l.params.push(("CUTYPE".into(), vec!["RESOURCE".into()]));
        }
        p.push(l);
    }
    let conf = master.unwrap_or(ev);
    if let Some(u) = conference_uri(conf) {
        p.push(Line::new("X-GOOGLE-CONFERENCE", &u));
    }
    if let Some(t) = s(ev, "eventType").filter(|t| *t != "default") {
        p.push(Line::new("X-GOOGLE-EVENT-TYPE", t));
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

pub(crate) fn quote(v: &str) -> String {
    format!("\"{}\"", v.replace('"', "'"))
}

fn conference_uri(ev: &Value) -> Option<String> {
    ev.pointer("/conferenceData/entryPoints")
        .and_then(Value::as_array)
        .and_then(|a| {
            a.iter()
                .find(|e| e.get("entryPointType").and_then(Value::as_str) == Some("video"))
        })
        .and_then(|e| e.get("uri").and_then(Value::as_str))
        .or_else(|| s(ev, "hangoutLink"))
        .map(str::to_string)
}

/// The key of an exception inside its series: the instant it replaces, in the form of the master's start. `""` is the master.
pub(crate) fn exception_key(x: &Value, mstart: &When) -> Option<String> {
    x.get("originalStartTime")
        .and_then(When::from_google)
        .map(|o| o.like(mstart).key())
}

/// The uid of a group and its components by key.
pub(crate) type Components = (String, Vec<(String, Component)>);

/// A group as its components, master first (key `""`), then the live exceptions by instant; the cancelled instances are `EXDATE`s of
/// the master.
pub(crate) fn group_components(
    master: &Value,
    exceptions: &[Value],
) -> Result<Components, &'static str> {
    let uid = uid_of(master).ok_or("no_uid")?;
    let mstart = master_start(master).ok_or("bad_time")?;
    let mut live: Vec<(String, Component)> = vec![];
    let mut cancelled: Vec<Line> = vec![];
    for x in exceptions {
        let Some(orig) = x.get("originalStartTime").and_then(When::from_google) else {
            continue;
        };
        let orig = orig.like(&mstart);
        if s(x, "status") == Some("cancelled") {
            cancelled.push(orig.line("EXDATE"));
            continue;
        }
        let c = component(x, &uid, Some(orig.line("RECURRENCE-ID")), Some(master), &[])?;
        live.push((orig.key(), c));
    }
    live.sort_by(|a, b| a.0.cmp(&b.0));
    let mut items = vec![(
        String::new(),
        component(master, &uid, None, None, &cancelled)?,
    )];
    items.extend(live);
    Ok((uid, items))
}

/// One group (a master and its exceptions, cancelled ones included) as the bytes of one iCalendar object.
pub(crate) fn render_group(master: &Value, exceptions: &[Value]) -> Result<Vec<u8>, &'static str> {
    let (_, items) = group_components(master, exceptions)?;
    let mut cal = Calendar {
        root: Component {
            name: "VCALENDAR".into(),
            props: vec![
                Line::new("VERSION", "2.0"),
                Line::new("PRODID", "-//ERI//Google Calendar sync//EN"),
            ],
            children: items.into_iter().map(|(_, c)| c).collect(),
        },
    };
    vtzgen::ensure_vtimezones(&mut cal);
    Ok(cal.to_string_canonical().into_bytes())
}

// ------------------------------------------------------------------------------------------------------------------ iCalendar -> Google

/// The JSON body of one Google event for one component. `master` is true for the series master (or a single event): only it carries
/// `recurrence`. Nothing here names `conferenceData`, `reminders`, `organizer` or any field Google owns.
pub(crate) fn body_of(c: &Component, uid: &str, master: bool) -> Result<Value, &'static str> {
    let text = |n: &str| {
        c.prop(n)
            .map(|l| content::unescape_text(&l.value))
            .filter(|v| !v.is_empty())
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
    let mut b = Map::new();
    let or_null = |v: Option<String>| v.map_or(Value::Null, Value::String);
    b.insert("summary".into(), or_null(text("SUMMARY")));
    b.insert("description".into(), or_null(text("DESCRIPTION")));
    b.insert("location".into(), or_null(text("LOCATION")));
    b.insert("start".into(), start.to_google());
    b.insert("end".into(), end.to_google());
    if master {
        let mut rec: Vec<String> = c
            .props
            .iter()
            .filter(|l| matches!(l.name.as_str(), "RRULE" | "RDATE" | "EXDATE"))
            .map(line_string)
            .collect();
        rec.sort();
        rec.dedup();
        let rec: Vec<Value> = rec.into_iter().map(Value::String).collect();
        b.insert(
            "recurrence".into(),
            if rec.is_empty() {
                Value::Null
            } else {
                Value::Array(rec)
            },
        );
    }
    b.insert(
        "status".into(),
        json!(match c
            .prop("STATUS")
            .map(|l| l.value.trim().to_ascii_uppercase())
        {
            Some(x) if x == "TENTATIVE" => "tentative",
            _ => "confirmed",
        }),
    );
    b.insert(
        "transparency".into(),
        json!(match c
            .prop("TRANSP")
            .map(|l| l.value.trim().to_ascii_uppercase())
        {
            Some(x) if x == "TRANSPARENT" => "transparent",
            _ => "opaque",
        }),
    );
    b.insert(
        "visibility".into(),
        json!(
            match c.prop("CLASS").map(|l| l.value.trim().to_ascii_uppercase()) {
                Some(x) if x == "PUBLIC" => "public",
                Some(x) if x == "PRIVATE" => "private",
                Some(x) if x == "CONFIDENTIAL" => "confidential",
                _ => "default",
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
        let mut g = Map::new();
        g.insert("email".into(), json!(email));
        if let Some(cn) = l.param("CN") {
            g.insert("displayName".into(), json!(cn));
        }
        g.insert(
            "responseStatus".into(),
            json!(response_status(&l.param("PARTSTAT").unwrap_or_default())),
        );
        if l.has_param_value("ROLE", "OPT-PARTICIPANT") {
            g.insert("optional".into(), json!(true));
        }
        if l.has_param_value("CUTYPE", "RESOURCE") {
            g.insert("resource".into(), json!(true));
        }
        guests.push(Value::Object(g));
    }
    guests.sort_by_key(|g| g["email"].as_str().unwrap_or("").to_ascii_lowercase());
    b.insert(
        "attendees".into(),
        if guests.is_empty() {
            Value::Null
        } else {
            Value::Array(guests)
        },
    );
    // the private properties: the UID, and the extras cut in pieces; every slot is named so that a shorter extra clears the rest
    let mut private = Map::new();
    private.insert(KEY_UID.into(), json!(uid));
    let extra = extras_text(c);
    let pieces: Vec<String> = chunk(&extra, PIECE);
    for i in 0..EXTRA_PIECES {
        private.insert(
            format!("{KEY_EXTRA}{i}"),
            pieces.get(i).map_or(Value::Null, |p| json!(p)),
        );
    }
    if pieces.len() > EXTRA_PIECES {
        // too much to carry: none of it, rather than half of it
        for i in 0..EXTRA_PIECES {
            private.insert(format!("{KEY_EXTRA}{i}"), Value::Null);
        }
    }
    b.insert(
        "extendedProperties".into(),
        json!({ "private": Value::Object(private) }),
    );
    Ok(Value::Object(b))
}

pub(crate) fn chunk(s: &str, n: usize) -> Vec<String> {
    let cs: Vec<char> = s.chars().collect();
    cs.chunks(n).map(|c| c.iter().collect()).collect()
}

/// A mini-calendar with only what Google has no field for: the properties not in `MANAGED` and the sub-components (alarms).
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

/// The marker stored beside the UID: a short hash of the component text ERI wrote. It lets a reader tell an event ERI wrote from one
/// that was only linked.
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

/// A body ready to compare: the echo marker is not part of what an event says.
pub(crate) fn core(body: &Value) -> Value {
    let mut b = body.clone();
    if let Some(p) = b
        .pointer_mut("/extendedProperties/private")
        .and_then(Value::as_object_mut)
    {
        p.remove(KEY_ECHO);
    }
    b
}

/// A body for `events.insert`: no `null` fields.
pub(crate) fn strip_nulls(v: &mut Value) {
    if let Value::Object(m) = v {
        m.retain(|_, x| !x.is_null());
        for x in m.values_mut() {
            strip_nulls(x);
        }
    }
}

/// The deterministic Google event id for an ERI uid: 5 to 1024 characters of `a-v0-9` (base32hex), so a retried insert lands on the
/// same event instead of making a second one.
pub(crate) fn event_id_for(uid: &str) -> String {
    const A: &[u8; 32] = b"0123456789abcdefghijklmnopqrstuv";
    let h = Sha256::digest(uid.as_bytes());
    let mut out = String::from("eri");
    let (mut acc, mut bits) = (0u32, 0u32);
    for b in h.iter().take(25) {
        acc = (acc << 8) | u32::from(*b);
        bits += 8;
        while bits >= 5 {
            bits -= 5;
            out.push(A[((acc >> bits) & 31) as usize] as char);
        }
    }
    out
}
