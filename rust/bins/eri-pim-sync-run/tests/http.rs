// SPDX-License-Identifier: MPL-2.0
//! The HTTP client of the eri-pim sync routes against a throw-away server on loopback: every request is signed as a service actor and
//! the signature verifies; the path is signed as it is sent (percent-encoded).
use eri_connect_http::HttpTransport;
use eri_pim_sync_run::api::{HttpPim, Pim};
use std::io::{Read, Write};
use std::net::TcpListener;
use std::sync::{Arc, Mutex};

const SECRET: &str = "an-invented-secret-of-at-least-32-bytes!!";

fn serve(answer: &'static str) -> (u16, Arc<Mutex<Vec<String>>>) {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    let seen = Arc::new(Mutex::new(vec![]));
    let s2 = seen.clone();
    std::thread::spawn(move || {
        for _ in 0..3 {
            let Ok((mut c, _)) = l.accept() else { return };
            let mut buf = vec![0u8; 65536];
            let n = c.read(&mut buf).unwrap_or(0);
            s2.lock()
                .unwrap()
                .push(String::from_utf8_lossy(&buf[..n]).to_string());
            let body = answer;
            c.write_all(
                format!(
                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\r\n{body}",
                    body.len()
                )
                .as_bytes(),
            )
            .ok();
        }
    });
    (port, seen)
}

fn header<'a>(req: &'a str, name: &str) -> &'a str {
    req.lines()
        .find_map(|l| {
            l.split_once(": ")
                .filter(|(k, _)| k.eq_ignore_ascii_case(name))
                .map(|(_, v)| v)
        })
        .unwrap_or("")
}

#[test]
fn requests_are_signed_as_a_service_and_the_path_is_signed_as_sent() {
    let (port, seen) = serve(
        r#"{"changes": [{"seq": 4, "uid": "a@example.test", "op": "put", "origin": "person", "at": "2026-12-24T10:00:00Z", "ics": "BEGIN:VCALENDAR"}]}"#,
    );
    let pim = HttpPim::new(
        &format!("http://127.0.0.1:{port}"),
        SECRET,
        HttpTransport::default(),
    );
    let ch = pim.journal("lnk 1", 3).unwrap();
    assert_eq!((ch[0].seq, ch[0].uid.as_str()), (4, "a@example.test"));
    assert!(ch[0].origin.is_person());
    let req = seen.lock().unwrap()[0].clone();
    let line = req.lines().next().unwrap();
    assert_eq!(
        line,
        "GET /v1/pim/sync/runner/lnk%201/journal?after=3 HTTP/1.1"
    );
    let v = eri_actorsig::sig::verify(
        SECRET,
        "GET",
        "/v1/pim/sync/runner/lnk%201/journal",
        header(&req, "X-Request-Id"),
        header(&req, "X-ERI-Actor"),
        header(&req, "X-ERI-Actor-Ts"),
        header(&req, "X-ERI-Actor-Sig"),
        header(&req, "X-ERI-Actor-Ts").parse().unwrap(),
    );
    let eri_actorsig::sig::Verdict::Ok(actor) = v else {
        panic!("{v:?}")
    };
    let a: serde_json::Value = serde_json::from_slice(&actor).unwrap();
    assert_eq!(
        (a["service"].as_bool(), a["via"].as_str()),
        (Some(true), Some("service-token"))
    );
}

#[test]
fn an_unknown_origin_is_data_movement_and_never_a_person() {
    assert!(!eri_pim_sync_run::api::origin_from("").is_person());
    assert!(!eri_pim_sync_run::api::origin_from("whatever").is_person());
    assert!(eri_pim_sync_run::api::origin_from("person").is_person());
}
