// SPDX-License-Identifier: MPL-2.0
//! The CalDAV adapter (RFC 4791, RFC 6578): one remote calendar collection, read with `sync-collection` when the server has a sync
//! token, else with a ctag shortcut and an ETag listing; written with conditional `PUT` and `DELETE`.
//!
//! * Reads speak `PROPFIND` and `REPORT`. Writes are built only through [`SyncRequest::write`], so they need the grant the engine
//!   holds; a plain CalDAV server cannot be told to stay quiet, so the capability says so and the engine follows the invitation rules.
//! * Every URL is on the configured origin: a server cannot send the adapter elsewhere (`join`).
//! * Bytes go out exactly as the engine hands them over; this adapter never re-serialises an object.
//! * Errors are codes. The cursor is `sync:<token>` or `ctag:<value>` (opaque to the engine).

use crate::adapter::{
    AdapterError, Capabilities, ChangesRequest, DeleteRequest, Precondition, PutRequest,
    RemoteCalendar, WriteAck,
};
use crate::grant::WriteGrant;
use crate::msxml::{self, Resp};
use crate::transport::{
    Credentials, ReadVerb, SyncRequest, SyncResponse, SyncTransport, WriteVerb, join, origin_of,
};
use crate::types::{RemoteCursor, RemoteDelta, RemoteId, RemoteObject, RemoteVersion};
use std::collections::BTreeMap;

/// members as (path, etag), and the collection's own cursor if it has one
type Listing = (Vec<(String, String)>, Option<RemoteCursor>);

const BATCH: usize = 50;
const MAX_ITEMS: usize = 100_000;

pub struct CalDavAdapter<'t> {
    transport: &'t dyn SyncTransport,
    /// `http://host[:port]`
    base: String,
    /// the collection path, with a trailing slash
    collection: String,
    creds: Credentials,
}

