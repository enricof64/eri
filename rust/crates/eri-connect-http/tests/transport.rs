// SPDX-License-Identifier: MPL-2.0
//! The transport against a throw-away server on loopback (invented data, no outside host): it sends exactly the request it was
//! given, decodes the answers, and refuses what it must.
use eri_connect_http::HttpTransport;
use eri_pim_import::transport::{Method, Request, Transport};
use std::io::{Read, Write};
use std::net::TcpListener;
use std::sync::{Arc, Mutex};
use std::time::Duration;

/// Serve `answers` in order, one per connection; return what each request looked like.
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

fn req(m: Method, port: u16, path: &str, body: &str) -> Request {
    Request {
        method: m,
        url: format!("http://127.0.0.1:{port}{path}"),
        headers: vec![
            ("Depth".into(), "1".into()),
            ("Authorization".into(), "Basic eA==".into()),
        ],
        body: body.as_bytes().to_vec(),
    }
}

#[test]
fn it_sends_the_given_verb_and_decodes_both_framings() {
    let (port, seen) = serve(vec![
        b"HTTP/1.1 207 Multi-Status\r\nContent-Length: 5\r\n\r\nhello".to_vec(),
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n2;ext=1\r\nde\r\n0\r\n\r\n".to_vec(),
    ]);
    let t = HttpTransport::default();
    let a = t
        .send(&req(Method::Propfind, port, "/dav/x?y=1", "<body/>"))
        .unwrap();
    assert_eq!((a.status, a.body.as_slice()), (207, &b"hello"[..]));
    let b = t.send(&req(Method::Report, port, "/r", "")).unwrap();
    assert_eq!(b.body, b"abcde");
    let seen = seen.lock().unwrap();
    assert!(
        seen[0].starts_with("PROPFIND /dav/x?y=1 HTTP/1.1\r\n"),
        "{}",
        seen[0]
    );
    assert!(
        seen[0].contains(&format!("Host: 127.0.0.1:{port}\r\n"))
            && seen[0].contains("Depth: 1\r\n")
            && seen[0].contains("Content-Length: 7\r\n")
            && seen[0].ends_with("<body/>")
    );
    assert!(seen[1].starts_with("REPORT /r HTTP/1.1\r\n") && !seen[1].contains("Content-Length"));
    // no write verb was ever on the wire
    assert!(seen.iter().all(|s| {
        ["GET ", "PROPFIND ", "REPORT "]
            .iter()
            .any(|v| s.starts_with(v))
    }));
}

#[test]
fn it_refuses_tls_redirects_encoded_bodies_and_header_injection() {
    let t = HttpTransport {
        timeout: Duration::from_secs(5),
    };
    let e = |r: Request| t.send(&r).unwrap_err().0;
    assert_eq!(
        e(Request {
            method: Method::Get,
            url: "https://dav.example.test/".into(),
            headers: vec![],
            body: vec![]
        }),
        "tls_not_supported"
    );
    assert_eq!(
        e(Request {
            method: Method::Get,
            url: "ftp://x/".into(),
            headers: vec![],
            body: vec![]
        }),
        "bad_url"
    );
    assert_eq!(
        e(Request {
            method: Method::Get,
            url: "http://user@h/".into(),
            headers: vec![],
            body: vec![]
        }),
        "bad_url"
    );
    let (port, _) = serve(vec![b"HTTP/1.1 302 Found\r\nLocation: http://elsewhere.example.test/\r\nContent-Length: 0\r\n\r\n".to_vec(), b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: 1\r\n\r\nx".to_vec()]);
    assert_eq!(e(req(Method::Get, port, "/", "")), "redirect_refused");
    assert_eq!(e(req(Method::Get, port, "/", "")), "encoded_response");
    let mut bad = req(Method::Get, 1, "/", "");
    bad.headers.push(("X-A\r\nInjected".into(), "v".into()));
    assert_eq!(e(bad), "bad_header");
    let mut bad = req(Method::Get, 1, "/", "");
    bad.headers.push(("X-A".into(), "v\r\nInjected: 1".into()));
    assert_eq!(e(bad), "bad_header");
    // a closed port is a code, not a panic or a hang
    assert_eq!(e(req(Method::Get, 1, "/", "")), "connect");
}
