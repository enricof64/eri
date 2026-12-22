// SPDX-License-Identifier: MPL-2.0
//! The REST front door: bearer-token middleware of eri-brain-api and eri-rag-api (port of
//! `shared/rest_auth.py`), as a pure state machine.
//!
//! No axum, no database, no clock of its own: a request, the time and a token store go in, a
//! [`Decision`] comes out. The caches (grants, denials, capture-only tokens) and the per-peer failure
//! window are plain bounded tables inside [`FrontDoor`]. The concurrency cap on database lookups
//! (`MAX_DB_VERIFY`) and the 503 it produces belong to the service that owns the connections.
//!
//! Evaluation order is the Python one and is part of the contract: public path / `OPTIONS` / mode
//! `off` first; then a repeated `Authorization` header (400); a token over 512 characters is no
//! token; the read-only check runs before the cache; the 429 for floods comes before the database;
//! a failed lookup is never cached.

use std::collections::BTreeSet;

use indexmap::IndexMap;

use crate::tokens::hash_token;
use crate::util::{code_points, ct_eq, strip};

/// A real token is about 54 characters; anything longer is refused before hashing or any lookup.
pub const MAX_TOKEN_LEN: usize = 512;
const CACHE_MAX: usize = 1000;
const NEG_CACHE_MAX: usize = 4096;
const CAPS_MAX: usize = 4096;
const CAPTURE_CAP: &str = "code.capture";
const CAPTURE_ONLY_PREFIXES: [&str; 1] = ["/v1/capture/"];
const CAPTURE_ONLY_EXACT: [&str; 4] = ["/v1/me", "/v1/me/", "/health", "/health/"];
const RO_READ_POSTS: [&str; 4] = [
    "/v1/memories/search",
    "/v1/ask",
    "/v1/search",
    "/v1/documents/query",
];

/// `REST_AUTH_MODE`. Any value other than `off` and `enforce` behaves like `log` (as in Python,
/// where only those two are compared).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Off,
    Log,
    Enforce,
}

impl Mode {
    /// Unset or empty is `enforce` (SPEC §788).
    pub fn parse(raw: Option<&str>) -> Mode {
        match crate::util::norm(raw.filter(|s| !s.is_empty()).unwrap_or("enforce")).as_str() {
            "off" => Mode::Off,
            "enforce" => Mode::Enforce,
            _ => Mode::Log,
        }
    }
}

/// Settings of one service's front door.
#[derive(Clone)]
pub struct FrontDoorConfig {
    pub mode: Mode,
    /// Seconds a grant is remembered (0: no cache).
    pub cache_ttl: f64,
    /// Seconds a denial is remembered: `min(15, cache_ttl)` by default.
    pub neg_ttl: f64,
    /// Unknown tokens per peer per minute before 429.
    pub fail_limit: usize,
    /// Exact paths that never need a token (`/health` plus the service's own).
    pub public: BTreeSet<String>,
    /// `BRAIN_REST_TOKEN` (only compared with the read-only one).
    pub rest_token: String,
    /// `BRAIN_REST_TOKEN_RO`: the optional read-only credential.
    pub ro_token: String,
}

impl std::fmt::Debug for FrontDoorConfig {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("FrontDoorConfig")
            .field("mode", &self.mode)
            .field("public", &self.public)
            .finish_non_exhaustive()
    }
}

impl FrontDoorConfig {
    pub fn new(mode: Mode, public_paths: &[&str], docs_enabled: bool) -> FrontDoorConfig {
        let mut public: BTreeSet<String> = public_paths.iter().map(|p| (*p).to_string()).collect();
        public.insert("/health".to_string());
        if docs_enabled {
            public.insert("/docs".to_string());
            public.insert("/openapi.json".to_string());
        }
        FrontDoorConfig {
            mode,
            cache_ttl: 60.0,
            neg_ttl: 15.0,
            fail_limit: 60,
            public,
            rest_token: String::new(),
            ro_token: String::new(),
        }
    }
}

