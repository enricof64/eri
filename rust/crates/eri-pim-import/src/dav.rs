// SPDX-License-Identifier: MPL-2.0
//! The generic CardDAV / CalDAV pull connector ("external address-book connector", "external calendar connector"): read-only
//! against any compliant server. It speaks `PROPFIND` and `REPORT` (and nothing else: see [`crate::transport::Method`]).
//!
//! Discovery follows RFC 6764 / 4791 / 6352 as far as a pull needs: the starting URL may be the server root, a principal, a
//! home set or a collection. For every collection the connector lists the resources with their ETags, then fetches them with
//! `addressbook-multiget` / `calendar-multiget` in batches. Every URL it builds is on the configured origin.
//!
//! It never sends anything that could cause a notification: there is no scheduling request in this module, and the server's
//! own scheduling behaviour is irrelevant to a read.

use crate::bundle::{Bundle, SourceKind, SrcCollection, SrcItem};
use crate::msxml::{self, Resp};
use crate::transport::{Auth, Method, Request, Transport, TransportError, join};

/// (path, display name, is an address book, declared components)
type Found = (String, String, bool, Vec<String>);

const BATCH: usize = 50;
/// a source that lists more than this in one collection is refused (a runaway or hostile server)
const MAX_ITEMS: usize = 200_000;

#[derive(Debug, Clone)]
pub struct DavConnector {
    pub source_id: String,
    /// `http://host[:port]`: the origin every request goes to
    pub base: String,
    /// where discovery starts: a path on `base` (`/`, a principal, a home set or a collection)
    pub start: String,
    pub auth: Auth,
}

#[derive(Debug, PartialEq, Eq)]
pub enum FetchError {
    Transport(String),
    /// the server answered something that is not a multistatus, or an error status
    Protocol(&'static str),
}

impl std::fmt::Display for FetchError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            FetchError::Transport(c) => write!(f, "transport: {c}"),
            FetchError::Protocol(c) => write!(f, "protocol: {c}"),
        }
    }
}

impl std::error::Error for FetchError {}

impl From<TransportError> for FetchError {
    fn from(e: TransportError) -> Self {
        FetchError::Transport(e.0)
    }
}

const PROPS_DISCOVERY: &str = r#"<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav" xmlns:cal="urn:ietf:params:xml:ns:caldav"><d:prop><d:resourcetype/><d:displayname/><d:current-user-principal/><c:addressbook-home-set/><cal:calendar-home-set/><cal:supported-calendar-component-set/></d:prop></d:propfind>"#;
const PROPS_LIST: &str = r#"<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:"><d:prop><d:getetag/><d:resourcetype/></d:prop></d:propfind>"#;

impl DavConnector {
    fn headers(&self, depth: &str) -> Vec<(String, String)> {
        let mut h = vec![
            (
                "Content-Type".into(),
                "application/xml; charset=utf-8".into(),
            ),
            ("Depth".into(), depth.into()),
            ("User-Agent".into(), "eri-pim-import".into()),
        ];
        if let Some(a) = self.auth.header() {
            h.push(("Authorization".into(), a));
        }
        h
    }

    fn call(
        &self,
        t: &dyn Transport,
        m: Method,
        path: &str,
        depth: &str,
        body: &str,
    ) -> Result<Vec<Resp>, FetchError> {
        let url = join(&self.base, path).ok_or(FetchError::Protocol("off_origin"))?;
        let r = t.send(&Request {
            method: m,
            url,
            headers: self.headers(depth),
            body: body.as_bytes().to_vec(),
        })?;
        if !(200..300).contains(&r.status) {
            return Err(FetchError::Protocol("status"));
        }
        msxml::parse(&r.body).map_err(|()| FetchError::Protocol("not_multistatus"))
    }

    /// Everything the connector can read at `start`, as a bundle. `fetched_at` is the caller's clock.
    pub fn pull(&self, t: &dyn Transport, fetched_at: &str) -> Result<Bundle, FetchError> {
        let mut bundle = Bundle::new(&self.source_id, SourceKind::Dav, fetched_at);
        bundle.origin = self.base.clone();
        let mut cols: Vec<Found> = vec![];
        let mut queue = vec![self.start.clone()];
        let mut seen = std::collections::BTreeSet::new();
        let mut hops = 0;
        while let Some(path) = queue.pop() {
            hops += 1;
            if hops > 64 || !seen.insert(path.clone()) {
                continue;
            }
            let rs = self.call(t, Method::Propfind, &path, "0", PROPS_DISCOVERY)?;
            let Some(r) = rs.first() else { continue };
            let rt = r.prop("resourcetype");
            let is_book = rt.is_some_and(|p| p.has_child("addressbook"));
            let is_cal = rt.is_some_and(|p| p.has_child("calendar"));
            if is_book || is_cal {
                cols.push((path.clone(), name_of(r), is_book, components_of(r)));
                continue;
            }
            let rel_of = |h: &str| {
                join(&self.base, h).map(|u| {
                    u[crate::transport::origin_of(&u).map_or(0, |o| o.len())..].to_string()
                })
            };
            let principals: Vec<String> = r
                .prop("current-user-principal")
                .map(|p| p.hrefs.iter().filter_map(|h| rel_of(h)).collect())
                .unwrap_or_default();
            let mut homes: Vec<String> = vec![];
            for n in ["addressbook-home-set", "calendar-home-set"] {
                if let Some(p) = r.prop(n) {
                    homes.extend(p.hrefs.iter().filter_map(|h| rel_of(h)));
                }
            }
            if principals.is_empty() && homes.is_empty() {
                // a plain folder (a home reached directly): list its collections
                homes.push(path.clone());
            }
            queue.extend(principals.into_iter().filter(|p| *p != path));
            homes.sort();
            homes.dedup();
            for h in homes {
                cols.extend(self.list_children(t, &h)?);
            }
        }
        cols.sort();
        cols.dedup_by(|a, b| a.0 == b.0);
        for (path, name, book, components) in cols {
            let owner = owner_of(&path);
            let mut col = SrcCollection {
                key: path.clone(),
                owner,
                name,
                book,
                components,
                items: vec![],
            };
            self.fetch_items(t, &path, book, &mut col, &mut bundle)?;
            bundle.collections.push(col);
        }
        Ok(bundle)
    }

