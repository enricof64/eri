// SPDX-License-Identifier: MPL-2.0
//! A WOPI host: lets a separate document editor service (any WOPI client) open and save the office files of a space.
//! OFF unless `ERI_FILES_WOPI=1`; with it off every route here answers 404 and nothing is fetched or stored.
//!
//! The flow (docs/dev/eri-files-wopi.md):
//!
//! 1. An app calls `POST /v1/files/{space}/items/{id}/edit-session` with its normal credential. The same read or write check
//!    as for the file itself applies. The answer carries the editor's document URL (from the editor's own `/hosting/discovery`)
//!    with `WOPISrc`, an opaque short-lived `access_token` and its `access_token_ttl`.
//! 2. The editor then calls this host back on `/wopi/files/{id}` (CheckFileInfo, locks) and `/wopi/files/{id}/contents`
//!    (GetFile, PutFile) with that token. A PutFile is an ordinary commit of the store, so the old content stays as a version.
//!
//! Trust: the token is a random 256-bit value that exists only in this process (a restart ends the sessions: the editor
//! fails to save and the app asks for a new one). The store keeps its SHA-256 only. It is bound to one person (their
//! principal), one space, one file and one mode, and EVERY call looks the file and the person's rights up again, so a revoked
//! membership stops the next call; a revoked device lives at most the token's TTL. The editor itself has no ERI credential,
//! so on top of the token a call must come from an allowed peer (when configured) and carry a valid `X-WOPI-Proof` of the
//! editor's discovery key (default on): a leaked token is useless to anyone but the editor, and the editor reaches nothing
//! else. Tokens and proofs are never logged.

use crate::App;
use crate::api::{ApiErr, err, from_core, serve_file, stage_body, uid_of, uuid_str};
use crate::auth::Principal;
use crate::scope::{Scope, scope_for};
use axum::Json;
use axum::body::Body;
use axum::extract::{ConnectInfo, Path, Request, State};
use axum::http::{HeaderMap, HeaderName, HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use eri_config::{Source, flag, get as cfg_get, get_or, list, parse_or};
use eri_files_core::time::{civil_from_days, now_secs};
use eri_files_core::{Actor, Base, Meta, Put};
use ring::digest::{SHA256, digest};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::net::{IpAddr, SocketAddr};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

type A = State<Arc<App>>;
type Pr = axum::Extension<Arc<Principal>>;
type R = Result<Response, ApiErr>;

/// What may be opened in the editor (lower-case extension), and the media type each is served as.
pub const EXTS: &[&str] = &["docx", "xlsx", "pptx", "odt", "ods", "odp", "csv", "txt"];

/// The longest lock string the protocol allows.
const MAX_LOCK_ID: usize = 1024;
/// Open sessions kept at once: a bound against a loop that mints without end (each is ~200 bytes).
const MAX_SESSIONS: usize = 20_000;
/// Locks kept at once (a lock is released or expires).
const MAX_LOCKS: usize = 20_000;
/// The editor's proof is refused when its timestamp is further than this from now (the protocol says 20 minutes).
const PROOF_WINDOW_SECS: i64 = 20 * 60;
/// Ticks (100 ns) from 0001-01-01 to the Unix epoch, as the protocol counts time.
const TICKS_AT_EPOCH: i128 = 621_355_968_000_000_000;

// ---- configuration ---------------------------------------------------------------------------------

/// A network or one address of the allow-list.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Cidr {
    net: IpAddr,
    bits: u8,
}

impl Cidr {
    pub fn parse(s: &str) -> Option<Cidr> {
        let (a, b) = s.split_once('/').map_or((s, None), |(a, b)| (a, Some(b)));
        let net: IpAddr = a.trim().parse().ok()?;
        let max = if net.is_ipv4() { 32 } else { 128 };
        let bits = match b {
            Some(b) => b.trim().parse::<u8>().ok().filter(|n| *n <= max)?,
            None => max,
        };
        Some(Cidr { net, bits })
    }

    pub fn contains(&self, ip: IpAddr) -> bool {
        let norm = |i: IpAddr| match i {
            IpAddr::V6(v) => v.to_ipv4_mapped().map_or(IpAddr::V6(v), IpAddr::V4),
            v4 => v4,
        };
        let (n, ip) = (norm(self.net), norm(ip));
        match (n, ip) {
            (IpAddr::V4(n), IpAddr::V4(i)) => {
                let bits = self.bits.min(32);
                let mask = if bits == 0 {
                    0
                } else {
                    u32::MAX << (32 - bits)
                };
                u32::from(n) & mask == u32::from(i) & mask
            }
            (IpAddr::V6(n), IpAddr::V6(i)) => {
                let bits = u32::from(self.bits.min(128));
                let mask = if bits == 0 {
                    0
                } else {
                    u128::MAX << (128 - bits)
                };
                u128::from(n) & mask == u128::from(i) & mask
            }
            _ => false,
        }
    }
}

#[derive(Clone, Debug)]
pub struct WopiConfig {
    /// `ERI_FILES_WOPI_EDITOR_URL`: where THIS server reaches the editor (discovery), `http://` on the office network.
    pub editor_url: String,
    /// `ERI_FILES_WOPI_EDITOR_BROWSER_URL`: the editor's address as the person's browser or WebView sees it; the origin of the
    /// discovery URLs is replaced by it. Unset: the discovery URLs are used as they are.
    pub editor_browser_url: Option<String>,
    /// `ERI_FILES_WOPI_PUBLIC_URL`: the address of THIS server as the EDITOR reaches it (the `WOPISrc` base, and what the proof signs).
    pub public_url: String,
    /// `ERI_FILES_WOPI_APP_ORIGIN`: the origin of the page that embeds the editor (`PostMessageOrigin`).
    pub app_origin: Option<String>,
    pub allowed_peers: Vec<Cidr>,
    pub require_proof: bool,
    pub token_ttl: i64,
    pub lock_secs: i64,
    pub max_bytes: u64,
    pub deny_nobrain: bool,
    pub discovery_ttl: u64,
    /// `ERI_FILES_OFFICE_PREVIEW` (default on): the page-for-page PDF preview of office files made by the editor (spec 1015).
    pub preview: bool,
    /// `ERI_FILES_OFFICE_PREVIEW_MAX_MB` (default 25): larger files keep the text preview.
    pub preview_max_bytes: u64,
    /// `ERI_FILES_OFFICE_PREVIEW_TIMEOUT_SECS` (default 30).
    pub preview_timeout: Duration,
    /// `ERI_FILES_OFFICE_PREVIEW_JWT_SECRET`: only for an editor that runs with JWT on.
    pub preview_jwt_secret: Option<Secret>,
}

/// A setting that must never reach a log: its `Debug` is blank.
#[derive(Clone)]
pub struct Secret(pub String);

impl std::fmt::Debug for Secret {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Secret(..)")
    }
}

fn base_url(k: &str, v: String, https_ok: bool) -> Result<String, String> {
    let v = v.trim().trim_end_matches('/').to_owned();
    let ok = v.starts_with("http://") || (https_ok && v.starts_with("https://"));
    if !ok || v.contains(char::is_whitespace) || v.contains('?') || v.contains('#') {
        return Err(format!(
            "{k}: expected an absolute {} URL without query or spaces",
            if https_ok { "http(s)" } else { "http" }
        ));
    }
    Ok(v)
}

