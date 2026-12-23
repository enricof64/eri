// SPDX-License-Identifier: MPL-2.0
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

mod action_log;
mod auth;
mod computer;
mod computer_policy;
mod computer_ui;
mod config;
mod continuity;
#[cfg(target_os = "macos")]
mod mac_continuity;
mod device_channel;
#[cfg(target_os = "macos")]
mod mac;
#[cfg(target_os = "macos")]
mod mac_notify;
mod notifier;
mod nativemenu;
mod local_model;
mod offline;
mod pill;
mod private_file;
mod product;
mod updater;
mod session_store;

use config::Config;
use product::{Main, Product};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::Instant;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_autostart::ManagerExt as _;
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};
use tauri_plugin_deep_link::DeepLinkExt;
use tauri_plugin_opener::OpenerExt;

struct State {
    cfg: Mutex<Config>,
    path: PathBuf,
    product: &'static Product,
    pill: PillState,
}

/// Live state of the quick chat (SPEC §518). Nothing here is stored.
#[derive(Default)]
struct PillState {
    /// The page said it is in use (a draft, a running answer, a file picker, the microphone): do not hide on blur.
    busy: AtomicBool,
    /// When the pill last appeared (focus churn right after that never hides it).
    shown_at: Mutex<Option<Instant>>,
    /// Why the shortcut is not working, shown in the setup page; empty = it works.
    shortcut_error: Mutex<String>,
    /// Numbering of context deliveries, so the page ignores a repeat.
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    ctx_seq: AtomicU64,
    /// SPEC §560: the person pressed on the bar to move it since it was last placed; only then is its place remembered.
    dragged: AtomicBool,
}

/// SPEC §560: the page of the quick window: the bar (default) or, with the setting `pill_style = "classic"`, the old chat.
pub(crate) fn quick_page(app: &AppHandle) -> &'static str {
    if app.state::<State>().cfg.lock().unwrap().pill_is_bar() {
        "/chat.html?quick=bar"
    } else {
        Kind::Quick.page()
    }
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
    /// SPEC §806.7: the wiki's own window, the server's `wiki.html` (the same module as the Wiki section of Note).
    Wiki,
}

impl Kind {
    fn label(self) -> &'static str {
        match self {
            Kind::Chat => "chat",
            Kind::Dashboard => "dashboard",
            Kind::Quick => "quick",
            Kind::Wiki => "wiki",
        }
    }
    fn page(self) -> &'static str {
        match self {
            Kind::Dashboard => "/",
            Kind::Chat => "/chat.html",
            Kind::Quick => "/chat.html?quick=1",
            Kind::Wiki => "/wiki.html",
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
    /// `chat` | `brain` | `note` | `task`: which icon the page shows.
    product_key: &'static str,
    /// Does this app have a quick chat (and so a shortcut to set)?
    quick: bool,
    /// SPEC §518: launch at login (the OS's own record, not the config file).
    autostart: bool,
    /// Why the shortcut could not be registered (empty = fine).
    shortcut_error: String,
    macos: bool,
    /// macOS: is the app trusted for Accessibility (selected text)?
    accessibility: bool,
}

#[tauri::command]
fn get_config(app: AppHandle, state: tauri::State<State>) -> ConfigView {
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
    ConfigView {
        cfg: c,
        product: state.product.name,
        product_key: state.product.key,
        quick: state.product.quick,
        autostart: state.product.quick && app.autolaunch().is_enabled().unwrap_or(false),
        shortcut_error: state.pill.shortcut_error.lock().unwrap().clone(),
        macos: cfg!(target_os = "macos"),
        accessibility: accessibility_trusted(),
    }
}

fn accessibility_trusted() -> bool {
    #[cfg(target_os = "macos")]
    {
        mac::accessibility_trusted()
    }
    #[cfg(not(target_os = "macos"))]
    {
        false
    }
}

/// The «Grant…» button of the setup page: shows macOS's own Accessibility dialog (the person grants it in System
/// Settings; it cannot be granted from here) and returns whether the app is already trusted. Elsewhere: false.
#[tauri::command]
fn request_accessibility() -> bool {
    #[cfg(target_os = "macos")]
    {
        mac::request_accessibility()
    }
    #[cfg(not(target_os = "macos"))]
    {
        false
    }
}

