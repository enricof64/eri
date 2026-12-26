// SPDX-License-Identifier: MPL-2.0
//! How a sync adapter reaches a remote: a request/response trait with NO socket in it. The real implementation lives on the socket
//! side (`eri-connect-http`), tests use a recording fake server.
//!
//! The verbs split in two types on purpose. [`ReadVerb`] (GET, PROPFIND, REPORT) builds a request freely. A [`WriteVerb`] (PUT, POST, PATCH,
//! DELETE) builds one only through [`SyncRequest::write`], which takes a `&WriteGrant`: without a grant issued for this link there
//! is no value of a request that writes. This is the guarantee that replaces "no write verbs": *write verbs exist only behind a
//! grant issued for a calendar explicitly enabled for write, with the global flag on.* The importers' `Method` is untouched.

use crate::grant::WriteGrant;
use std::fmt;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum ReadVerb {
    Get,
    Propfind,
    Report,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum WriteVerb {
    Put,
    Delete,
    /// create (the Google Calendar API's `events.insert`)
    Post,
    /// a partial update (the Google Calendar API's `events.patch`)
    Patch,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Verb {
    Read(ReadVerb),
    Write(WriteVerb),
}

impl Verb {
    pub fn as_str(self) -> &'static str {
        match self {
            Verb::Read(ReadVerb::Get) => "GET",
            Verb::Read(ReadVerb::Propfind) => "PROPFIND",
            Verb::Read(ReadVerb::Report) => "REPORT",
            Verb::Write(WriteVerb::Put) => "PUT",
            Verb::Write(WriteVerb::Delete) => "DELETE",
            Verb::Write(WriteVerb::Post) => "POST",
            Verb::Write(WriteVerb::Patch) => "PATCH",
        }
    }
    pub fn is_write(self) -> bool {
        matches!(self, Verb::Write(_))
    }
}

/// One request. The fields are private: a read is built with [`SyncRequest::read`], a write only with [`SyncRequest::write`].
///
/// A write request cannot be built without a grant, and its fields cannot be set by hand:
///
/// ```compile_fail
/// use eri_pim_sync::transport::{SyncRequest, WriteVerb};
/// // no grant to give: there is no way to make one here
/// let _ = SyncRequest::write(WriteVerb::Delete, "http://x.test/a".into(), vec![], vec![]);
/// ```
///
/// ```compile_fail
/// use eri_pim_sync::transport::SyncRequest;
/// let _ = SyncRequest { verb: todo!(), url: String::new(), headers: vec![], body: vec![], link_id: None };
/// ```
#[derive(Clone)]
pub struct SyncRequest {
    verb: Verb,
    url: String,
    headers: Vec<(String, String)>,
    body: Vec<u8>,
    link_id: Option<String>,
}

/// `Debug` shows the verb, the path without its query, the header NAMES and the size of the body: never an `Authorization` value, a
/// cookie, a token or the body.
impl fmt::Debug for SyncRequest {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let names: Vec<&str> = self.headers.iter().map(|(k, _)| k.as_str()).collect();
        f.debug_struct("SyncRequest")
            .field("verb", &self.verb.as_str())
            .field("path", &self.url.split(['?', '#']).next().unwrap_or(""))
            .field("headers", &names)
            .field("body_len", &self.body.len())
            .field("granted_link", &self.link_id)
            .finish()
    }
}

impl SyncRequest {
    pub fn read(
        verb: ReadVerb,
        url: String,
        headers: Vec<(String, String)>,
        body: Vec<u8>,
    ) -> SyncRequest {
        SyncRequest {
            verb: Verb::Read(verb),
            url,
            headers,
            body,
            link_id: None,
        }
    }

    /// A request that changes the remote. Needs the grant of the link it is for.
    pub fn write(
        grant: &WriteGrant,
        verb: WriteVerb,
        url: String,
        headers: Vec<(String, String)>,
        body: Vec<u8>,
    ) -> SyncRequest {
        SyncRequest {
            verb: Verb::Write(verb),
            url,
            headers,
            body,
            link_id: Some(grant.link_id().to_string()),
        }
    }

    pub fn verb(&self) -> Verb {
        self.verb
    }
    pub fn url(&self) -> &str {
        &self.url
    }
    pub fn headers(&self) -> &[(String, String)] {
        &self.headers
    }
    pub fn body(&self) -> &[u8] {
        &self.body
    }
    /// The link a write was granted for (`None` for a read).
    pub fn granted_link(&self) -> Option<&str> {
        self.link_id.as_deref()
    }
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.as_str())
    }
}

#[derive(Debug, Clone)]
pub struct SyncResponse {
    pub status: u16,
    /// header names as the server sent them
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
}

impl SyncResponse {
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.as_str())
    }
}

/// A failure, as a stable code (never the URL, a header or the body).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SyncTransportError(pub String);

impl fmt::Display for SyncTransportError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for SyncTransportError {}

pub trait SyncTransport {
    fn send(&self, req: &SyncRequest) -> Result<SyncResponse, SyncTransportError>;
}

/// Credentials of a remote. `Debug` never shows a secret; no error code carries one.
#[derive(Clone)]
pub enum Credentials {
    Basic { user: String, pass: String },
    Bearer(String),
}

impl fmt::Debug for Credentials {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Credentials::Basic { .. } => "Credentials::Basic(..)",
            Credentials::Bearer(_) => "Credentials::Bearer(..)",
        })
    }
}

impl Credentials {
    pub fn header(&self) -> String {
        match self {
            Credentials::Basic { user, pass } => {
                format!("Basic {}", b64(format!("{user}:{pass}").as_bytes()))
            }
            Credentials::Bearer(t) => format!("Bearer {t}"),
        }
    }
}

fn b64(b: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut o = String::with_capacity(b.len().div_ceil(3) * 4);
    for c in b.chunks(3) {
        let n = (u32::from(c[0]) << 16)
            | (u32::from(*c.get(1).unwrap_or(&0)) << 8)
            | u32::from(*c.get(2).unwrap_or(&0));
        o.push(T[(n >> 18) as usize & 63] as char);
        o.push(T[(n >> 12) as usize & 63] as char);
        o.push(if c.len() > 1 {
            T[(n >> 6) as usize & 63] as char
        } else {
            '='
        });
        o.push(if c.len() > 2 {
            T[n as usize & 63] as char
        } else {
            '='
        });
    }
    o
}

/// `scheme://host[:port]` of a URL, lower-cased; `None` when it is not an absolute http(s) URL.
pub fn origin_of(url: &str) -> Option<String> {
    let (scheme, rest) = url.split_once("://")?;
    let scheme = scheme.to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return None;
    }
    let host = rest.split(['/', '?', '#']).next()?;
    if host.is_empty() || host.contains('@') {
        return None;
    }
    Some(format!("{scheme}://{}", host.to_ascii_lowercase()))
}

/// Resolve a server-given `href` against the configured base. Only the same origin is accepted: a server cannot make the adapter
/// talk to another host. `None` = refuse.
pub fn join(base: &str, href: &str) -> Option<String> {
    let origin = origin_of(base)?;
    if href.contains("://") {
        return (origin_of(href).as_deref() == Some(origin.as_str())).then(|| href.to_string());
    }
    if href.starts_with('/') && !href.starts_with("//") {
        return Some(format!("{origin}{href}"));
    }
    None
}
