// SPDX-License-Identifier: MPL-2.0
//! A fake Microsoft Graph calendar server (in memory, no socket, invented data). It models what the adapter relies on: single events,
//! series masters whose occurrences it expands (daily and weekly patterns), exceptions and cancelled occurrences, `@odata.etag` with
//! `If-Match` -> 412, the `calendarView/delta` query with `nextLink`, `deltaLink` and `@removed`, `410` for a delta state that is gone,
//! `transactionId` on create, extended properties behind `$expand`, `Retry-After`, a token check, and a count of the invitations the
//! real service would have sent (any write of an event that has guests).
//!
//! The record of requests holds the method, the path, the sorted query (the `$expand` filter shortened) and the preconditions: never
//! the token and never a body.
#![allow(dead_code)]

use chrono::{DateTime, Datelike, Duration, NaiveDateTime, TimeZone, Utc};
use eri_pim_sync::transport::{SyncRequest, SyncResponse, SyncTransport, SyncTransportError};
use serde_json::{Value, json};
use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet, VecDeque};

#[allow(unused_imports)]
pub use super::google::Tokens;
use super::google::pct_decode;

pub const GRAPH: &str = "https://graph.example.test/v1.0";
pub const CAL: &str = "AAMkcal-work";

pub struct MState {
    pub events: BTreeMap<String, Value>,
    pub mod_seq: BTreeMap<String, u64>,
    /// (seq, id) of events and occurrences that went away
    pub removed: Vec<(u64, String)>,
    /// master id -> nominal starts ("%Y-%m-%dT%H:%M:%S") of the occurrences that were cancelled
    pub cancelled: BTreeMap<String, BTreeSet<String>>,
    pub n: u64,
    pub seq: u64,
    pub lines: Vec<String>,
    pub bodies: Vec<(String, Value)>,
    /// (status, code, retry-after) answered instead of handling the next requests
    pub fail: VecDeque<(u16, &'static str, Option<u32>)>,
    pub token_ok: String,
    /// delta tokens older than this sequence number are gone (410)
    pub expire_before: u64,
    pub can_edit: bool,
    pub page_size: usize,
    pub would_notify: u32,
    pub transactions: BTreeMap<String, String>,
    pub next_id: u64,
}

pub struct FakeGraph(pub RefCell<MState>);

fn dayname(w: chrono::Weekday) -> &'static str {
    [
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    ][w.num_days_from_monday() as usize]
}

fn stamp(n: u64) -> String {
    format!("2026-12-24T10:{:02}:{:02}.0000000Z", (n / 60) % 60, n % 60)
}

fn parse_dt(v: &str) -> NaiveDateTime {
    NaiveDateTime::parse_from_str(v.trim_end_matches('Z'), "%Y-%m-%dT%H:%M:%S%.f").unwrap()
}

fn nominal(t: NaiveDateTime) -> String {
    t.format("%Y-%m-%dT%H:%M:%S").to_string()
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
            _ => {
                d.insert(k.clone(), v.clone());
            }
        }
    }
}

/// extended properties are merged by id
fn merge_ext(dst: &mut Value, patch: &Value) {
    let Some(new) = patch
        .get("singleValueExtendedProperties")
        .and_then(Value::as_array)
    else {
        return;
    };
    let mut cur: Vec<Value> = dst
        .get("singleValueExtendedProperties")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    for p in new {
        cur.retain(|c| c["id"] != p["id"]);
        cur.push(p.clone());
    }
    dst["singleValueExtendedProperties"] = Value::Array(cur);
}

fn has_guests(e: &Value) -> bool {
    e.get("attendees")
        .and_then(Value::as_array)
        .is_some_and(|a| !a.is_empty())
}

impl FakeGraph {
    pub fn new() -> FakeGraph {
        FakeGraph(RefCell::new(MState {
            events: BTreeMap::new(),
            mod_seq: BTreeMap::new(),
            removed: vec![],
            cancelled: BTreeMap::new(),
            n: 0,
            seq: 0,
            lines: vec![],
            bodies: vec![],
            fail: VecDeque::new(),
            token_ok: "tok-0".into(),
            expire_before: 0,
            can_edit: true,
            page_size: 100,
            would_notify: 0,
            transactions: BTreeMap::new(),
            next_id: 0,
        }))
    }

