// SPDX-License-Identifier: MPL-2.0
//! The routes. Every answer for "no such link", "expired", "revoked" and "wrong password" is the same page with the same status and
//! the same work (a dummy password verification for an unknown id).

use crate::bundle::{self, Bundle};
use crate::config::Config;
use crate::events::Events;
use crate::limits::{Counters, ReportLimit, Reserve, Throttle, ZIP_UNIT};
use crate::page::{self, Lang};
use crate::policy;
use crate::session::{Session, Sessions};
use axum::body::Body;
use axum::extract::{ConnectInfo, DefaultBodyLimit, Path, Query, State};
use axum::http::{HeaderMap, HeaderValue, Method, StatusCode, header};
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use bytes::Bytes;
use eri_share_core::{ids, names, pass};
use std::collections::HashMap;
use std::net::{IpAddr, SocketAddr};
use std::sync::Arc;
use std::time::{Instant, SystemTime, UNIX_EPOCH};
use tokio::io::{AsyncReadExt, AsyncSeekExt};
use tokio::sync::Semaphore;

const CSS: &str = include_str!("../assets/app.css");
const ORB: &str = include_str!("../assets/orb.svg");
const DUMMY_ID: &str = "AAAAAAAAAAAAAAAAAAAAAA";
const PAGE_CSP: &str = "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'";
const FILE_CSP: &str = "default-src 'none'; sandbox";

pub struct App {
    pub cfg: Config,
    pub sessions: Sessions,
    pub throttle: Throttle,
    pub counters: Counters,
    pub reports: ReportLimit,
    pub events: Events,
    pub verify: Arc<Semaphore>,
    pub zips: Arc<Semaphore>,
    pub streams: Arc<Semaphore>,
}

impl App {
    pub fn new(cfg: Config) -> Result<App, String> {
        if bundle::writable(&cfg.bundles) && !cfg.allow_writable_bundles {
            return Err("the bundle area is writable: it must be mounted read-only".into());
        }
        let events = Events::new(&cfg.state, cfg.events_share_max)
            .map_err(|e| format!("state directory: {e}"))?;
        Ok(App {
            sessions: Sessions::new().map_err(|e| e.to_string())?,
            throttle: Throttle::new(
                cfg.lockout_attempts,
                cfg.lockout_secs,
                Some(cfg.state.join("locks")),
            ),
            counters: Counters::default(),
            reports: ReportLimit::default(),
            events,
            verify: Arc::new(Semaphore::new(cfg.verify_slots)),
            zips: Arc::new(Semaphore::new(cfg.max_zips)),
            streams: Arc::new(Semaphore::new(cfg.max_streams)),
            cfg,
        })
    }
}

fn now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| i64::try_from(d.as_secs()).unwrap_or(0))
}

pub fn router(app: Arc<App>) -> axum::Router {
    axum::Router::new()
        .route("/", get(home))
        .route("/healthz", get(|| async { "ok" }))
        .route(
            "/robots.txt",
            get(|| async {
                (
                    [(header::CONTENT_TYPE, "text/plain")],
                    "User-agent: *\nDisallow: /\n",
                )
            }),
        )
        .route("/legal", get(legal).post(legal_post))
        .route(
            "/assets/app.css",
            get(|| async { asset("text/css; charset=utf-8", CSS) }),
        )
        .route(
            "/assets/orb.svg",
            get(|| async { asset("image/svg+xml", ORB) }),
        )
        .route("/{producer}/{id}", get(share_page))
        .route("/{producer}/{id}/unlock", post(unlock))
        .route("/{producer}/{id}/report", post(report))
        .route("/{producer}/{id}/f/{n}", get(file))
        .route("/{producer}/{id}/zip", get(zip))
        .fallback(|| async { (StatusCode::NOT_FOUND, "not found") })
        .layer(DefaultBodyLimit::max(4096))
        .layer(axum::middleware::from_fn(headers))
        .with_state(app)
}