/// Validates and stores the settings, then opens the chat. Returns the
/// normalised origin, or the reason the address was refused.
// `async` on purpose: building a window from a synchronous command deadlocks on
// Windows (WebView2 needs the event loop the command would be blocking).
#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn save_config(
    app: AppHandle,
    state: tauri::State<'_, State>,
    server_url: String,
    shortcut: String,
    keep_open: Option<bool>,
    remember_position: Option<bool>,
    context: Option<bool>,
    menu_bar_only: Option<bool>,
    autostart: Option<bool>,
    pill_style: Option<String>,
) -> Result<String, String> {
    let origin = config::normalize_server_url(&server_url)?;
    // only the app with a quick chat owns a shortcut
    let sc = if state.product.quick { shortcut.trim().to_string() } else { String::new() };
    if !sc.is_empty() && sc.parse::<tauri_plugin_global_shortcut::Shortcut>().is_err() {
        return Err(format!("not a valid shortcut: {sc}"));
    }
    let old = state.cfg.lock().unwrap().clone();
    let quick = state.product.quick;
    let cfg = Config {
        server_url: origin.origin().ascii_serialization(),
        shortcut: sc,
        // the pill's switches only exist in the app that has a pill; a missing value keeps what was stored
        pill_keep_open: if quick { keep_open.unwrap_or(old.pill_keep_open) } else { false },
        pill_remember_position: if quick { remember_position.unwrap_or(old.pill_remember_position) } else { old.pill_remember_position },
        pill_pos: old.pill_pos,
        pill_context: if quick { context.unwrap_or(old.pill_context) } else { false },
        menu_bar_only: if quick { menu_bar_only.unwrap_or(old.menu_bar_only) } else { false },
        // SPEC §560: only the two known styles are stored
        pill_style: match pill_style.as_deref() {
            Some("classic") if quick => "classic".into(),
            Some("bar") if quick => "bar".into(),
            _ => old.pill_style.clone(),
        },
        pill_bar_pos: old.pill_bar_pos,
        computer_use: old.computer_use,
        computer_level: old.computer_level,
        auto_update: old.auto_update,
        skipped_update: old.skipped_update.clone(),
        notifications: old.notifications,
        notify_poll_seconds: old.notify_poll_seconds,
        native_look: old.native_look,
        zoom: old.zoom,
        handoff: old.handoff,
        spotlight: old.spotlight,
    };
    config::save(&state.path, &cfg)?;
    *state.cfg.lock().unwrap() = cfg;
    if quick {
        if let Some(want) = autostart {
            let al = app.autolaunch();
            let now = al.is_enabled().unwrap_or(false);
            if want != now {
                let r = if want { al.enable() } else { al.disable() };
                if let Err(e) = r {
                    return Err(format!("could not change «launch at login»: {e}"));
                }
            }
        }
    }
    // The server may have changed: windows built for the old one are closed.
    for k in [Kind::Chat, Kind::Dashboard, Kind::Quick, Kind::Wiki] {
        if let Some(w) = app.get_webview_window(k.label()) {
            let _ = w.destroy();
        }
    }
    // A shortcut another app owns is reported here, in the setup page, instead of failing silently (SPEC §518).
    if let Err(e) = register_shortcut(&app) {
        return Err(format!("The server address was saved, but the shortcut does not work: {e}"));
    }
    if let Some(w) = app.get_webview_window("setup") {
        let _ = w.hide();
    }
    show(&app, main_kind(&app));
    auth::auto_sign_in(&app);
    Ok(origin.origin().ascii_serialization())
}

