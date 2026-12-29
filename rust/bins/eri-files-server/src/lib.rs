// SPDX-License-Identifier: MPL-2.0
//! ERI Files server: the native JSON API (`/v1/files`), the WebDAV bridge (`/dav` and the
//! Nextcloud-compatible `/remote.php/dav/files`), authentication, and the background workers.
//!
//! Trust: this binary parses files and documents of users, so it is its own binary, with no
//! database credentials of the rest of the installation and no Docker socket (docs/dev/rust.md,
//! "one binary per trust level").

pub mod api;
pub mod ask;
pub mod auth;
pub mod browse;
pub mod config;
pub mod corpus;
pub mod dav;
pub mod golden;
pub mod identity_import;
pub mod links;
pub mod lockcap;
pub mod media;
pub mod notify;
pub mod office_new;
pub mod preview;
pub mod runner;
pub mod scope;
pub mod session;
pub mod share;
pub mod sharelinks;
pub mod sharesettings;
pub mod sort;
pub mod uploads;
pub mod wopi;

use auth::{Auth, Cred, Principal};
use axum::body::Body;
use axum::extract::{Request, State};
use axum::http::{HeaderValue, StatusCode, header};
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use config::Config;
use dav::{Bridge, Ctx, Root};
use dav_server::DavHandler;
use dav_server::memls::MemLs;
use eri_files_core::Store;
use eri_files_core::compat::Compat;
use std::sync::{Arc, Mutex};
use std::time::Instant;

pub struct App {
    pub store: Arc<Store>,
    pub auth: Arc<Auth>,
    pub cfg: Config,
    /// Public-link settings stored by the administrator, over the environment values in `cfg` (`sharesettings.rs`).
    pub share_settings: sharesettings::ShareSettings,
    pub bridge: Bridge,
    pub dav_native: DavHandler<Ctx>,
    pub dav_compat: DavHandler<Ctx>,
    pub started: Instant,
    pub shutdown: Arc<std::sync::atomic::AtomicBool>,
    /// Searches and folder pages that run at once (each is a short read; the bound is for a flood).
    pub queries: tokio::sync::Semaphore,
    pub media: Arc<media::Media>,
    pub uploads: Arc<uploads::UploadGate>,
    /// The WOPI host (`ERI_FILES_WOPI=1`, docs/dev/eri-files-wopi.md): `None` = off, every WOPI route answers 404.
    pub wopi: Option<wopi::Wopi>,
}

impl App {
    pub fn new(store: Arc<Store>, cfg: Config, compat: Compat) -> App {
        let map = cfg
            .identity_map_file
            .as_ref()
            .and_then(|p| std::fs::read_to_string(p).ok())
            .and_then(|t| {
                serde_json::from_str::<std::collections::HashMap<String, String>>(&t).ok()
            })
            // the header is lower-cased before the lookup, so the keys must be too
            .map(|m| {
                m.into_iter()
                    .map(|(k, v)| (k.trim().to_ascii_lowercase(), v))
                    .collect::<std::collections::HashMap<_, _>>()
            })
            .unwrap_or_default();
        if cfg.internal_listen.is_some() && map.is_empty() {
            eri_obs::tracing::warn!(
                kind = "identity_map",
                "ERI_FILES_INTERNAL_LISTEN is set but the identity map is empty or unreadable: every e-mail is refused"
            );
        }
        let auth = Arc::new(
            Auth::new(
                store.clone(),
                cfg.brain_api.clone(),
                cfg.identity_header.clone(),
                cfg.identity_shared_scopes.clone(),
            )
            .with_identity_map(map)
            .with_session(
                session::SessionVerifier::new(
                    cfg.session_jwks_url.clone(),
                    cfg.session_audience.clone(),
                    cfg.session_max_ttl,
                )
                .min_gap(std::time::Duration::from_secs(cfg.session_jwks_min_gap))
                .persist_denylist_in(&store),
                cfg.accept_eri_tokens,
            ),
        );
        let bridge = Bridge {
            store: store.clone(),
            compat: Arc::new(compat),
            max_upload: cfg.max_upload,
        };
        let mk = |prefix: &str| {
            DavHandler::builder()
                .filesystem(
                    Box::new(bridge.clone()) as Box<dyn dav_server::fs::GuardedFileSystem<Ctx>>
                )
                .locksystem(lockcap::CappedLs::new(MemLs::new()))
                .strip_prefix(prefix)
                .build_handler()
        };
        store.set_folder_sharing(cfg.folder_sharing);
        let share_settings = sharesettings::ShareSettings::load(
            store
                .meta_dir(&cfg.share_volume)
                .map(|d| d.join("share-settings.json")),
        );
        let (cfg_thumb_workers, cfg_thumb_cache) = (cfg.thumb_workers, cfg.thumb_cache_bytes);
        let wopi = cfg.wopi.clone().map(wopi::Wopi::new);
        App {
            dav_native: mk("/dav"),
            dav_compat: mk("/remote.php/dav/files"),
            store,
            auth,
            cfg,
            share_settings,
            bridge,
            started: Instant::now(),
            shutdown: Arc::new(std::sync::atomic::AtomicBool::new(false)),
            queries: tokio::sync::Semaphore::new(16),
            media: Arc::new(media::Media::new(cfg_thumb_workers, cfg_thumb_cache)),
            uploads: Arc::default(),
            wopi,
        }
    }
}

