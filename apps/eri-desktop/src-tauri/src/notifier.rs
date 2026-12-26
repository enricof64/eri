// SPDX-License-Identifier: MPL-2.0
//! Native notifications and the Dock badge (SPEC §761).
//!
//! The desktop apps are shells around web pages, so they have no push of their own. This module makes them listen anyway, with the
//! window closed (the app lives in the tray): a thread asks the server's notification archive («Notifiche», the same list the phone's
//! apps show) for the UNREAD rows, with the web view's session cookies (the sign-in of §208), and turns the answer into:
//!
//!  - one system notification per new unread row, with an «Open» action (macOS: `UNUserNotificationCenter`, `mac_notify.rs`);
//!  - the Dock badge (and the tray tooltip) = the server's unread count;
//!  - the model of SPEC §751 («read means gone»): a row that stops being unread (read in the Notifiche section, on the phone, deleted)
//!    has its notification REMOVED from the notification centre and the badge falls with it.
//!
//! Why polling and not a push: ERI's phone push is UnifiedPush through the installation's ntfy, which is `deny-all` (a reader needs
//! an account) and whose endpoint registration takes an app token; the desktop has neither (its credential is the web session), and
//! giving a desktop app a read account on ntfy would be a new secret to hand out. The archive endpoint needs nothing new and is the
//! source of truth for «read». Cost: a notification arrives within the poll interval (30 s, `notify_poll_seconds`), not at once.
//!
//! SPEC §792 adds: a check-in row (`kind: "checkin"`) gets «Yes» / «Snooze» buttons on macOS (answered with the web session's cookie,
//! then the row is marked read), the click opens the right page, and a notification that was posted is acked
//! (`platform: "desktop"`) for the delivery measure. Windows and Linux: `tauri-plugin-notification` has neither actions nor a click
//! callback on the desktop, so there it stays a banner, the badge/tooltip and the ack.
//!
//! No secret is stored here. The cookie header is built per request and never logged. Everything pure (parsing, the plan, the link
//! mapping, the interval) is unit-tested; the HTTP loop and the macOS calls are not run in CI.

use serde::Deserialize;
use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::Duration;
use tauri::{AppHandle, Manager, Url};

pub const LIST_PATH: &str = "/assist/v1/app/notifications";
pub const READ_ALL_PATH: &str = "/assist/v1/app/notifications/read-all";
pub const ACK_PATH: &str = "/assist/v1/app/notifications/ack";
pub const DEFAULT_POLL_S: u32 = 30;
const MIN_POLL_S: u32 = 10;
const MAX_POLL_S: u32 = 600;
/// A row that was already unread when the app started only notifies when it is this recent (seconds); older ones just count.
const FRESH_S: f64 = 15.0 * 60.0;
/// At most this many system notifications per poll: a flood (a long absence) becomes the badge, not 40 banners.
const MAX_POSTS: usize = 5;

#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Item {
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub body: String,
    #[serde(default)]
    pub deep_link: Option<String>,
    #[serde(default)]
    pub created_at: f64,
    #[serde(default)]
    pub read: bool,
    /// `"checkin"` for a check-in row (the server derives it from the row's own link, SPEC §792); `checkin_id` is its id.
    #[serde(default)]
    pub kind: Option<String>,
    #[serde(default)]
    pub checkin_id: Option<String>,
}

