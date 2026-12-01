// SPDX-License-Identifier: AGPL-3.0-only
//! The session in the system's credential store (SPEC §764).
//!
//! The sign-in of §208 leaves the oauth2-proxy cookies in the web view's data store, a folder in the app's data directory that a cleanup
//! tool, a reinstall or a corrupted profile wipes. This module keeps a COPY in the macOS Keychain / Windows Credential Manager (`keyring`):
//!
//!  - after a sign-in the copy is written; at every start, if the web view holds a session the copy is refreshed (this is also the
//!    **migration**: an existing install with a live session gets its copy at the next launch, no new login);
//!  - if the web view has none and the store holds one for THIS server that has not expired, it is put back in the web view and the windows
//!    reload: the person is not asked to sign in again;
//!  - «Sign out» deletes the copy.
//!
//! The web view stays the working session (the pages run on its cookies); the store is the durable backup. A store that refuses (no
//! keychain, the person denied the prompt, no permission) changes nothing: the app behaves as before. Values never go to a log.
//! Windows credentials hold ~2.5 KB, so the snapshot is split in chunks. The device grant of §673 still lives in `device.json` (0600).
//!
//! Everything but the actual `Entry` calls is unit-tested against an in-memory vault.

use crate::auth::{self, Claimed};
use serde::{Deserialize, Serialize};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Url};

const CHUNK: usize = 900;
const MAX_CHUNKS: usize = 64;
/// A cookie with less than this left is not worth restoring.
const MIN_LEFT_S: i64 = 120;
/// A web view cookie with no expiry (a session cookie) is kept for this long in the copy.
const DEFAULT_LIFE_S: i64 = 24 * 3600;

pub trait Vault {
    fn get(&self, key: &str) -> Result<Option<String>, String>;
    fn set(&self, key: &str, value: &str) -> Result<(), String>;
    fn delete(&self, key: &str) -> Result<(), String>;
}

/// `name` -> chunks `name.0 …` + `name.n` (their count). Overwrites and drops leftover chunks of a longer earlier value.
pub fn put_blob(v: &dyn Vault, name: &str, data: &str) -> Result<(), String> {
    let chunks: Vec<&str> = data.as_bytes().chunks(CHUNK).map(|c| std::str::from_utf8(c).map_err(|_| "utf8")).collect::<Result<_, _>>().map_err(|e| e.to_string())?;
    if chunks.len() > MAX_CHUNKS {
        return Err("too large".into());
    }
    let old: usize = v.get(&format!("{name}.n"))?.and_then(|n| n.parse().ok()).unwrap_or(0);
    for (i, c) in chunks.iter().enumerate() {
        v.set(&format!("{name}.{i}"), c)?;
    }
    v.set(&format!("{name}.n"), &chunks.len().to_string())?;
    for i in chunks.len()..old.min(MAX_CHUNKS) {
        let _ = v.delete(&format!("{name}.{i}"));
    }
    Ok(())
}

pub fn get_blob(v: &dyn Vault, name: &str) -> Result<Option<String>, String> {
    let Some(n) = v.get(&format!("{name}.n"))? else { return Ok(None) };
    let n: usize = n.parse().map_err(|_| "bad count".to_string())?;
    if n == 0 || n > MAX_CHUNKS {
        return Ok(None);
    }
    let mut out = String::new();
    for i in 0..n {
        match v.get(&format!("{name}.{i}"))? {
            Some(c) => out.push_str(&c),
            None => return Ok(None), // a torn write: treated as nothing
        }
    }
    Ok(Some(out))
}

pub fn delete_blob(v: &dyn Vault, name: &str) -> Result<(), String> {
    let n: usize = v.get(&format!("{name}.n"))?.and_then(|n| n.parse().ok()).unwrap_or(0);
    for i in 0..n.min(MAX_CHUNKS) {
        let _ = v.delete(&format!("{name}.{i}"));
    }
    v.delete(&format!("{name}.n"))
}

#[derive(Serialize, Deserialize, Debug, PartialEq)]
pub struct Saved {
    pub name: String,
    pub value: String,
    /// unix seconds
    pub expires: i64,
}

#[derive(Serialize, Deserialize, Debug, PartialEq)]
pub struct Snapshot {
    pub server: String,
    pub cookies: Vec<Saved>,
}

fn blob_name(server: &Url) -> String {
    format!("session:{}", server.origin().ascii_serialization())
}

/// What can be put back: the still-valid, well-formed cookies of a snapshot made for THIS server.
pub fn restorable(snap: &Snapshot, server: &Url, now: i64) -> Vec<Claimed> {
    if snap.server != server.origin().ascii_serialization() {
        return vec![];
    }
    snap.cookies
        .iter()
        .filter_map(|c| {
            let left = c.expires - now;
            let ok = auth::cookie_name_ok(&c.name) && auth::cookie_value_ok(&c.value) && left >= MIN_LEFT_S;
            ok.then(|| Claimed { name: c.name.clone(), value: c.value.clone(), max_age: left.min(auth::MAX_COOKIE_AGE_S) })
        })
        .take(16)
        .collect()
}

