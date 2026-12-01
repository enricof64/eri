// SPDX-License-Identifier: AGPL-3.0-only
//! A model of this computer or the person's own API account, with or without the ERI server (SPEC §789).
//!
//! The bundled page `ui/local.html` (window label `local`, the only one with these commands) talks to the pure modules above through the commands
//! below. The HTTP is here in Rust so a key never enters the web view (the page can write one and ask whether one exists, never read it) and
//! the web view's CORS / mixed-content rules do not matter. Not run in CI: the pure parts are unit-tested; the commands and the window are
//! checked on a Mac (SPEC §789.12).

pub mod budget;
pub mod chat;
pub mod keys;
pub mod launcher;
pub mod probe;
pub mod sources;
use self::chat::{ErrKind, Gate, Msg};
use self::keys::KeyStore;
use self::sources::{Source, Where};
use serde::Serialize;
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use tauri::ipc::Channel;
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindowBuilder};

/// A model that does not say its context, behind a provider: large enough not to trim a normal conversation.
const API_DEFAULT_CTX: u64 = 100_000;

/// One writer at a time to `local-models.json`.
static FILE_LOCK: Mutex<()> = Mutex::new(());
static TURNS: OnceLock<Mutex<HashMap<String, Arc<AtomicBool>>>> = OnceLock::new();
/// conversation id -> (dollars, turns) of this run; the window's own conversations, nothing is stored.
static CONVS: OnceLock<Mutex<HashMap<String, (f64, u32)>>> = OnceLock::new();

fn turns() -> &'static Mutex<HashMap<String, Arc<AtomicBool>>> {
    TURNS.get_or_init(Default::default)
}
fn convs() -> &'static Mutex<HashMap<String, (f64, u32)>> {
    CONVS.get_or_init(Default::default)
}

fn now_unix() -> i64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0)
}

fn config_path(app: &AppHandle) -> std::path::PathBuf {
    app.state::<crate::State>().path.clone()
}

#[cfg(any(target_os = "macos", windows))]
struct Sys(crate::session_store::SystemVault);

#[cfg(any(target_os = "macos", windows))]
impl KeyStore for Sys {
    fn get(&self, id: &str) -> Result<Option<String>, String> {
        crate::session_store::Vault::get(&self.0, &keys::entry_name(id))
    }
    fn set(&self, id: &str, key: &str) -> Result<(), String> {
        crate::session_store::Vault::set(&self.0, &keys::entry_name(id), key)
    }
    fn delete(&self, id: &str) -> Result<(), String> {
        crate::session_store::Vault::delete(&self.0, &keys::entry_name(id))
    }
    fn kind(&self) -> &'static str {
        "system"
    }
}

fn key_store(app: &AppHandle) -> Box<dyn KeyStore> {
    #[cfg(any(target_os = "macos", windows))]
    {
        Box::new(Sys(crate::session_store::SystemVault::new(&app.config().identifier)))
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        Box::new(keys::FileStore { path: config_path(app).with_file_name("local-keys.json") })
    }
}

// ── what the page sees ──────────────────────────────────────────────────────

#[derive(Serialize)]
pub struct SourceView {
    #[serde(flatten)]
    source: Source,
    has_key: bool,
    off_computer: bool,
    month_usd: f64,
}

#[derive(Serialize)]
pub struct StateView {
    sources: Vec<SourceView>,
    last_local: Option<String>,
    /// «system» or «file»: said plainly next to the key field
    key_store: &'static str,
    /// a server address is saved (the «Use the server» button)
    server_configured: bool,
    product: &'static str,
    /// the caps, shared with `eri budget` (budget.rs)
    budget: budget::Budget,
    budget_file: Option<String>,
}

#[tauri::command]
pub fn local_state(app: AppHandle) -> StateView {
    let all = sources::load(&config_path(&app));
    let ks = key_store(&app);
    let month = sources::month_of(now_unix());
    StateView {
        sources: all
            .sources
            .iter()
            .map(|s| SourceView { has_key: ks.get(&s.id).ok().flatten().is_some(), off_computer: sources::is_off_computer(s), month_usd: all.month_spent(&month, &s.id), source: s.clone() })
            .collect(),
        last_local: all.last_local.clone(),
        key_store: ks.kind(),
        server_configured: crate::server(&app).is_some(),
        product: crate::product(&app).name,
        budget: budget::load(),
        budget_file: budget::path().map(|p| p.display().to_string()),
    }
}