impl WopiConfig {
    /// `Ok(None)` when `ERI_FILES_WOPI` is off. A setting that is wrong stops the service (the message names the variable, never a value).
    pub fn from_source(src: &(impl Source + ?Sized)) -> Result<Option<WopiConfig>, String> {
        if !flag(src, "ERI_FILES_WOPI") {
            return Ok(None);
        }
        let need = |k: &str| cfg_get(src, k).ok_or_else(|| format!("ERI_FILES_WOPI needs {k}"));
        // the internal client speaks plain http on the office network only
        let editor_url = base_url(
            "ERI_FILES_WOPI_EDITOR_URL",
            need("ERI_FILES_WOPI_EDITOR_URL")?,
            false,
        )?;
        let public_url = base_url(
            "ERI_FILES_WOPI_PUBLIC_URL",
            need("ERI_FILES_WOPI_PUBLIC_URL")?,
            true,
        )?;
        let editor_browser_url = cfg_get(src, "ERI_FILES_WOPI_EDITOR_BROWSER_URL")
            .map(|v| base_url("ERI_FILES_WOPI_EDITOR_BROWSER_URL", v, true))
            .transpose()?;
        let app_origin = cfg_get(src, "ERI_FILES_WOPI_APP_ORIGIN")
            .map(|v| base_url("ERI_FILES_WOPI_APP_ORIGIN", v, true))
            .transpose()?;
        let mut allowed_peers = Vec::new();
        for p in list(src, "ERI_FILES_WOPI_ALLOWED_PEERS") {
            allowed_peers.push(Cidr::parse(&p).ok_or(
                "ERI_FILES_WOPI_ALLOWED_PEERS: expected addresses or networks like 192.0.2.0/24",
            )?);
        }
        let require_proof = match get_or(src, "ERI_FILES_WOPI_REQUIRE_PROOF", "1")
            .to_ascii_lowercase()
            .as_str()
        {
            "1" | "true" | "yes" | "on" => true,
            "0" | "false" | "no" | "off" => false,
            _ => return Err("ERI_FILES_WOPI_REQUIRE_PROOF: expected 1 or 0".into()),
        };
        let num = |k: &str, d: u64| parse_or(src, k, d).map_err(|e| e.to_string());
        Ok(Some(WopiConfig {
            editor_url,
            editor_browser_url,
            public_url,
            app_origin,
            allowed_peers,
            require_proof,
            token_ttl: i64::try_from(num("ERI_FILES_WOPI_TOKEN_TTL_SECS", 600)?)
                .unwrap_or(600)
                .clamp(60, 3600),
            lock_secs: i64::try_from(num("ERI_FILES_WOPI_LOCK_SECS", 1800)?)
                .unwrap_or(1800)
                .clamp(60, 86_400),
            max_bytes: num("ERI_FILES_WOPI_MAX_MB", 256)?.clamp(1, 4096) * 1024 * 1024,
            deny_nobrain: flag(src, "ERI_FILES_WOPI_DENY_NOBRAIN"),
            discovery_ttl: num("ERI_FILES_WOPI_DISCOVERY_TTL_SECS", 3600)?.clamp(60, 86_400),
            preview: !matches!(
                get_or(src, "ERI_FILES_OFFICE_PREVIEW", "1")
                    .to_ascii_lowercase()
                    .as_str(),
                "0" | "false" | "no" | "off"
            ),
            preview_max_bytes: num("ERI_FILES_OFFICE_PREVIEW_MAX_MB", 25)?.clamp(1, 512)
                * 1024
                * 1024,
            preview_timeout: Duration::from_secs(
                num("ERI_FILES_OFFICE_PREVIEW_TIMEOUT_SECS", 30)?.clamp(5, 120),
            ),
            preview_jwt_secret: cfg_get(src, "ERI_FILES_OFFICE_PREVIEW_JWT_SECRET")
                .filter(|v| !v.trim().is_empty())
                .map(Secret),
        }))
    }
}

// ---- tokens -----------------------------------------------------------------------------------------

/// What a token stands for. The person is kept as the principal that minted it, so every call re-asks the store with the
/// same rights the person had (membership and grants are read live).
#[derive(Clone)]
pub struct Session {
    pub pr: Arc<Principal>,
    pub space: String,
    pub uid: [u8; 16],
    pub write: bool,
    pub exp: i64,
}

pub struct Tokens {
    map: Mutex<HashMap<[u8; 32], Session>>,
}

fn sha(s: &str) -> [u8; 32] {
    let d = digest(&SHA256, s.as_bytes());
    let mut o = [0_u8; 32];
    o.copy_from_slice(d.as_ref());
    o
}

fn ct_eq(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && a.iter().zip(b).fold(0_u8, |x, (p, q)| x | (p ^ q)) == 0
}

fn random_token() -> std::io::Result<String> {
    use std::io::Read;
    let mut b = [0_u8; 32];
    std::fs::File::open("/dev/urandom")?.read_exact(&mut b)?;
    Ok(format!("wopi_{}", eri_files_core::model::hex(&b)))
}

impl Tokens {
    fn new() -> Tokens {
        Tokens {
            map: Mutex::new(HashMap::new()),
        }
    }

    /// A new token for `s`, or `None` when the table is full of live sessions (or the system has no randomness).
    pub fn mint(&self, s: Session, now: i64) -> Option<String> {
        let tok = random_token().ok()?;
        let mut m = self.map.lock().ok()?;
        if m.len() >= MAX_SESSIONS {
            m.retain(|_, v| v.exp > now);
            if m.len() >= MAX_SESSIONS {
                return None;
            }
        }
        m.insert(sha(&tok), s);
        Some(tok)
    }

    /// The session of a token that is known and not expired.
    pub fn resolve(&self, tok: &str, now: i64) -> Option<Session> {
        if !tok.starts_with("wopi_") || tok.len() > 128 {
            return None;
        }
        let d = sha(tok);
        let m = self.map.lock().ok()?;
        let (k, v) = m.get_key_value(&d)?;
        (ct_eq(k, &d) && v.exp > now).then(|| v.clone())
    }

    pub fn purge(&self, now: i64) {
        if let Ok(mut m) = self.map.lock() {
            m.retain(|_, v| v.exp > now);
        }
    }

    pub fn len(&self) -> usize {
        self.map.lock().map_or(0, |m| m.len())
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }
}

// ---- locks ------------------------------------------------------------------------------------------

