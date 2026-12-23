// SPDX-License-Identifier: MPL-2.0
//! The sync side of the transport against a throw-away server on loopback (invented data): write verbs go out only for a request
//! built from a grant, response headers come back (an `ETag` answers a write), statuses such as 412 are values, redirects are not followed.
use eri_connect_http::HttpTransport;
use eri_pim_sync::transport::{ReadVerb, SyncRequest, SyncTransport, WriteVerb};
use eri_pim_sync::{Direction, GlobalFlags, LinkConfig, LinkState, RunMode, WriteGrant};
use std::io::{Read, Write};
use std::net::TcpListener;
use std::sync::{Arc, Mutex};
use std::time::Duration;

fn serve(answers: Vec<Vec<u8>>) -> (u16, Arc<Mutex<Vec<String>>>) {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    let seen = Arc::new(Mutex::new(vec![]));
    let s2 = seen.clone();
    std::thread::spawn(move || {
        for a in answers {
            let Ok((mut c, _)) = l.accept() else { return };
            c.set_read_timeout(Some(Duration::from_secs(5))).ok();
            let mut buf = vec![0u8; 65536];
            let n = c.read(&mut buf).unwrap_or(0);
            s2.lock()
                .unwrap()
                .push(String::from_utf8_lossy(&buf[..n]).to_string());
            c.write_all(&a).ok();
        }
    });
    (port, seen)
}

fn grant() -> WriteGrant {
    let mut l = LinkConfig::new("lnk-1", "work", "/cal/");
    l.enabled = true;
    l.direction = Direction::Both;
    let st = LinkState {
        first_sync_done: true,
        ..LinkState::default()
    };
    let f = GlobalFlags {
        write_enabled: true,
        kill_switch: false,
    };
    WriteGrant::issue(&l, &f, &st, RunMode::Apply).unwrap()
}

#[test]
fn a_granted_write_goes_out_with_its_conditions_and_the_etag_comes_back() {
    let (port, seen) = serve(vec![
        b"HTTP/1.1 201 Created\r\nETag: \"v7\"\r\nContent-Length: 0\r\n\r\n".to_vec(),
        b"HTTP/1.1 412 Precondition Failed\r\nContent-Length: 0\r\n\r\n".to_vec(),
        b"HTTP/1.1 204 No Content\r\n\r\n".to_vec(),
    ]);
    let t = HttpTransport::default();
    let g = grant();
    let url = |p: &str| format!("http://127.0.0.1:{port}{p}");
    let put = SyncRequest::write(
        &g,
        WriteVerb::Put,
        url("/cal/a.ics"),
        vec![
            ("If-None-Match".into(), "*".into()),
            ("Content-Type".into(), "text/calendar".into()),
        ],
        b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n".to_vec(),
    );
    let a = SyncTransport::send(&t, &put).unwrap();
    assert_eq!(a.status, 201);
    assert_eq!(a.header("etag"), Some("\"v7\""));
    let again = SyncRequest::write(
        &g,
        WriteVerb::Put,
        url("/cal/a.ics"),
        vec![("If-Match".into(), "\"old\"".into())],
        b"x".to_vec(),
    );
    assert_eq!(
        SyncTransport::send(&t, &again).unwrap().status,
        412,
        "a precondition failure is a value, not a transport error"
    );
    let del = SyncRequest::write(
        &g,
        WriteVerb::Delete,
        url("/cal/a.ics"),
        vec![("If-Match".into(), "\"v7\"".into())],
        vec![],
    );
    assert_eq!(SyncTransport::send(&t, &del).unwrap().status, 204);
    let seen = seen.lock().unwrap();
    assert!(
        seen[0].starts_with("PUT /cal/a.ics HTTP/1.1\r\n")
            && seen[0].contains("If-None-Match: *\r\n")
            && seen[0].contains("Content-Length: 32\r\n")
    );
    assert!(seen[1].contains("If-Match: \"old\"\r\n"));
    assert!(
        seen[2].starts_with("DELETE /cal/a.ics HTTP/1.1\r\n")
            && !seen[2].contains("Content-Length")
    );
}

#[test]
fn reads_need_no_grant_and_redirects_are_refused() {
    let (port, seen) = serve(vec![
        b"HTTP/1.1 207 Multi-Status\r\nContent-Length: 2\r\n\r\nok".to_vec(),
        b"HTTP/1.1 301 Moved\r\nLocation: http://elsewhere.invalid/\r\nContent-Length: 0\r\n\r\n"
            .to_vec(),
    ]);
    let t = HttpTransport::default();
    let r = SyncRequest::read(
        ReadVerb::Propfind,
        format!("http://127.0.0.1:{port}/cal/"),
        vec![("Depth".into(), "1".into())],
        vec![],
    );
    let a = SyncTransport::send(&t, &r).unwrap();
    assert_eq!((a.status, a.body.as_slice()), (207, &b"ok"[..]));
    assert!(r.granted_link().is_none());
    let b = SyncTransport::send(&t, &r).unwrap_err();
    assert_eq!(b.0, "redirect_refused");
    assert!(seen.lock().unwrap()[0].starts_with("PROPFIND /cal/ HTTP/1.1\r\n"));
}
