// SPDX-License-Identifier: MPL-2.0
//! Computer use, phase 3b: the native pieces around `computer.rs` that need a window system: the approval window, the indicator, the
//! STOP tray item and shortcut, the lock/idle poller, and the commands of the settings page. Written and compiled, NOT run in a GUI
//! session by the authors (the Mac was locked): see the SPEC's checklist.
//!
//! Remote pages still get no IPC. `approve.html` and `indicator.html` are bundled pages of this app; the approval window's capability grants
//! it two commands (`get_pending`, `answer_approval`) and nothing else, the indicator has no capability at all.

use crate::computer::{self, Approver, Controller, Env, Request, Verdict};
use crate::computer_policy::Level;
use crate::config;
use crate::device_channel;
use serde::Serialize;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{channel, Sender};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

/// Not "Force Quit" (Cmd+Opt+Esc): Control+Option+Command+Period.
pub const STOP_SHORTCUT: &str = "Ctrl+Alt+Super+Period";
const INDICATOR_MIN_MS: u64 = 3000;

static CTL: OnceLock<Arc<Controller>> = OnceLock::new();
static APPROVER: OnceLock<Arc<WindowApprover>> = OnceLock::new();
static LOCKED: AtomicBool = AtomicBool::new(false);
static INDICATOR_GEN: AtomicU64 = AtomicU64::new(0);

pub fn controller() -> Option<&'static Arc<Controller>> {
    CTL.get()
}

// ── approval window ─────────────────────────────────────────────────────────

struct Waiting {
    req: Request,
    tx: Sender<Verdict>,
}

pub struct WindowApprover {
    app: AppHandle,
    waiting: Mutex<Vec<Waiting>>,
}

impl WindowApprover {
    fn show(&self) {
        let app = self.app.clone();
        tauri::async_runtime::spawn(async move {
            if let Some(w) = app.get_webview_window("approve") {
                let _ = w.show();
                let _ = w.set_focus();
                return;
            }
            let built = WebviewWindowBuilder::new(&app, "approve", WebviewUrl::App("approve.html".into()))
                .title("ERI wants to act on this computer")
                .inner_size(480.0, 340.0)
                .resizable(false)
                .always_on_top(true)
                .visible_on_all_workspaces(true)
                .focused(true)
                .center()
                .build();
            match built {
                Ok(w) => {
                    // closing the window with the red button is a «no» for everything that is open
                    w.on_window_event(|ev| {
                        if matches!(ev, tauri::WindowEvent::CloseRequested { .. }) {
                            if let Some(a) = APPROVER.get() {
                                a.answer_all(Verdict::Deny);
                            }
                        }
                    });
                }
                Err(e) => eprintln!("approval window: {e}"),
            }
        });
    }

    fn hide_if_idle(&self) {
        if self.waiting.lock().unwrap().is_empty() {
            if let Some(w) = self.app.get_webview_window("approve") {
                let _ = w.hide();
            }
        }
    }

    pub fn pending(&self) -> Vec<Request> {
        self.waiting.lock().unwrap().iter().map(|w| w.req.clone()).collect()
    }

    /// The person's button. An unknown id (already answered, timed out, cancelled) does nothing.
    pub fn answer(&self, id: &str, v: Verdict) -> bool {
        let found = {
            let mut g = self.waiting.lock().unwrap();
            g.iter().position(|w| w.req.id == id).map(|i| g.remove(i))
        };
        let ok = found.is_some();
        if let Some(w) = found {
            let _ = w.tx.send(v);
        }
        self.hide_if_idle();
        ok
    }

    pub fn answer_all(&self, v: Verdict) {
        let all: Vec<Waiting> = std::mem::take(&mut *self.waiting.lock().unwrap());
        for w in all {
            let _ = w.tx.send(v.clone());
        }
        self.hide_if_idle();
    }
}

impl Approver for WindowApprover {
    fn ask(&self, r: &Request) -> Verdict {
        let (tx, rx) = channel();
        self.waiting.lock().unwrap().push(Waiting { req: r.clone(), tx });
        self.show();
        let v = rx.recv_timeout(Duration::from_secs(crate::computer_policy::APPROVAL_TIMEOUT_S)).unwrap_or(Verdict::Expired);
        // timed out: take our entry out (the button path already did)
        self.waiting.lock().unwrap().retain(|w| w.req.id != r.id);
        self.hide_if_idle();
        v
    }
    fn cancel(&self, id: &str) {
        self.answer(id, Verdict::Expired);
    }
    fn dismiss_all(&self) {
        self.answer_all(Verdict::Deny);
    }
}

#[tauri::command]
pub fn get_pending() -> Vec<Request> {
    APPROVER.get().map(|a| a.pending()).unwrap_or_default()
}

/// `decision`: `once`, `day` (remember 24 h), `deny`, `stop`. Anything else is a no.
#[tauri::command]
pub fn answer_approval(id: String, decision: String) -> bool {
    let v = match decision.as_str() {
        "once" => Verdict::Allow { remember: false },
        "day" => Verdict::Allow { remember: true },
        "stop" => Verdict::DenyAndStop,
        _ => Verdict::Deny,
    };
    APPROVER.get().map(|a| a.answer(&id, v)).unwrap_or(false)
}

