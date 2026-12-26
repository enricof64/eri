// SPDX-License-Identifier: MPL-2.0
//! The short-lived ERI Files session token (docs/dev/eri-files-identity-and-invites.md): brain-assist mints it from the person's ERI app
//! token and signs it with the broker's Ed25519 key; this module verifies it OFFLINE against the cached JWKS, so the long-lived ERI
//! token never reaches the Files host and no request needs a call to eri-brain-api.
//!
//! The same key also signs the broker identity that every registered tool server receives. A Files session therefore has to be
//! impossible to confuse with it, and three independent checks see to that: the header `typ` is exactly `eri-files-session+jwt`, `aud`
//! is exactly the configured audience (a fixed string, not a URL), and the Files-only claims `dev`, `rd`, `wr` must be present and well
//! formed. `shared/authz-golden/files-session.jsonl` (written by the Python reference `brain_core.files_session`) is replayed here
//! line by line.
//!
//! What it does NOT do: per-request replay detection (a bearer assertion is used many times during its lifetime, on purpose). A
//! device can be denied (`Denylist`) until its tokens expire. Revocation latency is therefore: new sessions stop at once when the ERI token
//! is revoked, old ones live until `exp` (at most `max_ttl`) unless the device is denied here. The denylist is kept in a small file next
//! to the index, so a restart does not forget it. `ERI_FILES_SESSION_MAX_TTL` (60 to 3600 s, default 900) is the window to tighten.

use eri_files_core::httpc;
use std::collections::{HashMap, VecDeque};
use std::sync::Mutex;
use std::time::{Duration, Instant};

pub const TYP: &str = "eri-files-session+jwt";
pub const ISSUER: &str = "second-brain";
pub const DEFAULT_AUDIENCE: &str = "eri-files";
pub const DEFAULT_MAX_TTL: i64 = 900;
pub const LEEWAY: i64 = 30;
pub const MAX_TOKEN: usize = 4096;
const MAX_SCOPES: usize = 64;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Claims {
    pub sub: String,
    pub dev: String,
    pub jti: String,
    pub rd: Vec<String>,
    pub wr: Vec<String>,
    pub exp: i64,
    /// A delegated session (SPEC §999.7): the person's own access, narrowed to some spaces and some operations, stamped in the journal.
    pub delegation: Option<Delegation>,
    /// An explicit step-up (`devices: true`): the only session that may mint a long-lived device credential.
    pub devices: bool,
}

/// What a delegated session may do. Absent claims (`agt`, `sp`, `ops`) = an ordinary session; present, all three must be well formed.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Delegation {
    /// Today only `filing`: the actor in the journal is `filing:<sub>`.
    pub agent: String,
    pub spaces: Vec<String>,
    pub ops: Vec<String>,
}

/// The operations a delegated session can name. `trash_own` = delete or restore only an item whose newest journal entry is this agent's.
pub const DELEGATED_OPS: [&str; 5] = ["read", "mkdir", "move", "put_create_only", "trash_own"];
pub const DELEGATED_AGENTS: [&str; 1] = ["filing"];

fn unb64(s: &str) -> Option<Vec<u8>> {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut out = Vec::with_capacity(s.len() * 3 / 4);
    let (mut acc, mut bits) = (0_u32, 0);
    for b in s.trim_end_matches('=').bytes() {
        let v = T.iter().position(|c| *c == b)? as u32;
        acc = (acc << 6) | v;
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push(u8::try_from((acc >> bits) & 0xff).ok()?);
        }
    }
    Some(out)
}

fn scopes(v: &serde_json::Value) -> Option<Vec<String>> {
    let a = v.as_array()?;
    if a.len() > MAX_SCOPES {
        return None;
    }
    a.iter()
        .map(|s| {
            let s = s.as_str()?;
            // lower-case, trimmed, never the owner scope: a session speaks for one person
            (!s.is_empty() && s.len() <= 64 && s == s.trim().to_lowercase() && s != "all")
                .then(|| s.to_owned())
        })
        .collect()
}

