// SPDX-License-Identifier: MPL-2.0
//! Test doubles. The fake CalDAV server answers `SyncTransport` requests in memory (no socket) and records every request line; the
//! fake local calendar is a map plus a journal with origins. Every name, address and text here is invented (`example.test`).
#![allow(dead_code)]

pub mod google;
pub mod graph;

use chrono::{DateTime, TimeZone, Utc};
use eri_pim_sync::local::{
    LocalCalendar, LocalChange, LocalChangeKind, LocalError, LocalSeq, Origin,
};
use eri_pim_sync::transport::{SyncRequest, SyncResponse, SyncTransport, SyncTransportError};
use std::cell::RefCell;
use std::collections::{BTreeMap, VecDeque};

pub const BASE: &str = "http://dav.example.test";
pub const COLL: &str = "/cal/work/";

pub fn now() -> DateTime<Utc> {
    Utc.with_ymd_and_hms(2026, 12, 24, 10, 0, 0).unwrap()
}

/// A one-off event `days` from `now()` (negative = in the past), invented text.
pub fn ev(uid: &str, summary: &str, days: i64, modified: &str, extra: &str) -> String {
    let d = (now() + chrono::Duration::days(days)).format("%Y%m%dT100000Z");
    format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//example.test//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20261201T000000Z\r\nLAST-MODIFIED:{modified}\r\nDTSTART:{d}\r\nDTEND:{d}\r\nSUMMARY:{summary}\r\n{extra}END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
}

pub const INVITE: &str =
    "ATTENDEE;CN=Guest:mailto:guest@example.test\r\nORGANIZER:mailto:me@example.test\r\n";

/// A weekly series of 5 with the given override lines (each a full VEVENT body, `RECURRENCE-ID` first).
pub fn series(
    uid: &str,
    summary: &str,
    modified: &str,
    overrides: &[(&str, &str, &str)],
) -> String {
    let start = (now() + chrono::Duration::days(3))
        .format("%Y%m%d")
        .to_string();
    let mut s = format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//example.test//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20261201T000000Z\r\nLAST-MODIFIED:{modified}\r\nDTSTART:{start}T090000Z\r\nDTEND:{start}T100000Z\r\nRRULE:FREQ=WEEKLY;COUNT=5\r\nSUMMARY:{summary}\r\nEND:VEVENT\r\n"
    );
    for (rid, sum, newstart) in overrides {
        s.push_str(&format!(
            "BEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20261201T000000Z\r\nRECURRENCE-ID:{rid}\r\nDTSTART:{newstart}\r\nDTEND:{newstart}\r\nSUMMARY:{sum}\r\nEND:VEVENT\r\n"
        ));
    }
    s.push_str("END:VCALENDAR\r\n");
    s
}

// ---------------------------------------------------------------------------------------------------- the fake CalDAV server

#[derive(Default)]
pub struct ServerState {
    pub objects: BTreeMap<String, (String, String)>,
    pub n: u64,
    /// (seq, path, removed)
    pub changes: Vec<(u64, String, bool)>,
    pub lines: Vec<String>,
    /// statuses to answer instead of handling the next requests (status, retry-after)
    pub fail: VecDeque<(u16, Option<u32>)>,
    pub sync_supported: bool,
    pub etag_in_put: bool,
    /// bump the version of the object a PUT targets just before handling it (another client wrote at the same time)
    pub race_next_put: bool,
    /// invitations the server would have sent: a PUT or DELETE of an object with attendees
    pub would_notify: u32,
    pub puts: u32,
    pub deletes: u32,
    /// discovery: answer `calendar-home-set` at the start path itself instead of going through `current-user-principal`
    pub direct_home: bool,
    /// discovery: the person's calendars as (path under /cal/, display name, resourcetype children, component, privileges)
    pub extra_calendars: Vec<String>,
}

pub const PRINCIPAL: &str = "/principals/users/bob/";
pub const HOME: &str = "/cal/";