#[derive(Serialize)]
pub struct ModelView {
    id: String,
    context: Option<u64>,
    context_source: String,
    warn: probe::Warn,
}

#[derive(Serialize)]
pub struct FoundView {
    base_url: String,
    kind: probe::Kind,
    models: Vec<ModelView>,
}

/// Looks for model servers on 127.0.0.1 (SPEC §789.6): nothing is started, nothing is sent but `GET`s, and the page gets the context each model really has.
#[tauri::command]
pub async fn local_detect() -> Vec<FoundView> {
    tauri::async_runtime::spawn_blocking(|| {
        probe::detect()
            .into_iter()
            .map(|f| FoundView {
                models: f
                    .models
                    .iter()
                    .take(12)
                    .map(|m| {
                        let c = probe::context_of(&f, m);
                        ModelView { id: m.clone(), context: c.tokens, context_source: c.source, warn: probe::warn_for(c.tokens) }
                    })
                    .collect(),
                base_url: f.base_url,
                kind: f.kind,
            })
            .collect()
    })
    .await
    .unwrap_or_default()
}

// ── the list of sources ─────────────────────────────────────────────────────

/// Saves a source; `key` (api, or a local endpoint that wants one) goes to the credential store and nowhere else. An empty `key` keeps the stored one.
#[tauri::command]
pub fn local_save_source(app: AppHandle, source: Source, key: Option<String>) -> Result<(), String> {
    let _g = FILE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let cfg = config_path(&app);
    let mut all = sources::load(&cfg);
    all.upsert(source.clone())?;
    let key = key.filter(|k| !k.is_empty());
    if let Some(k) = &key {
        if !keys::valid_key(k) {
            return Err("the key has a shape no provider uses (8-512 printable characters, no spaces)".into());
        }
    }
    if source.kind == Where::Api && key.is_none() && key_store(&app).get(&source.id).ok().flatten().is_none() {
        return Err("an API source needs a key".into());
    }
    if let Some(k) = key {
        key_store(&app).set(&source.id, &k).map_err(|_| "the credential store refused the key".to_string())?;
    }
    sources::save(&cfg, &all)
}

#[tauri::command]
pub fn local_remove_source(app: AppHandle, id: String) -> Result<(), String> {
    let _g = FILE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let cfg = config_path(&app);
    let mut all = sources::load(&cfg);
    if !all.remove(&id) {
        return Err("no such source".into());
    }
    let _ = key_store(&app).delete(&id);
    sources::save(&cfg, &all)
}

/// «Every message goes to PROVIDER with your own key»: the person agreed, once per destination (SPEC §789.7).
#[tauri::command]
pub fn local_consent(app: AppHandle, id: String) -> Result<(), String> {
    let _g = FILE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let cfg = config_path(&app);
    let mut all = sources::load(&cfg);
    if !all.consent(&id) {
        return Err("no such API source".into());
    }
    sources::save(&cfg, &all)
}

#[tauri::command]
pub fn local_set_last(app: AppHandle, id: String) -> Result<(), String> {
    let _g = FILE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let cfg = config_path(&app);
    let mut all = sources::load(&cfg);
    if all.get(&id).map(|s| s.kind) != Some(Where::Local) {
        return Err("only a local source is remembered".into());
    }
    all.last_local = Some(id);
    sources::save(&cfg, &all)
}

/// The caps, edited here or with `eri budget`: one file (SPEC §789.7).
#[tauri::command]
pub fn local_set_budget(budget: budget::Budget) -> Result<(), String> {
    budget::save(&budget)
}

// ── start and stop the person's own llama-server (SPEC §789.13) ─────────────

#[derive(Serialize)]
pub struct LaunchView {
    launcher: Option<launcher::Launcher>,
    #[serde(flatten)]
    process: launcher::Process,
    /// something answers the OpenAI list on 127.0.0.1:8181 (ours or the person's own)
    ready: bool,
    free_gb: Option<f64>,
    need_gb: u64,
    memory: launcher::Memory,
    recommended: &'static str,
    log_tail: String,
}