fn asset(ct: &'static str, body: &'static str) -> Response {
    let mut r = Response::new(Body::from(body));
    r.headers_mut()
        .insert(header::CONTENT_TYPE, HeaderValue::from_static(ct));
    r.headers_mut().insert(
        header::CACHE_CONTROL,
        HeaderValue::from_static("public, max-age=86400"),
    );
    r.headers_mut().insert(
        header::CONTENT_SECURITY_POLICY,
        HeaderValue::from_static(FILE_CSP),
    );
    r
}

/// Added to EVERY response; a handler's own value for a header wins.
async fn headers(req: axum::extract::Request, next: Next) -> Response {
    let mut r = next.run(req).await;
    let h = r.headers_mut();
    let mut put = |k: &'static str, v: &'static str| {
        h.entry(k).or_insert(HeaderValue::from_static(v));
    };
    put("cache-control", "private, no-store");
    put("content-security-policy", PAGE_CSP);
    put("x-content-type-options", "nosniff");
    put("referrer-policy", "no-referrer");
    put("x-robots-tag", "noindex, nofollow, noarchive");
    put("x-frame-options", "DENY");
    put("cross-origin-opener-policy", "same-origin");
    put("cross-origin-resource-policy", "same-origin");
    put(
        "permissions-policy",
        "camera=(), microphone=(), geolocation=(), interest-cohort=()",
    );
    put("strict-transport-security", "max-age=31536000");
    r
}

/// The client address: the TCP peer, unless the peer is a trusted proxy and the ONE designated header holds exactly one address.
pub fn client_ip(cfg: &Config, peer: IpAddr, h: &HeaderMap) -> IpAddr {
    let peer = match peer {
        IpAddr::V6(a) => a.to_ipv4_mapped().map_or(IpAddr::V6(a), IpAddr::V4),
        v => v,
    };
    if let Some(name) = &cfg.client_ip_header
        && cfg.trusted_proxies.contains(&peer)
        && let Some(v) = h.get(name.as_str()).and_then(|v| v.to_str().ok())
        && let Ok(ip) = v.trim().parse::<IpAddr>()
    {
        return ip;
    }
    peer
}

fn lang(h: &HeaderMap) -> Lang {
    Lang::from_header(h.get(header::ACCEPT_LANGUAGE).and_then(|v| v.to_str().ok()))
}

fn html(status: StatusCode, body: String) -> Response {
    (
        status,
        [(header::CONTENT_TYPE, "text/html; charset=utf-8")],
        body,
    )
        .into_response()
}

/// The page for "you need the password" and for every failure. The id appears only when it is a valid id.
fn pw_page(l: Lang, producer: &str, id: &str, status: StatusCode, msg: Option<&str>) -> Response {
    pw_page_for(l, producer, id, status, msg, None)
}

/// `sharer` is the name of the person who shared a LIVE link (from its manifest). It appears only where the caller has loaded the bundle.
fn pw_page_for(
    l: Lang,
    producer: &str,
    id: &str,
    status: StatusCode,
    msg: Option<&str>,
    sharer: Option<&str>,
) -> Response {
    // the producer and the id are reflected only when both are valid; anything else gets the same form for a dummy link
    let (p, i) = if policy::of(producer).is_some() && ids::valid_id(id) {
        (producer, id)
    } else {
        ("files", DUMMY_ID)
    };
    html(status, page::password(l, p, i, msg, sharer))
}

/// After a failed attempt the browser is sent back to the form with a GET (Post/Redirect/Get): a POST answer cannot be shown again by the
/// Back button of a page that must not be cached (the browser would have to send the password a second time, and says it cannot).
/// `e` only selects the message; the producer and the id are reflected only when valid, as in the form itself.
fn back_to_form(producer: &str, id: &str, code: &str) -> Response {
    let (p, i) = if policy::of(producer).is_some() && ids::valid_id(id) {
        (producer, id)
    } else {
        ("files", DUMMY_ID)
    };
    let mut r = Response::new(Body::empty());
    *r.status_mut() = StatusCode::SEE_OTHER;
    if let Ok(v) = HeaderValue::from_str(&format!("/{p}/{i}?e={code}")) {
        r.headers_mut().insert(header::LOCATION, v);
    }
    r
}