#[derive(Debug, PartialEq, Clone, Copy)]
pub enum Sync {
    /// the web view has a session: refresh the copy (also the migration of an existing install)
    Save,
    /// the web view lost it, the store has a good one: put it back
    Restore,
    Nothing,
}

pub fn decide(webview_has_session: bool, store_has_restorable: bool) -> Sync {
    if webview_has_session {
        Sync::Save
    } else if store_has_restorable {
        Sync::Restore
    } else {
        Sync::Nothing
    }
}

fn now_unix() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0)
}

// ── the real vault ──────────────────────────────────────────────────────────

#[cfg(any(target_os = "macos", windows))]
pub struct SystemVault {
    service: String,
}

#[cfg(any(target_os = "macos", windows))]
impl SystemVault {
    pub fn new(identifier: &str) -> Self {
        SystemVault { service: identifier.to_string() }
    }
    fn entry(&self, key: &str) -> Result<keyring::Entry, String> {
        keyring::Entry::new(&self.service, key).map_err(|e| e.to_string())
    }
}

#[cfg(any(target_os = "macos", windows))]
impl Vault for SystemVault {
    fn get(&self, key: &str) -> Result<Option<String>, String> {
        match self.entry(key)?.get_password() {
            Ok(v) => Ok(Some(v)),
            Err(keyring::Error::NoEntry) => Ok(None),
            Err(e) => Err(e.to_string()),
        }
    }
    fn set(&self, key: &str, value: &str) -> Result<(), String> {
        self.entry(key)?.set_password(value).map_err(|e| e.to_string())
    }
    fn delete(&self, key: &str) -> Result<(), String> {
        match self.entry(key)?.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(e) => Err(e.to_string()),
        }
    }
}

/// Other systems have no store here: every call says so and the app keeps the web view alone.
#[cfg(not(any(target_os = "macos", windows)))]
pub struct SystemVault;

#[cfg(not(any(target_os = "macos", windows)))]
impl SystemVault {
    pub fn new(_identifier: &str) -> Self {
        SystemVault
    }
}

#[cfg(not(any(target_os = "macos", windows)))]
impl Vault for SystemVault {
    fn get(&self, _: &str) -> Result<Option<String>, String> {
        Err("no credential store on this system".into())
    }
    fn set(&self, _: &str, _: &str) -> Result<(), String> {
        Err("no credential store on this system".into())
    }
    fn delete(&self, _: &str) -> Result<(), String> {
        Err("no credential store on this system".into())
    }
}

// ── glue ────────────────────────────────────────────────────────────────────

fn vault(app: &AppHandle) -> SystemVault {
    SystemVault::new(&app.config().identifier)
}

fn webview_snapshot(app: &AppHandle, server: &Url) -> Option<Snapshot> {
    let w = auth::any_window(app)?;
    let now = now_unix();
    let cookies: Vec<Saved> = auth::session_cookies(&w, server)
        .into_iter()
        .map(|c| {
            let expires = c.expires_datetime().map(|t| t.unix_timestamp()).or_else(|| c.max_age().map(|d| now + d.whole_seconds())).unwrap_or(now + DEFAULT_LIFE_S);
            Saved { name: c.name().to_string(), value: c.value().to_string(), expires }
        })
        .collect();
    (!cookies.is_empty()).then(|| Snapshot { server: server.origin().ascii_serialization(), cookies })
}

/// One pass: look at the web view and the store and do what `decide` says. Blocking (the store may show a system prompt): run it off the main thread.
pub fn sync_once(app: &AppHandle) {
    let Some(server) = crate::server(app) else { return };
    let v = vault(app);
    let name = blob_name(&server);
    let web = webview_snapshot(app, &server);
    let stored: Option<Snapshot> = get_blob(&v, &name).ok().flatten().and_then(|t| serde_json::from_str(&t).ok());
    let claimed = stored.as_ref().map(|s| restorable(s, &server, now_unix())).unwrap_or_default();
    match decide(web.is_some(), !claimed.is_empty()) {
        Sync::Save => {
            if let Some(snap) = web {
                if let Ok(text) = serde_json::to_string(&snap) {
                    if let Err(e) = put_blob(&v, &name, &text) {
                        eprintln!("session store: not saved ({e})");
                    }
                }
            }
        }
        Sync::Restore => {
            let Some(w) = auth::any_window(app) else { return };
            for c in &claimed {
                if w.set_cookie(auth::build_cookie(&server, c)).is_err() {
                    return;
                }
            }
            auth::reload_windows(app, &server);
        }
        Sync::Nothing => {}
    }
}

/// At start: after the windows exist, before the sign-in probe (which waits 2 s) decides the session is gone.
pub fn start(app: &AppHandle) {
    let app = app.clone();
    let _ = std::thread::Builder::new().name("eri-session-store".into()).spawn(move || {
        std::thread::sleep(Duration::from_millis(800));
        sync_once(&app);
    });
}

/// After a sign-in: copy the new session.
pub fn save_soon(app: &AppHandle) {
    let app = app.clone();
    let _ = std::thread::Builder::new().name("eri-session-save".into()).spawn(move || {
        std::thread::sleep(Duration::from_millis(500));
        sync_once(&app);
    });
}

