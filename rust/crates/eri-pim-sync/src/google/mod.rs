// SPDX-License-Identifier: MPL-2.0
//! The Google Calendar API adapter (REST v3): one remote calendar, read with a `syncToken` (or `updatedMin` when Google gives none),
//! written with conditional `insert`, `patch` and `delete`.
//!
//! * **The unit.** The engine's object is one iCalendar object; Google keeps a series master and each of its exceptions as separate
//!   events. The adapter groups them (by master id) on the way in and splits them on the way out. [`RemoteId`] is the master's event id;
//!   [`RemoteVersion`] is the set of `etag`s of the whole group (master, exceptions, cancelled instances), written as sorted JSON so
//!   that a write can send each event its own `If-Match`.
//! * **No invitation of our own.** Every write carries `sendUpdates` explicitly, from the engine's [`Notify`]: `none` for `Suppress`
//!   (what the engine asks unless the person allowed the remote to notify), `all` for `RemoteSchedules`. The adapter has no default.
//! * **Untouched what ERI does not own.** Writes are `patch`, never a replacement; `conferenceData`, `reminders`, `organizer` and
//!   anything else Google owns are not in the body, and `conferenceDataVersion` is never sent, so they stay as they are.
//! * **Identity.** An event ERI creates gets a deterministic id ([`RemoteCalendar::new_id`]) and `extendedProperties.private.eriUid`
//!   with the ERI uid; a retried insert lands on the same event (`409`) instead of making a second one.
//! * **Credentials** come from a [`TokenSource`]: a short-lived access token minted by whoever holds the sealed refresh token. A `401`
//!   asks for a fresh one once, then stops the link (`Auth`).
//! * Errors are codes: never a URL, a header, a token or a body.

pub(crate) mod convert;

use crate::adapter::{
    AdapterError, Capabilities, ChangesRequest, DeleteRequest, Notify, Precondition, PutRequest,
    RemoteCalendar, WriteAck,
};
use crate::grant::WriteGrant;
use crate::merge;
use crate::transport::{ReadVerb, SyncRequest, SyncResponse, SyncTransport, WriteVerb};
use crate::types::{RemoteCursor, RemoteDelta, RemoteId, RemoteObject, RemoteVersion};
use convert::{
    KEY_ECHO, When, body_of, core, echo_marker, event_id_for, exception_key, group_components,
    master_start, render_group, strip_nulls,
};
use serde_json::{Value, json};
use std::cell::Cell;
use std::collections::{BTreeMap, BTreeSet};

pub const API_BASE: &str = "https://www.googleapis.com/calendar/v3";

const PAGE: &str = "250";
const MAX_PAGES: usize = 400;
/// how many ids missing from a full read are asked for one by one before being called deleted (an event moved out of the window
/// is not in a windowed listing, and is not deleted)
const VERIFY_CAP: usize = 100;

/// A source of short-lived access tokens. The refresh token is not here: it stays sealed where it was stored.
pub trait TokenSource {
    /// `fresh` is true when the last token was refused: renew it.
    fn token(&self, fresh: bool) -> Result<String, AdapterError>;
}

/// A fixed token (tests, or a runner that renews it between runs). `Debug` shows nothing of it.
pub struct StaticToken(pub String);

impl std::fmt::Debug for StaticToken {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("StaticToken(..)")
    }
}

impl TokenSource for StaticToken {
    fn token(&self, _fresh: bool) -> Result<String, AdapterError> {
        Ok(self.0.clone())
    }
}

pub struct GoogleAdapter<'t> {
    transport: &'t dyn SyncTransport,
    tokens: &'t dyn TokenSource,
    base: String,
    calendar: String,
    /// `Some(true)` once `accessRole` says we may write
    writable: Cell<Option<bool>>,
}

struct Group {
    master: Value,
    exceptions: Vec<Value>,
}

impl Group {
    fn version(&self) -> RemoteVersion {
        let mut m: BTreeMap<String, String> = BTreeMap::new();
        for e in std::iter::once(&self.master).chain(self.exceptions.iter()) {
            if let (Some(id), Some(et)) = (sv(e, "id"), sv(e, "etag")) {
                m.insert(id.to_string(), et.to_string());
            }
        }
        RemoteVersion(serde_json::to_string(&m).unwrap_or_default())
    }
}

