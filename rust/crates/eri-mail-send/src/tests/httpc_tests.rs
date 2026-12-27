// SPDX-License-Identifier: MPL-2.0
//! The real HTTP client against a scripted server on loopback (plain HTTP, allowed only by `allow_plain`). Invented data.
use crate::gmail::{Http, HttpFail};
use crate::httpc::HttpClient;
use crate::jmap::JmapHttp;
use crate::tls::RustlsConnector;
use std::sync::Arc;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

/// Accepts ONE connection, returns what the client sent, answers `reply` and closes.
async fn serve(reply: Vec<u8>) -> (u16, tokio::task::JoinHandle<String>) {
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = l.local_addr().unwrap().port();
    let h = tokio::spawn(async move {
        let (mut s, _) = l.accept().await.unwrap();
        let mut got = Vec::new();
        let mut buf = [0u8; 4096];
        loop {
            let n = s.read(&mut buf).await.unwrap();
            got.extend_from_slice(&buf[..n]);
            let t = String::from_utf8_lossy(&got).to_string();
            if let Some(i) = t.find("\r\n\r\n") {
                let want = t[..i]
                    .lines()
                    .find_map(|l| {
                        l.to_ascii_lowercase()
                            .strip_prefix("content-length:")
                            .map(|v| v.trim().parse::<usize>().unwrap())
                    })
                    .unwrap_or(0);
                if got.len() >= i + 4 + want {
                    break;
                }
            }
            if n == 0 {
                break;
            }
        }
        s.write_all(&reply).await.unwrap();
        let _ = s.shutdown().await;
        String::from_utf8_lossy(&got).to_string()
    });
    (port, h)
}

fn client(base: &str) -> HttpClient {
    HttpClient::new(Arc::new(RustlsConnector::webpki()), base).allow_plain()
}

#[tokio::test]
async fn gmail_style_calls_carry_the_bearer_and_parse_the_reason_and_retry_after() {
    let body = r#"{"error":{"errors":[{"reason":"rateLimitExceeded"}]}}"#;
    let reply = format!(
        "HTTP/1.1 429 Too Many Requests\r\nRetry-After: 17\r\nContent-Length: {}\r\n\r\n{body}",
        body.len()
    );
    let (port, h) = serve(reply.into_bytes()).await;
    let c = client(&format!("http://127.0.0.1:{port}/gmail/v1/users/me/"));
    let r = Http::post_json(
        &c,
        "/messages/send",
        "tok-invented",
        r#"{"raw":"x"}"#.into(),
    )
    .await
    .unwrap();
    assert_eq!(
        (r.status, r.retry_after_s, r.reason.as_str()),
        (429, Some(17), "rateLimitExceeded")
    );
    let req = h.await.unwrap();
    assert!(req.starts_with("POST /gmail/v1/users/me/messages/send HTTP/1.1\r\n"));
    assert!(req.contains("Authorization: Bearer tok-invented\r\n"));
    assert!(req.contains("Content-Length: 11\r\n") && req.ends_with(r#"{"raw":"x"}"#));
}

#[tokio::test]
async fn a_chunked_answer_and_a_blob_upload_work_for_jmap() {
    let reply = "HTTP/1.1 201 Created\r\nTransfer-Encoding: chunked\r\n\r\n8\r\n{\"blobId\r\n8\r\n\":\"B1\"}\n\r\n0\r\n\r\n";
    let (port, h) = serve(reply.as_bytes().to_vec()).await;
    let c = client("");
    let url = format!("http://127.0.0.1:{port}/upload/acc1/");
    let r = JmapHttp::post_blob(
        &c,
        &url,
        "tok",
        "message/rfc822",
        b"Subject: x\r\n\r\nhi".to_vec(),
    )
    .await
    .unwrap();
    assert_eq!((r.status, r.body["blobId"].as_str()), (201, Some("B1")));
    let req = h.await.unwrap();
    assert!(
        req.contains("Content-Type: message/rfc822\r\n")
            && req.starts_with("POST /upload/acc1/ HTTP/1.1")
    );
}

#[tokio::test]
async fn a_truncated_body_is_lost_and_a_refused_connection_is_connect() {
    let (port, _h) = serve(b"HTTP/1.1 200 OK\r\nContent-Length: 50\r\n\r\n{\"a\":".to_vec()).await;
    let c = client("");
    let r = JmapHttp::get_json(&c, &format!("http://127.0.0.1:{port}/s"), "t").await;
    assert_eq!(r.unwrap_err(), HttpFail::Lost);
    // nobody listens there any more
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let dead = l.local_addr().unwrap().port();
    drop(l);
    let r = JmapHttp::get_json(&c, &format!("http://127.0.0.1:{dead}/s"), "t").await;
    assert_eq!(r.unwrap_err(), HttpFail::Connect);
}

#[tokio::test]
async fn plain_http_header_injection_and_bad_urls_never_leave() {
    let strict = HttpClient::new(Arc::new(RustlsConnector::webpki()), "");
    assert_eq!(
        JmapHttp::get_json(&strict, "http://127.0.0.1:9/s", "t")
            .await
            .unwrap_err(),
        HttpFail::Connect,
        "a bearer never travels in clear unless the operator allowed it"
    );
    let c = client("");
    for (u, t) in [
        ("http://127.0.0.1:9/s", "t\r\nX: y"),
        ("ftp://host/s", "t"),
        ("http://user@127.0.0.1:9/s", "t"),
        ("http://127.0.0.1:9/s p", "t"),
    ] {
        assert_eq!(
            JmapHttp::get_json(&c, u, t).await.unwrap_err(),
            HttpFail::Connect,
            "{u}"
        );
    }
}
