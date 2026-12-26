// SPDX-License-Identifier: MPL-2.0
//! Handoff and Spotlight (SPEC §766). Both are OFF by default (`"handoff"`, `"spotlight"` in `config.json`) and macOS-only.
//!
//!  - **Handoff**: the main window's page is advertised as a web activity (`NSUserActivity`, `webpageURL`); an iPhone or iPad signed in to the same iCloud
//!    account shows it on the Dock/app switcher and opens it in the browser. Only same-origin URLs of two pages, with only the `c`, `code` and `tab` query
//!    parameters, are ever advertised (`handoff_url`). Opening it in the *ERI Chat iOS app* needs Associated Domains and an `apple-app-site-association` file
//!    on the server: see SPEC §766.3. Handoff also needs the app signed with a team (Developer ID, §762); an ad-hoc build may be ignored by the system.
//!  - **Spotlight**: conversation and note TITLES (plus a one-line preview of a conversation) are indexed with CoreSpotlight, domain `eri.<product>`;
//!    never message or note bodies, so the system index never holds the text. A result opens the app on that conversation (`/chat.html?c=<id>`) or the notes
//!    section. «Sign out» deletes the index. Titles come from the server with the web session, like §765.
//!
//! Pure parts (URL filtering, identifiers, the index plan) are unit-tested; the NSUserActivity / CoreSpotlight calls and the click path are not run in CI.

use serde_json::Value;
use tauri::{AppHandle, Manager, Url};

pub const MAX_CONVS: usize = 40;
pub const MAX_NOTES: usize = 100;

fn id_ok(s: &str) -> bool {
    !s.is_empty() && s.len() <= 64 && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-' || c == b'.')
}