/// Is this bearer value shaped like a compact JWS? (cheap, before any parsing: keeps the other credential families apart)
pub fn looks_like_session(t: &str) -> bool {
    t.starts_with("eyJ") && t.bytes().filter(|b| *b == b'.').count() == 2
}

/// The pure verification: no clock, no network. `keys`: kid -> raw 32-byte public key. Errors are the stable codes of the golden file.
pub fn verify(
    token: &str,
    keys: &HashMap<String, [u8; 32]>,
    audience: &str,
    now: i64,
    max_ttl: i64,
) -> Result<Claims, &'static str> {
    if token.len() > MAX_TOKEN {
        return Err("malformed");
    }
    let parts: Vec<&str> = token.split('.').collect();
    if parts.len() != 3 {
        return Err("malformed");
    }
    let head: serde_json::Value =
        serde_json::from_slice(&unb64(parts[0]).ok_or("malformed")?).map_err(|_| "malformed")?;
    let claims: serde_json::Value =
        serde_json::from_slice(&unb64(parts[1]).ok_or("malformed")?).map_err(|_| "malformed")?;
    let sig = unb64(parts[2]).ok_or("malformed")?;
    if !head.is_object() || !claims.is_object() {
        return Err("malformed");
    }
    if head["alg"] != "EdDSA" || head["typ"] != TYP {
        return Err("typ");
    }
    let pub_ = keys.get(head["kid"].as_str().unwrap_or("")).ok_or("kid")?;
    let pk = ed25519_compact::PublicKey::from_slice(pub_).map_err(|_| "kid")?;
    let sg = ed25519_compact::Signature::from_slice(&sig).map_err(|_| "signature")?;
    pk.verify(format!("{}.{}", parts[0], parts[1]).as_bytes(), &sg)
        .map_err(|_| "signature")?;
    if claims["iss"] != ISSUER {
        return Err("issuer");
    }
    if claims["aud"] != audience {
        return Err("audience");
    }
    let num = |k: &str| claims[k].as_i64().ok_or("malformed");
    let (iat, nbf, exp) = (num("iat")?, num("nbf")?, num("exp")?);
    if exp < now - LEEWAY {
        return Err("expired");
    }
    if nbf > now + LEEWAY || iat > now + LEEWAY {
        return Err("not_yet");
    }
    if exp - iat > max_ttl || exp <= iat {
        return Err("lifetime");
    }
    let text = |k: &str| {
        claims[k]
            .as_str()
            .filter(|s| !s.is_empty())
            .map(str::to_owned)
    };
    let (Some(sub), Some(dev), Some(jti)) = (text("sub"), text("dev"), text("jti")) else {
        return Err("claims");
    };
    let (Some(rd), Some(wr)) = (scopes(&claims["rd"]), scopes(&claims["wr"])) else {
        return Err("claims");
    };
    if rd.is_empty() || wr.iter().any(|s| !rd.contains(s)) {
        return Err("claims");
    }
    let delegation = match (claims.get("agt"), claims.get("sp"), claims.get("ops")) {
        (None, None, None) => None,
        (Some(a), Some(sp), Some(ops)) => {
            let agent = a
                .as_str()
                .filter(|a| DELEGATED_AGENTS.contains(a))
                .ok_or("claims")?
                .to_owned();
            let spaces = scopes(sp).filter(|v| !v.is_empty()).ok_or("claims")?;
            let ops = scopes(ops)
                .filter(|v| !v.is_empty() && v.iter().all(|o| DELEGATED_OPS.contains(&o.as_str())))
                .ok_or("claims")?;
            Some(Delegation { agent, spaces, ops })
        }
        _ => return Err("claims"), // a half-delegated token is refused, never read as a full session
    };
    Ok(Claims {
        sub,
        dev,
        jti,
        rd,
        wr,
        exp,
        delegation,
        devices: claims.get("devices") == Some(&serde_json::Value::Bool(true)),
    })
}

