// SPDX-License-Identifier: MPL-2.0
//! Sign in through the SYSTEM browser (SPEC §208).
//!
//! A passkey login does not work inside the app's embedded web view (WKWebView
//! only allows WebAuthn with an entitlement that needs a paid developer
//! account), so the person signs in where passkeys work and the app receives
//! the session:
//!
//!  1. a one-shot HTTP listener on `127.0.0.1:<random port>`, a random `state`
//!     and a random `verifier` (PKCE style: the server only ever sees
//!     `challenge = base64url(sha256(verifier))`);
//!  2. the system browser opens `<server>/desktop-login.html?port&state&challenge`,
//!     the person signs in and presses the button; the page trades the web
//!     session for a one-time ticket and sends the browser to
//!     `http://127.0.0.1:<port>/cb?ticket&state`;
//!  3. the app checks `state`, claims the ticket with the verifier (a ticket
//!     alone is worthless) and installs the returned session cookies in the
//!     web view's cookie store, then reloads its windows.
//!
//! Everything pure (random values, the callback request, the cookie, the claim
//! answer) is separate from the I/O so it is unit-tested without a window.
//! Nothing here logs a ticket, a verifier, a state or a cookie value.

use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::io::{Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::webview::cookie::{self, Cookie, SameSite};
use tauri::{AppHandle, Manager, Url, WebviewWindow};
use tauri_plugin_opener::OpenerExt;

/// The session cookies are oauth2-proxy's (`_oauth2_proxy`, `_oauth2_chat`,
/// and their `_0`, `_1`… parts). The server decides which it hands over
/// (`DESKTOP_COOKIE_PREFIXES`); the app only touches names starting like this.
pub const SESSION_PREFIX: &str = "_oauth2";
pub const LOGIN_PAGE: &str = "/desktop-login.html";
pub const CLAIM_PATH: &str = "/assist/v1/desktop/claim";
const MAX_HEAD: usize = 8 * 1024;
const WAIT: Duration = Duration::from_secs(300);
const MAX_REJECTS: u32 = 16;
const HEAD_DEADLINE: Duration = Duration::from_secs(5);
pub(crate) const MAX_COOKIE_AGE_S: i64 = 400 * 24 * 3600;

// ── random values (pure) ────────────────────────────────────────────────────

/// 32 random bytes as base64url without padding: 43 characters.
pub fn random_token() -> String {
    let mut b = [0u8; 32];
    getrandom::fill(&mut b).expect("the operating system has a random generator");
    URL_SAFE_NO_PAD.encode(b)
}

/// RFC 7636 S256: `base64url(sha256(verifier))`.
pub fn challenge_for(verifier: &str) -> String {
    URL_SAFE_NO_PAD.encode(Sha256::digest(verifier.as_bytes()))
}

fn is_token(s: &str) -> bool {
    s.len() == 43 && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_')
}

fn ct_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

/// The address the system browser opens.
pub fn login_url(server: &Url, port: u16, state: &str, challenge: &str) -> Url {
    let mut u = server.join(LOGIN_PAGE).expect("a fixed path joins an origin");
    u.query_pairs_mut()
        .append_pair("port", &port.to_string())
        .append_pair("state", state)
        .append_pair("challenge", challenge);
    u
}

// ── the loopback callback (pure) ────────────────────────────────────────────

#[derive(Debug, PartialEq)]
pub enum Reject {
    /// No end of headers yet and still under the cap: read more.
    Incomplete,
    TooLarge,
    Malformed,
    BadMethod,
    NotCallback,
    BadHost,
    BadState,
    BadTicket,
}

impl Reject {
    fn status(&self) -> (u16, &'static str) {
        match self {
            Reject::TooLarge => (431, "Request Header Fields Too Large"),
            Reject::NotCallback => (404, "Not Found"),
            Reject::BadMethod => (405, "Method Not Allowed"),
            _ => (400, "Bad Request"),
        }
    }
}

/// Checks the head of a request received on the loopback listener and returns
/// the ticket. Only `GET /cb?ticket=…&state=…` with the expected `state`
/// and a `Host` of `127.0.0.1:<port>` is accepted: a repeated parameter, an
/// absolute-form target, another path or method are all refused.
pub fn parse_callback(buf: &[u8], port: u16, state: &str) -> Result<String, Reject> {
    let end = match buf.windows(4).position(|w| w == b"\r\n\r\n") {
        Some(i) => i,
        None if buf.len() >= MAX_HEAD => return Err(Reject::TooLarge),
        None => return Err(Reject::Incomplete),
    };
    if end > MAX_HEAD {
        return Err(Reject::TooLarge);
    }
    let head = std::str::from_utf8(&buf[..end]).map_err(|_| Reject::Malformed)?;
    let mut lines = head.split("\r\n");
    let line = lines.next().ok_or(Reject::Malformed)?;
    let mut parts = line.split(' ');
    let (method, target, version) = (parts.next(), parts.next(), parts.next());
    let (Some(method), Some(target), Some(version), None) = (method, target, version, parts.next()) else {
        return Err(Reject::Malformed);
    };
    if !matches!(version, "HTTP/1.0" | "HTTP/1.1") {
        return Err(Reject::Malformed);
    }
    if method != "GET" {
        return Err(Reject::BadMethod);
    }
    let query = match target.strip_prefix("/cb?") {
        Some(q) => q,
        None => return Err(Reject::NotCallback),
    };
    let mut host = None;
    for l in lines {
        if let Some((k, v)) = l.split_once(':') {
            if k.trim().eq_ignore_ascii_case("host") {
                if host.is_some() {
                    return Err(Reject::BadHost);
                }
                host = Some(v.trim());
            }
        }
    }
    if host.map(|h| h.to_ascii_lowercase()) != Some(format!("127.0.0.1:{port}")) {
        return Err(Reject::BadHost);
    }
    let parsed = Url::parse(&format!("http://127.0.0.1/cb?{query}")).map_err(|_| Reject::Malformed)?;
    let (mut ticket, mut got_state) = (None, None);
    for (k, v) in parsed.query_pairs() {
        match k.as_ref() {
            "ticket" if ticket.is_none() => ticket = Some(v.into_owned()),
            "state" if got_state.is_none() => got_state = Some(v.into_owned()),
            "ticket" | "state" => return Err(Reject::Malformed),
            _ => {}
        }
    }
    match got_state {
        Some(s) if ct_eq(s.as_bytes(), state.as_bytes()) => {}
        _ => return Err(Reject::BadState),
    }
    match ticket {
        Some(t) if is_token(&t) => Ok(t),
        _ => Err(Reject::BadTicket),
    }
}

/// A complete HTTP/1.1 answer for the loopback request; `Connection: close`,
/// never cached, no referrer, nothing loaded from anywhere.
pub fn http_response(status: u16, reason: &str, message: &str) -> Vec<u8> {
    let body = format!(
        "<!doctype html><meta charset=utf-8><title>ERI</title><body style=\"font:16px system-ui;margin:3em auto;max-width:28em\"><h1>ERI</h1><p>{message}</p>"
    );
    format!(
        "HTTP/1.1 {status} {reason}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nCache-Control: no-store\r\nReferrer-Policy: no-referrer\r\nContent-Security-Policy: default-src 'none'; style-src 'unsafe-inline'\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n{body}",
        body.len()
    )
    .into_bytes()
}

// ── the claim answer and the cookie (pure) ──────────────────────────────────

#[derive(Debug, Deserialize, PartialEq)]
pub struct Claimed {
    pub name: String,
    pub value: String,
    pub max_age: i64,
}

#[derive(Deserialize)]
struct ClaimBody {
    cookies: Vec<Claimed>,
}

pub(crate) fn cookie_name_ok(n: &str) -> bool {
    n.starts_with(SESSION_PREFIX) && n.len() <= 128 && n.bytes().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-' | b'.'))
}

pub(crate) fn cookie_value_ok(v: &str) -> bool {
    // RFC 6265 cookie-octet
    !v.is_empty()
        && v.len() <= 4096
        && v.bytes().all(|c| c == 0x21 || (0x23..=0x2b).contains(&c) || (0x2d..=0x3a).contains(&c) || (0x3c..=0x5b).contains(&c) || (0x5d..=0x7e).contains(&c))
}

/// Parses and validates the body of `POST /assist/v1/desktop/claim`.
pub fn parse_claim(body: &str) -> Result<Vec<Claimed>, String> {
    let parsed: ClaimBody = serde_json::from_str(body).map_err(|_| "the server's answer is not a sign-in answer".to_string())?;
    if parsed.cookies.is_empty() || parsed.cookies.len() > 16 {
        return Err("the server sent no session".into());
    }
    for c in &parsed.cookies {
        if !cookie_name_ok(&c.name) || !cookie_value_ok(&c.value) || c.max_age < 60 || c.max_age > MAX_COOKIE_AGE_S {
            return Err("the server sent a cookie the app does not accept".into());
        }
    }
    Ok(parsed.cookies)
}

/// The cookie as the web view must hold it: the server's own host only (no
/// leading dot: a domain cookie would sit next to the host-only one the
/// proxy refreshes), `Path=/`, `HttpOnly`, `SameSite=Lax`, `Secure` on https.
pub fn build_cookie(server: &Url, c: &Claimed) -> Cookie<'static> {
    Cookie::build((c.name.clone(), c.value.clone()))
        .domain(server.host_str().unwrap_or_default().to_string())
        .path("/")
        .secure(server.scheme() == "https")
        .http_only(true)
        .same_site(SameSite::Lax)
        .max_age(cookie::time::Duration::seconds(c.max_age))
        .build()
}


