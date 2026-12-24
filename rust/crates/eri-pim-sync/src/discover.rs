// SPDX-License-Identifier: MPL-2.0
//! CalDAV calendar discovery (RFC 4791 6.2.1, RFC 5397, RFC 4918): from the address of a server to the calendars under the person's
//! `calendar-home-set`. READ verbs only (PROPFIND), so no grant is involved, and it is a separate call that runs before the adapter
//! exists: `CalDavAdapter::changes` never discovers, which keeps its transcripts as they were.
//!
//! * `start` is a path on the configured origin (the server root, a `/dav` path, a principal or a home). The steps are: `start` ->
//!   `calendar-home-set`, else `current-user-principal` -> its `calendar-home-set`; then the home at depth 1.
//! * Every href goes through [`join`]: a server cannot send the runner to another host. Hrefs are kept exactly as the server wrote them
//!   (percent-encoding included), because re-encoding a collection name can turn an existing collection into a 404.
//! * Collections that are not calendars, calendar subscriptions and collections that cannot hold events are left out.
//! * Errors are codes. Nothing here logs or returns a URL, a credential or a name.

use crate::adapter::AdapterError;
use crate::msxml::{self, Resp};
use crate::transport::{
    Credentials, ReadVerb, SyncRequest, SyncResponse, SyncTransport, join, origin_of,
};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DiscoveredCalendar {
    /// the collection path as the server wrote it, with a trailing slash
    pub href: String,
    pub name: String,
    /// the server did not say the person lacks the rights to write here (a server without the privilege set counts as writable)
    pub writable: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Discovery {
    /// the calendar home as a path, with a trailing slash
    pub home: String,
    pub calendars: Vec<DiscoveredCalendar>,
}

const START_BODY: &str = "<?xml version=\"1.0\" encoding=\"utf-8\"?><d:propfind xmlns:d=\"DAV:\" xmlns:c=\"urn:ietf:params:xml:ns:caldav\"><d:prop><d:current-user-principal/><c:calendar-home-set/></d:prop></d:propfind>";
const HOME_BODY: &str = "<?xml version=\"1.0\" encoding=\"utf-8\"?><d:propfind xmlns:d=\"DAV:\" xmlns:c=\"urn:ietf:params:xml:ns:caldav\"><d:prop><d:resourcetype/><d:displayname/><c:supported-calendar-component-set/><d:current-user-privilege-set/></d:prop></d:propfind>";
const MAX_CALENDARS: usize = 500;

fn propfind(
    t: &dyn SyncTransport,
    base: &str,
    path: &str,
    depth: &str,
    body: &str,
    creds: &Credentials,
) -> Result<Vec<Resp>, AdapterError> {
    let url = join(base, path).ok_or_else(|| AdapterError::Permanent("off_origin".into()))?;
    let req = SyncRequest::read(
        ReadVerb::Propfind,
        url,
        vec![
            ("Authorization".into(), creds.header()),
            ("User-Agent".into(), "eri-pim-sync".into()),
            (
                "Content-Type".into(),
                "application/xml; charset=utf-8".into(),
            ),
            ("Depth".into(), depth.into()),
        ],
        body.as_bytes().to_vec(),
    );
    let r: SyncResponse = t.send(&req).map_err(|e| match e.0.as_str() {
        "tls_not_supported" | "bad_url" | "bad_header" => AdapterError::Permanent(e.0),
        _ => AdapterError::Transient(e.0),
    })?;
    match r.status {
        200..=299 => {}
        401 => return Err(AdapterError::Auth),
        403 => return Err(AdapterError::Permanent("forbidden".into())),
        404 => return Err(AdapterError::Permanent("start_not_found".into())),
        429 | 503 => {
            return Err(AdapterError::RateLimited {
                retry_after_secs: r.header("Retry-After").and_then(|v| v.trim().parse().ok()),
            });
        }
        500..=599 => return Err(AdapterError::Transient("server_error".into())),
        s => return Err(AdapterError::Permanent(format!("status_{s}"))),
    }
    msxml::parse(&r.body).map_err(|()| AdapterError::Permanent("not_multistatus".into()))
}

/// The first href of a property, as a path on the base's origin.
fn path_of(base: &str, resp: &[Resp], prop: &str) -> Option<String> {
    let h = resp
        .iter()
        .find_map(|r| r.prop(prop).and_then(|p| p.hrefs.first()))?;
    let u = join(base, h)?;
    Some(u[origin_of(&u).map_or(0, |o| o.len())..].to_string())
}

fn slash(mut p: String) -> String {
    if !p.ends_with('/') {
        p.push('/');
    }
    p
}

/// Find the calendar home and list the calendars in it. `start` is a path on the origin of `base`.
pub fn discover(
    t: &dyn SyncTransport,
    base: &str,
    start: &str,
    creds: &Credentials,
) -> Result<Discovery, AdapterError> {
    let first = propfind(t, base, start, "0", START_BODY, creds)?;
    let home = match path_of(base, &first, "calendar-home-set") {
        Some(h) => h,
        None => {
            let principal = path_of(base, &first, "current-user-principal")
                .ok_or_else(|| AdapterError::Permanent("no_calendar_home".into()))?;
            let second = propfind(t, base, &principal, "0", START_BODY, creds)?;
            path_of(base, &second, "calendar-home-set")
                .ok_or_else(|| AdapterError::Permanent("no_calendar_home".into()))?
        }
    };
    let home = slash(home);
    let rs = propfind(t, base, &home, "1", HOME_BODY, creds)?;
    let mut calendars = vec![];
    for r in &rs {
        let Some(u) = join(base, &r.href) else {
            continue;
        };
        let path = slash(u[origin_of(&u).map_or(0, |o| o.len())..].to_string());
        if path == home {
            continue;
        }
        let Some(rt) = r.prop("resourcetype") else {
            continue;
        };
        // a calendar, and not a subscription (an ICS feed the server mirrors: read-only by nature)
        if !rt.has_child("calendar") || rt.has_child("subscribed") {
            continue;
        }
        if let Some(cs) = r.prop("supported-calendar-component-set")
            && !cs.children.is_empty()
            && !cs.children.iter().any(|(n, a)| {
                n == "comp"
                    && a.iter()
                        .any(|(k, v)| k == "name" && v.eq_ignore_ascii_case("VEVENT"))
            })
        {
            continue;
        }
        let writable = r.prop("current-user-privilege-set").is_none_or(|p| {
            ["write", "write-content", "bind", "all"]
                .iter()
                .any(|n| p.has_child(n))
        });
        calendars.push(DiscoveredCalendar {
            href: path,
            name: r
                .prop("displayname")
                .map(|p| p.text.clone())
                .unwrap_or_default(),
            writable,
        });
        if calendars.len() >= MAX_CALENDARS {
            break;
        }
    }
    calendars.sort_by(|a, b| a.href.cmp(&b.href));
    Ok(Discovery { home, calendars })
}

/// Whether `collection` (a path or a URL on the origin of `base`) is a calendar in this discovery's home: the only collections a link
/// may point at, so that a link cannot name a path outside the person's calendars.
pub fn in_home(d: &Discovery, base: &str, collection: &str) -> bool {
    let path = if collection.starts_with('/') {
        collection.to_string()
    } else {
        match join(base, collection) {
            Some(u) => u[origin_of(&u).map_or(0, |o| o.len())..].to_string(),
            None => return false,
        }
    };
    let path = slash(path);
    d.calendars.iter().any(|c| c.href == path)
}
