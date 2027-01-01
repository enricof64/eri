// SPDX-License-Identifier: MPL-2.0
//! The HTTP client against a server that misbehaves: an answer that cannot be read is an error to retry, never "the item is
//! gone" and never an empty folder. Invented data; the server is a scripted socket on loopback.

use eri_sync_core::transport::{TErr, Transport};
use eri_sync_core::types::Rid;
use eri_sync_fs::http::{HttpTransport, error_class};
use std::io::{Read, Write};
use std::net::TcpListener;

/// One canned reply per connection (the bytes are written as they are, then the connection is closed).
fn serve(replies: Vec<Vec<u8>>) -> u16 {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    std::thread::spawn(move || {
        for r in replies {
            let Ok((mut c, _)) = l.accept() else { return };
            // read the request head (and drop it)
            let mut buf = [0u8; 4096];
            let mut got = Vec::new();
            while !got.windows(4).any(|w| w == b"\r\n\r\n") {
                match c.read(&mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => got.extend_from_slice(&buf[..n]),
                }
            }
            let _ = c.write_all(&r);
            let _ = c.flush();
        }
    });
    port
}

fn client(port: u16) -> HttpTransport {
    let mut t = HttpTransport::new(&format!("http://127.0.0.1:{port}"), "docs", "tok").unwrap();
    t.timeout = std::time::Duration::from_secs(5);
    t
}

fn ok(body: &str) -> Vec<u8> {
    format!(
        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}",
        body.len()
    )
    .into_bytes()
}

fn chunked(parts: &[&str], finish: bool) -> Vec<u8> {
    let mut r = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n".to_vec();
    for p in parts {
        r.extend_from_slice(format!("{:x}\r\n{p}\r\n", p.len()).as_bytes());
    }
    if finish {
        r.extend_from_slice(b"0\r\n\r\n");
    }
    r
}

const ITEM: &str = r#"{"id":"it-1","parent":"root-1","name":"Nova.txt","is_dir":false,"size":3,"content_rev":1,"place_rev":1,"dir_rev":0,"etag":"1-abc"}"#;

fn id() -> Rid {
    Rid("it-1".into())
}

fn assert_retry<T: std::fmt::Debug>(r: Result<T, TErr>, class: &str) {
    match r {
        Err(e @ TErr::Net(_)) => assert_eq!(error_class(&e), class, "{e:?}"),
        other => panic!("expected a Net error of class {class}, got {other:?}"),
    }
}

