// SPDX-License-Identifier: MPL-2.0
//! The Gmail sender stub against a fake HTTP and fake tokens.
use crate::error::{Outcome, SendError};
use crate::gmail::{GmailSender, Http, HttpFail, HttpResponse, Tokens};
use crate::sender::{Authority, BoxFut, Prepared, Sender};
use base64::Engine as _;
use serde_json::json;
use std::collections::VecDeque;
use std::sync::{Arc, Mutex};

#[derive(Default)]
struct FakeHttp {
    answers: Mutex<VecDeque<Result<HttpResponse, HttpFail>>>,
    posts: Mutex<Vec<(String, String, String)>>, // path, bearer, body
}

impl Http for FakeHttp {
    fn post_json<'a>(
        &'a self,
        path: &'a str,
        bearer: &'a str,
        body: String,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>> {
        Box::pin(async move {
            self.posts
                .lock()
                .unwrap()
                .push((path.into(), bearer.into(), body));
            self.answers
                .lock()
                .unwrap()
                .pop_front()
                .unwrap_or(Err(HttpFail::Lost))
        })
    }
    fn get<'a>(&'a self, _p: &'a str, _b: &'a str) -> BoxFut<'a, Result<HttpResponse, HttpFail>> {
        Box::pin(async move {
            self.answers
                .lock()
                .unwrap()
                .pop_front()
                .unwrap_or(Err(HttpFail::Lost))
        })
    }
}