#[derive(Debug, PartialEq, Eq)]
pub enum LockOp<'a> {
    Lock(&'a str),
    Unlock(&'a str),
    Refresh(&'a str),
    Relock { old: &'a str, new: &'a str },
    Get,
}

/// `Ok(current lock)` or `Conflict(current lock)`; the current lock is empty when there is none.
#[derive(Debug, PartialEq, Eq)]
pub enum LockOut {
    Ok(String),
    Conflict(String),
}

/// The per-file lock table of the protocol: one client-chosen string per file, expiring after `secs` unless refreshed.
pub struct Locks {
    map: Mutex<HashMap<[u8; 16], (String, i64)>>,
    secs: i64,
}

impl Locks {
    fn new(secs: i64) -> Locks {
        Locks {
            map: Mutex::new(HashMap::new()),
            secs,
        }
    }

    pub fn current(&self, uid: &[u8; 16], now: i64) -> Option<String> {
        let mut m = self.map.lock().ok()?;
        match m.get(uid) {
            Some((id, exp)) if *exp > now => Some(id.clone()),
            Some(_) => {
                m.remove(uid);
                None
            }
            None => None,
        }
    }

    pub fn apply(&self, uid: &[u8; 16], op: &LockOp<'_>, now: i64) -> LockOut {
        let Ok(mut m) = self.map.lock() else {
            return LockOut::Conflict(String::new());
        };
        let cur = match m.get(uid) {
            Some((id, exp)) if *exp > now => Some(id.clone()),
            _ => None,
        };
        let shown = cur.clone().unwrap_or_default();
        let exp = now + self.secs;
        match op {
            LockOp::Get => LockOut::Ok(shown),
            LockOp::Lock(id) => {
                if cur.as_deref().is_none_or(|c| c == *id) && Self::put(&mut m, uid, id, exp, now) {
                    LockOut::Ok((*id).to_owned())
                } else {
                    LockOut::Conflict(shown)
                }
            }
            LockOp::Refresh(id) => {
                if cur.as_deref() == Some(*id) && Self::put(&mut m, uid, id, exp, now) {
                    LockOut::Ok((*id).to_owned())
                } else {
                    LockOut::Conflict(shown)
                }
            }
            LockOp::Unlock(id) => {
                if cur.as_deref() == Some(*id) {
                    m.remove(uid);
                    LockOut::Ok(String::new())
                } else {
                    LockOut::Conflict(shown)
                }
            }
            LockOp::Relock { old, new } => {
                if cur.as_deref() == Some(*old) && Self::put(&mut m, uid, new, exp, now) {
                    LockOut::Ok((*new).to_owned())
                } else {
                    LockOut::Conflict(shown)
                }
            }
        }
    }

    fn put(
        m: &mut HashMap<[u8; 16], (String, i64)>,
        uid: &[u8; 16],
        id: &str,
        exp: i64,
        now: i64,
    ) -> bool {
        if m.len() >= MAX_LOCKS {
            m.retain(|_, (_, e)| *e > now);
        }
        if m.len() >= MAX_LOCKS && !m.contains_key(uid) {
            return false;
        }
        m.insert(*uid, (id.to_owned(), exp));
        true
    }
}

// ---- proof keys and discovery -----------------------------------------------------------------------

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ProofKey {
    n: Vec<u8>,
    e: Vec<u8>,
}

impl ProofKey {
    pub fn new(n: &[u8], e: &[u8]) -> Option<ProofKey> {
        let trim = |b: &[u8]| {
            let i = b.iter().position(|x| *x != 0).unwrap_or(b.len());
            b[i..].to_vec()
        };
        let k = ProofKey {
            n: trim(n),
            e: trim(e),
        };
        (!k.n.is_empty() && !k.e.is_empty()).then_some(k)
    }

    fn verifies(&self, msg: &[u8], sig_b64: &str) -> bool {
        use base64::Engine;
        let Ok(sig) = base64::engine::general_purpose::STANDARD.decode(sig_b64.trim()) else {
            return false;
        };
        ring::rsa::PublicKeyComponents {
            n: self.n.as_slice(),
            e: self.e.as_slice(),
        }
        .verify(&ring::signature::RSA_PKCS1_2048_8192_SHA256, msg, &sig)
        .is_ok()
    }
}

#[derive(Clone, Debug, Default)]
pub struct ProofKeys {
    pub current: Option<ProofKey>,
    pub old: Option<ProofKey>,
}

/// The bytes the editor signs: the length-prefixed token, the length-prefixed upper-cased request URL (as the editor called it, with
/// its query), and the 8-byte time in ticks (also length-prefixed).
pub fn proof_message(token: &str, url: &str, ticks: u64) -> Vec<u8> {
    let url = url.to_uppercase();
    let mut m = Vec::with_capacity(token.len() + url.len() + 16);
    m.extend_from_slice(&(token.len() as u32).to_be_bytes());
    m.extend_from_slice(token.as_bytes());
    m.extend_from_slice(&(url.len() as u32).to_be_bytes());
    m.extend_from_slice(url.as_bytes());
    m.extend_from_slice(&8_u32.to_be_bytes());
    m.extend_from_slice(&ticks.to_be_bytes());
    m
}

/// The protocol's rule: valid when `proof` verifies with the current key, or with the old key, or when `proof_old` verifies with
/// the current key (the editor rotated its key between the discovery and the call). The time must be within 20 minutes of `now`.
pub fn verify_proof(
    keys: &ProofKeys,
    (token, url): (&str, &str),
    ticks: u64,
    (proof, proof_old): (&str, Option<&str>),
    now: i64,
) -> bool {
    let secs = i128::from(ticks) / 10_000_000 - TICKS_AT_EPOCH / 10_000_000;
    if (secs - i128::from(now)).abs() > i128::from(PROOF_WINDOW_SECS) {
        return false;
    }
    let msg = proof_message(token, url, ticks);
    let cur = |sig: &str| keys.current.as_ref().is_some_and(|k| k.verifies(&msg, sig));
    cur(proof)
        || keys.old.as_ref().is_some_and(|k| k.verifies(&msg, proof))
        || proof_old.is_some_and(cur)
}

#[derive(Debug, Default)]
pub struct Discovery {
    /// (extension, action) -> the editor's URL for it, without the `<...>` placeholders.
    actions: HashMap<(String, String), String>,
    pub proof: ProofKeys,
}

fn mime_ext(m: &str) -> Option<&'static str> {
    Some(match m {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document" => "docx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" => "xlsx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation" => "pptx",
        "application/vnd.oasis.opendocument.text" => "odt",
        "application/vnd.oasis.opendocument.spreadsheet" => "ods",
        "application/vnd.oasis.opendocument.presentation" => "odp",
        "text/csv" => "csv",
        "text/plain" => "txt",
        _ => return None,
    })
}

/// The URL as the editor lists it, with the `<ui=UI_LLCC&>` style placeholders taken out.
fn strip_placeholders(u: &str) -> String {
    let mut out = String::with_capacity(u.len());
    let mut skip = false;
    for c in u.chars() {
        match c {
            '<' => skip = true,
            '>' => skip = false,
            _ if !skip => out.push(c),
            _ => {}
        }
    }
    out
}

impl Discovery {
    /// Reads the editor's discovery document (`wopi-discovery`): its actions per extension (or per media type) and its proof keys.
    pub fn parse(xml: &[u8]) -> Result<Discovery, String> {
        use base64::Engine;
        let root = xmltree::Element::parse(xml).map_err(|_| "the discovery is not XML")?;
        if root.name != "wopi-discovery" {
            return Err("the discovery is not a wopi-discovery document".into());
        }
        let b64 = |e: &xmltree::Element, k: &str| {
            e.attributes.get(k).and_then(|v| {
                base64::engine::general_purpose::STANDARD
                    .decode(v.trim())
                    .ok()
            })
        };
        let mut d = Discovery::default();
        for zone in root.children.iter().filter_map(|c| c.as_element()) {
            if zone.name == "proof-key" {
                d.proof.current = b64(zone, "modulus")
                    .zip(b64(zone, "exponent"))
                    .and_then(|(n, e)| ProofKey::new(&n, &e));
                d.proof.old = b64(zone, "oldmodulus")
                    .zip(b64(zone, "oldexponent"))
                    .and_then(|(n, e)| ProofKey::new(&n, &e));
                continue;
            }
            if zone.name != "net-zone" {
                continue;
            }
            for app in zone.children.iter().filter_map(|c| c.as_element()) {
                let app_ext = app.attributes.get("name").and_then(|n| mime_ext(n));
                for a in app.children.iter().filter_map(|c| c.as_element()) {
                    let (Some(name), Some(src)) =
                        (a.attributes.get("name"), a.attributes.get("urlsrc"))
                    else {
                        continue;
                    };
                    let ext = a
                        .attributes
                        .get("ext")
                        .map(|e| e.to_ascii_lowercase())
                        .filter(|e| !e.is_empty())
                        .or_else(|| app_ext.map(str::to_owned));
                    if let Some(ext) = ext {
                        d.actions
                            .entry((ext, name.to_ascii_lowercase()))
                            .or_insert_with(|| strip_placeholders(src));
                    }
                }
            }
        }
        if d.actions.is_empty() {
            return Err("the discovery lists no action".into());
        }
        Ok(d)
    }

    /// The editor's URL to open a file of this extension: `edit`, or `view` for a read-only token (falling back to `edit`, which the
    /// token's read-only flag turns into a viewer).
    pub fn action(&self, ext: &str, edit: bool) -> Option<&str> {
        let get = |n: &str| {
            self.actions
                .get(&(ext.to_owned(), n.to_owned()))
                .map(String::as_str)
        };
        if edit {
            get("edit")
        } else {
            get("view").or_else(|| get("edit"))
        }
    }
}

/// The browser-facing form of a discovery URL: its origin replaced by `browser`, when one is configured.
pub fn rebase(url: &str, browser: Option<&str>) -> String {
    let Some(b) = browser else {
        return url.to_owned();
    };
    let after = url.find("://").map_or(0, |i| i + 3);
    let path_at = url[after..].find('/').map_or(url.len(), |i| after + i);
    format!("{}{}", b.trim_end_matches('/'), &url[path_at..])
}

/// The editor's document URL with the file (`WOPISrc`) and the token appended. `ttl_ms` is an absolute time in milliseconds since the epoch.
pub fn document_url(action: &str, wopi_src: &str, token: &str, ttl_ms: i64) -> String {
    use percent_encoding::{NON_ALPHANUMERIC, utf8_percent_encode};
    let sep = if !action.contains('?') {
        "?"
    } else if action.ends_with('?') || action.ends_with('&') {
        ""
    } else {
        "&"
    };
    format!(
        "{action}{sep}WOPISrc={}&access_token={token}&access_token_ttl={ttl_ms}",
        utf8_percent_encode(wopi_src, NON_ALPHANUMERIC)
    )
}

struct DiscState {
    disc: Option<(Arc<Discovery>, Instant)>,
    last_try: Option<Instant>,
}

/// The state of the host: sessions, locks, and the cached discovery.
pub struct Wopi {
    pub cfg: Arc<WopiConfig>,
    pub tokens: Tokens,
    pub locks: Locks,
    /// Office PDF previews: files that failed lately and the conversion slots (`preview/office_pdf.rs`).
    pub pdf: crate::preview::office_pdf::State,
    disc: Arc<Mutex<DiscState>>,
}

impl Wopi {
    pub fn new(cfg: WopiConfig) -> Wopi {
        let secs = cfg.lock_secs;
        Wopi {
            cfg: Arc::new(cfg),
            tokens: Tokens::new(),
            locks: Locks::new(secs),
            pdf: crate::preview::office_pdf::State::new(),
            disc: Arc::new(Mutex::new(DiscState {
                disc: None,
                last_try: None,
            })),
        }
    }

    /// The discovery, from the cache while it is fresh. `force` (a proof that did not verify) fetches again, but not more often than
    /// every 30 seconds. Blocking.
    fn discovery_blocking(
        cfg: &WopiConfig,
        st: &Mutex<DiscState>,
        force: bool,
    ) -> Result<Arc<Discovery>, String> {
        let ttl = Duration::from_secs(cfg.discovery_ttl);
        let stale = {
            let g = st.lock().map_err(|_| "discovery state")?;
            if let Some((d, at)) = &g.disc {
                let recent = g
                    .last_try
                    .is_some_and(|t| t.elapsed() < Duration::from_secs(30));
                if (!force && at.elapsed() < ttl) || (force && recent) {
                    return Ok(d.clone());
                }
            }
            g.disc.clone()
        };
        if let Ok(mut g) = st.lock() {
            g.last_try = Some(Instant::now());
        }
        let fetched = eri_files_core::httpc::request(
            "GET",
            &format!("{}/hosting/discovery", cfg.editor_url),
            &[("Accept", "text/xml")],
            &[],
            Duration::from_secs(5),
            2 * 1024 * 1024,
        )
        .and_then(|r| {
            if r.status == 200 {
                Discovery::parse(&r.body)
            } else {
                Err(format!("the editor answered {}", r.status))
            }
        });
        match fetched {
            Ok(d) => {
                let d = Arc::new(d);
                if let Ok(mut g) = st.lock() {
                    g.disc = Some((d.clone(), Instant::now()));
                }
                Ok(d)
            }
            // a refresh forced by a failed proof may fall back to the keys already known (a proof must still verify with them)
            Err(_) if force && stale.is_some() => Ok(stale.map(|(d, _)| d).unwrap_or_default()),
            Err(e) => Err(e),
        }
    }

    pub async fn discovery(&self, force: bool) -> Result<Arc<Discovery>, String> {
        let (cfg, st) = (self.cfg.clone(), self.disc.clone());
        tokio::task::spawn_blocking(move || Self::discovery_blocking(&cfg, &st, force))
            .await
            .map_err(|_| "discovery task".to_owned())?
    }
}

// ---- time -------------------------------------------------------------------------------------------

/// `2026-12-28T10:04:02.123456Z`: the file's time as the editors compare it.
pub fn iso_utc(ns: i64) -> String {
    let secs = ns.div_euclid(1_000_000_000);
    let micros = ns.rem_euclid(1_000_000_000) / 1000;
    let (y, m, d) = civil_from_days(secs.div_euclid(86_400));
    let t = secs.rem_euclid(86_400);
    format!(
        "{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}.{micros:06}Z",
        t / 3600,
        (t / 60) % 60,
        t % 60
    )
}

fn ext_of(name: &str) -> Option<String> {
    let (stem, ext) = name.rsplit_once('.')?;
    let ext = ext.to_ascii_lowercase();
    (!stem.is_empty() && EXTS.contains(&ext.as_str())).then_some(ext)
}

/// The zip-based formats must still start like a zip when the editor saves: a corrupt save is refused, not committed.
fn content_plausible(ext: &str, head: &[u8]) -> bool {
    match ext {
        "docx" | "xlsx" | "pptx" | "odt" | "ods" | "odp" => head.starts_with(b"PK\x03\x04"),
        // plain text: no NUL byte in the first bytes
        _ => !head.contains(&0),
    }
}

// ---- the routes -------------------------------------------------------------------------------------

pub fn routes() -> axum::Router<Arc<App>> {
    axum::Router::new()
        .route("/v1/files/me", get(me))
        .route(
            "/v1/files/{space}/items/{uid}/edit-session",
            post(edit_session),
        )
        .route("/v1/files/{space}/office/new", post(office_new))
        .route("/wopi/files/{id}", get(check_file_info).post(wopi_lock_ops))
        .route("/wopi/files/{id}/contents", get(get_file).post(put_file))
        .route("/wopi/files/{id}/preview-source", get(preview_source))
}

fn not_found() -> ApiErr {
    err(StatusCode::NOT_FOUND, "not_found", "not found")
}

fn wopi_of(app: &App) -> Result<&Wopi, ApiErr> {
    app.wopi.as_ref().ok_or_else(not_found)
}

/// Whether the apps may offer "edit" for office files: from the configuration only (no call to the editor).
pub fn edit_office(app: &App) -> bool {
    app.wopi.is_some()
}

async fn me(State(app): A, axum::Extension(pr): Pr) -> R {
    Ok(Json(json!({
        "user": pr.subject,
        "admin": pr.admin,
        "capabilities": {"edit_office": edit_office(&app)},
    }))
    .into_response())
}

/// A WOPI answer carries no JSON error body: the status says it.
fn plain(e: ApiErr) -> Response {
    (e.0, e.2).into_response()
}

async fn edit_session(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid)): Path<(String, String)>,
    body: axum::body::Bytes,
) -> R {
    let w = wopi_of(&app)?;
    if pr.filer.is_some() {
        return Err(err(
            StatusCode::FORBIDDEN,
            "forbidden",
            "a delegated session does not edit documents",
        ));
    }
    let b: Value = if body.is_empty() {
        Value::Null
    } else {
        serde_json::from_slice(&body).map_err(|_| {
            err(
                StatusCode::BAD_REQUEST,
                "bad_request",
                "expected {\"mode\":\"edit\"|\"view\"}",
            )
        })?
    };
    let edit = match b["mode"].as_str() {
        None | Some("edit") => true,
        Some("view") => false,
        Some(_) => {
            return Err(err(
                StatusCode::BAD_REQUEST,
                "bad_request",
                "mode is edit or view",
            ));
        }
    };
    let sc = scope_for(&app, &pr, &space)?;
    let u = uid_of(&uid).ok_or_else(not_found)?;
    let (cfg, st) = (w.cfg.clone(), app.store.clone());
    let sp_id = sc.sp.id;
    let (m, ext) = tokio::task::spawn_blocking(move || -> Result<(Meta, String), ApiErr> {
        let s = &st;
        let m = s
            .get_uid(&u)
            .map_err(|e| from_core(e, s))?
            .filter(|m| m.space == sc.sp.id && !m.is_dir)
            .ok_or_else(not_found)?;
        sc.item_ok(s, &m, false)?;
        if edit {
            sc.write_gate()?;
            sc.item_ok(s, &m, true)?;
            let rel = s.path_of(m.id).map_err(|e| from_core(e, s))?;
            sc.reserved_ok(&rel)?;
        }
        let ext = ext_of(&m.name).ok_or_else(|| {
            err(
                StatusCode::UNSUPPORTED_MEDIA_TYPE,
                "unsupported_type",
                "this kind of file is not opened in the editor",
            )
        })?;
        if m.size > cfg.max_bytes {
            return Err(err(
                StatusCode::PAYLOAD_TOO_LARGE,
                "too_large",
                "the file is too big for the editor",
            ));
        }
        if cfg.deny_nobrain && s.is_nobrain(&m).unwrap_or(true) {
            return Err(err(
                StatusCode::FORBIDDEN,
                "forbidden",
                "the policy of this place keeps the content out of the editor",
            ));
        }
        Ok((m, ext))
    })
    .await
    .map_err(|_| {
        err(
            StatusCode::INTERNAL_SERVER_ERROR,
            "internal",
            "internal error",
        )
    })??;
    let disc = w.discovery(false).await.map_err(|_| {
        err(
            StatusCode::SERVICE_UNAVAILABLE,
            "editor_unavailable",
            "the document editor does not answer; try again later",
        )
    })?;
    let action = disc.action(&ext, edit).ok_or_else(|| {
        err(
            StatusCode::UNSUPPORTED_MEDIA_TYPE,
            "unsupported_type",
            "the editor does not open this kind of file",
        )
    })?;
    let now = now_secs();
    let exp = now + w.cfg.token_ttl;
    let tok = w
        .tokens
        .mint(
            Session {
                pr: pr.clone(),
                space: space.clone(),
                uid: u,
                write: edit,
                exp,
            },
            now,
        )
        .ok_or_else(|| {
            err(
                StatusCode::TOO_MANY_REQUESTS,
                "busy",
                "too many open editor sessions",
            )
        })?;
    // ids only: the person's scope, the numeric space and the file id; never a name or a path
    let (st, subject, fid) = (app.store.clone(), pr.subject.clone(), m.uid_string());
    let detail = format!("space={sp_id} mode={}", if edit { "edit" } else { "view" });
    let _ = tokio::task::spawn_blocking(move || {
        st.share_audit_add(&format!("wopi:{fid}"), &subject, "edit_session", &detail)
    })
    .await;
    eri_obs::tracing::info!(
        event = "wopi_edit_session",
        space = sp_id,
        edit,
        "editor session opened"
    );
    let wopi_src = format!("{}/wopi/files/{}", w.cfg.public_url, uuid_str(&u));
    let ttl_ms = exp.saturating_mul(1000);
    let base = rebase(action, w.cfg.editor_browser_url.as_deref());
    let url = document_url(&base, &wopi_src, &tok, ttl_ms);
    Ok(Json(json!({
        "editor_url": url,
        "expires_at": exp,
        "access_token": tok,
        "access_token_ttl": ttl_ms,
        "wopi_src": wopi_src,
        "mode": if edit { "edit" } else { "view" },
        // for an app that posts the token in a form (keeps it out of the editor's access log)
        "form": {"action": document_url(&base, &wopi_src, "", 0).split("&access_token=").next().unwrap_or_default(),
                 "method": "POST", "fields": {"access_token": tok, "access_token_ttl": ttl_ms}},
    }))
    .into_response())
}