/// Computer use, phase 2: the native channel to the server. It stays idle unless `computer_use` is true in `config.json`.
pub(crate) fn start_device_channel(app: &AppHandle) {
    computer_ui::start(app);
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
    // Debug builds only: `ERI_SETUP_ADV=1` opens the page with the Advanced section unfolded (to look at it without clicking).
    let page = if cfg!(debug_assertions) && std::env::var("ERI_SETUP_ADV").is_ok_and(|v| !v.is_empty()) { "index.html#advanced" } else { "index.html" };
    let tall = if page.ends_with("#advanced") { 1060.0 } else { 700.0 }; // the debug look at the unfolded page needs the room
    #[allow(unused_mut)]
    let mut b = WebviewWindowBuilder::new(app, "setup", WebviewUrl::App(page.into()))
        .title(product(app).name)
        .inner_size(480.0, tall)
        .min_inner_size(420.0, 520.0);
    #[cfg(debug_assertions)]
    if std::env::var("ERI_THEME").as_deref() == Ok("dark") {
        b = b.theme(Some(tauri::Theme::Dark)); // debug only
    }
    let built = b.build();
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
    // SPEC §560: the quick window is the bar unless the setting says «classic»
    let bar = kind == Kind::Quick && app.state::<State>().cfg.lock().unwrap().pill_is_bar();
    // The main window of ERI Note / ERI Task opens its own dashboard section (`/?tab=note`, SPEC §289.5); every other window
    // keeps the kind's fixed page.
    let page: String = if kind == Kind::Quick {
        quick_page(app).to_string()
    } else if kind == Kind::Dashboard && product(app).main == Main::Dashboard {
        product(app).main_path()
    } else {
        kind.page().to_string()
    };
    let url = base.join(&page).expect("a known page joins an origin");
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
            Kind::Wiki => "ERI Wiki",
        })
        .inner_size(
            if bar { pill::BAR_W } else if quick { 440.0 } else { 1100.0 },
            if bar { pill::BAR_MIN_H as f64 } else if quick { 640.0 } else { 780.0 },
        )
        .min_inner_size(
            if bar { pill::BAR_W } else if quick { 360.0 } else { 800.0 },
            // the docked history column of the chat (SPEC §291) needs room: never smaller than this
            if bar { pill::BAR_MIN_H as f64 } else if quick { 420.0 } else { 560.0 },
        )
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
        let title_app = app.clone();
        b = b
            .always_on_top(true)
            .skip_taskbar(true)
            .visible(false)
            // SPEC §518: on every Space (macOS also next to full-screen apps, see `mac::float_over_fullscreen`)
            .visible_on_all_workspaces(true)
            .initialization_script(pill::PILL_SCRIPT)
            // the page reports «in use» / Esc through its title; this app's own script does it, the server page needs no change
            .on_document_title_changed(move |w, title| match pill::parse_report(&title) {
                Some(pill::Report::Busy(b)) => title_app.state::<State>().pill.busy.store(b, Ordering::Relaxed),
                Some(pill::Report::Hide) => hide_quick(&title_app),
                Some(r) => bar_report(&title_app, &w, r),
                None => {}
            });
        if bar {
            // SPEC §560: one bar, no title bar, see-through (macOS: blurred behind it, drawn by the system); the page draws the
            // rounded outline. Moved by the page's own surface (`eri-pill:drag`), so the person can still place it.
            b = b.decorations(false).transparent(true).resizable(false).shadow(true);
            #[cfg(target_os = "macos")]
            {
                use tauri::window::{Effect, EffectState, EffectsBuilder};
                b = b.effects(EffectsBuilder::new().effect(Effect::Popover).state(EffectState::Active).radius(pill::BAR_RADIUS).build());
            }
        }
    }
    if !quick {
        // SPEC §763: the chat page takes files dropped on the conversation (HTML5 drag and drop); Tauri's own drop handler would swallow them
        b = b.disable_drag_drop_handler();
        #[cfg(target_os = "macos")]
        if app.state::<State>().cfg.lock().unwrap().native_look {
            use tauri::window::{Effect, EffectState, EffectsBuilder};
            use tauri::TitleBarStyle;
            // title bar blended into the window (no title text, traffic lights stay), the system's header material behind it
            b = b
                .title_bar_style(TitleBarStyle::Transparent)
                .hidden_title(true)
                .effects(EffectsBuilder::new().effect(Effect::HeaderView).state(EffectState::FollowsWindowActiveState).build());
        }
    }
    let w = b.build()?;
    if !quick {
        let zoom = app.state::<State>().cfg.lock().unwrap().zoom;
        if (zoom - 1.0).abs() > f64::EPSILON {
            let _ = w.set_zoom(zoom);
        }
    }
    if quick {
        let blur_app = app.clone();
        w.on_window_event(move |e| match e {
            // Not a scratch window any more: it hides when the person clicks elsewhere, but not while it is in
            // use (a draft, a running answer, a file picker, the microphone prompt) nor when the setting says to keep it.
            WindowEvent::Focused(false) => {
                let h = blur_app.clone();
                tauri::async_runtime::spawn_blocking(move || {
                    std::thread::sleep(pill::BLUR_SETTLE); // a system dialog takes focus for a moment and gives it back
                    let Some(w) = h.get_webview_window(Kind::Quick.label()) else { return };
                    if w.is_focused().unwrap_or(false) || !w.is_visible().unwrap_or(false) {
                        return;
                    }
                    let st = h.state::<State>();
                    let keep = st.cfg.lock().unwrap().pill_keep_open;
                    let busy = st.pill.busy.load(Ordering::Relaxed);
                    let since = st.pill.shown_at.lock().unwrap().map(|t| t.elapsed()).unwrap_or(std::time::Duration::MAX);
                    if pill::should_hide_on_blur(keep, busy, since) {
                        hide_quick(&h);
                    }
                });
            }
            _ => {}
        });
    }
    Ok(w)
}

