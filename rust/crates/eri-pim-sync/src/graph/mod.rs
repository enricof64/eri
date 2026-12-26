// SPDX-License-Identifier: MPL-2.0
//! The Microsoft Graph calendar adapter (v1.0): one remote calendar (`/me/calendars/{id}`), read with the delta query of its
//! `calendarView` (a `deltaLink` and a window of the last 30 days plus two years ahead), written with conditional `POST`, `PATCH` and
//! `DELETE` (`If-Match` with the event's `@odata.etag`).
//!
//! * **The unit.** The engine's object is one iCalendar object; Graph keeps the series master and each exception as separate events and
//!   lists a series' occurrences expanded. The adapter groups them by master on the way in and splits them on the way out.
//!   [`RemoteId`] is the master's event id; [`RemoteVersion`] is the sorted JSON of `id -> etag` for the master and its exceptions
//!   (and a digest of the cancelled occurrences), so a write can send each event its own `If-Match`.
//! * **Cancelled occurrences** are not listed by Graph: the adapter expands the series' own rule over the window and calls every
//!   occurrence that Graph no longer has an `EXDATE`. Beyond the window nothing is known, and nothing is written.
//! * **No quiet write exists.** Unlike Google's `sendUpdates=none`, Graph sends the invitations, updates and cancellations of an event
//!   that has attendees as part of the write, and has no switch to prevent it. So this adapter declares
//!   `can_suppress_notifications: false` and the engine's rule for that case applies: an event with guests is written only for a
//!   change made by a person, and is **held** until the person confirms that very change (or the link says `remote_schedules` or
//!   `pass_through`); deleting an event that had guests is held the same way. Events without guests are written without any
//!   notification. ERI never asks Graph to notify anybody and never sets the guests' answers (`status` is Graph's own).
//! * **Untouched what ERI does not own.** Writes are `PATCH` of the fields that differ, never a replacement; `isOnlineMeeting`,
//!   `onlineMeeting`, reminders, `organizer`, categories and anything else Graph owns are in no body. An event that somebody else
//!   organises (`isOrganizer` false, with guests) is read-only here: a guest may not change it.
//! * **Identity.** An event ERI creates carries `eriUid` (a private extended property, with the zone it was written in and the
//!   extras Graph has no field for) and a deterministic `transactionId`, so a retried create lands on the same event.
//! * **Credentials** come from a [`TokenSource`] (a short-lived access token minted where the sealed refresh token lives). A `401`
//!   asks for a fresh one once, then stops the link (`Auth`).
//! * **Limits.** `429`/`503`/`504` carry `Retry-After` into the engine's pause. Errors are codes: never a URL, a header, a token or a
//!   body. Changes in the delta are followed only on the origin of the configured base.

mod convert;

use crate::adapter::{
    AdapterError, Capabilities, ChangesRequest, DeleteRequest, Precondition, PutRequest,
    RemoteCalendar, WriteAck,
};
use crate::google::TokenSource;
use crate::google::convert::When;
use crate::grant::WriteGrant;
use crate::merge;
use crate::transport::{
    ReadVerb, SyncRequest, SyncResponse, SyncTransport, WriteVerb, join, origin_of,
};
use crate::types::{RemoteCursor, RemoteDelta, RemoteId, RemoteObject, RemoteVersion};
use chrono::{DateTime, Duration, NaiveDate, Utc};
use convert::{
    body_of, changed_fields, echo_marker, event_when, exception_key, expand, group_components,
    is_cancelled, master_start, original_start, query_time, render_group, stamped, strip_nulls,
    transaction_id,
};
use serde_json::{Value, json};
use std::cell::Cell;
use std::collections::{BTreeMap, BTreeSet};

pub const API_BASE: &str = "https://graph.microsoft.com/v1.0";

const MAX_PAGES: usize = 400;
/// how far ahead the read window reaches
pub const FUTURE_DAYS: i64 = 730;
/// when the window of a delta link ends sooner than this, the next read starts a new window (a full read)
const REFRESH_DAYS: i64 = 365;
/// how many ids missing from a full read are asked for one by one before being called deleted
const VERIFY_CAP: usize = 100;
const MAX_OCCURRENCES: usize = 5000;

pub struct GraphAdapter<'t> {
    transport: &'t dyn SyncTransport,
    tokens: &'t dyn TokenSource,
    base: String,
    calendar: String,
    now: DateTime<Utc>,
    /// `Some(true)` once `canEdit` says we may write
    writable: Cell<Option<bool>>,
}