async fn load(app: &Arc<App>, producer: &str, id: &str) -> Option<Bundle> {
    let (root, id, producer) = (app.cfg.bundles.clone(), id.to_owned(), producer.to_owned());
    let events = app.clone();
    tokio::task::spawn_blocking(move || {
        let mut b = bundle::load(&root, &producer, &id, now())?;
        // a reported link stays held until the owner's release is as recent as the report
        b.held = eri_share_core::hold::is_held(
            events.events.hold_load(&id),
            bundle::released(&root, &id),
        );
        Some(b)
    })
    .await
    .ok()
    .flatten()
}

fn held_page(l: Lang) -> Response {
    html(StatusCode::FORBIDDEN, page::notice(l, &page::Notice::Held))
}

/// Anyone holding the link may report it, without the password (the person who receives an abuse complaint rarely has it). The
/// effect is only a HOLD: nothing is deleted, the owner releases or revokes. Every answer is the same for a link that does not exist.
async fn report(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    headers: HeaderMap,
    Path((producer, id)): Path<(String, String)>,
) -> Response {
    let l = lang(&headers);
    let ip = client_ip(&app.cfg, peer.ip(), &headers);
    if !app.reports.allow(ip, Instant::now()) {
        let mut r = html(
            StatusCode::TOO_MANY_REQUESTS,
            page::notice(l, &page::Notice::Busy),
        );
        r.headers_mut()
            .insert(header::RETRY_AFTER, HeaderValue::from_static("3600"));
        return r;
    }
    let done = || html(StatusCode::OK, page::notice(l, &page::Notice::Reported));
    let Some(b) = load(&app, &producer, &id).await else {
        return done();
    };
    if b.held {
        return done();
    }
    let now_s = now();
    let a = app.clone();
    let stored = tokio::task::spawn_blocking(move || a.events.hold_store(&id, now_s).map(|()| id))
        .await
        .ok()
        .and_then(Result::ok);
    match stored {
        Some(id) => {
            app.events.log(&id, "report", None, ip, now_s);
            done()
        }
        // the hold could not be recorded: say so, do not pretend
        None => html(
            StatusCode::SERVICE_UNAVAILABLE,
            page::notice(l, &page::Notice::Busy),
        ),
    }
}

fn cookie_name(id: &str) -> String {
    format!("__Host-s-{}", ids::short(id))
}

fn session_of(app: &App, headers: &HeaderMap, b: &Bundle) -> Option<Session> {
    let want = cookie_name(&b.m.id);
    headers
        .get_all(header::COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(';'))
        .filter_map(|c| c.trim().split_once('='))
        .find(|(k, _)| *k == want)
        .and_then(|(_, v)| app.sessions.check(&b.m.id, b.m.epoch, now(), v))
}

async fn home(headers: HeaderMap) -> Response {
    html(StatusCode::OK, page::home(lang(&headers)))
}

/// The legal page without a reference. A `?ref=` in the query is NOT read: the reference of the link being reported is the link's own
/// capability id, and a query string is what access logs keep. The "Report" button on a link page posts it (`legal_post`).
async fn legal(State(app): State<Arc<App>>, headers: HeaderMap) -> Response {
    html(
        StatusCode::OK,
        page::legal(lang(&headers), &app.cfg.contact, None),
    )
}

/// The same page, named for one link: the reference arrives as the form field `ref` of a POST, so it never lands in a URL, a log line or
/// a referrer. Read with a deadline and the same 4 KiB cap as the unlock form; anything that is not a canonical `producer/id` is ignored.
async fn legal_post(State(app): State<Arc<App>>, headers: HeaderMap, body: Body) -> Response {
    let body = match tokio::time::timeout(
        std::time::Duration::from_secs(app.cfg.body_timeout_secs),
        axum::body::to_bytes(body, 4096),
    )
    .await
    {
        Ok(Ok(b)) => b,
        Ok(Err(_)) => return (StatusCode::PAYLOAD_TOO_LARGE, "too large").into_response(),
        Err(_) => return (StatusCode::REQUEST_TIMEOUT, "timeout").into_response(),
    };
    let r = form_field(&body, "ref");
    let mut resp = html(
        StatusCode::OK,
        page::legal(lang(&headers), &app.cfg.contact, r.as_deref()),
    );
    resp.headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    resp
}

