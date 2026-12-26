// SPDX-License-Identifier: MPL-2.0
//! How a connector reads its source: a trait with three READ verbs. A write (PUT, POST, DELETE, PROPPATCH, MKCOL, a scheduling
//! POST) cannot be expressed in [`Method`], so no connector, present or future, can change the source.
//!
//! The real implementation lives in the fetch binary (the only code with a socket); tests use a recording double.

use std::fmt;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Method {
    Get,
    Propfind,
    Report,
}

impl Method {
    pub fn as_str(self) -> &'static str {
        match self {
            Method::Get => "GET",
            Method::Propfind => "PROPFIND",
            Method::Report => "REPORT",
        }
    }
}

#[derive(Debug, Clone)]
pub struct Request {
    pub method: Method,
    /// absolute `http://host[:port]/path`: always on the configured origin (see [`join`])
    pub url: String,
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
}

#[derive(Debug, Clone)]
pub struct Response {
    pub status: u16,
    pub body: Vec<u8>,
}

/// A failure, as a stable code (never the URL, a header or the body).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TransportError(pub String);

impl fmt::Display for TransportError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for TransportError {}

pub trait Transport {
    fn send(&self, req: &Request) -> Result<Response, TransportError>;
}

/// Credentials of a source. `Debug` never shows a secret.
#[derive(Clone)]
pub enum Auth {
    None,
    Basic { user: String, pass: String },
    Bearer(String),
}

impl fmt::Debug for Auth {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Auth::None => "Auth::None",
            Auth::Basic { .. } => "Auth::Basic(..)",
            Auth::Bearer(_) => "Auth::Bearer(..)",
        })
    }
}

impl Auth {
    /// The `Authorization` header value, if any.
    pub fn header(&self) -> Option<String> {
        match self {
            Auth::None => None,
            Auth::Basic { user, pass } => Some(format!(
                "Basic {}",
                b64(format!("{user}:{pass}").as_bytes())
            )),
            Auth::Bearer(t) => Some(format!("Bearer {t}")),
        }
    }
}

pub fn b64(b: &[u8]) -> String {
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
    if !matches!(scheme.to_ascii_lowercase().as_str(), "http" | "https") {
        return None;
    }
    let host = rest.split(['/', '?', '#']).next()?;
    if host.is_empty() || host.contains('@') {
        return None;
    }
    Some(format!(
        "{}://{}",
        scheme.to_ascii_lowercase(),
        host.to_ascii_lowercase()
    ))
}

/// Resolve a server-given `href` against the configured base. Only the same origin is accepted: a server cannot make the
/// importer talk to another host. `None` = refuse.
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