/// Opens `page` (a path and query of the server's own origin, from `notifier::link_to_page`) in the main window and brings it forward.
/// Opens `page` (a path and query of the server's own origin) in the main window and brings it forward.
pub(crate) fn open_page(app: &AppHandle, page: &str) {
    let kind = main_kind(app);
    show(app, kind);
    if let (Some(base), Some(w)) = (server(app), app.get_webview_window(kind.label())) {
        if page != "/" {
            if let Ok(url) = base.join(page) {
                let _ = w.navigate(url);
            }
        }
    }
}

/// Hides the quick chat, remembering where it was (when the setting allows).
fn hide_quick(app: &AppHandle) {
    let Some(w) = app.get_webview_window(Kind::Quick.label()) else { return };
    let st = app.state::<State>();
    let (remember, bar) = {
        let cfg = st.cfg.lock().unwrap();
        (cfg.pill_remember_position, cfg.pill_is_bar())
    };
    if remember && w.is_visible().unwrap_or(false) {
        // SPEC §560: the bar remembers its place ONLY when the person moved it; otherwise it always opens at the top centre.
        // The classic window keeps the §518 behaviour.
        let moved = !bar || st.pill.dragged.swap(false, Ordering::Relaxed);
        if let (true, Ok(p)) = (moved, w.outer_position()) {
            let mut cfg = st.cfg.lock().unwrap();
            let slot = if bar { &mut cfg.pill_bar_pos } else { &mut cfg.pill_pos };
            if *slot != Some((p.x, p.y)) {
                *slot = Some((p.x, p.y));
                let _ = config::save(&st.path, &cfg);
            }
        }
    }
    let _ = w.hide();
}

/// What the bar page asked for through its title (SPEC §560); every value was validated by `pill::parse_report`.
fn bar_report(app: &AppHandle, w: &WebviewWindow, r: pill::Report) {
    match r {
        pill::Report::Height(h) => {
            // grows downward from the top edge; only the bar (a classic window has its own size)
            if app.state::<State>().cfg.lock().unwrap().pill_is_bar() {
                let _ = w.set_size(tauri::LogicalSize::new(pill::BAR_W, h as f64));
            }
        }
        pill::Report::Drag => {
            if w.start_dragging().is_ok() {
                app.state::<State>().pill.dragged.store(true, Ordering::Relaxed);
            }
        }
        pill::Report::OpenBig(id) => {
            hide_quick(app);
            let h = app.clone();
            spawn(move || {
                show(&h, main_kind(&h));
                // the same conversation in the big window (`?c=` is the page's own link format)
                if let (Some(id), Some(base), Some(main)) = (id, server(&h), h.get_webview_window(main_kind(&h).label())) {
                    if let Ok(url) = base.join(&format!("/chat.html?c={id}")) {
                        let _ = main.navigate(url);
                    }
                }
            });
        }
        pill::Report::Legacy => {
            // an older server page does not draw the bar: give the window its frame back instead of leaving a bare rectangle
            let _ = w.set_decorations(true);
            let _ = w.set_resizable(true);
            let _ = w.set_size(tauri::LogicalSize::new(440.0, 640.0));
        }
        pill::Report::Busy(_) | pill::Report::Hide => {}
    }
}