async fn share_page(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    headers: HeaderMap,
    Path((producer, id)): Path<(String, String)>,
    Query(q): Query<HashMap<String, String>>,
) -> Response {
    let l = lang(&headers);
    let bundle = load(&app, &producer, &id).await;
    let sharer = bundle.as_ref().and_then(|b| b.m.sharer_label.clone());
    if let Some(b) = bundle {
        if b.held {
            return held_page(l);
        }
        if session_of(&app, &headers, &b).is_some() {
            app.events.log(
                &id,
                "view",
                None,
                client_ip(&app.cfg, peer.ip(), &headers),
                now(),
            );
            return html(StatusCode::OK, page::listing(l, &b.m, b.policy, now()));
        }
    }
    // the form again after a failed attempt (see `back_to_form`): the message is what the attempt said, the status what it would have been
    let ip = client_ip(&app.cfg, peer.ip(), &headers);
    let key = if ids::valid_id(&id) {
        id.as_str()
    } else {
        DUMMY_ID
    };
    let (status, msg, wait) = match q.get("e").map(String::as_str) {
        Some("wrong") => (StatusCode::UNAUTHORIZED, Some("wrong"), None),
        Some("busy") => (StatusCode::SERVICE_UNAVAILABLE, Some("busy"), None),
        Some("locked") => match app.throttle.locked(ip, key, Instant::now()) {
            Some(w) => (StatusCode::TOO_MANY_REQUESTS, Some("locked"), Some(w)),
            None => (StatusCode::OK, None, None),
        },
        Some("slow") => match app.throttle.check(ip, key, Instant::now()) {
            Err(w) => (StatusCode::TOO_MANY_REQUESTS, Some("slow"), Some(w)),
            Ok(()) => (StatusCode::OK, None, None),
        },
        _ => (StatusCode::OK, None, None),
    };
    let mut r = pw_page_for(l, &producer, &id, status, msg, sharer.as_deref());
    if let Some(w) = wait
        && let Ok(v) = HeaderValue::from_str(&w.to_string())
    {
        r.headers_mut().insert(header::RETRY_AFTER, v);
    }
    r
}

fn form_password(body: &[u8]) -> Option<String> {
    form_field(body, "password")
}

/// One field of an `application/x-www-form-urlencoded` body, decoded.
fn form_field(body: &[u8], name: &str) -> Option<String> {
    for kv in body.split(|b| *b == b'&') {
        let mut p = kv.splitn(2, |b| *b == b'=');
        if p.next()? == name.as_bytes() {
            let raw: Vec<u8> = p
                .next()
                .unwrap_or_default()
                .iter()
                .map(|b| if *b == b'+' { b' ' } else { *b })
                .collect();
            return Some(
                percent_encoding::percent_decode(&raw)
                    .decode_utf8()
                    .ok()?
                    .into_owned(),
            );
        }
    }
    None
}