/// Devices (and single tokens) denied until their tokens would have expired anyway. Bounded: when full the oldest entry goes.
#[derive(Default)]
pub struct Denylist {
    inner: Mutex<(HashMap<String, i64>, VecDeque<String>)>,
    /// Where a denial is also written (one `until<TAB>key` line each), so a restart does not reopen the revocation window.
    file: Option<std::path::PathBuf>,
}

const DENY_MAX: usize = 4096;

impl Denylist {
    /// A denylist kept in `path`: the entries that have not ended by `now` are read back, and the file is rewritten without the
    /// rest (it never grows past the live entries plus what one run appends). A file that cannot be read is an empty list, never
    /// a refusal to start.
    pub fn persistent(path: std::path::PathBuf, now: i64) -> Denylist {
        let d = Denylist {
            inner: Mutex::default(),
            file: Some(path.clone()),
        };
        if let Ok(text) = std::fs::read_to_string(&path) {
            let mut rows: Vec<(i64, &str)> = text
                .lines()
                .filter_map(|l| {
                    let (u, k) = l.split_once('\t')?;
                    Some((u.parse().ok()?, k))
                })
                .filter(|(u, _)| *u >= now)
                .collect();
            rows.sort_by_key(|(u, _)| *u);
            let skip = rows.len().saturating_sub(DENY_MAX);
            if let Ok(mut g) = d.inner.lock() {
                for (u, k) in rows.into_iter().skip(skip) {
                    if g.0.insert(k.to_owned(), u).is_none() {
                        g.1.push_back(k.to_owned());
                    }
                }
            }
        }
        d.rewrite();
        d
    }

    fn rewrite(&self) {
        let (Some(p), Ok(g)) = (&self.file, self.inner.lock()) else {
            return;
        };
        let body: String =
            g.1.iter()
                .filter_map(|k| Some(format!("{}\t{k}\n", g.0.get(k)?)))
                .collect();
        let tmp = p.with_extension("tmp");
        if std::fs::write(&tmp, body).is_ok() {
            let _ = std::fs::rename(&tmp, p);
        }
    }

    pub fn deny(&self, key: &str, until: i64) {
        if key.contains(['\t', '\n']) {
            return;
        }
        let Ok(mut g) = self.inner.lock() else { return };
        if g.0.insert(key.to_owned(), until).is_none() {
            g.1.push_back(key.to_owned());
        }
        while g.0.len() > DENY_MAX {
            if let Some(old) = g.1.pop_front() {
                g.0.remove(&old);
            }
        }
        drop(g);
        if let Some(p) = &self.file {
            use std::io::Write;
            if let Ok(mut f) = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(p)
            {
                let _ = writeln!(f, "{until}\t{key}");
            }
        }
    }
    pub fn denied(&self, key: &str, now: i64) -> bool {
        let Ok(mut g) = self.inner.lock() else {
            return true;
        }; // fail closed
        match g.0.get(key) {
            Some(until) if *until >= now => true,
            Some(_) => {
                g.0.remove(key);
                false
            }
            None => false,
        }
    }
    pub fn clear(&self) -> usize {
        let n = {
            let Ok(mut g) = self.inner.lock() else {
                return 0;
            };
            let n = g.0.len();
            g.0.clear();
            g.1.clear();
            n
        };
        self.rewrite();
        n
    }
}

struct KeyCache {
    keys: HashMap<String, [u8; 32]>,
    fetched: Option<Instant>,
    attempted: Option<Instant>,
}

/// Verifies session tokens against the published keys. The JWKS is fetched lazily, kept in memory, refetched when it is older than an
/// hour or when a token names an unknown `kid` (rotation) - at most once per `min_gap`, so a flood of bad `kid`s is not an amplifier at the
/// issuer. A failed fetch keeps the keys already known (fail closed for what is unknown, not for what is cached).
pub struct SessionVerifier {
    pub audience: String,
    pub max_ttl: i64,
    jwks_url: Option<String>,
    min_gap: Duration,
    cache: Mutex<KeyCache>,
    pub denylist: Denylist,
}