#[derive(Default)]
struct FakeTokens {
    asked: Mutex<Vec<(&'static str, bool)>>,
    fail: Mutex<Option<SendError>>,
}

impl Tokens for FakeTokens {
    fn token<'a>(&'a self, u: &'static str, fresh: bool) -> BoxFut<'a, Result<String, SendError>> {
        Box::pin(async move {
            self.asked.lock().unwrap().push((u, fresh));
            if let Some(e) = self.fail.lock().unwrap().clone() {
                return Err(e);
            }
            Ok(format!("tok-{u}-{}", if fresh { "new" } else { "old" }))
        })
    }
}

fn r(
    status: u16,
    reason: &str,
    retry: Option<u64>,
    body: serde_json::Value,
) -> Result<HttpResponse, HttpFail> {
    Ok(HttpResponse {
        status,
        retry_after_s: retry,
        reason: reason.into(),
        body,
    })
}

fn setup(a: Vec<Result<HttpResponse, HttpFail>>) -> (GmailSender, Arc<FakeHttp>, Arc<FakeTokens>) {
    let h = Arc::new(FakeHttp::default());
    *h.answers.lock().unwrap() = a.into();
    let t = Arc::new(FakeTokens::default());
    (GmailSender::new(h.clone(), t.clone()), h, t)
}

fn msg(thread: &str) -> Prepared {
    Prepared {
        mailbox: "box1".into(),
        mail_from: "alice@example.com".into(),
        rcpt: vec!["bob@example.com".into()],
        message_id: "<eri.abc@example.com>".into(),
        thread_id: thread.into(),
        rfc822: b"Subject: x\r\nMessage-ID: <eri.abc@example.com>\r\n\r\nhi\r\n".to_vec(),
    }
}

fn auth() -> Authority {
    Authority::person_click("alice", "box1")
}

#[tokio::test]
async fn send_posts_raw_and_thread_with_the_send_token() {
    let (g, h, t) = setup(vec![r(
        200,
        "",
        None,
        json!({"id": "g1", "threadId": "t9"}),
    )]);
    let ok = g.send(&msg("t9"), &auth()).await.unwrap();
    assert_eq!(
        (ok.provider_id.as_str(), ok.thread_id.as_str()),
        ("g1", "t9")
    );
    let p = h.posts.lock().unwrap();
    assert_eq!(p[0].0, "/messages/send");
    assert_eq!(p[0].1, "tok-send-old");
    let b: serde_json::Value = serde_json::from_str(&p[0].2).unwrap();
    assert_eq!(b["threadId"], "t9");
    let raw = base64::engine::general_purpose::URL_SAFE
        .decode(b["raw"].as_str().unwrap())
        .unwrap();
    assert!(
        String::from_utf8(raw)
            .unwrap()
            .contains("Message-ID: <eri.abc@example.com>")
    );
    assert_eq!(*t.asked.lock().unwrap(), vec![("send", false)]);
}

#[tokio::test]
async fn a_401_refreshes_the_token_once_then_it_is_a_reauth() {
    let (g, h, t) = setup(vec![
        r(401, "", None, json!({})),
        r(200, "", None, json!({"id": "g2"})),
    ]);
    assert!(g.send(&msg(""), &auth()).await.is_ok());
    assert_eq!(
        *t.asked.lock().unwrap(),
        vec![("send", false), ("send", true)]
    );
    assert_eq!(h.posts.lock().unwrap().len(), 2);
    let (g, h, _) = setup(vec![
        r(401, "", None, json!({})),
        r(401, "", None, json!({})),
    ]);
    let e = g.send(&msg(""), &auth()).await.unwrap_err();
    assert_eq!(
        (e.code, e.outcome, e.retryable),
        ("mail.needs_reauth", Outcome::NotSent, false)
    );
    assert_eq!(h.posts.lock().unwrap().len(), 2);
}

#[tokio::test]
async fn the_outcome_table() {
    let cases: Vec<(Result<HttpResponse, HttpFail>, &str, Outcome, bool)> = vec![
        (
            r(429, "", Some(120), json!({})),
            "mail.rate_limited",
            Outcome::NotSent,
            true,
        ),
        (
            r(403, "userRateLimitExceeded", None, json!({})),
            "mail.rate_limited",
            Outcome::NotSent,
            true,
        ),
        (
            r(403, "insufficientPermissions", None, json!({})),
            "mail.scope_needed",
            Outcome::NotSent,
            false,
        ),
        (
            r(403, "accessNotConfigured", None, json!({})),
            "mail.not_enabled",
            Outcome::NotSent,
            false,
        ),
        (
            r(400, "", None, json!({})),
            "mail.rejected",
            Outcome::NotSent,
            false,
        ),
        (
            r(500, "", None, json!({})),
            "mail.unknown",
            Outcome::Unknown,
            false,
        ),
        (
            r(503, "", None, json!({})),
            "mail.unknown",
            Outcome::Unknown,
            false,
        ),
        (
            Err(HttpFail::Connect),
            "mail.unreachable",
            Outcome::NotSent,
            true,
        ),
        (Err(HttpFail::Lost), "mail.unknown", Outcome::Unknown, false),
    ];
    for (ans, code, out, retry) in cases {
        let (g, _, _) = setup(vec![ans]);
        let e = g.send(&msg(""), &auth()).await.unwrap_err();
        assert_eq!(
            (e.code, e.outcome, e.retryable),
            (code, out, retry),
            "{code}"
        );
    }
    let (g, _, _) = setup(vec![r(429, "", Some(120), json!({}))]);
    assert_eq!(
        g.send(&msg(""), &auth()).await.unwrap_err().retry_after_s,
        120
    );
}

#[tokio::test]
async fn token_failures_stop_before_any_request_and_a_foreign_proof_is_refused() {
    let (g, h, t) = setup(vec![]);
    *t.fail.lock().unwrap() = Some(SendError::not_sent("mail.scope_needed"));
    assert_eq!(
        g.send(&msg(""), &auth()).await.unwrap_err().code,
        "mail.scope_needed"
    );
    assert!(h.posts.lock().unwrap().is_empty());
    let (g, h, _) = setup(vec![r(200, "", None, json!({}))]);
    assert_eq!(
        g.send(&msg(""), &Authority::person_click("alice", "x"))
            .await
            .unwrap_err()
            .code,
        "mail.person_only"
    );
    assert_eq!(
        g.send(&msg("bad thread!"), &auth()).await.unwrap_err().code,
        "mail.bad_thread"
    );
    assert!(h.posts.lock().unwrap().is_empty());
}

#[tokio::test]
async fn find_sent_answers_true_false_or_cannot_tell() {
    let (g, _, t) = setup(vec![
        r(200, "", None, json!({"messages": [{"id": "x"}]})),
        r(200, "", None, json!({})),
        r(500, "", None, json!({})),
    ]);
    assert_eq!(
        g.find_sent("box1", "<eri.abc@example.com>").await,
        Some(true)
    );
    assert_eq!(
        g.find_sent("box1", "<eri.abc@example.com>").await,
        Some(false)
    );
    assert_eq!(g.find_sent("box1", "<eri.abc@example.com>").await, None);
    assert_eq!(g.find_sent("box1", "bad id").await, None);
    assert!(t.asked.lock().unwrap().iter().all(|(u, _)| *u == "read"));
}
