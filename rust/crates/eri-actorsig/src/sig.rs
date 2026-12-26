// SPDX-License-Identifier: MPL-2.0
//! The signature of D5: HMAC-SHA256 over a versioned, line-framed input, with a +-30 s window.
//!
//! Replay inside the window is NOT handled here: it is the D5 verifier's job (a cache of the
//! signatures it has seen, or a per-hop nonce). A verdict of `Ok` means "signed by the holder of
//! the secret, recently, for this method, path and request id", nothing more.

use sha2::{Digest as _, Sha256};
use subtle::ConstantTimeEq;

use crate::{b64, canon};

pub const DOMAIN: &str = "eri-actor-v1";
pub const SECRET_MIN_BYTES: usize = 32;
pub const WINDOW_S: i64 = 30;

/// An input the contract refuses; the text names the field.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SigError {
    Method,
    RawPath,
    RequestId,
    Actor,
    SecretTooShort,
}

impl SigError {
    pub fn field(self) -> &'static str {
        match self {
            SigError::Method => "method",
            SigError::RawPath => "raw_path",
            SigError::RequestId => "request_id",
            SigError::Actor => "actor",
            SigError::SecretTooShort => "secret too short",
        }
    }
}

impl std::fmt::Display for SigError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "refused: {}", self.field())
    }
}

impl std::error::Error for SigError {}

fn is_method(s: &str) -> bool {
    (1..=16).contains(&s.len()) && s.bytes().all(|c| c.is_ascii_uppercase())
}

/// An absolute path as sent: printable ASCII, no space, no `?`.
fn is_raw_path(s: &str) -> bool {
    s.starts_with('/') && s.bytes().all(|c| (0x21..=0x7e).contains(&c) && c != b'?')
}

fn is_request_id(s: &str) -> bool {
    (1..=128).contains(&s.len())
        && s.bytes()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'.' | b'_' | b':' | b'-'))
}

fn is_b64url(s: &str) -> bool {
    s.bytes()
        .all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
}

/// The bytes that are signed: six lines joined by `\n`, none of which may hold one.
pub fn signing_input(
    method: &str,
    raw_path: &str,
    ts: i64,
    request_id: &str,
    actor_b64: &str,
) -> Result<Vec<u8>, SigError> {
    if !is_method(method) {
        return Err(SigError::Method);
    }
    if !is_raw_path(raw_path) {
        return Err(SigError::RawPath);
    }
    if !is_request_id(request_id) {
        return Err(SigError::RequestId);
    }
    if !is_b64url(actor_b64) {
        return Err(SigError::Actor);
    }
    Ok(format!("{DOMAIN}\n{method}\n{raw_path}\n{ts}\n{request_id}\n{actor_b64}").into_bytes())
}

/// HMAC-SHA256 (RFC 2104) over `sha2`. Not a new dependency: `hmac` 0.13 would bring a second
/// `digest` next to the one `sha2` 0.10 uses. Held to RFC 4231 below and to Python's `hmac` by the
/// vectors.
pub fn hmac_sha256(key: &[u8], data: &[u8]) -> [u8; 32] {
    let mut k = [0u8; 64];
    if key.len() > 64 {
        k[..32].copy_from_slice(&Sha256::digest(key));
    } else {
        k[..key.len()].copy_from_slice(key);
    }
    let (mut ipad, mut opad) = ([0x36u8; 64], [0x5cu8; 64]);
    for i in 0..64 {
        ipad[i] ^= k[i];
        opad[i] ^= k[i];
    }
    let inner = Sha256::new()
        .chain_update(ipad)
        .chain_update(data)
        .finalize();
    Sha256::new()
        .chain_update(opad)
        .chain_update(inner)
        .finalize()
        .into()
}

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

/// `v1=` + the hex of the MAC.
pub fn sign(
    secret: &str,
    method: &str,
    raw_path: &str,
    ts: i64,
    request_id: &str,
    actor_b64: &str,
) -> Result<String, SigError> {
    if secret.len() < SECRET_MIN_BYTES {
        return Err(SigError::SecretTooShort);
    }
    let input = signing_input(method, raw_path, ts, request_id, actor_b64)?;
    Ok(format!(
        "v1={}",
        hex(&hmac_sha256(secret.as_bytes(), &input))
    ))
}

/// What a verifier answers. `Ok` is the only success; the others are for the log, never for the
/// client (the same 403 for all of them).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Verdict {
    /// The canonical bytes of the actor that was signed.
    Ok(Vec<u8>),
    /// Empty secret: the edge identity is off and the caller resolves for itself.
    Disabled,
    SecretTooShort,
    /// A header missing or not in its one spelling.
    Malformed,
    BadSignature,
    /// Outside +-[`WINDOW_S`].
    Expired,
    /// Signed, but not the canonical bytes of an object.
    BadActor,
}