// ── session cookies the proxy renews on a background request (pure) ─────────

/// What a response's `Set-Cookie` headers did to the session cookies.
#[derive(Debug, Default, PartialEq)]
pub(crate) struct Renewed {
    /// renewed values, to be put in the web view
    pub set: Vec<Claimed>,
    /// parts the proxy cleared in the same answer (a shorter session): to be removed, but only when `set` is not empty
    pub gone: Vec<String>,
}

/// The renewal of the session carried by `Set-Cookie` headers. The proxy re-issues the cookie when it is older than `--cookie-refresh`,
/// and with rotating refresh tokens the OLD cookie stops working once the provider has accepted it: a request that sends the session and
/// drops the new cookie leaves the web view holding a dead copy (the next page load is a login). Only `_oauth2*` names with a clean value
/// count; a clearing cookie (empty value, `Max-Age<=0`, past `Expires`) is never applied alone.
pub(crate) fn renewed_cookies(set_cookie: &[&str], now: i64) -> Renewed {
    let mut out = Renewed::default();
    for raw in set_cookie.iter().take(32) {
        let Ok(c) = Cookie::parse(raw.to_string()) else { continue };
        // the proxy's login-flow cookie (`…_csrf`) is not the session: the server never hands it over either
        if !cookie_name_ok(c.name()) || c.name().ends_with("_csrf") {
            continue;
        }
        let left = c.max_age().map(|d| d.whole_seconds()).or_else(|| c.expires_datetime().map(|t| t.unix_timestamp() - now));
        let cleared = c.value().is_empty() || left.is_some_and(|l| l <= 0);
        if cleared {
            out.gone.push(c.name().to_string());
        } else if cookie_value_ok(c.value()) {
            // no lifetime given (a session cookie): the proxy's own `--cookie-expire` is unknown here, keep the longest the app accepts
            let max_age = left.unwrap_or(MAX_COOKIE_AGE_S).clamp(60, MAX_COOKIE_AGE_S);
            out.set.retain(|x: &Claimed| x.name != c.name());
            out.set.push(Claimed { name: c.name().to_string(), value: c.value().to_string(), max_age });
        }
    }
    out.gone.retain(|g| !out.set.iter().any(|s| &s.name == g));
    if out.set.is_empty() {
        out.gone.clear();
    }
    out
}


// ── I/O ─────────────────────────────────────────────────────────────────────

/// Bumped by every sign-in: a running one that finds the number changed stops.
static GENERATION: AtomicU64 = AtomicU64::new(0);

enum Stop {
    Cancelled,
    Failed(String),
}

fn fail<T>(msg: impl Into<String>) -> Result<T, Stop> {
    Err(Stop::Failed(msg.into()))
}