impl SessionVerifier {
    pub fn new(jwks_url: Option<String>, audience: String, max_ttl: i64) -> Self {
        SessionVerifier {
            audience,
            max_ttl: max_ttl.clamp(60, 3600),
            jwks_url,
            min_gap: Duration::from_secs(30),
            cache: Mutex::new(KeyCache {
                keys: HashMap::new(),
                fetched: None,
                attempted: None,
            }),
            denylist: Denylist::default(),
        }
    }

    /// The same verifier with a denylist that survives a restart (`path`).
    pub fn persist_denylist(mut self, path: std::path::PathBuf, now: i64) -> Self {
        self.denylist = Denylist::persistent(path, now);
        self
    }

    /// The denylist lives next to the index (`.eri/session-denylist` of the first volume), so a restart does not reopen the window.
    pub fn persist_denylist_in(self, store: &eri_files_core::Store) -> Self {
        match store.volumes().first().and_then(|(n, _)| store.meta_dir(n)) {
            Some(m) => {
                self.persist_denylist(m.join("session-denylist"), eri_files_core::time::now_secs())
            }
            None => self,
        }
    }

    /// Tests: a verifier that is told its keys and never fetches.
    pub fn with_keys(keys: HashMap<String, [u8; 32]>, audience: &str, max_ttl: i64) -> Self {
        let v = SessionVerifier::new(None, audience.to_owned(), max_ttl);
        if let Ok(mut c) = v.cache.lock() {
            c.keys = keys;
            c.fetched = Some(Instant::now());
        }
        v
    }

    pub fn enabled(&self) -> bool {
        self.jwks_url.is_some() || self.cache.lock().is_ok_and(|c| !c.keys.is_empty())
    }

    pub fn min_gap(mut self, d: Duration) -> Self {
        self.min_gap = d;
        self
    }

    fn refresh(&self, force: bool) {
        let Some(url) = self.jwks_url.as_deref() else {
            return;
        };
        {
            let Ok(c) = self.cache.lock() else { return };
            let stale = c
                .fetched
                .is_none_or(|t| t.elapsed() > Duration::from_secs(3600));
            if !(stale || force) || c.attempted.is_some_and(|t| t.elapsed() < self.min_gap) {
                return;
            }
        }
        if let Ok(mut c) = self.cache.lock() {
            c.attempted = Some(Instant::now());
        }
        let Ok(r) = httpc::request("GET", url, &[], b"", Duration::from_secs(5), 256 * 1024) else {
            return;
        };
        if r.status != 200 {
            return;
        }
        let Ok(v) = serde_json::from_slice::<serde_json::Value>(&r.body) else {
            return;
        };
        let mut keys = HashMap::new();
        for k in v["keys"].as_array().into_iter().flatten() {
            if k["kty"] == "OKP"
                && k["crv"] == "Ed25519"
                && k["alg"].as_str().is_none_or(|a| a == "EdDSA")
            {
                let (Some(kid), Some(x)) = (k["kid"].as_str(), k["x"].as_str().and_then(unb64))
                else {
                    continue;
                };
                if let Ok(a) = <[u8; 32]>::try_from(x.as_slice()) {
                    keys.insert(kid.to_owned(), a);
                }
            }
        }
        if keys.is_empty() {
            return; // an answer with no usable key is not a rotation: keep what we know
        }
        if let Ok(mut c) = self.cache.lock() {
            c.keys = keys;
            c.fetched = Some(Instant::now());
        }
    }