impl Item {
    /// The check-in this row asks about, when the row says so and the id is one the app would send back.
    pub fn checkin(&self) -> Option<&str> {
        match (self.kind.as_deref(), self.checkin_id.as_deref()) {
            (Some("checkin"), Some(id)) if checkin_id_ok(id) => Some(id),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Snapshot {
    #[serde(default)]
    pub results: Vec<Item>,
    #[serde(default)]
    pub unread: u32,
}

fn id_ok(s: &str) -> bool {
    !s.is_empty() && s.len() <= 64 && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
}

/// A check-in id as the server writes it: letters, digits, `_` and `-`, at most 32.
pub fn checkin_id_ok(s: &str) -> bool {
    !s.is_empty() && s.len() <= 32 && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
}

/// The server's answer for a button: «yes» or «snooze» only (the third answer, «no», is not offered on the desktop).
pub fn checkin_answer(action: &str) -> Option<&'static str> {
    match action {
        "yes" => Some("yes"),
        "snooze" => Some("snooze"),
        _ => None,
    }
}

/// The body of `POST /v1/app/notifications/ack` for these rows (never more than 100, only ids the server would recognise).
pub fn ack_body(ids: &[String]) -> Option<String> {
    let ok: Vec<&String> = ids.iter().filter(|i| id_ok(i)).take(100).collect();
    if ok.is_empty() {
        None
    } else {
        Some(serde_json::json!({ "ids": ok, "platform": "desktop" }).to_string())
    }
}

/// The answer of `GET /v1/app/notifications?unread=true`. Rows with an id the app would not send back are dropped; read rows too.
pub fn parse_snapshot(body: &str) -> Result<Snapshot, String> {
    let mut s: Snapshot = serde_json::from_str(body).map_err(|e| format!("not a notification list: {e}"))?;
    s.results.retain(|i| id_ok(&i.id) && !i.read);
    Ok(s)
}

/// Poll interval from the setting, clamped.
pub fn clamp_poll(s: u32) -> u32 {
    if s == 0 {
        DEFAULT_POLL_S
    } else {
        s.clamp(MIN_POLL_S, MAX_POLL_S)
    }
}

/// Seconds to wait before the next poll: the setting, doubled per failure up to 5 minutes. A person at the keyboard does not make it faster
/// (the server is asked as often as a phone would be): the interval is the product's promise.
pub fn next_delay(base_s: u32, failures: u32) -> Duration {
    let base = clamp_poll(base_s) as u64;
    let f = failures.min(4);
    Duration::from_secs((base << f).min(300).max(base))
}

/// The page of the server a notification opens, from its `brain://` link (§434.3 pages): a conversation, a Code session, the
/// dashboard sections. Anything else opens the main page. The result is a path+query on the server's own origin, never a URL.
pub fn link_to_page(deep_link: Option<&str>) -> String {
    let Some(rest) = deep_link.and_then(|l| l.strip_prefix("brain://")) else { return "/".into() };
    let mut parts = rest.splitn(2, '/');
    let (kind, arg) = (parts.next().unwrap_or(""), parts.next().unwrap_or(""));
    let arg = arg.split(['?', '#', '/']).next().unwrap_or("");
    match kind {
        "chat" if id_ok(arg) => format!("/chat.html?c={arg}"),
        "code" if id_ok(arg) => format!("/chat.html?code={arg}"),
        // a check-in is answered from the notification's buttons; opening it goes to the Task section, the closest page there is (the
        // web has no card per check-in)
        "tasks" | "task" | "checkin" => "/?tab=task".into(),
        "notes" | "note" => "/?tab=note".into(),
        _ => "/".into(),
    }
}

/// What to do after one poll.
#[derive(Debug, Default, PartialEq)]
pub struct Plan {
    pub show: Vec<Item>,
    pub remove: Vec<String>,
    pub badge: u32,
}

/// What the app already did, so a poll only acts on the difference.
#[derive(Default)]
pub struct Tracker {
    /// ids handled (posted, or deliberately not posted because old / focused / over the cap): never post twice.
    known: HashSet<String>,
    /// ids whose system notification may be on screen: the ones to remove when they stop being unread.
    posted: HashSet<String>,
    primed: bool,
}

impl Tracker {
    /// `suppress`: the app is in front, the person sees it: count but do not post. `now`: unix seconds.
    pub fn plan(&mut self, snap: &Snapshot, now: f64, suppress: bool) -> Plan {
        let unread: HashSet<&str> = snap.results.iter().map(|i| i.id.as_str()).collect();
        let first = !self.primed;
        self.primed = true;
        let mut show = Vec::new();
        for it in &snap.results {
            if self.known.contains(&it.id) {
                continue;
            }
            self.known.insert(it.id.clone());
            let fresh = !first || now - it.created_at <= FRESH_S;
            if !suppress && fresh && show.len() < MAX_POSTS {
                self.posted.insert(it.id.clone());
                show.push(it.clone());
            }
        }
        // read elsewhere, or deleted: gone from the list, so gone from the notification centre
        let mut remove: Vec<String> = self.posted.iter().filter(|id| !unread.contains(id.as_str())).cloned().collect();
        remove.sort();
        for id in &remove {
            self.posted.remove(id);
        }
        self.known.retain(|id| unread.contains(id.as_str()));
        Plan { show, remove, badge: snap.unread.max(snap.results.len() as u32) }
    }

    /// The person opened one: it is read now (the caller tells the server), so it leaves the sets at once.
    pub fn opened(&mut self, id: &str) {
        self.posted.remove(id);
        self.known.remove(id);
    }
}

// ── the loop (I/O) ──────────────────────────────────────────────────────────

static APP: OnceLock<AppHandle> = OnceLock::new();
static TRACKER: Mutex<Option<Tracker>> = Mutex::new(None);
static RUNNING: AtomicBool = AtomicBool::new(false);
/// id -> deep link of the notifications that may be on screen (the macOS click handler looks the link up here).
static LINKS: Mutex<Option<HashMap<String, Option<String>>>> = Mutex::new(None);
/// id -> check-in id of the notifications that have Yes / Snooze buttons (macOS), for `on_action`.
static CHECKINS: Mutex<Option<HashMap<String, String>>> = Mutex::new(None);

fn now_s() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

fn enabled(app: &AppHandle) -> (bool, u32) {
    let st = app.state::<crate::State>();
    let c = st.cfg.lock().unwrap();
    (c.notifications, c.notify_poll_seconds)
}

/// The notification plugin where macOS does not do it natively (a no-op plugin on macOS keeps `run()` free of `cfg`).
pub fn plugin() -> tauri::plugin::TauriPlugin<tauri::Wry> {
    #[cfg(not(target_os = "macos"))]
    {
        tauri_plugin_notification::init()
    }
    #[cfg(target_os = "macos")]
    {
        tauri::plugin::Builder::new("eri-notifier").build()
    }
}

/// Starts the listener thread once. It idles while the setting is off, no server is set or there is no session.
pub fn start(app: &AppHandle) {
    let _ = APP.set(app.clone());
    #[cfg(target_os = "macos")]
    crate::mac_notify::setup(app);
    #[cfg(not(target_os = "macos"))]
    let _ = app;
    if RUNNING.swap(true, Ordering::SeqCst) {
        return;
    }
    let app = app.clone();
    let spawned = std::thread::Builder::new().name("eri-notifier".into()).spawn(move || {
        std::thread::sleep(Duration::from_secs(4)); // let the windows exist and the sign-in check settle
        let mut failures = 0u32;
        loop {
            let (on, poll) = enabled(&app);
            if on {
                match poll_once(&app) {
                    Ok(()) => failures = 0,
                    Err(Poll::NoSession) => failures = 2, // not signed in: slow, quiet
                    Err(Poll::Failed) => failures = failures.saturating_add(1),
                }
            } else {
                clear_badge(&app);
            }
            std::thread::sleep(next_delay(poll, failures));
        }
    });
    if spawned.is_err() {
        RUNNING.store(false, Ordering::SeqCst);
    }
}

enum Poll {
    NoSession,
    Failed,
}

fn poll_once(app: &AppHandle) -> Result<(), Poll> {
    let server = crate::server(app).ok_or(Poll::NoSession)?;
    let cookie = crate::auth::session_cookie_header(app, &server);
    // a server that has a login wall needs the cookies; the LAN port needs none: ask either way, a 3xx/401/403 says «no session»
    let mut url = server.join(LIST_PATH).map_err(|_| Poll::Failed)?;
    url.set_query(Some("unread=true&limit=50&all_spaces=true"));
    let mut req = crate::auth::http_agent().get(url.as_str());
    if let Some(c) = cookie {
        req = req.header("Cookie", &c);
    }
    let mut resp = req.call().map_err(|_| Poll::Failed)?;
    crate::auth::absorb_renewal(app, &server, resp.headers());
    match resp.status().as_u16() {
        200 => {}
        301 | 302 | 303 | 307 | 308 | 401 | 403 => return Err(Poll::NoSession),
        _ => return Err(Poll::Failed),
    }
    let text = resp.body_mut().read_to_string().map_err(|_| Poll::Failed)?;
    let snap = parse_snapshot(&text).map_err(|_| Poll::Failed)?;
    let plan = {
        let mut g = TRACKER.lock().unwrap();
        g.get_or_insert_with(Tracker::default).plan(&snap, now_s(), app_in_front(app))
    };
    apply(app, &plan);
    Ok(())
}

/// A visible, focused window of this app: the person is looking at it.
fn app_in_front(app: &AppHandle) -> bool {
    app.webview_windows().values().any(|w| w.is_visible().unwrap_or(false) && w.is_focused().unwrap_or(false))
}

fn apply(app: &AppHandle, plan: &Plan) {
    {
        let mut g = LINKS.lock().unwrap();
        let m = g.get_or_insert_with(HashMap::new);
        for it in &plan.show {
            m.insert(it.id.clone(), it.deep_link.clone());
        }
        for id in &plan.remove {
            m.remove(id);
        }
        let mut c = CHECKINS.lock().unwrap();
        let cm = c.get_or_insert_with(HashMap::new);
        for it in &plan.show {
            if let Some(cid) = it.checkin() {
                cm.insert(it.id.clone(), cid.to_string());
            }
        }
        for id in &plan.remove {
            cm.remove(id);
        }
    }
    #[cfg(target_os = "macos")]
    {
        crate::mac_notify::remove(&plan.remove);
        for it in &plan.show {
            crate::mac_notify::post(&it.id, &it.title, &it.body, it.checkin().is_some());
        }
    }
    #[cfg(not(target_os = "macos"))]
    {
        use tauri_plugin_notification::NotificationExt;
        for it in &plan.show {
            let _ = app.notification().builder().title(&it.title).body(&it.body).show();
        }
    }
    set_badge(app, plan.badge);
    // The delivery measure: the desktop showed these (it polls, so «shown» is the whole story; there is no «sent»)
    let shown: Vec<String> = plan.show.iter().map(|i| i.id.clone()).collect();
    if let Some(body) = ack_body(&shown) {
        let app = app.clone();
        let _ = std::thread::Builder::new().name("eri-notify-ack".into()).spawn(move || post_json(&app, ACK_PATH, &body));
    }
}

/// POST `body` (JSON) to `path` of the server with the session cookie; best effort, the answer is not needed.
fn post_json(app: &AppHandle, path: &str, body: &str) -> bool {
    let Some(server) = crate::server(app) else { return false };
    let Ok(url) = server.join(path) else { return false };
    let mut req = crate::auth::http_agent().post(url.as_str()).header("Content-Type", "application/json");
    if let Some(c) = crate::auth::session_cookie_header(app, &server) {
        req = req.header("Cookie", &c);
    }
    req.send(body)
        .map(|r| {
            crate::auth::absorb_renewal(app, &server, r.headers());
            r.status().as_u16() / 100 == 2
        })
        .unwrap_or(false)
}

/// A button of a check-in notification (macOS): «yes» or «snooze» goes to the server, then the row is read and gone.
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
pub fn on_action(id: &str, action: &str) {
    let Some(app) = APP.get() else { return };
    let Some(answer) = checkin_answer(action) else { return };
    let Some(cid) = CHECKINS.lock().unwrap().as_mut().and_then(|m| m.remove(id)) else { return };
    if !checkin_id_ok(&cid) || !id_ok(id) {
        return;
    }
    let (app, id) = (app.clone(), id.to_string());
    let _ = std::thread::Builder::new().name("eri-checkin-answer".into()).spawn(move || {
        let body = serde_json::json!({ "answer": answer }).to_string();
        if post_json(&app, &format!("/assist/v1/checkins/{cid}/answer"), &body) {
            if let Some(t) = TRACKER.lock().unwrap().as_mut() {
                t.opened(&id);
            }
            mark_read(&app, &id);
            #[cfg(target_os = "macos")]
            crate::mac_notify::remove(&[id]);
        }
        // on failure the notification stays, so the person can press again (the same rule as the phone's buttons)
    });
}

fn set_badge(app: &AppHandle, n: u32) {
    let name = crate::product(app).name;
    let tip = if n == 0 { name.to_string() } else { format!("{name} ({n} unread)") };
    if let Some(tray) = app.tray_by_id("main") {
        let _ = tray.set_tooltip(Some(&tip));
    }
    // macOS: the Dock; Linux: the launcher where it exists; Windows has no number badge in this API (the tooltip carries it)
    if let Some(w) = app.webview_windows().into_values().next() {
        let _ = w.set_badge_count(if n == 0 { None } else { Some(n as i64) });
    }
}

fn clear_badge(app: &AppHandle) {
    set_badge(app, 0);
    #[cfg(target_os = "macos")]
    {
        let mut g = TRACKER.lock().unwrap();
        if let Some(t) = g.as_mut() {
            let ids: Vec<String> = t.posted.drain().collect();
            crate::mac_notify::remove(&ids);
        }
    }
}

/// The person clicked a notification (or its «Open»): bring the right page forward and mark that row read on the server.
pub fn on_open(id: &str) {
    let Some(app) = APP.get() else { return };
    let link = LINKS.lock().unwrap().as_mut().and_then(|m| m.remove(id)).flatten();
    if let Some(t) = TRACKER.lock().unwrap().as_mut() {
        t.opened(id);
    }
    let page = link_to_page(link.as_deref());
    let (app, id) = (app.clone(), id.to_string());
    tauri::async_runtime::spawn(async move {
        crate::open_page(&app, &page);
        let a2 = app.clone();
        let _ = std::thread::Builder::new().name("eri-notify-read".into()).spawn(move || mark_read(&a2, &id));
    });
}

fn mark_read(app: &AppHandle, id: &str) {
    if !id_ok(id) {
        return;
    }
    let Some(server) = crate::server(app) else { return };
    let Ok(url) = server.join(&format!("{LIST_PATH}/{id}/read")) else { return };
    let mut req = crate::auth::http_agent().post(url.as_str());
    if let Some(c) = crate::auth::session_cookie_header(app, &server) {
        req = req.header("Cookie", &c);
    }
    if let Ok(r) = req.send_empty() {
        crate::auth::absorb_renewal(app, &server, r.headers());
    }
}

/// «Mark all as read» (tray and menu): the server marks every unread row; the next poll removes the notifications and zeroes the badge,
/// and it is done here at once so the person does not wait for it.
pub fn mark_all_read(app: &AppHandle) {
    let app = app.clone();
    let _ = std::thread::Builder::new().name("eri-notify-readall".into()).spawn(move || {
        let Some(server) = crate::server(&app) else { return };
        let Ok(mut url) = server.join(READ_ALL_PATH) else { return };
        url.set_query(Some("all_spaces=true"));
        let mut req = crate::auth::http_agent().post(url.as_str());
        if let Some(c) = crate::auth::session_cookie_header(&app, &server) {
            req = req.header("Cookie", &c);
        }
        if req
            .send_empty()
            .map(|r| {
                crate::auth::absorb_renewal(&app, &server, r.headers());
                r.status().as_u16() == 200
            })
            .unwrap_or(false)
        {
            let snap = Snapshot { results: vec![], unread: 0 };
            let plan = TRACKER.lock().unwrap().get_or_insert_with(Tracker::default).plan(&snap, now_s(), true);
            apply(&app, &plan);
        }
    });
}

#[allow(dead_code)]
fn _origin_only(u: &Url) -> String {
    u.origin().ascii_serialization()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(id: &str, age: f64) -> Item {
        Item { id: id.into(), title: format!("t{id}"), body: String::new(), deep_link: None, created_at: 1_000_000.0 - age, read: false, kind: None, checkin_id: None }
    }
    fn snap(items: Vec<Item>) -> Snapshot {
        let n = items.len() as u32;
        Snapshot { results: items, unread: n }
    }
    const NOW: f64 = 1_000_000.0;

    #[test]
    fn parses_the_archive_answer_and_drops_read_or_odd_ids() {
        let body = r#"{"results":[{"id":"n_1","title":"A","body":"b","deep_link":"brain://chat/c1","created_at":5.5,"read":false},
          {"id":"n_2","title":"B","read":true},{"id":"../x","title":"C"}],"unread":7,"next_before":null}"#;
        let s = parse_snapshot(body).unwrap();
        assert_eq!(s.unread, 7);
        assert_eq!(s.results.len(), 1);
        assert_eq!(s.results[0].id, "n_1");
        assert!(parse_snapshot("<html>").is_err());
    }