/// The router. `trusted_identity`: this is the internal listener, where the identity header counts.
pub fn router(app: Arc<App>, trusted_identity: bool) -> axum::Router {
    axum::Router::new()
        .route("/health", get(|| async { "ok" }))
        .route("/metrics", get(api::metrics))
        .merge(api::routes())
        .merge(browse::routes())
        .merge(ask::routes())
        .merge(sort::routes())
        .merge(share::routes())
        .merge(links::routes())
        .merge(sharelinks::routes())
        .merge(wopi::routes())
        .fallback(dav_entry)
        .layer(axum::middleware::from_fn_with_state(
            (app.clone(), trusted_identity),
            authenticate,
        ))
        .layer(axum::middleware::from_fn_with_state(app.clone(), limits))
        .with_state(app)
}

/// Request limits that need no body: a request that carries no upload is cut after `request_timeout_secs` (503), and the body of
/// every request that has one is aborted after `body_idle_secs` without a byte. Downloads are not cut: the handler answers
/// at once and the body streams after it. The time to send the request HEADERS is the reverse proxy's to bound.
async fn limits(State(app): State<Arc<App>>, req: Request, next: Next) -> Response {
    use axum::http::Method;
    use futures_util::StreamExt;
    let idle = std::time::Duration::from_secs(app.cfg.body_idle_secs);
    let total = std::time::Duration::from_secs(app.cfg.request_timeout_secs);
    let upload = matches!(*req.method(), Method::PUT | Method::PATCH | Method::POST);
    let (parts, body) = req.into_parts();
    let stream = futures_util::stream::unfold(body.into_data_stream(), move |mut s| async move {
        match tokio::time::timeout(idle, s.next()).await {
            Ok(Some(Ok(b))) => Some((Ok(b), s)),
            Ok(Some(Err(e))) => Some((Err(std::io::Error::other(e)), s)),
            Ok(None) => None,
            Err(_) => Some((
                Err(std::io::Error::new(
                    std::io::ErrorKind::TimedOut,
                    "request body idle",
                )),
                s,
            )),
        }
    });
    let req = Request::from_parts(parts, Body::from_stream(stream));
    if upload {
        return next.run(req).await;
    }
    match tokio::time::timeout(total, next.run(req)).await {
        Ok(r) => r,
        Err(_) => (StatusCode::SERVICE_UNAVAILABLE, "request took too long").into_response(),
    }
}

