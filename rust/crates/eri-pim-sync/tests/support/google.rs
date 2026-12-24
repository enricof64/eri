// SPDX-License-Identifier: MPL-2.0
//! A fake Google Calendar API server (in memory, no socket, invented data). It models what the adapter relies on: events with
//! `etag` and `updated`, series with exceptions, `syncToken` (and `410` when it has expired), `updatedMin`, `timeMin`, `iCalUID`,
//! paging, conditional writes (`If-Match` -> 412), a deleted event keeping its id (409 on reuse), `sendUpdates`, rate-limit answers.
//!
//! The record of requests holds the method, the path, the sorted query and the preconditions: never the token and never a body.
#![allow(dead_code)]

use chrono::{DateTime, Duration, TimeZone, Utc};
use eri_pim_sync::adapter::AdapterError;
use eri_pim_sync::google::TokenSource;
use eri_pim_sync::transport::{SyncRequest, SyncResponse, SyncTransport, SyncTransportError};
use serde_json::{Value, json};
use std::cell::{Cell, RefCell};
use std::collections::{BTreeMap, VecDeque};

pub const GBASE: &str = "https://gapi.example.test/calendar/v3";
pub const CAL: &str = "work@group.example.test";

pub struct Tokens {
    pub n: Cell<u32>,
    pub renewed: Cell<u32>,
}

impl Tokens {
    pub fn new() -> Tokens {
        Tokens {
            n: Cell::new(0),
            renewed: Cell::new(0),
        }
    }
}

impl TokenSource for Tokens {
    fn token(&self, fresh: bool) -> Result<String, AdapterError> {
        if fresh {
            self.n.set(self.n.get() + 1);
            self.renewed.set(self.renewed.get() + 1);
        }
        Ok(format!("tok-{}", self.n.get()))
    }
}

pub struct GState {
    pub events: BTreeMap<String, Value>,
    pub seqs: BTreeMap<String, u64>,
    pub n: u64,
    pub seq: u64,
    pub lines: Vec<String>,
    /// (the log line, the body) of every write: for assertions, never printed
    pub bodies: Vec<(String, Value)>,
    /// (status, reason, retry-after) answered instead of handling the next requests
    pub fail: VecDeque<(u16, &'static str, Option<u32>)>,
    pub token_ok: String,
    pub sync_tokens: bool,
    /// tokens older than this sequence number are gone (410)
    pub expire_before: u64,
    pub access_role: String,
    pub page_size: usize,
    /// invitations the server would have sent
    pub would_notify: u32,
    /// answer every unfiltered listing with an empty one (a broken remote)
    pub empty_lists: bool,
}

pub struct FakeGoogle(pub RefCell<GState>);

fn stamp(n: u64) -> String {
    format!("2026-12-24T10:{:02}:{:02}.000Z", (n / 60) % 60, n % 60)
}

pub fn pct_decode(s: &str) -> String {
    let b = s.as_bytes();
    let mut o = vec![];
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%'
            && i + 3 <= b.len()
            && let Ok(v) = u8::from_str_radix(&s[i + 1..i + 3], 16)
        {
            o.push(v);
            i += 3;
            continue;
        }
        o.push(b[i]);
        i += 1;
    }
    String::from_utf8_lossy(&o).into_owned()
}

fn parse_t(v: &Value) -> Option<DateTime<Utc>> {
    if let Some(d) = v.get("date").and_then(Value::as_str) {
        return chrono::NaiveDate::parse_from_str(d, "%Y-%m-%d")
            .ok()
            .map(|d| Utc.from_utc_datetime(&d.and_hms_opt(0, 0, 0).unwrap()));
    }
    DateTime::parse_from_rfc3339(v.get("dateTime")?.as_str()?)
        .ok()
        .map(|d| d.with_timezone(&Utc))
}

fn merge(dst: &mut Value, patch: &Value) {
    let (Value::Object(d), Value::Object(p)) = (dst, patch) else {
        return;
    };
    for (k, v) in p {
        match v {
            Value::Null => {
                d.remove(k);
            }
            Value::Object(_) if d.get(k).is_some_and(Value::is_object) => {
                merge(d.get_mut(k).unwrap(), v)
            }
            Value::Object(_) => {
                let mut x = json!({});
                merge(&mut x, v);
                d.insert(k.clone(), x);
            }
            _ => {
                d.insert(k.clone(), v.clone());
            }
        }
    }
}