async fn unlock(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    headers: HeaderMap,
    Path((producer, id)): Path<(String, String)>,
    body: Body,
) -> Response {
    let l = lang(&headers);
    let ip = client_ip(&app.cfg, peer.ip(), &headers);
    let t0 = Instant::now();
    // The limits are keyed by the id only when it is a valid one: an attacker-chosen path segment (up to the size of the request head)
    // must not become a key of a table that lives as long as the process.
    let key = if ids::valid_id(&id) {
        id.as_str()
    } else {
        DUMMY_ID
    };
    // the body is read here, not by an extractor, so that it has a deadline: a client that sends the 4 KiB one byte a minute would
    // otherwise hold a connection for ever
    let body = match tokio::time::timeout(
        std::time::Duration::from_secs(app.cfg.body_timeout_secs),
        axum::body::to_bytes(body, 4096),
    )
    .await
    {
        Ok(Ok(b)) => b,
        Ok(Err(_)) => return (StatusCode::PAYLOAD_TOO_LARGE, "too large").into_response(),
        Err(_) => return (StatusCode::REQUEST_TIMEOUT, "timeout").into_response(),
    };
    // every limit BEFORE the hash: first the block after too many wrong passwords, then the growing delay
    if app.throttle.locked(ip, key, t0).is_some() {
        return back_to_form(&producer, &id, "locked");
    }
    if app.throttle.check(ip, key, t0).is_err() {
        return back_to_form(&producer, &id, "slow");
    }
    let Ok(permit) = app.verify.clone().try_acquire_owned() else {
        return back_to_form(&producer, &id, "busy");
    };
    let b = load(&app, &producer, &id).await;
    if b.as_ref().is_some_and(|b| b.held) {
        return held_page(l);
    }
    let given = form_password(&body).unwrap_or_default();
    // an unknown id costs the same as a wrong password
    let target = b
        .as_ref()
        .map_or_else(|| pass::dummy_hash().to_owned(), |b| b.m.password.clone());
    let ok = tokio::task::spawn_blocking(move || {
        let ok = pass::verify_password(&given, &target);
        drop(permit);
        ok
    })
    .await
    .unwrap_or(false);
    let now_s = now();
    match b {
        Some(b) if ok => {
            app.throttle.ok(ip, key);
            let Ok(v) = app
                .sessions
                .issue(&id, b.m.epoch, now_s, app.cfg.session_secs)
            else {
                return pw_page(
                    l,
                    &producer,
                    &id,
                    StatusCode::INTERNAL_SERVER_ERROR,
                    Some("busy"),
                );
            };
            app.events.log(&id, "unlock_ok", None, ip, now_s);
            let mut r = Response::new(Body::empty());
            *r.status_mut() = StatusCode::SEE_OTHER;
            r.headers_mut().insert(
                header::LOCATION,
                HeaderValue::from_str(&format!("/{producer}/{id}"))
                    .unwrap_or(HeaderValue::from_static("/")),
            );
            let c = format!(
                "{}={v}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age={}",
                cookie_name(&id),
                app.cfg.session_secs
            );
            if let Ok(c) = HeaderValue::from_str(&c) {
                r.headers_mut().insert(header::SET_COOKIE, c);
            }
            r
        }
        other => {
            app.throttle.fail(ip, key, Instant::now());
            if other.is_some() {
                app.events.log(&id, "unlock_fail", None, ip, now_s);
            }
            // the attempt that reached the limit says "locked" at once
            let code = if app.throttle.locked(ip, key, Instant::now()).is_some() {
                "locked"
            } else {
                "wrong"
            };
            back_to_form(&producer, &id, code)
        }
    }
}

/// A valid session of a live bundle, or the password page.
async fn gate(
    app: &Arc<App>,
    headers: &HeaderMap,
    producer: &str,
    id: &str,
) -> Result<(Bundle, Session), Response> {
    let l = lang(headers);
    match load(app, producer, id).await {
        Some(b) if b.held => Err(held_page(l)),
        Some(b) => match session_of(app, headers, &b) {
            Some(s) => Ok((b, s)),
            None => Err(pw_page(l, producer, id, StatusCode::UNAUTHORIZED, None)),
        },
        None => Err(pw_page(l, producer, id, StatusCode::UNAUTHORIZED, None)),
    }
}

/// Count the unit before any byte is sent. `Err` answers like an invalid link.
fn reserve(app: &Arc<App>, b: &Bundle, s: &Session, unit: u32) -> Result<Reserve, ()> {
    let Some(max) = b.m.max_downloads else {
        return Ok(Reserve::Again);
    };
    let id = b.m.id.clone();
    match app
        .counters
        .reserve(&id, &s.nonce, unit, max, || app.events.counter_load(&id))
    {
        Reserve::Denied => Err(()),
        r => {
            // the limit stands on this file, written before the first byte, not on the (capped, best effort) event log
            if let Reserve::New(used) = r {
                app.events.counter_store(&id, used);
            }
            Ok(r)
        }
    }
}

fn ascii_name(n: &str) -> String {
    n.chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_' | ' ') {
                c
            } else {
                '_'
            }
        })
        .collect()
}