fn sv<'a>(v: &'a Value, k: &str) -> Option<&'a str> {
    v.get(k).and_then(Value::as_str)
}

fn decode(v: &RemoteVersion) -> BTreeMap<String, String> {
    serde_json::from_str(&v.0).unwrap_or_default()
}

fn cancelled(v: &Value) -> bool {
    sv(v, "status") == Some("cancelled")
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

fn send_updates(n: Notify) -> &'static str {
    match n {
        Notify::Suppress => "none",
        Notify::RemoteSchedules => "all",
    }
}

fn map_status(r: &SyncResponse, list: bool) -> AdapterError {
    let reason = serde_json::from_slice::<Value>(&r.body)
        .ok()
        .and_then(|v| {
            v.pointer("/error/errors/0/reason")
                .and_then(Value::as_str)
                .map(str::to_string)
        })
        .unwrap_or_default();
    let retry = r.header("Retry-After").and_then(|v| v.trim().parse().ok());
    match r.status {
        401 => AdapterError::Auth,
        403 if matches!(
            reason.as_str(),
            "rateLimitExceeded"
                | "userRateLimitExceeded"
                | "quotaExceeded"
                | "dailyLimitExceeded"
                | "calendarUsageLimitsExceeded"
        ) =>
        {
            AdapterError::RateLimited {
                retry_after_secs: retry,
            }
        }
        403 => AdapterError::Permanent("forbidden".into()),
        404 => AdapterError::NotFound,
        409 | 412 => AdapterError::PreconditionFailed,
        // 410 is "the token is gone" on a listing and "already deleted" anywhere else
        410 if list => AdapterError::SyncTokenInvalid,
        410 => AdapterError::NotFound,
        429 | 503 => AdapterError::RateLimited {
            retry_after_secs: retry,
        },
        500..=599 => AdapterError::Transient("server_error".into()),
        s => AdapterError::Permanent(format!("status_{s}")),
    }
}