impl<'t> CalDavAdapter<'t> {
    pub fn new(
        transport: &'t dyn SyncTransport,
        base: &str,
        collection: &str,
        creds: Credentials,
    ) -> CalDavAdapter<'t> {
        let mut c = collection.to_string();
        if !c.ends_with('/') {
            c.push('/');
        }
        CalDavAdapter {
            transport,
            base: base.trim_end_matches('/').to_string(),
            collection: c,
            creds,
        }
    }

    fn headers(&self, extra: &[(&str, &str)]) -> Vec<(String, String)> {
        let mut h = vec![
            ("Authorization".to_string(), self.creds.header()),
            ("User-Agent".to_string(), "eri-pim-sync".to_string()),
        ];
        for (k, v) in extra {
            h.push(((*k).to_string(), (*v).to_string()));
        }
        h
    }

    fn url(&self, path: &str) -> Result<String, AdapterError> {
        join(&self.base, path).ok_or_else(|| AdapterError::Permanent("off_origin".into()))
    }

    fn rel(&self, href: &str) -> Option<String> {
        let u = join(&self.base, href)?;
        Some(u[origin_of(&u).map_or(0, |o| o.len())..].to_string())
    }

    fn send(&self, req: SyncRequest) -> Result<SyncResponse, AdapterError> {
        self.transport.send(&req).map_err(|e| match e.0.as_str() {
            "tls_not_supported" | "bad_url" | "bad_header" => AdapterError::Permanent(e.0),
            _ => AdapterError::Transient(e.0),
        })
    }

    fn read(
        &self,
        verb: ReadVerb,
        path: &str,
        depth: &str,
        body: &str,
    ) -> Result<SyncResponse, AdapterError> {
        let req = SyncRequest::read(
            verb,
            self.url(path)?,
            self.headers(&[
                ("Content-Type", "application/xml; charset=utf-8"),
                ("Depth", depth),
            ]),
            body.as_bytes().to_vec(),
        );
        self.send(req)
    }

    /// Fetch the bodies of `ids` (path, etag) with `calendar-multiget`.
    fn multiget(&self, items: &[(String, String)]) -> Result<Vec<RemoteObject>, AdapterError> {
        let mut out = vec![];
        for chunk in items.chunks(BATCH) {
            let mut body = String::from(
                "<?xml version=\"1.0\" encoding=\"utf-8\"?><c:calendar-multiget xmlns:d=\"DAV:\" xmlns:c=\"urn:ietf:params:xml:ns:caldav\"><d:prop><d:getetag/><c:calendar-data/></d:prop>",
            );
            for (h, _) in chunk {
                body.push_str(&format!("<d:href>{}</d:href>", xml_escape(h)));
            }
            body.push_str("</c:calendar-multiget>");
            let r = self.read(ReadVerb::Report, &self.collection, "1", &body)?;
            check(&r, false)?;
            let rs = msxml::parse(&r.body)
                .map_err(|()| AdapterError::Permanent("not_multistatus".into()))?;
            for resp in rs {
                let Some(id) = self.rel(&resp.href) else {
                    continue;
                };
                let Some(d) = resp.prop("calendar-data") else {
                    continue;
                };
                if d.text.contains('\u{fffd}') {
                    continue;
                }
                let etag = resp
                    .prop("getetag")
                    .map(|p| p.text.clone())
                    .filter(|s| !s.is_empty())
                    .or_else(|| chunk.iter().find(|(h, _)| *h == id).map(|(_, e)| e.clone()));
                let Some(etag) = etag else { continue };
                out.push(RemoteObject {
                    id: RemoteId(id),
                    version: RemoteVersion(etag),
                    ics: d.text.clone().into_bytes(),
                });
            }
        }
        out.sort_by(|a, b| a.id.cmp(&b.id));
        Ok(out)
    }

    fn is_member(&self, rel: &str, resp: &Resp) -> bool {
        rel.trim_end_matches('/') != self.collection.trim_end_matches('/')
            && !resp
                .prop("resourcetype")
                .is_some_and(|p| !p.children.is_empty())
    }

    /// PROPFIND depth 1: every member with its etag, plus the collection's own sync token / ctag.
    fn list(&self) -> Result<Listing, AdapterError> {
        const BODY: &str = "<?xml version=\"1.0\" encoding=\"utf-8\"?><d:propfind xmlns:d=\"DAV:\" xmlns:cs=\"http://calendarserver.org/ns/\"><d:prop><d:getetag/><d:resourcetype/><d:sync-token/><cs:getctag/></d:prop></d:propfind>";
        let r = self.read(ReadVerb::Propfind, &self.collection, "1", BODY)?;
        check(&r, false)?;
        let rs = msxml::parse(&r.body)
            .map_err(|()| AdapterError::Permanent("not_multistatus".into()))?;
        let mut items = vec![];
        let mut cursor = None;
        for resp in &rs {
            let Some(rel) = self.rel(&resp.href) else {
                continue;
            };
            if rel.trim_end_matches('/') == self.collection.trim_end_matches('/') {
                cursor = resp
                    .prop("sync-token")
                    .map(|p| p.text.clone())
                    .filter(|s| !s.is_empty())
                    .map(|t| RemoteCursor(format!("sync:{t}")))
                    .or_else(|| {
                        resp.prop("getctag")
                            .map(|p| p.text.clone())
                            .filter(|s| !s.is_empty())
                            .map(|t| RemoteCursor(format!("ctag:{t}")))
                    });
                continue;
            }
            if !self.is_member(&rel, resp) {
                continue;
            }
            if let Some(e) = resp
                .prop("getetag")
                .map(|p| p.text.clone())
                .filter(|s| !s.is_empty())
            {
                items.push((rel, e));
            }
        }
        if items.len() > MAX_ITEMS {
            return Err(AdapterError::Permanent("too_many_items".into()));
        }
        items.sort();
        Ok((items, cursor))
    }

    fn ctag(&self) -> Result<Option<String>, AdapterError> {
        const BODY: &str = "<?xml version=\"1.0\" encoding=\"utf-8\"?><d:propfind xmlns:d=\"DAV:\" xmlns:cs=\"http://calendarserver.org/ns/\"><d:prop><cs:getctag/></d:prop></d:propfind>";
        let r = self.read(ReadVerb::Propfind, &self.collection, "0", BODY)?;
        check(&r, false)?;
        let rs = msxml::parse(&r.body)
            .map_err(|()| AdapterError::Permanent("not_multistatus".into()))?;
        Ok(rs
            .first()
            .and_then(|x| x.prop("getctag"))
            .map(|p| p.text.clone())
            .filter(|s| !s.is_empty()))
    }

    fn full(&self, req: &ChangesRequest<'_>) -> Result<RemoteDelta, AdapterError> {
        let (items, cursor) = self.list()?;
        let mut listed: BTreeMap<RemoteId, ()> = BTreeMap::new();
        let mut want = vec![];
        for (id, etag) in &items {
            let rid = RemoteId(id.clone());
            let same = req.known.get(&rid).is_some_and(|v| v.0 == *etag);
            listed.insert(rid, ());
            if !same {
                want.push((id.clone(), etag.clone()));
            }
        }
        let changed = self.multiget(&want)?;
        let removed = req
            .known
            .keys()
            .filter(|k| !listed.contains_key(*k))
            .cloned()
            .collect();
        Ok(RemoteDelta {
            cursor: cursor.unwrap_or(RemoteCursor(String::new())),
            full: true,
            changed,
            removed,
        })
    }

    fn incremental(
        &self,
        token: &str,
        req: &ChangesRequest<'_>,
    ) -> Result<Option<RemoteDelta>, AdapterError> {
        let body = format!(
            "<?xml version=\"1.0\" encoding=\"utf-8\"?><d:sync-collection xmlns:d=\"DAV:\"><d:sync-token>{}</d:sync-token><d:sync-level>1</d:sync-level><d:prop><d:getetag/></d:prop></d:sync-collection>",
            xml_escape(token)
        );
        let r = self.read(ReadVerb::Report, &self.collection, "0", &body)?;
        // an expired or unknown token: the caller falls back to a full read
        if matches!(r.status, 403 | 409 | 410 | 507) {
            return Ok(None);
        }
        check(&r, false)?;
        let (rs, new_token) = msxml::parse_with_token(&r.body)
            .map_err(|()| AdapterError::Permanent("not_multistatus".into()))?;
        let mut want = vec![];
        let mut removed = vec![];
        for resp in rs {
            let Some(rel) = self.rel(&resp.href) else {
                continue;
            };
            if rel.trim_end_matches('/') == self.collection.trim_end_matches('/') {
                continue;
            }
            if resp.status == Some(404) {
                removed.push(RemoteId(rel));
                continue;
            }
            if !self.is_member(&rel, &resp) {
                continue;
            }
            let Some(e) = resp
                .prop("getetag")
                .map(|p| p.text.clone())
                .filter(|s| !s.is_empty())
            else {
                continue;
            };
            let same = req
                .known
                .get(&RemoteId(rel.clone()))
                .is_some_and(|v| v.0 == e);
            if !same {
                want.push((rel, e));
            }
        }
        let changed = self.multiget(&want)?;
        Ok(Some(RemoteDelta {
            cursor: RemoteCursor(format!(
                "sync:{}",
                new_token.unwrap_or_else(|| token.to_string())
            )),
            full: false,
            changed,
            removed,
        }))
    }
}

