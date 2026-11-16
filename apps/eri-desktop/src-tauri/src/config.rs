//! Local settings: the server's address and the quick-chat shortcut.
//!
//! Nothing about an installation is written in the code: the address is typed
//! on first run and kept in the app's config directory. The pure parts (URL
//! check, shortcut default) are separate from the file I/O so they can be
//! unit-tested without a window system.

use serde::{Deserialize, Serialize};
use std::path::Path;
use tauri::Url;

pub const DEFAULT_SHORTCUT: &str = "CommandOrControl+Shift+Space";

#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Config {
    /// Origin of the ERI server, e.g. `https://eri.example.org`. Empty = first run.
    #[serde(default)]
    pub server_url: String,
    /// Global shortcut for the quick chat; empty = the default.
    #[serde(default)]
    pub shortcut: String,
}

impl Config {
    pub fn shortcut_or_default(&self) -> &str {
        if self.shortcut.trim().is_empty() {
            DEFAULT_SHORTCUT
        } else {
            self.shortcut.trim()
        }
    }

    pub fn server(&self) -> Option<Url> {
        normalize_server_url(&self.server_url).ok()
    }
}

/// Turns what the person typed into the server's origin.
///
/// Only `http` and `https` (a `file:` or `javascript:` address would load
/// something that is not the server). No credentials in the address, no path:
/// every window is built from the origin plus a known page, so a pasted
/// `https://host/chat.html?x=1` still works. A bare `host:8769` is read as
/// `https` unless it is a private/LAN style name or IP, where `http` is the
/// likelier intent; typing the scheme always wins.
pub fn normalize_server_url(input: &str) -> Result<Url, String> {
    let s = input.trim();
    if s.is_empty() {
        return Err("empty".into());
    }
    let with_scheme = if s.contains("://") {
        s.to_string()
    } else {
        format!("{}://{}", guess_scheme(s), s)
    };
    let url = Url::parse(&with_scheme).map_err(|e| e.to_string())?;
    if !matches!(url.scheme(), "http" | "https") {
        return Err("only http and https addresses are allowed".into());
    }
    if !url.username().is_empty() || url.password().is_some() {
        return Err("the address must not contain a user name or password".into());
    }
    let host = url.host_str().unwrap_or("");
    if host.is_empty() {
        return Err("no host".into());
    }
    let mut origin = format!("{}://{}", url.scheme(), host);
    if let Some(p) = url.port() {
        origin.push_str(&format!(":{p}"));
    }
    Url::parse(&origin).map_err(|e| e.to_string())
}

fn guess_scheme(s: &str) -> &'static str {
    let host = s.split(['/', '?', '#']).next().unwrap_or("");
    let host = host.rsplit_once(':').map(|(h, p)| if p.chars().all(|c| c.is_ascii_digit()) { h } else { host }).unwrap_or(host);
    let private = host == "localhost"
        || host.ends_with(".local")
        || host.ends_with(".lan")
        || host.ends_with(".internal")
        || host.ends_with(".home.arpa")
        || is_private_ipv4(host)
        || !host.contains('.');
    if private {
        "http"
    } else {
        "https"
    }
}

fn is_private_ipv4(host: &str) -> bool {
    let p: Vec<u8> = host.split('.').filter_map(|x| x.parse().ok()).collect();
    if p.len() != 4 || host.split('.').count() != 4 {
        return false;
    }
    p[0] == 10 || p[0] == 127 || (p[0] == 192 && p[1] == 168) || (p[0] == 172 && (16..=31).contains(&p[1]))
}

/// The identifier of the app this one replaces (ERI Desktop, `desktop-v0.1.x`).
pub const LEGACY_IDENTIFIER: &str = "io.github.enricof64.eri.desktop";

