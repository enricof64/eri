// SPDX-License-Identifier: MPL-2.0
//! Automatic updates (SPEC §762) with `tauri-plugin-updater`.
//!
//! The feed is the project's GitHub Releases: the release workflow publishes, per product and platform, a tiny manifest
//! `latest-<product>-<target>-<arch>.json` on the fixed pre-release `desktop-latest` (a fixed URL: `/releases/latest` ignores
//! pre-releases and the Android tags `v1.0.N` live in the same repository). The updater fills `{{target}}` and `{{arch}}`
//! itself, so one product's two platforms never share a file and never race. The bundle is verified against the public key in
//! `tauri.conf.json` (`plugins.updater.pubkey`); the private key is a CI secret and never in the repository.
//!
//! Behaviour: a quiet check shortly after start and then daily; when a newer version exists the app's own `update` window
//! (`ui/update.html`, drawn with the app's tokens) asks «Update and restart», «Later» or «Skip this version» (never installs unasked), shows the
//! release notes if the feed has them, the download progress and an error with «Try again»; the app menu has «Check for Updates…» which
//! also says in the same window when there is nothing new or the feed cannot be reached. The window is a bundled page: no server page gets IPC. `"auto_update": false` in `config.json` stops the background checks (the menu item still works).
//! Debug builds never check.

use serde::Serialize;
use std::sync::{Mutex, OnceLock};
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_updater::{Update, UpdaterExt};

const FEED_BASE: &str = "https://github.com/enricof64/eri/releases/download/desktop-latest";
const FIRST_CHECK_S: u64 = 45;
const EVERY_S: u64 = 24 * 3600;
const NOTES_MAX: usize = 4000;
const WINDOW: &str = "update";

/// `latest-<product>-{{target}}-{{arch}}.json` on the fixed release; the braces are the plugin's own placeholders.
pub fn feed_url(product_key: &str) -> Result<Url, String> {
    if product_key.is_empty() || !product_key.bytes().all(|c| c.is_ascii_lowercase()) {
        return Err("bad product key".into());
    }
    Url::parse(&format!("{FEED_BASE}/latest-{product_key}-{{{{target}}}}-{{{{arch}}}}.json")).map_err(|e| e.to_string())
}

/// Asked once per version per run: after «Later» the same version is not offered again until the next start.
pub fn should_offer(already_offered: Option<&str>, found: &str) -> bool {
    already_offered != Some(found)
}

/// A background check stays quiet about a version the person chose to skip; a check they asked for never does.
pub fn is_skipped(skipped: &str, found: &str, asked: bool) -> bool {
    !asked && !skipped.is_empty() && skipped == found
}

/// What the update window shows. `phase`: `offer` | `downloading` | `installing` | `error` | `uptodate` | `checkfail`.
#[derive(Serialize, Clone, Default, Debug, PartialEq)]
pub struct UpdateView {
    pub phase: String,
    pub product: String,
    pub product_key: String,
    pub version: String,
    pub current: String,
    /// Release notes from the feed (plain text, shown with textContent); empty = none.
    pub notes: String,
    pub downloaded: u64,
    /// Total bytes when the server said it; 0 = unknown (the bar then moves without a figure).
    pub total: u64,
    pub error: String,
}

#[derive(Default)]
struct Session {
    view: UpdateView,
    update: Option<Update>,
    demo: bool,
}

fn session() -> &'static Mutex<Session> {
    static S: OnceLock<Mutex<Session>> = OnceLock::new();
    S.get_or_init(Mutex::default)
}

/// The release workflow's default note is just «<product> <version>»: that says nothing the title does not, so it is not shown.
fn trim_notes(s: &str, version: &str) -> String {
    let t = s.trim();
    if !t.contains('\n') && t.contains(version) && t.chars().count() < 60 {
        return String::new();
    }
    if t.chars().count() <= NOTES_MAX {
        t.to_string()
    } else {
        let cut: String = t.chars().take(NOTES_MAX).collect();
        format!("{cut}…")
    }
}

pub fn auto_enabled(app: &AppHandle) -> bool {
    app.state::<crate::State>().cfg.lock().unwrap().auto_update
}

fn skipped(app: &AppHandle) -> String {
    app.state::<crate::State>().cfg.lock().unwrap().skipped_update.clone()
}

/// Starts the background loop (once). A no-op in debug builds (a debug build can show the window with `ERI_UPDATE_DEMO`, see `demo`).
pub fn start(app: &AppHandle) {
    if cfg!(debug_assertions) {
        demo(app);
        return;
    }
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let mut offered: Option<String> = None;
        tokio_sleep(FIRST_CHECK_S).await;
        loop {
            if auto_enabled(&app) {
                let _ = check(&app, false, &mut offered).await;
            }
            tokio_sleep(EVERY_S).await;
        }
    });
}

async fn tokio_sleep(s: u64) {
    tauri::async_runtime::spawn_blocking(move || std::thread::sleep(std::time::Duration::from_secs(s))).await.ok();
}

