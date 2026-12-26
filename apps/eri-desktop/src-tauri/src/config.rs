// SPDX-License-Identifier: MPL-2.0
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

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Config {
    /// Origin of the ERI server, e.g. `https://eri.example.org`. Empty = first run.
    #[serde(default)]
    pub server_url: String,
    /// Global shortcut for the quick chat; empty = the default.
    #[serde(default)]
    pub shortcut: String,
    /// SPEC §518. Keep the quick chat open when it loses focus (closed only by Esc or the shortcut). Off by default.
    #[serde(default)]
    pub pill_keep_open: bool,
    /// SPEC §518. Reopen the quick chat where it was left. On by default.
    #[serde(default = "yes")]
    pub pill_remember_position: bool,
    /// SPEC §518. Last position of the quick chat (physical pixels, top-left of the window).
    #[serde(default)]
    pub pill_pos: Option<(i32, i32)>,
    /// SPEC §518. Consent to hand the quick chat the front app's name and the selected text when it opens. Off by default.
    #[serde(default)]
    pub pill_context: bool,
    /// SPEC §518. macOS: no Dock icon, tray only (the quick chat then also shows above full-screen apps). Off by default.
    #[serde(default)]
    pub menu_bar_only: bool,
    /// SPEC §560. `"bar"` (default): the quick chat is a single frameless bar. `"classic"`: the old 440x640 chat window.
    #[serde(default = "bar_style")]
    pub pill_style: String,
    /// SPEC §560. Where the person dragged the bar (physical pixels, top-left). Never set unless they moved it.
    #[serde(default)]
    pub pill_bar_pos: Option<(i32, i32)>,
    /// Computer use, phase 2: let this app open the device channel to the server (`device_channel.rs`). Off by default; nothing on
    /// the server or in a page can turn it on, only a person editing this file (a native switch comes with phase 3).
    #[serde(default)]
    pub computer_use: bool,
    /// Phase 3b: autonomy level while `computer_use` is on: 1 ask always (default), 2 ask for new things, 3 auto with log. Anything else is off.
    #[serde(default = "level_one")]
    pub computer_level: u8,
    /// SPEC §762: check for updates in the background (daily) and offer them; the menu item «Check for Updates…» always works.
    #[serde(default = "yes")]
    pub auto_update: bool,
    /// The version the person chose «Skip this version» for: background checks stay quiet about it (the menu check does not).
    #[serde(default)]
    pub skipped_update: String,
    /// SPEC §761: native notifications and the Dock badge from the server's notification archive. On by default.
    #[serde(default = "yes")]
    pub notifications: bool,
    /// SPEC §761: seconds between two asks of the archive (0 = the default, 30; clamped to 10..600).
    #[serde(default)]
    pub notify_poll_seconds: u32,
    /// SPEC §763. macOS: title bar blended into the window with the system's header material. On by default; `false` = the plain title bar.
    #[serde(default = "yes")]
    pub native_look: bool,
    /// SPEC §763. Page zoom of the chat/dashboard windows (View menu); 1.0 = 100%.
    #[serde(default = "one")]
    pub zoom: f64,
    /// SPEC §766. macOS: advertise the current page to nearby iPhone/iPad (Handoff). Off by default.
    #[serde(default)]
    pub handoff: bool,
    /// SPEC §766. macOS: index conversation and note TITLES in Spotlight. Off by default.
    #[serde(default)]
    pub spotlight: bool,
}

fn one() -> f64 {
    1.0
}

fn level_one() -> u8 {
    1
}

fn bar_style() -> String {
    "bar".into()
}

fn yes() -> bool {
    true
}

impl Default for Config {
    fn default() -> Self {
        Config {
            server_url: String::new(),
            shortcut: String::new(),
            pill_keep_open: false,
            pill_remember_position: true,
            pill_pos: None,
            pill_context: false,
            menu_bar_only: false,
            pill_style: bar_style(),
            pill_bar_pos: None,
            computer_use: false,
            computer_level: 1,
            auto_update: true,
            skipped_update: String::new(),
            notifications: true,
            notify_poll_seconds: 0,
            native_look: true,
            zoom: 1.0,
            handoff: false,
            spotlight: false,
        }
    }
}

impl Config {
    pub fn shortcut_or_default(&self) -> &str {
        if self.shortcut.trim().is_empty() {
            DEFAULT_SHORTCUT
        } else {
            self.shortcut.trim()
        }
    }

    /// The new bar unless the person asked for the old window (any other value, a typo included, is the default).
    pub fn pill_is_bar(&self) -> bool {
        self.pill_style != "classic"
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
        let c = Config { server_url: "https://brain.example.org".into(), ..Config::default() };
        save(&p, &c).unwrap();
        assert_eq!(load(&p), c);
        assert_eq!(c.shortcut_or_default(), DEFAULT_SHORTCUT);
        assert!(c.server().is_some());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn pill_settings_default_to_the_safe_side() {
        // an old config.json (two fields) loads with the pill's privacy-relevant switches OFF and the position remembered
        let old: Config = serde_json::from_str(r#"{"server_url":"https://brain.example.org","shortcut":""}"#).unwrap();
        assert!(!old.pill_keep_open && !old.pill_context && !old.menu_bar_only);
        assert!(old.pill_remember_position);
        assert_eq!(old.pill_pos, None);
        let p: Config = serde_json::from_str(r#"{"pill_pos":[10,-20],"pill_context":true}"#).unwrap();
        assert_eq!(p.pill_pos, Some((10, -20)));
        assert!(p.pill_context);
        // SPEC §560: the bar is the default, `classic` is the way back, a typo does not break anything
        assert!(old.pill_is_bar() && old.pill_bar_pos.is_none());
        let c: Config = serde_json::from_str(r#"{"pill_style":"classic","pill_bar_pos":[5,6]}"#).unwrap();
        assert!(!c.pill_is_bar() && c.pill_bar_pos == Some((5, 6)));
        let c: Config = serde_json::from_str(r#"{"pill_style":"nonsense"}"#).unwrap();
        assert!(c.pill_is_bar());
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
