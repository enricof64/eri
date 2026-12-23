// SPDX-License-Identifier: MPL-2.0
//! The HTTP endpoints, over a real loopback socket.
use super::*;
use crate::http::{App, router};
use serde_json::{Value, json};
use tokio::io::{AsyncReadExt, AsyncWriteExt};

async fn call(
    addr: std::net::SocketAddr,
    method: &str,
    path: &str,
    headers: &[(&str, &str)],
    body: &str,
) -> (u16, Value) {
    let mut s = tokio::net::TcpStream::connect(addr).await.unwrap();
    let mut req = format!(
        "{method} {path} HTTP/1.1\r\nHost: t\r\nConnection: close\r\nContent-Length: {}\r\nContent-Type: application/json\r\n",
        body.len()
    );
    for (k, v) in headers {
        req += &format!("{k}: {v}\r\n");
    }
    s.write_all(format!("{req}\r\n{body}").as_bytes())
        .await
        .unwrap();
    let mut out = Vec::new();
    s.read_to_end(&mut out).await.unwrap();
    let t = String::from_utf8_lossy(&out).to_string();
    let status: u16 = t.split(' ').nth(1).unwrap().parse().unwrap();
    let body = t.split("\r\n\r\n").nth(1).unwrap_or("");
    // the body may be chunked: take the JSON object
    let j = body
        .find('{')
        .map(|i| &body[i..=body.rfind('}').unwrap()])
        .unwrap_or("null");
    (status, serde_json::from_str(j).unwrap_or(Value::Null))
}

const P: [(&str, &str); 2] = [("x-eri-person", "alice"), ("x-eri-actor-kind", "person")];

async fn boot(
    name: &str,
    enabled: bool,
) -> (
    std::net::SocketAddr,
    Arc<Engine>,
    FakeClock,
    Arc<FakeSender>,
) {
    let dir = tmp(name);
    let clock = FakeClock::new(T0);
    let s = Arc::new(FakeSender::default());
    let e = Arc::new(engine_on(
        &dir,
        TestDir::with(s.clone()),
        &clock,
        Mode::Live,
    ));
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = l.local_addr().unwrap();
    let app = router(App {
        engine: e.clone(),
        enabled,
    });
    tokio::spawn(async move { axum::serve(l, app).await.unwrap() });
    (addr, e, clock, s)
}

fn body() -> String {
    json!({"to": ["bob@example.com"], "subject": "Hello", "body": "Hi"}).to_string()
}

#[tokio::test]
async fn only_the_persons_own_session_and_a_flag_open_the_routes() {
    let (a, _e, _c, _s) = boot("http-auth", true).await;
    assert_eq!(
        call(a, "GET", "/v1/mail/outbox/status", &[], "").await.0,
        403
    );
    assert_eq!(
        call(
            a,
            "GET",
            "/v1/mail/outbox/status",
            &[("x-eri-person", "alice"), ("x-eri-actor-kind", "agent")],
            ""
        )
        .await
        .0,
        403
    );
    let (st, v) = call(a, "GET", "/v1/mail/outbox/status", &P, "").await;
    assert_eq!((st, v["mode"].as_str()), (200, Some("live")));
    let (a2, ..) = boot("http-off", false).await;
    assert_eq!(
        call(a2, "GET", "/v1/mail/outbox/status", &P, "").await.0,
        404
    );
}