// ── environment ─────────────────────────────────────────────────────────────

struct AppEnv {
    app: AppHandle,
}

impl Env for AppEnv {
    fn now(&self) -> u64 {
        std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
    }
    fn level(&self) -> Level {
        let c = self.app.state::<crate::State>().cfg.lock().unwrap().clone();
        if c.computer_use { Level::from_u8(c.computer_level) } else { Level::Off }
    }
    fn config_path(&self) -> PathBuf {
        self.app.state::<crate::State>().path.clone()
    }
    fn locked(&self) -> bool {
        LOCKED.load(Ordering::SeqCst)
    }
    fn switched_off_by_stop(&self) {
        set_switch(&self.app, false);
        update_tooltip(&self.app);
    }
    fn activity(&self, running: bool) {
        indicator(&self.app, running);
    }
}

fn set_switch(app: &AppHandle, on: bool) {
    let st = app.state::<crate::State>();
    let mut cfg = st.cfg.lock().unwrap();
    cfg.computer_use = on;
    let _ = config::save(&st.path, &cfg);
}

// ── indicator ───────────────────────────────────────────────────────────────

fn indicator(app: &AppHandle, running: bool) {
    let gen = INDICATOR_GEN.fetch_add(1, Ordering::SeqCst) + 1;
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        if running {
            if let Some(w) = app.get_webview_window("indicator") {
                let _ = w.show();
                return;
            }
            let built = WebviewWindowBuilder::new(&app, "indicator", WebviewUrl::App("indicator.html".into()))
                .title("ERI is using this computer")
                .inner_size(520.0, 46.0)
                .position(200.0, 8.0)
                .decorations(false)
                .resizable(false)
                .always_on_top(true)
                .visible_on_all_workspaces(true)
                .skip_taskbar(true)
                .focused(false)
                .build();
            match built {
                Ok(w) => {
                    let _ = w.set_ignore_cursor_events(true);
                }
                Err(e) => eprintln!("indicator: {e}"),
            }
        } else {
            tokio_sleep(INDICATOR_MIN_MS).await;
            if INDICATOR_GEN.load(Ordering::SeqCst) == gen {
                if let Some(w) = app.get_webview_window("indicator") {
                    let _ = w.hide();
                }
            }
        }
    });
}

async fn tokio_sleep(ms: u64) {
    // a thread sleep inside the async runtime's blocking-friendly spawn: the pool is not starved by one short sleep
    let _ = tauri::async_runtime::spawn_blocking(move || std::thread::sleep(Duration::from_millis(ms))).await;
}

pub fn update_tooltip(app: &AppHandle) {
    let (name, on, level, engaged) = {
        let st = app.state::<crate::State>();
        let c = st.cfg.lock().unwrap();
        (st.product.name, c.computer_use, c.computer_level, controller().is_some_and(|c| c.kill.engaged()))
    };
    let text = if engaged {
        format!("{name} - computer use STOPPED (re-arm it in Settings)")
    } else if on {
        format!("{name} - computer use ON (level {level}), stop: Ctrl+Option+Cmd+.")
    } else {
        name.to_string()
    };
    if let Some(t) = app.tray_by_id("main") {
        let _ = t.set_tooltip(Some(text));
    }
}

// ── stop ────────────────────────────────────────────────────────────────────

pub fn stop_now(app: &AppHandle) {
    if let Some(c) = controller() {
        c.stop();
    }
    update_tooltip(app);
}

/// The global STOP shortcut. Called after the pill's shortcut is (re)registered (that one starts with `unregister_all`).
pub fn register_stop(app: &AppHandle) {
    let gs = app.global_shortcut();
    match STOP_SHORTCUT.parse::<tauri_plugin_global_shortcut::Shortcut>() {
        Ok(sc) => {
            if let Err(e) = gs.on_shortcut(sc, |app, _s, ev| {
                if ev.state() == ShortcutState::Pressed {
                    stop_now(app);
                }
            }) {
                eprintln!("stop shortcut: {e}");
            }
        }
        Err(e) => eprintln!("stop shortcut: {e}"),
    }
}

// ── start ───────────────────────────────────────────────────────────────────

