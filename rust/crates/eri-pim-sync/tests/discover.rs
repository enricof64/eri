// SPDX-License-Identifier: MPL-2.0
//! CalDAV discovery against the fake server (invented data): principal, calendar-home-set, the person's calendars, and what it refuses.
mod support;

use eri_pim_sync::adapter::AdapterError;
use eri_pim_sync::discover::{DiscoveredCalendar, discover, in_home};
use eri_pim_sync::transport::{
    Credentials, SyncRequest, SyncResponse, SyncTransport, SyncTransportError,
};
use support::*;

fn creds() -> Credentials {
    Credentials::Basic {
        user: "bob".into(),
        pass: "pw-not-for-logs".into(),
    }
}

fn cal(href: &str, name: &str, writable: bool) -> DiscoveredCalendar {
    DiscoveredCalendar {
        href: href.into(),
        name: name.into(),
        writable,
    }
}

#[test]
fn from_the_server_root_through_the_principal_to_the_calendars() {
    let dav = FakeDav::new();
    dav.0.borrow_mut().extra_calendars = vec!["home".into()];
    let d = discover(&dav, BASE, "/", &creds()).unwrap();
    assert_eq!(d.home, "/cal/");
    // tasks-only lists, subscriptions and non-calendar collections are left out; hrefs are as the server wrote them
    assert_eq!(
        d.calendars,
        vec![
            cal("/cal/home/", "home", true),
            cal("/cal/shared%20ro/", "Shared", false),
            cal("/cal/work/", "Work", true),
        ]
    );
    assert!(in_home(&d, BASE, "/cal/work/"));
    assert!(
        in_home(&d, BASE, "/cal/work"),
        "a missing slash is the same collection"
    );
    assert!(in_home(&d, BASE, &format!("{BASE}/cal/home/")));
    assert!(
        !in_home(&d, BASE, "/cal/tasks/"),
        "a tasks list is not a calendar"
    );
    assert!(!in_home(&d, BASE, "/cal/feed/"));
    assert!(!in_home(&d, BASE, "/other/work/"), "outside the home");
    assert!(
        !in_home(&d, BASE, "http://evil.example.test/cal/work/"),
        "another origin"
    );
}

#[test]
fn a_server_that_names_the_home_at_the_start_needs_one_step_less() {
    let dav = FakeDav::new();
    dav.0.borrow_mut().direct_home = true;
    let d = discover(&dav, BASE, "/dav/", &creds()).unwrap();
    assert_eq!(d.home, "/cal/");
    assert_eq!(dav.lines().len(), 2, "{:?}", dav.lines());
}

#[test]
fn discovery_only_reads_and_carries_no_grant() {
    let dav = FakeDav::new();
    discover(&dav, BASE, "/", &creds()).unwrap();
    assert_eq!(dav.writes(), 0);
    assert!(
        dav.lines()
            .iter()
            .all(|l| l.starts_with("PROPFIND ") && !l.contains("grant="))
    );
}

#[test]
fn the_failures_are_codes() {
    let dav = FakeDav::new();
    dav.0.borrow_mut().fail.push_back((401, None));
    assert_eq!(
        discover(&dav, BASE, "/", &creds()).unwrap_err(),
        AdapterError::Auth
    );
    dav.0.borrow_mut().fail.push_back((503, Some(7)));
    assert_eq!(
        discover(&dav, BASE, "/", &creds()).unwrap_err(),
        AdapterError::RateLimited {
            retry_after_secs: Some(7)
        }
    );
    dav.0.borrow_mut().fail.push_back((500, None));
    assert!(matches!(
        discover(&dav, BASE, "/", &creds()).unwrap_err(),
        AdapterError::Transient(_)
    ));
    dav.0.borrow_mut().fail.push_back((404, None));
    assert_eq!(
        discover(&dav, BASE, "/", &creds()).unwrap_err(),
        AdapterError::Permanent("start_not_found".into())
    );
}

/// A server that answers every request with the same body.
struct Canned(&'static str);
impl SyncTransport for Canned {
    fn send(&self, _: &SyncRequest) -> Result<SyncResponse, SyncTransportError> {
        Ok(SyncResponse {
            status: 207,
            headers: vec![],
            body: self.0.as_bytes().to_vec(),
        })
    }
}

fn ms(prop: &str) -> String {
    format!(
        "<d:multistatus xmlns:d=\"DAV:\" xmlns:c=\"urn:ietf:params:xml:ns:caldav\"><d:response><d:href>/</d:href><d:propstat><d:prop>{prop}</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response></d:multistatus>"
    )
}

#[test]
fn a_home_on_another_host_is_never_followed_and_no_home_is_a_code() {
    let evil: &'static str = Box::leak(
        ms("<c:calendar-home-set><d:href>http://evil.example.test/cal/</d:href></c:calendar-home-set>").into_boxed_str(),
    );
    assert_eq!(
        discover(&Canned(evil), BASE, "/", &creds()).unwrap_err(),
        AdapterError::Permanent("no_calendar_home".into())
    );
    let none: &'static str = Box::leak(ms("<d:displayname>x</d:displayname>").into_boxed_str());
    assert_eq!(
        discover(&Canned(none), BASE, "/", &creds()).unwrap_err(),
        AdapterError::Permanent("no_calendar_home".into())
    );
    let dtd =
        "<?xml version=\"1.0\"?><!DOCTYPE x [<!ENTITY a \"b\">]><d:multistatus xmlns:d=\"DAV:\"/>";
    assert_eq!(
        discover(&Canned(dtd), BASE, "/", &creds()).unwrap_err(),
        AdapterError::Permanent("not_multistatus".into())
    );
}

#[test]
fn golden_discovery_transcript() {
    let dav = FakeDav::new();
    discover(&dav, BASE, "/dav/", &creds()).unwrap();
    let log: String = dav.lines().iter().map(|l| format!("{l}\n")).collect();
    let path =
        std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/golden/caldav_discovery.txt");
    if std::env::var("UPDATE_GOLDEN").is_ok() {
        std::fs::write(&path, &log).unwrap();
        return;
    }
    assert_eq!(
        log,
        std::fs::read_to_string(&path).expect("missing golden"),
        "UPDATE_GOLDEN=1 to accept"
    );
}