/// What the token table said about a hash.
#[derive(Debug, Clone, Default)]
pub struct LookupRow {
    /// `mcp_tokens.user_scope` (normalised by the front door).
    pub user_scope: Option<String>,
    pub capabilities: Option<Vec<String>>,
}

/// The lookup failed (database down, ...): never cached, fail closed.
#[derive(Debug, Clone, Copy)]
pub struct StoreError;

/// Reads (and touches `last_used_at` of) a live token by hash. Implemented by `eri-pg`.
pub trait TokenStore {
    fn lookup(&self, token_hash: &str) -> Result<Option<LookupRow>, StoreError>;
}

/// One request, as the front door sees it. Header bytes are raw: like Starlette, each byte is a
/// Latin-1 character.
pub struct Request<'a> {
    pub method: &'a str,
    /// Path only, no query string.
    pub path: &'a str,
    pub headers: &'a [(Vec<u8>, Vec<u8>)],
    pub peer: &'a str,
}

/// A refusal.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Rejection {
    pub status: u16,
    /// `X-Error-Code`.
    pub code: Option<&'static str>,
    pub detail: &'static str,
    pub retry_after: Option<&'static str>,
}

/// The answer.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Decision {
    /// The route runs, with this request-local scope ("" when none).
    Pass {
        scope: String,
    },
    Reject(Rejection),
}

fn reject(
    status: u16,
    code: Option<&'static str>,
    detail: &'static str,
    retry_after: Option<&'static str>,
) -> Decision {
    Decision::Reject(Rejection {
        status,
        code,
        detail,
        retry_after,
    })
}

fn latin1(b: &[u8]) -> String {
    b.iter().map(|&c| char::from(c)).collect()
}

/// Insert as most recent, drop the oldest beyond `limit` (LRU).
fn bounded_put<V>(t: &mut IndexMap<String, V>, key: &str, value: V, limit: usize) {
    t.shift_remove(key);
    t.insert(key.to_string(), value);
    while t.len() > limit {
        t.shift_remove_index(0);
    }
}

/// Per-key failure counter over a fixed window, bounded in size.
#[derive(Debug)]
pub struct FailureWindow {
    limit: usize,
    window: f64,
    max_keys: usize,
    d: IndexMap<String, (f64, usize)>,
}

impl FailureWindow {
    pub fn new(limit: usize) -> FailureWindow {
        FailureWindow {
            limit,
            window: 60.0,
            max_keys: 4096,
            d: IndexMap::new(),
        }
    }

    fn cur(&mut self, key: &str, now: f64) -> &mut (f64, usize) {
        let fresh = !matches!(self.d.get(key), Some(e) if e.0 > now);
        if fresh {
            self.d.insert(key.to_string(), (now + self.window, 0));
        }
        let i = self.d.get_index_of(key).unwrap_or(0);
        self.d.move_index(i, self.d.len() - 1);
        while self.d.len() > self.max_keys {
            self.d.shift_remove_index(0);
        }
        let last = self.d.len() - 1;
        &mut self.d[last]
    }

    /// True once `limit` failures were recorded in the current window.
    pub fn tripped(&self, key: &str, now: f64) -> bool {
        self.d
            .get(key)
            .is_some_and(|e| e.0 > now && e.1 >= self.limit)
    }

    pub fn note(&mut self, key: &str, now: f64) {
        self.cur(key, now).1 += 1;
    }
}

/// The state of one front door.
#[derive(Debug)]
pub struct FrontDoor {
    cfg: FrontDoorConfigRedacted,
    cache: IndexMap<String, (f64, String)>,
    neg_cache: IndexMap<String, f64>,
    caps: IndexMap<String, bool>,
    fails: FailureWindow,
    ro_warned: bool,
}

// `FrontDoorConfig` holds two secrets: keep a wrapper whose Debug prints none.
struct FrontDoorConfigRedacted(FrontDoorConfig);

impl std::fmt::Debug for FrontDoorConfigRedacted {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        self.0.fmt(f)
    }
}

