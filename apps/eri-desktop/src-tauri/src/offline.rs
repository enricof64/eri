// SPDX-License-Identifier: AGPL-3.0-only
//! Offline, READ-ONLY copy of the latest conversations and notes (SPEC §765).
//!
//! Why not a service worker: the dashboard's own history is the lesson (`sw.js` is a kill-switch since 2026-07): a worker that caches pages
//! behind the login serves stale code and hides an expired session. So the copy lives in the app, in Rust, as plain data, and is shown by a page
//! BUNDLED with the app (`ui/offline.html`), never by the server's pages: a remote page still gets no IPC and no cached shell.
//!
//!  - A thread asks the server for the latest 40 conversations (and their last 100 messages, only those that changed) and the notes, with the web
//!    session, 20 s after start and every 20 min. The copy is `offline.json` in the app's data folder (0600), one server, capped (8 MB).
//!    Text only: no attachments, images or artifacts. «Sign out» deletes it.
//!  - When the app starts and the server cannot be reached, or from View → «Offline copy (read-only)», the offline window opens: a banner says
//!    «Offline, read only», with the time of the copy and a «Try again» button that goes back to the server when it answers.
//!  - There is NO send queue and no editing: nothing typed offline is kept or sent.
//!
//! The parsers, the merge/trim and the fetch plan are pure and unit-tested; the HTTP loop and the window are not run in CI.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashMap;
use std::net::{TcpStream, ToSocketAddrs};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindowBuilder};