impl FakeGoogle {
    pub fn new() -> FakeGoogle {
        FakeGoogle(RefCell::new(GState {
            events: BTreeMap::new(),
            seqs: BTreeMap::new(),
            n: 0,
            seq: 0,
            lines: vec![],
            bodies: vec![],
            fail: VecDeque::new(),
            token_ok: "tok-0".into(),
            sync_tokens: true,
            expire_before: 0,
            access_role: "owner".into(),
            page_size: 250,
            would_notify: 0,
            empty_lists: false,
        }))
    }

    fn touch(s: &mut GState, id: &str) {
        s.n += 1;
        s.seq += 1;
        let (n, seq) = (s.n, s.seq);
        if let Some(e) = s.events.get_mut(id) {
            e["etag"] = json!(format!("\"{n}\""));
            e["updated"] = json!(stamp(n));
        }
        s.seqs.insert(id.to_string(), seq);
    }

    /// Another client creates an event (id from the body).
    pub fn remote_insert(&self, mut ev: Value) -> String {
        let mut s = self.0.borrow_mut();
        let id = ev["id"].as_str().unwrap().to_string();
        ev["status"] = json!("confirmed");
        if ev.get("iCalUID").is_none() {
            ev["iCalUID"] = json!(format!("{id}@google.example.test"));
        }
        ev["created"] = json!(stamp(s.n));
        ev["organizer"] = json!({"email": "owner@example.test", "self": true});
        s.events.insert(id.clone(), ev);
        Self::touch(&mut s, &id);
        id
    }

    pub fn remote_patch(&self, id: &str, body: Value) {
        let mut s = self.0.borrow_mut();
        let mut e = s.events.get(id).cloned().unwrap();
        merge(&mut e, &body);
        s.events.insert(id.to_string(), e);
        Self::touch(&mut s, id);
    }

    pub fn remote_delete(&self, id: &str) {
        let mut s = self.0.borrow_mut();
        Self::cancel(&mut s, id);
    }

    fn cancel(s: &mut GState, id: &str) {
        let kids: Vec<String> = s
            .events
            .iter()
            .filter(|(_, e)| e["recurringEventId"] == id)
            .map(|(k, _)| k.clone())
            .collect();
        for k in kids.into_iter().chain([id.to_string()]) {
            if let Some(e) = s.events.get_mut(&k) {
                e["status"] = json!("cancelled");
                if let Some(o) = e.as_object_mut() {
                    for f in [
                        "summary",
                        "description",
                        "location",
                        "attendees",
                        "start",
                        "end",
                        "recurrence",
                    ] {
                        o.remove(f);
                    }
                }
            }
            Self::touch(s, &k);
        }
    }

    pub fn event(&self, id: &str) -> Option<Value> {
        self.0.borrow().events.get(id).cloned()
    }

    pub fn live_ids(&self) -> Vec<String> {
        self.0
            .borrow()
            .events
            .iter()
            .filter(|(_, e)| e["status"] != "cancelled")
            .map(|(k, _)| k.clone())
            .collect()
    }

    pub fn lines(&self) -> Vec<String> {
        self.0.borrow().lines.clone()
    }

    pub fn clear_lines(&self) {
        self.0.borrow_mut().lines.clear();
    }

    pub fn writes(&self) -> Vec<String> {
        self.0
            .borrow()
            .lines
            .iter()
            .filter(|l| !l.starts_with("GET "))
            .cloned()
            .collect()
    }

    pub fn fail_next(&self, status: u16, reason: &'static str, retry: Option<u32>) {
        self.0.borrow_mut().fail.push_back((status, reason, retry));
    }

    fn synth(master: &Value, orig: DateTime<Utc>) -> Value {
        let id = master["id"].as_str().unwrap();
        let all_day = master["start"].get("date").is_some();
        let dur = parse_t(&master["end"]).unwrap() - parse_t(&master["start"]).unwrap();
        let tz = master["start"]
            .get("timeZone")
            .and_then(Value::as_str)
            .unwrap_or("UTC");
        let (os, oe) = if all_day {
            (
                json!({"date": orig.format("%Y-%m-%d").to_string()}),
                json!({"date": (orig + dur).format("%Y-%m-%d").to_string()}),
            )
        } else {
            (
                json!({"dateTime": orig.format("%Y-%m-%dT%H:%M:%SZ").to_string(), "timeZone": tz}),
                json!({"dateTime": (orig + dur).format("%Y-%m-%dT%H:%M:%SZ").to_string(), "timeZone": tz}),
            )
        };
        json!({
            "id": format!("{id}_{}", orig.format("%Y%m%dT%H%M%SZ")),
            "recurringEventId": id,
            "iCalUID": master["iCalUID"],
            "status": "confirmed",
            "summary": master.get("summary").cloned().unwrap_or(Value::Null),
            "originalStartTime": os,
            "start": os,
            "end": oe,
            "etag": "\"0\"",
            "updated": master["updated"],
            "eventType": "default",
        })
    }

