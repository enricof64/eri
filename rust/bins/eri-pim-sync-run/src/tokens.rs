// SPDX-License-Identifier: MPL-2.0
//! Google access tokens for the adapter, from the Brain API. The refresh token and the OAuth client stay where the Google account link
//! keeps them (sealed); the Brain mints a short-lived access token and the runner holds it in memory only.
//!
//! `POST /v1/internal/google/calendar/{user}/{account}/token` with `{"use": "read" | "write"}`. A write token is minted only when the
//! account has given the write consent (the second consent of the Google link): otherwise the Brain answers 403 and the link stops
//! with `auth`. Nothing here logs or returns a token in an error.

use eri_connect_http::HttpTransport;
use eri_pim_sync::adapter::AdapterError;
use eri_pim_sync::google::TokenSource;
use serde_json::{Value, json};
use std::cell::RefCell;

pub struct BrainTokens {
    http: HttpTransport,
    base: String,
    service_token: String,
    user: String,
    account: String,
    write: bool,
    now: fn() -> i64,
    cached: RefCell<Option<(String, i64)>>,
}

impl BrainTokens {
    pub fn new(
        http: HttpTransport,
        base: &str,
        service_token: &str,
        user: &str,
        account: &str,
        write: bool,
    ) -> BrainTokens {
        BrainTokens {
            http,
            base: base.trim_end_matches('/').to_string(),
            service_token: service_token.to_string(),
            user: user.to_string(),
            account: account.to_string(),
            write,
            now: || {
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map_or(0, |d| d.as_secs() as i64)
            },
            cached: RefCell::new(None),
        }
    }
}

fn pct(s: &str) -> String {
    s.bytes()
        .map(|b| {
            if b.is_ascii_alphanumeric() || matches!(b, b'-' | b'.' | b'_' | b'~') {
                (b as char).to_string()
            } else {
                format!("%{b:02X}")
            }
        })
        .collect()
}

impl TokenSource for BrainTokens {
    fn token(&self, fresh: bool) -> Result<String, AdapterError> {
        let now = (self.now)();
        if !fresh
            && let Some((t, exp)) = &*self.cached.borrow()
            && *exp > now + 60
        {
            return Ok(t.clone());
        }
        let url = format!(
            "{}/v1/internal/google/calendar/{}/{}/token",
            self.base,
            pct(&self.user),
            pct(&self.account)
        );
        let body = json!({"use": if self.write { "write" } else { "read" }}).to_string();
        let (st, h, b) = self
            .http
            .call_internal(
                "POST",
                &url,
                &[
                    (
                        "Authorization".into(),
                        format!("Bearer {}", self.service_token),
                    ),
                    ("Content-Type".into(), "application/json".into()),
                ],
                body.as_bytes(),
            )
            .map_err(|e| AdapterError::Transient(e.0))?;
        match st {
            200 => {
                let v: Value = serde_json::from_slice(&b)
                    .map_err(|_| AdapterError::Permanent("bad_token_answer".into()))?;
                let t = v["access_token"]
                    .as_str()
                    .filter(|t| !t.is_empty())
                    .ok_or_else(|| AdapterError::Permanent("bad_token_answer".into()))?
                    .to_string();
                let ttl = v["expires_in"].as_i64().unwrap_or(600).clamp(60, 3600);
                *self.cached.borrow_mut() = Some((t.clone(), now + ttl));
                Ok(t)
            }
            // the account must be reconnected, or has not given the write consent
            401 | 403 | 409 => Err(AdapterError::Auth),
            429 => Err(AdapterError::RateLimited {
                retry_after_secs: h
                    .iter()
                    .find(|(k, _)| k.eq_ignore_ascii_case("retry-after"))
                    .and_then(|(_, v)| v.trim().parse().ok()),
            }),
            500..=599 => Err(AdapterError::Transient("brain_unavailable".into())),
            s => Err(AdapterError::Permanent(format!("brain_status_{s}"))),
        }
    }
}