const FILE: &str = "offline.json";
pub const MAX_CONVS: usize = 40;
pub const MAX_MSGS: usize = 100;
const MAX_TEXT: usize = 20_000;
const MAX_NOTES: usize = 200;
const MAX_NOTE_TEXT: usize = 50_000;
const MAX_BYTES: usize = 8 * 1024 * 1024;
const FIRST_SYNC_S: u64 = 20;
const EVERY_S: u64 = 20 * 60;

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
pub struct Msg {
    pub role: String,
    pub content: String,
    pub created_at: f64,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
pub struct Conv {
    pub id: String,
    pub title: String,
    pub updated_at: f64,
    pub preview: String,
    pub messages: Vec<Msg>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
pub struct Note {
    pub id: String,
    pub title: String,
    pub content: String,
    pub category: String,
    pub modified: f64,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
pub struct Store {
    pub server: String,
    pub saved_at: f64,
    pub conversations: Vec<Conv>,
    pub notes: Vec<Note>,
}

fn id_ok(s: &str) -> bool {
    !s.is_empty() && s.len() <= 64 && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-' || c == b'.')
}

fn clip(s: &str, max: usize) -> String {
    if s.len() <= max {
        return s.to_string();
    }
    let mut end = max;
    while !s.is_char_boundary(end) {
        end -= 1;
    }
    format!("{}…", &s[..end])
}

fn num(v: &Value) -> f64 {
    v.as_f64().unwrap_or(0.0)
}

fn text(v: &Value) -> String {
    v.as_str().unwrap_or("").to_string()
}

/// `GET /v1/history/conversations`: id, title, updated_at, preview of each row (without messages).
pub fn parse_conv_list(body: &str) -> Result<Vec<Conv>, String> {
    let v: Value = serde_json::from_str(body).map_err(|e| e.to_string())?;
    let rows = v.get("results").and_then(Value::as_array).ok_or("no results")?;
    Ok(rows
        .iter()
        .filter_map(|r| {
            let id = text(&r["id"]);
            id_ok(&id).then(|| Conv { id, title: clip(&text(&r["title"]), 300), updated_at: num(&r["updated_at"]), preview: clip(&text(&r["preview"]), 300), messages: vec![] })
        })
        .take(MAX_CONVS)
        .collect())
}

/// `GET /v1/history/conversations/{id}`: the messages a person reads (user and assistant text), the last `MAX_MSGS`.
pub fn parse_messages(body: &str) -> Result<Vec<Msg>, String> {
    let v: Value = serde_json::from_str(body).map_err(|e| e.to_string())?;
    let rows = v.get("messages").and_then(Value::as_array).ok_or("no messages")?;
    let mut out: Vec<Msg> = rows
        .iter()
        .filter(|m| matches!(m["role"].as_str(), Some("user" | "assistant")) && m["kind"].as_str().unwrap_or("message") == "message")
        .filter_map(|m| {
            let content = text(&m["content"]);
            (!content.trim().is_empty()).then(|| Msg { role: text(&m["role"]), content: clip(&content, MAX_TEXT), created_at: num(&m["created_at"]) })
        })
        .collect();
    if out.len() > MAX_MSGS {
        out.drain(..out.len() - MAX_MSGS);
    }
    Ok(out)
}

/// `GET /v1/notes`: `{notes: [{id, title, content, category, modified}]}` (the id may be a number).
pub fn parse_notes(body: &str) -> Result<Vec<Note>, String> {
    let v: Value = serde_json::from_str(body).map_err(|e| e.to_string())?;
    let rows = v.get("notes").and_then(Value::as_array).ok_or("no notes")?;
    let mut out: Vec<Note> = rows
        .iter()
        .filter_map(|n| {
            let id = match &n["id"] {
                Value::String(s) => s.clone(),
                Value::Number(x) => x.to_string(),
                _ => return None,
            };
            id_ok(&id).then(|| Note { id, title: clip(&text(&n["title"]), 300), content: clip(&text(&n["content"]), MAX_NOTE_TEXT), category: clip(&text(&n["category"]), 80), modified: num(&n["modified"]) })
        })
        .collect();
    out.sort_by(|a, b| b.modified.partial_cmp(&a.modified).unwrap_or(std::cmp::Ordering::Equal));
    out.truncate(MAX_NOTES);
    Ok(out)
}

/// Which conversations need their messages fetched: new ones, and ones whose `updated_at` moved.
pub fn plan_fetch(have: &Store, listed: &[Conv]) -> Vec<String> {
    listed
        .iter()
        .filter(|c| have.conversations.iter().find(|h| h.id == c.id).map(|h| h.updated_at != c.updated_at || h.messages.is_empty()).unwrap_or(true))
        .map(|c| c.id.clone())
        .collect()
}

/// The new copy: the listed conversations (newest first) with fetched messages, or the old ones when nothing new came; notes as given.
pub fn rebuild(have: &Store, server: &str, listed: Vec<Conv>, mut fetched: HashMap<String, Vec<Msg>>, notes: Option<Vec<Note>>, now: f64) -> Store {
    let mut convs: Vec<Conv> = listed
        .into_iter()
        .map(|mut c| {
            c.messages = fetched.remove(&c.id).or_else(|| have.conversations.iter().find(|h| h.id == c.id).map(|h| h.messages.clone())).unwrap_or_default();
            c
        })
        .collect();
    convs.sort_by(|a, b| b.updated_at.partial_cmp(&a.updated_at).unwrap_or(std::cmp::Ordering::Equal));
    convs.truncate(MAX_CONVS);
    let mut s = Store { server: server.to_string(), saved_at: now, conversations: convs, notes: notes.unwrap_or_else(|| if have.server == server { have.notes.clone() } else { vec![] }) };
    trim_to_bytes(&mut s, MAX_BYTES);
    s
}

/// Over the cap: the oldest conversations go first, then the oldest notes.
pub fn trim_to_bytes(s: &mut Store, max: usize) {
    while serde_json::to_vec(s).map(|v| v.len()).unwrap_or(0) > max {
        if s.conversations.len() > 1 {
            s.conversations.pop();
        } else if !s.notes.is_empty() {
            s.notes.pop();
        } else {
            s.conversations.clear();
            break;
        }
    }
}

// ── file ────────────────────────────────────────────────────────────────────

pub fn path_of(config_path: &Path) -> PathBuf {
    config_path.with_file_name(FILE)
}

/// The stored copy, only if it is for this server.
pub fn load(config_path: &Path, server: &str) -> Option<Store> {
    let s: Store = serde_json::from_str(&std::fs::read_to_string(path_of(config_path)).ok()?).ok()?;
    (s.server == server).then_some(s)
}

pub fn save(config_path: &Path, s: &Store) -> Result<(), String> {
    let path = path_of(config_path);
    if let Some(d) = path.parent() {
        std::fs::create_dir_all(d).map_err(|e| e.to_string())?;
    }
    let tmp = path.with_extension("tmp");
    std::fs::write(&tmp, serde_json::to_vec(s).map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600));
    }
    std::fs::rename(&tmp, &path).map_err(|e| e.to_string())
}

pub fn forget(config_path: &Path) {
    let _ = std::fs::remove_file(path_of(config_path));
}

// ── reachability ────────────────────────────────────────────────────────────

/// `host:port` of the server's origin (443/80 by scheme).
pub fn host_port(server: &Url) -> Option<String> {
    Some(format!("{}:{}", server.host_str()?, server.port_or_known_default()?))
}

pub fn reachable(server: &Url) -> bool {
    let Some(hp) = host_port(server) else { return false };
    hp.to_socket_addrs().ok().map(|mut a| a.any(|addr| TcpStream::connect_timeout(&addr, Duration::from_secs(2)).is_ok())).unwrap_or(false)
}

// ── sync loop and window (I/O) ──────────────────────────────────────────────

static RUNNING: AtomicBool = AtomicBool::new(false);

fn get(app: &AppHandle, server: &Url, path_and_query: &str) -> Option<String> {
    let url = server.join(path_and_query).ok()?;
    let mut req = crate::auth::http_agent().get(url.as_str());
    if let Some(c) = crate::auth::session_cookie_header(app, server) {
        req = req.header("Cookie", &c);
    }
    let mut r = req.call().ok()?;
    (r.status().as_u16() == 200).then(|| r.body_mut().read_to_string().ok()).flatten()
}

fn now_s() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

pub fn sync_once(app: &AppHandle) {
    let Some(server) = crate::server(app) else { return };
    let origin = server.origin().ascii_serialization();
    let cfg_path = app.state::<crate::State>().path.clone();
    let have = load(&cfg_path, &origin).unwrap_or_default();
    let Some(listed) = get(app, &server, &format!("/assist/v1/history/conversations?limit={MAX_CONVS}")).and_then(|b| parse_conv_list(&b).ok()) else { return };
    let mut fetched = HashMap::new();
    for id in plan_fetch(&have, &listed) {
        if let Some(m) = get(app, &server, &format!("/assist/v1/history/conversations/{id}?limit={MAX_MSGS}")).and_then(|b| parse_messages(&b).ok()) {
            fetched.insert(id, m);
        }
    }
    let notes = get(app, &server, "/assist/v1/notes").and_then(|b| parse_notes(&b).ok());
    let s = rebuild(&have, &origin, listed, fetched, notes, now_s());
    if let Err(e) = save(&cfg_path, &s) {
        eprintln!("offline copy: not saved ({e})");
    }
}

pub fn start(app: &AppHandle) {
    if RUNNING.swap(true, Ordering::SeqCst) {
        return;
    }
    let app = app.clone();
    let _ = std::thread::Builder::new().name("eri-offline-sync".into()).spawn(move || {
        std::thread::sleep(Duration::from_secs(FIRST_SYNC_S));
        loop {
            sync_once(&app);
            std::thread::sleep(Duration::from_secs(EVERY_S));
        }
    });
}

pub fn has_copy(app: &AppHandle) -> bool {
    let Some(server) = crate::server(app) else { return false };
    load(&app.state::<crate::State>().path, &server.origin().ascii_serialization()).is_some()
}

/// The bundled page, in its own window (label `offline`, the only one with the offline commands).
pub fn show_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("offline") {
        let _ = w.show();
        let _ = w.set_focus();
        return;
    }
    let name = crate::product(app).name;
    if let Err(e) = WebviewWindowBuilder::new(app, "offline", WebviewUrl::App("offline.html".into())).title(format!("{name} (offline, read only)")).inner_size(940.0, 700.0).min_inner_size(600.0, 400.0).build() {
        eprintln!("offline window: {e}");
    }
}