fn unauthorized(basic: bool) -> Response {
    let mut r = (StatusCode::UNAUTHORIZED, "authentication required").into_response();
    if basic {
        r.headers_mut().insert(
            header::WWW_AUTHENTICATE,
            HeaderValue::from_static("Basic realm=\"eri-files\", charset=\"UTF-8\""),
        );
    }
    r
}

/// Extra checks on the internal listener (both optional, both off by default): the connection's peer address is in
/// `ERI_FILES_INTERNAL_PEERS`, and `X-Eri-Proxy-Secret` equals `ERI_FILES_INTERNAL_SECRET`. A failure does not answer 403: it
/// only withdraws the trust, so the identity header is ignored and the request is a plain unauthenticated one (401).
fn internal_caller_ok(app: &App, req: &Request) -> bool {
    if !app.cfg.internal_peers.is_empty() {
        let peer = req
            .extensions()
            .get::<axum::extract::ConnectInfo<std::net::SocketAddr>>()
            .map(|c| c.0.ip());
        if !peer.is_some_and(|p| app.cfg.internal_peers.iter().any(|c| c.contains(p))) {
            return false;
        }
    }
    if let Some(want) = &app.cfg.internal_secret {
        let got = req
            .headers()
            .get("x-eri-proxy-secret")
            .map_or(&[][..], |v| v.as_bytes());
        let a = want.as_bytes();
        return a.len() == got.len() && a.iter().zip(got).fold(0_u8, |x, (p, q)| x | (p ^ q)) == 0;
    }
    true
}

async fn authenticate(
    State((app, trusted)): State<(Arc<App>, bool)>,
    mut req: Request,
    next: Next,
) -> Response {
    let path = req.uri().path();
    // The editor service has no ERI credential: its calls carry a WOPI token that `wopi.rs` checks itself (and answers 404
    // when the feature is off). Nothing else is opened by this: a path under /wopi/files/ reaches only those handlers.
    if path == "/health" || path == "/metrics" || path.starts_with("/wopi/files/") {
        return next.run(req).await;
    }
    let is_dav = !path.starts_with("/v1/");
    // The identity header is believed only when the request came the way the operator said (peer allow-list, shared secret).
    let trusted = trusted && internal_caller_ok(&app, &req);
    let Some(cred) = auth::credentials(req.headers(), app.auth.identity_header(), trusted) else {
        return unauthorized(is_dav);
    };
    let peer = req
        .extensions()
        .get::<axum::extract::ConnectInfo<std::net::SocketAddr>>()
        .map_or_else(|| "?".to_owned(), |c| c.0.ip().to_string());
    // a client that keeps sending bad credentials loses only the NEW lookups at the verifier: whoever is
    // already known (a cached grant, a device token) goes through, so one spray cannot lock the others out
    let throttled = matches!(cred, Cred::Token(_)) && app.auth.failures.tripped(&peer);
    let a = app.auth.clone();
    let token = if let Cred::Token(t) = &cred {
        Some(t.clone())
    } else {
        None
    };
    let outcome = tokio::task::spawn_blocking(move || a.resolve(cred, throttled))
        .await
        .unwrap_or(auth::Outcome::Denied);
    let p = match outcome {
        auth::Outcome::Granted(p) => p,
        auth::Outcome::Throttled => {
            let mut r = (
                StatusCode::TOO_MANY_REQUESTS,
                "too many invalid credentials",
            )
                .into_response();
            r.headers_mut()
                .insert(header::RETRY_AFTER, HeaderValue::from_static("30"));
            return r;
        }
        auth::Outcome::Denied => {
            if token.is_some() {
                app.auth.failures.note(&peer);
            }
            return unauthorized(is_dav);
        }
    };
    if let Some(t) = token
        && t.starts_with(auth::TOKEN_PREFIX)
    {
        let a = app.auth.clone();
        tokio::task::spawn_blocking(move || a.touch_device(&t));
    }
    if let Some(f) = &p.filer
        && let Err(why) = delegated_route_ok(req.method(), req.uri().path(), f)
    {
        eri_obs::tracing::debug!(event = "delegated_refused", why);
        return (
            StatusCode::FORBIDDEN,
            axum::Json(serde_json::json!({"error": {"code": "forbidden", "message": "this delegated session may not do that"}})),
        )
            .into_response();
    }
    req.extensions_mut().insert(Arc::new(p));
    next.run(req).await
}

