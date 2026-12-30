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
use std::collections::{HashMap, VecDeque};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

pub const TOKEN_PREFIX: &str = "erif_";
/// The scope of the NARROW service credential of the Projects space (SPEC 1012.10): a device token whose whole scope is this word.
/// It is never the owner credential: see `Principal::projects_service`. Minted only on the host (`device-add`), never through the API.
pub const PROJECTS_SERVICE_SCOPE: &str = "projects-service";
const MAX_TOKEN_LEN: usize = 512;
const GRANT_TTL: Duration = Duration::from_secs(60);
const DENY_TTL: Duration = Duration::from_secs(10);
const CACHE_MAX: usize = 1000;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Principal {
    /// For the audit trail only (the token's name); never logged with a user's data.
    pub name: String,
    /// WHO this is, stable across tokens and devices (the person's scope): what a lock or a grant is attributed to.
    /// `name` is only a label of the credential and is shared by every identity-header user.
    pub subject: String,
    pub readable: Vec<String>,
    pub writable: Vec<String>,
    /// The installation's owner credential (`all`).
    pub admin: bool,
    /// A delegated session (SPEC §999.7): the person's access narrowed to some spaces and operations, stamped `filing:<person>`.
    pub filer: Option<Filer>,
    /// May NOT mint a long-lived device credential (`devices_new`): a short-lived session without the `devices` step-up claim, a device
    /// token, a long-lived ERI token. Only a person (an interactive login) or a step-up session may.
    pub devices_blocked: bool,
    /// The narrow service credential of the Projects space (scope `projects-service`, SPEC 1012.10). It reaches only the routes of
    /// `lib::projects_service_route_ok` (ensure, the grants of a project folder, the list of spaces) and, with `X-Eri-Act-As`, a few
    /// read and link routes as a person; inside the Projects spaces only. Nothing else: no other space, no file content, no admin route.
    pub projects_service: bool,
}

/// What a delegated filing session may do (its signed claims `agt`, `sp`, `ops`). Checked on every request by `lib::authenticate`
/// (a route allowlist and the space) and by the handlers that name an operation (`ops`, uploads, trash).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Filer {
    pub person: String,
    pub spaces: Vec<String>,
    pub ops: Vec<String>,
}

impl Filer {
    /// The actor written in the journal for everything this session does.
    pub fn actor(&self) -> String {
        format!("filing:{}", self.person)
    }
    pub fn may(&self, op: &str) -> bool {
        self.ops.iter().any(|o| o == op)
    }
    pub fn in_space(&self, name: &str) -> bool {
        self.spaces.iter().any(|s| s == name)
    }
}

/// What a principal may do in one space (spec 992.13).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Access {
    pub read: bool,
    pub write: bool,
    /// May change who else has access: write access through the space's OWN scope (or the installation's owner).
    pub manage: bool,
}

impl Principal {
    /// Access to a space: the owning scope first (no query), then the membership table, read live (never cached).
    pub fn access(&self, store: &Store, sp: &eri_files_core::SpaceInfo) -> Access {
        let mut a = self.access_raw(store, sp);
        if self.filer.is_some() {
            a.manage = false; // a delegated session never manages a space: no `.eri-*` writes, no members
        }
        a
    }

    fn access_raw(&self, store: &Store, sp: &eri_files_core::SpaceInfo) -> Access {
        if self.projects_service {
            // the Projects spaces and no other (the route allow-list narrows what it may do inside them)
            let ok = sp.kind == eri_files_core::links::KIND;
            return Access {
                read: ok,
                write: ok,
                manage: ok,
            };
        }
        let (own_r, own_w) = (self.can_read(&sp.scope), self.can_write(&sp.scope));
        if self.admin || (own_r && own_w) {
            return Access {
                read: true,
                write: true,
                manage: true,
            };
        }
        // a membership lookup that fails is "no extra access": fail closed
        let (mr, mw) = store
            .member_access(sp.id, &self.readable, &self.writable)
            .unwrap_or((false, false));
        Access {
            read: own_r || mr,
            write: own_w || mw,
            manage: own_w,
        }
    }

