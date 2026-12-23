// SPDX-License-Identifier: MPL-2.0
//! The JMAP sender against a scripted fake HTTP and fake tokens. Invented data.
use crate::error::{Outcome, SendError};
use crate::gmail::{HttpFail, HttpResponse, Tokens};
use crate::jmap::{JmapHttp, JmapSender};
use crate::sender::{Authority, BoxFut, Prepared, Sender};
use serde_json::{Value, json};
use std::collections::VecDeque;
use std::sync::{Arc, Mutex};

const SESSION: &str = "https://mail.example.com/.well-known/jmap";

#[derive(Default)]
struct FakeHttp {
    answers: Mutex<VecDeque<Result<HttpResponse, HttpFail>>>,
    seen: Mutex<Vec<(String, String, String, String)>>, // verb, url, bearer, body
}

impl FakeHttp {
    fn next(
        &self,
        verb: &str,
        url: &str,
        bearer: &str,
        body: String,
    ) -> Result<HttpResponse, HttpFail> {
        self.seen
            .lock()
            .unwrap()
            .push((verb.into(), url.into(), bearer.into(), body));
        self.answers
            .lock()
            .unwrap()
            .pop_front()
            .unwrap_or(Err(HttpFail::Lost))
    }
}

impl JmapHttp for FakeHttp {
    fn get_json<'a>(
        &'a self,
        u: &'a str,
        b: &'a str,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>> {
        Box::pin(async move { self.next("GET", u, b, String::new()) })
    }
    fn post_json<'a>(
        &'a self,
        u: &'a str,
        b: &'a str,
        body: String,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>> {
        Box::pin(async move { self.next("POST", u, b, body) })
    }
    fn post_blob<'a>(
        &'a self,
        u: &'a str,
        b: &'a str,
        _ct: &'a str,
        body: Vec<u8>,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>> {
        Box::pin(async move { self.next("BLOB", u, b, String::from_utf8_lossy(&body).into()) })
    }
}