impl<'t> GoogleAdapter<'t> {
    pub fn new(
        transport: &'t dyn SyncTransport,
        tokens: &'t dyn TokenSource,
        calendar_id: &str,
    ) -> GoogleAdapter<'t> {
        GoogleAdapter::with_base(transport, tokens, calendar_id, API_BASE)
    }

    /// For tests and for a Google-compatible endpoint: another base URL.
    pub fn with_base(
        transport: &'t dyn SyncTransport,
        tokens: &'t dyn TokenSource,
        calendar_id: &str,
        base: &str,
    ) -> GoogleAdapter<'t> {
        GoogleAdapter {
            transport,
            tokens,
            base: base.trim_end_matches('/').to_string(),
            calendar: calendar_id.to_string(),
            writable: Cell::new(None),
        }
    }

    fn url(&self, path: &str, q: &[(&str, String)]) -> String {
        let mut u = format!("{}/calendars/{}{path}", self.base, pct(&self.calendar));
        for (i, (k, v)) in q.iter().enumerate() {
            u.push(if i == 0 { '?' } else { '&' });
            u.push_str(k);
            u.push('=');
            u.push_str(&pct(v));
        }
        u
    }

    fn headers(tok: &str, body: bool, extra: &[(&str, String)]) -> Vec<(String, String)> {
        let mut h = vec![
            ("Authorization".to_string(), format!("Bearer {tok}")),
            ("User-Agent".to_string(), "eri-pim-sync".to_string()),
            ("Accept".to_string(), "application/json".to_string()),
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

    /// Send with a token; one `401` asks for a fresh token and tries again.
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

    /// Every item of a listing, and the `nextSyncToken` of its last page.
    fn list(
        &self,
        path: &str,
        q: &[(&str, String)],
    ) -> Result<(Vec<Value>, Option<String>), AdapterError> {
        let mut items = vec![];
        let mut page: Option<String> = None;
        for _ in 0..MAX_PAGES {
            let mut qq: Vec<(&str, String)> = q.to_vec();
            if let Some(p) = &page {
                qq.push(("pageToken", p.clone()));
            }
            let v = self.get_json(self.url(path, &qq), true)?;
            if let Some(a) = v.get("items").and_then(Value::as_array) {
                items.extend(a.iter().cloned());
            }
            match sv(&v, "nextPageToken") {
                Some(p) => page = Some(p.to_string()),
                None => return Ok((items, sv(&v, "nextSyncToken").map(str::to_string))),
            }
        }
        Err(AdapterError::Permanent("too_many_items".into()))
    }

    fn get_event(&self, id: &str) -> Result<Option<Value>, AdapterError> {
        match self.get_json(self.url(&format!("/events/{}", pct(id)), &[]), false) {
            Ok(v) => Ok(Some(v)),
            Err(AdapterError::NotFound) => Ok(None),
            Err(e) => Err(e),
        }
    }

    /// The master `id` and every event of its series (exceptions and cancelled instances), by the series' `iCalUID`.
    fn fetch_group(
        &self,
        id: &str,
        ical_hint: Option<&str>,
    ) -> Result<Option<Group>, AdapterError> {
        let ical = match ical_hint {
            Some(h) => h.to_string(),
            None => match self.get_event(id)? {
                Some(e) if !cancelled(&e) => match sv(&e, "iCalUID") {
                    Some(u) => u.to_string(),
                    None => return Ok(None),
                },
                _ => return Ok(None),
            },
        };
        let (items, _) = self.list(
            "/events",
            &[
                ("iCalUID", ical),
                ("showDeleted", "true".into()),
                ("maxResults", PAGE.into()),
            ],
        )?;
        let mut master = None;
        let mut exceptions = vec![];
        for it in items {
            if sv(&it, "recurringEventId") == Some(id) {
                exceptions.push(it);
            } else if sv(&it, "id") == Some(id) && sv(&it, "recurringEventId").is_none() {
                master = Some(it);
            }
        }
        Ok(master
            .filter(|m| !cancelled(m))
            .map(|master| Group { master, exceptions }))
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
            .get_json(
                format!(
                    "{}/users/me/calendarList/{}",
                    self.base,
                    pct(&self.calendar)
                ),
                false,
            )
            .map_err(|e| match e {
                AdapterError::NotFound => AdapterError::Permanent("calendar_not_found".into()),
                e => e,
            })?;
        let ok = matches!(sv(&v, "accessRole"), Some("owner" | "writer"));
        self.writable.set(Some(ok));
        if ok {
            Ok(())
        } else {
            Err(AdapterError::Unsupported("read_only_calendar".into()))
        }
    }

    // ------------------------------------------------------------------------------------------------------------ reading

    fn object_of(&self, g: &Group) -> Option<RemoteObject> {
        let ics = render_group(&g.master, &g.exceptions).ok()?;
        Some(RemoteObject {
            id: RemoteId(sv(&g.master, "id")?.to_string()),
            version: g.version(),
            ics,
        })
    }

    fn full(&self, req: &ChangesRequest<'_>) -> Result<RemoteDelta, AdapterError> {
        let from = When::Utc(req.window.from.naive_utc()).rfc3339();
        let (items, token) = self.list(
            "/events",
            &[
                ("singleEvents", "false".into()),
                ("showDeleted", "true".into()),
                ("maxResults", PAGE.into()),
                ("timeMin", from.clone()),
            ],
        )?;
        let mut newest = from;
        let mut masters: BTreeMap<String, Value> = BTreeMap::new();
        let mut exceptions: BTreeMap<String, Vec<Value>> = BTreeMap::new();
        for it in items {
            if let Some(u) = sv(&it, "updated")
                && u > newest.as_str()
            {
                newest = u.to_string();
            }
            let Some(id) = sv(&it, "id").map(str::to_string) else {
                continue;
            };
            if let Some(m) = sv(&it, "recurringEventId") {
                exceptions.entry(m.to_string()).or_default().push(it);
            } else if !cancelled(&it) {
                masters.insert(id, it);
            }
        }
        let mut groups: BTreeMap<String, Group> = BTreeMap::new();
        // a series is read whole: its exceptions can lie outside the window the listing was cut to
        for (id, m) in masters {
            let g = if m.get("recurrence").is_some() {
                match self.fetch_group(&id, sv(&m, "iCalUID"))? {
                    Some(g) => g,
                    None => continue,
                }
            } else {
                Group {
                    master: m,
                    exceptions: vec![],
                }
            };
            groups.insert(id, g);
        }
        // an exception whose master the listing did not return (the series lies before the window, one instance does not)
        for m in exceptions.keys() {
            if !groups.contains_key(m)
                && let Some(g) = self.fetch_group(m, None)?
            {
                groups.insert(m.clone(), g);
            }
        }
        let mut changed = vec![];
        for (id, g) in &groups {
            if req.known.get(&RemoteId(id.clone())) == Some(&g.version()) {
                continue;
            }
            if let Some(o) = self.object_of(g) {
                changed.push(o);
            }
        }
        // ids that are known and not listed: deleted, or only outside the window; ask before saying "deleted"
        let mut removed = vec![];
        let mut asked = 0usize;
        for (id, version) in req.known {
            if groups.contains_key(&id.0) {
                continue;
            }
            if asked >= VERIFY_CAP {
                continue;
            }
            asked += 1;
            match self.fetch_group(&id.0, None)? {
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
        let cursor = match token {
            Some(t) => format!("sync:{t}"),
            None => format!("upd:{newest}"),
        };
        Ok(RemoteDelta {
            cursor: RemoteCursor(cursor),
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
        let by_token = since.starts_with("sync:");
        let q: Vec<(&str, String)> = if by_token {
            vec![
                ("syncToken", since["sync:".len()..].to_string()),
                ("maxResults", PAGE.into()),
            ]
        } else {
            vec![
                ("updatedMin", since["upd:".len()..].to_string()),
                ("showDeleted", "true".into()),
                ("singleEvents", "false".into()),
                ("maxResults", PAGE.into()),
            ]
        };
        let (items, token) = self.list("/events", &q)?;
        let mut newest = since.strip_prefix("upd:").unwrap_or("").to_string();
        let mut dirty: BTreeMap<String, Option<String>> = BTreeMap::new();
        let mut gone: BTreeSet<String> = BTreeSet::new();
        for it in &items {
            if let Some(u) = sv(it, "updated")
                && u > newest.as_str()
            {
                newest = u.to_string();
            }
            let Some(id) = sv(it, "id") else { continue };
            if let Some(m) = sv(it, "recurringEventId") {
                let e = dirty.entry(m.to_string()).or_insert(None);
                if e.is_none() {
                    *e = sv(it, "iCalUID").map(str::to_string);
                }
            } else if cancelled(it) {
                gone.insert(id.to_string());
            } else {
                dirty.insert(id.to_string(), sv(it, "iCalUID").map(str::to_string));
            }
        }
        let (mut changed, mut removed) = (vec![], vec![]);
        for id in &gone {
            if req.known.contains_key(&RemoteId(id.clone())) && !dirty.contains_key(id) {
                removed.push(RemoteId(id.clone()));
            }
        }
        for (id, hint) in &dirty {
            let rid = RemoteId(id.clone());
            match self.fetch_group(id, hint.as_deref())? {
                Some(g) => {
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
        let cursor = if by_token {
            format!(
                "sync:{}",
                token.unwrap_or_else(|| since["sync:".len()..].to_string())
            )
        } else {
            format!("upd:{newest}")
        };
        Ok(RemoteDelta {
            cursor: RemoteCursor(cursor),
            full: false,
            changed,
            removed,
        })
    }

    // ------------------------------------------------------------------------------------------------------------ writing

    fn event_url(&self, id: &str, notify: Notify) -> String {
        self.url(
            &format!("/events/{}", pct(id)),
            &[("sendUpdates", send_updates(notify).into())],
        )
    }

    fn stamped(mut body: Value, marker: &str) -> Value {
        if let Some(p) = body
            .pointer_mut("/extendedProperties/private")
            .and_then(Value::as_object_mut)
        {
            p.insert(KEY_ECHO.into(), json!(marker));
        }
        body
    }

    fn patch(
        &self,
        grant: &WriteGrant,
        id: &str,
        etag: Option<&str>,
        body: &Value,
        notify: Notify,
    ) -> Result<(), AdapterError> {
        let extra: Vec<(&str, String)> = etag
            .map(|e| vec![("If-Match", e.to_string())])
            .unwrap_or_default();
        let r = self.write_json(
            grant,
            WriteVerb::Patch,
            self.event_url(id, notify),
            &extra,
            Some(body),
        )?;
        match r.status {
            200 | 204 => Ok(()),
            _ => Err(map_status(&r, false)),
        }
    }

    /// Patch one instance of a series (its exception), found by the instant it replaces.
    fn patch_instance(
        &self,
        grant: &WriteGrant,
        master_id: &str,
        orig: &When,
        body: &Value,
        notify: Notify,
    ) -> Result<(), AdapterError> {
        let (items, _) = self.list(
            &format!("/events/{}/instances", pct(master_id)),
            &[
                ("originalStart", orig.rfc3339()),
                ("showDeleted", "true".into()),
                ("maxResults", "5".into()),
            ],
        )?;
        let inst = items
            .iter()
            .find(|i| !cancelled(i))
            .ok_or_else(|| AdapterError::Permanent("instance_not_found".into()))?;
        let id =
            sv(inst, "id").ok_or_else(|| AdapterError::Permanent("instance_not_found".into()))?;
        self.patch(grant, id, sv(inst, "etag"), body, notify)
    }

    fn fresh_version(&self, id: &str) -> Option<RemoteVersion> {
        self.fetch_group(id, None)
            .ok()
            .flatten()
            .map(|g| g.version())
    }

    fn create(
        &self,
        grant: &WriteGrant,
        req: &PutRequest<'_>,
        parts: &Parts,
    ) -> Result<WriteAck, AdapterError> {
        let mut body = Self::stamped(parts.master_body.clone(), &parts.master_marker);
        let mut insert = body.clone();
        strip_nulls(&mut insert);
        insert["id"] = json!(req.id.0);
        let r = self.write_json(
            grant,
            WriteVerb::Post,
            self.url(
                "/events",
                &[("sendUpdates", send_updates(req.notify).into())],
            ),
            &[],
            Some(&insert),
        )?;
        match r.status {
            200 | 201 => {}
            409 => {
                // the id is taken: by an event that was deleted (Google keeps the id) or by a live one
                match self.get_event(&req.id.0)? {
                    Some(e) if cancelled(&e) => {
                        body["status"] = json!("confirmed");
                        self.patch(grant, &req.id.0, None, &body, req.notify)?;
                    }
                    _ => return Err(AdapterError::PreconditionFailed),
                }
            }
            _ => return Err(map_status(&r, false)),
        }
        for (orig, b) in &parts.overrides {
            self.patch_instance(grant, &req.id.0, orig, b, req.notify)?;
        }
        Ok(WriteAck {
            id: req.id.clone(),
            version: self.fresh_version(&req.id.0),
        })
    }

    fn replace(
        &self,
        grant: &WriteGrant,
        req: &PutRequest<'_>,
        have: &RemoteVersion,
        parts: &Parts,
    ) -> Result<WriteAck, AdapterError> {
        let g = self
            .fetch_group(&req.id.0, None)?
            .ok_or(AdapterError::NotFound)?;
        if g.version() != *have {
            return Err(AdapterError::PreconditionFailed);
        }
        if sv(&g.master, "eventType").is_some_and(|t| t != "default") {
            return Err(AdapterError::Unsupported("read_only_event".into()));
        }
        let mstart =
            master_start(&g.master).ok_or_else(|| AdapterError::Permanent("bad_time".into()))?;
        let (uid, cur) = group_components(&g.master, &g.exceptions)
            .map_err(|c| AdapterError::Permanent(c.into()))?;
        let cur_body = |c: &eri_pim_core::ical::Component, master: bool| {
            body_of(c, &uid, master).map(|b| core(&b))
        };
        // the live exceptions of the remote, by instant
        let mut live: BTreeMap<String, &Value> = BTreeMap::new();
        for x in &g.exceptions {
            if !cancelled(x)
                && let Some(k) = exception_key(x, &mstart)
            {
                live.insert(k, x);
            }
        }
        // an exception Google has and the object no longer has cannot be turned back into a plain instance through the API: stop
        // before anything is written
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
        let mut wrote = false;
        let master_cur = cur
            .iter()
            .find(|(k, _)| k.is_empty())
            .map(|(_, c)| cur_body(c, true))
            .transpose()
            .map_err(|c| AdapterError::Permanent(c.into()))?;
        if master_cur.as_ref() != Some(&core(&parts.master_body)) {
            let body = Self::stamped(parts.master_body.clone(), &parts.master_marker);
            self.patch(grant, &req.id.0, sv(&g.master, "etag"), &body, req.notify)?;
            wrote = true;
        }
        for (orig, b) in &parts.overrides {
            let key = orig.like(&mstart).key();
            match live.get(&key) {
                Some(x) => {
                    let comp = cur.iter().find(|(k, _)| *k == key).map(|(_, c)| c);
                    let same = comp
                        .map(|c| cur_body(c, false))
                        .transpose()
                        .map_err(|c| AdapterError::Permanent(c.into()))?
                        .as_ref()
                        == Some(&core(b));
                    if !same {
                        let id = sv(x, "id").ok_or(AdapterError::NotFound)?;
                        self.patch(grant, id, sv(x, "etag"), b, req.notify)?;
                        wrote = true;
                    }
                }
                None => {
                    self.patch_instance(grant, &req.id.0, orig, b, req.notify)?;
                    wrote = true;
                }
            }
        }
        let version = if wrote {
            self.fresh_version(&req.id.0)
        } else {
            Some(g.version())
        };
        Ok(WriteAck {
            id: req.id.clone(),
            version,
        })
    }
}

/// An object split into the bodies of the Google events it becomes.
struct Parts {
    master_body: Value,
    master_marker: String,
    /// (the instant each override replaces, its body with the marker)
    overrides: Vec<(When, Value)>,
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
    let mut overrides = vec![];
    for c in comps.iter().filter(|(k, _)| !k.is_empty()).map(|(_, c)| c) {
        let rid = c.prop("RECURRENCE-ID").ok_or_else(|| perm("bad_object"))?;
        let orig = When::from_line(rid).map_err(perm)?;
        let b = Parts::stamp(body_of(c, &uid, false).map_err(perm)?, c);
        overrides.push((orig, b));
    }
    Ok(Parts {
        master_marker: echo_marker(master),
        master_body,
        overrides,
    })
}

impl Parts {
    fn stamp(body: Value, c: &eri_pim_core::ical::Component) -> Value {
        GoogleAdapter::stamped(body, &echo_marker(c))
    }
}

impl RemoteCalendar for GoogleAdapter<'_> {
    fn capabilities(&self) -> Capabilities {
        Capabilities {
            incremental: true,
            conditional_writes: true,
            can_suppress_notifications: true,
            version_in_write_answer: true,
        }
    }

    /// A deterministic Google event id (`eri` + base32hex of a hash of the uid): a retried create lands on the same event.
    fn new_id(&self, uid: &str) -> RemoteId {
        RemoteId(event_id_for(uid))
    }

    fn changes(&self, req: &ChangesRequest<'_>) -> Result<RemoteDelta, AdapterError> {
        match req.since.map(|c| c.0.as_str()) {
            Some(c) if c.starts_with("sync:") || c.starts_with("upd:") => self.incremental(c, req),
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
        let etag = match &req.precondition {
            Precondition::IfMatch(v) => decode(v).get(&req.id.0).cloned(),
            Precondition::IfNoneMatch => None,
        };
        let extra: Vec<(&str, String)> = etag.map(|e| vec![("If-Match", e)]).unwrap_or_default();
        let r = self.write_json(
            grant,
            WriteVerb::Delete,
            self.event_url(&req.id.0, req.notify),
            &extra,
            None,
        )?;
        match r.status {
            200 | 204 => Ok(()),
            _ => Err(map_status(&r, false)),
        }
    }
}