/// «Sign out»: the copy goes too (otherwise the next start would restore it).
pub fn forget(app: &AppHandle, server: &Url) {
    let _ = delete_blob(&vault(app), &blob_name(server));
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;
    use std::sync::Mutex;

    #[derive(Default)]
    struct Mem(Mutex<HashMap<String, String>>);
    impl Vault for Mem {
        fn get(&self, k: &str) -> Result<Option<String>, String> {
            Ok(self.0.lock().unwrap().get(k).cloned())
        }
        fn set(&self, k: &str, v: &str) -> Result<(), String> {
            self.0.lock().unwrap().insert(k.into(), v.into());
            Ok(())
        }
        fn delete(&self, k: &str) -> Result<(), String> {
            self.0.lock().unwrap().remove(k);
            Ok(())
        }
    }

    fn server() -> Url {
        Url::parse("https://eri.example.org").unwrap()
    }
    fn snap(expires: i64) -> Snapshot {
        Snapshot {
            server: "https://eri.example.org".into(),
            cookies: vec![
                Saved { name: "_oauth2_proxy_0".into(), value: "abc|DEF-1_2".into(), expires },
                Saved { name: "_oauth2_proxy_1".into(), value: "x".repeat(900), expires },
            ],
        }
    }

    #[test]
    fn a_big_value_round_trips_in_chunks_and_a_shorter_one_leaves_nothing_behind() {
        let v = Mem::default();
        let big = "é".repeat(2500); // multi-byte, over several chunks
        put_blob(&v, "s", &big).unwrap();
        assert!(v.0.lock().unwrap().len() > 3);
        assert_eq!(get_blob(&v, "s").unwrap().as_deref(), Some(big.as_str()));
        put_blob(&v, "s", "short").unwrap();
        assert_eq!(get_blob(&v, "s").unwrap().as_deref(), Some("short"));
        assert_eq!(v.0.lock().unwrap().len(), 2, "one chunk and the count");
        delete_blob(&v, "s").unwrap();
        assert!(v.0.lock().unwrap().is_empty());
        assert_eq!(get_blob(&v, "s").unwrap(), None);
    }

    #[test]
    fn a_torn_or_odd_blob_is_nothing() {
        let v = Mem::default();
        put_blob(&v, "s", &"a".repeat(2000)).unwrap();
        v.delete("s.1").unwrap();
        assert_eq!(get_blob(&v, "s").unwrap(), None);
        v.set("s.n", "99999").unwrap();
        assert_eq!(get_blob(&v, "s").unwrap(), None);
        v.set("s.n", "x").unwrap();
        assert!(get_blob(&v, "s").is_err());
    }

    #[test]
    fn only_a_valid_unexpired_session_of_this_server_comes_back() {
        let now = 1_000_000;
        let ok = restorable(&snap(now + 3600), &server(), now);
        assert_eq!(ok.len(), 2);
        assert_eq!(ok[0].max_age, 3600);
        assert!(restorable(&snap(now + 30), &server(), now).is_empty(), "about to expire");
        assert!(restorable(&snap(now - 5), &server(), now).is_empty(), "expired");
        assert!(restorable(&snap(now + 3600), &Url::parse("https://other.example.org").unwrap(), now).is_empty(), "another server's session");
        let mut odd = snap(now + 3600);
        odd.cookies.push(Saved { name: "evil".into(), value: "v".into(), expires: now + 3600 });
        odd.cookies.push(Saved { name: "_oauth2_x".into(), value: "a b".into(), expires: now + 3600 });
        assert_eq!(restorable(&odd, &server(), now).len(), 2, "only the app's own cookie names and clean values");
    }

    #[test]
    fn what_to_do() {
        assert_eq!(decide(true, true), Sync::Save);
        assert_eq!(decide(true, false), Sync::Save, "migration: an existing session gets its copy");
        assert_eq!(decide(false, true), Sync::Restore, "the web view lost it: no new login");
        assert_eq!(decide(false, false), Sync::Nothing);
    }

    /// Talks to the real store with a throwaway service name. `cargo test -- --ignored system_vault`; it may be refused in a session
    /// that cannot reach the keychain (ssh to a locked Mac): that is an environment answer, not a failure of the code.
    #[test]
    #[ignore]
    #[cfg(any(target_os = "macos", windows))]
    fn system_vault_round_trip() {
        let v = SystemVault::new("io.github.enricof64.eri.test.vault");
        let data = "z".repeat(2300);
        put_blob(&v, "probe", &data).unwrap();
        assert_eq!(get_blob(&v, "probe").unwrap().as_deref(), Some(data.as_str()));
        delete_blob(&v, "probe").unwrap();
        assert_eq!(get_blob(&v, "probe").unwrap(), None);
    }

    #[test]
    fn the_snapshot_survives_json() {
        let s = snap(123);
        let back: Snapshot = serde_json::from_str(&serde_json::to_string(&s).unwrap()).unwrap();
        assert_eq!(back, s);
    }
}