    fn touch(s: &mut MState, id: &str) {
        s.n += 1;
        s.seq += 1;
        let (n, seq) = (s.n, s.seq);
        if let Some(e) = s.events.get_mut(id) {
            e["@odata.etag"] = json!(format!("W/\"{n}\""));
            e["lastModifiedDateTime"] = json!(stamp(n));
        }
        s.mod_seq.insert(id.to_string(), seq);
    }

    fn fresh_id(s: &mut MState) -> String {
        s.next_id += 1;
        format!("AAMkev{:04}", s.next_id)
    }

    /// Another client creates an event (a single one, or a series when `recurrence` is set). Returns its id.
    pub fn remote_create(&self, ev: Value) -> String {
        Self::create(&mut self.0.borrow_mut(), ev, false)
    }

    fn create(s: &mut MState, mut ev: Value, by_api: bool) -> String {
        let id = Self::fresh_id(s);
        ev["id"] = json!(id);
        ev["iCalUId"] = json!(format!("040000008200E000{id}"));
        ev["createdDateTime"] = json!(stamp(s.n));
        ev["type"] = json!(if ev.get("recurrence").is_some_and(|r| !r.is_null()) {
            "seriesMaster"
        } else {
            "singleInstance"
        });
        ev["isCancelled"] = json!(false);
        ev["isOrganizer"] = json!(true);
        ev["organizer"] =
            json!({"emailAddress": {"name": "Owner", "address": "owner@example.test"}});
        if by_api {
            ev["isOnlineMeeting"] = json!(false);
        }
        ev.as_object_mut().unwrap().remove("transactionId");
        if ev.get("originalStartTimeZone").is_none() {
            ev["originalStartTimeZone"] = ev
                .pointer("/start/timeZone")
                .cloned()
                .unwrap_or_else(|| json!("UTC"));
        }
        if by_api && has_guests(&ev) {
            s.would_notify += 1;
        }
        s.events.insert(id.clone(), ev);
        Self::touch(s, &id);
        id
    }

    pub fn remote_patch(&self, id: &str, body: Value) {
        let mut s = self.0.borrow_mut();
        let mut e = s.events.get(id).cloned().unwrap();
        merge_ext(&mut e, &body);
        let mut b = body.clone();
        b.as_object_mut()
            .unwrap()
            .remove("singleValueExtendedProperties");
        merge(&mut e, &b);
        s.events.insert(id.to_string(), e);
        Self::touch(&mut s, id);
    }

    pub fn remote_delete(&self, id: &str) {
        Self::remove(&mut self.0.borrow_mut(), id);
    }

    fn remove(s: &mut MState, id: &str) {
        let kids: Vec<String> = s
            .events
            .iter()
            .filter(|(_, e)| e["seriesMasterId"] == id)
            .map(|(k, _)| k.clone())
            .collect();
        for k in kids.into_iter().chain([id.to_string()]) {
            s.events.remove(&k);
            s.seq += 1;
            let seq = s.seq;
            s.removed.push((seq, k));
        }
        s.cancelled.remove(id);
    }

    /// Another client deletes one occurrence of a series (`at` is its nominal start).
    pub fn remote_cancel_occurrence(&self, master: &str, at: &str) {
        Self::cancel_occurrence(&mut self.0.borrow_mut(), master, at);
    }

    fn cancel_occurrence(s: &mut MState, master: &str, at: &str) {
        s.cancelled
            .entry(master.to_string())
            .or_default()
            .insert(at.to_string());
        s.seq += 1;
        let seq = s.seq;
        s.removed
            .push((seq, format!("occ.{master}.{}", at.replace(['-', ':'], ""))));
        Self::touch(s, master);
    }