// ── commands of the offline page ────────────────────────────────────────────

#[derive(Serialize)]
pub struct ConvRow {
    id: String,
    title: String,
    updated_at: f64,
    preview: String,
    count: usize,
}

#[derive(Serialize)]
pub struct NoteRow {
    id: String,
    title: String,
    category: String,
    modified: f64,
}

#[derive(Serialize)]
pub struct Overview {
    saved_at: f64,
    conversations: Vec<ConvRow>,
    notes: Vec<NoteRow>,
}

fn current(app: &AppHandle) -> Option<Store> {
    let server = crate::server(app)?;
    load(&app.state::<crate::State>().path, &server.origin().ascii_serialization())
}

#[tauri::command]
pub fn offline_overview(app: AppHandle) -> Option<Overview> {
    let s = current(&app)?;
    Some(Overview {
        saved_at: s.saved_at,
        conversations: s.conversations.iter().map(|c| ConvRow { id: c.id.clone(), title: c.title.clone(), updated_at: c.updated_at, preview: c.preview.clone(), count: c.messages.len() }).collect(),
        notes: s.notes.iter().map(|n| NoteRow { id: n.id.clone(), title: n.title.clone(), category: n.category.clone(), modified: n.modified }).collect(),
    })
}

#[tauri::command]
pub fn offline_conversation(app: AppHandle, id: String) -> Option<Conv> {
    current(&app)?.conversations.into_iter().find(|c| c.id == id)
}