    fn reply(status: u16, body: Value) -> SyncResponse {
        SyncResponse {
            status,
            headers: vec![],
            body: serde_json::to_vec(&body).unwrap(),
        }
    }

    fn error(status: u16, reason: &str, retry: Option<u32>) -> SyncResponse {
        let mut r = Self::reply(
            status,
            json!({"error": {"code": status, "errors": [{"reason": reason}]}}),
        );
        if let Some(t) = retry {
            r.headers.push(("Retry-After".into(), t.to_string()));
        }
        r
    }

    fn list(
        s: &mut GState,
        q: &BTreeMap<String, String>,
        instances_of: Option<&str>,
    ) -> SyncResponse {
        let token_seq: Option<u64> = match q.get("syncToken") {
            Some(t) => match t.strip_prefix('S').and_then(|x| x.parse::<u64>().ok()) {
                Some(k) if k >= s.expire_before => Some(k),
                _ => return Self::error(410, "fullSyncRequired", None),
            },
            None => None,
        };
        let show_deleted = token_seq.is_some() || q.get("showDeleted").is_some_and(|v| v == "true");
        let unfiltered = token_seq.is_none()
            && !q.contains_key("iCalUID")
            && !q.contains_key("updatedMin")
            && instances_of.is_none();
        if s.empty_lists && unfiltered {
            return Self::reply(
                200,
                json!({"items": [], "nextSyncToken": format!("S{}", s.seq)}),
            );
        }
        let time_min = q
            .get("timeMin")
            .and_then(|t| DateTime::parse_from_rfc3339(t).ok())
            .map(|d| d.with_timezone(&Utc));
        let mut items: Vec<Value> = vec![];
        if let Some(m) = instances_of {
            let Some(master) = s.events.get(m).cloned() else {
                return Self::error(404, "notFound", None);
            };
            let orig = q
                .get("originalStart")
                .and_then(|t| DateTime::parse_from_rfc3339(t).ok())
                .map(|d| d.with_timezone(&Utc))
                .unwrap();
            let existing = s.events.values().find(|e| {
                e["recurringEventId"] == m
                    && e.get("originalStartTime").and_then(parse_t) == Some(orig)
            });
            items.push(
                existing
                    .cloned()
                    .unwrap_or_else(|| Self::synth(&master, orig)),
            );
        } else {
            for (id, e) in &s.events {
                let cancelled = e["status"] == "cancelled";
                if cancelled && !show_deleted {
                    continue;
                }
                if let Some(k) = token_seq
                    && s.seqs.get(id).copied().unwrap_or(0) <= k
                {
                    continue;
                }
                if let Some(u) = q.get("iCalUID")
                    && e["iCalUID"] != *u
                {
                    continue;
                }
                if let Some(u) = q.get("updatedMin")
                    && e["updated"].as_str().unwrap_or("") < u.as_str()
                {
                    continue;
                }
                if let Some(tm) = time_min
                    && !cancelled
                    && e.get("recurrence").is_none()
                    && e.get("end").and_then(parse_t).is_some_and(|end| end < tm)
                {
                    continue;
                }
                items.push(e.clone());
            }
        }
        let size = q
            .get("maxResults")
            .and_then(|v| v.parse::<usize>().ok())
            .unwrap_or(250)
            .min(s.page_size);
        let at: usize = q
            .get("pageToken")
            .and_then(|t| t.strip_prefix('P'))
            .and_then(|t| t.parse().ok())
            .unwrap_or(0);
        let page: Vec<Value> = items.iter().skip(at).take(size).cloned().collect();
        let mut out = json!({"kind": "calendar#events", "items": page});
        if at + size < items.len() {
            out["nextPageToken"] = json!(format!("P{}", at + size));
        } else if s.sync_tokens {
            out["nextSyncToken"] = json!(format!("S{}", s.seq));
        }
        Self::reply(200, out)
    }
}