#[tauri::command]
pub async fn local_launch_state(app: AppHandle) -> LaunchView {
    let cfg = config_path(&app);
    tauri::async_runtime::spawn_blocking(move || {
        let free = launcher::free_bytes();
        LaunchView {
            launcher: sources::load(&cfg).launcher,
            process: launcher::process(),
            ready: probe::inspect(&format!("http://127.0.0.1:{}/v1", launcher::PORT), std::time::Duration::from_millis(400)).is_some(),
            free_gb: free.map(|f| (f as f64 / launcher::GIB as f64 * 10.0).round() / 10.0),
            need_gb: launcher::NEED_FREE_BYTES / launcher::GIB,
            memory: launcher::memory_verdict(free),
            recommended: launcher::RECOMMENDED,
            log_tail: launcher::log_tail(&launcher::log_path(&cfg), 12),
        }
    })
    .await
    .unwrap_or_else(|_| LaunchView { launcher: None, process: launcher::Process::Stopped, ready: false, free_gb: None, need_gb: launcher::NEED_FREE_BYTES / launcher::GIB, memory: launcher::Memory::Unknown, recommended: launcher::RECOMMENDED, log_tail: String::new() })
}

/// The person's llama-server and model file; None forgets them. Only the shape is checked here (launcher::validate), the files when Start is pressed.
#[tauri::command]
pub fn local_launch_set(app: AppHandle, launcher: Option<launcher::Launcher>) -> Result<(), String> {
    if let Some(l) = &launcher {
        launcher::validate(l).map_err(|e| e.to_string())?;
    }
    let _g = FILE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let cfg = config_path(&app);
    let mut all = sources::load(&cfg);
    all.launcher = launcher;
    sources::save(&cfg, &all)
}

/// Start, after the free-memory check (launcher::start refuses with the numbers).
#[tauri::command]
pub async fn local_launch_start(app: AppHandle) -> Result<(), String> {
    let cfg = config_path(&app);
    tauri::async_runtime::spawn_blocking(move || {
        let l = sources::load(&cfg).launcher.ok_or("choose llama-server and a model file first")?;
        launcher::start(&l, &launcher::log_path(&cfg), launcher::free_bytes())
    })
    .await
    .map_err(|_| "start failed".to_string())?
}

#[tauri::command]
pub fn local_launch_stop() -> bool {
    launcher::stop()
}

#[derive(Serialize)]
pub struct CheckView {
    tools: probe::ToolProbe,
    context: Option<u64>,
    warn: probe::Warn,
}

/// «Check this model» on a local source: the context it really runs and one tiny tool-call request (the only step that makes it generate).
#[tauri::command]
pub async fn local_check_model(app: AppHandle, source_id: String) -> Result<CheckView, String> {
    let src = sources::load(&config_path(&app)).get(&source_id).cloned().ok_or("unknown source")?;
    if src.kind != Where::Local {
        return Err("only a model on this computer is checked".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        let t = std::time::Duration::from_secs(3);
        let ctx = probe::inspect(&src.base_url, t).map(|f| probe::context_of(&f, &src.model).tokens).unwrap_or(None);
        CheckView { tools: probe::probe_tools(&src.base_url, &src.model), context: ctx, warn: probe::warn_for(ctx) }
    })
    .await
    .map_err(|_| "check failed".to_string())
}

// ── a turn ──────────────────────────────────────────────────────────────────

#[derive(Serialize, Clone)]
#[serde(tag = "t", rename_all = "snake_case")]
pub enum Ev {
    Delta { text: String },
    /// turns of the start of the conversation that are no longer sent (they do not fit the context)
    Trimmed { dropped: usize },
    /// 80% of a cap
    NearCap,
    Usage { prompt: Option<u64>, completion: Option<u64>, usd: Option<f64>, estimated: bool, conversation_usd: f64, month_usd: f64, price_known: bool },
    Done,
    Error { kind: &'static str, status: Option<u16> },
}

fn err_name(k: ErrKind) -> &'static str {
    match k {
        ErrKind::Unreachable => "unreachable",
        ErrKind::Unauthorized => "unauthorized",
        ErrKind::RateLimited => "rate_limited",
        ErrKind::ContextTooSmall => "context_too_small",
        ErrKind::Refused => "refused",
        ErrKind::ServerError => "server_error",
        ErrKind::Cancelled => "cancelled",
    }
}