#[tokio::test]
async fn create_send_undo_and_send_later_over_http() {
    let (a, _e, clock, s) = boot("http-flow", true).await;
    let (st, v) = call(
        a,
        "POST",
        "/v1/mail/outbox/mailboxes/box1/cards",
        &P,
        &body(),
    )
    .await;
    assert_eq!(st, 200);
    let id = v["id"].as_str().unwrap().to_string();
    let n = v["nonce"].as_str().unwrap().to_string();
    let nb = json!({"nonce": n}).to_string();
    let url = |op: &str| format!("/v1/mail/outbox/cards/{id}/{op}");
    // the card id alone changes nothing
    let (st, v) = call(a, "POST", &url("send"), &P, "{}").await;
    assert_eq!((st, v["error"]["code"].as_str()), (403, Some("mail.nonce")));
    let wrong = json!({"nonce": "0000"}).to_string();
    assert_eq!(call(a, "POST", &url("undo"), &P, &wrong).await.0, 403);
    assert_eq!(call(a, "POST", &url("cancel"), &P, &wrong).await.0, 403);
    assert!(
        call(a, "GET", &format!("/v1/mail/outbox/cards/{id}"), &P, "")
            .await
            .1
            .get("nonce")
            .is_none()
    );
    let (st, v) = call(a, "POST", &url("send"), &P, &nb).await;
    assert_eq!((st, v["state"].as_str()), (200, Some("sending")));
    let (_, v) = call(a, "POST", &url("undo"), &P, &nb).await;
    assert_eq!(v["state"], "undone");
    let later = json!({"nonce": n, "mode": "later", "at": T0 + 3600, "tz": "UTC"}).to_string();
    let (_, v) = call(a, "POST", &url("send"), &P, &later).await;
    assert_eq!(
        (v["state"].as_str(), v["due_utc"].as_i64()),
        (Some("scheduled"), Some(T0 + 3600))
    );
    let (_, v) = call(a, "POST", &url("cancel"), &P, &nb).await;
    assert_eq!(v["state"], "draft");
    let past = json!({"nonce": n, "mode": "later", "at": 5, "tz": "UTC"}).to_string();
    let (st, v) = call(a, "POST", &url("send"), &P, &past).await;
    assert_eq!(
        (st, v["error"]["code"].as_str()),
        (422, Some("mail.bad_time"))
    );
    let (st, v) = call(a, "GET", "/v1/mail/outbox/cards/mc_missing", &P, "").await;
    assert_eq!(
        (st, v["error"]["code"].as_str()),
        (404, Some("mail.card_missing"))
    );
    clock.advance(1);
    assert_eq!(s.count(), 0);
}

#[tokio::test]
async fn golden_6_the_same_idempotency_key_creates_and_sends_once_and_a_changed_body_is_refused() {
    let (a, e, clock, s) = boot("http-idem", true).await;
    let h = [
        ("x-eri-person", "alice"),
        ("x-eri-actor-kind", "person"),
        ("idempotency-key", "k-1"),
    ];
    let (_, v1) = call(
        a,
        "POST",
        "/v1/mail/outbox/mailboxes/box1/cards",
        &h,
        &body(),
    )
    .await;
    let (_, v2) = call(
        a,
        "POST",
        "/v1/mail/outbox/mailboxes/box1/cards",
        &h,
        &body(),
    )
    .await;
    assert_eq!(v1["id"], v2["id"]);
    let other = json!({"to": ["bob@example.com"], "subject": "Other", "body": "Hi"}).to_string();
    let (st, v) = call(
        a,
        "POST",
        "/v1/mail/outbox/mailboxes/box1/cards",
        &h,
        &other,
    )
    .await;
    assert_eq!(
        (st, v["error"]["code"].as_str()),
        (422, Some("mail.idempotency_mismatch"))
    );
    let id = v1["id"].as_str().unwrap();
    let nb = json!({"nonce": v1["nonce"]}).to_string();
    let hs = [
        ("x-eri-person", "alice"),
        ("x-eri-actor-kind", "person"),
        ("idempotency-key", "k-2"),
    ];
    call(
        a,
        "POST",
        &format!("/v1/mail/outbox/cards/{id}/send"),
        &hs,
        &nb,
    )
    .await;
    call(
        a,
        "POST",
        &format!("/v1/mail/outbox/cards/{id}/send"),
        &hs,
        &nb,
    )
    .await;
    clock.advance(11);
    e.tick().await.unwrap();
    assert_eq!(s.count(), 1);
    // the key survives a restart: it lives in the outbox file
    let (_, v3) = call(
        a,
        "POST",
        "/v1/mail/outbox/mailboxes/box1/cards",
        &h,
        &body(),
    )
    .await;
    assert_eq!(v3["id"], v1["id"]);
}

#[tokio::test]
async fn bad_input_is_a_stable_code() {
    let (a, ..) = boot("http-bad", true).await;
    assert_eq!(
        call(
            a,
            "POST",
            "/v1/mail/outbox/mailboxes/box1/cards",
            &P,
            "{not json"
        )
        .await
        .1["error"]["code"],
        "mail.bad_json"
    );
    let evil =
        json!({"to": ["bob@example.com"], "subject": "x\r\nBcc: e@example.org", "body": "b"})
            .to_string();
    assert_eq!(
        call(a, "POST", "/v1/mail/outbox/mailboxes/box1/cards", &P, &evil)
            .await
            .1["error"]["code"],
        "mail.subject"
    );
    assert_eq!(
        call(
            a,
            "POST",
            "/v1/mail/outbox/mailboxes/nope/cards",
            &P,
            &body()
        )
        .await
        .1["error"]["code"],
        "mail.mailbox"
    );
}
