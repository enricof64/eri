// SPDX-License-Identifier: MPL-2.0
//! The CalDAV credentials of a link, from the Brain API: no new secret store, the connector that already holds them (sealed, per person)
//! answers a service-only route. The runner keeps the value in memory for the length of one run and never prints it: `Debug` is
//! redacted and no error code carries a URL, a user name or a password.
//!
//! `POST /v1/internal/caldav/{user}/{account}/credentials` -> `{"url","user","password"}`. 403 means there is no calendar linked for the
//! person, or the scope only borrows somebody else's: the link stops with `auth` and waits for a person.

use crate::api::Link;
use eri_connect_http::HttpTransport;
use eri_pim_sync::adapter::AdapterError;
use eri_pim_sync::transport::Credentials;
use serde_json::Value;

/// What the connector holds for one person's calendar.
#[derive(Clone)]
pub struct CaldavSecret {
    pub url: String,
    pub user: String,
    pub password: String,
}

impl std::fmt::Debug for CaldavSecret {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("CaldavSecret(..)")
    }
}

impl CaldavSecret {
    pub fn credentials(&self) -> Credentials {
        Credentials::Basic {
            user: self.user.clone(),
            pass: self.password.clone(),
        }
    }
}

/// Where a CalDAV link gets its credentials: the Brain API, or a fake in the tests. Errors are the adapter's codes, so that the engine
/// backs the link off (a refusal pauses it for hours) and the audit records why.
pub trait CaldavCreds {
    fn credentials(&self, link: &Link) -> Result<CaldavSecret, AdapterError>;
}

pub struct BrainCaldavCreds {
    pub http: HttpTransport,
    pub base: String,
    pub service_token: String,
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

impl CaldavCreds for BrainCaldavCreds {
    fn credentials(&self, link: &Link) -> Result<CaldavSecret, AdapterError> {
        let account = if link.account_ref.is_empty() {
            "caldav"
        } else {
            link.account_ref.as_str()
        };
        let url = format!(
            "{}/v1/internal/caldav/{}/{}/credentials",
            self.base.trim_end_matches('/'),
            pct(&link.owner),
            pct(account)
        );
        let (st, h, b) = self
            .http
            .call_internal(
                "POST",
                &url,
                &[(
                    "Authorization".into(),
                    format!("Bearer {}", self.service_token),
                )],
                b"",
            )
            .map_err(|e| AdapterError::Transient(e.0))?;
        match st {
            200 => {
                let v: Value = serde_json::from_slice(&b)
                    .map_err(|_| AdapterError::Permanent("bad_credentials_answer".into()))?;
                let s = |k: &str| v[k].as_str().filter(|x| !x.is_empty()).map(str::to_string);
                match (s("url"), s("user"), s("password")) {
                    (Some(url), Some(user), Some(password)) => Ok(CaldavSecret {
                        url,
                        user,
                        password,
                    }),
                    _ => Err(AdapterError::Permanent("bad_credentials_answer".into())),
                }
            }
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