// ---- new blank document -----------------------------------------------------------------------------

async fn office_new(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Json(b): Json<Value>,
) -> R {
    wopi_of(&app)?;
    let bad = |m: &str| err(StatusCode::BAD_REQUEST, "bad_request", m);
    if pr.filer.is_some() {
        return Err(err(
            StatusCode::FORBIDDEN,
            "forbidden",
            "not for a delegated session",
        ));
    }
    let name = b["name"]
        .as_str()
        .ok_or_else(|| bad("name is required"))?
        .trim()
        .to_owned();
    let ext = name
        .rsplit_once('.')
        .map(|(_, e)| e.to_ascii_lowercase())
        .ok_or_else(|| bad("the name needs an extension: .docx, .xlsx or .pptx"))?;
    let bytes = crate::office_new::blank(&ext)
        .ok_or_else(|| bad("only .docx, .xlsx and .pptx can be created"))?;
    if !eri_files_core::model::valid_name(&name) || name.starts_with('.') {
        return Err(err(StatusCode::BAD_REQUEST, "invalid_name", "invalid name"));
    }
    let parent = b["parent"].as_str().and_then(uid_of);
    if b["parent"].as_str().is_some() && parent.is_none() {
        return Err(not_found());
    }
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let sp = sc.sp.clone();
    let st = app.store.clone();
    let actor = Actor::new(&format!("wopi:{}", pr.subject));
    let m = tokio::task::spawn_blocking(move || -> Result<Value, ApiErr> {
        let s = &st;
        let parent_meta = match parent {
            Some(u) => s.get_uid(&u).map_err(|e| from_core(e, s))?,
            None => s.get(sp.root_item).map_err(|e| from_core(e, s))?,
        }
        .filter(|m| m.space == sp.id && m.is_dir)
        .ok_or_else(not_found)?;
        sc.container_ok(s, &parent_meta)?;
        let mut rel = s.path_of(parent_meta.id).map_err(|e| from_core(e, s))?;
        rel.push(name);
        sc.reserved_ok(&rel)?;
        let staged = s.stage_path(&sp);
        std::fs::write(&staged, &bytes)
            .map_err(|_| err(StatusCode::INSUFFICIENT_STORAGE, "no_space", "write failed"))?;
        let base = Base::IfNoneMatch;
        let mut o = Put::new(&base, &actor);
        o.expected_size = Some(bytes.len() as u64);
        s.commit_put(&sp, &rel, &staged, &o)
            .map_err(|e| match sc.err(e, s) {
                ApiErr(StatusCode::PRECONDITION_FAILED, ..) => err(
                    StatusCode::CONFLICT,
                    "name_exists",
                    "a file with this name already exists here",
                ),
                other => other,
            })
            .map(|m| sc.out(s, &m))
    })
    .await
    .map_err(|_| {
        err(
            StatusCode::INTERNAL_SERVER_ERROR,
            "internal",
            "internal error",
        )
    })??;
    Ok((StatusCode::CREATED, Json(m)).into_response())
}

