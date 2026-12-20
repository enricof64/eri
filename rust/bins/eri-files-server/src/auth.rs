// SPDX-License-Identifier: MPL-2.0
//! Who is asking. Three ways in, all ending in the same `Principal`:
//!
//! * a Second Brain token (`sbmcp_...`): its SHA-256 goes to eri-brain-api `/v1/mcp-tokens/verify`
//!   (the plaintext never leaves the process), the verdict is cached 60 s (denials 10 s), and the
//!   scopes are the verdict's `allowed_scopes` / `writable_scopes`, exactly what
//!   `brain_core.auth.tokens.verdict` decides for every other service. Fail closed: no answer = no access;
//! * a device token (`erif_...`) issued by this server, hashed with BLAKE3 in its own table (WebDAV
//!   clients send it as the Basic password);
//! * the identity header of the authenticating reverse proxy, accepted ONLY on the internal listener.

use eri_files_core::{Store, httpc};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

pub const TOKEN_PREFIX: &str = "erif_";
const MAX_TOKEN_LEN: usize = 512;
const GRANT_TTL: Duration = Duration::from_secs(60);
const DENY_TTL: Duration = Duration::from_secs(10);
const CACHE_MAX: usize = 1000;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Principal {
    /// For the audit trail only (the token's name); never logged with a user's data.
    pub name: String,
    pub readable: Vec<String>,
    pub writable: Vec<String>,
    /// The installation's owner credential (`all`).
    pub admin: bool,
}

impl Principal {
    pub fn can_read(&self, scope: &str) -> bool {
        self.admin || self.readable.iter().any(|s| s == scope)
    }
    pub fn can_write(&self, scope: &str) -> bool {
        self.admin || self.writable.iter().any(|s| s == scope)
    }
}

pub struct Auth {
    store: Arc<Store>,
    brain: Option<String>,
    identity_header: String,
    shared: Vec<String>,
    cache: Mutex<HashMap<String, (Instant, Option<Principal>)>>,
}

pub fn sha256_hex(s: &str) -> String {
    Sha256::digest(s.as_bytes())
        .iter()
        .fold(String::new(), |mut a, b| {
            use std::fmt::Write as _;
            let _ = write!(a, "{b:02x}");
            a
        })
}

/// Tiny standard-alphabet base64 decoder (for `Authorization: Basic`).
pub fn b64_decode(s: &str) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    let (mut acc, mut bits) = (0_u32, 0);
    for ch in s.trim_end_matches('=').bytes() {
        let v = match ch {
            b'A'..=b'Z' => ch - b'A',
            b'a'..=b'z' => ch - b'a' + 26,
            b'0'..=b'9' => ch - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            _ => return None,
        };
        acc = (acc << 6) | u32::from(v);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push(u8::try_from((acc >> bits) & 0xff).ok()?);
        }
    }
    Some(out)
}

/// What the credentials of a request are, before any lookup.
pub enum Cred {
    Token(String),
    Identity(String),
}

pub fn credentials(
    headers: &axum::http::HeaderMap,
    identity_header: &str,
    trusted_identity: bool,
) -> Option<Cred> {
    if let Some(a) = headers.get("authorization").and_then(|v| v.to_str().ok()) {
        if let Some(t) = a.strip_prefix("Bearer ") {
            return Some(Cred::Token(t.trim().to_owned()));
        }
        if let Some(b) = a.strip_prefix("Basic ") {
            let raw = b64_decode(b.trim())?;
            let s = String::from_utf8(raw).ok()?;
            let pass = s.split_once(':').map_or(s.as_str(), |(_, p)| p);
            return Some(Cred::Token(pass.to_owned()));
        }
    }
    if trusted_identity && let Some(u) = headers.get(identity_header).and_then(|v| v.to_str().ok())
    {
        let u = u.trim().to_ascii_lowercase();
        if !u.is_empty()
            && u.len() <= 128
            && u.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-_.@+".contains(&b))
        {
            return Some(Cred::Identity(u));
        }
    }
    None
}