    fn list_children(&self, t: &dyn Transport, home: &str) -> Result<Vec<Found>, FetchError> {
        let rs = self.call(t, Method::Propfind, home, "1", PROPS_DISCOVERY)?;
        let mut out = vec![];
        for r in rs {
            let rt = r.prop("resourcetype");
            let (b, c) = (
                rt.is_some_and(|p| p.has_child("addressbook")),
                rt.is_some_and(|p| p.has_child("calendar")),
            );
            if !(b || c) {
                continue;
            }
            let Some(u) = join(&self.base, &r.href) else {
                continue;
            };
            let rel = u[crate::transport::origin_of(&u).map_or(0, |o| o.len())..].to_string();
            out.push((rel, name_of(&r), b, components_of(&r)));
        }
        Ok(out)
    }

    fn fetch_items(
        &self,
        t: &dyn Transport,
        path: &str,
        book: bool,
        col: &mut SrcCollection,
        bundle: &mut Bundle,
    ) -> Result<(), FetchError> {
        let rs = self.call(t, Method::Propfind, path, "1", PROPS_LIST)?;
        let mut hrefs: Vec<(String, Option<String>)> = vec![];
        for r in rs {
            let Some(u) = join(&self.base, &r.href) else {
                *bundle.skipped.entry("off_origin".into()).or_default() += 1;
                continue;
            };
            let rel = u[crate::transport::origin_of(&u).map_or(0, |o| o.len())..].to_string();
            if rel.trim_end_matches('/') == path.trim_end_matches('/')
                || r.prop("resourcetype")
                    .is_some_and(|p| !p.children.is_empty())
            {
                continue;
            }
            hrefs.push((
                rel,
                r.prop("getetag")
                    .map(|p| p.text.clone())
                    .filter(|s| !s.is_empty()),
            ));
        }
        if hrefs.len() > MAX_ITEMS {
            return Err(FetchError::Protocol("too_many_items"));
        }
        hrefs.sort();
        for chunk in hrefs.chunks(BATCH) {
            let body = multiget_body(book, chunk.iter().map(|(h, _)| h.as_str()));
            let name = if book {
                "address-data"
            } else {
                "calendar-data"
            };
            let rs = self.call(t, Method::Report, path, "1", &body)?;
            for r in rs {
                let Some(u) = join(&self.base, &r.href) else {
                    continue;
                };
                let rel = u[crate::transport::origin_of(&u).map_or(0, |o| o.len())..].to_string();
                let Some(d) = r.prop(name) else {
                    *bundle.skipped.entry("fetch_failed".into()).or_default() += 1;
                    continue;
                };
                let etag = r
                    .prop("getetag")
                    .map(|p| p.text.clone())
                    .filter(|s| !s.is_empty());
                // the XML layer already decoded UTF-8; a legacy charset was transcoded (or mangled) by the server: count, do not guess
                if d.text.contains('\u{fffd}') {
                    *bundle.skipped.entry("not_utf8".into()).or_default() += 1;
                    continue;
                }
                col.items.push(SrcItem {
                    id: rel,
                    etag,
                    raw: d.text.clone(),
                });
            }
        }
        col.items.sort_by(|a, b| a.id.cmp(&b.id));
        Ok(())
    }
}

fn name_of(r: &Resp) -> String {
    r.prop("displayname")
        .map(|p| p.text.clone())
        .filter(|s| !s.is_empty())
        .unwrap_or_default()
}

fn components_of(r: &Resp) -> Vec<String> {
    r.prop("supported-calendar-component-set")
        .map(|p| {
            p.children
                .iter()
                .filter(|(n, _)| n == "comp")
                .filter_map(|(_, a)| {
                    a.iter()
                        .find(|(k, _)| k == "name")
                        .map(|(_, v)| v.to_ascii_uppercase())
                })
                .collect()
        })
        .unwrap_or_default()
}

/// `/dav/<kind>/<principal>/<collection>/` -> the principal segment (the one before the collection), or "".
fn owner_of(path: &str) -> String {
    let parts: Vec<&str> = path.split('/').filter(|s| !s.is_empty()).collect();
    if parts.len() >= 2 {
        parts[parts.len() - 2].to_string()
    } else {
        String::new()
    }
}

fn xml_escape(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

fn multiget_body<'a>(book: bool, hrefs: impl Iterator<Item = &'a str>) -> String {
    let mut b = if book {
        String::from(
            "<?xml version=\"1.0\" encoding=\"utf-8\"?><c:addressbook-multiget xmlns:d=\"DAV:\" xmlns:c=\"urn:ietf:params:xml:ns:carddav\"><d:prop><d:getetag/><c:address-data/></d:prop>",
        )
    } else {
        String::from(
            "<?xml version=\"1.0\" encoding=\"utf-8\"?><c:calendar-multiget xmlns:d=\"DAV:\" xmlns:c=\"urn:ietf:params:xml:ns:caldav\"><d:prop><d:getetag/><c:calendar-data/></d:prop>",
        )
    };
    for h in hrefs {
        b.push_str(&format!("<d:href>{}</d:href>", xml_escape(h)));
    }
    b.push_str(if book {
        "</c:addressbook-multiget>"
    } else {
        "</c:calendar-multiget>"
    });
    b
}