    #[test]
    fn the_badge_is_the_servers_unread_count_and_falls_when_they_are_read() {
        let mut t = Tracker::default();
        let p = t.plan(&Snapshot { results: vec![item("a", 10.0), item("b", 20.0)], unread: 9 }, NOW, false);
        assert_eq!(p.badge, 9, "more unread than the page holds: the server's number wins");
        assert_eq!(p.show.len(), 2);
        // "a" is read on the phone: its notification is removed and the badge drops
        let p = t.plan(&snap(vec![item("b", 20.0)]), NOW + 30.0, false);
        assert_eq!(p.remove, vec!["a".to_string()]);
        assert!(p.show.is_empty());
        assert_eq!(p.badge, 1);
        let p = t.plan(&snap(vec![]), NOW + 60.0, false);
        assert_eq!(p.remove, vec!["b".to_string()]);
        assert_eq!(p.badge, 0);
    }

    #[test]
    fn a_row_notifies_once() {
        let mut t = Tracker::default();
        assert_eq!(t.plan(&snap(vec![item("a", 5.0)]), NOW, false).show.len(), 1);
        assert!(t.plan(&snap(vec![item("a", 5.0)]), NOW + 30.0, false).show.is_empty());
        // gone and (impossibly) back: it is a new unread row, so it notifies again
        t.plan(&snap(vec![]), NOW + 60.0, false);
        assert_eq!(t.plan(&snap(vec![item("a", 5.0)]), NOW + 90.0, false).show.len(), 1);
    }