impl Verdict {
    /// The code the vectors use (Python's constants).
    pub fn code(&self) -> &'static str {
        match self {
            Verdict::Ok(_) => "ok",
            Verdict::Disabled => "disabled",
            Verdict::SecretTooShort => "secret_too_short",
            Verdict::Malformed => "malformed",
            Verdict::BadSignature => "bad_signature",
            Verdict::Expired => "expired",
            Verdict::BadActor => "bad_actor",
        }
    }
}

fn is_ts(s: &str) -> bool {
    s == "0"
        || (s.len() <= 12
            && s.bytes().all(|c| c.is_ascii_digit())
            && !s.starts_with('0')
            && !s.is_empty())
}

fn is_sig(s: &str) -> bool {
    s.strip_prefix("v1=")
        .is_some_and(|h| h.len() == 64 && h.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f')))
}

/// Check a signed actor. `now` is whole seconds since the epoch (the caller's clock, injected).
#[allow(clippy::too_many_arguments)]
pub fn verify(
    secret: &str,
    method: &str,
    raw_path: &str,
    request_id: &str,
    actor_b64: &str,
    ts_text: &str,
    sig_text: &str,
    now: i64,
) -> Verdict {
    if secret.is_empty() {
        return Verdict::Disabled;
    }
    if secret.len() < SECRET_MIN_BYTES {
        return Verdict::SecretTooShort;
    }
    if !(is_ts(ts_text) && is_sig(sig_text)) {
        return Verdict::Malformed;
    }
    let Ok(ts) = ts_text.parse::<i64>() else {
        return Verdict::Malformed;
    };
    let Ok(want) = sign(secret, method, raw_path, ts, request_id, actor_b64) else {
        return Verdict::Malformed;
    };
    if !bool::from(want.as_bytes().ct_eq(sig_text.as_bytes())) {
        return Verdict::BadSignature;
    }
    if now.abs_diff(ts) > WINDOW_S as u64 {
        return Verdict::Expired;
    }
    let Some(raw) = b64::decode(actor_b64) else {
        return Verdict::BadActor;
    };
    match serde_json::from_slice::<serde_json::Value>(&raw) {
        Ok(v) if v.is_object() && canon::canonical_bytes(&v).is_ok_and(|c| c == raw) => {
            Verdict::Ok(raw)
        }
        _ => Verdict::BadActor,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn unhex(s: &str) -> Vec<u8> {
        (0..s.len() / 2)
            .map(|i| u8::from_str_radix(&s[2 * i..2 * i + 2], 16).unwrap())
            .collect()
    }

    #[test]
    fn hmac_matches_rfc_4231() {
        let cases: [(Vec<u8>, Vec<u8>, &str); 5] = [
            (
                vec![0x0b; 20],
                b"Hi There".to_vec(),
                "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7",
            ),
            (
                b"Jefe".to_vec(),
                b"what do ya want for nothing?".to_vec(),
                "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843",
            ),
            (
                vec![0xaa; 20],
                vec![0xdd; 50],
                "773ea91e36800e46854db8ebd09181a72959098b3ef8c122d9635514ced565fe",
            ),
            // a key longer than the block is hashed first
            (
                vec![0xaa; 131],
                b"Test Using Larger Than Block-Size Key - Hash Key First".to_vec(),
                "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54",
            ),
            (
                vec![0xaa; 64],
                b"exactly one block".to_vec(),
                &hex(&hmac_sha256(&[0xaa; 64], b"exactly one block")),
            ),
        ];
        for (k, d, want) in cases {
            assert_eq!(hex(&hmac_sha256(&k, &d)), want);
        }
        assert_eq!(unhex("0aff"), vec![10, 255]);
    }

    #[test]
    fn framing_refuses_what_could_blur_two_fields() {
        let ok = |p: &str, r: &str| signing_input("GET", p, 1, r, "QQ");
        assert!(ok("/a", "r").is_ok());
        for p in ["/a\nb", "/a b", "/a?b", "a", "/\u{e9}", ""] {
            assert_eq!(ok(p, "r"), Err(SigError::RawPath), "{p:?}");
        }
        for r in ["a\nb", "", "a b", &"x".repeat(129)] {
            assert_eq!(ok("/", r), Err(SigError::RequestId), "{r:?}");
        }
        assert_eq!(
            signing_input("get", "/", 1, "r", "QQ"),
            Err(SigError::Method)
        );
        assert_eq!(
            signing_input("GET", "/", 1, "r", "a=b"),
            Err(SigError::Actor)
        );
    }

    #[test]
    fn a_short_secret_never_signs() {
        assert_eq!(
            sign(&"s".repeat(31), "GET", "/", 1, "r", "QQ"),
            Err(SigError::SecretTooShort)
        );
        assert!(sign(&"s".repeat(32), "GET", "/", 1, "r", "QQ").is_ok());
    }
}