// ---- the WOPI endpoints -----------------------------------------------------------------------------

fn hdr(r: &mut Response, k: &'static str, v: &str) {
    if let Ok(v) = HeaderValue::from_str(v) {
        r.headers_mut().insert(HeaderName::from_static(k), v);
    }
}

/// What the gate needs of a request, copied out so no borrow of the (not `Sync`) request body lives across an await.
struct Call {
    peer: Option<SocketAddr>,
    token: Option<String>,
    headers: HeaderMap,
    /// The path and query exactly as the editor sent them.
    pq: String,
}

impl Call {
    fn of(req: &Request) -> Call {
        let token = req
            .uri()
            .query()
            .and_then(|q| {
                q.split('&')
                    .find_map(|kv| kv.strip_prefix("access_token="))
                    .and_then(|v| {
                        percent_encoding::percent_decode_str(v)
                            .decode_utf8()
                            .ok()
                            .map(|c| c.into_owned())
                    })
            })
            .or_else(|| {
                req.headers()
                    .get(header::AUTHORIZATION)
                    .and_then(|v| v.to_str().ok())
                    .and_then(|v| v.strip_prefix("Bearer "))
                    .map(str::to_owned)
            });
        Call {
            peer: req
                .extensions()
                .get::<ConnectInfo<SocketAddr>>()
                .map(|c| c.0),
            token,
            headers: req.headers().clone(),
            pq: req
                .uri()
                .path_and_query()
                .map_or_else(String::new, |p| p.as_str().to_owned()),
        }
    }
}

fn h<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> {
    headers.get(name).and_then(|v| v.to_str().ok())
}

/// Everything every WOPI call must pass before a handler looks at the file: the feature flag (404), the peer, the throttle, the token,
/// the proof, and the binding of the token to the file in the URL.
async fn gate(
    app: &Arc<App>,
    req: &Call,
    id: &str,
    proof: bool,
) -> Result<(Session, [u8; 16]), Response> {
    let w = app.wopi.as_ref().ok_or_else(|| plain(not_found()))?;
    let peer = req.peer;
    if !w.cfg.allowed_peers.is_empty() {
        let ok = peer.is_some_and(|p| w.cfg.allowed_peers.iter().any(|c| c.contains(p.ip())));
        if !ok {
            return Err((StatusCode::FORBIDDEN, "peer not allowed").into_response());
        }
    }
    let key = peer.map_or_else(|| "?".to_owned(), |p| p.ip().to_string());
    if app.auth.failures.tripped(&key) {
        let mut r = (StatusCode::TOO_MANY_REQUESTS, "too many invalid requests").into_response();
        hdr(&mut r, "retry-after", "30");
        return Err(r);
    }
    let deny = |app: &Arc<App>| {
        app.auth.failures.note(&key);
        (StatusCode::UNAUTHORIZED, "invalid access token").into_response()
    };
    let Some(tok) = req.token.clone() else {
        return Err(deny(app));
    };
    let now = now_secs();
    let Some(s) = w.tokens.resolve(&tok, now) else {
        return Err(deny(app));
    };
    let uid = uid_of(id).filter(|u| *u == s.uid);
    let Some(uid) = uid else {
        return Err(deny(app));
    };
    if proof && w.cfg.require_proof {
        let ticks = h(&req.headers, "x-wopi-timestamp").and_then(|t| t.trim().parse::<u64>().ok());
        let proof = h(&req.headers, "x-wopi-proof");
        let old = h(&req.headers, "x-wopi-proofold");
        let (Some(ticks), Some(proof)) = (ticks, proof) else {
            return Err(deny(app));
        };
        // the URL the editor signed: its WOPISrc base (our configuration) and the path and query exactly as it sent them
        let url = format!("{}{}", w.cfg.public_url, req.pq);
        let mut ok = false;
        for force in [false, true] {
            let Ok(d) = w.discovery(force).await else {
                break;
            };
            if verify_proof(&d.proof, (&tok, &url), ticks, (proof, old), now) {
                ok = true;
                break;
            }
        }
        if !ok {
            return Err(deny(app));
        }
    }
    Ok((s, uid))
}

struct Loaded {
    sc: Scope,
    m: Meta,
    path: std::path::PathBuf,
}

/// The file and the person's rights NOW. A read needs read; a write needs the token's edit mode AND write.
async fn load(app: &Arc<App>, s: &Session, write: bool) -> Result<Loaded, Response> {
    if write && !s.write {
        return Err((StatusCode::FORBIDDEN, "this token is read-only").into_response());
    }
    let (a, s2) = (app.clone(), s.clone());
    tokio::task::spawn_blocking(move || -> Result<Loaded, ApiErr> {
        let sc = scope_for(&a, &s2.pr, &s2.space)?;
        let st = &a.store;
        let m = st
            .get_uid(&s2.uid)
            .map_err(|e| from_core(e, st))?
            .filter(|m| m.space == sc.sp.id && !m.is_dir)
            .ok_or_else(not_found)?;
        sc.item_ok(st, &m, false)?;
        let rel = st.path_of(m.id).map_err(|e| from_core(e, st))?;
        if write {
            sc.write_gate()?;
            sc.item_ok(st, &m, true)?;
            sc.reserved_ok(&rel)?;
        }
        let path = st
            .phys(&sc.sp, &rel)
            .ok_or_else(|| err(StatusCode::BAD_REQUEST, "invalid_name", "bad path"))?;
        Ok(Loaded { sc, m, path })
    })
    .await
    .map_err(|_| (StatusCode::INTERNAL_SERVER_ERROR, "internal").into_response())?
    .map_err(plain)
}