/// One turn on `source_id`. The text goes to that source's address and nowhere else; the answer comes back as events on `on_event`.
/// An `Err` is a refusal BEFORE anything was sent (unknown source, no consent, no key, bad messages).
#[tauri::command]
pub async fn local_chat(app: AppHandle, turn_id: String, source_id: String, conv_id: String, messages: Vec<Msg>, on_event: Channel<Ev>) -> Result<(), String> {
    if turn_id.len() > 64 || conv_id.len() > 64 {
        return Err("bad id".into());
    }
    let cfg = config_path(&app);
    let all = sources::load(&cfg);
    let src = all.get(&source_id).cloned().ok_or("unknown_source")?;
    if src.kind == Where::Api && !src.consent {
        return Err("consent".into());
    }
    let key = key_store(&app).get(&src.id).ok().flatten();
    if src.kind == Where::Api && key.is_none() {
        return Err("no_key".into());
    }
    let msgs = chat::sanitize(&messages).map_err(|e| e.to_string())?;
    let month = sources::month_of(now_unix());
    let (conv_usd, conv_turns) = convs().lock().map(|m| m.get(&conv_id).copied().unwrap_or((0.0, 0))).unwrap_or((0.0, 0));
    match chat::gate(&src, budget::caps_for(&budget::load(), &src.id), conv_usd, all.month_spent(&month, &src.id), conv_turns) {
        Gate::ConversationCap => return Err("cap_conversation".into()),
        Gate::MonthCap => return Err("cap_month".into()),
        Gate::Warn => {
            let _ = on_event.send(Ev::NearCap);
        }
        Gate::Go => {}
    }
    let ctx = src.context_window.or(if src.kind == Where::Api { Some(API_DEFAULT_CTX) } else { None });
    let (to_send, dropped) = chat::trim_to_context(&msgs, ctx);
    if dropped > 0 {
        let _ = on_event.send(Ev::Trimmed { dropped });
    }
    let cancel = Arc::new(AtomicBool::new(false));
    if let Ok(mut t) = turns().lock() {
        if t.len() > 32 {
            t.clear();
        }
        t.insert(turn_id.clone(), cancel.clone());
    }
    let (src2, ch, c2) = (src.clone(), on_event.clone(), cancel.clone());
    let sent = to_send.clone();
    let result = tauri::async_runtime::spawn_blocking(move || chat::stream_turn(&src2, key.as_deref(), &sent, &c2, &mut |t| {
        let _ = ch.send(Ev::Delta { text: t.to_string() });
    }))
    .await;
    if let Ok(mut t) = turns().lock() {
        t.remove(&turn_id);
    }
    match result {
        Ok(Ok(out)) => {
            let cost = if src.kind == Where::Api { chat::cost_of(&src, out.usage, &to_send, &out.text) } else { None };
            let usd = cost.map(|c| c.usd).unwrap_or(0.0);
            let (conv_usd, month_usd) = {
                let mut m = convs().lock().unwrap_or_else(|e| e.into_inner());
                if m.len() > 200 {
                    m.clear();
                }
                let e = m.entry(conv_id).or_insert((0.0, 0));
                e.0 += usd;
                e.1 += 1;
                let conv = e.0;
                let _g = FILE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
                let mut all = sources::load(&cfg);
                all.add_spend(&month, &src.id, usd);
                let month_usd = all.month_spent(&month, &src.id);
                if usd > 0.0 {
                    let _ = sources::save(&cfg, &all);
                }
                (conv, month_usd)
            };
            let _ = on_event.send(Ev::Usage { prompt: out.usage.map(|u| u.0), completion: out.usage.map(|u| u.1), usd: cost.map(|c| c.usd), estimated: cost.map(|c| c.estimated).unwrap_or(false), conversation_usd: conv_usd, month_usd, price_known: cost.is_some() });
            let _ = on_event.send(Ev::Done);
        }
        Ok(Err(f)) => {
            let _ = on_event.send(Ev::Error { kind: err_name(f.kind), status: f.status });
        }
        Err(_) => {
            let _ = on_event.send(Ev::Error { kind: "server_error", status: None });
        }
    }
    Ok(())
}

#[tauri::command]
pub fn local_stop(turn_id: String) {
    if let Ok(t) = turns().lock() {
        if let Some(c) = t.get(&turn_id) {
            c.store(true, Ordering::Relaxed);
        }
    }
}

/// «Use the server»: when it answers, this window closes and the product's own window opens (as «Try again» of the offline window).
#[tauri::command]
pub async fn local_open_server(app: AppHandle) -> bool {
    let Some(server) = crate::server(&app) else { return false };
    let ok = tauri::async_runtime::spawn_blocking(move || crate::offline::reachable(&server)).await.unwrap_or(false);
    if ok {
        if let Some(w) = app.get_webview_window("local") {
            let _ = w.destroy();
        }
        crate::open_main(&app);
    }
    ok
}