impl Auth {
    pub fn new(
        store: Arc<Store>,
        brain: Option<String>,
        identity_header: String,
        shared: Vec<String>,
    ) -> Auth {
        Auth {
            store,
            brain,
            identity_header,
            shared,
            cache: Mutex::new(HashMap::new()),
        }
    }

    pub fn identity_header(&self) -> &str {
        &self.identity_header
    }

    /// Resolve credentials to a principal (blocking: a cache miss on a Second Brain token calls the
    /// network; run it with `spawn_blocking`).
    pub fn resolve(&self, cred: Cred) -> Option<Principal> {
        match cred {
            Cred::Identity(u) => {
                let mut scopes = vec![u.clone()];
                scopes.extend(self.shared.iter().cloned());
                Some(Principal {
                    name: "identity".into(),
                    readable: scopes.clone(),
                    writable: scopes,
                    admin: false,
                })
            }
            Cred::Token(t) => {
                if t.is_empty() || t.len() > MAX_TOKEN_LEN {
                    return None;
                }
                if t.starts_with(TOKEN_PREFIX) {
                    return self.device(&t);
                }
                self.brain_verdict(&t)
            }
        }
    }

    fn device(&self, token: &str) -> Option<Principal> {
        let h = blake3::hash(token.as_bytes());
        self.store
            .read(|c| {
                use rusqlite::OptionalExtension;
                Ok(c.query_row(
                    "SELECT name,scope FROM device WHERE token_hash=?1 AND revoked=0",
                    [h.as_bytes().as_slice()],
                    |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
                )
                .optional()?)
            })
            .ok()
            .flatten()
            .map(|(name, scope)| {
                let scopes: Vec<String> = scope
                    .split('+')
                    .map(|s| s.trim().to_owned())
                    .filter(|s| !s.is_empty())
                    .collect();
                let admin = scopes.iter().any(|s| s == "all");
                Principal {
                    name,
                    readable: scopes.clone(),
                    writable: scopes,
                    admin,
                }
            })
    }

    fn brain_verdict(&self, token: &str) -> Option<Principal> {
        let base = self.brain.as_ref()?;
        let key = sha256_hex(token);
        if let Ok(mut c) = self.cache.lock()
            && let Some((exp, p)) = c.get(&key)
        {
            if *exp > Instant::now() {
                return p.clone();
            }
            c.remove(&key);
        }
        let body = serde_json::json!({ "token_hash": key }).to_string();
        let r = httpc::request(
            "POST",
            &format!("{}/v1/mcp-tokens/verify", base.trim_end_matches('/')),
            &[("Content-Type", "application/json")],
            body.as_bytes(),
            Duration::from_secs(5),
            64 * 1024,
        )
        .ok()?; // fail closed, and do not cache an outage
        if r.status != 200 {
            return None;
        }
        let v: serde_json::Value = serde_json::from_slice(&r.body).ok()?;
        let p = verdict_to_principal(&v);
        let ttl = if p.is_some() { GRANT_TTL } else { DENY_TTL };
        if let Ok(mut c) = self.cache.lock() {
            if c.len() >= CACHE_MAX {
                c.clear(); // bounded: a flood of unknown tokens cannot grow memory
            }
            c.insert(key, (Instant::now() + ttl, p.clone()));
        }
        p
    }
}

/// The verdict JSON of eri-brain-api as a principal. A token that carries a `capabilities` list is a
/// restricted one: it needs `files` (or `files.read` for read-only) in it.
pub fn verdict_to_principal(v: &serde_json::Value) -> Option<Principal> {
    if !v
        .get("valid")
        .and_then(serde_json::Value::as_bool)
        .unwrap_or(false)
    {
        return None;
    }
    let strs = |k: &str| -> Option<Vec<String>> {
        v.get(k).and_then(|a| a.as_array()).map(|a| {
            a.iter()
                .filter_map(|s| s.as_str().map(str::to_owned))
                .collect()
        })
    };
    let readable = strs("allowed_scopes").unwrap_or_default();
    if readable.is_empty() {
        return None;
    }
    let admin = readable.iter().any(|s| s == "all");
    let mut writable = strs("writable_scopes").unwrap_or_else(|| readable.clone());
    if let Some(caps) = strs("capabilities") {
        let has = |c: &str| caps.iter().any(|x| x == c);
        if !(has("files") || has("files.read") || has("files.write")) {
            return None;
        }
        if !(has("files") || has("files.write")) {
            writable.clear();
        }
    }
    Some(Principal {
        name: v
            .get("name")
            .and_then(|n| n.as_str())
            .unwrap_or("token")
            .to_owned(),
        readable,
        writable,
        admin,
    })
}