    pub fn can_read(&self, scope: &str) -> bool {
        self.admin || self.readable.iter().any(|s| s == scope)
    }
    pub fn can_write(&self, scope: &str) -> bool {
        self.admin || self.writable.iter().any(|s| s == scope)
    }
}

/// What a lookup of credentials came to. `Throttled`: the client has sent too many bad credentials and this
/// one would have cost a call to the verifier; a credential that needs no call (a cached grant, a device token)
/// is never throttled, so one spray from behind a shared proxy cannot lock the legitimate users out.
#[derive(Debug, PartialEq, Eq)]
pub enum Outcome {
    Granted(Principal),
    Denied,
    Throttled,
}

/// A bounded table that forgets its oldest entry first: a flood of unknown tokens can neither grow
/// memory nor push valid grants out (grants and denials live in separate tables, audit N5).
struct Bounded<V> {
    map: HashMap<String, (Instant, V)>,
    order: VecDeque<String>,
    cap: usize,
}

impl<V: Clone> Bounded<V> {
    fn new(cap: usize) -> Self {
        Bounded {
            map: HashMap::new(),
            order: VecDeque::new(),
            cap,
        }
    }
    fn get(&mut self, k: &str) -> Option<V> {
        match self.map.get(k) {
            Some((exp, v)) if *exp > Instant::now() => Some(v.clone()),
            Some(_) => {
                self.map.remove(k);
                None
            }
            None => None,
        }
    }
    fn put(&mut self, k: String, v: V, ttl: Duration) {
        if !self.map.contains_key(&k) {
            while self.map.len() >= self.cap {
                match self.order.pop_front() {
                    Some(old) => {
                        self.map.remove(&old);
                    }
                    None => break,
                }
            }
            self.order.push_back(k.clone());
        }
        self.map.insert(k, (Instant::now() + ttl, v));
    }
}

/// Failed credentials per client in a fixed window: past the limit the client gets 429 without any
/// lookup, so a spray of bad passwords cannot lock the legitimate users out of the verifier.
pub struct FailureWindow {
    limit: u32,
    window: Duration,
    max_keys: usize,
    map: Mutex<HashMap<String, (Instant, u32)>>,
}

impl FailureWindow {
    pub fn new(limit: u32) -> Self {
        FailureWindow {
            limit,
            window: Duration::from_secs(60),
            max_keys: 4096,
            map: Mutex::new(HashMap::new()),
        }
    }
    pub fn tripped(&self, key: &str) -> bool {
        let Ok(m) = self.map.lock() else { return false };
        m.get(key)
            .is_some_and(|(t, n)| t.elapsed() < self.window && *n >= self.limit)
    }
    pub fn note(&self, key: &str) {
        let Ok(mut m) = self.map.lock() else { return };
        if m.len() >= self.max_keys && !m.contains_key(key) {
            m.retain(|_, (t, _)| t.elapsed() < self.window);
            if m.len() >= self.max_keys {
                return; // bounded: when full, new keys are not tracked
            }
        }
        let e = m.entry(key.to_owned()).or_insert((Instant::now(), 0));
        if e.0.elapsed() >= self.window {
            *e = (Instant::now(), 0);
        }
        e.1 += 1;
    }
}

