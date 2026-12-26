// SPDX-License-Identifier: MPL-2.0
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
    /// Custom URL scheme the app answers to (`eri-chat://open`), SPEC §289.5.
    pub scheme: &'static str,
    /// Dashboard section the main window opens on (`/?tab=note`); empty = none.
    pub tab: &'static str,
    /// Is there an installer yet? An app that is only prepared is never launched through its scheme:
    /// the sibling button goes straight to the web route.
    pub shipped: bool,
}

pub const CHAT: Product = Product { key: "chat", name: "ERI Chat", identifier: "io.github.enricof64.eri.chat.desktop", main: Main::Chat, quick: true, scheme: "eri-chat", tab: "", shipped: true };
pub const BRAIN: Product = Product { key: "brain", name: "ERI Brain", identifier: "io.github.enricof64.eri.brain.desktop", main: Main::Dashboard, quick: false, scheme: "eri-brain", tab: "", shipped: true };
pub const NOTE: Product = Product { key: "note", name: "ERI Note", identifier: "io.github.enricof64.eri.note.desktop", main: Main::Dashboard, quick: false, scheme: "eri-note", tab: "note", shipped: true };
pub const TASK: Product = Product { key: "task", name: "ERI Task", identifier: "io.github.enricof64.eri.task.desktop", main: Main::Dashboard, quick: false, scheme: "eri-task", tab: "task", shipped: true };

pub const ALL: [&Product; 4] = [&CHAT, &BRAIN, &NOTE, &TASK];