/// The routes a delegated filing session may call at all, and the space it addresses (SPEC §999.7). Everything else is refused here,
/// before a handler runs: WebDAV, members, devices, invitations, share links, search across spaces, `docs` writes, versions, scan.
/// The handlers then check the operation itself (`ops`, uploads, trash).
pub fn delegated_route_ok(
    method: &axum::http::Method,
    path: &str,
    f: &auth::Filer,
) -> Result<(), &'static str> {
    use axum::http::Method;
    let seg: Vec<&str> = path.trim_matches('/').split('/').collect();
    let (Some(&"v1"), Some(&"files")) = (seg.first(), seg.get(1)) else {
        return Err("not_files_api");
    };
    if seg.len() == 3 && seg[2] == "spaces" {
        return if method == Method::GET {
            Ok(())
        } else {
            Err("method")
        };
    }
    let Some(space) = seg.get(2) else {
        return Err("no_space");
    };
    if !f.in_space(space) {
        return Err("space");
    }
    let tail = &seg[3..];
    let read = method == Method::GET || method == Method::HEAD;
    let need = |op: &str| if f.may(op) { Ok(()) } else { Err("op") };
    match (read, tail) {
        (true, ["tree" | "changes" | "docs" | "content" | "trash" | "search"]) => need("read"),
        (true, ["uploads", _]) => need("put_create_only"),
        (
            true,
            ["items", _] | ["items", _, "content" | "thumb" | "preview"] | ["docs", _] | ["ops", _],
        ) => need("read"),
        (false, ["ops"]) if method == Method::POST => Ok(()), // each operation is judged by the handler
        (false, ["content"]) if method == Method::PUT => need("put_create_only"),
        (false, ["uploads"]) if method == Method::POST => need("put_create_only"),
        (false, ["uploads", _, ..]) => need("put_create_only"),
        (false, ["trash", _, "restore"]) if method == Method::POST => need("trash_own"),
        _ => Err("route"),
    }
}

/// Everything that is not the JSON API is WebDAV.
async fn dav_entry(State(app): State<Arc<App>>, req: Request) -> Response {
    let Some(pr) = req.extensions().get::<Arc<Principal>>().cloned() else {
        return unauthorized(true);
    };
    let path = req.uri().path().to_owned();
    let (handler, root) = if path == "/dav" || path.starts_with("/dav/") {
        (&app.dav_native, Root::Native)
    } else if path.starts_with("/remote.php/dav/files") {
        (&app.dav_compat, Root::Compat)
    } else {
        return (StatusCode::NOT_FOUND, "not found").into_response();
    };
    if req
        .headers()
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u64>().ok())
        .is_some_and(|n| n > app.cfg.max_upload)
    {
        return (StatusCode::PAYLOAD_TOO_LARGE, "too large").into_response();
    }
    let h = req.headers();
    let ctx = Ctx {
        principal: pr.clone(),
        root,
        if_match: h
            .get("if-match")
            .and_then(|v| v.to_str().ok())
            .map(str::to_owned),
        if_none_match_star: h.get("if-none-match").and_then(|v| v.to_str().ok()) == Some("*"),
        last_err: Arc::new(Mutex::new(None)),
    };
    let slot = ctx.last_err.clone();
    let resp = handler.handle_guarded(req, pr.name.clone(), ctx).await;
    // dav-server's FsError has no 409/412: restore the real status of the commit
    let code = slot.lock().ok().and_then(|g| *g);
    let (mut parts, body) = resp.into_parts();
    if let Some(c) = code
        && !parts.status.is_success()
        && let Ok(s) = StatusCode::from_u16(c)
    {
        parts.status = s;
    }
    Response::from_parts(parts, Body::new(body))
}