/// Debug builds only: `ERI_UPDATE_DEMO=offer|notes|downloading|error|uptodate|checkfail` opens the window with invented data, to look at every
/// state without a newer release. «Update and restart» then only simulates the download.
fn demo(app: &AppHandle) {
    let Ok(kind) = std::env::var("ERI_UPDATE_DEMO") else { return };
    let p = crate::product(app);
    let mut view = UpdateView {
        phase: "offer".into(),
        product: p.name.into(),
        product_key: p.key.into(),
        version: "9.9.9".into(),
        current: env!("CARGO_PKG_VERSION").into(),
        ..Default::default()
    };
    view.notes = "Faster start.\nThe quick chat remembers where you left it.\nFixes a rare crash when the server is slow.".into();
    match kind.as_str() {
        "downloading" => {
            view.phase = "downloading".into();
            view.downloaded = 4_200_000;
            view.total = 18_000_000;
        }
        "error" => {
            view.phase = "error".into();
            view.error = "could not reach the update server (demo)".into();
        }
        "uptodate" => {
            view.phase = "uptodate".into();
            view.version = view.current.clone();
        }
        "checkfail" => {
            view.phase = "checkfail".into();
            view.error = "network unreachable (demo)".into();
        }
        _ => {}
    }
    *session().lock().unwrap() = Session { view, update: None, demo: true };
    open_window(app);
}

/// The menu item: a check the person asked for, with an answer either way.
pub fn check_now(app: &AppHandle) {
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let mut offered = None;
        match check(&app, true, &mut offered).await {
            Ok(true) => {}
            Ok(false) => {
                let mut v = base_view(&app);
                v.phase = "uptodate".into();
                v.version = v.current.clone();
                set_session(v, None);
                open_window(&app);
            }
            Err(e) => {
                let mut v = base_view(&app);
                v.phase = "checkfail".into();
                v.error = e;
                set_session(v, None);
                open_window(&app);
            }
        }
    });
}

fn base_view(app: &AppHandle) -> UpdateView {
    let p = crate::product(app);
    UpdateView { product: p.name.into(), product_key: p.key.into(), current: app.package_info().version.to_string(), ..Default::default() }
}

fn set_session(view: UpdateView, update: Option<Update>) {
    *session().lock().unwrap() = Session { view, update, demo: false };
}

/// Ok(true) = an update exists (offered); Ok(false) = none.
async fn check(app: &AppHandle, asked: bool, offered: &mut Option<String>) -> Result<bool, String> {
    if !may_close() {
        // a download is running: never replace its window with a new offer, just bring it forward
        open_window(app);
        return Ok(true);
    }
    let feed = feed_url(crate::product(app).key)?;
    let updater = app.updater_builder().endpoints(vec![feed]).map_err(|e| e.to_string())?.build().map_err(|e| e.to_string())?;
    let Some(update) = updater.check().await.map_err(|e| e.to_string())? else { return Ok(false) };
    if !asked && (!should_offer(offered.as_deref(), &update.version) || is_skipped(&skipped(app), &update.version, false)) {
        return Ok(true);
    }
    *offered = Some(update.version.clone());
    let mut v = base_view(app);
    v.phase = "offer".into();
    v.version = update.version.clone();
    v.current = update.current_version.clone();
    v.notes = update.body.as_deref().map(|b| trim_notes(b, &update.version)).unwrap_or_default();
    set_session(v, Some(update));
    open_window(app);
    Ok(true)
}

fn open_window(app: &AppHandle) {
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        if let Some(w) = app.get_webview_window(WINDOW) {
            let _ = w.show();
            let _ = w.set_focus();
            return;
        }
        let name = crate::product(&app).name;
        // debug only: `ERI_UPDATE_DEMO=notes` opens the offer with the release notes unfolded
        let page = if cfg!(debug_assertions) && std::env::var("ERI_UPDATE_DEMO").as_deref() == Ok("notes") {
            "update.html#notes"
        } else {
            "update.html"
        };
        #[allow(unused_mut)]
        let mut b = WebviewWindowBuilder::new(&app, WINDOW, WebviewUrl::App(page.into()))
            .title(name)
            .inner_size(440.0, 440.0)
            .resizable(false)
            .minimizable(false)
            .center();
        #[cfg(debug_assertions)]
        if std::env::var("ERI_THEME").as_deref() == Ok("dark") {
            b = b.theme(Some(tauri::Theme::Dark)); // debug only: look at the dark appearance without changing the system's
        }
        let built = b.build();
        match built {
            Ok(w) => {
                let _ = w.set_focus();
            }
            Err(e) => eprintln!("update window: {e}"),
        }
    });
}

fn close_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(WINDOW) {
        let _ = w.destroy();
    }
}

/// The window's close button. False = keep it open (a download is running: closing it would hide a restart that is about to happen).
pub fn may_close() -> bool {
    !matches!(session().lock().unwrap().view.phase.as_str(), "downloading" | "installing")
}

#[tauri::command]
pub fn update_state() -> UpdateView {
    session().lock().unwrap().view.clone()
}