pub struct FakeDav(pub RefCell<ServerState>);

impl FakeDav {
    pub fn new() -> FakeDav {
        FakeDav(RefCell::new(ServerState {
            sync_supported: true,
            etag_in_put: true,
            ..ServerState::default()
        }))
    }

    /// Another client creates or replaces an object.
    pub fn remote_put(&self, name: &str, ics: &str) -> String {
        let mut s = self.0.borrow_mut();
        Self::store(&mut s, &format!("{COLL}{name}"), ics)
    }

    pub fn remote_delete(&self, name: &str) {
        let mut s = self.0.borrow_mut();
        let p = format!("{COLL}{name}");
        if s.objects.remove(&p).is_some() {
            s.n += 1;
            let n = s.n;
            s.changes.push((n, p, true));
        }
    }

    pub fn get(&self, name: &str) -> Option<String> {
        self.0
            .borrow()
            .objects
            .get(&format!("{COLL}{name}"))
            .map(|(_, b)| b.clone())
    }

    pub fn names(&self) -> Vec<String> {
        self.0
            .borrow()
            .objects
            .keys()
            .map(|k| k.trim_start_matches(COLL).to_string())
            .collect()
    }

    pub fn lines(&self) -> Vec<String> {
        self.0.borrow().lines.clone()
    }

    pub fn clear_lines(&self) {
        self.0.borrow_mut().lines.clear();
    }

    pub fn puts(&self) -> u32 {
        self.0.borrow().puts
    }

    pub fn writes(&self) -> usize {
        self.0
            .borrow()
            .lines
            .iter()
            .filter(|l| l.starts_with("PUT ") || l.starts_with("DELETE "))
            .count()
    }

    fn store(s: &mut ServerState, path: &str, ics: &str) -> String {
        s.n += 1;
        let etag = format!("\"e{}\"", s.n);
        s.objects
            .insert(path.to_string(), (etag.clone(), ics.to_string()));
        let n = s.n;
        s.changes.push((n, path.to_string(), false));
        etag
    }

    fn token(s: &ServerState) -> String {
        format!("tok-{}", s.n)
    }

    fn multistatus(parts: &[String], token: Option<String>) -> Vec<u8> {
        let mut x = String::from(
            "<?xml version=\"1.0\"?><d:multistatus xmlns:d=\"DAV:\" xmlns:c=\"urn:ietf:params:xml:ns:caldav\" xmlns:cs=\"http://calendarserver.org/ns/\">",
        );
        for p in parts {
            x.push_str(p);
        }
        if let Some(t) = token {
            x.push_str(&format!("<d:sync-token>{t}</d:sync-token>"));
        }
        x.push_str("</d:multistatus>");
        x.into_bytes()
    }

    fn resp(
        status: u16,
        body: Vec<u8>,
        headers: Vec<(String, String)>,
    ) -> Result<SyncResponse, SyncTransportError> {
        Ok(SyncResponse {
            status,
            headers,
            body,
        })
    }
}

fn esc(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
}