    /// Blocking (a cache miss fetches the JWKS): call it from `spawn_blocking`.
    pub fn check(&self, token: &str, now: i64) -> Result<Claims, &'static str> {
        self.refresh(false);
        let mut r = self.try_verify(token, now);
        if r == Err("kid") {
            self.refresh(true);
            r = self.try_verify(token, now);
        }
        let c = r?;
        if self.denylist.denied(&format!("dev:{}", c.dev), now)
            || self.denylist.denied(&format!("jti:{}", c.jti), now)
        {
            return Err("revoked");
        }
        Ok(c)
    }

    fn try_verify(&self, token: &str, now: i64) -> Result<Claims, &'static str> {
        let keys = self.cache.lock().map_err(|_| "kid")?.keys.clone();
        verify(token, &keys, &self.audience, now, self.max_ttl)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn unhex(s: &str) -> [u8; 32] {
        let mut o = [0_u8; 32];
        for (i, b) in o.iter_mut().enumerate() {
            *b = u8::from_str_radix(&s[i * 2..i * 2 + 2], 16).unwrap();
        }
        o
    }

    /// The Python reference (`brain_core.files_session`) wrote the file; every case must come out the same here.
    #[test]
    fn the_golden_file_of_the_python_reference_is_replayed() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../../shared/authz-golden/files-session.jsonl");
        let text = std::fs::read_to_string(path).unwrap();
        let mut n = 0;
        for line in text.lines() {
            let c: serde_json::Value = serde_json::from_str(line).unwrap();
            let keys: HashMap<String, [u8; 32]> = c["keys"]
                .as_object()
                .unwrap()
                .iter()
                .map(|(k, v)| (k.clone(), unhex(v.as_str().unwrap())))
                .collect();
            let r = verify(
                &c["token"].as_str().unwrap().replace('~', "."),
                &keys,
                c["audience"].as_str().unwrap_or(DEFAULT_AUDIENCE),
                c["now"].as_i64().unwrap(),
                c["max_ttl"].as_i64().unwrap_or(DEFAULT_MAX_TTL),
            );
            let got = match r {
                Ok(_) => "ok".to_owned(),
                Err(e) => e.to_owned(),
            };
            assert_eq!(got, c["expect"].as_str().unwrap(), "{}", c["name"]);
            n += 1;
        }
        assert!(n >= 30, "the file has {n} cases");
    }

    #[test]
    fn the_denylist_is_bounded_and_forgets_at_the_end() {
        let d = Denylist::default();
        d.deny("dev:a", 100);
        assert!(d.denied("dev:a", 100) && !d.denied("dev:a", 101) && !d.denied("dev:a", 50));
        for i in 0..(DENY_MAX + 10) {
            d.deny(&format!("dev:{i}"), 1_000);
        }
        assert!(!d.denied("dev:0", 10), "the oldest entry went");
        assert!(d.denied(&format!("dev:{}", DENY_MAX + 9), 10));
    }

    #[test]
    fn a_denial_survives_a_restart_and_expired_ones_are_dropped() {
        let dir = std::env::temp_dir().join(format!("erif-deny-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let f = dir.join("session-denylist");
        let _ = std::fs::remove_file(&f);
        let d = Denylist::persistent(f.clone(), 0);
        d.deny("dev:alive", 1_000);
        d.deny("dev:ended", 50);
        drop(d);
        // "restart" at t=100: the first denial is still in force, the second is gone from memory and file
        let d = Denylist::persistent(f.clone(), 100);
        assert!(d.denied("dev:alive", 100));
        assert!(!d.denied("dev:ended", 10));
        assert!(!std::fs::read_to_string(&f).unwrap().contains("ended"));
        // clearing empties the file too
        d.clear();
        assert!(!Denylist::persistent(f, 100).denied("dev:alive", 100));
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn the_session_lifetime_is_clamped_whatever_the_configuration_says() {
        for (asked, got) in [(1, 60), (900, 900), (100_000, 3600), (-5, 60)] {
            assert_eq!(
                SessionVerifier::with_keys(HashMap::new(), "a", asked).max_ttl,
                got
            );
        }
    }

    #[test]
    fn the_shape_check_keeps_the_families_apart() {
        assert!(looks_like_session("eyJhbGciOi.eyJzdWIi.c2ln"));
        for no in [
            "erif_0123",
            "sbmcp_abc",
            "eyJ.only.one.dot.too.many",
            "plain",
            "",
        ] {
            assert!(!looks_like_session(no), "{no}");
        }
    }
}