fn disposition(name: &str) -> String {
    format!(
        "attachment; filename=\"{}\"; filename*=UTF-8''{}",
        ascii_name(name),
        percent_encoding::utf8_percent_encode(name, percent_encoding::NON_ALPHANUMERIC)
    )
}

/// `(start, end)` of a single `bytes=` range, or `Err` for an unsatisfiable one. Anything unusual is the whole file.
fn parse_range(h: &HeaderMap, size: u64) -> Result<Option<(u64, u64)>, ()> {
    let Some(v) = h.get(header::RANGE).and_then(|v| v.to_str().ok()) else {
        return Ok(None);
    };
    let Some(r) = v.strip_prefix("bytes=") else {
        return Ok(None);
    };
    if r.contains(',') {
        return Ok(None);
    }
    let (a, b) = r.split_once('-').ok_or(())?;
    let (start, end) = if a.is_empty() {
        let n: u64 = b.parse().map_err(|_| ())?;
        (size.saturating_sub(n), size.saturating_sub(1))
    } else {
        let s: u64 = a.parse().map_err(|_| ())?;
        let e = if b.is_empty() {
            size.saturating_sub(1)
        } else {
            b.parse::<u64>()
                .map_err(|_| ())?
                .min(size.saturating_sub(1))
        };
        (s, e)
    };
    if size == 0 || start > end || start >= size {
        Err(())
    } else {
        Ok(Some((start, end)))
    }
}

async fn file(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    method: Method,
    headers: HeaderMap,
    Path((producer, id, n)): Path<(String, String, String)>,
    Query(q): Query<HashMap<String, String>>,
) -> Response {
    let (b, s) = match gate(&app, &headers, &producer, &id).await {
        Ok(x) => x,
        Err(r) => return r,
    };
    let Some(e) = n.parse::<u32>().ok().and_then(|n| b.entry(n)) else {
        return (StatusCode::NOT_FOUND, "not found").into_response();
    };
    let range = match parse_range(&headers, e.size) {
        Ok(r) => r,
        Err(()) => {
            let mut r = StatusCode::RANGE_NOT_SATISFIABLE.into_response();
            if let Ok(v) = HeaderValue::from_str(&format!("bytes */{}", e.size)) {
                r.headers_mut().insert(header::CONTENT_RANGE, v);
            }
            return r;
        }
    };
    // a HEAD delivers nothing and counts nothing
    if method == Method::HEAD {
        let mut r = Response::new(Body::empty());
        r.headers_mut()
            .insert(header::CONTENT_LENGTH, HeaderValue::from(e.size));
        r.headers_mut().insert(
            header::CONTENT_TYPE,
            HeaderValue::from_static("application/octet-stream"),
        );
        return r;
    }
    // resources first, the counter last: a refusal for lack of room or a missing blob must not spend the allowance
    let Ok(permit) = app.streams.clone().try_acquire_owned() else {
        return (
            StatusCode::SERVICE_UNAVAILABLE,
            [(header::RETRY_AFTER, "5")],
            "busy",
        )
            .into_response();
    };
    let Ok(std_f) = b.open_blob(e) else {
        return (StatusCode::NOT_FOUND, "not found").into_response();
    };
    let unit = e.n;
    let first = match reserve(&app, &b, &s, unit) {
        Ok(r) => matches!(r, Reserve::New(_)),
        Err(()) => {
            return pw_page(
                lang(&headers),
                &producer,
                &id,
                StatusCode::UNAUTHORIZED,
                None,
            );
        }
    };
    let mut f = tokio::fs::File::from_std(std_f);
    let (start, end) = range.unwrap_or((0, e.size.saturating_sub(1)));
    if start > 0 && f.seek(std::io::SeekFrom::Start(start)).await.is_err() {
        return (StatusCode::INTERNAL_SERVER_ERROR, "error").into_response();
    }
    if first || (b.m.max_downloads.is_none() && start == 0) {
        app.events.log(
            &id,
            "download",
            Some(e.n),
            client_ip(&app.cfg, peer.ip(), &headers),
            now(),
        );
    }
    let len = if e.size == 0 { 0 } else { end - start + 1 };
    // inline only for what the producer sniffed as a safe image kind, only when asked, and never under a download limit (it would be a
    // download that does not count)
    let inline = q.get("inline").is_some_and(|v| v == "1")
        && e.inline
        && b.policy.inline
        && b.m.max_downloads.is_none();
    let ct = if inline {
        names::inline_type(&e.kind).unwrap_or("application/octet-stream")
    } else {
        "application/octet-stream"
    };
    let stream = futures_util::stream::unfold((f, len, permit), |(mut f, left, p)| async move {
        if left == 0 {
            return None;
        }
        let mut buf = vec![0_u8; usize::try_from(left.min(64 * 1024)).unwrap_or(64 * 1024)];
        match f.read(&mut buf).await {
            Ok(0) => None,
            Ok(k) => {
                buf.truncate(k);
                Some((
                    Ok::<Bytes, std::io::Error>(Bytes::from(buf)),
                    (f, left - k as u64, p),
                ))
            }
            Err(e) => Some((Err(e), (f, 0, p))),
        }
    });
    let mut r = Response::new(Body::from_stream(stream));
    *r.status_mut() = if range.is_some() {
        StatusCode::PARTIAL_CONTENT
    } else {
        StatusCode::OK
    };
    let h = r.headers_mut();
    h.insert(header::CONTENT_TYPE, HeaderValue::from_static(ct));
    h.insert(header::CONTENT_LENGTH, HeaderValue::from(len));
    h.insert(header::ACCEPT_RANGES, HeaderValue::from_static("bytes"));
    h.insert(
        header::CONTENT_SECURITY_POLICY,
        HeaderValue::from_static(FILE_CSP),
    );
    if !inline && let Ok(v) = HeaderValue::from_str(&disposition(names::leaf(&e.path))) {
        h.insert(header::CONTENT_DISPOSITION, v);
    }
    if range.is_some()
        && let Ok(v) = HeaderValue::from_str(&format!("bytes {start}-{end}/{}", e.size))
    {
        h.insert(header::CONTENT_RANGE, v);
    }
    r
}