/// Called when the app quits.
pub fn launcher_stop() {
    launcher::stop();
}

/// The offline window and the setup page may only open this window (SPEC §789.8): «No server? Use a model on this computer».
#[tauri::command]
pub fn local_open(app: AppHandle) {
    show_window(&app);
}

/// The bundled page, in its own window (label `local`, the only one with the commands above).
pub fn show_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("local") {
        let _ = w.show();
        let _ = w.set_focus();
        return;
    }
    let name = crate::product(app).name;
    if let Err(e) = WebviewWindowBuilder::new(app, "local", WebviewUrl::App("local.html".into())).title(format!("{name} - a model on this computer")).inner_size(900.0, 720.0).min_inner_size(520.0, 420.0).build() {
        eprintln!("local window: {e}");
    }
}

#[cfg(test)]
mod glue_tests {
    use super::*;
    use serde_json::Value;

    #[test]
    fn the_local_capability_lists_exactly_the_commands_and_is_enabled() {
        let dir = env!("CARGO_MANIFEST_DIR");
        let c: Value = serde_json::from_str(&std::fs::read_to_string(format!("{dir}/capabilities/local.json")).unwrap()).unwrap();
        assert_eq!(c["windows"], serde_json::json!(["local"]));
        assert!(c.get("remote").is_none(), "never a remote URL");
        let mut got: Vec<String> = c["permissions"].as_array().unwrap().iter().map(|p| p.as_str().unwrap().to_string()).collect();
        got.sort();
        let mut want: Vec<String> = ["local_state", "local_detect", "local_save_source", "local_remove_source", "local_consent", "local_set_last", "local_chat", "local_stop", "local_open_server", "local_set_budget", "local_launch_state", "local_launch_set", "local_launch_start", "local_launch_stop", "local_check_model"].iter().map(|c| format!("allow-{}", c.replace('_', "-"))).collect();
        want.sort();
        assert_eq!(got, want);
        // the two other bundled windows may only OPEN this one
        for f in ["offline", "setup"] {
            let o: Value = serde_json::from_str(&std::fs::read_to_string(format!("{dir}/capabilities/{f}.json")).unwrap()).unwrap();
            let p: Vec<&str> = o["permissions"].as_array().unwrap().iter().map(|p| p.as_str().unwrap()).collect();
            assert!(p.contains(&"allow-local-open") && !p.iter().any(|x| x.starts_with("allow-local-") && *x != "allow-local-open"), "{f}");
        }
        let conf: Value = serde_json::from_str(&std::fs::read_to_string(format!("{dir}/tauri.conf.json")).unwrap()).unwrap();
        assert!(conf["app"]["security"]["capabilities"].as_array().unwrap().iter().any(|x| x == "local"));
        let b = std::fs::read_to_string(format!("{dir}/build.rs")).unwrap();
        for cmd in ["local_state", "local_detect", "local_save_source", "local_remove_source", "local_consent", "local_set_last", "local_chat", "local_stop", "local_open_server", "local_set_budget", "local_launch_state", "local_launch_set", "local_launch_start", "local_launch_stop", "local_check_model"] {
            assert!(b.contains(&format!("\"{cmd}\"")), "{cmd} is in build.rs");
            assert!(std::path::Path::new(&format!("{dir}/permissions/autogenerated/{cmd}.toml")).exists(), "{cmd} permission file");
        }
    }

    #[test]
    fn events_are_tagged_and_carry_no_provider_text() {
        let e = serde_json::to_value(Ev::Error { kind: "unauthorized", status: Some(401) }).unwrap();
        assert_eq!(e, serde_json::json!({"t":"error","kind":"unauthorized","status":401}));
        assert_eq!(serde_json::to_value(Ev::Delta { text: "x".into() }).unwrap()["t"], "delta");
    }

    #[test]
    fn the_view_of_a_source_has_no_key_field() {
        let s = Source { id: "or".into(), kind: Where::Api, label: "x".into(), base_url: "https://h/v1".into(), model: "m".into(), context_window: None, price_in: None, price_out: None, consent: true };
        let v = serde_json::to_value(SourceView { source: s, has_key: true, off_computer: false, month_usd: 0.0 }).unwrap();
        assert!(v.get("key").is_none() && v.get("api_key").is_none() && v["has_key"] == true);
    }
}