impl SyncTransport for FakeGoogle {
    fn send(&self, req: &SyncRequest) -> Result<SyncResponse, SyncTransportError> {
        let mut s = self.0.borrow_mut();
        let url = req.url();
        let rest = url
            .strip_prefix(GBASE)
            .ok_or_else(|| SyncTransportError("bad_url".into()))?;
        let (path, query) = rest.split_once('?').unwrap_or((rest, ""));
        let mut q: BTreeMap<String, String> = BTreeMap::new();
        for kv in query.split('&').filter(|x| !x.is_empty()) {
            let (k, v) = kv.split_once('=').unwrap_or((kv, ""));
            q.insert(pct_decode(k), pct_decode(v));
        }
        let path = pct_decode(path);
        let qs: Vec<String> = q.iter().map(|(k, v)| format!("{k}={v}")).collect();
        let mut line = format!("{} {}", req.verb().as_str(), path);
        if !qs.is_empty() {
            line.push('?');
            line.push_str(&qs.join("&"));
        }
        if let Some(m) = req.header("If-Match") {
            line.push_str(&format!(" if-match={m}"));
        }
        if let Some(g) = req.granted_link() {
            line.push_str(&format!(" grant={g}"));
        }
        s.lines.push(line.clone());
        if req.header("Authorization") != Some(&format!("Bearer {}", s.token_ok)) {
            return Ok(Self::error(401, "authError", None));
        }
        if let Some((st, reason, retry)) = s.fail.pop_front() {
            return Ok(Self::error(st, reason, retry));
        }
        let body: Value = if req.body().is_empty() {
            Value::Null
        } else {
            serde_json::from_slice(req.body()).unwrap()
        };
        if req.verb().is_write() {
            s.bodies.push((line.clone(), body.clone()));
        }
        let cal = format!("/calendars/{CAL}");
        let ev = path
            .strip_prefix(&format!("{cal}/events"))
            .map(str::to_string);
        let notify = q.get("sendUpdates").map(String::as_str) != Some("none");
        let verb = req.verb().as_str();
        let resp = match (verb, path.as_str(), ev.as_deref()) {
            ("GET", p, _) if p == format!("/users/me/calendarList/{CAL}") => {
                Self::reply(200, json!({"id": CAL, "accessRole": s.access_role}))
            }
            ("GET", _, Some("")) => Self::list(&mut s, &q, None),
            ("GET", _, Some(r)) if r.ends_with("/instances") => {
                let m = r
                    .trim_matches('/')
                    .trim_end_matches("/instances")
                    .to_string();
                Self::list(&mut s, &q, Some(&m))
            }
            ("GET", _, Some(r)) => match s.events.get(r.trim_start_matches('/')) {
                Some(e) => Self::reply(200, e.clone()),
                None => Self::error(404, "notFound", None),
            },
            ("POST", _, Some("")) => {
                let mut e = body.clone();
                assert!(
                    e.get("conferenceData").is_none(),
                    "ERI must never send conferenceData"
                );
                assert!(!q.contains_key("conferenceDataVersion"));
                let id = e["id"].as_str().unwrap_or("gen0").to_string();
                if s.events.contains_key(&id) {
                    return Ok(Self::error(409, "duplicate", None));
                }
                e["status"] = json!("confirmed");
                e["iCalUID"] = json!(format!("{id}@google.example.test"));
                e["created"] = json!(stamp(s.n));
                e["organizer"] = json!({"email": "owner@example.test", "self": true});
                e["eventType"] = json!("default");
                if notify && e.get("attendees").is_some() {
                    s.would_notify += 1;
                }
                s.events.insert(id.clone(), e);
                Self::touch(&mut s, &id);
                Self::reply(200, s.events[&id].clone())
            }
            ("PATCH", _, Some(r)) => {
                let id = r.trim_start_matches('/').to_string();
                assert!(
                    body.get("conferenceData").is_none(),
                    "ERI must never send conferenceData"
                );
                assert!(!q.contains_key("conferenceDataVersion"));
                if !s.events.contains_key(&id) {
                    // an instance that is not an exception yet: it becomes one
                    let found = id.rsplit_once('_').and_then(|(m, ts)| {
                        let t = chrono::NaiveDateTime::parse_from_str(ts, "%Y%m%dT%H%M%SZ").ok()?;
                        Some((s.events.get(m)?.clone(), Utc.from_utc_datetime(&t)))
                    });
                    match found {
                        Some((m, orig)) => {
                            let x = Self::synth(&m, orig);
                            s.events.insert(id.clone(), x);
                        }
                        None => return Ok(Self::error(404, "notFound", None)),
                    }
                }
                if let Some(m) = req.header("If-Match")
                    && s.events[&id]["etag"] != m
                {
                    return Ok(Self::error(412, "conditionNotMet", None));
                }
                let mut e = s.events[&id].clone();
                merge(&mut e, &body);
                if notify && e.get("attendees").is_some() {
                    s.would_notify += 1;
                }
                s.events.insert(id.clone(), e);
                Self::touch(&mut s, &id);
                Self::reply(200, s.events[&id].clone())
            }
            ("DELETE", _, Some(r)) => {
                let id = r.trim_start_matches('/').to_string();
                match s.events.get(&id) {
                    None => Self::error(404, "notFound", None),
                    Some(e) if e["status"] == "cancelled" => Self::error(410, "deleted", None),
                    Some(e) => {
                        if let Some(m) = req.header("If-Match")
                            && e["etag"] != m
                        {
                            return Ok(Self::error(412, "conditionNotMet", None));
                        }
                        if notify && e.get("attendees").is_some() {
                            s.would_notify += 1;
                        }
                        Self::cancel(&mut s, &id);
                        SyncResponse {
                            status: 204,
                            headers: vec![],
                            body: vec![],
                        }
                    }
                }
            }
            _ => Self::error(404, "notFound", None),
        };
        Ok(resp)
    }
}