/// The URL to advertise for the window's current page, or None (another origin, another page, the setup page…). Only `c`, `code`, `tab` survive,
/// each with a clean value.
pub fn handoff_url(server: &Url, current: &Url) -> Option<Url> {
    if current.origin() != server.origin() || !matches!(current.path(), "/" | "/index.html" | "/chat.html") {
        return None;
    }
    let mut out = server.join(current.path()).ok()?;
    let keep: Vec<(String, String)> = current
        .query_pairs()
        .filter(|(k, v)| matches!(k.as_ref(), "c" | "code" | "tab") && id_ok(v))
        .map(|(k, v)| (k.into_owned(), v.into_owned()))
        .collect();
    if !keep.is_empty() {
        out.query_pairs_mut().extend_pairs(keep);
    }
    Some(out)
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Kind {
    Conversation,
    Note,
}

/// The Spotlight unique identifier of an item: `conv:<id>` / `note:<id>`.
pub fn unique_id(kind: Kind, id: &str) -> String {
    format!("{}:{id}", if kind == Kind::Conversation { "conv" } else { "note" })
}

pub fn parse_unique_id(s: &str) -> Option<(Kind, String)> {
    let (k, id) = s.split_once(':')?;
    let kind = match k {
        "conv" => Kind::Conversation,
        "note" => Kind::Note,
        _ => return None,
    };
    id_ok(id).then(|| (kind, id.to_string()))
}

/// The page a Spotlight result opens (a path and query of the server's own origin).
pub fn page_for(kind: Kind, id: &str) -> Option<String> {
    id_ok(id).then(|| match kind {
        Kind::Conversation => format!("/chat.html?c={id}"),
        Kind::Note => "/?tab=note".to_string(),
    })
}

#[derive(Debug, Clone, PartialEq)]
pub struct Entry {
    pub unique_id: String,
    pub title: String,
    pub description: String,
}

fn clip(s: &str, max: usize) -> String {
    s.chars().take(max).collect()
}

/// Titles (and a conversation's preview) from the two list answers; nothing else of the server's data is taken.
pub fn plan_index(convs_body: &str, notes_body: Option<&str>, want_notes: bool) -> Vec<Entry> {
    let mut out = vec![];
    if let Some(rows) = serde_json::from_str::<Value>(convs_body).ok().and_then(|v| v.get("results").cloned()).and_then(|r| r.as_array().cloned()) {
        for r in rows.iter().take(MAX_CONVS) {
            let id = r["id"].as_str().unwrap_or("");
            let title = r["title"].as_str().unwrap_or("").trim();
            if id_ok(id) && !title.is_empty() {
                out.push(Entry { unique_id: unique_id(Kind::Conversation, id), title: clip(title, 200), description: clip(r["preview"].as_str().unwrap_or(""), 160) });
            }
        }
    }
    if want_notes {
        if let Some(rows) = notes_body.and_then(|b| serde_json::from_str::<Value>(b).ok()).and_then(|v| v.get("notes").cloned()).and_then(|r| r.as_array().cloned()) {
            for n in rows.iter().take(MAX_NOTES) {
                let id = match &n["id"] {
                    Value::String(s) => s.clone(),
                    Value::Number(x) => x.to_string(),
                    _ => continue,
                };
                let title = n["title"].as_str().unwrap_or("").trim();
                if id_ok(&id) && !title.is_empty() {
                    out.push(Entry { unique_id: unique_id(Kind::Note, &id), title: clip(title, 200), description: String::new() });
                }
            }
        }
    }
    out
}

// ── the loops (I/O, macOS) ──────────────────────────────────────────────────

/// Starts what the settings ask for. Elsewhere, and with both off, it does nothing.
pub fn start(app: &AppHandle) {
    #[cfg(target_os = "macos")]
    {
        let (handoff, spotlight) = {
            let st = app.state::<crate::State>();
            let c = st.cfg.lock().unwrap();
            (c.handoff, c.spotlight)
        };
        if spotlight {
            let a = app.clone();
            let _ = app.run_on_main_thread(move || {
                if let Some(mtm) = objc2::MainThreadMarker::new() {
                    crate::mac_continuity::install_continue_handler(mtm);
                }
                drop(a);
            });
            let a = app.clone();
            let _ = std::thread::Builder::new().name("eri-spotlight".into()).spawn(move || {
                std::thread::sleep(std::time::Duration::from_secs(40));
                loop {
                    index_once(&a);
                    std::thread::sleep(std::time::Duration::from_secs(15 * 60));
                }
            });
        }
        if handoff {
            let a = app.clone();
            let _ = std::thread::Builder::new().name("eri-handoff".into()).spawn(move || {
                let mut last: Option<String> = None;
                loop {
                    std::thread::sleep(std::time::Duration::from_secs(3));
                    let next = current_url(&a);
                    if next != last {
                        last = next.clone();
                        let name = crate::product(&a).name;
                        let _ = a.run_on_main_thread(move || crate::mac_continuity::set_activity(next.as_deref(), name));
                    }
                }
            });
        }
    }
    #[cfg(not(target_os = "macos"))]
    let _ = app;
}

/// The main window's page when the person is looking at it (visible), filtered by `handoff_url`.
#[cfg(target_os = "macos")]
fn current_url(app: &AppHandle) -> Option<String> {
    let server = crate::server(app)?;
    let w = app.get_webview_window(crate::product(app).main_label())?;
    if !w.is_visible().unwrap_or(false) {
        return None;
    }
    handoff_url(&server, &w.url().ok()?).map(|u| u.to_string())
}

#[cfg(target_os = "macos")]
fn get(app: &AppHandle, server: &Url, path: &str) -> Option<String> {
    let url = server.join(path).ok()?;
    let mut req = crate::auth::http_agent().get(url.as_str());
    if let Some(c) = crate::auth::session_cookie_header(app, server) {
        req = req.header("Cookie", &c);
    }
    let mut r = req.call().ok()?;
    crate::auth::absorb_renewal(app, server, r.headers());
    (r.status().as_u16() == 200).then(|| r.body_mut().read_to_string().ok()).flatten()
}

#[cfg(target_os = "macos")]
fn domain(app: &AppHandle) -> String {
    format!("eri.{}", crate::product(app).key)
}

#[cfg(target_os = "macos")]
fn index_once(app: &AppHandle) {
    let Some(server) = crate::server(app) else { return };
    let Some(convs) = get(app, &server, &format!("/assist/v1/history/conversations?limit={MAX_CONVS}")) else { return };
    // titles only: `exclude=content` keeps the bodies off the wire as well
    let notes = get(app, &server, "/assist/v1/notes?exclude=content");
    let entries = plan_index(&convs, notes.as_deref(), true);
    crate::mac_continuity::index(&domain(app), &entries);
}

/// A Spotlight result was chosen: the app comes to that conversation or the notes section.
pub fn on_spotlight(unique: &str) {
    let Some((kind, id)) = parse_unique_id(unique) else { return };
    let Some(page) = page_for(kind, &id) else { return };
    if let Some(app) = APP.get() {
        let app = app.clone();
        tauri::async_runtime::spawn(async move { crate::open_page(&app, &page) });
    }
}

static APP: std::sync::OnceLock<AppHandle> = std::sync::OnceLock::new();

pub fn remember_app(app: &AppHandle) {
    let _ = APP.set(app.clone());
}

/// «Sign out»: titles of the person's conversations do not stay in the system index.
pub fn forget(app: &AppHandle) {
    #[cfg(target_os = "macos")]
    crate::mac_continuity::clear(&domain(app));
    #[cfg(not(target_os = "macos"))]
    let _ = app;
}

#[cfg(test)]
mod tests {
    use super::*;

    fn u(s: &str) -> Url {
        Url::parse(s).unwrap()
    }

    #[test]
    fn handoff_advertises_only_own_pages_with_clean_parameters() {
        let s = u("https://eri.example.org");
        assert_eq!(handoff_url(&s, &u("https://eri.example.org/chat.html?c=abc_1&x=secret&code=0af")).unwrap().as_str(), "https://eri.example.org/chat.html?c=abc_1&code=0af");
        assert_eq!(handoff_url(&s, &u("https://eri.example.org/")).unwrap().as_str(), "https://eri.example.org/");
        assert_eq!(handoff_url(&s, &u("https://eri.example.org/?tab=note")).unwrap().as_str(), "https://eri.example.org/?tab=note");
        for no in ["https://other.example.org/chat.html", "https://eri.example.org/api/x", "tauri://localhost/index.html", "https://eri.example.org/desktop-login.html?ticket=t"] {
            assert!(handoff_url(&s, &u(no)).is_none(), "{no}");
        }
        // a dirty value is dropped, the page still goes
        assert_eq!(handoff_url(&s, &u("https://eri.example.org/chat.html?c=a%20b")).unwrap().as_str(), "https://eri.example.org/chat.html");
    }

    #[test]
    fn identifiers_round_trip_and_reject_odd_ones() {
        assert_eq!(parse_unique_id(&unique_id(Kind::Conversation, "c_1")), Some((Kind::Conversation, "c_1".into())));
        assert_eq!(parse_unique_id("note:7"), Some((Kind::Note, "7".into())));
        for bad in ["", "conv", "conv:", "x:1", "conv:../x", "conv:a b", "note:a/b"] {
            assert_eq!(parse_unique_id(bad), None, "{bad}");
        }
        assert_eq!(page_for(Kind::Conversation, "c_1").as_deref(), Some("/chat.html?c=c_1"));
        assert_eq!(page_for(Kind::Note, "7").as_deref(), Some("/?tab=note"));
        assert_eq!(page_for(Kind::Conversation, "../x"), None);
    }

    #[test]
    fn the_index_holds_titles_never_bodies() {
        let convs = r#"{"results":[{"id":"c1","title":"Trip","preview":"see you","messages":[{"content":"SECRET BODY"}]},{"id":"c2","title":"  "},{"id":"../x","title":"bad"}]}"#;
        let notes = r#"{"notes":[{"id":5,"title":"Shopping","content":"SECRET NOTE BODY"},{"id":"n6","title":""}]}"#;
        let e = plan_index(convs, Some(notes), true);
        assert_eq!(e.iter().map(|x| x.unique_id.as_str()).collect::<Vec<_>>(), vec!["conv:c1", "note:5"]);
        let all = format!("{e:?}");
        assert!(!all.contains("SECRET"), "no body reaches the index");
        assert_eq!(plan_index(convs, Some(notes), false).len(), 1, "notes off: conversations only");
        assert!(plan_index("<html>", None, true).is_empty());
    }
}