struct Group {
    master: Value,
    exceptions: Vec<Value>,
    cancelled: Vec<When>,
}

fn sv<'a>(v: &'a Value, k: &str) -> Option<&'a str> {
    v.get(k).and_then(Value::as_str)
}

fn etag(v: &Value) -> Option<&str> {
    sv(v, "@odata.etag")
}

fn version_of(pairs: &[(&str, &str)], cancelled: &[When]) -> RemoteVersion {
    let mut m: BTreeMap<String, String> = pairs
        .iter()
        .map(|(a, b)| ((*a).to_string(), (*b).to_string()))
        .collect();
    if !cancelled.is_empty() {
        let mut keys: Vec<String> = cancelled.iter().map(When::key).collect();
        keys.sort();
        m.insert("~cancelled".into(), keys.join(","));
    }
    RemoteVersion(serde_json::to_string(&m).unwrap_or_default())
}

impl Group {
    fn version(&self) -> RemoteVersion {
        let mut pairs: Vec<(&str, &str)> = vec![];
        for e in std::iter::once(&self.master).chain(self.exceptions.iter()) {
            if let (Some(id), Some(et)) = (sv(e, "id"), etag(e)) {
                pairs.push((id, et));
            }
        }
        version_of(&pairs, &self.cancelled)
    }
}

fn decode(v: &RemoteVersion) -> BTreeMap<String, String> {
    serde_json::from_str(&v.0).unwrap_or_default()
}

fn pct(s: &str) -> String {
    let mut o = String::with_capacity(s.len());
    for b in s.bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'-' | b'.' | b'_' | b'~') {
            o.push(b as char);
        } else {
            o.push_str(&format!("%{b:02X}"));
        }
    }
    o
}

fn map_status(r: &SyncResponse, list: bool) -> AdapterError {
    let retry = r.header("Retry-After").and_then(|v| v.trim().parse().ok());
    match r.status {
        401 => AdapterError::Auth,
        403 => AdapterError::Permanent("forbidden".into()),
        404 => AdapterError::NotFound,
        409 | 412 => AdapterError::PreconditionFailed,
        // 410 is "the delta state is gone" on a listing and "already deleted" anywhere else
        410 if list => AdapterError::SyncTokenInvalid,
        410 => AdapterError::NotFound,
        429 | 503 | 504 => AdapterError::RateLimited {
            retry_after_secs: retry,
        },
        500..=599 => AdapterError::Transient("server_error".into()),
        s => AdapterError::Permanent(format!("status_{s}")),
    }
}

fn end_of(day: &str) -> Option<NaiveDate> {
    NaiveDate::parse_from_str(day, "%Y%m%d").ok()
}