impl RemoteCalendar for CalDavAdapter<'_> {
    fn capabilities(&self) -> Capabilities {
        Capabilities {
            incremental: true,
            conditional_writes: true,
            can_suppress_notifications: false,
            version_in_write_answer: true,
        }
    }

    fn new_id(&self, uid: &str) -> RemoteId {
        let mut s = self.collection.clone();
        for b in uid.bytes() {
            if b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'@' | b'-') {
                s.push(b as char);
            } else {
                s.push_str(&format!("%{b:02X}"));
            }
        }
        s.push_str(".ics");
        RemoteId(s)
    }

    fn changes(&self, req: &ChangesRequest<'_>) -> Result<RemoteDelta, AdapterError> {
        match req.since.map(|c| c.0.as_str()) {
            Some(c) if c.starts_with("sync:") => {
                if let Some(d) = self.incremental(&c["sync:".len()..], req)? {
                    return Ok(d);
                }
                self.full(req)
            }
            Some(c) if c.starts_with("ctag:") => {
                // one cheap request when nothing changed
                if self.ctag()?.as_deref() == Some(&c["ctag:".len()..]) {
                    return Ok(RemoteDelta {
                        cursor: RemoteCursor(c.to_string()),
                        full: false,
                        changed: vec![],
                        removed: vec![],
                    });
                }
                self.full(req)
            }
            _ => self.full(req),
        }
    }

    fn put(&self, grant: &WriteGrant, req: &PutRequest<'_>) -> Result<WriteAck, AdapterError> {
        let (k, v) = match &req.precondition {
            Precondition::IfNoneMatch => ("If-None-Match", "*".to_string()),
            Precondition::IfMatch(e) => ("If-Match", e.0.clone()),
        };
        let r = SyncRequest::write(
            grant,
            WriteVerb::Put,
            self.url(&req.id.0)?,
            self.headers(&[("Content-Type", "text/calendar; charset=utf-8"), (k, &v)]),
            req.ics.to_vec(),
        );
        let resp = self.send(r)?;
        match resp.status {
            200 | 201 | 204 => Ok(WriteAck {
                id: req.id.clone(),
                version: resp
                    .header("ETag")
                    .filter(|e| !e.is_empty())
                    .map(|e| RemoteVersion(e.to_string())),
            }),
            _ => Err(map_status(&resp)),
        }
    }

    fn delete(&self, grant: &WriteGrant, req: &DeleteRequest<'_>) -> Result<(), AdapterError> {
        let mut extra: Vec<(&str, String)> = vec![];
        if let Precondition::IfMatch(e) = &req.precondition {
            extra.push(("If-Match", e.0.clone()));
        }
        let extra: Vec<(&str, &str)> = extra.iter().map(|(k, v)| (*k, v.as_str())).collect();
        let r = SyncRequest::write(
            grant,
            WriteVerb::Delete,
            self.url(&req.id.0)?,
            self.headers(&extra),
            vec![],
        );
        let resp = self.send(r)?;
        match resp.status {
            200 | 202 | 204 => Ok(()),
            _ => Err(map_status(&resp)),
        }
    }
}

/// Ok for a 2xx; the mapped error otherwise (`allow_404` is for a caller that treats a missing resource as a value).
fn check(r: &SyncResponse, allow_404: bool) -> Result<(), AdapterError> {
    if (200..300).contains(&r.status) || (allow_404 && r.status == 404) {
        Ok(())
    } else {
        Err(map_status(r))
    }
}

fn map_status(r: &SyncResponse) -> AdapterError {
    match r.status {
        401 => AdapterError::Auth,
        403 => AdapterError::Permanent("forbidden".into()),
        404 => AdapterError::NotFound,
        410 => AdapterError::SyncTokenInvalid,
        412 => AdapterError::PreconditionFailed,
        423 => AdapterError::Transient("locked".into()),
        429 | 503 => AdapterError::RateLimited {
            retry_after_secs: r.header("Retry-After").and_then(|v| v.trim().parse().ok()),
        },
        500..=599 => AdapterError::Transient("server_error".into()),
        s => AdapterError::Permanent(format!("status_{s}")),
    }
}

fn xml_escape(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}