    #[test]
    fn old_unread_rows_at_launch_only_count() {
        let mut t = Tracker::default();
        let p = t.plan(&snap(vec![item("old", 3.0 * 3600.0), item("new", 60.0)]), NOW, false);
        assert_eq!(p.show.iter().map(|i| i.id.as_str()).collect::<Vec<_>>(), vec!["new"]);
        assert_eq!(p.badge, 2);
        // later polls: a row that appears is new whatever its age (the server archived it late)
        let p = t.plan(&snap(vec![item("old", 3.0 * 3600.0), item("new", 60.0), item("late", 4.0 * 3600.0)]), NOW + 30.0, false);
        assert_eq!(p.show.len(), 1);
    }

    #[test]
    fn a_flood_is_capped_and_the_front_window_is_not_interrupted() {
        let mut t = Tracker::default();
        let many: Vec<Item> = (0..12).map(|i| item(&format!("n{i}"), 5.0)).collect();
        let p = t.plan(&snap(many), NOW, false);
        assert_eq!(p.show.len(), MAX_POSTS);
        assert_eq!(p.badge, 12);
        let mut t = Tracker::default();
        let p = t.plan(&snap(vec![item("a", 1.0)]), NOW, true);
        assert!(p.show.is_empty(), "the app is in front: no banner");
        assert_eq!(p.badge, 1, "but the badge still counts it");
        // never posted, so nothing to remove when it is read
        assert!(t.plan(&snap(vec![]), NOW + 30.0, true).remove.is_empty());
    }