impl<'t> GraphAdapter<'t> {
    pub fn new(
        transport: &'t dyn SyncTransport,
        tokens: &'t dyn TokenSource,
        calendar_id: &str,
        now: DateTime<Utc>,
    ) -> GraphAdapter<'t> {
        GraphAdapter::with_base(transport, tokens, calendar_id, now, API_BASE)
    }

    /// For tests and for a Graph-compatible endpoint (a national cloud): another base URL.
    pub fn with_base(
        transport: &'t dyn SyncTransport,
        tokens: &'t dyn TokenSource,
        calendar_id: &str,
        now: DateTime<Utc>,
        base: &str,
    ) -> GraphAdapter<'t> {
        GraphAdapter {
            transport,
            tokens,
            base: base.trim_end_matches('/').to_string(),
            calendar: calendar_id.to_string(),
            now,
            writable: Cell::new(None),
        }
    }

    fn window_end(&self) -> DateTime<Utc> {
        self.now + Duration::days(FUTURE_DAYS)
    }

    fn window_from(&self) -> DateTime<Utc> {
        self.now - Duration::days(30)
    }

    fn calendar_url(&self, path: &str) -> String {
        format!("{}/me/calendars/{}{path}", self.base, pct(&self.calendar))
    }

    fn event_url(&self, id: &str) -> String {
        format!("{}/me/events/{}", self.base, pct(id))
    }

    /// A link the server gave (next page, delta): only on the origin of the configured base.
    fn followed(&self, link: &str) -> Result<String, AdapterError> {
        let origin =
            origin_of(&self.base).ok_or_else(|| AdapterError::Permanent("bad_url".into()))?;
        join(&origin, link).ok_or_else(|| AdapterError::Permanent("off_origin".into()))
    }

    fn headers(tok: &str, body: bool, extra: &[(&str, String)]) -> Vec<(String, String)> {
        let mut h = vec![
            ("Authorization".to_string(), format!("Bearer {tok}")),
            ("User-Agent".to_string(), "eri-pim-sync".to_string()),
            ("Accept".to_string(), "application/json".to_string()),
            (
                "Prefer".to_string(),
                "outlook.timezone=\"UTC\", odata.maxpagesize=100".to_string(),
            ),
        ];
        if body {
            h.push((
                "Content-Type".to_string(),
                "application/json; charset=utf-8".to_string(),
            ));
        }
        for (k, v) in extra {
            h.push(((*k).to_string(), v.clone()));
        }
        h
    }

    fn send_with(&self, build: impl Fn(&str) -> SyncRequest) -> Result<SyncResponse, AdapterError> {
        let mut fresh = false;
        loop {
            let tok = self.tokens.token(fresh)?;
            let r = self
                .transport
                .send(&build(&tok))
                .map_err(|e| match e.0.as_str() {
                    "tls_not_supported" | "bad_url" | "bad_header" => AdapterError::Permanent(e.0),
                    _ => AdapterError::Transient(e.0),
                })?;
            if r.status == 401 && !fresh {
                fresh = true;
                continue;
            }
            return Ok(r);
        }
    }

    fn get_json(&self, url: String, list: bool) -> Result<Value, AdapterError> {
        let r = self.send_with(|tok| {
            SyncRequest::read(
                ReadVerb::Get,
                url.clone(),
                Self::headers(tok, false, &[]),
                vec![],
            )
        })?;
        if r.status != 200 {
            return Err(map_status(&r, list));
        }
        serde_json::from_slice(&r.body).map_err(|_| AdapterError::Permanent("bad_json".into()))
    }

    fn write_json(
        &self,
        grant: &WriteGrant,
        verb: WriteVerb,
        url: String,
        extra: &[(&str, String)],
        body: Option<&Value>,
    ) -> Result<SyncResponse, AdapterError> {
        let bytes = body.map_or_else(Vec::new, |b| serde_json::to_vec(b).unwrap_or_default());
        self.send_with(|tok| {
            SyncRequest::write(
                grant,
                verb,
                url.clone(),
                Self::headers(tok, body.is_some(), extra),
                bytes.clone(),
            )
        })
    }

    /// Every item behind `first`, following `@odata.nextLink`, and the `@odata.deltaLink` of the last page.
    fn pages(&self, first: String) -> Result<(Vec<Value>, Option<String>), AdapterError> {
        let mut items = vec![];
        let mut url = first;
        for _ in 0..MAX_PAGES {
            let v = self.get_json(url, true)?;
            if let Some(a) = v.get("value").and_then(Value::as_array) {
                items.extend(a.iter().cloned());
            }
            match sv(&v, "@odata.nextLink") {
                Some(n) => url = self.followed(n)?,
                None => return Ok((items, sv(&v, "@odata.deltaLink").map(str::to_string))),
            }
        }
        Err(AdapterError::Permanent("too_many_items".into()))
    }

    fn get_event(&self, id: &str) -> Result<Option<Value>, AdapterError> {
        let url = format!("{}?$expand={}", self.event_url(id), pct(&expand()));
        match self.get_json(url, false) {
            Ok(v) => Ok(Some(v)),
            Err(AdapterError::NotFound) => Ok(None),
            Err(e) => Err(e),
        }
    }

    /// The instances of a series inside `[from, to)`: occurrences and exceptions (a cancelled occurrence is not listed).
    fn instances(
        &self,
        master: &str,
        from: DateTime<Utc>,
        to: DateTime<Utc>,
    ) -> Result<Vec<Value>, AdapterError> {
        let url = format!(
            "{}/instances?startDateTime={}&endDateTime={}",
            self.event_url(master),
            pct(&query_time(from)),
            pct(&query_time(to))
        );
        Ok(self.pages(url)?.0)
    }

    /// The master `id` and everything of its series. `None` when it is gone.
    fn fetch_group(&self, id: &str) -> Result<Option<Group>, AdapterError> {
        let Some(mut m) = self.get_event(id)? else {
            return Ok(None);
        };
        // an id of an occurrence or an exception names its series
        if matches!(sv(&m, "type"), Some("occurrence" | "exception"))
            && let Some(mid) = sv(&m, "seriesMasterId").map(str::to_string)
        {
            m = match self.get_event(&mid)? {
                Some(x) => x,
                None => return Ok(None),
            };
        }
        if is_cancelled(&m) && sv(&m, "type") != Some("seriesMaster") {
            return Ok(None);
        }
        if sv(&m, "type") != Some("seriesMaster") {
            return Ok(Some(Group {
                master: m,
                exceptions: vec![],
                cancelled: vec![],
            }));
        }
        let mid = sv(&m, "id").unwrap_or(id).to_string();
        let (from, to) = (self.window_from(), self.window_end());
        let items = self.instances(&mid, from, to)?;
        let mstart = master_start(&m).ok_or_else(|| AdapterError::Permanent("bad_time".into()))?;
        let mut exceptions = vec![];
        let mut present: BTreeSet<String> = BTreeSet::new();
        for it in &items {
            match sv(it, "type") {
                Some("exception") => {
                    if let Some(k) = exception_key(it, &mstart) {
                        present.insert(k);
                    }
                    if let Some(xid) = sv(it, "id")
                        && let Some(full) = self.get_event(xid)?
                    {
                        exceptions.push(full);
                    }
                }
                _ => {
                    if let Some(w) = event_when(it, "start") {
                        present.insert(w.like(&mstart).key());
                    }
                }
            }
        }
        let cancelled = self.cancelled_of(&m, &mstart, &present, from, to)?;
        Ok(Some(Group {
            master: m,
            exceptions,
            cancelled,
        }))
    }

    /// The occurrences of the series' own rule, inside the window, that Graph no longer lists.
    fn cancelled_of(
        &self,
        master: &Value,
        mstart: &When,
        present: &BTreeSet<String>,
        from: DateTime<Utc>,
        to: DateTime<Utc>,
    ) -> Result<Vec<When>, AdapterError> {
        if master.get("recurrence").is_none_or(Value::is_null) {
            return Ok(vec![]);
        }
        // a zone that is not known cannot be expanded: no occurrence is called cancelled
        let Some(series) = convert::series_for_expansion(master) else {
            return Ok(vec![]);
        };
        let cal = convert::bare_series(&series).map_err(|c| AdapterError::Permanent(c.into()))?;
        let expected =
            eri_pim_core::recur::instances(&cal, from, to, chrono_tz::UTC, MAX_OCCURRENCES)
                .map_err(|_| AdapterError::Permanent("bad_recurrence".into()))?;
        let mut out = vec![];
        for i in expected {
            let w = if i.all_day {
                When::Date(i.start_utc.date_naive())
            } else {
                When::Utc(i.start_utc.naive_utc()).like(mstart)
            };
            if !present.contains(&w.key()) {
                out.push(w);
            }
        }
        out.sort_by_key(When::key);
        Ok(out)
    }

    fn writable(&self) -> Result<(), AdapterError> {
        if let Some(w) = self.writable.get() {
            return if w {
                Ok(())
            } else {
                Err(AdapterError::Unsupported("read_only_calendar".into()))
            };
        }
        let v = self
            .get_json(self.calendar_url(""), false)
            .map_err(|e| match e {
                AdapterError::NotFound => AdapterError::Permanent("calendar_not_found".into()),
                e => e,
            })?;
        let ok = v.get("canEdit").and_then(Value::as_bool) == Some(true);
        self.writable.set(Some(ok));
        if ok {
            Ok(())
        } else {
            Err(AdapterError::Unsupported("read_only_calendar".into()))
        }
    }

    // ------------------------------------------------------------------------------------------------------------ reading

    fn object_of(&self, g: &Group) -> Option<RemoteObject> {
        let ics = render_group(&g.master, &g.exceptions, &g.cancelled).ok()?;
        Some(RemoteObject {
            id: RemoteId(sv(&g.master, "id")?.to_string()),
            version: g.version(),
            ics,
        })
    }

    fn delta_url(&self, from: DateTime<Utc>) -> String {
        format!(
            "{}?startDateTime={}&endDateTime={}",
            self.calendar_url("/calendarView/delta"),
            pct(&query_time(from)),
            pct(&query_time(self.window_end()))
        )
    }

    fn cursor(&self, delta_link: &str) -> RemoteCursor {
        RemoteCursor(format!(
            "delta:{}:{delta_link}",
            self.window_end().format("%Y%m%d")
        ))
    }

    /// Group ids touched by a page of delta items, with the etag of a single event (so an unchanged one needs no request).
    fn dirty_of(items: &[Value]) -> (BTreeMap<String, Option<String>>, Vec<String>) {
        let mut dirty: BTreeMap<String, Option<String>> = BTreeMap::new();
        let mut removed = vec![];
        for it in items {
            let Some(id) = sv(it, "id") else { continue };
            if it.get("@removed").is_some() {
                removed.push(id.to_string());
                continue;
            }
            match sv(it, "seriesMasterId") {
                Some(m) => {
                    dirty.insert(m.to_string(), None);
                }
                None if sv(it, "type") == Some("seriesMaster") => {
                    dirty.insert(id.to_string(), None);
                }
                None => {
                    dirty.insert(id.to_string(), etag(it).map(str::to_string));
                }
            }
        }
        (dirty, removed)
    }

    fn collect(
        &self,
        dirty: &BTreeMap<String, Option<String>>,
        req: &ChangesRequest<'_>,
        changed: &mut Vec<RemoteObject>,
        removed: &mut Vec<RemoteId>,
        seen: &mut BTreeSet<String>,
    ) -> Result<(), AdapterError> {
        for (id, et) in dirty {
            let rid = RemoteId(id.clone());
            // a single event whose etag is the one we know has not changed
            if let (Some(et), Some(have)) = (et, req.known.get(&rid))
                && *have == version_of(&[(id.as_str(), et.as_str())], &[])
            {
                seen.insert(id.clone());
                continue;
            }
            match self.fetch_group(id)? {
                Some(g) => {
                    seen.insert(id.clone());
                    if req.known.get(&rid) == Some(&g.version()) {
                        continue;
                    }
                    if let Some(o) = self.object_of(&g) {
                        changed.push(o);
                    }
                }
                None => {
                    if req.known.contains_key(&rid) {
                        removed.push(rid);
                    }
                }
            }
        }
        Ok(())
    }

    fn full(&self, req: &ChangesRequest<'_>) -> Result<RemoteDelta, AdapterError> {
        let (items, link) = self.pages(self.delta_url(req.window.from))?;
        let (dirty, _) = Self::dirty_of(&items);
        let (mut changed, mut removed) = (vec![], vec![]);
        let mut seen = BTreeSet::new();
        self.collect(&dirty, req, &mut changed, &mut removed, &mut seen)?;
        // ids that are known and not listed: deleted, or only outside the window; ask before saying "deleted"
        let mut asked = 0usize;
        for (id, version) in req.known {
            if seen.contains(&id.0) || dirty.contains_key(&id.0) {
                continue;
            }
            if asked >= VERIFY_CAP {
                continue;
            }
            asked += 1;
            match self.fetch_group(&id.0)? {
                Some(g) => {
                    if g.version() != *version
                        && let Some(o) = self.object_of(&g)
                    {
                        changed.push(o);
                    }
                }
                None => removed.push(id.clone()),
            }
        }
        Ok(RemoteDelta {
            cursor: match link {
                Some(l) => self.cursor(&l),
                None => RemoteCursor(String::new()),
            },
            full: true,
            changed,
            removed,
        })
    }

    fn incremental(
        &self,
        since: &str,
        req: &ChangesRequest<'_>,
    ) -> Result<RemoteDelta, AdapterError> {
        let mut parts = since.splitn(3, ':');
        let (_, day, link) = (parts.next(), parts.next(), parts.next());
        let (Some(day), Some(link)) = (day.and_then(end_of), link) else {
            return self.full(req);
        };
        // the window of this delta link is about to end: start a new one
        if day - self.now.date_naive() < Duration::days(REFRESH_DAYS) {
            return self.full(req);
        }
        let (items, new_link) = self.pages(self.followed(link)?)?;
        let (dirty, gone) = Self::dirty_of(&items);
        let mut removed: Vec<RemoteId> = vec![];
        for id in &gone {
            let rid = RemoteId(id.clone());
            if req.known.contains_key(&rid) {
                if !dirty.contains_key(id) {
                    removed.push(rid);
                }
            } else {
                // an occurrence or an exception went: Graph does not say which series. A full read finds out.
                return self.full(req);
            }
        }
        let mut changed = vec![];
        let mut seen = BTreeSet::new();
        self.collect(&dirty, req, &mut changed, &mut removed, &mut seen)?;
        Ok(RemoteDelta {
            cursor: match new_link {
                Some(l) => RemoteCursor(format!("delta:{day}:{l}", day = day_str(day))),
                None => RemoteCursor(since.to_string()),
            },
            full: false,
            changed,
            removed,
        })
    }

    // ------------------------------------------------------------------------------------------------------------ writing

    fn patch(
        &self,
        grant: &WriteGrant,
        id: &str,
        et: Option<&str>,
        body: &Value,
    ) -> Result<(), AdapterError> {
        let extra: Vec<(&str, String)> = et
            .map(|e| vec![("If-Match", e.to_string())])
            .unwrap_or_default();
        let r = self.write_json(
            grant,
            WriteVerb::Patch,
            self.event_url(id),
            &extra,
            Some(body),
        )?;
        match r.status {
            200 | 204 => Ok(()),
            _ => Err(map_status(&r, false)),
        }
    }

    /// The instance of a series that replaces (or is) the occurrence at `orig`.
    fn find_instance(&self, master: &str, orig: &When) -> Result<Value, AdapterError> {
        let (from, to) = match orig {
            When::Date(d) => {
                let s = d.and_hms_opt(0, 0, 0).map(|n| n.and_utc());
                (s, s.map(|s| s + Duration::days(1)))
            }
            w => {
                let u = w.utc().map(|n| n.and_utc());
                (
                    u.map(|u| u - Duration::minutes(1)),
                    u.map(|u| u + Duration::minutes(1)),
                )
            }
        };
        let (Some(from), Some(to)) = (from, to) else {
            return Err(AdapterError::Permanent("bad_time".into()));
        };
        let key = orig.key();
        self.instances(master, from, to)?
            .into_iter()
            .find(|i| {
                !is_cancelled(i)
                    && (event_when(i, "start").is_some_and(|w| w.key() == key)
                        || sv(i, "originalStart").is_some_and(|_| {
                            original_start(i, orig).is_some_and(|o| o.key() == key)
                        }))
            })
            .ok_or_else(|| AdapterError::Permanent("instance_not_found".into()))
    }

    fn patch_instance(
        &self,
        grant: &WriteGrant,
        master: &str,
        orig: &When,
        body: &Value,
    ) -> Result<(), AdapterError> {
        let inst = self.find_instance(master, orig)?;
        let id =
            sv(&inst, "id").ok_or_else(|| AdapterError::Permanent("instance_not_found".into()))?;
        let mut b = body.clone();
        strip_nulls(&mut b);
        self.patch(grant, id, etag(&inst), &b)
    }

    fn cancel_instance(
        &self,
        grant: &WriteGrant,
        master: &str,
        orig: &When,
    ) -> Result<(), AdapterError> {
        let inst = self.find_instance(master, orig)?;
        let id =
            sv(&inst, "id").ok_or_else(|| AdapterError::Permanent("instance_not_found".into()))?;
        let extra: Vec<(&str, String)> = etag(&inst)
            .map(|e| vec![("If-Match", e.to_string())])
            .unwrap_or_default();
        let r = self.write_json(grant, WriteVerb::Delete, self.event_url(id), &extra, None)?;
        match r.status {
            200 | 204 => Ok(()),
            _ => Err(map_status(&r, false)),
        }
    }

    fn fresh_version(&self, id: &str) -> Option<RemoteVersion> {
        self.fetch_group(id).ok().flatten().map(|g| g.version())
    }

    fn in_window(&self, w: &When) -> bool {
        match w {
            When::Date(d) => {
                let t = d.and_hms_opt(0, 0, 0).map(|n| n.and_utc());
                t.is_some_and(|t| t >= self.window_from() && t < self.window_end())
            }
            w => w
                .utc()
                .map(|n| n.and_utc())
                .is_some_and(|t| t >= self.window_from() && t < self.window_end()),
        }
    }

    fn create(
        &self,
        grant: &WriteGrant,
        req: &PutRequest<'_>,
        parts: &Parts,
    ) -> Result<WriteAck, AdapterError> {
        let mut body = stamped(parts.master_body.clone(), &parts.master_marker);
        strip_nulls(&mut body);
        body["transactionId"] = json!(transaction_id(req.uid));
        let r = self.write_json(
            grant,
            WriteVerb::Post,
            self.calendar_url("/events"),
            &[],
            Some(&body),
        )?;
        if !matches!(r.status, 200 | 201) {
            return Err(map_status(&r, false));
        }
        let made: Value = serde_json::from_slice(&r.body)
            .map_err(|_| AdapterError::Permanent("bad_json".into()))?;
        let id = sv(&made, "id")
            .ok_or_else(|| AdapterError::Permanent("bad_json".into()))?
            .to_string();
        for (orig, b) in &parts.overrides {
            self.patch_instance(grant, &id, orig, b)?;
        }
        for w in parts.exdates.iter().filter(|w| self.in_window(w)) {
            self.cancel_instance(grant, &id, w)?;
        }
        let version = self.fresh_version(&id);
        Ok(WriteAck {
            id: RemoteId(id),
            version,
        })
    }

    fn replace(
        &self,
        grant: &WriteGrant,
        req: &PutRequest<'_>,
        have: &RemoteVersion,
        parts: &Parts,
    ) -> Result<WriteAck, AdapterError> {
        let g = self.fetch_group(&req.id.0)?.ok_or(AdapterError::NotFound)?;
        if g.version() != *have {
            return Err(AdapterError::PreconditionFailed);
        }
        let guests = g
            .master
            .get("attendees")
            .and_then(Value::as_array)
            .is_some_and(|a| !a.is_empty());
        if guests && g.master.get("isOrganizer").and_then(Value::as_bool) == Some(false) {
            return Err(AdapterError::Unsupported("read_only_event".into()));
        }
        let mid = sv(&g.master, "id").unwrap_or(&req.id.0).to_string();
        let mstart =
            master_start(&g.master).ok_or_else(|| AdapterError::Permanent("bad_time".into()))?;
        let (uid, cur) = group_components(&g.master, &g.exceptions, &g.cancelled)
            .map_err(|c| AdapterError::Permanent(c.into()))?;
        let cur_body = |c: &eri_pim_core::ical::Component, master: bool| {
            body_of(c, &uid, master).map_err(|c| AdapterError::Permanent(c.into()))
        };
        let mut live: BTreeMap<String, &Value> = BTreeMap::new();
        for x in &g.exceptions {
            if !is_cancelled(x)
                && let Some(k) = exception_key(x, &mstart)
            {
                live.insert(k, x);
            }
        }
        let want: BTreeSet<String> = parts
            .overrides
            .iter()
            .map(|(o, _)| o.like(&mstart).key())
            .collect();
        if live.keys().any(|k| !want.contains(k)) {
            return Err(AdapterError::Permanent(
                "exception_revert_unsupported".into(),
            ));
        }
        // the occurrences the object cancels (inside the window) against the ones Graph has already lost
        let desired: BTreeSet<String> = parts
            .exdates
            .iter()
            .filter(|w| self.in_window(w))
            .map(|w| w.like(&mstart).key())
            .collect();
        let current: BTreeSet<String> = g.cancelled.iter().map(When::key).collect();
        if current.iter().any(|k| !desired.contains(k)) {
            return Err(AdapterError::Permanent("exdate_revert_unsupported".into()));
        }
        let mut wrote = false;
        let master_cur = cur
            .iter()
            .find(|(k, _)| k.is_empty())
            .map(|(_, c)| cur_body(c, true))
            .transpose()?;
        if let Some(mc) = &master_cur
            && let Some(diff) = changed_fields(mc, &parts.master_body, &parts.master_marker)
        {
            let mut d = diff;
            strip_nulls_keep(&mut d, "recurrence");
            self.patch(grant, &mid, etag(&g.master), &d)?;
            wrote = true;
        }
        for (orig, b) in &parts.overrides {
            let key = orig.like(&mstart).key();
            match live.get(&key) {
                Some(x) => {
                    let cur_x = cur
                        .iter()
                        .find(|(k, _)| *k == key)
                        .map(|(_, c)| cur_body(c, false))
                        .transpose()?;
                    let marker = marker_of(b);
                    if let Some(cx) = cur_x
                        && let Some(d) = changed_fields(&cx, b, &marker)
                    {
                        let id = sv(x, "id").ok_or(AdapterError::NotFound)?;
                        self.patch(grant, id, etag(x), &d)?;
                        wrote = true;
                    }
                }
                None => {
                    self.patch_instance(grant, &mid, orig, b)?;
                    wrote = true;
                }
            }
        }
        for w in parts.exdates.iter().filter(|w| self.in_window(w)) {
            if !current.contains(&w.like(&mstart).key()) {
                self.cancel_instance(grant, &mid, w)?;
                wrote = true;
            }
        }
        let version = if wrote {
            self.fresh_version(&mid)
        } else {
            Some(g.version())
        };
        Ok(WriteAck {
            id: RemoteId(mid),
            version,
        })
    }
}