impl SyncTransport for FakeDav {
    fn send(&self, req: &SyncRequest) -> Result<SyncResponse, SyncTransportError> {
        let mut s = self.0.borrow_mut();
        let path = req
            .url()
            .strip_prefix(BASE)
            .unwrap_or(req.url())
            .to_string();
        let cond = req
            .header("If-Match")
            .map(|v| format!(" if-match={v}"))
            .or_else(|| {
                req.header("If-None-Match")
                    .map(|v| format!(" if-none-match={v}"))
            })
            .unwrap_or_default();
        let grant = req
            .granted_link()
            .map(|l| format!(" grant={l}"))
            .unwrap_or_default();
        let depth = req
            .header("Depth")
            .map(|d| format!(" depth={d}"))
            .unwrap_or_default();
        let kind = String::from_utf8_lossy(req.body());
        let what = if kind.contains("sync-collection") {
            " sync-collection"
        } else if kind.contains("calendar-multiget") {
            " multiget"
        } else {
            ""
        };
        let line = format!(
            "{} {}{}{}{}{}",
            req.verb().as_str(),
            path,
            depth,
            what,
            cond,
            grant
        );
        s.lines.push(line);
        if let Some((status, ra)) = s.fail.pop_front() {
            let mut h = vec![];
            if let Some(r) = ra {
                h.push(("Retry-After".to_string(), r.to_string()));
            }
            return Self::resp(status, vec![], h);
        }
        if req.verb().as_str() == "PROPFIND" && kind.contains("current-user-principal") {
            let home =
                format!("<c:calendar-home-set><d:href>{HOME}</d:href></c:calendar-home-set>");
            let principal = format!(
                "<d:current-user-principal><d:href>{PRINCIPAL}</d:href></d:current-user-principal>"
            );
            let prop = if path == PRINCIPAL || s.direct_home {
                home
            } else {
                principal
            };
            let part = format!(
                "<d:response><d:href>{path}</d:href><d:propstat><d:prop>{prop}</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
            );
            return Self::resp(207, Self::multistatus(&[part], None), vec![]);
        }
        if req.verb().as_str() == "PROPFIND" && kind.contains("supported-calendar-component-set") {
            // the person's home: this server's own calendar, a tasks-only list, a subscription, a read-only share, and any extras
            let cal = |href: &str, name: &str, rt: &str, comps: &str, privs: &str| {
                format!(
                    "<d:response><d:href>{href}</d:href><d:propstat><d:prop><d:resourcetype><d:collection/>{rt}</d:resourcetype><d:displayname>{name}</d:displayname><c:supported-calendar-component-set>{comps}</c:supported-calendar-component-set><d:current-user-privilege-set>{privs}</d:current-user-privilege-set></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
                )
            };
            let ev = "<c:comp name=\"VEVENT\"/>";
            let rw = "<d:privilege><d:read/></d:privilege><d:privilege><d:write-content/></d:privilege><d:privilege><d:bind/></d:privilege>";
            let mut parts = vec![format!(
                "<d:response><d:href>{HOME}</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
            )];
            parts.push(cal(COLL, "Work", "<c:calendar/>", ev, rw));
            parts.push(cal(
                &format!("{HOME}tasks/"),
                "Tasks",
                "<c:calendar/>",
                "<c:comp name=\"VTODO\"/>",
                rw,
            ));
            parts.push(cal(
                &format!("{HOME}feed/"),
                "A feed",
                "<c:calendar/><cs:subscribed/>",
                ev,
                "<d:privilege><d:read/></d:privilege>",
            ));
            parts.push(cal(
                &format!("{HOME}shared%20ro/"),
                "Shared",
                "<c:calendar/>",
                ev,
                "<d:privilege><d:read/></d:privilege>",
            ));
            parts.push(format!(
                "<d:response><d:href>{HOME}inbox/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
            ));
            for extra in &s.extra_calendars {
                parts.push(cal(
                    &format!("{HOME}{extra}/"),
                    extra,
                    "<c:calendar/>",
                    ev,
                    rw,
                ));
            }
            return Self::resp(207, Self::multistatus(&parts, None), vec![]);
        }
        match req.verb().as_str() {
            "PROPFIND" => {
                let mut parts = vec![];
                let tok = if s.sync_supported {
                    format!("<d:sync-token>{}</d:sync-token>", Self::token(&s))
                } else {
                    String::new()
                };
                parts.push(format!(
                    "<d:response><d:href>{COLL}</d:href><d:propstat><d:prop><d:resourcetype><d:collection/><c:calendar/></d:resourcetype>{tok}<cs:getctag>ctag-{}</cs:getctag></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>",
                    s.n
                ));
                if req.header("Depth") == Some("1") {
                    for (p, (e, _)) in &s.objects {
                        parts.push(format!(
                            "<d:response><d:href>{p}</d:href><d:propstat><d:prop><d:getetag>{}</d:getetag><d:resourcetype/></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>",
                            esc(e)
                        ));
                    }
                }
                Self::resp(207, Self::multistatus(&parts, None), vec![])
            }
            "REPORT" => {
                if kind.contains("sync-collection") {
                    let tok = kind
                        .split("<d:sync-token>")
                        .nth(1)
                        .and_then(|x| x.split("</d:sync-token>").next())
                        .unwrap_or("")
                        .to_string();
                    let Some(k) = tok.strip_prefix("tok-").and_then(|n| n.parse::<u64>().ok())
                    else {
                        return Self::resp(403, vec![], vec![]);
                    };
                    if !s.sync_supported || k > s.n {
                        return Self::resp(403, vec![], vec![]);
                    }
                    let mut latest: BTreeMap<String, bool> = BTreeMap::new();
                    for (n, p, removed) in &s.changes {
                        if *n > k {
                            latest.insert(p.clone(), *removed);
                        }
                    }
                    let mut parts = vec![];
                    for (p, removed) in latest {
                        if removed {
                            parts.push(format!("<d:response><d:href>{p}</d:href><d:status>HTTP/1.1 404 Not Found</d:status></d:response>"));
                        } else if let Some((e, _)) = s.objects.get(&p) {
                            parts.push(format!(
                                "<d:response><d:href>{p}</d:href><d:propstat><d:prop><d:getetag>{}</d:getetag></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>",
                                esc(e)
                            ));
                        }
                    }
                    let t = Self::token(&s);
                    Self::resp(207, Self::multistatus(&parts, Some(t)), vec![])
                } else {
                    let mut parts = vec![];
                    for h in kind.split("<d:href>").skip(1) {
                        let p = h
                            .split("</d:href>")
                            .next()
                            .unwrap_or("")
                            .replace("&amp;", "&");
                        if let Some((e, b)) = s.objects.get(&p) {
                            parts.push(format!(
                                "<d:response><d:href>{p}</d:href><d:propstat><d:prop><d:getetag>{}</d:getetag><c:calendar-data>{}</c:calendar-data></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>",
                                esc(e),
                                esc(b)
                            ));
                        }
                    }
                    Self::resp(207, Self::multistatus(&parts, None), vec![])
                }
            }
            "PUT" => {
                if s.race_next_put {
                    s.race_next_put = false;
                    if let Some((_, b)) = s.objects.get(&path).cloned() {
                        Self::store(&mut s, &path, &b);
                    }
                }
                let cur = s.objects.get(&path).map(|(e, _)| e.clone());
                if req.header("If-None-Match") == Some("*") && cur.is_some() {
                    return Self::resp(412, vec![], vec![]);
                }
                if let Some(m) = req.header("If-Match")
                    && cur.as_deref() != Some(m)
                {
                    return Self::resp(412, vec![], vec![]);
                }
                let body = String::from_utf8_lossy(req.body()).to_string();
                if body.contains("ATTENDEE") {
                    s.would_notify += 1;
                }
                s.puts += 1;
                let created = cur.is_none();
                let etag = Self::store(&mut s, &path, &body);
                let h = if s.etag_in_put {
                    vec![("ETag".to_string(), etag)]
                } else {
                    vec![]
                };
                Self::resp(if created { 201 } else { 204 }, vec![], h)
            }
            "DELETE" => {
                let cur = s.objects.get(&path).cloned();
                let Some((e, b)) = cur else {
                    return Self::resp(404, vec![], vec![]);
                };
                if let Some(m) = req.header("If-Match")
                    && m != e
                {
                    return Self::resp(412, vec![], vec![]);
                }
                if b.contains("ATTENDEE") {
                    s.would_notify += 1;
                }
                s.deletes += 1;
                s.objects.remove(&path);
                s.n += 1;
                let n = s.n;
                s.changes.push((n, path, true));
                Self::resp(204, vec![], vec![])
            }
            _ => Self::resp(405, vec![], vec![]),
        }
    }
}