async fn zip(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    method: Method,
    headers: HeaderMap,
    Path((producer, id)): Path<(String, String)>,
) -> Response {
    let (b, s) = match gate(&app, &headers, &producer, &id).await {
        Ok(x) => x,
        Err(r) => return r,
    };
    if b.m.mode != "download" || !b.policy.zip {
        return (StatusCode::NOT_FOUND, "not found").into_response();
    }
    if method == Method::HEAD {
        return Response::new(Body::empty());
    }
    let Ok(permit) = app.zips.clone().try_acquire_owned() else {
        return (
            StatusCode::SERVICE_UNAVAILABLE,
            [(header::RETRY_AFTER, "10")],
            "busy",
        )
            .into_response();
    };
    let first = match reserve(&app, &b, &s, ZIP_UNIT) {
        Ok(r) => matches!(r, Reserve::New(_)),
        Err(()) => {
            return pw_page(
                lang(&headers),
                &producer,
                &id,
                StatusCode::UNAUTHORIZED,
                None,
            );
        }
    };
    if first || b.m.max_downloads.is_none() {
        app.events.log(
            &id,
            "zip",
            None,
            client_ip(&app.cfg, peer.ip(), &headers),
            now(),
        );
    }
    let title = names::leaf(&b.m.title.replace('/', "_")).to_owned();
    let mut rx = crate::zipstream::start(b, permit);
    let stream = futures_util::stream::poll_fn(move |cx| rx.poll_recv(cx));
    let mut r = Response::new(Body::from_stream(stream));
    let h = r.headers_mut();
    h.insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("application/zip"),
    );
    h.insert(
        header::CONTENT_SECURITY_POLICY,
        HeaderValue::from_static(FILE_CSP),
    );
    if let Ok(v) = HeaderValue::from_str(&disposition(&format!(
        "{}.zip",
        if title.is_empty() { "files" } else { &title }
    ))) {
        h.insert(header::CONTENT_DISPOSITION, v);
    }
    r
}