/// First run of an app with no address: the address a sibling app (or the legacy one) already has, so the person
/// does not retype it. ONLY `server_url` is read (never a shortcut, a cookie or a web-view store) and the caller
/// shows it without storing it: the person still presses Connect. `root` is the directory holding every app's
/// config directory (the parent of this app's own), `candidates` are identifiers, own one excluded.
pub fn sibling_server_url(root: &Path, own: &str, candidates: &[&str]) -> Option<String> {
    candidates
        .iter()
        .filter(|id| **id != own)
        .map(|id| load(&root.join(id).join("config.json")))
        .find_map(|c| c.server().map(|u| u.origin().ascii_serialization()))
}

pub fn load(path: &Path) -> Config {
    std::fs::read_to_string(path)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_default()
}

pub fn save(path: &Path, cfg: &Config) -> Result<(), String> {
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let text = serde_json::to_string_pretty(cfg).map_err(|e| e.to_string())?;
    std::fs::write(path, text).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn n(s: &str) -> String {
        normalize_server_url(s).unwrap().to_string()
    }

    #[test]
    fn keeps_the_origin_only() {
        assert_eq!(n("https://brain.example.org"), "https://brain.example.org/");
        assert_eq!(n("https://brain.example.org/chat.html?x=1#y"), "https://brain.example.org/");
        assert_eq!(n("  https://brain.example.org:8443/a/b "), "https://brain.example.org:8443/");
    }

    #[test]
    fn scheme_guess() {
        assert_eq!(n("brain.example.org"), "https://brain.example.org/");
        assert_eq!(n("172.16.5.4:8769"), "http://172.16.5.4:8769/"); // privacy-guard: allow (RFC 1918 example, tests the LAN guess)
        assert_eq!(n("192.0.2.10"), "https://192.0.2.10/"); // documentation range: not a LAN
        assert_eq!(n("10.1.2.3"), "http://10.1.2.3/"); // privacy-guard: allow
        assert_eq!(n("server.local:8769"), "http://server.local:8769/");
        assert_eq!(n("nas"), "http://nas/");
        assert_eq!(n("https://192.0.2.10:8770"), "https://192.0.2.10:8770/");
        assert_eq!(n("http://brain.example.org"), "http://brain.example.org/");
    }

    #[test]
    fn refuses_what_is_not_a_server() {
        for bad in ["", "   ", "file:///etc/passwd", "javascript:alert(1)", "ftp://example.org",
                    "https://user:pw@example.org", "https://", "http://:80"] {
            assert!(normalize_server_url(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn config_roundtrip_and_defaults() {
        let dir = std::env::temp_dir().join(format!("eri-desktop-test-{}", std::process::id()));
        let p = dir.join("config.json");
        assert_eq!(load(&p), Config::default());
        let c = Config { server_url: "https://brain.example.org".into(), shortcut: "".into() };
        save(&p, &c).unwrap();
        assert_eq!(load(&p), c);
        assert_eq!(c.shortcut_or_default(), DEFAULT_SHORTCUT);
        assert!(c.server().is_some());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn prefills_the_address_from_a_sibling_only() {
        let root = std::env::temp_dir().join(format!("eri-desktop-sib-{}", std::process::id()));
        let write = |id: &str, body: &str| {
            std::fs::create_dir_all(root.join(id)).unwrap();
            std::fs::write(root.join(id).join("config.json"), body).unwrap();
        };
        let ids = ["a.chat", "a.brain", LEGACY_IDENTIFIER];
        assert_eq!(sibling_server_url(&root, "a.chat", &ids), None);
        write("a.brain", r#"{"server_url":"https://brain.example.org/x","shortcut":"Ctrl+K"}"#);
        assert_eq!(sibling_server_url(&root, "a.chat", &ids).as_deref(), Some("https://brain.example.org"));
        assert_eq!(sibling_server_url(&root, "a.brain", &ids), None); // never its own
        write("a.brain", r#"{"server_url":"file:///etc/passwd"}"#); // an invalid address is not offered
        write(LEGACY_IDENTIFIER, r#"{"server_url":"https://old.example.org"}"#);
        assert_eq!(sibling_server_url(&root, "a.chat", &ids).as_deref(), Some("https://old.example.org"));
        let _ = std::fs::remove_dir_all(root);
    }
}