// ------------------------------------------------------------------------------------------------------- the fake local calendar

#[derive(Default)]
pub struct LocalState {
    pub objects: BTreeMap<String, Vec<u8>>,
    pub journal: Vec<LocalChange>,
    pub seq: LocalSeq,
}

pub struct FakeLocal(pub RefCell<LocalState>);

impl FakeLocal {
    pub fn new() -> FakeLocal {
        FakeLocal(RefCell::new(LocalState::default()))
    }

    fn log(
        &self,
        uid: &str,
        kind: LocalChangeKind,
        origin: Origin,
        ics: Option<Vec<u8>>,
        at: DateTime<Utc>,
    ) -> LocalSeq {
        let mut s = self.0.borrow_mut();
        s.seq += 1;
        let seq = s.seq;
        s.journal.push(LocalChange {
            seq,
            uid: uid.to_string(),
            kind,
            origin,
            at,
            ics,
        });
        seq
    }

    /// A change by someone, at a given time.
    pub fn put_as(&self, uid: &str, ics: &str, origin: Origin, at: DateTime<Utc>) {
        self.0
            .borrow_mut()
            .objects
            .insert(uid.to_string(), ics.as_bytes().to_vec());
        self.log(
            uid,
            LocalChangeKind::Upsert,
            origin,
            Some(ics.as_bytes().to_vec()),
            at,
        );
    }