pub struct Auth {
    store: Arc<Store>,
    brain: Option<String>,
    identity_header: String,
    shared: Vec<String>,
    identity_map: HashMap<String, String>,
    grants: Mutex<Bounded<Principal>>,
    denials: Mutex<Bounded<()>>,
    touched: Mutex<HashMap<String, Instant>>,
    pub failures: FailureWindow,
    /// The short-lived session tokens of the apps (see `session.rs`): a credential family of its own, verified offline.
    pub session: crate::session::SessionVerifier,
    /// May a long-lived ERI token (`sbmcp_`) be presented to this host at all? Off when session tokens are the way in.
    pub accept_eri_tokens: bool,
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
            identity_map: HashMap::new(),
            grants: Mutex::new(Bounded::new(CACHE_MAX)),
            denials: Mutex::new(Bounded::new(4096)),
            touched: Mutex::new(HashMap::new()),
            failures: FailureWindow::new(60),
            session: crate::session::SessionVerifier::new(
                None,
                crate::session::DEFAULT_AUDIENCE.to_owned(),
                crate::session::DEFAULT_MAX_TTL,
            ),
            accept_eri_tokens: true,
        }
    }

    /// Is `person` still someone who may manage `scope` (the `owner` basis of an offer, checked again when it is accepted)? The person
    /// owning the scope, a person of the identity map for a shared scope, or an owner of a live writable device that reaches it. Short-lived
    /// sessions are verified offline and leave no record here: when they are the way in, a person this server cannot tell about is given the
    /// benefit of the doubt; without them it is a no.
    pub fn may_manage_scope(&self, person: &str, scope: &str) -> bool {
        if person == scope {
            return true;
        }
        if self.shared.iter().any(|s| s == scope) && self.identity_map.values().any(|v| v == person)
        {
            return true;
        }
        if self.store.person_has_writable_device(person, scope) {
            return true;
        }
        self.session.enabled()
    }

    /// What the identity header (an e-mail) means: `{"person@example.org": "alice"}`.
    pub fn with_identity_map(mut self, map: HashMap<String, String>) -> Auth {
        self.identity_map = map
            .into_iter()
            .map(|(k, v)| (k.trim().to_ascii_lowercase(), v.trim().to_ascii_lowercase()))
            .collect();
        self
    }

    /// Turn on the session-token family (and, usually, turn the long-lived ERI token off).
    pub fn with_session(
        mut self,
        v: crate::session::SessionVerifier,
        accept_eri_tokens: bool,
    ) -> Auth {
        self.session = v;
        self.accept_eri_tokens = accept_eri_tokens;
        self
    }

    pub fn identity_header(&self) -> &str {
        &self.identity_header
    }

    /// Resolve credentials (blocking: a cache miss on a Second Brain token calls the network; run it with
    /// `spawn_blocking`). `throttled`: the client already failed too often, so no NEW call to the verifier.
    pub fn resolve(&self, cred: Cred, throttled: bool) -> Outcome {
        match cred {
            Cred::Identity(u) => {
                // an e-mail needs an entry in the map; a bare name is the scope itself (a proxy that already maps)
                let scope = match self.identity_map.get(&u) {
                    Some(s) => s.clone(),
                    None if u.contains('@') => return Outcome::Denied,
                    None => u,
                };
                let mut scopes = vec![scope];
                scopes.extend(self.shared.iter().cloned());
                Outcome::Granted(Principal {
                    name: "identity".into(),
                    subject: scopes[0].clone(),
                    readable: scopes.clone(),
                    writable: scopes,
                    admin: false,
                    filer: None,
                    devices_blocked: false,
                    projects_service: false,
                })
            }
            Cred::Token(t) => {
                // a signed session carries scopes (and, delegated, spaces and operations), so it has its own, larger bound
                let limit = if crate::session::looks_like_session(&t) {
                    crate::session::MAX_TOKEN
                } else {
                    MAX_TOKEN_LEN
                };
                if t.is_empty() || t.len() > limit {
                    return Outcome::Denied;
                }
                // three credential families, told apart by shape and never tried one as another:
                // `erif_...` a device token of this server; `eyJ...` a short-lived session token (offline); `sbmcp_...` the long-lived ERI token
                if t.starts_with(TOKEN_PREFIX) {
                    return self.device(&t).map_or(Outcome::Denied, Outcome::Granted);
                }
                if crate::session::looks_like_session(&t) {
                    return self
                        .session_principal(&t)
                        .map_or(Outcome::Denied, Outcome::Granted);
                }
                if !self.accept_eri_tokens {
                    return Outcome::Denied;
                }
                self.brain_verdict(&t, throttled)
            }
        }
    }

    /// A session token: person, readable and writable scopes straight from the signed claims. Never the owner credential.
    fn session_principal(&self, token: &str) -> Option<Principal> {
        if !self.session.enabled() {
            return None;
        }
        match self.session.check(token, eri_files_core::time::now_secs()) {
            Ok(c) => {
                let person = c.sub.clone();
                let devices_blocked = !c.devices;
                Some(Principal {
                    name: "session".into(),
                    subject: c.sub,
                    readable: c.rd,
                    writable: c.wr,
                    admin: false,
                    devices_blocked,
                    projects_service: false,
                    filer: c.delegation.map(|d| Filer {
                        person,
                        spaces: d.spaces,
                        ops: d.ops,
                    }),
                })
            }
            Err(code) => {
                eri_obs::tracing::debug!(event = "session_refused", code);
                None
            }
        }
    }

    fn device(&self, token: &str) -> Option<Principal> {
        let h = blake3::hash(token.as_bytes());
        self.store
            .read(|c| {
                use rusqlite::OptionalExtension;
                Ok(c.query_row(
                    "SELECT name,scope,readonly FROM device WHERE token_hash=?1 AND revoked=0 AND expires>?2",
                    rusqlite::params![h.as_bytes().as_slice(), eri_files_core::time::now_secs()],
                    |r| {
                        Ok((
                            r.get::<_, String>(0)?,
                            r.get::<_, String>(1)?,
                            r.get::<_, i64>(2)? != 0,
                        ))
                    },
                )
                .optional()?)
            })
            .ok()
            .flatten()
            .map(|(name, scope, readonly)| {
                let scopes: Vec<String> = scope
                    .split('+')
                    .map(|s| s.trim().to_owned())
                    .filter(|s| !s.is_empty())
                    .collect();
                // a read-only device (an invitation of that kind) has no writable scope and is never the owner credential:
                // every write path asks `can_write` / `access`, so this one line is the whole enforcement
                let admin = !readonly && scopes.iter().any(|s| s == "all");
                // the narrow service credential: the ONLY scope of the device is the reserved word, and it is never read-only
                let service = !readonly && scopes.len() == 1 && scopes[0] == PROJECTS_SERVICE_SCOPE;
                if service {
                    return Principal {
                        name,
                        subject: PROJECTS_SERVICE_SCOPE.to_owned(),
                        readable: Vec::new(),
                        writable: Vec::new(),
                        admin: false,
                        filer: None,
                        devices_blocked: true,
                        projects_service: true,
                    };
                }
                Principal {
                    subject: scopes.first().cloned().unwrap_or_else(|| name.clone()),
                    name,
                    readable: scopes.clone(),
                    writable: if readonly { Vec::new() } else { scopes },
                    admin,
                    filer: None,
                    // a device credential never mints another one: that needs a person (an interactive login or a step-up session)
                    devices_blocked: true,
                    projects_service: false,
                }
            })
    }

    fn brain_verdict(&self, token: &str, throttled: bool) -> Outcome {
        let Some(base) = self.brain.as_ref() else {
            return Outcome::Denied;
        };
        let key = sha256_hex(token);
        if let Some(p) = self.grants.lock().ok().and_then(|mut g| g.get(&key)) {
            return Outcome::Granted(p);
        }
        if self
            .denials
            .lock()
            .ok()
            .is_some_and(|mut d| d.get(&key).is_some())
        {
            return Outcome::Denied;
        }
        if throttled {
            // an unknown token from a client that keeps failing: no NEW call to the verifier
            return Outcome::Throttled;
        }
        let body = serde_json::json!({ "token_hash": key }).to_string();
        let r = httpc::request(
            "POST",
            &format!("{}/v1/mcp-tokens/verify", base.trim_end_matches('/')),
            &[("Content-Type", "application/json")],
            body.as_bytes(),
            Duration::from_secs(5),
            64 * 1024,
        );
        // fail closed, and do not cache an outage
        let Ok(r) = r else { return Outcome::Denied };
        if r.status != 200 {
            return Outcome::Denied;
        }
        let Ok(v) = serde_json::from_slice::<serde_json::Value>(&r.body) else {
            return Outcome::Denied;
        };
        let p = verdict_to_principal(&v);
        match &p {
            Some(p) => {
                if let Ok(mut g) = self.grants.lock() {
                    g.put(key, p.clone(), GRANT_TTL);
                }
            }
            None => {
                if let Ok(mut d) = self.denials.lock() {
                    d.put(key, (), DENY_TTL);
                }
            }
        }
        p.map_or(Outcome::Denied, Outcome::Granted)
    }

    /// Stamp `last_used` of a device at most once a minute (every stamp takes the write lock).
    /// Forget cached Second Brain verdicts so a revoked token stops working NOW (spec 992.14): one token by the SHA-256
    /// of its text, or everything. Returns how many cached grants were dropped.
    pub fn invalidate(&self, token_sha256: Option<&str>) -> usize {
        let mut n = 0;
        if let Ok(mut g) = self.grants.lock() {
            match token_sha256 {
                Some(k) => {
                    if g.map.remove(&k.to_ascii_lowercase()).is_some() {
                        g.order.retain(|x| !x.eq_ignore_ascii_case(k));
                        n += 1;
                    }
                }
                None => {
                    n += g.map.len();
                    g.map.clear();
                    g.order.clear();
                }
            }
        }
        if let Ok(mut d) = self.denials.lock() {
            match token_sha256 {
                Some(k) => {
                    d.map.remove(&k.to_ascii_lowercase());
                }
                None => {
                    d.map.clear();
                    d.order.clear();
                }
            }
        }
        n
    }

    pub fn touch_device(&self, token: &str) {
        let k = blake3::hash(token.as_bytes()).to_hex().to_string();
        let due = self.touched.lock().ok().is_none_or(|mut t| {
            if t.len() > 4096 {
                t.clear();
            }
            match t.get(&k) {
                Some(at) if at.elapsed() < Duration::from_secs(60) => false,
                _ => {
                    t.insert(k.clone(), Instant::now());
                    true
                }
            }
        });
        if due {
            self.store.touch_device(token);
        }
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
    // a verdict that omits `writable_scopes` grants NO write (fail closed)
    let mut writable = strs("writable_scopes").unwrap_or_default();
    if let Some(caps) = strs("capabilities") {
        let has = |c: &str| caps.iter().any(|x| x == c);
        if !(has("files") || has("files.read") || has("files.write")) {
            return None;
        }
        if !(has("files") || has("files.write")) {
            writable.clear();
        }
    }
    // who it speaks for: the verdict's person, else its user scope, else the token's own name
    let subject = ["person", "user_scope"]
        .iter()
        .find_map(|k| v.get(*k).and_then(|x| x.as_str()).filter(|x| !x.is_empty()))
        .or_else(|| v.get("name").and_then(|n| n.as_str()))
        .unwrap_or("token")
        .to_ascii_lowercase();
    Some(Principal {
        name: v
            .get("name")
            .and_then(|n| n.as_str())
            .unwrap_or("token")
            .to_owned(),
        subject,
        readable,
        writable,
        admin,
        filer: None,
        // a long-lived ERI token never mints a device credential either (a stolen token must not outlive its revocation)
        devices_blocked: true,
        projects_service: false,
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

    fn grant(o: Outcome) -> Principal {
        match o {
            Outcome::Granted(p) => p,
            other => panic!("expected a grant, got {other:?}"),
        }
    }

    fn live_auth() -> (Auth, std::path::PathBuf) {
        let d = std::env::temp_dir().join(format!(
            "erif-auth-inval-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&d).unwrap();
        let st = Store::open(
            vec![("main".into(), d.clone())],
            eri_files_core::StoreConfig::default(),
        )
        .unwrap();
        (
            Auth::new(Arc::new(st), None, "x-eri-user".into(), vec![]),
            d,
        )
    }

    #[test]
    fn invalidating_drops_cached_verdicts_at_once_one_token_or_all() {
        let (a, d) = live_auth();
        let p = Principal {
            subject: "t".into(),
            name: "t".into(),
            readable: vec!["alice".into()],
            writable: vec![],
            admin: false,
            filer: None,
            devices_blocked: false,
            projects_service: false,
        };
        for k in ["aa", "bb"] {
            a.grants
                .lock()
                .unwrap()
                .put(k.to_owned(), p.clone(), GRANT_TTL);
        }
        a.denials.lock().unwrap().put("cc".to_owned(), (), DENY_TTL);
        assert_eq!(a.invalidate(Some("AA")), 1, "hex is case-insensitive");
        assert!(a.grants.lock().unwrap().get("aa").is_none());
        assert!(a.grants.lock().unwrap().get("bb").is_some());
        assert_eq!(a.invalidate(Some("zz")), 0);
        a.denials.lock().unwrap().put("dd".to_owned(), (), DENY_TTL);
        assert_eq!(a.invalidate(None), 1);
        assert!(a.grants.lock().unwrap().get("bb").is_none());
        assert!(
            a.denials.lock().unwrap().get("dd").is_none(),
            "a denial is forgotten too: a re-issued token works"
        );
        let _ = std::fs::remove_dir_all(d);
    }

    #[test]
    fn a_read_only_token_never_gains_write_through_a_write_grant() {
        let (a, d) = live_auth();
        let sp = a
            .store
            .add_space("personal-alice", "personal", "alice", "main", None)
            .unwrap();
        a.store
            .set_member(
                sp.id,
                "alice",
                "bob",
                eri_files_core::members::Role::Write,
                "alice",
            )
            .unwrap();
        let rw = Principal {
            name: "t".into(),
            subject: "t".into(),
            readable: vec!["bob".into()],
            writable: vec!["bob".into()],
            admin: false,
            filer: None,
            devices_blocked: false,
            projects_service: false,
        };
        let ro = Principal {
            name: "t".into(),
            subject: "t".into(),
            readable: vec!["bob".into()],
            writable: vec![],
            admin: false,
            filer: None,
            devices_blocked: false,
            projects_service: false,
        };
        let other = Principal {
            name: "t".into(),
            subject: "t".into(),
            readable: vec!["carol".into()],
            writable: vec!["carol".into()],
            admin: false,
            filer: None,
            devices_blocked: false,
            projects_service: false,
        };
        assert_eq!(
            rw.access(&a.store, &sp),
            Access {
                read: true,
                write: true,
                manage: false
            }
        );
        assert_eq!(
            ro.access(&a.store, &sp),
            Access {
                read: true,
                write: false,
                manage: false
            }
        );
        assert_eq!(
            other.access(&a.store, &sp),
            Access {
                read: false,
                write: false,
                manage: false
            }
        );
        let owner = Principal {
            name: "t".into(),
            subject: "t".into(),
            readable: vec!["alice".into()],
            writable: vec!["alice".into()],
            admin: false,
            filer: None,
            devices_blocked: false,
            projects_service: false,
        };
        assert!(owner.access(&a.store, &sp).manage);
        let _ = std::fs::remove_dir_all(d);
    }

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
    fn a_verdict_without_writable_scopes_grants_no_write() {
        let p = verdict_to_principal(&json!({"valid":true,"name":"t","allowed_scopes":["alice"]}))
            .unwrap();
        assert!(p.can_read("alice") && !p.can_write("alice") && p.writable.is_empty());
        let w = verdict_to_principal(&json!({"valid":true,"name":"t","allowed_scopes":["alice"],"writable_scopes":["alice"]})).unwrap();
        assert!(w.can_write("alice"));
    }

    #[test]
    fn an_expired_device_is_refused_and_the_report_lists_what_runs_out() {
        use eri_files_core::{Store, StoreConfig};
        let base = std::env::temp_dir().join(format!("erif-auth-exp-{}", std::process::id()));
        std::fs::create_dir_all(&base).unwrap();
        let s = Arc::new(Store::open(vec![("main".into(), base)], StoreConfig::default()).unwrap());
        let (t1, t2) = (new_token().unwrap(), new_token().unwrap());
        let (i1, i2) = (
            s.add_device("phone", "alice", &t1).unwrap(),
            s.add_device("owner", "all", &t2).unwrap(),
        );
        let a = Auth::new(s.clone(), None, "x-eri-user".into(), vec![]);
        assert!(matches!(
            a.resolve(Cred::Token(t1.clone()), false),
            Outcome::Granted(_)
        ));
        // only the owner credential (30 days) shows up in a 30-day report; the person's device (a year) does not
        let soon = s.devices_expiring(30 * 86_400 + 60).unwrap();
        assert_eq!(soon.len(), 1);
        assert_eq!(soon[0].2, "all");
        assert_eq!(s.devices_expiring(366 * 86_400).unwrap().len(), 2);
        s.set_device_expires(i1, 1).unwrap();
        s.set_device_expires(i2, 1).unwrap();
        assert!(
            a.resolve(Cred::Token(t1), false) == Outcome::Denied,
            "expired"
        );
        assert!(
            a.resolve(Cred::Token(t2), false) == Outcome::Denied,
            "expired"
        );
    }

    #[test]
    fn a_device_and_an_eri_token_cannot_mint_devices_and_a_row_without_expiry_is_refused() {
        use eri_files_core::{Store, StoreConfig};
        let base = std::env::temp_dir().join(format!("erif-auth-mint-{}", std::process::id()));
        std::fs::create_dir_all(&base).unwrap();
        let s = Arc::new(Store::open(vec![("main".into(), base)], StoreConfig::default()).unwrap());
        let t = new_token().unwrap();
        let id = s.add_device("phone", "alice", &t).unwrap();
        let a = Auth::new(s.clone(), None, "x-eri-user".into(), vec![]);
        match a.resolve(Cred::Token(t.clone()), false) {
            Outcome::Granted(p) => assert!(p.devices_blocked, "a device must not mint a device"),
            o => panic!("{o:?}"),
        }
        let v = verdict_to_principal(&json!({"valid":true,"name":"t","allowed_scopes":["alice"],"writable_scopes":["alice"]})).unwrap();
        assert!(v.devices_blocked, "an ERI token must not mint a device");
        // an old row with no expiry is not a permanent credential: it is refused until the repair gives it one
        s.clear_device_expiry_for_test(id).unwrap();
        assert!(a.resolve(Cred::Token(t.clone()), false) == Outcome::Denied);
        assert_eq!(s.repair_device_expiry().unwrap(), 1);
        assert!(matches!(
            a.resolve(Cred::Token(t), false),
            Outcome::Granted(_)
        ));
        assert_eq!(s.repair_device_expiry().unwrap(), 0, "idempotent");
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
        let p = grant(a.resolve(Cred::Token(tok.clone()), false));
        assert!(p.can_write("family") && !p.can_read("bob"));
        assert!(a.resolve(Cred::Token(format!("{TOKEN_PREFIX}nope")), false) == Outcome::Denied);
        assert!(
            a.resolve(Cred::Token("sbmcp_x".into()), false) == Outcome::Denied,
            "no brain-api configured: fail closed"
        );
        s.revoke_device(id).unwrap();
        assert!(
            a.resolve(Cred::Token(tok), false) == Outcome::Denied,
            "revoked"
        );
    }

    #[test]
    fn identity_header_is_mapped_from_an_email_and_unknown_emails_get_nothing() {
        use eri_files_core::{Store, StoreConfig};
        let base = std::env::temp_dir().join(format!("erif-auth-id-{}", std::process::id()));
        std::fs::create_dir_all(&base).unwrap();
        let s = Arc::new(Store::open(vec![("main".into(), base)], StoreConfig::default()).unwrap());
        let map = HashMap::from([("Alice@Example.org".to_owned(), "alice".to_owned())]);
        let a =
            Auth::new(s, None, "x-eri-user".into(), vec!["family".into()]).with_identity_map(map);
        let p = grant(a.resolve(Cred::Identity("alice@example.org".into()), false));
        assert!(p.can_read("alice") && p.can_write("family") && !p.can_read("bob"));
        assert!(a.resolve(Cred::Identity("mallory@example.org".into()), false) == Outcome::Denied);
        assert!(
            grant(a.resolve(Cred::Identity("bob".into()), false)).can_read("bob"),
            "a bare name is a scope"
        );
    }

    #[test]
    fn a_flood_of_unknown_tokens_neither_grows_memory_nor_evicts_valid_grants() {
        let mut grants: Bounded<u32> = Bounded::new(3);
        let mut denials: Bounded<()> = Bounded::new(4);
        grants.put("good".into(), 1, Duration::from_secs(60));
        for i in 0..1000 {
            denials.put(format!("bad{i}"), (), Duration::from_secs(10));
        }
        assert_eq!(
            grants.get("good"),
            Some(1),
            "denials live in their own table"
        );
        assert!(denials.map.len() <= 4, "bounded");
        assert!(
            denials.get("bad999").is_some() && denials.get("bad0").is_none(),
            "oldest forgotten first"
        );
        grants.put("a".into(), 2, Duration::from_secs(60));
        grants.put("b".into(), 3, Duration::from_secs(60));
        grants.put("c".into(), 4, Duration::from_secs(60));
        assert_eq!(grants.map.len(), 3);
        grants.put("x".into(), 9, Duration::from_millis(0));
        std::thread::sleep(Duration::from_millis(2));
        assert_eq!(grants.get("x"), None, "expired");
    }

    #[test]
    fn failures_per_client_trip_after_the_limit_and_only_for_that_client() {
        let f = FailureWindow::new(3);
        for _ in 0..3 {
            assert!(!f.tripped("client-a"));
            f.note("client-a");
        }
        assert!(f.tripped("client-a"));
        assert!(!f.tripped("client-b"), "another client is unaffected");
    }

    /// A one-shot loopback verifier: answers a verdict once, then nobody listens.
    fn one_shot_verifier(body: &'static str) -> String {
        use std::io::{Read, Write};
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}", l.local_addr().unwrap());
        std::thread::spawn(move || {
            if let Ok((mut s, _)) = l.accept() {
                // read the whole request (the client sends the headers and the body separately)
                s.set_read_timeout(Some(Duration::from_millis(300))).ok();
                let mut buf = [0_u8; 4096];
                while s.read(&mut buf).is_ok_and(|n| n > 0) {}
                let _ = write!(
                    s,
                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                );
            }
        });
        url
    }

    #[test]
    fn a_throttled_client_loses_only_new_lookups_never_a_known_token() {
        use eri_files_core::{Store, StoreConfig};
        let base = std::env::temp_dir().join(format!("erif-auth-thr-{}", std::process::id()));
        std::fs::create_dir_all(&base).unwrap();
        let s = Arc::new(Store::open(vec![("main".into(), base)], StoreConfig::default()).unwrap());
        let url = one_shot_verifier(
            r#"{"valid":true,"name":"t","allowed_scopes":["alice"],"writable_scopes":["alice"]}"#,
        );
        let a = Auth::new(s.clone(), Some(url), "x-eri-user".into(), vec![]);
        // first use (not throttled): one call to the verifier, then it is cached
        let p = grant(a.resolve(Cred::Token("sbmcp_known".into()), false));
        assert!(p.can_write("alice"));
        // the same client has now failed too often: the cached grant still gets in (the verifier is gone)...
        assert!(matches!(
            a.resolve(Cred::Token("sbmcp_known".into()), true),
            Outcome::Granted(_)
        ));
        // ...a device token is a local lookup: it gets in too...
        let tok = new_token().unwrap();
        s.add_device("phone", "alice", &tok).unwrap();
        assert!(matches!(
            a.resolve(Cred::Token(tok), true),
            Outcome::Granted(_)
        ));
        // ...and only an UNKNOWN token is refused without any call
        assert_eq!(
            a.resolve(Cred::Token("sbmcp_stranger".into()), true),
            Outcome::Throttled
        );
        assert_eq!(
            a.resolve(Cred::Token("sbmcp_stranger".into()), false),
            Outcome::Denied,
            "not throttled: asked, and nobody answers: closed"
        );
    }
}