/// A short message for the person: in the chat window's title for a few
/// seconds (the remote windows have no UI of ours), and on stderr.
fn notice(app: &AppHandle, msg: &str) {
    eprintln!("sign-in: {msg}");
    let p = crate::product(app);
    if let Some(w) = app.get_webview_window(p.main_label()) {
        let _ = w.set_title(&format!("{} · {msg}", p.name));
        let w2 = w.clone();
        let _ = std::thread::Builder::new().spawn(move || {
            std::thread::sleep(Duration::from_secs(12));
            let _ = w2.set_title(p.name);
        });
    }
}

pub(crate) fn http_agent() -> ureq::Agent {
    agent()
}

/// The `Cookie` header of the web view's session for `server` (SPEC §761: the notifier asks the archive as the signed-in person). None: no session cookie.
/// The `Cookie` header of the web view's session for `server` (SPEC §761 and §765: background requests as the signed-in person). None: no session cookie.
pub(crate) fn session_cookie_header(app: &AppHandle, server: &Url) -> Option<String> {
    let cookies = any_window(app).map(|w| session_cookies(&w, server)).unwrap_or_default();
    (!cookies.is_empty()).then(|| cookie_header(&cookies))
}

fn agent() -> ureq::Agent {
    ureq::Agent::config_builder()
        .timeout_global(Some(Duration::from_secs(20)))
        .max_redirects(0)
        .max_redirects_will_error(false)
        .http_status_as_error(false)
        .tls_config(ureq::tls::TlsConfig::builder().root_certs(ureq::tls::RootCerts::PlatformVerifier).build())
        .build()
        .into()
}

/// Reads the request head: at most 8 KiB, and 5 s in all (a byte every 2.9 s
/// would otherwise hold the single-threaded listener for as long as it likes).
fn read_head(stream: &mut TcpStream) -> Result<Vec<u8>, Reject> {
    let mut buf = Vec::with_capacity(512);
    let mut chunk = [0u8; 1024];
    let deadline = Instant::now() + HEAD_DEADLINE;
    loop {
        match parse_callback_framing(&buf) {
            Err(Reject::Incomplete) => {}
            _ => return Ok(buf),
        }
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err(Reject::Malformed);
        }
        let _ = stream.set_read_timeout(Some(left));
        let n = stream.read(&mut chunk).map_err(|_| Reject::Malformed)?;
        if n == 0 {
            return Ok(buf);
        }
        buf.extend_from_slice(&chunk[..n]);
    }
}

fn parse_callback_framing(buf: &[u8]) -> Result<(), Reject> {
    if buf.windows(4).any(|w| w == b"\r\n\r\n") {
        Ok(())
    } else if buf.len() >= MAX_HEAD {
        Err(Reject::TooLarge)
    } else {
        Err(Reject::Incomplete)
    }
}

/// Waits for the one valid callback. Anything else (a preconnect, a favicon,
/// another program probing the port) is answered and ignored, up to a limit.
fn wait_for_ticket(listener: &TcpListener, port: u16, state: &str, counter: &AtomicU64, gen: u64) -> Result<(String, TcpStream), Stop> {
    let deadline = Instant::now() + WAIT;
    let mut rejects = 0;
    loop {
        if counter.load(Ordering::SeqCst) != gen {
            return Err(Stop::Cancelled);
        }
        if Instant::now() > deadline {
            return fail("timed out waiting for the browser (5 minutes)");
        }
        let (mut stream, peer) = match listener.accept() {
            Ok(x) => x,
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                std::thread::sleep(Duration::from_millis(100));
                continue;
            }
            Err(e) => return fail(format!("listener: {e}")),
        };
        if !peer.ip().is_loopback() {
            continue;
        }
        let _ = stream.set_nonblocking(false);
        let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
        let _ = stream.set_write_timeout(Some(Duration::from_secs(3)));
        let head = read_head(&mut stream).unwrap_or_default();
        match parse_callback(&head, port, state) {
            Ok(ticket) => return Ok((ticket, stream)),
            Err(r) => {
                let (code, reason) = r.status();
                let _ = stream.write_all(&http_response(code, reason, "This is not the sign-in callback."));
                rejects += 1;
                if rejects >= MAX_REJECTS {
                    return fail("too many unexpected requests on the sign-in port");
                }
            }
        }
    }
}

#[cfg(test)]
fn claim(server: &Url, ticket: &str, verifier: &str) -> Result<Vec<Claimed>, Stop> {
    claim_full(server, ticket, verifier).map(|(cookies, _)| cookies)
}

/// The claim, plus the device grant of the computer-use channel when the server sent one (SPEC §673).
fn claim_full(server: &Url, ticket: &str, verifier: &str) -> Result<(Vec<Claimed>, Option<crate::device_channel::Grant>), Stop> {
    let url = server.join(CLAIM_PATH).expect("a fixed path joins an origin");
    let body = serde_json::json!({ "ticket": ticket, "verifier": verifier }).to_string();
    let mut resp = match agent().post(url.as_str()).header("Content-Type", "application/json").send(body) {
        Ok(r) => r,
        Err(_) => return fail("the server could not be reached"),
    };
    let status = resp.status().as_u16();
    let text = resp.body_mut().read_to_string().unwrap_or_default();
    match status {
        200 => parse_claim(&text).or_else(fail).map(|c| (c, crate::device_channel::parse_grant(&text))),
        300..=399 => fail("the server redirected the claim: the reverse proxy does not route /assist/v1/desktop/claim yet (docs/deploy/desktop-login.md)"),
        404 | 405 => fail("the server does not know the sign-in claim (is it updated, and the reverse proxy configured? docs/deploy/desktop-login.md)"),
        429 => fail("too many attempts: wait a minute"),
        400 => fail("the server refused the ticket (it lasts 90 seconds and works once): try again"),
        s => fail(format!("the server answered {s}")),
    }
}


