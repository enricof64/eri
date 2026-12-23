// SPDX-License-Identifier: MPL-2.0
//! Telling a person that something was offered to them: one signed POST to the notification endpoint of the ERI assistant
//! (`/v1/internal/push/<route>`: the same body and `X-Hub-Signature-256` HMAC every internal sender uses), which turns it into a push
//! on their phones. Best effort and never in the way of the answer: an unreachable endpoint costs a log line, and the offer is
//! still in the person's inbox (`GET /v1/files/invitations`). The route is `push-<person>`; its secret comes from a JSON file
//! `{route: secret}` outside the repository. No secret, no person's data beyond the offer's title is ever logged.

use sha2::{Digest, Sha256};
use std::path::PathBuf;
use std::time::Duration;

#[derive(Clone, Debug, Default)]
pub struct Notifier {
    /// `ERI_FILES_NOTIFY_URL`: the base, e.g. `http://assistant:8790/v1/internal/push`.
    pub base: Option<String>,
    /// `ERI_FILES_NOTIFY_SECRETS_FILE`.
    pub secrets: Option<PathBuf>,
}

pub fn hmac_sha256(key: &[u8], msg: &[u8]) -> [u8; 32] {
    let mut k = [0_u8; 64];
    if key.len() > 64 {
        k[..32].copy_from_slice(&Sha256::digest(key));
    } else {
        k[..key.len()].copy_from_slice(key);
    }
    let mut inner = Sha256::new();
    inner.update(k.map(|b| b ^ 0x36));
    inner.update(msg);
    let mut outer = Sha256::new();
    outer.update(k.map(|b| b ^ 0x5c));
    outer.update(inner.finalize());
    outer.finalize().into()
}

impl Notifier {
    /// The route of a person. Only what the assistant's routes accept.
    pub fn route(person: &str) -> Option<String> {
        let ok = !person.is_empty()
            && person.len() <= 56
            && person
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_');
        ok.then(|| format!("push-{person}"))
    }

    fn secret_of(&self, route: &str) -> Option<String> {
        let t = std::fs::read_to_string(self.secrets.as_ref()?).ok()?;
        let v: serde_json::Value = serde_json::from_str(&t).ok()?;
        v.get(route)?
            .as_str()
            .map(str::to_owned)
            .filter(|s| !s.is_empty())
    }

    /// Blocking: call it from `spawn_blocking`. Returns whether the endpoint took it.
    pub fn send(&self, person: &str, title: &str, message: &str, deep_link: &str) -> bool {
        let (Some(base), Some(route)) = (self.base.as_deref(), Self::route(person)) else {
            return false;
        };
        let Some(secret) = self.secret_of(&route) else {
            return false;
        };
        let body = serde_json::json!({"title": title, "message": message, "deep_link": deep_link, "category": "job"})
            .to_string();
        let sig = format!(
            "sha256={}",
            eri_files_core::model::hex(&hmac_sha256(secret.as_bytes(), body.as_bytes()))
        );
        let r = eri_files_core::httpc::request(
            "POST",
            &format!("{}/{route}", base.trim_end_matches('/')),
            &[
                ("Content-Type", "application/json"),
                ("X-Hub-Signature-256", sig.as_str()),
            ],
            body.as_bytes(),
            Duration::from_secs(4),
            16 * 1024,
        );
        match r {
            Ok(r) if r.status == 200 => true,
            Ok(r) => {
                eri_obs::tracing::warn!(event = "offer_notify_failed", status = r.status);
                false
            }
            Err(_) => {
                eri_obs::tracing::warn!(event = "offer_notify_unreachable");
                false
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hmac_matches_the_rfc_4231_vector() {
        // test case 2
        let h = hmac_sha256(b"Jefe", b"what do ya want for nothing?");
        assert_eq!(
            eri_files_core::model::hex(&h),
            "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
        );
    }

    #[test]
    fn routes_are_only_made_of_safe_characters() {
        assert_eq!(Notifier::route("alice").as_deref(), Some("push-alice"));
        for bad in ["", "Al", "a/b", "a b", "../x", "a?b"] {
            assert!(Notifier::route(bad).is_none(), "{bad}");
        }
    }
}