#[derive(Default)]
struct FakeTokens {
    asked: Mutex<Vec<(&'static str, bool)>>,
}

impl Tokens for FakeTokens {
    fn token<'a>(&'a self, u: &'static str, fresh: bool) -> BoxFut<'a, Result<String, SendError>> {
        Box::pin(async move {
            self.asked.lock().unwrap().push((u, fresh));
            Ok(format!("tok-{u}-{}", if fresh { "new" } else { "old" }))
        })
    }
}

fn ok(body: Value) -> Result<HttpResponse, HttpFail> {
    st(200, body)
}

fn st(status: u16, body: Value) -> Result<HttpResponse, HttpFail> {
    Ok(HttpResponse {
        status,
        retry_after_s: None,
        reason: String::new(),
        body,
    })
}

fn session() -> Value {
    json!({
        "capabilities": {"urn:ietf:params:jmap:core": {}, "urn:ietf:params:jmap:mail": {}, "urn:ietf:params:jmap:submission": {}},
        "primaryAccounts": {"urn:ietf:params:jmap:mail": "a1", "urn:ietf:params:jmap:submission": "a1"},
        "apiUrl": "https://mail.example.com/api", "uploadUrl": "https://mail.example.com/up/{accountId}/"
    })
}

fn pre() -> Value {
    json!({"methodResponses": [
        ["Identity/get", {"list": [{"id": "idA", "email": "Alice@Example.com"}, {"id": "idB", "email": "info@example.com"}]}, "i"],
        ["Mailbox/get", {"list": [{"id": "mi", "role": "inbox"}, {"id": "md", "role": "drafts"}, {"id": "ms", "role": "sent"}]}, "m"]
    ]})
}

fn done() -> Value {
    json!({"methodResponses": [
        ["Email/import", {"created": {"e": {"id": "E1", "threadId": "T9"}}}, "i"],
        ["EmailSubmission/set", {"created": {"s": {"id": "S1"}}}, "s"]
    ]})
}

fn setup(a: Vec<Result<HttpResponse, HttpFail>>) -> (JmapSender, Arc<FakeHttp>, Arc<FakeTokens>) {
    let h = Arc::new(FakeHttp::default());
    *h.answers.lock().unwrap() = a.into();
    let t = Arc::new(FakeTokens::default());
    (JmapSender::new(h.clone(), t.clone(), SESSION), h, t)
}

fn msg() -> Prepared {
    Prepared {
        mailbox: "box1".into(),
        mail_from: "alice@example.com".into(),
        rcpt: vec!["bob@example.com".into(), "cy@example.com".into()],
        message_id: "<eri.abc@example.com>".into(),
        thread_id: String::new(),
        rfc822: b"Subject: x\r\nMessage-ID: <eri.abc@example.com>\r\n\r\nhi\r\n".to_vec(),
    }
}

fn auth() -> Authority {
    Authority::person_click("alice", "box1")
}

fn happy() -> Vec<Result<HttpResponse, HttpFail>> {
    vec![
        ok(session()),
        ok(pre()),
        ok(json!({"blobId": "B1"})),
        ok(done()),
    ]
}

#[tokio::test]
async fn send_imports_then_submits_with_the_matching_identity_and_the_envelope() {
    let (j, h, t) = setup(happy());
    let r = j.send(&msg(), &auth()).await.unwrap();
    assert_eq!(
        (r.provider_id.as_str(), r.thread_id.as_str(), r.note),
        ("S1", "T9", "")
    );
    let seen = h.seen.lock().unwrap();
    assert_eq!(
        seen.iter().map(|s| s.0.as_str()).collect::<Vec<_>>(),
        ["GET", "POST", "BLOB", "POST"]
    );
    assert_eq!(seen[2].1, "https://mail.example.com/up/a1/");
    assert!(seen[2].3.contains("Message-ID: <eri.abc@example.com>"));
    let b: Value = serde_json::from_str(&seen[3].3).unwrap();
    let calls = &b["methodCalls"];
    assert_eq!(calls[0][0], "Email/import");
    assert_eq!(calls[0][1]["emails"]["e"]["blobId"], "B1");
    assert_eq!(
        calls[0][1]["emails"]["e"]["mailboxIds"],
        json!({"md": true})
    );
    let sub = &calls[1][1];
    assert_eq!(sub["create"]["s"]["identityId"], "idA"); // matched ignoring case
    assert_eq!(sub["create"]["s"]["emailId"], "#e");
    assert_eq!(
        sub["create"]["s"]["envelope"]["rcptTo"],
        json!([{"email": "bob@example.com"}, {"email": "cy@example.com"}])
    );
    assert_eq!(sub["onSuccessUpdateEmail"]["#s"]["mailboxIds/ms"], true);
    assert_eq!(
        sub["onSuccessUpdateEmail"]["#s"]["mailboxIds/md"],
        Value::Null
    );
    assert_eq!(*t.asked.lock().unwrap(), vec![("send", false)]);
    // nothing but the allow-listed methods ever left
    for s in seen.iter().filter(|s| s.0 == "POST") {
        let b: Value = serde_json::from_str(&s.3).unwrap();
        for c in b["methodCalls"].as_array().unwrap() {
            assert!(
                [
                    "Identity/get",
                    "Mailbox/get",
                    "Email/import",
                    "EmailSubmission/set"
                ]
                .contains(&c[0].as_str().unwrap())
            );
        }
    }
}

#[tokio::test]
async fn an_address_without_an_identity_is_refused_before_anything_is_uploaded() {
    let (j, h, _t) = setup(vec![ok(session()), ok(pre())]);
    let mut m = msg();
    m.mail_from = "stranger@example.com".into();
    let e = j.send(&m, &auth()).await.unwrap_err();
    assert_eq!(
        (e.code, e.outcome),
        ("mail.identity_unknown", Outcome::NotSent)
    );
    assert_eq!(
        h.seen
            .lock()
            .unwrap()
            .iter()
            .filter(|s| s.0 == "BLOB")
            .count(),
        0
    );
}

#[tokio::test]
async fn a_session_that_points_to_another_origin_is_refused() {
    let mut s = session();
    s["apiUrl"] = json!("https://elsewhere.example.net/api");
    let (j, h, _t) = setup(vec![ok(s)]);
    let e = j.send(&msg(), &auth()).await.unwrap_err();
    assert_eq!(e.code, "mail.bad_session");
    assert_eq!(h.seen.lock().unwrap().len(), 1);
}

#[tokio::test]
async fn a_server_without_submission_is_not_enabled() {
    let mut s = session();
    s["capabilities"]
        .as_object_mut()
        .unwrap()
        .remove("urn:ietf:params:jmap:submission");
    let (j, _h, _t) = setup(vec![ok(s)]);
    assert_eq!(
        j.send(&msg(), &auth()).await.unwrap_err().code,
        "mail.not_enabled"
    );
}

#[tokio::test]
async fn a_refused_submission_is_not_sent_and_names_why() {
    for (ty, code, retry) in [
        ("forbiddenFrom", "mail.identity_forbidden", false),
        ("rateLimit", "mail.rate_limited", true),
        ("invalidEmail", "mail.rejected", false),
    ] {
        let last = ok(json!({"methodResponses": [
            ["Email/import", {"created": {"e": {"id": "E1"}}}, "i"],
            ["EmailSubmission/set", {"notCreated": {"s": {"type": ty}}}, "s"]]}));
        let (j, _h, _t) = setup(vec![
            ok(session()),
            ok(pre()),
            ok(json!({"blobId": "B1"})),
            last,
        ]);
        let e = j.send(&msg(), &auth()).await.unwrap_err();
        assert_eq!(
            (e.code, e.outcome, e.retryable),
            (code, Outcome::NotSent, retry),
            "{ty}"
        );
    }
}

#[tokio::test]
async fn an_answer_lost_on_the_last_request_is_unknown_and_never_retried() {
    for last in [Err(HttpFail::Lost), st(502, json!({}))] {
        let (j, h, _t) = setup(vec![
            ok(session()),
            ok(pre()),
            ok(json!({"blobId": "B1"})),
            last,
        ]);
        let e = j.send(&msg(), &auth()).await.unwrap_err();
        assert_eq!(
            (e.code, e.outcome, e.retryable),
            ("mail.unknown", Outcome::Unknown, false)
        );
        assert_eq!(
            h.seen
                .lock()
                .unwrap()
                .iter()
                .filter(|s| s.0 == "POST")
                .count(),
            2
        );
    }
}

#[tokio::test]
async fn a_failure_before_the_last_request_is_retryable_and_nothing_was_submitted() {
    let (j, _h, _t) = setup(vec![ok(session()), ok(pre()), Err(HttpFail::Lost)]);
    let e = j.send(&msg(), &auth()).await.unwrap_err();
    assert_eq!(
        (e.code, e.outcome, e.retryable),
        ("mail.unreachable", Outcome::NotSent, true)
    );
}

#[tokio::test]
async fn a_401_refreshes_the_token_once() {
    let mut a = vec![st(401, json!({}))];
    a.extend(happy());
    let (j, _h, t) = setup(a);
    assert!(j.send(&msg(), &auth()).await.is_ok());
    assert_eq!(
        *t.asked.lock().unwrap(),
        vec![("send", false), ("send", true)]
    );
    let (j, _h, _t) = setup(vec![st(401, json!({})), st(401, json!({}))]);
    assert_eq!(
        j.send(&msg(), &auth()).await.unwrap_err().code,
        "mail.needs_reauth"
    );
}

#[tokio::test]
async fn without_a_sent_mailbox_the_copy_stays_and_says_so() {
    let p = json!({"methodResponses": [
        ["Identity/get", {"list": [{"id": "idA", "email": "alice@example.com"}]}, "i"],
        ["Mailbox/get", {"list": [{"id": "md", "role": "drafts"}]}, "m"]]});
    let (j, h, _t) = setup(vec![
        ok(session()),
        ok(p),
        ok(json!({"blobId": "B1"})),
        ok(done()),
    ]);
    let r = j.send(&msg(), &auth()).await.unwrap();
    assert_eq!(r.note, "sent_copy_not_saved");
    let b: Value = serde_json::from_str(&h.seen.lock().unwrap()[3].3).unwrap();
    let up = &b["methodCalls"][1][1]["onSuccessUpdateEmail"]["#s"];
    assert!(up.get("mailboxIds/md").is_none() && up["keywords/$draft"].is_null());
}

#[tokio::test]
async fn the_wrong_person_is_refused_before_any_request() {
    let (j, h, _t) = setup(vec![]);
    let e = j
        .send(&msg(), &Authority::person_click("alice", "other"))
        .await
        .unwrap_err();
    assert_eq!(e.code, "mail.person_only");
    assert!(h.seen.lock().unwrap().is_empty());
}

#[tokio::test]
async fn find_sent_looks_for_a_non_draft_with_that_message_id() {
    let (j, h, t) = setup(vec![
        ok(session()),
        ok(json!({"methodResponses": [["Email/query", {"ids": ["E1"]}, "q"]]})),
    ]);
    assert_eq!(
        j.find_sent("box1", "<eri.abc@example.com>").await,
        Some(true)
    );
    assert_eq!(*t.asked.lock().unwrap(), vec![("read", false)]);
    let b: Value = serde_json::from_str(&h.seen.lock().unwrap()[1].3).unwrap();
    assert_eq!(b["methodCalls"][0][1]["filter"]["notKeyword"], "$draft");
    let (j, _h, _t) = setup(vec![
        ok(session()),
        ok(json!({"methodResponses": [["Email/query", {"ids": []}, "q"]]})),
    ]);
    assert_eq!(
        j.find_sent("box1", "<eri.abc@example.com>").await,
        Some(false)
    );
    let (j, _h, _t) = setup(vec![]);
    assert_eq!(j.find_sent("box1", "<bad id>").await, None);
}
