//! ERI desktop shell (SPEC §202, split into products by SPEC §289: `product.rs`).
//!
//! Four kinds of window, all built here (which of them an app uses depends on its product:
//! ERI Chat has `chat` + `quick`, ERI Brain has `dashboard`):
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

mod auth;
mod config;
mod product;

use config::Config;
use product::{Main, Product};
use std::path::PathBuf;
use std::sync::Mutex;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};
use tauri_plugin_deep_link::DeepLinkExt;
use tauri_plugin_opener::OpenerExt;

struct State {
    cfg: Mutex<Config>,
    path: PathBuf,
    product: &'static Product,
}

pub(crate) fn product(app: &AppHandle) -> &'static Product {
    app.state::<State>().product
}

/// The product's main window.
fn main_kind(app: &AppHandle) -> Kind {
    match product(app).main {
        Main::Chat => Kind::Chat,
        Main::Dashboard => Kind::Dashboard,
    }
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

/// What the setup page gets: the stored settings plus which app it is (never stored).
#[derive(serde::Serialize)]
struct ConfigView {
    #[serde(flatten)]
    cfg: Config,
    product: &'static str,
    /// Does this app have a quick chat (and so a shortcut to set)?
    quick: bool,
}

#[tauri::command]
fn get_config(state: tauri::State<State>) -> ConfigView {
    let mut c = state.cfg.lock().unwrap().clone();
    if c.server_url.is_empty() {
        // shown, not stored: the person still presses Connect (SPEC §289)
        if let Some(root) = state.path.parent().and_then(|d| d.parent()) {
            let mut ids: Vec<&str> = product::ALL.iter().map(|p| p.identifier).collect();
            ids.push(config::LEGACY_IDENTIFIER);
            c.server_url = config::sibling_server_url(root, state.product.identifier, &ids).unwrap_or_default();
        }
    }
    if c.shortcut.is_empty() {
        c.shortcut = config::DEFAULT_SHORTCUT.into();
    }
    ConfigView { cfg: c, product: state.product.name, quick: state.product.quick }
}

/// Validates and stores the settings, then opens the chat. Returns the
/// normalised origin, or the reason the address was refused.
// `async` on purpose: building a window from a synchronous command deadlocks on
// Windows (WebView2 needs the event loop the command would be blocking).
#[tauri::command]
async fn save_config(app: AppHandle, state: tauri::State<'_, State>, server_url: String, shortcut: String) -> Result<String, String> {
    let origin = config::normalize_server_url(&server_url)?;
    // only the app with a quick chat owns a shortcut
    let sc = if state.product.quick { shortcut.trim().to_string() } else { String::new() };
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
    show(&app, main_kind(&app));
    auth::auto_sign_in(&app);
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

pub(crate) fn server(app: &AppHandle) -> Option<Url> {
    app.state::<State>().cfg.lock().unwrap().server()
}

fn show_setup(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("setup") {
        let _ = w.show();
        let _ = w.set_focus();
        return;
    }
    let built = WebviewWindowBuilder::new(app, "setup", WebviewUrl::App("index.html".into()))
        .title(product(app).name)
        .inner_size(460.0, 520.0)
        .resizable(false)
        .build();
    if let Err(e) = built {
        eprintln!("setup window: {e}");
    }
}

/// Injected in the server windows. Only on the SERVER's own pages (never on the identity provider's login page, which
/// draws itself after the load): a short «404 / not found» page, or one that is still empty a few seconds after the load, gets
/// a message that says what to do (typically the API host was typed instead of the dashboard host). Click it to dismiss.
/// Remote pages have no IPC (by design): the way back is the menu, the app menu's Server… item (⌘,), or the tray item.
fn not_found_guard(origin: &str, name: &str, setup: &str) -> String {
    let js = r#"
(function () {
  var ORIGIN = __ORIGIN__;
  if (location.origin !== ORIGIN) return;
  function show() {
    try {
      var body = document.body;
      if (!body || document.getElementById('eri-guard')) return;
      var text = (body.innerText || '').trim();
      var head = ((document.title || '') + ' ' + text).slice(0, 200);
      var notFound = text.length < 200 && /(^|\b)404(\b|$)|not found/i.test(head);
      var blank = text.length === 0 && !document.querySelector('canvas,img,svg,main,#main,#app,iframe');
      if (!notFound && !blank) return;
      var box = document.createElement('div');
      box.id = 'eri-guard';
      box.setAttribute('style', 'position:fixed;inset:0;z-index:2147483647;display:flex;align-items:center;justify-content:center;background:#0c0d0f;color:#f2f2ef;font:15px -apple-system,system-ui,sans-serif;text-align:center;padding:32px;cursor:pointer');
      var p = document.createElement('p');
      p.setAttribute('style', 'max-width:460px;line-height:1.5');
      p.textContent = 'This address did not return the ERI page. Check the server: use the dashboard address (not the API address). Change it with __NAME__ \u25B8 __SETUP__ (\u2318,) or the icon in the menu bar. (Click to dismiss.)';
      box.appendChild(p);
      box.addEventListener('click', function () { box.remove(); });
      body.appendChild(box);
    } catch (e) { /* never break the page */ }
  }
  window.addEventListener('load', function () { setTimeout(show, 3000); });
})();
"#;
    js.replace("__ORIGIN__", &format!("{:?}", origin)).replace("__NAME__", name).replace("__SETUP__", setup)
}

fn build(app: &AppHandle, kind: Kind, base: &Url) -> tauri::Result<WebviewWindow> {
    let url = base.join(kind.page()).expect("a known page joins an origin");
    let origin = base.origin();
    let origin_string = origin.ascii_serialization();
    let handle = app.clone();
    let (nav_app, nav_base) = (app.clone(), base.clone());
    let sibling_base = base.clone();
    let quick = kind == Kind::Quick;
    let has_dashboard = product(app).has_dashboard();
    let this = product(app);
    let mut b = WebviewWindowBuilder::new(app, kind.label(), WebviewUrl::External(url))
        .title(match kind {
            Kind::Chat | Kind::Dashboard => product(app).name,
            Kind::Quick => "ERI",
        })
        .inner_size(if quick { 440.0 } else { 1100.0 }, if quick { 640.0 } else { 780.0 })
        // the docked history column of the chat (SPEC §291) needs room: never smaller than this
        .min_inner_size(if quick { 360.0 } else { 800.0 }, if quick { 420.0 } else { 560.0 })
        .initialization_script(&not_found_guard(&origin_string, product(app).name, setup_label(product(app))))
        // SPEC §208: a lost session shows up as a redirect to the identity provider; always allowed
        .on_navigation(move |to| {
            auth::on_navigation(&nav_app, &nav_base, to);
            true
        })
        .on_new_window(move |url, _features| {
            // `window.open('/', 'eri-dashboard')` from the chat page, and any
            // other link into the dashboard shell: the dashboard window.
            // SPEC §289.5: a link to a sibling app (ERI Chat's «apps» control, a chat link in ERI Brain)
            if let product::Sibling::To(p) = product::sibling_for(this, &url, &sibling_base) {
                open_sibling(&handle, p, &url);
            // only an app with a dashboard window of its own focuses it; ERI Chat sends the link to the browser
            } else if has_dashboard && url.origin() == origin && matches!(url.path(), "/" | "/index.html") {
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

/// Opens a sibling app through its scheme (`eri-brain://open`: no data in it) and, when that fails (not installed) or the
/// app is only prepared, the same page of the server in the system browser. Never anything but the server's own origin.
/// Launches `p` through its scheme only if it is installed. The opener crate spawns detached, so its `Ok` says nothing about
/// whether any app handles the scheme: macOS is asked through `open`'s exit status, Windows through the registry (a bare
/// ShellExecute of an unknown scheme shows the system's «get an app» dialog). Elsewhere: not launched, the browser it is.
fn launch_installed(_app: &AppHandle, p: &Product) -> bool {
    let link = product::launch_link(p);
    #[cfg(target_os = "macos")]
    {
        std::process::Command::new("/usr/bin/open").arg(&link).status().map(|s| s.success()).unwrap_or(false)
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let known = std::process::Command::new("reg")
            .args(["query", &format!("HKCR\\{}", p.scheme), "/ve"])
            .creation_flags(0x0800_0000) // CREATE_NO_WINDOW
            .status()
            .map(|s| s.success())
            .unwrap_or(false);
        known && _app.opener().open_url(link, None::<&str>).is_ok()
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        let _ = link;
        false
    }
}

fn open_sibling(app: &AppHandle, p: &'static Product, web: &Url) {
    let h = app.clone();
    let web = web.clone();
    spawn(move || {
        if p.shipped && launch_installed(&h, p) {
            return;
        }
        let _ = h.opener().open_url(web.as_str(), None::<&str>);
    });
}

/// An `eri-<this product>://open[?tab=…]` link arrived (the sibling's button, or the OS after a click): show the main
/// window; a section is opened on the dashboard of OUR OWN configured server, never on an address taken from the link.
fn handle_link(app: &AppHandle, raw: &str) {
    let Some(open) = product::parse_link(product(app), raw) else {
        eprintln!("ignored a link that is not a valid open request");
        return;
    };
    let kind = main_kind(app);
    show(app, kind);
    if let (product::Open::Tab(t), Some(base)) = (open, server(app)) {
        if let (Ok(url), Some(w)) = (base.join(&format!("/?tab={t}")), app.get_webview_window(kind.label())) {
            let _ = w.navigate(url);
        }
    }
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
    if !product(app).quick {
        return; // ERI Brain registers nothing: the keys belong to ERI Chat
    }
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

/// One handler for the tray menu and the application menu (same ids).
fn handle_menu(app: &AppHandle, id: &str) {
    if id == "quit" {
        app.exit(0);
        return;
    }
    let h = app.clone();
    let id = id.to_string();
    spawn(move || match id.as_str() {
        "chat" => show(&h, Kind::Chat),
        "quick" => toggle_quick(&h),
        "dashboard" => show(&h, Kind::Dashboard),
        "setup" => show_setup(&h),
        "signin" => auth::sign_in(&h),
        "signout" => auth::sign_out(&h),
        "reload" => auth::reload(&h),
        _ => {}
    });
}

/// The macOS menu bar: without it ⌘, ⌘C ⌘V ⌘Q do nothing and there is no way back to the server
/// settings when a window shows a blank page. «Server and shortcut…» is ⌘,.
fn build_app_menu(app: &AppHandle) -> tauri::Result<()> {
    let p = product(app);
    let item = |id: &str, text: &str, accel: Option<&str>| MenuItem::with_id(app, id, text, true, accel);
    let eri = Submenu::with_items(
        app,
        p.name,
        true,
        &[
            &PredefinedMenuItem::about(app, None, None)?,
            &PredefinedMenuItem::separator(app)?,
            &item("setup", setup_label(p), Some("CmdOrCtrl+,"))?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::hide(app, None)?,
            &PredefinedMenuItem::hide_others(app, None)?,
            &PredefinedMenuItem::separator(app)?,
            &item("quit", &format!("Quit {}", p.name), Some("CmdOrCtrl+Q"))?,
        ],
    )?;
    let edit = Submenu::with_items(
        app,
        "Edit",
        true,
        &[
            &PredefinedMenuItem::undo(app, None)?,
            &PredefinedMenuItem::redo(app, None)?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::cut(app, None)?,
            &PredefinedMenuItem::copy(app, None)?,
            &PredefinedMenuItem::paste(app, None)?,
            &PredefinedMenuItem::select_all(app, None)?,
        ],
    )?;
    let go = match p.main {
        Main::Chat => Submenu::with_items(
            app,
            "Go",
            true,
            &[&item("chat", "Chat", Some("CmdOrCtrl+1"))?, &item("quick", "Quick chat", Some("CmdOrCtrl+3"))?],
        )?,
        Main::Dashboard => Submenu::with_items(app, "Go", true, &[&item("dashboard", "Dashboard", Some("CmdOrCtrl+2"))?])?,
    };
    // SPEC §208: sign in through the system browser (passkeys do not work in this web view)
    let account = Submenu::with_items(
        app,
        "Account",
        true,
        &[
            &item("signin", "Sign in…", Some("CmdOrCtrl+L"))?,
            &item("reload", "Reload", Some("CmdOrCtrl+R"))?,
            &item("signout", "Sign out", None)?,
        ],
    )?;
    let window = Submenu::with_items(
        app,
        "Window",
        true,
        &[&PredefinedMenuItem::minimize(app, None)?, &PredefinedMenuItem::close_window(app, None)?],
    )?;
    app.set_menu(Menu::with_items(app, &[&eri, &edit, &go, &account, &window])?)?;
    Ok(())
}

fn setup_label(p: &Product) -> &'static str {
    if p.quick {
        "Server and shortcut…"
    } else {
        "Server…"
    }
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let item = |id: &str, text: &str| MenuItem::with_id(app, id, text, true, None::<&str>);
    let p = product(app);
    let menu = Menu::new(app)?;
    match p.main {
        Main::Chat => {
            menu.append(&item("chat", "Chat")?)?;
            menu.append(&item("quick", "Quick chat")?)?;
        }
        Main::Dashboard => menu.append(&item("dashboard", "Dashboard")?)?,
    }
    menu.append(&PredefinedMenuItem::separator(app)?)?;
    menu.append(&item("signin", "Sign in…")?)?;
    menu.append(&item("signout", "Sign out")?)?;
    menu.append(&item("setup", setup_label(p))?)?;
    menu.append(&item("quit", "Quit")?)?;
    let mut tray = TrayIconBuilder::with_id("main")
        .tooltip(p.name)
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, ev| handle_menu(app, ev.id().as_ref()))
        .on_tray_icon_event(|tray, ev| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = ev {
                let h = tray.app_handle().clone();
                spawn(move || {
                    let k = main_kind(&h);
                    show(&h, k)
                });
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
        // first: a second launch (a link clicked while the app runs) is forwarded to the running one
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            let h = app.clone();
            spawn(move || {
                let k = main_kind(&h);
                show(&h, k)
            });
        }))
        .plugin(tauri_plugin_deep_link::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .invoke_handler(tauri::generate_handler![get_config, save_config])
        .setup(|app| {
            let path = app.path().app_config_dir()?.join("config.json");
            let cfg = config::load(&path);
            let product = Product::from_identifier(&app.config().identifier);
            app.manage(State { cfg: Mutex::new(cfg), path, product });
            let handle = app.handle().clone();
            if let Err(e) = build_tray(&handle) {
                eprintln!("tray: {e}");
            }
            if let Err(e) = build_app_menu(&handle) {
                eprintln!("menu: {e}");
            }
            app.on_menu_event(|app, ev| handle_menu(app, ev.id().as_ref()));
            register_shortcut(&handle);
            let h2 = handle.clone();
            app.deep_link().on_open_url(move |ev| {
                for u in ev.urls() {
                    let (h, raw) = (h2.clone(), u.to_string());
                    spawn(move || handle_link(&h, &raw));
                }
            });
            show(&handle, main_kind(&handle));
            auth::auto_sign_in(&handle);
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
        .expect("error while building the ERI desktop app")
        .run(|app, event| {
            // macOS: a click on the Dock icon while every window is hidden (the app lives in the tray after a
            // window is closed) must bring the chat back; without this the icon does nothing until the app is quit.
            #[cfg(target_os = "macos")]
            if let tauri::RunEvent::Reopen { has_visible_windows, .. } = event {
                if !has_visible_windows {
                    let h = app.clone();
                    spawn(move || {
                        let k = main_kind(&h);
                        show(&h, k)
                    });
                }
            }
            #[cfg(not(target_os = "macos"))]
            {
                let _ = (app, event);
            }
        });
}