#[tauri::command]
pub fn offline_note(app: AppHandle, id: String) -> Option<Note> {
    current(&app)?.notes.into_iter().find(|n| n.id == id)
}

/// «Try again»: when the server answers, the offline window closes and the normal window opens. Returns whether it did.
#[tauri::command]
pub async fn offline_retry(app: AppHandle) -> bool {
    let Some(server) = crate::server(&app) else { return false };
    let s2 = server.clone();
    let ok = tauri::async_runtime::spawn_blocking(move || reachable(&s2)).await.unwrap_or(false);
    if ok {
        if let Some(w) = app.get_webview_window("offline") {
            let _ = w.destroy();
        }
        crate::open_main(&app);
    }
    ok
}

#[cfg(test)]
mod tests {
    use super::*;

    fn conv(id: &str, up: f64) -> Conv {
        Conv { id: id.into(), title: id.into(), updated_at: up, preview: String::new(), messages: vec![] }
    }

    #[test]
    fn parses_the_list_the_messages_and_the_notes() {
        let l = parse_conv_list(r#"{"results":[{"id":"c1","title":"Hi","updated_at":5.5,"preview":"p"},{"id":"../x","title":"bad"},{"title":"noid"}],"next_before":null}"#).unwrap();
        assert_eq!(l.len(), 1);
        assert_eq!(l[0].id, "c1");
        let m = parse_messages(r#"{"messages":[{"role":"user","content":"a","created_at":1,"kind":"message"},{"role":"tool","content":"x"},{"role":"assistant","content":"  "},
            {"role":"assistant","content":"b","created_at":2},{"role":"assistant","content":"card","kind":"mail_card"}]}"#).unwrap();
        assert_eq!(m.iter().map(|x| x.content.as_str()).collect::<Vec<_>>(), vec!["a", "b"]);
        let n = parse_notes(r#"{"notes":[{"id":7,"title":"A","content":"x","modified":1},{"id":"n2","title":"B","modified":9},{"id":{"x":1}},{"id":"a/b"}]}"#).unwrap();
        assert_eq!(n.iter().map(|x| x.id.as_str()).collect::<Vec<_>>(), vec!["n2", "7"], "newest first, odd ids dropped");
        assert!(parse_conv_list("<html>").is_err() && parse_messages("{}").is_err() && parse_notes("[]").is_err());
    }

    #[test]
    fn long_text_is_clipped_on_a_char_boundary_and_only_the_last_messages_stay() {
        let long = "é".repeat(MAX_TEXT);
        let body = serde_json::json!({"messages": [{"role":"user","content": long, "created_at": 1}]}).to_string();
        let m = parse_messages(&body).unwrap();
        assert!(m[0].content.len() <= MAX_TEXT + 3 && m[0].content.ends_with('…'));
        let many: Vec<_> = (0..MAX_MSGS + 20).map(|i| serde_json::json!({"role":"user","content": format!("m{i}"), "created_at": i})).collect();
        let m = parse_messages(&serde_json::json!({ "messages": many }).to_string()).unwrap();
        assert_eq!(m.len(), MAX_MSGS);
        assert_eq!(m.last().unwrap().content, format!("m{}", MAX_MSGS + 19));
    }

    #[test]
    fn only_new_or_changed_conversations_are_fetched() {
        let mut have = Store::default();
        let mut c1 = conv("c1", 10.0);
        c1.messages = vec![Msg::default()];
        let mut c2 = conv("c2", 20.0);
        c2.messages = vec![Msg::default()];
        have.conversations = vec![c1, c2, conv("c3", 30.0)];
        let listed = vec![conv("c1", 10.0), conv("c2", 21.0), conv("c3", 30.0), conv("c4", 5.0)];
        assert_eq!(plan_fetch(&have, &listed), vec!["c2", "c3", "c4"], "moved, never fetched (empty), new");
    }

    #[test]
    fn rebuild_keeps_old_messages_when_a_fetch_failed_and_orders_newest_first() {
        let mut have = Store { server: "https://a".into(), ..Default::default() };
        let mut old = conv("c1", 10.0);
        old.messages = vec![Msg { role: "user".into(), content: "kept".into(), created_at: 1.0 }];
        have.conversations = vec![old];
        have.notes = vec![Note { id: "n".into(), ..Default::default() }];
        let mut fetched = HashMap::new();
        fetched.insert("c2".to_string(), vec![Msg { role: "user".into(), content: "new".into(), created_at: 2.0 }]);
        let s = rebuild(&have, "https://a", vec![conv("c1", 10.0), conv("c2", 50.0)], fetched, None, 99.0);
        assert_eq!(s.conversations[0].id, "c2");
        assert_eq!(s.conversations[1].messages[0].content, "kept");
        assert_eq!(s.notes.len(), 1, "no notes answer: the old ones stay");
        assert_eq!(s.saved_at, 99.0);
        let other = rebuild(&have, "https://b", vec![], HashMap::new(), None, 1.0);
        assert!(other.notes.is_empty(), "another server's notes are never carried over");
    }

    #[test]
    fn the_size_cap_drops_the_oldest_first() {
        let mut s = Store::default();
        for i in 0..10 {
            let mut c = conv(&format!("c{i}"), 100.0 - i as f64);
            c.messages = vec![Msg { role: "user".into(), content: "x".repeat(1000), created_at: 0.0 }];
            s.conversations.push(c);
        }
        trim_to_bytes(&mut s, 4000);
        assert!(s.conversations.len() < 10 && !s.conversations.is_empty());
        assert_eq!(s.conversations[0].id, "c0", "the newest stays");
    }

    #[test]
    fn the_file_is_private_per_server_and_removable() {
        let dir = std::env::temp_dir().join(format!("eri-offline-test-{}", std::process::id()));
        let cfg = dir.join("config.json");
        let s = Store { server: "https://a.example.org".into(), saved_at: 1.0, conversations: vec![conv("c1", 1.0)], notes: vec![] };
        save(&cfg, &s).unwrap();
        assert_eq!(load(&cfg, "https://a.example.org"), Some(s));
        assert_eq!(load(&cfg, "https://b.example.org"), None);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(path_of(&cfg)).unwrap().permissions().mode() & 0o777, 0o600);
        }
        forget(&cfg);
        assert_eq!(load(&cfg, "https://a.example.org"), None);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_offline_capability_is_narrow_and_enabled() {
        let dir = env!("CARGO_MANIFEST_DIR");
        let c: Value = serde_json::from_str(&std::fs::read_to_string(format!("{dir}/capabilities/offline.json")).unwrap()).unwrap();
        assert_eq!(c["windows"], serde_json::json!(["offline"]));
        assert_eq!(c["permissions"], serde_json::json!(["allow-offline-overview", "allow-offline-conversation", "allow-offline-note", "allow-offline-retry", "allow-local-open"]));
        assert!(c.get("remote").is_none());
        // `app.security.capabilities` lists what is ENABLED: a file that is not named there grants nothing
        let conf: Value = serde_json::from_str(&std::fs::read_to_string(format!("{dir}/tauri.conf.json")).unwrap()).unwrap();
        assert!(conf["app"]["security"]["capabilities"].as_array().unwrap().iter().any(|x| x == "offline"));
        assert!(conf["app"]["security"]["capabilities"].as_array().unwrap().iter().any(|x| x == "approve"), "the computer-use approval window needs its capability enabled too");
    }

    #[test]
    fn host_and_port_come_from_the_origin() {
        assert_eq!(host_port(&Url::parse("https://eri.example.org").unwrap()).as_deref(), Some("eri.example.org:443"));
        assert_eq!(host_port(&Url::parse("http://192.0.2.2:8769").unwrap()).as_deref(), Some("192.0.2.2:8769"));
    }
}