async fn check_file_info(State(app): A, Path(id): Path<String>, req: Request) -> Response {
    let req = Call::of(&req);
    let (s, _) = match gate(&app, &req, &id, true).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let l = match load(&app, &s, false).await {
        Ok(l) => l,
        Err(r) => return r,
    };
    let Some(w) = app.wopi.as_ref() else {
        return plain(not_found());
    };
    // the person may write when the token says edit AND the store says write, right now
    let st = app.store.clone();
    let (sc, m2) = (l.sc.clone(), l.m.clone());
    let can_write = s.write
        && tokio::task::spawn_blocking(move || {
            sc.write_gate().is_ok() && sc.item_ok(&st, &m2, true).is_ok()
        })
        .await
        .unwrap_or(false);
    let name = app
        .cfg
        .share_sharer_label(&s.pr.subject)
        .unwrap_or_else(|| s.pr.subject.clone());
    let mut j = json!({
        "BaseFileName": l.m.name,
        "OwnerId": l.sc.sp.scope,
        "Size": l.m.size,
        "UserId": s.pr.subject,
        "UserFriendlyName": name,
        "Version": l.m.etag(),
        "LastModifiedTime": iso_utc(l.m.mtime_ns),
        "SupportsUpdate": true,
        "SupportsLocks": true,
        "SupportsGetLock": true,
        "SupportsExtendedLockLength": false,
        "SupportsRename": false,
        "SupportsDeleteFile": false,
        "UserCanWrite": can_write,
        "ReadOnly": !can_write,
        "UserCanNotWriteRelative": true,
        "UserCanRename": false,
        "IsAnonymousUser": false,
        "DisablePrint": false,
        "HideSaveOption": false,
    });
    if let Some(o) = &w.cfg.app_origin {
        j["PostMessageOrigin"] = json!(o);
    }
    let mut r = Json(j).into_response();
    hdr(&mut r, "x-wopi-itemversion", &l.m.etag());
    r
}

async fn get_file(State(app): A, Path(id): Path<String>, req: Request) -> Response {
    let req = Call::of(&req);
    let (s, _) = match gate(&app, &req, &id, true).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let l = match load(&app, &s, false).await {
        Ok(l) => l,
        Err(r) => return r,
    };
    let etag = l.m.etag();
    match serve_file(
        l.sc.sp.root.clone(),
        l.path,
        l.m.size,
        &etag,
        &req.headers,
        &l.m.name,
    )
    .await
    {
        Ok(mut r) => {
            hdr(&mut r, "x-wopi-itemversion", &etag);
            r
        }
        Err(e) => plain(e),
    }
}

/// The file for the editor's CONVERTER (office PDF preview): the editor fetches it by URL and signs nothing, so the proof is not asked;
/// the peer list, the throttle and the short-lived read-only token bound to person, space and file still are. Read only, no lock.
async fn preview_source(State(app): A, Path(id): Path<String>, req: Request) -> Response {
    let req = Call::of(&req);
    let (s, _) = match gate(&app, &req, &id, false).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    if s.write || !app.wopi.as_ref().is_some_and(|w| w.cfg.preview) {
        return plain(not_found());
    }
    let l = match load(&app, &s, false).await {
        Ok(l) => l,
        Err(r) => return r,
    };
    let etag = l.m.etag();
    match serve_file(
        l.sc.sp.root.clone(),
        l.path,
        l.m.size,
        &etag,
        &req.headers,
        &l.m.name,
    )
    .await
    {
        Ok(r) => r,
        Err(e) => plain(e),
    }
}

fn conflict(current: &str, reason: &str, body: Option<Value>) -> Response {
    let mut r = match body {
        Some(b) => (StatusCode::CONFLICT, Json(b)).into_response(),
        None => StatusCode::CONFLICT.into_response(),
    };
    hdr(&mut r, "x-wopi-lock", current);
    hdr(&mut r, "x-wopi-lockfailurereason", reason);
    r
}

async fn wopi_lock_ops(State(app): A, Path(id): Path<String>, req: Request) -> Response {
    let req = Call::of(&req);
    let (s, uid) = match gate(&app, &req, &id, true).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let Some(w) = app.wopi.as_ref() else {
        return plain(not_found());
    };
    let o = h(&req.headers, "x-wopi-override")
        .unwrap_or("")
        .to_ascii_uppercase();
    let lock = h(&req.headers, "x-wopi-lock").unwrap_or("").to_owned();
    let old = h(&req.headers, "x-wopi-oldlock").unwrap_or("").to_owned();
    let op = match o.as_str() {
        "GET_LOCK" => LockOp::Get,
        "LOCK" if !old.is_empty() => LockOp::Relock {
            old: &old,
            new: &lock,
        },
        "UNLOCK_AND_RELOCK" => LockOp::Relock {
            old: &old,
            new: &lock,
        },
        "LOCK" => LockOp::Lock(&lock),
        "UNLOCK" => LockOp::Unlock(&lock),
        "REFRESH_LOCK" => LockOp::Refresh(&lock),
        // PutRelativeFile, RenameFile, DeleteFile, user info, share URLs: not offered (CheckFileInfo says so)
        _ => return StatusCode::NOT_IMPLEMENTED.into_response(),
    };
    let needs_lock_id = !matches!(op, LockOp::Get);
    if needs_lock_id
        && (lock.is_empty()
            || lock.len() > MAX_LOCK_ID
            || (o == "UNLOCK_AND_RELOCK" && old.is_empty()))
    {
        return (StatusCode::BAD_REQUEST, "bad lock id").into_response();
    }
    // reading the lock is for any token; taking, refreshing or releasing it is for an edit token, on a file the person may still write
    let l = match load(&app, &s, !matches!(op, LockOp::Get)).await {
        Ok(l) => l,
        Err(r) => return r,
    };
    match w.locks.apply(&uid, &op, now_secs()) {
        LockOut::Ok(cur) => {
            let mut r = StatusCode::OK.into_response();
            hdr(&mut r, "x-wopi-itemversion", &l.m.etag());
            if matches!(op, LockOp::Get) {
                hdr(&mut r, "x-wopi-lock", &cur);
            }
            r
        }
        LockOut::Conflict(cur) => conflict(&cur, "lock mismatch", None),
    }
}

async fn put_file(State(app): A, Path(id): Path<String>, req: Request) -> Response {
    let call = Call::of(&req);
    let body = req.into_body();
    let (s, uid) = match gate(&app, &call, &id, true).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let Some(w) = app.wopi.as_ref() else {
        return plain(not_found());
    };
    if let Some(o) = h(&call.headers, "x-wopi-override")
        && !o.eq_ignore_ascii_case("PUT")
    {
        return StatusCode::NOT_IMPLEMENTED.into_response();
    }
    let l = match load(&app, &s, true).await {
        Ok(l) => l,
        Err(r) => return r,
    };
    let max = w.cfg.max_bytes.min(app.cfg.max_upload);
    let declared = h(&call.headers, "content-length").and_then(|v| v.parse::<u64>().ok());
    if declared.is_some_and(|n| n > max) {
        return (StatusCode::PAYLOAD_TOO_LARGE, "too large").into_response();
    }
    let sent_lock = h(&call.headers, "x-wopi-lock").map(str::to_owned);
    let stamp = h(&call.headers, "x-cool-wopi-timestamp")
        .or_else(|| h(&call.headers, "x-lool-wopi-timestamp"))
        .map(str::to_owned);
    let mine = iso_utc(l.m.mtime_ns);
    let cur = w.locks.current(&uid, now_secs());
    let stale_stamp = stamp.as_deref().is_some_and(|t| t != mine);
    match &cur {
        Some(c) if sent_lock.as_deref() != Some(c.as_str()) => {
            return conflict(c, "lock mismatch", None);
        }
        // no lock: the protocol refuses a save over a non-empty file; a client that sends the file's own timestamp (not a lock) may
        None if l.m.size > 0 && stamp.is_none() => {
            return conflict("", "file is not locked", None);
        }
        _ => {}
    }
    if stale_stamp {
        let c = cur.unwrap_or_default();
        return conflict(
            &c,
            "changed since it was opened",
            Some(json!({"COOLStatusCode": 1010})),
        );
    }
    let ext = ext_of(&l.m.name).unwrap_or_default();
    let staged = match stage_body_for(&app, &l.sc, body, max).await {
        Ok(p) => p,
        Err(e) => return plain(e),
    };
    // a save that is not the kind of file it replaces is refused before it becomes the newest version
    let head = {
        use std::io::Read;
        let mut b = [0_u8; 8];
        let n = std::fs::File::open(&staged)
            .and_then(|mut f| f.read(&mut b))
            .unwrap_or(0);
        b[..n].to_vec()
    };
    if !content_plausible(&ext, &head) {
        let _ = std::fs::remove_file(&staged);
        return (
            StatusCode::BAD_REQUEST,
            "the content is not a valid document of this kind",
        )
            .into_response();
    }
    let (a, sp, actor, rev) = (
        app.clone(),
        l.sc.sp.clone(),
        Actor::new(&format!("wopi:{}", s.pr.subject)),
        l.m.content_rev,
    );
    let rel = {
        let (st, mid) = (app.store.clone(), l.m.id);
        match tokio::task::spawn_blocking(move || st.path_of(mid)).await {
            Ok(Ok(r)) => r,
            _ => {
                let _ = std::fs::remove_file(&staged);
                return (StatusCode::INTERNAL_SERVER_ERROR, "internal").into_response();
            }
        }
    };
    let sc = l.sc.clone();
    let res = tokio::task::spawn_blocking(move || {
        // the version the editor was shown is the one that is replaced: a rename or a newer save in between is a conflict
        let base = Base::Revs {
            content: Some(rev),
            place: None,
            item: Some(uid),
        };
        let o = Put::new(&base, &actor);
        a.store
            .commit_put(&sp, &rel, &staged, &o)
            .map_err(|e| sc.err(e, &a.store))
    })
    .await;
    match res {
        Ok(Ok(m)) => {
            let mut r = Json(json!({"LastModifiedTime": iso_utc(m.mtime_ns)})).into_response();
            hdr(&mut r, "x-wopi-itemversion", &m.etag());
            r
        }
        Ok(Err(e)) if e.0 == StatusCode::PRECONDITION_FAILED || e.0 == StatusCode::CONFLICT => {
            let c = w.locks.current(&uid, now_secs()).unwrap_or_default();
            conflict(
                &c,
                "changed since it was opened",
                Some(json!({"COOLStatusCode": 1010})),
            )
        }
        Ok(Err(e)) => plain(e),
        Err(_) => (StatusCode::INTERNAL_SERVER_ERROR, "internal").into_response(),
    }
}