/// Puts the quick chat where it belongs before it is shown: the remembered position while it is still on a monitor,
/// otherwise centred on the monitor under the cursor.
fn place_quick(app: &AppHandle, w: &WebviewWindow) {
    let Ok(mons) = w.available_monitors() else { return };
    let rects: Vec<pill::Rect> = mons
        .iter()
        .map(|m| pill::Rect { x: m.position().x, y: m.position().y, w: m.size().width as i32, h: m.size().height as i32 })
        .collect();
    let size = w.outer_size().map(|s| (s.width as i32, s.height as i32)).unwrap_or((440, 640));
    let cursor = app.cursor_position().ok().map(|c| (c.x as i32, c.y as i32));
    let (remembered, remember, bar) = {
        let st = app.state::<State>();
        let cfg = st.cfg.lock().unwrap();
        (if cfg.pill_is_bar() { cfg.pill_bar_pos } else { cfg.pill_pos }, cfg.pill_remember_position, cfg.pill_is_bar())
    };
    let spot = if bar {
        pill::bar_position(&rects, remembered, remember, cursor, size)
    } else {
        pill::choose_position(&rects, remembered, remember, cursor, size)
    };
    if let Some((x, y)) = spot {
        let _ = w.set_position(tauri::PhysicalPosition::new(x, y));
    }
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
        // SPEC §765: the server does not answer and there is a saved copy: the read-only window instead of an error page
        None if kind == main_kind(app) && !offline::reachable(&base) && offline::has_copy(app) => {
            offline::show_window(app);
            return;
        }
        None => match build(app, kind, &base) {
            Ok(w) => w,
            Err(e) => {
                eprintln!("window {}: {e}", kind.label());
                return;
            }
        },
    };
    let _ = w.unminimize();
    if kind == Kind::Quick {
        let st = app.state::<State>();
        *st.pill.shown_at.lock().unwrap() = Some(Instant::now());
        st.pill.busy.store(false, Ordering::Relaxed); // the page re-reports within 400 ms
        place_quick(app, &w);
        #[cfg(target_os = "macos")]
        {
            let w2 = w.clone();
            let _ = app.run_on_main_thread(move || mac::float_over_fullscreen(&w2));
        }
    }
    let _ = w.show();
    let _ = w.set_focus();
}

/// The product's main window (used when the offline window finds the server again).
pub(crate) fn open_main(app: &AppHandle) {
    show(app, main_kind(app));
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
        let visible = w.is_visible().unwrap_or(false);
        if visible && w.is_focused().unwrap_or(false) {
            hide_quick(app);
            return;
        }
        if visible {
            // open but behind another app (kept open, or busy): the shortcut brings it back, a second press hides it
            let _ = w.set_focus();
            return;
        }
    }
    // The context is read BEFORE the pill takes focus (afterwards the front app is this one), and only if the person
    // turned it on in the settings.
    let ctx = capture_context(app);
    show(app, Kind::Quick);
    if let Some(json) = ctx {
        send_context(app, json);
    }
}