#[test]
fn an_unreadable_200_is_never_a_deleted_item() {
    let cut = b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{\"id\":\"it".to_vec();
    let no_length = b"HTTP/1.1 200 OK\r\n\r\n".to_vec();
    let mut no_length_body = no_length.clone();
    no_length_body.extend_from_slice(ITEM.as_bytes());
    let replies = vec![
        ok(""),
        ok("<html>maintenance</html>"),
        ok("null"),
        ok("{}"),
        ok("[1,2]"),
        cut,
        no_length,
        no_length_body,
        chunked(&[&ITEM[..20]], false),
    ];
    let n = replies.len();
    let mut t = client(serve(replies));
    for i in 0..n {
        let r = t.stat(&id());
        assert!(matches!(r, Err(TErr::Net(_))), "reply {i}: {r:?}");
    }
}

#[test]
fn a_chunked_answer_is_read_whole() {
    let (a, b) = ITEM.split_at(40);
    let mut t = client(serve(vec![chunked(&[a, b], true)]));
    let it = t.stat(&id()).unwrap().unwrap();
    assert_eq!(it.name, "Nova.txt");
}

#[test]
fn a_404_needs_its_code_to_mean_gone() {
    let gone = br#"{"error":{"code":"not_found","message":"no such item"}}"#;
    let mut t = client(serve(vec![
        [
            b"HTTP/1.1 404 Not Found\r\nContent-Length: 55\r\n\r\n".as_slice(),
            gone,
        ]
        .concat(),
        b"HTTP/1.1 404 Not Found\r\nContent-Length: 9\r\n\r\n<html>404".to_vec(),
        b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n".to_vec(),
    ]));
    assert_eq!(t.stat(&id()).unwrap(), None);
    assert!(matches!(t.stat(&id()), Err(TErr::Net(_))));
    assert!(matches!(t.stat(&id()), Err(TErr::Net(_))));
}

#[test]
fn a_malformed_entry_fails_the_listing() {
    let good = format!(r#"{{"items":[{ITEM}],"next":null}}"#);
    let bad = format!(r#"{{"items":[{ITEM},{{"id":"it-2","name":"Luna.txt"}}]}}"#);
    let mut t = client(serve(vec![
        ok(&good),
        ok(&bad),
        ok("{}"),
        ok(""),
        ok(r#"{"items":[],"next":5}"#),
    ]));
    let root = Rid("root-1".into());
    let pg = t.list(&root, None).unwrap();
    assert_eq!(pg.items.len(), 1);
    for _ in 0..4 {
        assert_retry(t.list(&root, None), "bad_answer");
    }
}

#[test]
fn a_spaces_list_that_cannot_be_read_is_not_a_revoked_space() {
    let mut t = client(serve(vec![
        ok("{}"),
        ok(r#"{"spaces":[{"name":"other","epoch":1,"head":2,"root":"r"}]}"#),
        ok(r#"{"spaces":[{"name":"docs","epoch":1,"head":2}]}"#),
        ok(r#"{"spaces":[{"name":"docs","epoch":1,"head":2,"root":"root-1"}]}"#),
    ]));
    assert_retry(t.head(), "bad_answer");
    assert_eq!(t.head().unwrap_err(), TErr::Forbidden); // readable, and ours is not in it
    assert_retry(t.head(), "bad_answer");
    assert_eq!(t.head().unwrap().root.0, "root-1");
}

#[test]
fn changes_with_an_unreadable_entry_are_an_error() {
    let mut t = client(serve(vec![
        ok(r#"{"epoch":1,"cursor":"1.7","changes":[{"id":"it-1"},{"x":1}],"more":false}"#),
        ok(r#"{"epoch":1,"cursor":"1.7","changes":[{"id":"it-1"}],"more":false}"#),
        ok(r#"{"epoch":1,"changes":[],"more":false}"#),
    ]));
    assert_retry(t.changes(1, 5), "bad_answer");
    let c = t.changes(1, 5).unwrap();
    assert_eq!((c.touched.len(), c.cursor), (1, 7));
    assert_retry(t.changes(1, 5), "bad_answer");
}

#[test]
fn a_refused_token_is_forbidden_whatever_the_body_looks_like() {
    let mut t = client(serve(vec![
        b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n".to_vec(),
        b"HTTP/1.1 403 Forbidden\r\n\r\n<html>".to_vec(),
        b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 50\r\n\r\n{".to_vec(),
    ]));
    for _ in 0..3 {
        let e = t.stat(&id()).unwrap_err();
        assert_eq!(e, TErr::Forbidden);
        assert_eq!(error_class(&e), "auth");
    }
}

#[test]
fn errors_are_told_apart() {
    let mut t = client(serve(vec![
        b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n".to_vec(),
        b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 11\r\n\r\n<html>bad\r\n".to_vec(),
        Vec::new(), // closed before any header
    ]));
    assert_retry(t.stat(&id()), "server");
    assert_retry(t.stat(&id()), "server");
    assert_retry(t.stat(&id()), "net");
    // nothing listens any more
    let dead = {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        l.local_addr().unwrap().port()
    };
    assert_retry(client(dead).stat(&id()), "net");
}

#[test]
fn a_tls_failure_is_named() {
    // a server that answers the handshake with plain text
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    std::thread::spawn(move || {
        if let Ok((mut c, _)) = l.accept() {
            let _ = c.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n");
            std::thread::sleep(std::time::Duration::from_millis(500));
        }
    });
    let mut t = HttpTransport::new(&format!("https://127.0.0.1:{port}"), "docs", "tok").unwrap();
    t.timeout = std::time::Duration::from_secs(5);
    assert_retry(t.stat(&id()), "tls");
}

#[test]
fn a_download_cut_in_the_middle_is_an_error() {
    let mut cut = b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nabc".to_vec();
    let mut t = client(serve(vec![
        std::mem::take(&mut cut),
        b"HTTP/1.1 200 OK\r\n\r\nabc".to_vec(),
        chunked(&["abc", "def"], false),
        chunked(&["abc", "def"], true),
        b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\n\r\nabcdef".to_vec(),
    ]));
    for _ in 0..3 {
        let mut out = Vec::new();
        assert!(matches!(t.get(&id(), &mut out), Err(TErr::Net(_))));
    }
    for _ in 0..2 {
        let mut out = Vec::new();
        t.get(&id(), &mut out).unwrap();
        assert_eq!(out, b"abcdef");
    }
}