impl FrontDoor {
    pub fn new(cfg: FrontDoorConfig) -> FrontDoor {
        let fails = FailureWindow::new(cfg.fail_limit);
        FrontDoor {
            cfg: FrontDoorConfigRedacted(cfg),
            cache: IndexMap::new(),
            neg_cache: IndexMap::new(),
            caps: IndexMap::new(),
            fails,
            ro_warned: false,
        }
    }

    fn cfg(&self) -> &FrontDoorConfig {
        &self.cfg.0
    }

    /// sha-256 of `BRAIN_REST_TOKEN_RO`, or "" when it is unset, blank or equal to the full token.
    fn read_only_hash(&mut self) -> String {
        let raw = strip(&self.cfg().ro_token).to_string();
        if raw.is_empty() {
            return String::new();
        }
        if raw == strip(&self.cfg().rest_token) {
            // the same value as the full token would turn every writer away: unset, loudly (once)
            if !self.ro_warned {
                self.ro_warned = true;
                tracing::error!(
                    "BRAIN_REST_TOKEN_RO equals BRAIN_REST_TOKEN: ignored (a read-only token must be a different value)"
                );
            }
            return String::new();
        }
        hash_token(&raw)
    }

    /// Verify a hash against the store (`_verify_hash`): the scope of a live token, with the
    /// capture-only map updated as a side effect.
    fn verify_hash(
        &mut self,
        store: &dyn TokenStore,
        token_hash: &str,
    ) -> Result<Option<String>, StoreError> {
        let row = store.lookup(token_hash)?;
        let Some(row) = row else {
            self.caps.shift_remove(token_hash);
            return Ok(None);
        };
        // Any capability set that includes capture is capture-ONLY here.
        if row
            .capabilities
            .as_ref()
            .is_some_and(|c| c.iter().any(|x| x == CAPTURE_CAP))
        {
            bounded_put(&mut self.caps, token_hash, true, CAPS_MAX);
        } else {
            self.caps.shift_remove(token_hash);
        }
        // A NULL or empty scope is malformed data, not a grant: no fallback to `all`.
        let scope = crate::util::norm(row.user_scope.as_deref().unwrap_or(""));
        Ok((!scope.is_empty()).then_some(scope))
    }