/// Sections a link may name (`?tab=`): the same allow-list as the dashboard's `URL_TABS`.
pub const TABS: [&str; 2] = ["note", "task"];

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
    pub fn main_path(&self) -> String {
        match (self.main, self.tab) {
            (Main::Chat, _) => "/chat.html".into(),
            (Main::Dashboard, "") => "/".into(),
            (Main::Dashboard, t) => format!("/?tab={t}"),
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

/// Where a link that wants a NEW window goes, seen from `current` (pure, SPEC §289.5).
#[derive(Debug, PartialEq)]
pub enum Sibling {
    /// Not a link to a sibling app: the usual routing applies.
    No,
    /// A link to this other product's page of the server (own origin only).
    To(&'static Product),
}

/// `url` is a link of the page, `origin` the server origin of this app. Only a same-origin link to the dashboard (`/`,
/// `/index.html`, or exactly `?tab=note|task`) or to `/chat.html` can name a sibling; anything else is `No`.
/// A dashboard app keeps its own sections to itself (a note link inside ERI Brain stays in ERI Brain).
pub fn sibling_for(current: &Product, url: &tauri::Url, origin: &tauri::Url) -> Sibling {
    if url.origin() != origin.origin() {
        return Sibling::No;
    }
    // Exact matches only: a link that carries any other intent (`?settings=…`, `?space=…&project=…`, `#wiki/…`) keeps the usual
    // routing, because a sibling is launched with no data and the intent would be lost.
    if url.fragment().is_some() {
        return Sibling::No;
    }
    let pairs: Vec<_> = url.query_pairs().collect();
    let target: &'static Product = match (url.path(), pairs.as_slice()) {
        ("/chat.html", []) => &CHAT,
        ("/" | "/index.html", []) => &BRAIN,
        ("/" | "/index.html", [(k, v)]) if k == "tab" => match v.as_ref() {
            "note" => &NOTE,
            "task" => &TASK,
            _ => return Sibling::No,
        },
        _ => return Sibling::No,
    };
    if target.key == current.key || (current.has_dashboard() && target.has_dashboard()) {
        Sibling::No
    } else {
        Sibling::To(target)
    }
}

/// What an incoming `eri-<product>://open[?tab=…]` link asks for. Strict on purpose: the link can only say «show yourself»
/// and, for an app with a dashboard, one section of the allow-list; no URL, path, command or other parameter is ever read.
#[derive(Debug, PartialEq)]
pub enum Open {
    Show,
    Tab(&'static str),
}

pub fn parse_link(p: &Product, raw: &str) -> Option<Open> {
    let u = tauri::Url::parse(raw).ok()?;
    if u.scheme() != p.scheme
        || u.host_str() != Some("open")
        || !matches!(u.path(), "" | "/")
        || !u.username().is_empty()
        || u.password().is_some()
        || u.port().is_some()
        || u.fragment().is_some()
    {
        return None;
    }
    let pairs: Vec<_> = u.query_pairs().collect();
    match pairs.as_slice() {
        [] => Some(Open::Show),
        [(k, v)] if k == "tab" && p.has_dashboard() => TABS.iter().find(|t| **t == v.as_ref()).map(|t| Open::Tab(t)),
        _ => None,
    }
}

/// The link that launches `p` (no parameters: sibling buttons never carry data).
pub fn launch_link(p: &Product) -> String {
    format!("{}://open", p.scheme)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    fn json(s: &str) -> Value {
        serde_json::from_str(s).unwrap()
    }
    const BASE: &str = include_str!("../tauri.conf.json");
    const OVERLAYS: [(&str, &str); 4] = [
        ("chat", include_str!("../tauri.chat.conf.json")),
        ("brain", include_str!("../tauri.brain.conf.json")),
        ("note", include_str!("../tauri.note.conf.json")),
        ("task", include_str!("../tauri.task.conf.json")),
    ];

    #[test]
    fn identifier_selects_the_product() {
        assert_eq!(Product::from_identifier("io.github.enricof64.eri.chat.desktop"), &CHAT);
        assert_eq!(Product::from_identifier("io.github.enricof64.eri.brain.desktop"), &BRAIN);
        assert_eq!(Product::from_identifier("io.github.enricof64.eri.note.desktop"), &NOTE);
        assert_eq!(Product::from_identifier("io.github.enricof64.eri.task.desktop"), &TASK);
        assert_eq!(Product::from_identifier("unknown"), &BRAIN);
    }

    #[test]
    fn urls_per_product() {
        assert_eq!(CHAT.main_path(), "/chat.html");
        assert_eq!(NOTE.main_path(), "/?tab=note");
        assert_eq!(TASK.main_path(), "/?tab=task");
        assert_eq!(NOTE.main_label(), "dashboard");
        // no global shortcut outside ERI Chat, and every product is shipped with an overlay
        assert!(ALL.iter().filter(|p| p.quick).count() == 1 && CHAT.quick);
        assert!(ALL.iter().all(|p| p.shipped));
        assert!(NOTE.has_dashboard() && TASK.has_dashboard());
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
        for p in ALL.iter().filter(|p| p.shipped) {
            let (_, text) = OVERLAYS.iter().find(|(k, _)| *k == p.key).expect("an overlay per product");
            let o = json(text);
            assert_eq!(o["productName"], p.name);
            assert_eq!(o["identifier"], p.identifier);
            assert_eq!(o["mainBinaryName"], format!("eri-{}", p.key));
            assert_eq!(o["plugins"]["deep-link"]["desktop"]["schemes"], serde_json::json!([p.scheme]));
            let icons = o["bundle"]["icon"].as_array().unwrap();
            assert!(icons.len() >= 5);
            for i in icons {
                assert!(i.as_str().unwrap().starts_with(&format!("icons/{}/", p.key)), "{i}");
                assert!(std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join(i.as_str().unwrap()).exists(), "{i}");
            }
            codes.push(o["bundle"]["windows"]["wix"]["upgradeCode"].as_str().unwrap().to_string());
        }
        for p in ALL {
            idents.push(p.identifier);
        }
        // the same MSI upgradeCode would make one app uninstall the other
        codes.sort();
        codes.dedup();
        assert_eq!(codes.len(), ALL.len());
        idents.sort();
        idents.dedup();
        assert_eq!(idents.len(), ALL.len());
        let mut schemes: Vec<_> = ALL.iter().map(|p| p.scheme).collect();
        schemes.sort();
        schemes.dedup();
        assert_eq!(schemes.len(), ALL.len());
        // the base config is the Brain's, so a bare `cargo run` is a real product
        assert_eq!(json(BASE)["identifier"], BRAIN.identifier);
    }

    #[test]
    fn base_config_keeps_the_security_model() {
        let b = json(BASE);
        assert_eq!(b["app"]["security"]["capabilities"], serde_json::json!(["setup", "approve", "update", "offline", "local"]));
        assert!(b["app"]["security"]["csp"].as_str().unwrap().contains("default-src 'self'"));
        assert_eq!(b["bundle"]["macOS"]["signingIdentity"], "-");
    }

    fn u(s: &str) -> tauri::Url {
        tauri::Url::parse(s).unwrap()
    }

    #[test]
    fn sibling_routing_is_own_origin_and_allow_listed() {
        let o = u("https://eri.example.org");
        let to = |cur: &Product, link: &str| sibling_for(cur, &u(link), &o);
        // ERI Chat: the three buttons
        assert_eq!(to(&CHAT, "https://eri.example.org/"), Sibling::To(&BRAIN));
        assert_eq!(to(&CHAT, "https://eri.example.org/?tab=note"), Sibling::To(&NOTE));
        assert_eq!(to(&CHAT, "https://eri.example.org/?tab=task"), Sibling::To(&TASK));
        // a link with any other intent keeps the old routing (a sibling would be launched without it)
        for keep in ["/?tab=sistema", "/?settings=x", "/?space=a&project=b", "/#wiki/1", "/?tab=note&x=1", "/chat.html?quick=1", "/?tab=note#a"] {
            assert_eq!(to(&CHAT, &format!("https://eri.example.org{keep}")), Sibling::No, "{keep}");
        }
        // another origin, other pages, other schemes: never a sibling
        assert_eq!(to(&CHAT, "https://evil.example.com/?tab=note"), Sibling::No);
        assert_eq!(to(&CHAT, "https://eri.example.org/assist/v1/x"), Sibling::No);
        assert_eq!(to(&CHAT, "https://eri.example.org:8443/"), Sibling::No);
        // ERI Brain: the chat page goes to ERI Chat, its own sections stay inside
        assert_eq!(to(&BRAIN, "https://eri.example.org/chat.html"), Sibling::To(&CHAT));
        assert_eq!(to(&BRAIN, "https://eri.example.org/?tab=note"), Sibling::No);
        // the dashboard apps keep each other's sections inside, and send the chat page to ERI Chat
        assert_eq!(to(&NOTE, "https://eri.example.org/?tab=task"), Sibling::No);
        assert_eq!(to(&TASK, "https://eri.example.org/"), Sibling::No);
        assert_eq!(to(&NOTE, "https://eri.example.org/chat.html"), Sibling::To(&CHAT));
        assert_eq!(to(&CHAT, "https://eri.example.org/chat.html"), Sibling::No); // itself
    }

    #[test]
    fn incoming_links_are_strict() {
        assert_eq!(parse_link(&CHAT, "eri-chat://open"), Some(Open::Show));
        assert_eq!(parse_link(&CHAT, "eri-chat://open/"), Some(Open::Show));
        assert_eq!(parse_link(&BRAIN, "eri-brain://open?tab=note"), Some(Open::Tab("note")));
        assert_eq!(parse_link(&BRAIN, &launch_link(&BRAIN)), Some(Open::Show));
        assert_eq!(parse_link(&NOTE, &launch_link(&NOTE)), Some(Open::Show));
        assert_eq!(parse_link(&TASK, "eri-task://open?tab=task"), Some(Open::Tab("task")));
        assert_eq!(launch_link(&TASK), "eri-task://open");
        assert_eq!(parse_link(&NOTE, "eri-task://open"), None); // another product's scheme
        for bad in [
            "eri-brain://open", // wrong product for CHAT, checked below
            "eri-chat://open?tab=note", // a chat has no sections
            "eri-chat://open?url=https://evil.example.com",
            "eri-chat://open?cmd=calc",
            "eri-chat://open/../x",
            "eri-chat://other",
            "eri-chat://user@open",
            "eri-chat://open:80",
            "eri-chat://open#x",
            "eri-chat:open",
            "https://open/",
            "eri-chat://open?tab=note&tab=task",
            "",
        ] {
            assert_eq!(parse_link(&CHAT, bad), None, "{bad}");
        }
        for bad in ["eri-brain://open?tab=sistema", "eri-brain://open?tab=", "eri-brain://open?tab=note&x=1", "eri-brain://open/x", "eri-chat://open"] {
            assert_eq!(parse_link(&BRAIN, bad), None, "{bad}");
        }
    }
}