fn day_str(d: NaiveDate) -> String {
    d.format("%Y%m%d").to_string()
}

/// A PATCH keeps an explicit `null` for the fields where it means "clear": none here (a series becomes a single event only through a
/// body that says `recurrence: null`, which is what the diff carries).
fn strip_nulls_keep(v: &mut Value, keep: &str) {
    if let Value::Object(m) = v {
        m.retain(|k, x| k == keep || !x.is_null());
    }
}

fn marker_of(body: &Value) -> String {
    body.pointer("/singleValueExtendedProperties")
        .and_then(Value::as_array)
        .and_then(|a| {
            a.iter().find(|p| {
                p.get("id").and_then(Value::as_str)
                    == Some(convert::prop_id(convert::EXT_ECHO).as_str())
            })
        })
        .and_then(|p| p.get("value").and_then(Value::as_str))
        .unwrap_or("")
        .to_string()
}

/// An object split into the bodies of the Graph events it becomes.
struct Parts {
    master_body: Value,
    master_marker: String,
    /// (the instant each override replaces, its body with the marker)
    overrides: Vec<(When, Value)>,
    /// the occurrences the object cancels
    exdates: Vec<When>,
}

fn split(req: &PutRequest<'_>) -> Result<Parts, AdapterError> {
    let perm = |c: &str| AdapterError::Permanent(c.to_string());
    let parsed = merge::parse(req.ics).map_err(perm)?;
    let comps = parsed.components();
    if parsed.cal.items().iter().any(|c| c.name != "VEVENT") {
        return Err(AdapterError::Unsupported("not_an_event".into()));
    }
    let uid = parsed.uid().to_string();
    let master = comps.get("").ok_or_else(|| perm("no_master"))?;
    let master_body = body_of(master, &uid, true).map_err(perm)?;
    let mut exdates = vec![];
    for l in master.props.iter().filter(|l| l.name == "EXDATE") {
        for v in l.value.split(',').filter(|v| !v.trim().is_empty()) {
            let mut one = l.clone();
            one.value = v.trim().to_string();
            exdates.push(When::from_line(&one).map_err(perm)?);
        }
    }
    let mut overrides = vec![];
    for c in comps.iter().filter(|(k, _)| !k.is_empty()).map(|(_, c)| c) {
        let rid = c.prop("RECURRENCE-ID").ok_or_else(|| perm("bad_object"))?;
        let orig = When::from_line(rid).map_err(perm)?;
        let b = stamped(body_of(c, &uid, false).map_err(perm)?, &echo_marker(c));
        overrides.push((orig, b));
    }
    Ok(Parts {
        master_marker: echo_marker(master),
        master_body,
        overrides,
        exdates,
    })
}