    /// Decide one request. `now` is seconds (any monotonic-enough clock, as `time.time()`).
    pub fn handle(&mut self, req: &Request<'_>, now: f64, store: &dyn TokenStore) -> Decision {
        if self.cfg().mode == Mode::Off
            || req.method == "OPTIONS"
            || self.cfg().public.contains(req.path)
        {
            return Decision::Pass {
                scope: String::new(),
            };
        }
        let auths: Vec<String> = req
            .headers
            .iter()
            .filter(|(k, _)| latin1(k).to_lowercase() == "authorization")
            .map(|(_, v)| latin1(v))
            .collect();
        if auths.len() > 1 {
            // two credentials: which one is meant? neither
            return reject(400, None, "more than one Authorization header", None);
        }
        let auth = auths.first().map_or("", String::as_str);
        let mut token = if auth.to_lowercase().starts_with("bearer ") {
            strip(&auth.chars().skip(7).collect::<String>()).to_string()
        } else {
            String::new()
        };
        let mut scope: Option<String> = None;
        let mut failed = false;
        let mut h = String::new();
        if !token.is_empty() && !(code_points(&token) <= MAX_TOKEN_LEN && token.is_ascii()) {
            // absurd size, or not ASCII (every minted token is; the bytes arrive decoded as Latin-1,
            // so a UTF-8 sender could never match its own hash): same answer as no token, no
            // hashing, no lookup. The resolver applies the same rule (`headers::well_formed`).
            token.clear();
        }
        if !token.is_empty() {
            // Python re-encodes the (Latin-1 decoded) header as UTF-8 before hashing.
            h = hash_token(&token);
            let ro = self.read_only_hash();
            if !ro.is_empty()
                && ct_eq(h.as_bytes(), ro.as_bytes())
                && !read_only_allows(req.method, req.path)
            {
                tracing::warn!("read-only token refused on a write");
                return reject(
                    403,
                    Some("token.read_only"),
                    "this token is read-only",
                    None,
                );
            }
            let (cached, neg) = (self.cache.get(&h).cloned(), self.neg_cache.get(&h).copied());
            if let Some((exp, s)) = cached.filter(|(exp, _)| *exp > now) {
                let _ = exp;
                scope = Some(s);
                if let Some(i) = self.cache.get_index_of(&h) {
                    self.cache.move_index(i, self.cache.len() - 1);
                }
            } else if neg.is_some_and(|n| n > now) {
                scope = None;
            } else if self.fails.tripped(req.peer, now) {
                tracing::warn!("too many invalid tokens from one peer: request refused");
                return reject(429, None, "too many invalid tokens", Some("30"));
            } else {
                match self.verify_hash(store, &h) {
                    Ok(s) => scope = s,
                    Err(StoreError) => {
                        tracing::warn!("token verification failed");
                        scope = None;
                        failed = true; // fail closed in enforce, noisy in log mode
                    }
                }
                if !failed {
                    // a failure is never remembered, as a grant or as a denial
                    if let Some(s) = &scope {
                        self.neg_cache.shift_remove(&h);
                        let (ttl, neg_ttl) = (self.cfg().cache_ttl, self.cfg().neg_ttl);
                        let _ = neg_ttl;
                        bounded_put(&mut self.cache, &h, (now + ttl, s.clone()), CACHE_MAX);
                    } else {
                        self.cache.shift_remove(&h);
                        let neg_ttl = self.cfg().neg_ttl;
                        bounded_put(&mut self.neg_cache, &h, now + neg_ttl, NEG_CACHE_MAX);
                        self.fails.note(req.peer, now);
                    }
                }
            }
        }
        let capture_only = !h.is_empty() && self.caps.get(&h).copied().unwrap_or(false);
        if scope.is_some() && !token.is_empty() && capture_only && !capture_only_allows(req.path) {
            tracing::warn!("capture-only token refused outside the capture routes");
            return reject(
                403,
                Some("token.capability"),
                "this token is not allowed to do that",
                None,
            );
        }
        if failed
            && self.cfg().mode != Mode::Enforce
            && capture_only
            && !capture_only_allows(req.path)
        {
            // log mode lets requests through, but a token KNOWN to be capture-only whose lookup
            // failed is still held to the capture routes
            return reject(401, None, "token could not be verified", None);
        }
        if let Some(s) = scope {
            return Decision::Pass { scope: s };
        }
        if self.cfg().mode == Mode::Enforce {
            tracing::warn!("request without a valid bearer token refused");
            return reject(401, None, "missing or invalid bearer token", None);
        }
        Decision::Pass {
            scope: String::new(),
        }
    }
}

/// May the read-only token make this request? Reads, and the POST routes that only search (exact paths).
pub fn read_only_allows(method: &str, path: &str) -> bool {
    let m = if method.is_empty() {
        "GET".to_string()
    } else {
        method.to_uppercase()
    };
    if matches!(m.as_str(), "GET" | "HEAD" | "OPTIONS") {
        return true;
    }
    let p = format!(
        "/{}",
        path.split('?').next().unwrap_or("").trim_matches('/')
    );
    method.to_uppercase() == "POST" && RO_READ_POSTS.contains(&p.as_str())
}

/// On a SEGMENT boundary: `/v1/me` is not a prefix of `/v1/memories`, `/health` not of `/healthz`.
pub fn capture_only_allows(path: &str) -> bool {
    CAPTURE_ONLY_EXACT.contains(&path) || CAPTURE_ONLY_PREFIXES.iter().any(|p| path.starts_with(p))
}

/// Was a request scope granted by this scope string? (`allowed_user` of the Python module.)
pub fn allowed_user(scope: &str, mode: Mode, user_id: &str) -> bool {
    let user = crate::util::norm(user_id);
    if scope.is_empty() {
        return mode != Mode::Enforce;
    }
    scope == "all" || (!user.is_empty() && scope.split('+').any(|p| !p.is_empty() && p == user))
}
