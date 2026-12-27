// SPDX-License-Identifier: MPL-2.0
//! JMAP sender (RFC 8621 §7, `EmailSubmission/set`), behind an HTTP trait: the real client is `httpc::HttpClient` (this sender is tested
//! against a fake and, through that client, a loopback server; the token source is the next slice, like the Gmail sender).
//!
//! One send is: the session resource (GET), `Identity/get` + `Mailbox/get` (one request), the blob upload, then ONE request with
//! `Email/import` (into Drafts, `$draft`) and `EmailSubmission/set` (identity, envelope, and on success: drop `$draft`, move to
//! Sent). Allow-list: those methods and nothing else. The session's URLs must share the origin of the session URL.
//!
//! Outcomes follow the sender contract: a refusal before the final request is `not_sent`; a request that may have reached the
//! server and got no answer (read timeout, reset, 5xx) is `unknown` and is never retried blindly. A failed submission leaves the
//! imported draft in Drafts (the person sees it there); it is never deleted by this code.
use crate::error::SendError;
use crate::gmail::{HttpFail, HttpResponse, Tokens};
use crate::message::MAX_RAW;
use crate::sender::{Authority, BoxFut, Prepared, SendResult, Sender};
use serde_json::{Value, json};
use std::sync::Arc;

pub const CAP_MAIL: &str = "urn:ietf:params:jmap:mail";
pub const CAP_SUBMISSION: &str = "urn:ietf:params:jmap:submission";
const CAP_CORE: &str = "urn:ietf:params:jmap:core";

/// URLs are full (taken from the session resource); the transport adds the bearer and never follows a redirect.
pub trait JmapHttp: Send + Sync {
    fn get_json<'a>(
        &'a self,
        url: &'a str,
        bearer: &'a str,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>>;
    fn post_json<'a>(
        &'a self,
        url: &'a str,
        bearer: &'a str,
        body: String,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>>;
    fn post_blob<'a>(
        &'a self,
        url: &'a str,
        bearer: &'a str,
        content_type: &'a str,
        body: Vec<u8>,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>>;
}

pub struct JmapSender {
    http: Arc<dyn JmapHttp>,
    tokens: Arc<dyn Tokens>,
    session_url: String,
}

fn origin(u: &str) -> &str {
    let rest = u.find("://").map_or(0, |i| i + 3);
    match u[rest..].find('/') {
        Some(i) => &u[..rest + i],
        None => u,
    }
}

fn s<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(Value::as_str).unwrap_or("")
}

struct Session {
    api_url: String,
    upload_url: String,
    account: String,
}

impl JmapSender {
    pub fn new(http: Arc<dyn JmapHttp>, tokens: Arc<dyn Tokens>, session_url: &str) -> Self {
        JmapSender {
            http,
            tokens,
            session_url: session_url.to_string(),
        }
    }

    /// Maps a transport failure of a request that has NOT submitted anything yet.
    fn early(f: HttpFail) -> SendError {
        let _ = f;
        SendError::retry("mail.unreachable", 30)
    }

    fn status_err(r: &HttpResponse) -> Option<SendError> {
        match r.status {
            200 | 201 => None,
            401 | 403 => Some(SendError::not_sent("mail.needs_reauth")),
            429 => Some(SendError::retry(
                "mail.rate_limited",
                r.retry_after_s.unwrap_or(60).clamp(1, 3600),
            )),
            500..=599 => Some(SendError::retry("mail.unreachable", 60)),
            _ => Some(SendError::not_sent("mail.rejected")),
        }
    }