impl RemoteCalendar for GraphAdapter<'_> {
    fn capabilities(&self) -> Capabilities {
        Capabilities {
            incremental: true,
            conditional_writes: true,
            // Graph notifies the guests of an event as part of the write and has no switch to prevent it (see the module doc)
            can_suppress_notifications: false,
            version_in_write_answer: true,
        }
    }

    fn changes(&self, req: &ChangesRequest<'_>) -> Result<RemoteDelta, AdapterError> {
        match req.since.map(|c| c.0.as_str()) {
            Some(c) if c.starts_with("delta:") => match self.incremental(c, req) {
                Err(AdapterError::SyncTokenInvalid) => self.full(req),
                r => r,
            },
            _ => self.full(req),
        }
    }

    fn put(&self, grant: &WriteGrant, req: &PutRequest<'_>) -> Result<WriteAck, AdapterError> {
        self.writable()?;
        let parts = split(req)?;
        match &req.precondition {
            Precondition::IfNoneMatch => self.create(grant, req, &parts),
            Precondition::IfMatch(v) => self.replace(grant, req, v, &parts),
        }
    }

    fn delete(&self, grant: &WriteGrant, req: &DeleteRequest<'_>) -> Result<(), AdapterError> {
        self.writable()?;
        let et = match &req.precondition {
            Precondition::IfMatch(v) => decode(v).get(&req.id.0).cloned(),
            Precondition::IfNoneMatch => None,
        };
        let extra: Vec<(&str, String)> = et.map(|e| vec![("If-Match", e)]).unwrap_or_default();
        let r = self.write_json(
            grant,
            WriteVerb::Delete,
            self.event_url(&req.id.0),
            &extra,
            None,
        )?;
        match r.status {
            200 | 204 => Ok(()),
            _ => Err(map_status(&r, false)),
        }
    }
}