/// Stage a request body the way the content PUT does: quota and free space are checked before a byte is read.
async fn stage_body_for(
    app: &Arc<App>,
    sc: &Scope,
    body: Body,
    max: u64,
) -> Result<std::path::PathBuf, ApiErr> {
    let (st, sp) = (app.store.clone(), sc.sp.clone());
    let headroom = tokio::task::spawn_blocking(move || -> eri_files_core::Result<u64> {
        let (ps, pv) = crate::uploads::pending(&st, &sp, None);
        st.upload_headroom(&sp, 0, ps, pv)
    })
    .await
    .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "quota"))?
    .map_err(|e| sc.scrub(from_core(e, &app.store), &app.store))?;
    stage_body(app, &sc.sp, body, max, headroom).await
}

#[cfg(test)]
mod tests {
    use super::*;
    use ring::rand::SystemRandom;
    use ring::signature::{RSA_PKCS1_SHA256, RsaKeyPair};

    const KEY: &str = include_str!("../tests/wopi_test_key.b64");

    fn signer() -> (RsaKeyPair, ProofKey) {
        use base64::Engine;
        let der = base64::engine::general_purpose::STANDARD
            .decode(KEY.trim())
            .unwrap();
        let kp = RsaKeyPair::from_der(&der).unwrap();
        let c = ring::rsa::PublicKeyComponents::<Vec<u8>>::from(kp.public());
        let pk = ProofKey::new(&c.n, &c.e).unwrap();
        (kp, pk)
    }

    fn sign(kp: &RsaKeyPair, msg: &[u8]) -> String {
        use base64::Engine;
        let mut sig = vec![0_u8; kp.public().modulus_len()];
        kp.sign(&RSA_PKCS1_SHA256, &SystemRandom::new(), msg, &mut sig)
            .unwrap();
        base64::engine::general_purpose::STANDARD.encode(sig)
    }

    fn ticks(now: i64) -> u64 {
        ((i128::from(now) * 10_000_000) + TICKS_AT_EPOCH) as u64
    }

    fn session(exp: i64) -> Session {
        Session {
            pr: Arc::new(Principal {
                name: "t".into(),
                subject: "alice".into(),
                readable: vec!["alice".into()],
                writable: vec!["alice".into()],
                admin: false,
                filer: None,
                devices_blocked: false,
                projects_service: false,
            }),
            space: "personal-alice".into(),
            uid: [7; 16],
            write: true,
            exp,
        }
    }

    #[test]
    fn a_token_is_bound_expires_and_cannot_be_tampered_with() {
        let t = Tokens::new();
        let tok = t.mint(session(1000), 0).unwrap();
        assert!(tok.starts_with("wopi_") && tok.len() == 5 + 64);
        let s = t.resolve(&tok, 999).unwrap();
        assert_eq!(
            (s.uid, s.write, s.space.as_str()),
            ([7; 16], true, "personal-alice")
        );
        assert!(t.resolve(&tok, 1000).is_none(), "expired at its second");
        assert!(t.resolve(&tok, 5000).is_none());
        // one character changed, one dropped, one added, the prefix removed, another file's token
        let mut flipped = tok.clone().into_bytes();
        let last = flipped.len() - 1;
        flipped[last] = if flipped[last] == b'0' { b'1' } else { b'0' };
        assert!(t.resolve(&String::from_utf8(flipped).unwrap(), 1).is_none());
        assert!(t.resolve(&tok[..tok.len() - 1], 1).is_none());
        assert!(t.resolve(&format!("{tok}0"), 1).is_none());
        assert!(t.resolve(&tok[5..], 1).is_none());
        assert!(t.resolve("", 1).is_none());
        let other = t.mint(session(1000), 0).unwrap();
        assert_ne!(tok, other, "random per mint");
        t.purge(2000);
        assert!(t.is_empty(), "expired sessions are swept");
    }

    #[test]
    fn the_session_table_is_bounded() {
        let t = Tokens::new();
        for _ in 0..MAX_SESSIONS {
            assert!(t.mint(session(10_000), 0).is_some());
        }
        assert!(
            t.mint(session(10_000), 0).is_none(),
            "full of live sessions"
        );
        assert!(
            t.mint(session(10_000), 20_000).is_some(),
            "room again once they expired"
        );
    }

    #[test]
    fn the_lock_state_machine_follows_the_protocol() {
        let l = Locks::new(1800);
        let u = [1_u8; 16];
        let ok = |s: &str| LockOut::Ok(s.to_owned());
        let busy = |s: &str| LockOut::Conflict(s.to_owned());
        assert_eq!(l.apply(&u, &LockOp::Get, 0), ok(""));
        assert_eq!(
            l.apply(&u, &LockOp::Unlock("a"), 0),
            busy(""),
            "nothing to unlock"
        );
        assert_eq!(l.apply(&u, &LockOp::Refresh("a"), 0), busy(""));
        assert_eq!(l.apply(&u, &LockOp::Lock("a"), 0), ok("a"));
        assert_eq!(
            l.apply(&u, &LockOp::Lock("a"), 10),
            ok("a"),
            "the same id again refreshes"
        );
        assert_eq!(
            l.apply(&u, &LockOp::Lock("b"), 10),
            busy("a"),
            "another id is refused with the holder's"
        );
        assert_eq!(l.apply(&u, &LockOp::Get, 10), ok("a"));
        assert_eq!(l.apply(&u, &LockOp::Unlock("b"), 10), busy("a"));
        assert_eq!(l.apply(&u, &LockOp::Refresh("b"), 10), busy("a"));
        // the lock lives 30 minutes from the last refresh
        assert_eq!(l.apply(&u, &LockOp::Refresh("a"), 1500), ok("a"));
        assert!(l.current(&u, 1500 + 1799).is_some());
        assert!(l.current(&u, 1500 + 1800).is_none(), "expired");
        assert_eq!(
            l.apply(&u, &LockOp::Lock("b"), 1500 + 1800),
            ok("b"),
            "an expired lock is free"
        );
        // unlock and relock
        assert_eq!(
            l.apply(&u, &LockOp::Relock { old: "x", new: "c" }, 4000),
            busy("b")
        );
        assert_eq!(
            l.apply(&u, &LockOp::Relock { old: "b", new: "c" }, 4000),
            ok("c")
        );
        assert_eq!(l.apply(&u, &LockOp::Unlock("c"), 4000), ok(""));
        assert_eq!(l.apply(&u, &LockOp::Get, 4000), ok(""));
        // another file is another lock
        assert_eq!(l.apply(&[2; 16], &LockOp::Lock("z"), 0), ok("z"));
    }