    async fn session(&self, tok: &str) -> Result<Session, SendError> {
        let r = self
            .http
            .get_json(&self.session_url, tok)
            .await
            .map_err(Self::early)?;
        if let Some(e) = Self::status_err(&r) {
            return Err(e);
        }
        let b = &r.body;
        let caps = b.get("capabilities").cloned().unwrap_or(Value::Null);
        if caps.get(CAP_CORE).is_none() || caps.get(CAP_SUBMISSION).is_none() {
            return Err(SendError::not_sent("mail.not_enabled"));
        }
        let prim = b.get("primaryAccounts").cloned().unwrap_or(Value::Null);
        let account = s(&prim, CAP_SUBMISSION);
        let account = if account.is_empty() {
            s(&prim, CAP_MAIL)
        } else {
            account
        };
        let (api, up) = (s(b, "apiUrl"), s(b, "uploadUrl"));
        let o = origin(&self.session_url);
        if account.is_empty() || origin(api) != o || origin(up) != o {
            return Err(SendError::not_sent("mail.bad_session"));
        }
        Ok(Session {
            api_url: api.to_string(),
            upload_url: up.replace("{accountId}", account),
            account: account.to_string(),
        })
    }

    fn call(methods: Value) -> String {
        json!({"using": [CAP_CORE, CAP_MAIL, CAP_SUBMISSION], "methodCalls": methods}).to_string()
    }

    async fn run(&self, msg: &Prepared) -> Result<SendResult, SendError> {
        if msg.rfc822.len() > MAX_RAW {
            return Err(SendError::not_sent("mail.too_large"));
        }
        if msg.rcpt.is_empty() {
            return Err(SendError::not_sent("mail.no_recipient"));
        }
        let mut fresh = false;
        for _ in 0..2 {
            let tok = self.tokens.token("send", fresh).await?;
            match self.attempt(msg, &tok).await {
                Err(e) if e.code == "mail.needs_reauth" && !fresh => {
                    fresh = true;
                    continue;
                }
                other => return other,
            }
        }
        Err(SendError::not_sent("mail.needs_reauth"))
    }

    async fn attempt(&self, msg: &Prepared, tok: &str) -> Result<SendResult, SendError> {
        let ses = self.session(tok).await?;
        // 1. which identity, which mailboxes
        let acc = &ses.account;
        let pre = json!([
            ["Identity/get", {"accountId": acc, "properties": ["id", "email"]}, "i"],
            ["Mailbox/get", {"accountId": acc, "properties": ["role"]}, "m"]
        ]);
        let r = self
            .http
            .post_json(&ses.api_url, tok, Self::call(pre))
            .await
            .map_err(Self::early)?;
        if let Some(e) = Self::status_err(&r) {
            return Err(e);
        }
        let (mut identity, mut drafts, mut sent) = (String::new(), String::new(), String::new());
        for resp in r
            .body
            .get("methodResponses")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
        {
            let (name, args) = (resp[0].as_str().unwrap_or(""), &resp[1]);
            for item in args
                .get("list")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
            {
                match (name, s(item, "role")) {
                    ("Identity/get", _)
                        if s(item, "email").eq_ignore_ascii_case(&msg.mail_from) =>
                    {
                        identity = s(item, "id").into()
                    }
                    ("Mailbox/get", "drafts") => drafts = s(item, "id").into(),
                    ("Mailbox/get", "sent") => sent = s(item, "id").into(),
                    _ => {}
                }
            }
        }
        if identity.is_empty() {
            return Err(SendError::not_sent("mail.identity_unknown"));
        }
        if drafts.is_empty() {
            return Err(SendError::not_sent("mail.no_drafts"));
        }
        // 2. the blob
        let up = self
            .http
            .post_blob(&ses.upload_url, tok, "message/rfc822", msg.rfc822.clone())
            .await
            .map_err(Self::early)?;
        if let Some(e) = Self::status_err(&up) {
            return Err(e);
        }
        let blob = s(&up.body, "blobId");
        if blob.is_empty() {
            return Err(SendError::not_sent("mail.rejected"));
        }
        // 3. import + submit, one request: from here a lost answer is `unknown`
        let rcpt: Vec<Value> = msg.rcpt.iter().map(|a| json!({"email": a})).collect();
        let mut on_ok = json!({"keywords/$draft": null});
        let note = if sent.is_empty() {
            "sent_copy_not_saved"
        } else {
            on_ok[format!("mailboxIds/{drafts}")] = Value::Null;
            on_ok[format!("mailboxIds/{sent}")] = json!(true);
            ""
        };
        let go = json!([
            ["Email/import", {"accountId": acc, "emails": {"e": {
                "blobId": blob, "mailboxIds": {drafts.clone(): true}, "keywords": {"$draft": true}}}}, "i"],
            ["EmailSubmission/set", {"accountId": acc,
                "create": {"s": {"identityId": identity, "emailId": "#e",
                    "envelope": {"mailFrom": {"email": msg.mail_from}, "rcptTo": rcpt}}},
                "onSuccessUpdateEmail": {"#s": on_ok}}, "s"]
        ]);
        let r = match self.http.post_json(&ses.api_url, tok, Self::call(go)).await {
            Ok(r) => r,
            Err(HttpFail::Connect) => return Err(SendError::retry("mail.unreachable", 30)),
            Err(HttpFail::Lost) => return Err(SendError::unknown("mail.unknown")),
        };
        match r.status {
            200 => {}
            500..=599 => return Err(SendError::unknown("mail.unknown")),
            _ => {
                return Err(Self::status_err(&r).unwrap_or(SendError::not_sent("mail.rejected")));
            }
        }
        let (mut thread, mut sub_id) = (String::new(), String::new());
        let mut saw_sub = false;
        for resp in r
            .body
            .get("methodResponses")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
        {
            let (name, args) = (resp[0].as_str().unwrap_or(""), &resp[1]);
            match name {
                "Email/import" => {
                    if args.get("notCreated").and_then(|n| n.get("e")).is_some() {
                        return Err(SendError::not_sent("mail.rejected"));
                    }
                    thread = s(&args["created"]["e"], "threadId").into();
                }
                "EmailSubmission/set" => {
                    saw_sub = true;
                    if let Some(nc) = args.get("notCreated").and_then(|n| n.get("s")) {
                        return Err(match s(nc, "type") {
                            "forbiddenFrom" | "forbiddenMailFrom" | "forbiddenToSend" => {
                                SendError::not_sent("mail.identity_forbidden")
                            }
                            "rateLimit" => SendError::retry("mail.rate_limited", 60),
                            "overQuota" => SendError::not_sent("mail.quota"),
                            _ => SendError::not_sent("mail.rejected"),
                        });
                    }
                    sub_id = s(&args["created"]["s"], "id").into();
                }
                "error" => return Err(SendError::not_sent("mail.rejected")),
                _ => {}
            }
        }
        if !saw_sub || sub_id.is_empty() {
            // The server answered but never said it created the submission: it may have. Do not retry.
            return Err(SendError::unknown("mail.unknown"));
        }
        Ok(SendResult {
            provider_id: sub_id,
            thread_id: thread,
            note,
        })
    }
}