    pub fn person_put(&self, uid: &str, ics: &str) {
        self.put_as(uid, ics, Origin::Person, now());
    }

    pub fn person_delete(&self, uid: &str) {
        self.0.borrow_mut().objects.remove(uid);
        self.log(uid, LocalChangeKind::Delete, Origin::Person, None, now());
    }

    /// An object that exists without any journal entry (it was there before the link).
    pub fn preexisting(&self, uid: &str, ics: &str) {
        self.0
            .borrow_mut()
            .objects
            .insert(uid.to_string(), ics.as_bytes().to_vec());
    }

    pub fn text(&self, uid: &str) -> Option<String> {
        self.0
            .borrow()
            .objects
            .get(uid)
            .map(|b| String::from_utf8_lossy(b).to_string())
    }

    pub fn uids(&self) -> Vec<String> {
        self.0.borrow().objects.keys().cloned().collect()
    }

    pub fn head(&self) -> LocalSeq {
        self.0.borrow().seq
    }
}

impl LocalCalendar for FakeLocal {
    fn journal_since(&self, after: LocalSeq) -> Result<Vec<LocalChange>, LocalError> {
        Ok(self
            .0
            .borrow()
            .journal
            .iter()
            .filter(|c| c.seq > after)
            .cloned()
            .collect())
    }
    fn get(&self, uid: &str) -> Result<Option<Vec<u8>>, LocalError> {
        Ok(self.0.borrow().objects.get(uid).cloned())
    }
    fn apply_upsert(&self, uid: &str, ics: &[u8]) -> Result<LocalSeq, LocalError> {
        self.0
            .borrow_mut()
            .objects
            .insert(uid.to_string(), ics.to_vec());
        Ok(self.log(
            uid,
            LocalChangeKind::Upsert,
            Origin::Sync,
            Some(ics.to_vec()),
            now(),
        ))
    }
    fn apply_delete(&self, uid: &str) -> Result<LocalSeq, LocalError> {
        self.0.borrow_mut().objects.remove(uid);
        Ok(self.log(uid, LocalChangeKind::Delete, Origin::Sync, None, now()))
    }
    fn put_conflict_copy(&self, new_uid: &str, ics: &[u8]) -> Result<LocalSeq, LocalError> {
        self.0
            .borrow_mut()
            .objects
            .insert(new_uid.to_string(), ics.to_vec());
        Ok(self.log(
            new_uid,
            LocalChangeKind::Upsert,
            Origin::Conflict,
            Some(ics.to_vec()),
            now(),
        ))
    }
}