/// Call after EVERY background request that sent the session cookie (notifier, offline, continuity, the sign-in probe): puts a renewed
/// session cookie in the web view and in the credential store, so the copy the app holds never goes stale. Never logs a value.
pub(crate) fn absorb_renewal(app: &AppHandle, server: &Url, headers: &ureq::http::HeaderMap) {
    let raw: Vec<&str> = headers.get_all(ureq::http::header::SET_COOKIE).iter().filter_map(|v| v.to_str().ok()).collect();
    if raw.is_empty() {
        return;
    }
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0);
    let r = renewed_cookies(&raw, now);
    if r.set.is_empty() {
        return;
    }
    let Some(w) = any_window(app) else { return };
    for name in &r.gone {
        for c in session_cookies(&w, server).into_iter().filter(|c| c.name() == name) {
            let _ = w.delete_cookie(c);
        }
    }
    for c in &r.set {
        if w.set_cookie(build_cookie(server, c)).is_err() {
            eprintln!("session: a renewed cookie was refused by the web view");
            return;
        }
    }
    crate::session_store::save_soon(app);
}

/// Any window works for the cookie store: all of them share one.
pub(crate) fn any_window(app: &AppHandle) -> Option<WebviewWindow> {
    for label in ["chat", "dashboard", "quick", "setup"] {
        if let Some(w) = app.get_webview_window(label) {
            return Some(w);
        }
    }
    app.webview_windows().into_values().next()
}

pub(crate) fn session_cookies(w: &WebviewWindow, server: &Url) -> Vec<Cookie<'static>> {
    w.cookies_for_url(server.clone())
        .unwrap_or_default()
        .into_iter()
        .filter(|c| c.name().starts_with(SESSION_PREFIX))
        .collect()
}

pub(crate) fn delete_session_cookies(w: &WebviewWindow, server: &Url) {
    for c in session_cookies(w, server) {
        let _ = w.delete_cookie(c);
    }
}

fn page_for(app: &AppHandle, label: &str) -> Option<&'static str> {
    match label {
        "chat" => Some("/chat.html"),
        "dashboard" => Some("/"),
        "wiki" => Some("/wiki.html"),
        "quick" => Some(crate::quick_page(app)), // the bar or the classic window, as set (SPEC §560)
        _ => None,
    }
}

/// Loads every server window again (they hold the page of the old session).
pub(crate) fn reload_windows(app: &AppHandle, server: &Url) {
    for (label, w) in app.webview_windows() {
        if let Some(url) = page_for(app, &label).and_then(|p| server.join(p).ok()) {
            let _ = w.navigate(url);
        }
    }
}

fn run(app: &AppHandle, server: &Url, gen: u64) -> Result<(), Stop> {
    let listener = TcpListener::bind(SocketAddr::from((Ipv4Addr::LOCALHOST, 0))).or_else(|_| fail("could not open a local port"))?;
    listener.set_nonblocking(true).or_else(|_| fail("could not open a local port"))?;
    let port = listener.local_addr().or_else(|_| fail("could not open a local port"))?.port();
    let (state, verifier) = (random_token(), random_token());
    let url = login_url(server, port, &state, &challenge_for(&verifier));
    if app.opener().open_url(url.as_str(), None::<&str>).is_err() {
        return fail("could not open the system browser");
    }
    notice(app, "finish signing in in your browser…");
    let (ticket, mut stream) = wait_for_ticket(&listener, port, &state, &GENERATION, gen)?;
    drop(listener); // exactly one callback is served
    let installed = claim_full(server, &ticket, &verifier).and_then(|(cookies, grant)| {
        if GENERATION.load(Ordering::SeqCst) != gen {
            return Err(Stop::Cancelled);
        }
        let Some(w) = any_window(app) else { return fail("no window to sign in") };
        delete_session_cookies(&w, server); // an old `_N` part must not outlive a shorter new session
        for c in &cookies {
            w.set_cookie(build_cookie(server, c)).or_else(|_| fail("the web view refused the session cookie"))?;
        }
        crate::session_store::save_soon(app); // SPEC §764: a copy in the system's credential store
        // Computer use (off unless the server and `config.json` both say so): keep the device grant; the sign-in itself never fails for it.
        if let Some(g) = grant {
            let path = app.state::<crate::State>().path.clone();
            if crate::device_channel::save_grant(&path, &server.origin().ascii_serialization(), &g).is_err() {
                eprintln!("sign-in: the device grant could not be stored");
            }
        }
        Ok(())
    });
    let (code, reason, msg) = match &installed {
        Ok(()) => (200, "OK", "Signed in. You can close this tab and go back to the app.".to_string()),
        Err(Stop::Failed(m)) => (400, "Bad Request", format!("Sign-in failed: {m}.")),
        Err(Stop::Cancelled) => (400, "Bad Request", "This sign-in was replaced by a newer one.".to_string()),
    };
    let _ = stream.write_all(&http_response(code, reason, &msg));
    let _ = stream.flush();
    installed?;
    reload_windows(app, server);
    if let Some(w) = app.get_webview_window(crate::product(app).main_label()) {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
    Ok(())
}

/// «Sign in…»: the system browser, then the session. A second call cancels the first.
pub fn sign_in(app: &AppHandle) {
    let Some(server) = crate::server(app) else {
        notice(app, "set the server address first");
        return;
    };
    if server.scheme() != "https" {
        notice(app, "signing in needs an https server address");
        return;
    }
    let gen = GENERATION.fetch_add(1, Ordering::SeqCst) + 1;
    let app = app.clone();
    IN_PROGRESS.store(true, Ordering::SeqCst);
    let _ = std::thread::Builder::new().name("eri-sign-in".into()).spawn(move || {
        let r = run(&app, &server, gen);
        if GENERATION.load(Ordering::SeqCst) == gen {
            IN_PROGRESS.store(false, Ordering::SeqCst);
        }
        match r {
            Ok(()) => HAD_SESSION.store(true, Ordering::SeqCst),
            Err(Stop::Cancelled) => {}
            Err(Stop::Failed(m)) => notice(&app, &m),
        }
    });
}

/// «Sign out»: deletes the session cookies of every window (they share one
/// store) and loads the server again, which asks for a login.
pub fn sign_out(app: &AppHandle) {
    GENERATION.fetch_add(1, Ordering::SeqCst); // a sign-in in progress is dropped
    IN_PROGRESS.store(false, Ordering::SeqCst);
    HAD_SESSION.store(false, Ordering::SeqCst); // the redirect that follows is not a lost session
    let Some(server) = crate::server(app) else { return };
    let app = app.clone();
    let _ = std::thread::Builder::new().name("eri-sign-out".into()).spawn(move || {
        if let Some(w) = any_window(&app) {
            delete_session_cookies(&w, &server);
        }
        crate::session_store::forget(&app, &server); // SPEC §764: and the copy in the credential store
        crate::offline::forget(&app.state::<crate::State>().path); // SPEC §765: the readable copy goes with the session
        crate::continuity::forget(&app); // SPEC §766: and the titles in the system index
        reload_windows(&app, &server);
    });
}

/// «Reload»: every server window loads its page again.
pub fn reload(app: &AppHandle) {
    for (label, w) in app.webview_windows() {
        if page_for(app, &label).is_some() {
            let _ = w.eval("location.reload()");
        }
    }
}

// ── when to start a sign-in by itself (pure decision + the glue) ────────────

/// What the login page said when asked with the web view's cookies.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Probe {
    /// 200: logged in, or a server with no login wall.
    LoggedIn,
    /// A redirect to the identity provider, 401 or 403: no valid session.
    LoginWall,
    /// Network error or a 5xx: say nothing, try next time.
    Unreachable,
}