    /// Another client moves or edits one occurrence: an exception event is made. Returns its id.
    pub fn remote_exception(&self, master: &str, at: &str, body: Value) -> String {
        let mut s = self.0.borrow_mut();
        Self::make_exception(&mut s, master, at, body)
    }

    fn make_exception(s: &mut MState, master: &str, at: &str, body: Value) -> String {
        let m = s.events.get(master).cloned().unwrap();
        let occ = Self::occurrence(&m, parse_dt(at));
        let mut x = occ;
        let id = Self::fresh_id(s);
        x["id"] = json!(id);
        x["type"] = json!("exception");
        x["originalStart"] = json!(format!("{at}Z"));
        merge_ext(&mut x, &body);
        let mut b = body;
        b.as_object_mut()
            .unwrap()
            .remove("singleValueExtendedProperties");
        merge(&mut x, &b);
        s.events.insert(id.clone(), x);
        Self::touch(s, &id);
        Self::touch(s, master);
        id
    }

    pub fn event(&self, id: &str) -> Option<Value> {
        self.0.borrow().events.get(id).cloned()
    }

    pub fn ids(&self) -> Vec<String> {
        self.0.borrow().events.keys().cloned().collect()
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

    pub fn fail_next(&self, status: u16, code: &'static str, retry: Option<u32>) {
        self.0.borrow_mut().fail.push_back((status, code, retry));
    }

    // ------------------------------------------------------------------------------------------------ series

    /// The zone a series really lives in: a hidden `_zone` of the test (the truth, when the labels are not resolvable), else the range's
    /// `recurrenceTimeZone`, else the zone the event was written in. Occurrences keep their wall time there across clock changes.
    fn zone_of(m: &Value) -> chrono_tz::Tz {
        m["_zone"]
            .as_str()
            .or_else(|| m["recurrence"]["range"]["recurrenceTimeZone"].as_str())
            .or_else(|| m["originalStartTimeZone"].as_str())
            .and_then(|z| z.parse().ok())
            .unwrap_or(chrono_tz::UTC)
    }

    /// The nominal starts (UTC) of a series inside `[from, to)`, cancelled ones left out.
    fn nominal_starts(
        m: &Value,
        cancelled: &BTreeSet<String>,
        from: DateTime<Utc>,
        to: DateTime<Utc>,
    ) -> Vec<NaiveDateTime> {
        let tz = Self::zone_of(m);
        let start = tz
            .from_utc_datetime(&parse_dt(m["start"]["dateTime"].as_str().unwrap()))
            .naive_local();
        let pat = &m["recurrence"]["pattern"];
        let rng = &m["recurrence"]["range"];
        let interval = pat["interval"].as_i64().unwrap_or(1).max(1);
        let days: Vec<String> = pat["daysOfWeek"]
            .as_array()
            .map(|a| {
                a.iter()
                    .filter_map(|d| d.as_str().map(str::to_string))
                    .collect()
            })
            .unwrap_or_default();
        let max = rng["numberOfOccurrences"].as_u64().map(|n| n as usize);
        let until = rng["endDate"]
            .as_str()
            .map(|d| chrono::NaiveDate::parse_from_str(d, "%Y-%m-%d").unwrap());
        let mut out = vec![];
        let mut count = 0usize;
        let mut day = start.date();
        let first_monday =
            start.date() - Duration::days(i64::from(start.date().weekday().num_days_from_monday()));
        for _ in 0..4000 {
            if until.is_some_and(|u| day > u)
                || day.and_hms_opt(0, 0, 0).unwrap().and_utc() >= to + Duration::days(1)
            {
                break;
            }
            let hit = match pat["type"].as_str().unwrap() {
                "daily" => (day - start.date()).num_days() % interval == 0,
                "weekly" => {
                    let wk = (day - first_monday).num_days() / 7;
                    wk % interval == 0 && days.iter().any(|d| d == dayname(day.weekday()))
                }
                _ => false,
            };
            if hit {
                count += 1;
                if max.is_some_and(|m| count > m) {
                    break;
                }
                if let Some(t) = tz
                    .from_local_datetime(&day.and_time(start.time()))
                    .earliest()
                    .map(|d| d.naive_utc())
                {
                    let u = t.and_utc();
                    if !cancelled.contains(&nominal(t)) && u >= from && u < to {
                        out.push(t);
                    }
                }
            }
            day += Duration::days(1);
        }
        out
    }

    fn occurrence(m: &Value, at: NaiveDateTime) -> Value {
        let ms = parse_dt(m["start"]["dateTime"].as_str().unwrap());
        let me = parse_dt(m["end"]["dateTime"].as_str().unwrap());
        let (s, e) = (at, at + (me - ms));
        let mut o = m.clone();
        let id = m["id"].as_str().unwrap();
        o.as_object_mut().unwrap().remove("recurrence");
        o["id"] = json!(format!("occ.{id}.{}", nominal(at).replace(['-', ':'], "")));
        o["type"] = json!("occurrence");
        o["seriesMasterId"] = json!(id);
        o["start"] = json!({"dateTime": format!("{}.0000000", nominal(s)), "timeZone": "UTC"});
        o["end"] = json!({"dateTime": format!("{}.0000000", nominal(e)), "timeZone": "UTC"});
        o["@odata.etag"] = json!(format!(
            "{}~{}",
            m["@odata.etag"].as_str().unwrap(),
            nominal(at)
        ));
        o.as_object_mut()
            .unwrap()
            .remove("singleValueExtendedProperties");
        o
    }

    /// Every item of the window as a calendar view lists it: singles, occurrences, exceptions.
    fn visible(
        s: &MState,
        from: DateTime<Utc>,
        to: DateTime<Utc>,
        only: Option<&BTreeSet<String>>,
    ) -> Vec<Value> {
        let mut out = vec![];
        let none = BTreeSet::new();
        for (id, e) in &s.events {
            match e["type"].as_str() {
                Some("singleInstance") => {
                    let st = parse_dt(e["start"]["dateTime"].as_str().unwrap()).and_utc();
                    if st >= from && st < to && only.is_none_or(|o| o.contains(id)) {
                        out.push(Self::strip_ext(e));
                    }
                }
                Some("seriesMaster") => {
                    if only.is_some_and(|o| !o.contains(id)) {
                        continue;
                    }
                    let c = s.cancelled.get(id).unwrap_or(&none);
                    let excs: Vec<&Value> = s
                        .events
                        .values()
                        .filter(|x| x["seriesMasterId"] == id.as_str())
                        .collect();
                    let replaced: BTreeSet<String> = excs
                        .iter()
                        .map(|x| nominal(parse_dt(x["originalStart"].as_str().unwrap())))
                        .collect();
                    for t in Self::nominal_starts(e, c, from, to) {
                        if !replaced.contains(&nominal(t)) {
                            out.push(Self::occurrence(e, t));
                        }
                    }
                    for x in excs {
                        let st = parse_dt(x["start"]["dateTime"].as_str().unwrap()).and_utc();
                        if st >= from && st < to {
                            out.push(Self::strip_ext(x));
                        }
                    }
                }
                _ => {}
            }
        }
        out
    }

    fn strip_ext(e: &Value) -> Value {
        let mut e = e.clone();
        e.as_object_mut()
            .unwrap()
            .remove("singleValueExtendedProperties");
        e
    }

    fn resolve(s: &MState, id: &str) -> Option<Value> {
        if let Some(e) = s.events.get(id) {
            return Some(e.clone());
        }
        let rest = id.strip_prefix("occ.")?;
        let (m, ts) = rest.rsplit_once('.')?;
        let master = s.events.get(m)?;
        let at = NaiveDateTime::parse_from_str(ts, "%Y%m%dT%H%M%S").ok()?;
        if s.cancelled.get(m).is_some_and(|c| c.contains(&nominal(at))) {
            return None;
        }
        Some(Self::occurrence(master, at))
    }

    // ------------------------------------------------------------------------------------------------ http

    fn reply(status: u16, body: Value) -> SyncResponse {
        SyncResponse {
            status,
            headers: vec![],
            body: serde_json::to_vec(&body).unwrap(),
        }
    }

    fn error(status: u16, code: &str, retry: Option<u32>) -> SyncResponse {
        let mut r = Self::reply(status, json!({"error": {"code": code, "message": "x"}}));
        if let Some(t) = retry {
            r.headers.push(("Retry-After".into(), t.to_string()));
        }
        r
    }

    fn page(
        s: &MState,
        base_q: &str,
        next_q: &str,
        items: Vec<Value>,
        skip: usize,
        delta: Option<u64>,
    ) -> SyncResponse {
        let end = (skip + s.page_size).min(items.len());
        let mut body = json!({"value": items[skip..end].to_vec()});
        if end < items.len() {
            body["@odata.nextLink"] = json!(format!(
                "{GRAPH}/me/calendars/{CAL}/calendarView/delta?{next_q}&$skiptoken={end}"
            ));
        } else if let Some(k) = delta {
            body["@odata.deltaLink"] = json!(format!(
                "{GRAPH}/me/calendars/{CAL}/calendarView/delta?{base_q}&$deltatoken=D{k}"
            ));
        }
        Self::reply(200, body)
    }
}

fn query(url: &str) -> (String, BTreeMap<String, String>) {
    let (path, q) = url.split_once('?').unwrap_or((url, ""));
    let mut m = BTreeMap::new();
    for kv in q.split('&').filter(|x| !x.is_empty()) {
        let (k, v) = kv.split_once('=').unwrap_or((kv, ""));
        m.insert(pct_decode(k), pct_decode(v));
    }
    (path.to_string(), m)
}

impl SyncTransport for FakeGraph {
    fn send(&self, req: &SyncRequest) -> Result<SyncResponse, SyncTransportError> {
        let mut s = self.0.borrow_mut();
        let (path, q) = query(req.url());
        let path = path.strip_prefix(GRAPH).unwrap_or(&path).to_string();
        let shown: Vec<String> = q
            .iter()
            .map(|(k, v)| {
                if k == "$expand" {
                    format!("{k}=ext")
                } else {
                    format!("{k}={v}")
                }
            })
            .collect();
        let cond = req
            .header("If-Match")
            .map(|v| format!(" if-match={v}"))
            .unwrap_or_default();
        let grant = req
            .granted_link()
            .map(|l| format!(" grant={l}"))
            .unwrap_or_default();
        let sep = if shown.is_empty() { "" } else { "?" };
        s.lines.push(format!(
            "{} {}{}{}{}{}",
            req.verb().as_str(),
            pct_decode(&path),
            sep,
            shown.join("&"),
            cond,
            grant
        ));
        if req.header("Authorization") != Some(&format!("Bearer {}", s.token_ok)) {
            return Ok(Self::error(401, "InvalidAuthenticationToken", None));
        }
        if let Some((status, code, ra)) = s.fail.pop_front() {
            return Ok(Self::error(status, code, ra));
        }
        let body: Option<Value> =
            (!req.body().is_empty()).then(|| serde_json::from_slice(req.body()).unwrap());
        let verb = req.verb().as_str();
        let line = s.lines.last().cloned().unwrap_or_default();
        if verb != "GET"
            && let Some(b) = &body
        {
            s.bodies.push((line, b.clone()));
        }
        let parts: Vec<String> = path.trim_matches('/').split('/').map(pct_decode).collect();
        let p: Vec<&str> = parts.iter().map(String::as_str).collect();
        Ok(match (verb, p.as_slice()) {
            ("GET", ["me", "calendars", c]) if *c == CAL => Self::reply(
                200,
                json!({"id": CAL, "name": "Work", "canEdit": s.can_edit}),
            ),
            ("GET", ["me", "calendars", c, "calendarView", "delta"]) if *c == CAL => {
                let from = DateTime::parse_from_rfc3339(&q["startDateTime"])
                    .unwrap()
                    .with_timezone(&Utc);
                let to = DateTime::parse_from_rfc3339(&q["endDateTime"])
                    .unwrap()
                    .with_timezone(&Utc);
                let base_q = format!(
                    "startDateTime={}&endDateTime={}",
                    q["startDateTime"], q["endDateTime"]
                );
                let skip: usize = q
                    .get("$skiptoken")
                    .and_then(|x| x.parse().ok())
                    .unwrap_or(0);
                let since: Option<u64> = match q.get("$deltatoken") {
                    Some(t) => match t.strip_prefix('D').and_then(|x| x.parse::<u64>().ok()) {
                        Some(k) if k >= s.expire_before => Some(k),
                        _ => return Ok(Self::error(410, "syncStateNotFound", None)),
                    },
                    None => None,
                };
                let items = match since {
                    None => Self::visible(&s, from, to, None),
                    Some(k) => {
                        let touched: BTreeSet<String> = s
                            .mod_seq
                            .iter()
                            .filter(|(id, q)| **q > k && s.events.contains_key(*id))
                            .map(|(id, _)| id.clone())
                            .collect();
                        let masters: BTreeSet<String> = touched
                            .iter()
                            .map(|id| {
                                s.events[id]["seriesMasterId"]
                                    .as_str()
                                    .map_or(id.clone(), str::to_string)
                            })
                            .collect();
                        let mut v = Self::visible(&s, from, to, Some(&masters));
                        for (q, id) in &s.removed {
                            if *q > k {
                                v.push(json!({"id": id, "@removed": {"reason": "deleted"}}));
                            }
                        }
                        v
                    }
                };
                let dq = since.map_or(base_q.clone(), |k| format!("{base_q}&$deltatoken=D{k}"));
                let seq = s.seq;
                Self::page(&s, &base_q, &dq, items, skip, Some(seq))
            }
            ("GET", ["me", "events", id]) => match Self::resolve(&s, id) {
                Some(mut e) => {
                    if !q.contains_key("$expand") {
                        e = Self::strip_ext(&e);
                    }
                    Self::reply(200, e)
                }
                None => Self::error(404, "ErrorItemNotFound", None),
            },
            ("GET", ["me", "events", id, "instances"]) => {
                let from = DateTime::parse_from_rfc3339(&q["startDateTime"])
                    .unwrap()
                    .with_timezone(&Utc);
                let to = DateTime::parse_from_rfc3339(&q["endDateTime"])
                    .unwrap()
                    .with_timezone(&Utc);
                if !s.events.contains_key(*id) {
                    return Ok(Self::error(404, "ErrorItemNotFound", None));
                }
                let only: BTreeSet<String> = [(*id).to_string()].into();
                let v = Self::visible(&s, from, to, Some(&only));
                Self::reply(200, json!({"value": v}))
            }
            ("POST", ["me", "calendars", c, "events"]) if *c == CAL => {
                if !s.can_edit {
                    return Ok(Self::error(403, "ErrorAccessDenied", None));
                }
                let mut b = body.unwrap();
                if let Some(t) = b
                    .get("transactionId")
                    .and_then(Value::as_str)
                    .map(str::to_string)
                {
                    if let Some(id) = s.transactions.get(&t).cloned() {
                        let e = s.events[&id].clone();
                        return Ok(Self::reply(201, e));
                    }
                    let id = Self::create(&mut s, b.take(), true);
                    s.transactions.insert(t, id.clone());
                    return Ok(Self::reply(201, s.events[&id].clone()));
                }
                let id = Self::create(&mut s, b, true);
                Self::reply(201, s.events[&id].clone())
            }
            ("PATCH", ["me", "events", id]) => {
                let Some(cur) = Self::resolve(&s, id) else {
                    return Ok(Self::error(404, "ErrorItemNotFound", None));
                };
                if let Some(m) = req.header("If-Match")
                    && cur["@odata.etag"].as_str() != Some(m)
                {
                    return Ok(Self::error(412, "ErrorIrresolvableConflict", None));
                }
                let b = body.unwrap();
                if has_guests(&cur) || has_guests(&b) {
                    s.would_notify += 1;
                }
                if s.events.contains_key(*id) {
                    let mut e = s.events[*id].clone();
                    merge_ext(&mut e, &b);
                    let mut bb = b.clone();
                    bb.as_object_mut()
                        .unwrap()
                        .remove("singleValueExtendedProperties");
                    merge(&mut e, &bb);
                    if e["type"] == "seriesMaster" && e.get("recurrence").is_none() {
                        e["type"] = json!("singleInstance");
                    }
                    s.events.insert((*id).to_string(), e);
                    Self::touch(&mut s, id);
                    Self::reply(200, s.events[*id].clone())
                } else {
                    // an occurrence becomes an exception
                    let rest = id.strip_prefix("occ.").unwrap();
                    let (m, ts) = rest.rsplit_once('.').unwrap();
                    let at = nominal(NaiveDateTime::parse_from_str(ts, "%Y%m%dT%H%M%S").unwrap());
                    let xid = Self::make_exception(&mut s, m, &at, b);
                    Self::reply(200, s.events[&xid].clone())
                }
            }
            ("DELETE", ["me", "events", id]) => {
                let Some(cur) = Self::resolve(&s, id) else {
                    return Ok(Self::error(404, "ErrorItemNotFound", None));
                };
                if let Some(m) = req.header("If-Match")
                    && cur["@odata.etag"].as_str() != Some(m)
                {
                    return Ok(Self::error(412, "ErrorIrresolvableConflict", None));
                }
                if has_guests(&cur) {
                    s.would_notify += 1;
                }
                if s.events.contains_key(*id) {
                    if cur["type"] == "exception" {
                        let m = cur["seriesMasterId"].as_str().unwrap().to_string();
                        let at = nominal(parse_dt(cur["originalStart"].as_str().unwrap()));
                        Self::remove(&mut s, id);
                        Self::cancel_occurrence(&mut s, &m, &at);
                    } else {
                        Self::remove(&mut s, id);
                    }
                } else {
                    let rest = id.strip_prefix("occ.").unwrap();
                    let (m, ts) = rest.rsplit_once('.').unwrap();
                    let at = nominal(NaiveDateTime::parse_from_str(ts, "%Y%m%dT%H%M%S").unwrap());
                    Self::cancel_occurrence(&mut s, m, &at);
                }
                SyncResponse {
                    status: 204,
                    headers: vec![],
                    body: vec![],
                }
            }
            _ => Self::error(400, "BadRequest", None),
        })
    }
}

/// An hour-long single event `days` from the test clock, invented text. `at` is the hour of day (UTC).
pub fn single(subject: &str, days: i64, hour: u32) -> Value {
    let d = (Utc.with_ymd_and_hms(2026, 12, 24, hour, 0, 0).unwrap() + Duration::days(days))
        .naive_utc();
    json!({
        "subject": subject,
        "body": {"contentType": "text", "content": ""},
        "location": {"displayName": ""},
        "isAllDay": false,
        "start": {"dateTime": format!("{}.0000000", nominal(d)), "timeZone": "UTC"},
        "end": {"dateTime": format!("{}.0000000", nominal(d + Duration::hours(1))), "timeZone": "UTC"},
        "showAs": "busy",
        "sensitivity": "normal",
        "attendees": [],
    })
}

/// A weekly series of 5 (Mondays) starting `days` from the test clock.
pub fn weekly(subject: &str, days: i64, hour: u32) -> Value {
    let mut e = single(subject, days, hour);
    let d = parse_dt(e["start"]["dateTime"].as_str().unwrap());
    e["recurrence"] = json!({
        "pattern": {"type": "weekly", "interval": 1, "daysOfWeek": [dayname(d.weekday())], "firstDayOfWeek": "monday"},
        "range": {"type": "numbered", "startDate": d.date().format("%Y-%m-%d").to_string(), "numberOfOccurrences": 5}
    });
    e
}
