//! The desktop products built from this one codebase (SPEC §289).
//!
//! ONE table, so a new app (ERI Note, ERI Task) is a new entry plus a
//! `tauri.<key>.conf.json` overlay, not a rewrite. The product of a running app
//! is derived from the bundle identifier Tauri read from the overlay it was
//! built with: a Cargo feature could disagree with `--config`, the identifier
//! cannot. The identifier also keys the config directory and the web view's data
//! store, which is what lets the apps be installed side by side and configured
//! (and signed in) independently.

/// Which server window is the app's main one.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Main {
    /// `chat.html`: the chat on its own (ERI Chat + ERI Code), SPEC §202.
    Chat,
    /// `/`: the whole dashboard, Chat tab included.
    Dashboard,
}

#[derive(Debug, PartialEq)]
pub struct Product {
    /// Key of the overlay file (`tauri.<key>.conf.json`) and of the workflow matrix.
    pub key: &'static str,
    pub name: &'static str,
    pub identifier: &'static str,
    pub main: Main,
    /// A quick-chat window and its global shortcut (only one app may own the keys).
    pub quick: bool,
}

pub const CHAT: Product = Product { key: "chat", name: "ERI Chat", identifier: "io.github.enricof64.eri.chat.desktop", main: Main::Chat, quick: true };
pub const BRAIN: Product = Product { key: "brain", name: "ERI Brain", identifier: "io.github.enricof64.eri.brain.desktop", main: Main::Dashboard, quick: false };

pub const ALL: [&Product; 2] = [&CHAT, &BRAIN];

impl Product {
    /// Unknown identifier (a bare `cargo run` of the base config is the Brain's): the Brain.
    pub fn from_identifier(id: &str) -> &'static Product {
        ALL.iter().copied().find(|p| p.identifier == id).unwrap_or(&BRAIN)
    }

    /// Does this app have a window of its own for the dashboard?
    pub fn has_dashboard(&self) -> bool {
        self.main == Main::Dashboard
    }

    /// Path of the main window on the server.
    pub fn main_path(&self) -> &'static str {
        match self.main {
            Main::Chat => "/chat.html",
            Main::Dashboard => "/",
        }
    }

    /// Label of the main window (also the one that shows sign-in notices).
    pub fn main_label(&self) -> &'static str {
        match self.main {
            Main::Chat => "chat",
            Main::Dashboard => "dashboard",
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    fn json(s: &str) -> Value {
        serde_json::from_str(s).unwrap()
    }
    const BASE: &str = include_str!("../tauri.conf.json");
    const OVERLAYS: [(&str, &str); 2] = [("chat", include_str!("../tauri.chat.conf.json")), ("brain", include_str!("../tauri.brain.conf.json"))];

    #[test]
    fn identifier_selects_the_product() {
        assert_eq!(Product::from_identifier("io.github.enricof64.eri.chat.desktop"), &CHAT);
        assert_eq!(Product::from_identifier("io.github.enricof64.eri.brain.desktop"), &BRAIN);
        assert_eq!(Product::from_identifier("unknown"), &BRAIN);
    }

    #[test]
    fn urls_per_product() {
        assert_eq!(CHAT.main_path(), "/chat.html");
        assert_eq!(CHAT.main_label(), "chat");
        assert!(!CHAT.has_dashboard() && CHAT.quick);
        assert_eq!(BRAIN.main_path(), "/");
        assert_eq!(BRAIN.main_label(), "dashboard");
        assert!(BRAIN.has_dashboard() && !BRAIN.quick); // one global shortcut, owned by Chat
    }

    #[test]
    fn overlays_match_the_table() {
        let mut codes = Vec::new();
        let mut idents = Vec::new();
        for p in ALL {
            let (_, text) = OVERLAYS.iter().find(|(k, _)| *k == p.key).expect("an overlay per product");
            let o = json(text);
            assert_eq!(o["productName"], p.name);
            assert_eq!(o["identifier"], p.identifier);
            assert_eq!(o["mainBinaryName"], format!("eri-{}", p.key));
            let icons = o["bundle"]["icon"].as_array().unwrap();
            assert!(icons.len() >= 5);
            for i in icons {
                assert!(i.as_str().unwrap().starts_with(&format!("icons/{}/", p.key)), "{i}");
                assert!(std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join(i.as_str().unwrap()).exists(), "{i}");
            }
            codes.push(o["bundle"]["windows"]["wix"]["upgradeCode"].as_str().unwrap().to_string());
            idents.push(p.identifier);
        }
        // the same MSI upgradeCode would make one app uninstall the other
        codes.sort();
        codes.dedup();
        assert_eq!(codes.len(), ALL.len());
        idents.sort();
        idents.dedup();
        assert_eq!(idents.len(), ALL.len());
        // the base config is the Brain's, so a bare `cargo run` is a real product
        assert_eq!(json(BASE)["identifier"], BRAIN.identifier);
    }

    #[test]
    fn base_config_keeps_the_security_model() {
        let b = json(BASE);
        assert_eq!(b["app"]["security"]["capabilities"], serde_json::json!(["setup"]));
        assert!(b["app"]["security"]["csp"].as_str().unwrap().contains("default-src 'self'"));
        assert_eq!(b["bundle"]["macOS"]["signingIdentity"], "-");
    }
}
