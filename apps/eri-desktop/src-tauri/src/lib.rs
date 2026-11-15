//! ERI desktop shell (SPEC §202).
//!
//! Four kinds of window, all built here:
//!  - `setup`: the bundled first-run page (`ui/`), the only one with IPC;
//!  - `chat`: the server's `chat.html` (ERI Chat + ERI Code);
//!  - `dashboard`: the server's dashboard (`/`);
//!  - `quick`: a small always-on-top `chat.html`, toggled by a global shortcut.
//!
//! The three server windows are plain remote webviews with NO capability: the
//! page is the same web client a browser would load, with the same OIDC session
//! (one cookie jar shared by every window, which is why a single login covers
//! the chat and the dashboard). Navigation is open on purpose — the login
//! redirects through the identity provider, whose address the app cannot know —
//! but new windows are routed: the dashboard link focuses the dashboard window,
//! anything else opens in the system browser.

mod config;

use config::Config;
use std::path::PathBuf;
use std::sync::Mutex;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};
use tauri_plugin_opener::OpenerExt;

struct State {
    cfg: Mutex<Config>,
    path: PathBuf,
}

#[derive(Clone, Copy, PartialEq)]
enum Kind {
    Chat,
    Dashboard,
    Quick,
}

impl Kind {
    fn label(self) -> &'static str {
        match self {
            Kind::Chat => "chat",
            Kind::Dashboard => "dashboard",
            Kind::Quick => "quick",
        }
    }
    fn page(self) -> &'static str {
        match self {
            Kind::Dashboard => "/",
            Kind::Chat => "/chat.html",
            Kind::Quick => "/chat.html?quick=1",
        }
    }
}

// ── commands of the setup page ──────────────────────────────────────────────

#[tauri::command]
fn get_config(state: tauri::State<State>) -> Config {
    let mut c = state.cfg.lock().unwrap().clone();
    if c.shortcut.is_empty() {
        c.shortcut = config::DEFAULT_SHORTCUT.into();
    }
    c
}

/// Validates and stores the settings, then opens the chat. Returns the
/// normalised origin, or the reason the address was refused.
// `async` on purpose: building a window from a synchronous command deadlocks on
// Windows (WebView2 needs the event loop the command would be blocking).
#[tauri::command]
async fn save_config(app: AppHandle, state: tauri::State<'_, State>, server_url: String, shortcut: String) -> Result<String, String> {
    let origin = config::normalize_server_url(&server_url)?;
    let sc = shortcut.trim().to_string();
    if !sc.is_empty() && sc.parse::<tauri_plugin_global_shortcut::Shortcut>().is_err() {
        return Err(format!("not a valid shortcut: {sc}"));
    }
    let cfg = Config { server_url: origin.origin().ascii_serialization(), shortcut: sc };
    config::save(&state.path, &cfg)?;
    *state.cfg.lock().unwrap() = cfg;
    // The server may have changed: windows built for the old one are closed.
    for k in [Kind::Chat, Kind::Dashboard, Kind::Quick] {
        if let Some(w) = app.get_webview_window(k.label()) {
            let _ = w.destroy();
        }
    }
    register_shortcut(&app);
    if let Some(w) = app.get_webview_window("setup") {
        let _ = w.hide();
    }
    show(&app, Kind::Chat);
    Ok(origin.origin().ascii_serialization())
}

// ── windows ─────────────────────────────────────────────────────────────────

/// Runs `f` off the event loop's thread. Building a window inside an event
/// handler (tray, shortcut, a webview callback) deadlocks on Windows, so every
/// handler goes through here; macOS gains too, a build inside a WKWebView
/// delegate callback is best avoided.
fn spawn<F: FnOnce() + Send + 'static>(f: F) {
    tauri::async_runtime::spawn(async move { f() });
}

fn server(app: &AppHandle) -> Option<Url> {
    app.state::<State>().cfg.lock().unwrap().server()
}

fn show_setup(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("setup") {
        let _ = w.show();
        let _ = w.set_focus();
        return;
    }
    let built = WebviewWindowBuilder::new(app, "setup", WebviewUrl::App("index.html".into()))
        .title("ERI Desktop")
        .inner_size(460.0, 520.0)
        .resizable(false)
        .build();
    if let Err(e) = built {
        eprintln!("setup window: {e}");
    }
}