    #[test]
    fn opening_one_forgets_it() {
        let mut t = Tracker::default();
        t.plan(&snap(vec![item("a", 1.0)]), NOW, false);
        t.opened("a");
        assert!(t.plan(&snap(vec![]), NOW + 30.0, false).remove.is_empty(), "already handled by the click");
    }

    #[test]
    fn links_map_to_pages_of_the_servers_own_origin() {
        assert_eq!(link_to_page(Some("brain://chat/abc_1")), "/chat.html?c=abc_1");
        assert_eq!(link_to_page(Some("brain://code/0af3")), "/chat.html?code=0af3");
        assert_eq!(link_to_page(Some("brain://tasks/list/9")), "/?tab=task");
        assert_eq!(link_to_page(Some("brain://notes")), "/?tab=note");
        for bad in [None, Some("https://evil.example/"), Some("brain://chat/../../x"), Some("brain://chat/a b"), Some("javascript:1"), Some("brain://nothing")] {
            let p = link_to_page(bad);
            assert!(p == "/" || p.starts_with("/chat.html?"), "{bad:?} -> {p}");
            assert!(!p.contains("//") && !p.contains(".."));
        }
        assert_eq!(link_to_page(Some("brain://chat/a b")), "/");
    }

    #[test]
    fn a_checkin_row_carries_its_id_and_only_a_well_formed_one_counts() {
        let body = r#"{"results":[{"id":"n_1","title":"Pillola?","kind":"checkin","checkin_id":"ck_7"},
          {"id":"n_2","title":"x","kind":"checkin","checkin_id":"../x"},{"id":"n_3","title":"y","checkin_id":"ck_9"}],"unread":3}"#;
        let s = parse_snapshot(body).unwrap();
        assert_eq!(s.results[0].checkin(), Some("ck_7"));
        assert_eq!(s.results[1].checkin(), None, "a bad id is not a check-in");
        assert_eq!(s.results[2].checkin(), None, "no kind: not a check-in");
        assert!(checkin_id_ok("ck_7") && !checkin_id_ok("") && !checkin_id_ok(&"a".repeat(33)));
    }

    #[test]
    fn only_yes_and_snooze_are_answers_from_a_button() {
        assert_eq!(checkin_answer("yes"), Some("yes"));
        assert_eq!(checkin_answer("snooze"), Some("snooze"));
        assert_eq!(checkin_answer("no"), None);
        assert_eq!(checkin_answer("open"), None);
    }

    #[test]
    fn the_ack_names_the_desktop_and_drops_odd_ids() {
        let b: serde_json::Value = serde_json::from_str(&ack_body(&["n_1".into(), "../x".into(), "n-2".into()]).unwrap()).unwrap();
        assert_eq!(b["platform"], "desktop");
        assert_eq!(b["ids"], serde_json::json!(["n_1", "n-2"]));
        assert!(ack_body(&["../x".into()]).is_none());
        assert!(ack_body(&[]).is_none());
        assert_eq!(link_to_page(Some("brain://checkin/ck_7")), "/?tab=task");
    }

    #[test]
    fn the_interval_is_clamped_and_backs_off() {
        assert_eq!(clamp_poll(0), 30);
        assert_eq!(clamp_poll(1), 10);
        assert_eq!(clamp_poll(99_999), 600);
        assert_eq!(next_delay(30, 0), Duration::from_secs(30));
        assert_eq!(next_delay(30, 2), Duration::from_secs(120));
        assert_eq!(next_delay(30, 50), Duration::from_secs(300));
        assert_eq!(next_delay(600, 3), Duration::from_secs(600), "never faster than the setting");
    }
}