/// The front app's name and the selected text, as the JSON the page's chips take. Off unless the person enabled it
/// (SPEC §518); only macOS has it so far, and the selection needs the Accessibility permission.
fn capture_context(app: &AppHandle) -> Option<String> {
    if !app.state::<State>().cfg.lock().unwrap().pill_context {
        return None;
    }
    #[cfg(target_os = "macos")]
    {
        let (name, bundle) = mac::front_app()?;
        if pill::app_denied(&name, &bundle) {
            return None;
        }
        let sel = mac::selected_text();
        let seq = app.state::<State>().pill.ctx_seq.fetch_add(1, Ordering::Relaxed) + 1;
        Some(pill::context_json(seq, Some(&name).filter(|n| !n.is_empty()).map(|s| s.as_str()), sel.as_deref()))
    }
    #[cfg(not(target_os = "macos"))]
    {
        None
    }
}

/// Hands the context to the quick chat. A page that is still loading misses the first call, so it is repeated; the page
/// ignores a repeated `seq`.
fn send_context(app: &AppHandle, json: String) {
    let h = app.clone();
    spawn(move || {
        let script = pill::context_script(&json);
        for wait in [150u64, 1200, 3000] {
            std::thread::sleep(std::time::Duration::from_millis(wait));
            if let Some(w) = h.get_webview_window(Kind::Quick.label()) {
                let _ = w.eval(&script);
            }
        }
    });
}

// ── shortcut and tray ───────────────────────────────────────────────────────

/// Registers the quick-chat shortcut. A failure (another app owns the keys, or
/// the text is not a shortcut) is reported and the app carries on: the tray
/// item does the same job.
fn register_shortcut(app: &AppHandle) -> Result<(), String> {
    let r = register_pill_shortcut(app);
    computer_ui::register_stop(app); // after the pill's, which starts with `unregister_all`
    r
}

fn register_pill_shortcut(app: &AppHandle) -> Result<(), String> {
    if !product(app).quick {
        return Ok(()); // ERI Brain registers nothing: the keys belong to ERI Chat
    }
    let text = app.state::<State>().cfg.lock().unwrap().shortcut_or_default().to_string();
    let gs = app.global_shortcut();
    let _ = gs.unregister_all();
    let result = text
        .parse::<tauri_plugin_global_shortcut::Shortcut>()
        .map_err(|e| format!("{text:?} is not a valid shortcut ({e})"))
        .and_then(|shortcut| {
            gs.on_shortcut(shortcut, |app, _s, ev| {
                if ev.state() == ShortcutState::Pressed {
                    let h = app.clone();
                    spawn(move || toggle_quick(&h));
                }
            })
            .map_err(|e| format!("{text} could not be registered: probably another app already uses it ({e}). The tray item «Quick chat» still works"))
        });
    // kept for the setup page (which used to learn nothing: the failure only went to stderr)
    *app.state::<State>().pill.shortcut_error.lock().unwrap() = result.clone().err().unwrap_or_default();
    if let Err(e) = &result {
        eprintln!("shortcut: {e}");
    }
    result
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
        "wiki" => show(&h, Kind::Wiki),
        "setup" => show_setup(&h),
        "computer_stop" => computer_ui::stop_now(&h),
        "signin" => auth::sign_in(&h),
        "signout" => auth::sign_out(&h),
        "update" => updater::check_now(&h),
        "read_all" => notifier::mark_all_read(&h),
        "zoom_in" => nativemenu::zoom(&h, 1),
        "zoom_out" => nativemenu::zoom(&h, -1),
        "zoom_reset" => nativemenu::zoom(&h, 0),
        "help_site" | "help_issue" => nativemenu::open_help(&h, &id),
        "offline" => offline::show_window(&h),
        "local" => local_model::show_window(&h),
        "reload" => auth::reload(&h),
        _ => {}
    });
}