/// `install` | `later` | `skip` | `retry` | `close`. Anything else is ignored.
#[tauri::command]
pub async fn update_answer(app: AppHandle, action: String) -> Result<(), String> {
    match action.as_str() {
        "later" | "close" => close_window(&app),
        "skip" => {
            let version = session().lock().unwrap().view.version.clone();
            let state = app.state::<crate::State>();
            let mut cfg = state.cfg.lock().unwrap().clone();
            cfg.skipped_update = version;
            crate::config::save(&state.path, &cfg)?;
            *state.cfg.lock().unwrap() = cfg;
            close_window(&app);
        }
        "install" | "retry" => install(&app),
        _ => {}
    }
    Ok(())
}

fn install(app: &AppHandle) {
    let (update, demo) = {
        let mut s = session().lock().unwrap();
        if !matches!(s.view.phase.as_str(), "offer" | "error") {
            return;
        }
        s.view.phase = "downloading".into();
        s.view.downloaded = 0;
        s.view.total = 0;
        s.view.error.clear();
        (s.update.clone(), s.demo)
    };
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        if demo {
            for i in 1..=10u64 {
                tauri::async_runtime::spawn_blocking(|| std::thread::sleep(std::time::Duration::from_millis(250))).await.ok();
                let mut s = session().lock().unwrap();
                s.view.total = 18_000_000;
                s.view.downloaded = 1_800_000 * i;
            }
            session().lock().unwrap().view.phase = "installing".into();
            return;
        }
        let Some(update) = update else {
            fail("no update to install, check again from the menu");
            return;
        };
        let r = update
            .download_and_install(
                |chunk, total| {
                    let mut s = session().lock().unwrap();
                    s.view.downloaded += chunk as u64;
                    s.view.total = total.unwrap_or(0);
                },
                || session().lock().unwrap().view.phase = "installing".into(),
            )
            .await;
        match r {
            Ok(()) => app.restart(),
            Err(e) => fail(&e.to_string()),
        }
    });
}

fn fail(msg: &str) {
    let mut s = session().lock().unwrap();
    s.view.phase = "error".into();
    s.view.error = msg.chars().take(300).collect();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_feed_is_per_product_on_the_fixed_release_and_keeps_the_placeholders() {
        let u = feed_url("chat").unwrap().to_string();
        assert!(u.starts_with("https://github.com/enricof64/eri/releases/download/desktop-latest/latest-chat-"));
        assert!(u.contains("target") && u.contains("arch") && u.ends_with(".json"));
        for bad in ["", "../x", "Chat", "a b", "chat/../x"] {
            assert!(feed_url(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn a_skipped_version_is_quiet_in_the_background_only() {
        assert!(is_skipped("0.3.2", "0.3.2", false));
        assert!(!is_skipped("0.3.2", "0.3.2", true));
        assert!(!is_skipped("0.3.2", "0.3.3", false));
        assert!(!is_skipped("", "0.3.2", false));
    }

    #[test]
    fn notes_are_cut_not_dropped() {
        assert_eq!(trim_notes("  a  ", "1.0.0"), "a");
        assert!(trim_notes(&"x".repeat(NOTES_MAX + 10), "1.0.0").ends_with('…'));
        assert_eq!(trim_notes("ERI Chat 1.0.0", "1.0.0"), "", "the workflow's one-line default is not news");
        assert_eq!(trim_notes("ERI Chat 1.0.0\nFaster start.", "1.0.0"), "ERI Chat 1.0.0\nFaster start.");
    }

    #[test]
    fn the_recorders_key_names_parse_as_shortcuts() {
        // what `ui/setup.js` can emit: modifiers + a letter, digit, F key, arrow, named key or punctuation code name
        for k in [
            "A",
            "Z",
            "0",
            "9",
            "F1",
            "F12",
            "Space",
            "Enter",
            "Tab",
            "ArrowUp",
            "Home",
            "PageDown",
            "Comma",
            "Period",
            "Slash",
            "Semicolon",
            "Quote",
            "Minus",
            "Equal",
            "Backquote",
            "BracketLeft",
            "BracketRight",
            "Backslash",
        ] {
            for m in ["CommandOrControl+Shift", "Command+Alt", "Control+Shift"] {
                let s = format!("{m}+{k}");
                assert!(s.parse::<tauri_plugin_global_shortcut::Shortcut>().is_ok(), "{s}");
            }
        }
    }

    #[test]
    fn the_update_capability_is_narrow_and_enabled() {
        let dir = env!("CARGO_MANIFEST_DIR");
        let c: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(format!("{dir}/capabilities/update.json")).unwrap()).unwrap();
        assert_eq!(c["windows"], serde_json::json!(["update"]));
        assert_eq!(c["permissions"], serde_json::json!(["allow-update-state", "allow-update-answer"]));
        assert!(c.get("remote").is_none());
        let conf: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(format!("{dir}/tauri.conf.json")).unwrap()).unwrap();
        assert!(conf["app"]["security"]["capabilities"].as_array().unwrap().iter().any(|x| x == "update"));
    }

    #[test]
    fn a_version_is_offered_once_per_run() {
        assert!(should_offer(None, "0.3.0"));
        assert!(!should_offer(Some("0.3.0"), "0.3.0"));
        assert!(should_offer(Some("0.3.0"), "0.3.1"));
    }
}