/// Builds the controller, starts the channel loop (idle unless the person's switch is on) and the lock/idle poller.
pub fn start(app: &AppHandle) {
    let approver = Arc::new(WindowApprover { app: app.clone(), waiting: Mutex::default() });
    let ctl = Arc::new(Controller::new(approver.clone(), Arc::new(AppEnv { app: app.clone() })));
    let _ = APPROVER.set(approver);
    let _ = CTL.set(ctl.clone());
    let h = app.clone();
    device_channel::start(
        move || {
            let st = h.state::<crate::State>();
            let cfg = st.cfg.lock().unwrap();
            (st.path.clone(), cfg.server(), cfg.computer_use)
        },
        ctl.clone(),
    );
    let h = app.clone();
    std::thread::spawn(move || {
        let mut watch = computer::LockWatch::default();
        loop {
            std::thread::sleep(Duration::from_secs(2));
            #[cfg(target_os = "macos")]
            let (locked, idle) = (crate::mac::screen_locked(), crate::mac::idle_seconds());
            #[cfg(not(target_os = "macos"))]
            let (locked, idle): (bool, Option<u64>) = (false, None);
            LOCKED.store(locked, Ordering::SeqCst);
            if watch.update(locked) == computer::Transition::Locked {
                ctl.on_lock();
            }
            let level = AppEnv { app: h.clone() }.level();
            if computer::idle_should_stop(level, idle) {
                // an idle computer: switched off (not the kill switch: coming back and switching on again is enough)
                ctl.on_lock();
                set_switch(&h, false);
                update_tooltip(&h);
            }
        }
    });
    update_tooltip(app);
}

// ── settings page commands ──────────────────────────────────────────────────

#[derive(Serialize)]
pub struct ComputerView {
    enabled: bool,
    level: u8,
    stopped: bool,
    has_grant: bool,
    locked: bool,
    stop_shortcut: &'static str,
    recent: Vec<crate::action_log::Entry>,
}

#[tauri::command]
pub fn get_computer(app: AppHandle) -> ComputerView {
    let st = app.state::<crate::State>();
    let cfg = st.cfg.lock().unwrap().clone();
    let origin = cfg.server().map(|u| u.origin().ascii_serialization()).unwrap_or_default();
    ComputerView {
        enabled: cfg.computer_use,
        level: cfg.computer_level.clamp(1, 3),
        stopped: controller().is_some_and(|c| c.kill.engaged()),
        has_grant: device_channel::load_grant(&st.path, &origin).is_some(),
        locked: LOCKED.load(Ordering::SeqCst),
        stop_shortcut: STOP_SHORTCUT,
        recent: crate::action_log::recent(&st.path, 20),
    }
}

/// The native switch. Refused while the kill switch is engaged (re-arm first, on purpose) and when no sign-in has produced a grant.
#[tauri::command]
pub fn set_computer(app: AppHandle, enabled: bool, level: u8) -> Result<(), String> {
    let st = app.state::<crate::State>();
    if enabled {
        if controller().is_some_and(|c| c.kill.engaged()) {
            return Err("ERI was stopped: press Re-arm first".into());
        }
        let origin = st.cfg.lock().unwrap().server().map(|u| u.origin().ascii_serialization()).unwrap_or_default();
        if device_channel::load_grant(&st.path, &origin).is_none() {
            return Err("No device grant yet: sign in again (and the server must have computer use switched on)".into());
        }
    }
    {
        let mut cfg = st.cfg.lock().unwrap();
        cfg.computer_use = enabled;
        cfg.computer_level = level.clamp(1, 3);
        config::save(&st.path, &cfg)?;
    }
    if !enabled {
        if let Some(c) = controller() {
            c.on_lock(); // forget every remembered yes, close every question
        }
    }
    update_tooltip(&app);
    Ok(())
}

#[tauri::command]
pub fn rearm_computer(app: AppHandle) {
    if let Some(c) = controller() {
        c.kill.rearm();
    }
    update_tooltip(&app);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_stop_shortcut_parses_and_is_not_force_quit() {
        let sc = STOP_SHORTCUT.parse::<tauri_plugin_global_shortcut::Shortcut>();
        assert!(sc.is_ok(), "{sc:?}");
        assert!(!STOP_SHORTCUT.contains("Escape") && !STOP_SHORTCUT.contains("Esc"));
    }

    #[test]
    fn capabilities_are_narrow() {
        let read = |f: &str| serde_json::from_str::<serde_json::Value>(&std::fs::read_to_string(format!("{}/capabilities/{f}", env!("CARGO_MANIFEST_DIR"))).unwrap()).unwrap();
        let a = read("approve.json");
        assert_eq!(a["windows"], serde_json::json!(["approve"]));
        assert_eq!(a["permissions"], serde_json::json!(["allow-get-pending", "allow-answer-approval"]));
        let s = read("setup.json");
        assert_eq!(s["windows"], serde_json::json!(["setup"]));
        for f in ["approve.json", "setup.json"] {
            assert!(read(f).get("remote").is_none(), "{f}: remote pages must never get IPC");
        }
        // the indicator window has no capability file at all
        assert!(!std::path::Path::new(&format!("{}/capabilities/indicator.json", env!("CARGO_MANIFEST_DIR"))).exists());
    }

    #[test]
    fn the_bundled_pages_never_inject_html() {
        let ui = format!("{}/../ui/", env!("CARGO_MANIFEST_DIR"));
        for f in ["approve.js", "setup.js", "update.js"] {
            let js = std::fs::read_to_string(format!("{ui}{f}")).unwrap();
            assert!(!js.contains("innerHTML") && !js.contains("insertAdjacentHTML") && !js.contains("eval("), "{f}");
        }
    }
}