fn build(app: &AppHandle, kind: Kind, base: &Url) -> tauri::Result<WebviewWindow> {
    let url = base.join(kind.page()).expect("a known page joins an origin");
    let origin = base.origin();
    let handle = app.clone();
    let quick = kind == Kind::Quick;
    let mut b = WebviewWindowBuilder::new(app, kind.label(), WebviewUrl::External(url))
        .title(match kind {
            Kind::Chat => "ERI Chat",
            Kind::Dashboard => "ERI Brain",
            Kind::Quick => "ERI",
        })
        .inner_size(if quick { 440.0 } else { 1100.0 }, if quick { 640.0 } else { 780.0 })
        .on_new_window(move |url, _features| {
            // `window.open('/', 'eri-dashboard')` from the chat page, and any
            // other link into the dashboard shell: the dashboard window.
            if url.origin() == origin && matches!(url.path(), "/" | "/index.html") {
                let h = handle.clone();
                let to = url.clone();
                spawn(move || focus_dashboard(&h, Some(&to)));
            } else if matches!(url.scheme(), "http" | "https" | "mailto") {
                let _ = handle.opener().open_url(url.as_str(), None::<&str>);
            }
            NewWindowResponse::Deny
        });
    if quick {
        b = b.always_on_top(true).skip_taskbar(true).visible(false);
    }
    let w = b.build()?;
    if quick {
        // A scratch window: it goes away when the person clicks elsewhere.
        let w2 = w.clone();
        w.on_window_event(move |e| {
            if let WindowEvent::Focused(false) = e {
                let _ = w2.hide();
            }
        });
    }
    Ok(w)
}

/// Shows a server window, building it first when needed; the setup page when
/// no server is configured yet.
fn show(app: &AppHandle, kind: Kind) {
    let Some(base) = server(app) else {
        show_setup(app);
        return;
    };
    let w = match app.get_webview_window(kind.label()) {
        Some(w) => w,
        None => match build(app, kind, &base) {
            Ok(w) => w,
            Err(e) => {
                eprintln!("window {}: {e}", kind.label());
                return;
            }
        },
    };
    let _ = w.unminimize();
    let _ = w.show();
    let _ = w.set_focus();
}

fn focus_dashboard(app: &AppHandle, to: Option<&Url>) {
    show(app, Kind::Dashboard);
    // A deep link (`/?settings=…`) navigates the already-open window to it.
    if let (Some(url), Some(w)) = (to, app.get_webview_window(Kind::Dashboard.label())) {
        if url.query().is_some() {
            let _ = w.navigate(url.clone());
        }
    }
}

fn toggle_quick(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(Kind::Quick.label()) {
        if w.is_visible().unwrap_or(false) && w.is_focused().unwrap_or(false) {
            let _ = w.hide();
            return;
        }
    }
    show(app, Kind::Quick);
}

// ── shortcut and tray ───────────────────────────────────────────────────────

/// Registers the quick-chat shortcut. A failure (another app owns the keys, or
/// the text is not a shortcut) is reported and the app carries on: the tray
/// item does the same job.
fn register_shortcut(app: &AppHandle) {
    let text = app.state::<State>().cfg.lock().unwrap().shortcut_or_default().to_string();
    let gs = app.global_shortcut();
    let _ = gs.unregister_all();
    let shortcut: tauri_plugin_global_shortcut::Shortcut = match text.parse() {
        Ok(s) => s,
        Err(e) => {
            eprintln!("shortcut {text:?}: {e}");
            return;
        }
    };
    if let Err(e) = gs.on_shortcut(shortcut, |app, _s, ev| {
        if ev.state() == ShortcutState::Pressed {
            let h = app.clone();
            spawn(move || toggle_quick(&h));
        }
    }) {
        eprintln!("shortcut {text:?} not registered: {e}");
    }
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let item = |id: &str, text: &str| MenuItem::with_id(app, id, text, true, None::<&str>);
    let menu = Menu::with_items(
        app,
        &[
            &item("chat", "Chat")?,
            &item("quick", "Quick chat")?,
            &item("dashboard", "Dashboard")?,
            &PredefinedMenuItem::separator(app)?,
            &item("setup", "Server and shortcut…")?,
            &item("quit", "Quit")?,
        ],
    )?;
    let mut tray = TrayIconBuilder::with_id("main")
        .tooltip("ERI")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, ev| match ev.id().as_ref() {
            "quit" => app.exit(0),
            id => {
                let h = app.clone();
                let id = id.to_string();
                spawn(move || match id.as_str() {
                    "chat" => show(&h, Kind::Chat),
                    "quick" => toggle_quick(&h),
                    "dashboard" => show(&h, Kind::Dashboard),
                    "setup" => show_setup(&h),
                    _ => {}
                });
            }
        })
        .on_tray_icon_event(|tray, ev| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = ev {
                let h = tray.app_handle().clone();
                spawn(move || show(&h, Kind::Chat));
            }
        });
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.build(app)?;
    Ok(())
}

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .invoke_handler(tauri::generate_handler![get_config, save_config])
        .setup(|app| {
            let path = app.path().app_config_dir()?.join("config.json");
            let cfg = config::load(&path);
            app.manage(State { cfg: Mutex::new(cfg), path });
            let handle = app.handle().clone();
            if let Err(e) = build_tray(&handle) {
                eprintln!("tray: {e}");
            }
            register_shortcut(&handle);
            show(&handle, Kind::Chat);
            Ok(())
        })
        // Closing the chat/dashboard window keeps the app in the tray, ready
        // for the shortcut; only «Quit» ends it.
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.label() != "setup" {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building ERI Desktop")
        .run(|_app, _event| {});
}