/// A random device token: `erif_` + 40 hex characters (160 bits from the kernel).
pub fn new_token() -> std::io::Result<String> {
    use std::io::Read;
    let mut b = [0_u8; 20];
    std::fs::File::open("/dev/urandom")?.read_exact(&mut b)?;
    Ok(format!("{TOKEN_PREFIX}{}", eri_files_core::model::hex(&b)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn verdict_maps_scopes_and_capabilities() {
        let p = verdict_to_principal(&json!({"valid":true,"name":"t","allowed_scopes":["alice","family"],"writable_scopes":["alice"]})).unwrap();
        assert!(p.can_read("family") && !p.can_write("family") && p.can_write("alice") && !p.admin);
        assert!(verdict_to_principal(&json!({"valid":false})).is_none());
        assert!(verdict_to_principal(&json!({"valid":true,"allowed_scopes":[]})).is_none());
        let all = verdict_to_principal(&json!({"valid":true,"allowed_scopes":["all"]})).unwrap();
        assert!(all.admin && all.can_write("anything"));
        // a restricted token needs a files capability; read-only ones cannot write
        assert!(
            verdict_to_principal(
                &json!({"valid":true,"allowed_scopes":["alice"],"capabilities":["code.capture"]})
            )
            .is_none()
        );
        let ro = verdict_to_principal(
            &json!({"valid":true,"allowed_scopes":["alice"],"capabilities":["files.read"]}),
        )
        .unwrap();
        assert!(ro.can_read("alice") && !ro.can_write("alice"));
    }

    #[test]
    fn base64_and_basic_credentials() {
        assert_eq!(b64_decode("YWxpY2U6c2VjcmV0").unwrap(), b"alice:secret");
        assert_eq!(b64_decode("YWI=").unwrap(), b"ab");
        let mut h = axum::http::HeaderMap::new();
        h.insert("authorization", "Basic YWxpY2U6c2VjcmV0".parse().unwrap());
        assert!(
            matches!(credentials(&h, "x-eri-user", false), Some(Cred::Token(t)) if t == "secret")
        );
        let mut h = axum::http::HeaderMap::new();
        h.insert("x-eri-user", "Alice".parse().unwrap());
        assert!(
            credentials(&h, "x-eri-user", false).is_none(),
            "identity header ignored off the internal listener"
        );
        assert!(
            matches!(credentials(&h, "x-eri-user", true), Some(Cred::Identity(u)) if u == "alice")
        );
        assert_eq!(
            sha256_hex("abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn device_tokens_authenticate_and_revoke() {
        use eri_files_core::{Store, StoreConfig};
        let base = std::env::temp_dir().join(format!("erif-auth-{}", std::process::id()));
        std::fs::create_dir_all(&base).unwrap();
        let s = Arc::new(Store::open(vec![("main".into(), base)], StoreConfig::default()).unwrap());
        let tok = new_token().unwrap();
        let id = s.add_device("phone", "alice+family", &tok).unwrap();
        let a = Auth::new(s.clone(), None, "x-eri-user".into(), vec![]);
        let p = a.resolve(Cred::Token(tok.clone())).unwrap();
        assert!(p.can_write("family") && !p.can_read("bob"));
        assert!(
            a.resolve(Cred::Token(format!("{TOKEN_PREFIX}nope")))
                .is_none()
        );
        assert!(
            a.resolve(Cred::Token("sbmcp_x".into())).is_none(),
            "no brain-api configured: fail closed"
        );
        s.revoke_device(id).unwrap();
        assert!(a.resolve(Cred::Token(tok)).is_none(), "revoked");
    }
}