#[derive(Debug, PartialEq)]
pub enum Action {
    Nothing,
    SignIn,
}

/// Automatic sign-ins never overlap and never repeat within this time.
pub const AUTO_COOLDOWN: Duration = Duration::from_secs(600);

fn cooled_down(since_last: Option<Duration>) -> bool {
    since_last.map_or(true, |d| d >= AUTO_COOLDOWN)
}

/// At start and after a server change. The cookie's presence proves nothing (an
/// expired or revoked session still has its cookie): the probe decides, and a
/// cookie only matters to say there was a session to lose.
pub fn decide_start(_has_cookie: bool, probe: Probe, since_last: Option<Duration>, in_progress: bool) -> Action {
    if in_progress || probe != Probe::LoginWall || !cooled_down(since_last) {
        return Action::Nothing;
    }
    Action::SignIn
}

/// A window navigated OFF the server to another https origin (the identity
/// provider's redirect). Only when this window had a session before: a person
/// doing a first, ordinary web login is left alone.
pub fn decide_nav(had_session: bool, off_origin_https: bool, since_last: Option<Duration>, in_progress: bool) -> Action {
    if !had_session || !off_origin_https || in_progress || !cooled_down(since_last) {
        return Action::Nothing;
    }
    Action::SignIn
}

static HAD_SESSION: AtomicBool = AtomicBool::new(false);
static IN_PROGRESS: AtomicBool = AtomicBool::new(false);
static LAST_AUTO: Mutex<Option<Instant>> = Mutex::new(None);

fn since_last_auto() -> Option<Duration> {
    LAST_AUTO.lock().ok().and_then(|g| g.map(|t| t.elapsed()))
}