impl Sender for JmapSender {
    fn kind(&self) -> &'static str {
        "jmap"
    }

    fn send<'a>(
        &'a self,
        msg: &'a Prepared,
        auth: &'a Authority,
    ) -> BoxFut<'a, Result<SendResult, SendError>> {
        Box::pin(async move {
            if !auth.valid_for(&msg.mailbox) {
                return Err(SendError::not_sent("mail.person_only"));
            }
            self.run(msg).await
        })
    }

    fn find_sent<'a>(&'a self, _mailbox: &'a str, message_id: &'a str) -> BoxFut<'a, Option<bool>> {
        Box::pin(async move {
            let ok = message_id.len() <= 120
                && message_id.starts_with('<')
                && message_id.ends_with('>')
                && message_id
                    .chars()
                    .all(|c| c.is_ascii_alphanumeric() || "<>@._+=-".contains(c));
            if !ok {
                return None;
            }
            let tok = self.tokens.token("read", false).await.ok()?;
            let ses = self.session(&tok).await.ok()?;
            let q = json!([["Email/query", {"accountId": ses.account,
                "filter": {"header": ["Message-ID", message_id], "notKeyword": "$draft"}, "limit": 1}, "q"]]);
            let r = self
                .http
                .post_json(&ses.api_url, &tok, Self::call(q))
                .await
                .ok()?;
            if r.status != 200 {
                return None;
            }
            let ids = &r.body["methodResponses"][0][1]["ids"];
            Some(ids.as_array().is_some_and(|a| !a.is_empty()))
        })
    }
}