    #[test]
    fn a_proof_made_with_a_generated_key_verifies_and_every_fault_is_refused() {
        let (kp, pk) = signer();
        let keys = ProofKeys {
            current: Some(pk),
            old: None,
        };
        let (tok, url, now) = (
            "wopi_abc",
            "https://files.example.org/wopi/files/x/contents?access_token=wopi_abc",
            1_800_000_000,
        );
        let ts = ticks(now);
        let good = sign(&kp, &proof_message(tok, url, ts));
        assert!(verify_proof(&keys, (tok, url), ts, (&good, None), now));
        // the URL is compared upper-cased: the editor's casing does not matter
        assert!(verify_proof(
            &keys,
            (tok, &url.to_lowercase()),
            ts,
            (&good, None),
            now
        ));
        // another token, another URL, another time, another signature, garbage
        assert!(!verify_proof(
            &keys,
            ("wopi_abd", url),
            ts,
            (&good, None),
            now
        ));
        assert!(!verify_proof(
            &keys,
            (
                tok,
                "https://files.example.org/wopi/files/y/contents?access_token=wopi_abc"
            ),
            ts,
            (&good, None),
            now
        ));
        assert!(!verify_proof(
            &keys,
            (tok, url),
            ts + 10_000_000,
            (&good, None),
            now
        ));
        assert!(!verify_proof(&keys, (tok, url), ts, ("AAAA", None), now));
        assert!(!verify_proof(
            &keys,
            (tok, url),
            ts,
            ("not base64 !!", None),
            now
        ));
        assert!(
            !verify_proof(&ProofKeys::default(), (tok, url), ts, (&good, None), now),
            "no key, no proof"
        );
        // too old or from the future: the signature is right but the window is not
        assert!(!verify_proof(
            &keys,
            (tok, url),
            ts,
            (&good, None),
            now + 21 * 60
        ));
        assert!(!verify_proof(
            &keys,
            (tok, url),
            ts,
            (&good, None),
            now - 21 * 60
        ));
        assert!(verify_proof(
            &keys,
            (tok, url),
            ts,
            (&good, None),
            now + 19 * 60
        ));
        // key rotation: the call is signed by the OLD key, or the new proof is on ProofOld
        let (_, other) = (0, ProofKey::new(&[0xC3; 256], &[1, 0, 1]).unwrap());
        let rotated = ProofKeys {
            current: Some(other.clone()),
            old: keys.current.clone(),
        };
        assert!(
            verify_proof(&rotated, (tok, url), ts, (&good, None), now),
            "signed with the old key"
        );
        let new_current_only = ProofKeys {
            current: keys.current.clone(),
            old: Some(other),
        };
        assert!(
            verify_proof(
                &new_current_only,
                (tok, url),
                ts,
                ("AAAA", Some(&good)),
                now
            ),
            "ProofOld checked with the current key"
        );
    }

    #[test]
    fn discovery_gives_actions_and_proof_keys_in_both_layouts() {
        use base64::Engine;
        let (_, pk) = signer();
        let b = |v: &[u8]| base64::engine::general_purpose::STANDARD.encode(v);
        let xml = format!(
            r#"<wopi-discovery><net-zone name="external-http">
<app name="Word"><action name="view" ext="docx" urlsrc="http://editor.internal/word/view?&lt;ui=UI_LLCC&amp;&gt;&lt;rs=DC_LLCC&amp;&gt;"/><action name="edit" ext="docx" urlsrc="http://editor.internal/word/edit?&lt;ui=UI_LLCC&amp;&gt;"/></app>
<app name="application/vnd.oasis.opendocument.spreadsheet"><action name="edit" ext="" urlsrc="http://editor.internal/cool.html?"/></app>
</net-zone><proof-key value="x" modulus="{}" exponent="{}" oldvalue="y" oldmodulus="{}" oldexponent="{}"/></wopi-discovery>"#,
            b(&pk.n),
            b(&pk.e),
            b(&pk.n),
            b(&pk.e)
        );
        let d = Discovery::parse(xml.as_bytes()).unwrap();
        assert_eq!(
            d.action("docx", true),
            Some("http://editor.internal/word/edit?")
        );
        assert_eq!(
            d.action("docx", false),
            Some("http://editor.internal/word/view?")
        );
        assert_eq!(
            d.action("ods", true),
            Some("http://editor.internal/cool.html?")
        );
        assert_eq!(
            d.action("ods", false),
            Some("http://editor.internal/cool.html?"),
            "no view action: the edit one, read-only by token"
        );
        assert_eq!(d.action("pptx", true), None);
        assert_eq!(d.proof.current, Some(pk.clone()));
        assert_eq!(d.proof.old, Some(pk));
        assert!(Discovery::parse(b"<html/>").is_err());
        assert!(Discovery::parse(b"<wopi-discovery/>").is_err());
        assert!(Discovery::parse(b"nope").is_err());
    }

    #[test]
    fn the_document_url_is_built_from_the_discovery_action() {
        let u = document_url(
            "http://ed/x/edit?",
            "https://f.example.org/wopi/files/ab",
            "wopi_t",
            5,
        );
        assert_eq!(
            u,
            "http://ed/x/edit?WOPISrc=https%3A%2F%2Ff%2Eexample%2Eorg%2Fwopi%2Ffiles%2Fab&access_token=wopi_t&access_token_ttl=5"
        );
        assert!(
            document_url("http://ed/x/cool.html", "s", "t", 1)
                .starts_with("http://ed/x/cool.html?WOPISrc=")
        );
        assert!(
            document_url("http://ed/x?a=b", "s", "t", 1).starts_with("http://ed/x?a=b&WOPISrc=")
        );
        assert_eq!(
            rebase(
                "http://editor.internal:80/word/edit?",
                Some("https://office.example.org/")
            ),
            "https://office.example.org/word/edit?"
        );
        assert_eq!(
            rebase("http://editor.internal/a?x=1", None),
            "http://editor.internal/a?x=1"
        );
    }

    #[test]
    fn the_peer_allow_list_takes_addresses_and_networks() {
        let c = Cidr::parse("192.0.2.0/24").unwrap();
        assert!(c.contains("192.0.2.77".parse().unwrap()));
        assert!(!c.contains("192.0.3.1".parse().unwrap()));
        assert!(
            c.contains("::ffff:192.0.2.5".parse().unwrap()),
            "an IPv4 peer seen as mapped IPv6"
        );
        let one = Cidr::parse("198.51.100.9").unwrap();
        assert!(
            one.contains("198.51.100.9".parse().unwrap())
                && !one.contains("198.51.100.8".parse().unwrap())
        );
        let v6 = Cidr::parse("2001:db8::/32").unwrap();
        assert!(
            v6.contains("2001:db8:1::1".parse().unwrap())
                && !v6.contains("2001:db9::1".parse().unwrap())
        );
        assert!(Cidr::parse("192.0.2.0/33").is_none() && Cidr::parse("nope").is_none());
        assert!(
            Cidr::parse("0.0.0.0/0")
                .unwrap()
                .contains("203.0.113.1".parse().unwrap())
        );
    }

    #[test]
    fn config_is_off_by_default_and_fails_closed_when_half_set() {
        let on = |extra: &[(&str, &str)]| {
            let mut v = vec![
                ("ERI_FILES_WOPI", "1"),
                ("ERI_FILES_WOPI_EDITOR_URL", "http://editor:80/"),
                ("ERI_FILES_WOPI_PUBLIC_URL", "http://eri-files:8795"),
            ];
            v.extend_from_slice(extra);
            WopiConfig::from_source(&v[..])
        };
        assert!(
            WopiConfig::from_source(&[("ERI_FILES_WOPI_EDITOR_URL", "http://e")][..])
                .unwrap()
                .is_none()
        );
        let c = on(&[]).unwrap().unwrap();
        assert_eq!(
            (
                c.editor_url.as_str(),
                c.require_proof,
                c.token_ttl,
                c.lock_secs
            ),
            ("http://editor:80", true, 600, 1800)
        );
        assert!(
            WopiConfig::from_source(&[("ERI_FILES_WOPI", "1")][..]).is_err(),
            "needs the editor and the public URL"
        );
        assert!(
            on(&[("ERI_FILES_WOPI_EDITOR_URL", "https://editor")]).is_err(),
            "the internal client is http only"
        );
        assert!(on(&[("ERI_FILES_WOPI_REQUIRE_PROOF", "maybe")]).is_err());
        assert!(on(&[("ERI_FILES_WOPI_ALLOWED_PEERS", "192.0.2.0/24,bad")]).is_err());
        assert!(
            !on(&[("ERI_FILES_WOPI_REQUIRE_PROOF", "0")])
                .unwrap()
                .unwrap()
                .require_proof
        );
        assert_eq!(
            on(&[("ERI_FILES_WOPI_TOKEN_TTL_SECS", "99999")])
                .unwrap()
                .unwrap()
                .token_ttl,
            3600
        );
        assert_eq!(
            on(&[("ERI_FILES_WOPI_TOKEN_TTL_SECS", "1")])
                .unwrap()
                .unwrap()
                .token_ttl,
            60
        );
    }

    #[test]
    fn times_and_content_checks() {
        assert_eq!(iso_utc(0), "1970-01-01T00:00:00.000000Z");
        assert_eq!(
            iso_utc(1_800_000_000_123_456_789),
            "2027-01-15T08:00:00.123456Z"
        );
        assert_eq!(ext_of("Plan.DOCX").as_deref(), Some("docx"));
        assert_eq!(ext_of(".docx"), None);
        assert_eq!(ext_of("x.exe"), None);
        assert!(
            content_plausible("docx", b"PK\x03\x04rest") && !content_plausible("docx", b"<html>")
        );
        assert!(content_plausible("txt", b"hello") && !content_plausible("csv", b"a\0b"));
    }
}
