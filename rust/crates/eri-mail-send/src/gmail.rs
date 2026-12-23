// SPDX-License-Identifier: MPL-2.0
//! Gmail API sender (`users.messages.send`), behind an HTTP trait: this crate has no HTTP client, so it is tested against a fake
//! only. The real client and the token minting (`use=send`, narrowed to the send scope, released + enabled + granted) are the next
//! slice, once the per-message 403 behaviour of Google's REST is understood (see the Gmail isolation fix).
//!
//! Allow-list: ONE POST (`/messages/send`) and ONE GET (`/messages?q=rfc822msgid:..`, with a READ token).
use crate::error::SendError;
use crate::message::MAX_RAW;
use crate::sender::{Authority, BoxFut, Prepared, SendResult, Sender};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE;
use serde_json::{Value, json};
use std::sync::Arc;

pub const SEND_PATH: &str = "/messages/send";

#[derive(Debug, Clone)]
pub struct HttpResponse {
    pub status: u16,
    pub retry_after_s: Option<u64>,
    /// Google's machine reason (`rateLimitExceeded`, `insufficientPermissions`...), empty when none.
    pub reason: String,
    pub body: Value,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HttpFail {
    /// Nothing was written (connect refused, DNS, connect timeout).
    Connect,
    /// The request may have reached Google (read timeout, reset).
    Lost,
}

pub trait Http: Send + Sync {
    fn post_json<'a>(
        &'a self,
        path: &'a str,
        bearer: &'a str,
        body: String,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>>;
    fn get<'a>(
        &'a self,
        path_and_query: &'a str,
        bearer: &'a str,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>>;
}

/// Access tokens from the Brain API. `use_` is `send` or `read`; `fresh` drops the cached one.
pub trait Tokens: Send + Sync {
    fn token<'a>(
        &'a self,
        use_: &'static str,
        fresh: bool,
    ) -> BoxFut<'a, Result<String, SendError>>;
}

pub struct GmailSender {
    http: Arc<dyn Http>,
    tokens: Arc<dyn Tokens>,
}

fn thread_ok(t: &str) -> bool {
    !t.is_empty()
        && t.len() <= 64
        && t.chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}

impl GmailSender {
    pub fn new(http: Arc<dyn Http>, tokens: Arc<dyn Tokens>) -> Self {
        GmailSender { http, tokens }
    }

    async fn run(&self, msg: &Prepared) -> Result<SendResult, SendError> {
        if msg.rfc822.len() > MAX_RAW {
            return Err(SendError::not_sent("mail.too_large"));
        }
        let mut body = json!({ "raw": URL_SAFE.encode(&msg.rfc822) });
        if !msg.thread_id.is_empty() {
            if !thread_ok(&msg.thread_id) {
                return Err(SendError::not_sent("mail.bad_thread"));
            }
            body["threadId"] = json!(msg.thread_id);
        }
        let body = body.to_string();
        let mut fresh = false;
        for _ in 0..2 {
            let tok = self.tokens.token("send", fresh).await?;
            let r = match self.http.post_json(SEND_PATH, &tok, body.clone()).await {
                Ok(r) => r,
                Err(HttpFail::Connect) => return Err(SendError::retry("mail.unreachable", 30)),
                Err(HttpFail::Lost) => return Err(SendError::unknown("mail.unknown")),
            };
            match r.status {
                200 => {
                    let s = |k: &str| {
                        r.body
                            .get(k)
                            .and_then(Value::as_str)
                            .unwrap_or("")
                            .to_string()
                    };
                    return Ok(SendResult {
                        provider_id: s("id"),
                        thread_id: s("threadId"),
                        note: "",
                    });
                }
                401 | 403
                    if matches!(
                        r.reason.as_str(),
                        "accessNotConfigured" | "SERVICE_DISABLED"
                    ) =>
                {
                    return Err(SendError::not_sent("mail.not_enabled"));
                }
                401 if !fresh => {
                    fresh = true;
                    continue;
                }
                401 => return Err(SendError::not_sent("mail.needs_reauth")),
                429 => {
                    return Err(SendError::retry(
                        "mail.rate_limited",
                        r.retry_after_s.unwrap_or(60).clamp(1, 3600),
                    ));
                }
                403 if matches!(
                    r.reason.as_str(),
                    "rateLimitExceeded" | "userRateLimitExceeded"
                ) =>
                {
                    return Err(SendError::retry(
                        "mail.rate_limited",
                        r.retry_after_s.unwrap_or(60).clamp(1, 3600),
                    ));
                }
                403 if matches!(
                    r.reason.as_str(),
                    "insufficientPermissions" | "ACCESS_TOKEN_SCOPE_INSUFFICIENT"
                ) =>
                {
                    return Err(SendError::not_sent("mail.scope_needed"));
                }
                500..=599 => return Err(SendError::unknown("mail.unknown")),
                _ => return Err(SendError::not_sent("mail.rejected")),
            }
        }
        Err(SendError::not_sent("mail.needs_reauth"))
    }
}

impl Sender for GmailSender {
    fn kind(&self) -> &'static str {
        "gmail_api"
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
            let q = format!(
                "/messages?q=rfc822msgid%3A{}%20in%3Asent&maxResults=1&fields=messages(id)",
                message_id
                    .replace('<', "%3C")
                    .replace('>', "%3E")
                    .replace('@', "%40")
            );
            let r = self.http.get(&q, &tok).await.ok()?;
            if r.status != 200 {
                return None;
            }
            Some(
                r.body
                    .get("messages")
                    .and_then(Value::as_array)
                    .is_some_and(|a| !a.is_empty()),
            )
        })
    }
}