/// The menu bar (SPEC §763): App, Edit, View, Go, Account, Window, Help. Without it ⌘, ⌘C ⌘V ⌘Q do nothing and there is no way back to
/// the server settings when a window shows a blank page. «Server and shortcut…» is ⌘,.
fn build_app_menu(app: &AppHandle) -> tauri::Result<()> {
    let p = product(app);
    let item = |id: &str, text: &str, accel: Option<&str>| MenuItem::with_id(app, id, text, true, accel);
    let sep = || PredefinedMenuItem::separator(app);
    let eri = Submenu::with_items(
        app,
        p.name,
        true,
        &[
            &PredefinedMenuItem::about(app, None, None)?,
            &sep()?,
            &item("update", "Check for Updates…", None)?,
            &sep()?,
            &item("setup", setup_label(p), Some("CmdOrCtrl+,"))?,
            &sep()?,
            #[cfg(target_os = "macos")]
            &PredefinedMenuItem::services(app, None)?,
            #[cfg(target_os = "macos")]
            &sep()?,
            &PredefinedMenuItem::hide(app, None)?,
            &PredefinedMenuItem::hide_others(app, None)?,
            #[cfg(target_os = "macos")]
            &PredefinedMenuItem::show_all(app, None)?,
            &sep()?,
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
            &sep()?,
            &PredefinedMenuItem::cut(app, None)?,
            &PredefinedMenuItem::copy(app, None)?,
            &PredefinedMenuItem::paste(app, None)?,
            &PredefinedMenuItem::select_all(app, None)?,
        ],
    )?;
    let view = Submenu::with_items(
        app,
        "View",
        true,
        &[
            &item("reload", "Reload", Some("CmdOrCtrl+R"))?,
            &item("offline", "Offline Copy (read-only)", None)?,
            &item("local", "Chat with a Model on This Computer…", None)?,
            &sep()?,
            &item("zoom_in", "Zoom In", Some("CmdOrCtrl+="))?,
            &item("zoom_out", "Zoom Out", Some("CmdOrCtrl+-"))?,
            &item("zoom_reset", "Actual Size", Some("CmdOrCtrl+0"))?,
            &sep()?,
            &PredefinedMenuItem::fullscreen(app, None)?,
        ],
    )?;
    let go = match p.main {
        Main::Chat => Submenu::with_items(
            app,
            "Go",
            true,
            &[
                &item("chat", "Chat", Some("CmdOrCtrl+1"))?,
                &item("quick", "Quick chat", Some("CmdOrCtrl+3"))?,
                &item("wiki", "Wiki window", Some("CmdOrCtrl+4"))?,
            ],
        )?,
        Main::Dashboard => Submenu::with_items(
            app,
            "Go",
            true,
            &[&item("dashboard", "Dashboard", Some("CmdOrCtrl+2"))?, &item("wiki", "Wiki window", Some("CmdOrCtrl+4"))?],
        )?,
    };
    // SPEC §208: sign in through the system browser (passkeys do not work in this web view)
    let account = Submenu::with_items(
        app,
        "Account",
        true,
        &[
            &item("signin", "Sign in…", Some("CmdOrCtrl+L"))?,
            &item("signout", "Sign out", None)?,
            &sep()?,
            &item("read_all", "Mark all notifications as read", None)?,
        ],
    )?;
    let window = Submenu::with_items(
        app,
        "Window",
        true,
        &[&PredefinedMenuItem::minimize(app, None)?, &PredefinedMenuItem::maximize(app, None)?, &sep()?, &PredefinedMenuItem::close_window(app, None)?],
    )?;
    let help = Submenu::with_items(
        app,
        "Help",
        true,
        &[&item("help_site", "ERI on GitHub", None)?, &item("help_issue", "Report an Issue…", None)?],
    )?;
    #[cfg(target_os = "macos")]
    {
        // the system adds its own entries (window list, the Help search field) to these two
        let _ = window.set_as_windows_menu_for_nsapp();
        let _ = help.set_as_help_menu_for_nsapp();
    }
    app.set_menu(Menu::with_items(app, &[&eri, &edit, &view, &go, &account, &window, &help])?)?;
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
    menu.append(&item("computer_stop", "STOP ERI NOW (computer use)")?)?;
    menu.append(&item("local", "Model on this computer…")?)?;
    menu.append(&item("signin", "Sign in…")?)?;
    menu.append(&item("read_all", "Mark all notifications as read")?)?;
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
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(notifier::plugin())
        .plugin(
            tauri_plugin_window_state::Builder::new()
                .with_denylist(&["quick", "setup", "approve", "indicator", "update"])
                .with_state_flags(tauri_plugin_window_state::StateFlags::SIZE | tauri_plugin_window_state::StateFlags::POSITION | tauri_plugin_window_state::StateFlags::MAXIMIZED | tauri_plugin_window_state::StateFlags::FULLSCREEN)
                .build(),
        )
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        // SPEC §518: launch at login is OFF until the person turns it on in the settings (nothing here enables it);
        // an app started that way gets `--autostart` and stays in the tray
        .plugin(tauri_plugin_autostart::init(tauri_plugin_autostart::MacosLauncher::LaunchAgent, Some(vec!["--autostart"])))
        .invoke_handler(tauri::generate_handler![get_config, save_config, request_accessibility, computer_ui::get_computer, computer_ui::set_computer, computer_ui::rearm_computer, computer_ui::get_pending, computer_ui::answer_approval, updater::update_state, updater::update_answer, offline::offline_overview, offline::offline_conversation, offline::offline_note, offline::offline_retry, local_model::local_state, local_model::local_detect, local_model::local_save_source, local_model::local_remove_source, local_model::local_consent, local_model::local_set_last, local_model::local_chat, local_model::local_stop, local_model::local_open_server, local_model::local_open, local_model::local_set_budget, local_model::local_launch_state, local_model::local_launch_set, local_model::local_launch_start, local_model::local_launch_stop, local_model::local_check_model])
        .setup(|app| {
            let path = app.path().app_config_dir()?.join("config.json");
            let cfg = config::load(&path);
            #[allow(unused_mut)]
            let mut product = Product::from_identifier(&app.config().identifier);
            // Debug builds only: `ERI_PRODUCT=chat|brain|note|task` runs a throwaway build (own identifier) with another product's behaviour.
            #[cfg(debug_assertions)]
            if let Ok(k) = std::env::var("ERI_PRODUCT") {
                if let Some(p) = product::ALL.iter().copied().find(|p| p.key == k) {
                    product = p;
                }
            }
            let menu_bar_only = cfg.menu_bar_only;
            app.manage(State { cfg: Mutex::new(cfg), path, product, pill: PillState::default() });
            #[cfg(target_os = "macos")]
            if menu_bar_only {
                app.set_activation_policy(tauri::ActivationPolicy::Accessory);
            }
            #[cfg(not(target_os = "macos"))]
            let _ = menu_bar_only;
            let handle = app.handle().clone();
            if let Err(e) = build_tray(&handle) {
                eprintln!("tray: {e}");
            }
            if let Err(e) = build_app_menu(&handle) {
                eprintln!("menu: {e}");
            }
            app.on_menu_event(|app, ev| handle_menu(app, ev.id().as_ref()));
            let _ = register_shortcut(&handle); // the error is kept in the state and shown in the setup page
            let h2 = handle.clone();
            app.deep_link().on_open_url(move |ev| {
                for u in ev.urls() {
                    let (h, raw) = (h2.clone(), u.to_string());
                    spawn(move || handle_link(&h, &raw));
                }
            });
            // Started by the OS at login: stay in the tray (the shortcut and the tray item open things), unless
            // there is no server yet, where the setup page is the only useful thing to show.
            let at_login = std::env::args().any(|a| a == "--autostart");
            if !(at_login && server(&handle).is_some()) {
                show(&handle, main_kind(&handle));
            }
            session_store::start(&handle); // SPEC §764: before the sign-in check decides the session is gone
            auth::auto_sign_in(&handle);
            start_device_channel(&handle);
            updater::start(&handle);
            notifier::start(&handle);
            offline::start(&handle);
            continuity::remember_app(&handle);
            continuity::start(&handle);
            Ok(())
        })
        // Closing the chat/dashboard window keeps the app in the tray, ready
        // for the shortcut; only «Quit» ends it.
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == "update" {
                    if !updater::may_close() {
                        api.prevent_close();
                    }
                } else if window.label() != "setup" {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building the ERI desktop app")
        .run(|app, event| {
            // SPEC §789.13: a llama-server this app started does not outlive it
            if matches!(event, tauri::RunEvent::Exit) {
                local_model::launcher_stop();
            }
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