fn cookie_header(cookies: &[Cookie<'static>]) -> String {
    cookies.iter().map(|c| format!("{}={}", c.name(), c.value())).collect::<Vec<_>>().join("; ")
}

fn probe_login_page(app: &AppHandle, server: &Url, cookies: &[Cookie<'static>]) -> Probe {
    let url = server.join(LOGIN_PAGE).expect("a fixed path joins an origin");
    let mut req = agent().get(url.as_str());
    if !cookies.is_empty() {
        req = req.header("Cookie", &cookie_header(cookies));
    }
    match req.call() {
        Ok(r) => {
            absorb_renewal(app, server, r.headers());
            match r.status().as_u16() {
                200 => Probe::LoggedIn,
                301 | 302 | 303 | 307 | 308 | 401 | 403 => Probe::LoginWall,
                _ => Probe::Unreachable,
            }
        }
        Err(_) => Probe::Unreachable,
    }
}

fn auto_start(app: &AppHandle) {
    if let Ok(mut g) = LAST_AUTO.lock() {
        *g = Some(Instant::now());
    }
    sign_in(app);
}

/// On start and after a new server address: ask the login page with the web
/// view's own session cookies. A redirect/401 means the session is gone (or
/// never was): start the sign-in. 200 means logged in (or a server without a
/// login wall, the LAN port: left alone); a network error does nothing.
pub fn auto_sign_in(app: &AppHandle) {
    let Some(server) = crate::server(app) else { return };
    if server.scheme() != "https" {
        return;
    }
    let app = app.clone();
    let _ = std::thread::Builder::new().name("eri-sign-in-check".into()).spawn(move || {
        std::thread::sleep(Duration::from_secs(2)); // let the first window exist
        let cookies = any_window(&app).map(|w| session_cookies(&w, &server)).unwrap_or_default();
        let probe = probe_login_page(&app, &server, &cookies);
        if probe == Probe::LoggedIn && !cookies.is_empty() {
            HAD_SESSION.store(true, Ordering::SeqCst);
        }
        if decide_start(!cookies.is_empty(), probe, since_last_auto(), IN_PROGRESS.load(Ordering::SeqCst)) == Action::SignIn {
            HAD_SESSION.store(false, Ordering::SeqCst);
            auto_start(&app);
        }
    });
}

/// Called for every navigation of a server window (which is always allowed).
/// A move from the server to another https origin after a session existed is
/// the proxy sending a lost session to the identity provider.
pub fn on_navigation(app: &AppHandle, server: &Url, to: &Url) {
    let off = to.scheme() == "https" && to.origin() != server.origin();
    if decide_nav(HAD_SESSION.load(Ordering::SeqCst), off, since_last_auto(), IN_PROGRESS.load(Ordering::SeqCst)) == Action::SignIn {
        HAD_SESSION.store(false, Ordering::SeqCst);
        let app = app.clone();
        let _ = std::thread::Builder::new().name("eri-sign-in-nav".into()).spawn(move || auto_start(&app));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ST: &str = "abcdefghijklmnopqrstuvwxyz012345";
    const TK: &str = "TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT";

    fn req(target: &str, host: &str) -> Vec<u8> {
        format!("GET {target} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: x\r\n\r\n").into_bytes()
    }

    #[test]
    fn random_tokens_are_43_url_safe_characters_and_differ() {
        let (a, b) = (random_token(), random_token());
        assert_eq!(a.len(), 43);
        assert!(is_token(&a) && is_token(&b));
        assert_ne!(a, b);
    }

    #[test]
    fn challenge_matches_the_rfc_7636_vector() {
        assert_eq!(challenge_for("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"), "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM");
        assert_eq!(challenge_for(&random_token()).len(), 43);
    }

    #[test]
    fn login_url_carries_port_state_challenge() {
        let s = Url::parse("https://brain.example.org").unwrap();
        let u = login_url(&s, 49152, ST, "CH");
        assert_eq!(u.as_str(), format!("https://brain.example.org/desktop-login.html?port=49152&state={ST}&challenge=CH"));
        let s = Url::parse("https://brain.example.org:8443").unwrap();
        assert!(login_url(&s, 1, ST, "C").as_str().starts_with("https://brain.example.org:8443/desktop-login.html?"));
    }

    #[test]
    fn accepts_the_real_callback() {
        let r = req(&format!("/cb?ticket={TK}&state={ST}"), "127.0.0.1:49152");
        assert_eq!(parse_callback(&r, 49152, ST), Ok(TK.to_string()));
        // any order, other parameters ignored, Host in any case
        let r = req(&format!("/cb?x=1&state={ST}&ticket={TK}"), "127.0.0.1:49152");
        assert_eq!(parse_callback(&r, 49152, ST), Ok(TK.to_string()));
    }

    #[test]
    fn refuses_a_wrong_or_missing_state() {
        let r = req(&format!("/cb?ticket={TK}&state=other"), "127.0.0.1:49152");
        assert_eq!(parse_callback(&r, 49152, ST), Err(Reject::BadState));
        let r = req(&format!("/cb?ticket={TK}"), "127.0.0.1:49152");
        assert_eq!(parse_callback(&r, 49152, ST), Err(Reject::BadState));
        let r = req(&format!("/cb?ticket={TK}&state={}", &ST[..ST.len() - 1]), "127.0.0.1:49152");
        assert_eq!(parse_callback(&r, 49152, ST), Err(Reject::BadState));
    }

    #[test]
    fn refuses_a_bad_ticket() {
        for t in ["", "short", &"T".repeat(44), &format!("{}!", "T".repeat(42))] {
            let r = req(&format!("/cb?ticket={t}&state={ST}"), "127.0.0.1:49152");
            assert_eq!(parse_callback(&r, 49152, ST), Err(Reject::BadTicket), "{t}");
        }
        let r = req(&format!("/cb?state={ST}"), "127.0.0.1:49152");
        assert_eq!(parse_callback(&r, 49152, ST), Err(Reject::BadTicket));
    }

    #[test]
    fn refuses_repeated_parameters() {
        let r = req(&format!("/cb?ticket={TK}&ticket={TK}&state={ST}"), "127.0.0.1:49152");
        assert_eq!(parse_callback(&r, 49152, ST), Err(Reject::Malformed));
        let r = req(&format!("/cb?ticket={TK}&state={ST}&state={ST}"), "127.0.0.1:49152");
        assert_eq!(parse_callback(&r, 49152, ST), Err(Reject::Malformed));
    }

    #[test]
    fn refuses_other_paths_methods_and_forms() {
        let q = format!("ticket={TK}&state={ST}");
        for t in [format!("/cbx?{q}"), format!("/?{q}"), format!("//cb?{q}"), format!("/cb/?{q}"), format!("http://evil.example/cb?{q}"), "/favicon.ico".to_string(), "/cb".to_string()] {
            assert_eq!(parse_callback(&req(&t, "127.0.0.1:49152"), 49152, ST), Err(Reject::NotCallback), "{t}");
        }
        let post = format!("POST /cb?{q} HTTP/1.1\r\nHost: 127.0.0.1:49152\r\n\r\n").into_bytes();
        assert_eq!(parse_callback(&post, 49152, ST), Err(Reject::BadMethod));
    }

    #[test]
    fn refuses_a_wrong_host() {
        let q = format!("/cb?ticket={TK}&state={ST}");
        for h in ["evil.example", "127.0.0.1:49153", "127.0.0.1", "localhost:49152", "[::1]:49152"] {
            assert_eq!(parse_callback(&req(&q, h), 49152, ST), Err(Reject::BadHost), "{h}");
        }
        let none = format!("GET {q} HTTP/1.1\r\n\r\n").into_bytes();
        assert_eq!(parse_callback(&none, 49152, ST), Err(Reject::BadHost));
        let twice = format!("GET {q} HTTP/1.1\r\nHost: 127.0.0.1:49152\r\nhost: 127.0.0.1:49152\r\n\r\n").into_bytes();
        assert_eq!(parse_callback(&twice, 49152, ST), Err(Reject::BadHost));
    }

    #[test]
    fn refuses_malformed_and_oversized_requests() {
        assert_eq!(parse_callback(b"GET /cb?x HTTP/1.1\r\nHost: a", 1, ST), Err(Reject::Incomplete));
        assert_eq!(parse_callback(b"", 1, ST), Err(Reject::Incomplete));
        assert_eq!(parse_callback(&vec![b'a'; MAX_HEAD], 1, ST), Err(Reject::TooLarge));
        let mut big = b"GET /cb?".to_vec();
        big.extend(vec![b'a'; MAX_HEAD + 10]);
        big.extend_from_slice(b"\r\n\r\n");
        assert_eq!(parse_callback(&big, 1, ST), Err(Reject::TooLarge));
        for bad in [&b"\r\n\r\n"[..], b"GET\r\n\r\n", b"GET /cb\r\n\r\n", b"GET /cb?a HTTP/2\r\n\r\n", b"GET /cb?a HTTP/1.1 x\r\n\r\n", b"\xff\xfe\r\n\r\n"] {
            assert_eq!(parse_callback(bad, 1, ST), Err(Reject::Malformed), "{bad:?}");
        }
    }

    #[test]
    fn answers_are_never_cached_and_say_what_they_are() {
        let r = String::from_utf8(http_response(200, "OK", "Done")).unwrap();
        assert!(r.starts_with("HTTP/1.1 200 OK\r\n"));
        for h in ["Cache-Control: no-store", "Referrer-Policy: no-referrer", "Connection: close", "Content-Security-Policy: default-src 'none'"] {
            assert!(r.contains(h), "{h}");
        }
        let (head, body) = r.split_once("\r\n\r\n").unwrap();
        assert!(head.contains(&format!("Content-Length: {}", body.len())));
    }


    #[test]
    fn a_renewed_session_cookie_is_picked_up_and_a_clearing_one_never_alone() {
        let now = 1_000_000;
        let r = renewed_cookies(&["_oauth2_proxy_0=NEWa|b; Path=/; Max-Age=2592000; HttpOnly; Secure; SameSite=Lax", "_oauth2_proxy_csrf=zzz; Path=/; Max-Age=900", "other=1"], now);
        assert_eq!(r.set, vec![Claimed { name: "_oauth2_proxy_0".into(), value: "NEWa|b".into(), max_age: 2_592_000 }]);
        assert!(r.gone.is_empty());
        // a shorter session: the part the proxy clears goes away, but only together with a renewal
        let r = renewed_cookies(&["_oauth2_proxy_0=N; Max-Age=3600", "_oauth2_proxy_1=; Max-Age=0"], now);
        assert_eq!((r.set.len(), r.gone.as_slice()), (1, &["_oauth2_proxy_1".to_string()][..]));
        // the proxy clearing the session (a failed refresh) must not wipe the web view from a background request
        let r = renewed_cookies(&["_oauth2_proxy=; Max-Age=0; Path=/", "_oauth2_proxy=x; Expires=Thu, 01 Jan 1970 00:00:00 GMT"], now);
        assert_eq!(r, Renewed::default());
        // Expires instead of Max-Age, a bad value, a session cookie
        let r = renewed_cookies(&["_oauth2_proxy=A; Expires=Mon, 12 Jan 1970 13:46:40 GMT"], 900_000); // 1_000_000 s after the epoch
        assert_eq!(r.set[0].max_age, 100_000);
        assert!(renewed_cookies(&["_oauth2_proxy=a b; Max-Age=3600"], now).set.is_empty(), "a value with a space is not a cookie-octet string");
        assert_eq!(renewed_cookies(&["_oauth2_proxy=S"], now).set[0].max_age, MAX_COOKIE_AGE_S);
    }

    /// The regression: a background request that sends the session cookie and drops the proxy's renewal kills a session whose refresh
    /// token rotates. Every file that sends the cookie must hand the response to `absorb_renewal`.
    #[test]
    fn every_background_request_with_the_session_absorbs_the_renewal() {
        for (name, src) in [("notifier", include_str!("notifier.rs")), ("offline", include_str!("offline.rs")), ("continuity", include_str!("continuity.rs"))] {
            let sends = src.matches("session_cookie_header(").count();
            let absorbs = src.matches("absorb_renewal(").count();
            assert!(sends > 0 && absorbs >= sends, "{name}: {sends} requests carry the session cookie but only {absorbs} absorb its renewal");
        }
        let me = include_str!("auth.rs");
        let prod = &me[..me.find("#[cfg(test)]\nmod tests").unwrap()];
        assert!(prod.contains("absorb_renewal(app, server, r.headers())"), "the sign-in probe must absorb the renewal too");
    }

    #[test]
    fn claim_answer_is_validated() {
        let ok = r#"{"cookies":[{"name":"_oauth2_proxy_0","value":"abc|DEF-1_2","max_age":2592000},{"name":"_oauth2_proxy_1","value":"x","max_age":2592000}],"extra":1}"#;
        let v = parse_claim(ok).unwrap();
        assert_eq!(v.len(), 2);
        assert_eq!(v[0], Claimed { name: "_oauth2_proxy_0".into(), value: "abc|DEF-1_2".into(), max_age: 2_592_000 });
        for bad in [
            "", "<html>login</html>", "{}", r#"{"cookies":[]}"#,
            r#"{"cookies":[{"name":"sid","value":"x","max_age":3600}]}"#,
            r#"{"cookies":[{"name":"_oauth2 x","value":"x","max_age":3600}]}"#,
            r#"{"cookies":[{"name":"_oauth2_proxy","value":"a b","max_age":3600}]}"#,
            r#"{"cookies":[{"name":"_oauth2_proxy","value":"a;b","max_age":3600}]}"#,
            r#"{"cookies":[{"name":"_oauth2_proxy","value":"","max_age":3600}]}"#,
            r#"{"cookies":[{"name":"_oauth2_proxy","value":"x","max_age":5}]}"#,
            r#"{"cookies":[{"name":"_oauth2_proxy","value":"x","max_age":999999999}]}"#,
        ] {
            assert!(parse_claim(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn cookie_is_host_only_http_only_lax_and_secure_on_https() {
        let c = Claimed { name: "_oauth2_proxy".into(), value: "v".into(), max_age: 3600 };
        let k = build_cookie(&Url::parse("https://brain.example.org").unwrap(), &c);
        assert_eq!(k.name(), "_oauth2_proxy");
        assert_eq!(k.value(), "v");
        assert_eq!(k.domain(), Some("brain.example.org")); // no leading dot
        assert_eq!(k.path(), Some("/"));
        assert_eq!(k.secure(), Some(true));
        assert_eq!(k.http_only(), Some(true));
        assert_eq!(k.same_site(), Some(SameSite::Lax));
        assert_eq!(k.max_age().map(|d| d.whole_seconds()), Some(3600));
        let k = build_cookie(&Url::parse("http://brain.example.org").unwrap(), &c);
        assert_eq!(k.secure(), Some(false));
    }

    #[test]
    fn constant_time_compare() {
        assert!(ct_eq(b"abc", b"abc"));
        assert!(!ct_eq(b"abc", b"abd"));
        assert!(!ct_eq(b"abc", b"ab"));
    }

    #[test]
    fn start_decision_trusts_the_probe_not_the_cookie() {
        let none = None;
        // an expired session still has its cookie: the login wall says so
        assert_eq!(decide_start(true, Probe::LoginWall, none, false), Action::SignIn);
        assert_eq!(decide_start(false, Probe::LoginWall, none, false), Action::SignIn);
        assert_eq!(decide_start(true, Probe::LoggedIn, none, false), Action::Nothing);
        assert_eq!(decide_start(false, Probe::LoggedIn, none, false), Action::Nothing); // no login wall at all
        assert_eq!(decide_start(true, Probe::Unreachable, none, false), Action::Nothing);
        assert_eq!(decide_start(false, Probe::LoginWall, none, true), Action::Nothing); // one at a time
        assert_eq!(decide_start(false, Probe::LoginWall, Some(Duration::from_secs(5)), false), Action::Nothing);
        assert_eq!(decide_start(false, Probe::LoginWall, Some(AUTO_COOLDOWN), false), Action::SignIn);
    }

    #[test]
    fn navigation_decision_needs_a_lost_session_and_a_cooldown() {
        assert_eq!(decide_nav(true, true, None, false), Action::SignIn);
        assert_eq!(decide_nav(false, true, None, false), Action::Nothing); // a first ordinary web login
        assert_eq!(decide_nav(true, false, None, false), Action::Nothing); // still on the server
        assert_eq!(decide_nav(true, true, None, true), Action::Nothing);
        assert_eq!(decide_nav(true, true, Some(Duration::from_secs(599)), false), Action::Nothing);
        assert_eq!(decide_nav(true, true, Some(Duration::from_secs(601)), false), Action::SignIn);
    }

    #[test]
    fn cookie_header_joins_name_value_pairs() {
        let a = Cookie::build(("_oauth2_proxy_0", "a")).build();
        let b = Cookie::build(("_oauth2_proxy_1", "b")).build();
        assert_eq!(cookie_header(&[a, b]), "_oauth2_proxy_0=a; _oauth2_proxy_1=b");
        assert_eq!(cookie_header(&[]), "");
    }

    // ── real sockets on the loopback ────────────────────────────────────────

    fn listener() -> (TcpListener, u16) {
        let l = TcpListener::bind(SocketAddr::from((Ipv4Addr::LOCALHOST, 0))).unwrap();
        l.set_nonblocking(true).unwrap();
        let p = l.local_addr().unwrap().port();
        (l, p)
    }

    fn talk(port: u16, request: &str) -> String {
        let mut c = TcpStream::connect(("127.0.0.1", port)).unwrap();
        c.write_all(request.as_bytes()).unwrap();
        let mut out = String::new();
        let _ = c.read_to_string(&mut out);
        out
    }

    #[test]
    fn the_listener_ignores_strangers_and_serves_one_callback() {
        let counter = AtomicU64::new(1000);
        let (l, port) = listener();
        let client = std::thread::spawn(move || {
            let wrong = talk(port, &format!("GET /cb?ticket={TK}&state=nope HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n"));
            let other = talk(port, &format!("GET /favicon.ico HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n"));
            let mut ok = TcpStream::connect(("127.0.0.1", port)).unwrap();
            ok.write_all(format!("GET /cb?ticket={TK}&state={ST} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n").as_bytes()).unwrap();
            (wrong, other)
        });
        let (ticket, mut stream) = match wait_for_ticket(&l, port, ST, &counter, 1000) {
            Ok(x) => x,
            Err(_) => panic!("no ticket"),
        };
        assert_eq!(ticket, TK);
        stream.write_all(&http_response(200, "OK", "done")).unwrap();
        let (wrong, other) = client.join().unwrap();
        assert!(wrong.starts_with("HTTP/1.1 400"), "{wrong}");
        assert!(other.starts_with("HTTP/1.1 404"), "{other}");
        drop(stream);
        drop(l);
        assert!(TcpStream::connect(("127.0.0.1", port)).is_err(), "the port is closed after the one callback");
    }

    #[test]
    fn a_newer_sign_in_cancels_the_waiting_one() {
        let (l, port) = listener();
        let counter = AtomicU64::new(8);
        assert!(matches!(wait_for_ticket(&l, port, ST, &counter, 7), Err(Stop::Cancelled)));
    }

    #[test]
    fn a_slow_request_is_cut_off() {
        let (l, port) = listener();
        let c = std::thread::spawn(move || {
            let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
            let started = Instant::now();
            // a byte every 1.5 s: each read is well inside any per-read timeout
            while started.elapsed() < Duration::from_secs(8) {
                if s.write_all(b"G").is_err() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(1500));
            }
        });
        let (mut stream, _) = loop {
            match l.accept() {
                Ok(x) => break x,
                Err(_) => std::thread::sleep(Duration::from_millis(20)),
            }
        };
        stream.set_nonblocking(false).unwrap();
        let t = Instant::now();
        assert!(read_head(&mut stream).is_err());
        assert!(t.elapsed() < Duration::from_secs(7), "{:?}", t.elapsed());
        drop(stream);
        let _ = c.join();
    }

    /// One-answer HTTP server for the claim call.
    fn fake_server(answer: &'static str) -> Url {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        std::thread::spawn(move || {
            if let Ok((mut s, _)) = l.accept() {
                let mut buf = [0u8; 4096];
                let n = s.read(&mut buf).unwrap_or(0);
                assert!(String::from_utf8_lossy(&buf[..n]).starts_with("POST /assist/v1/desktop/claim "));
                let _ = s.write_all(answer.as_bytes());
            }
        });
        Url::parse(&format!("http://127.0.0.1:{port}")).unwrap()
    }

    #[test]
    fn claim_reads_the_cookies() {
        let body = r#"{"cookies":[{"name":"_oauth2_proxy","value":"abc","max_age":3600}]}"#;
        let answer: &'static str = Box::leak(format!("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len()).into_boxed_str());
        let got = match claim(&fake_server(answer), TK, TK) { Ok(c) => c, Err(_) => panic!("claim failed") };
        assert_eq!(got.len(), 1);
        assert_eq!(got[0].name, "_oauth2_proxy");
    }

    #[test]
    fn claim_does_not_follow_a_redirect() {
        // a login wall in front of the route would 302 to the identity provider: never re-send the verifier there
        let answer = "HTTP/1.1 302 Found\r\nLocation: https://idp.example.org/login\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
        match claim(&fake_server(answer), TK, TK) {
            Err(Stop::Failed(m)) => assert!(m.contains("redirected"), "{m}"),
            _ => panic!("a redirect must be an error"),
        }
    }

    #[test]
    fn claim_reports_a_refused_ticket() {
        let answer = "HTTP/1.1 400 Bad Request\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}";
        match claim(&fake_server(answer), TK, TK) {
            Err(Stop::Failed(m)) => assert!(m.contains("refused the ticket"), "{m}"),
            _ => panic!("expected a refusal"),
        }
    }
}
