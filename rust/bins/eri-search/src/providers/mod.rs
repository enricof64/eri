// SPDX-License-Identifier: MPL-2.0
//! Providers as plain adapters. An adapter is two pure functions: build the request for a query, parse the answer. It never opens a
//! socket and never sees a URL from a client: the host comes from the operator's config (or the adapter's fixed default). Adding a
//! provider is one struct implementing [`Adapter`] and one line in [`registry`].

use serde::{Deserialize, Serialize};
use serde_json::Value;

mod brave;
mod exa;
mod kiwix;
mod searxng;
mod tavily;

/// Error kinds, the same names as the assistant's web search module.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ErrorKind {
    NoKey,
    Auth,
    RateLimited,
    Quota,
    Unavailable,
}

impl ErrorKind {
    pub fn as_str(self) -> &'static str {
        match self {
            ErrorKind::NoKey => "no_key",
            ErrorKind::Auth => "auth",
            ErrorKind::RateLimited => "rate_limited",
            ErrorKind::Quota => "quota",
            ErrorKind::Unavailable => "unavailable",
        }
    }
}

/// `quota` providers spend a plan or a credit at a hosted API; `free` ones cost nothing per call (an internal metasearch);
/// `local` ones search an offline library on this host (an encyclopedia): they lead only for lookup-type queries.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Class {
    Local,
    Free,
    Quota,
}

impl Class {
    pub fn as_str(self) -> &'static str {
        match self {
            Class::Local => "local",
            Class::Free => "free",
            Class::Quota => "quota",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Freshness {
    Day,
    Week,
    Month,
    Year,
}

impl Freshness {
    pub fn parse(s: &str) -> Option<Self> {
        match s.trim().to_ascii_lowercase().as_str() {
            "day" | "d" | "pd" => Some(Freshness::Day),
            "week" | "w" | "pw" => Some(Freshness::Week),
            "month" | "m" | "pm" => Some(Freshness::Month),
            "year" | "y" | "py" => Some(Freshness::Year),
            _ => None,
        }
    }
    pub fn as_str(self) -> &'static str {
        match self {
            Freshness::Day => "day",
            Freshness::Week => "week",
            Freshness::Month => "month",
            Freshness::Year => "year",
        }
    }
    pub fn seconds(self) -> i64 {
        86_400
            * match self {
                Freshness::Day => 1,
                Freshness::Week => 7,
                Freshness::Month => 31,
                Freshness::Year => 366,
            }
    }
}

/// What a client asked, already clipped and normalised.
#[derive(Clone, Debug)]
pub struct Query {
    pub text: String,
    /// two lowercase letters, or none
    pub language: Option<String>,
    pub count: usize,
    pub page: u32,
    pub freshness: Option<Freshness>,
    /// `news` is the only category the hosted providers honour; SearXNG gets the raw list
    pub categories: Option<String>,
    /// a caller profile (general, news, deep, academic, code, local, reference), or none: the classifier decides
    pub profile: Option<String>,
    /// skip the cache read for this call (the answer is still stored): the caller wants fresh data
    pub refresh: bool,
    pub now: i64,
}

impl Query {
    pub fn wants_news(&self) -> bool {
        self.categories
            .as_deref()
            .is_some_and(|c| c.split(',').any(|x| x.trim() == "news"))
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Hit {
    pub title: String,
    pub url: String,
    pub content: String,
    pub engine: String,
}

/// What a provider returned, in one shape.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct ProviderOut {
    pub hits: Vec<Hit>,
    pub answers: Vec<String>,
    /// (title, content)
    pub infoboxes: Vec<(String, String)>,
    /// SearXNG only: distinct engines that contributed results
    pub engines_ok: Option<usize>,
    /// SearXNG only: (engine, reason) of the engines that did not answer (CAPTCHA, access denied, too many requests, suspended...)
    pub unresponsive: Vec<(String, String)>,
    /// local libraries: whether the top hit really is about the query (false = a weak answer, the next provider is asked first)
    pub confident: Option<bool>,
}

/// A request to build, as data. `path` is relative to the provider's base URL.
#[derive(Clone, Debug)]
pub struct HttpReq {
    pub method: &'static str,
    pub path: String,
    pub headers: Vec<(&'static str, String)>,
    pub body: Option<Vec<u8>>,
}

pub trait Adapter: Send + Sync {
    fn name(&self) -> &'static str;
    /// The environment variable of the key, or none when the provider needs no key.
    fn key_env(&self) -> Option<&'static str>;
    /// The fixed host of a hosted provider; empty when the operator must give the URL (an internal SearXNG).
    fn default_base(&self) -> &'static str;
    fn default_class(&self) -> Class;
    /// The highest result page this provider can serve.
    fn max_page(&self) -> u32 {
        1
    }
    /// `opt` is the provider's `content` setting (for the offline library: the name of the book to search)
    fn request(&self, key: Option<&str>, opt: &str, q: &Query) -> HttpReq;
    fn parse(&self, status: u16, body: &[u8], q: &Query) -> Result<ProviderOut, ErrorKind>;
}

/// Every adapter this build knows. One line per provider.
pub fn registry() -> Vec<Box<dyn Adapter>> {
    vec![
        Box::new(kiwix::Kiwix),
        Box::new(brave::Brave),
        Box::new(tavily::Tavily),
        Box::new(exa::Exa),
        Box::new(searxng::Searxng),
    ]
}

pub fn names() -> Vec<&'static str> {
    registry().iter().map(|a| a.name()).collect()
}

// ---- helpers shared by the adapters --------------------------------------------------------------------------------------------------

pub(crate) fn clip(v: Option<&Value>, n: usize) -> String {
    let s = v.and_then(Value::as_str).unwrap_or("");
    s.split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .chars()
        .take(n)
        .collect()
}

pub(crate) fn enc(s: &str) -> String {
    percent_encoding::utf8_percent_encode(s, percent_encoding::NON_ALPHANUMERIC).to_string()
}

/// The HTTP status to an error kind (the table of the assistant's module).
pub(crate) fn classify(status: u16) -> ErrorKind {
    match status {
        401 | 403 => ErrorKind::Auth,
        402 | 432 | 433 => ErrorKind::Quota,
        429 => ErrorKind::RateLimited,
        _ => ErrorKind::Unavailable,
    }
}

pub(crate) fn json(status: u16, body: &[u8]) -> Result<Value, ErrorKind> {
    if status >= 400 {
        return Err(classify(status));
    }
    match serde_json::from_slice::<Value>(body) {
        Ok(v @ Value::Object(_)) => Ok(v),
        _ => Err(ErrorKind::Unavailable),
    }
}

pub(crate) fn count(q: &Query) -> usize {
    q.count.clamp(1, 20)
}