// ------------------------------------------------------------------------------------------------------------ invented events

pub fn t0() -> DateTime<Utc> {
    Utc.with_ymd_and_hms(2026, 12, 24, 10, 0, 0).unwrap()
}

fn at(days: i64) -> DateTime<Utc> {
    t0() + Duration::days(days)
}

/// A one-hour timed event `days` from now, in UTC.
pub fn gev(id: &str, summary: &str, days: i64) -> Value {
    let a = at(days);
    json!({
        "id": id,
        "summary": summary,
        "start": {"dateTime": a.format("%Y-%m-%dT%H:%M:%SZ").to_string(), "timeZone": "UTC"},
        "end": {"dateTime": (a + Duration::hours(1)).format("%Y-%m-%dT%H:%M:%SZ").to_string(), "timeZone": "UTC"},
    })
}

/// A timed event in Paris local time (the offset is the winter one).
pub fn gev_paris(id: &str, summary: &str, days: i64) -> Value {
    let a = at(days);
    let l = a + Duration::hours(1);
    json!({
        "id": id,
        "summary": summary,
        "start": {"dateTime": l.format("%Y-%m-%dT%H:%M:%S+01:00").to_string(), "timeZone": "Europe/Paris"},
        "end": {"dateTime": (l + Duration::hours(1)).format("%Y-%m-%dT%H:%M:%S+01:00").to_string(), "timeZone": "Europe/Paris"},
    })
}

pub fn gev_allday(id: &str, summary: &str, days: i64) -> Value {
    let d = at(days).format("%Y-%m-%d").to_string();
    let e = at(days + 1).format("%Y-%m-%d").to_string();
    json!({"id": id, "summary": summary, "start": {"date": d}, "end": {"date": e}})
}

/// A weekly series of five, starting 3 days from now at 09:00 UTC.
pub fn gseries(id: &str, summary: &str) -> Value {
    let mut e = gev(id, summary, 3);
    let d = at(3).format("%Y-%m-%d").to_string();
    e["start"]["dateTime"] = json!(format!("{d}T09:00:00Z"));
    e["end"]["dateTime"] = json!(format!("{d}T10:00:00Z"));
    e["recurrence"] = json!(["RRULE:FREQ=WEEKLY;COUNT=5"]);
    e
}

/// The instance `n` weeks after the first of `gseries`, as an exception moved by `hours`.
pub fn gexception(master: &str, week: i64, summary: &str, hours: i64) -> Value {
    let first = at(3 + 7 * week);
    let o = format!("{}T09:00:00Z", first.format("%Y-%m-%d"));
    let s = first + Duration::hours(hours);
    json!({
        "id": format!("{master}_{}T090000Z", first.format("%Y%m%d")),
        "recurringEventId": master,
        "iCalUID": format!("{master}@google.example.test"),
        "summary": summary,
        "originalStartTime": {"dateTime": o, "timeZone": "UTC"},
        "start": {"dateTime": format!("{}T{:02}:00:00Z", s.format("%Y-%m-%d"), 9 + hours), "timeZone": "UTC"},
        "end": {"dateTime": format!("{}T{:02}:00:00Z", s.format("%Y-%m-%d"), 10 + hours), "timeZone": "UTC"},
    })
}

pub fn with_guest(mut e: Value) -> Value {
    e["attendees"] = json!([{"email": "guest@example.test", "displayName": "Guest", "responseStatus": "needsAction"}]);
    e
}
