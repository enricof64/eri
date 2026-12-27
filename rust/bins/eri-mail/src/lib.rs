// SPDX-License-Identifier: MPL-2.0
//! The HTTP face of `eri-mail-core`: `/v1/mail/inbox`, `/inbox/counts`, `/conversations/{mailbox}/{cid}`,
//! `/search`, `GET|PUT /senders/categories` and `/health`. The only write is the sender pin (DML on `sender_pref`, no DDL).
//!
//! The routes read the person from `X-ERI-Person` and the kind from `X-ERI-Actor-Kind` (`person` or anything else = 403), but
//! those headers are only ever set by [`guarded`]: it verifies the signed actor of `eri-actorsig` ([`actorauth`]) and overwrites
//! both. [`router`] is the inner router WITHOUT that gate (tests only): a binary must serve [`guarded`]. Errors carry stable codes
//! only; no request value is ever logged.

pub mod actorauth;
pub mod send_wiring;

/// Read a key file as the Python store does (`crypto.load_master`): refused when the mode gives ANY access to "other"
/// (`mode & 0o007`), so a world-readable key stops the service until it is `0600`. The error names no path and no content.
pub fn read_key_file(path: &std::path::Path) -> Result<String, String> {
    use std::os::unix::fs::PermissionsExt;
    let mode = std::fs::metadata(path)
        .map_err(|_| "the key file cannot be read".to_string())?
        .permissions()
        .mode();
    if mode & 0o007 != 0 {
        return Err("the key file is accessible to everybody: make it mode 0600".to_string());
    }
    std::fs::read_to_string(path).map_err(|_| "the key file cannot be read".to_string())
}

use axum::Router;
use axum::body::Bytes;
use axum::extract::{Path, RawQuery, State};
use axum::http::{HeaderMap, Method, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{any, get};
use eri_mail_core::MailError;
use eri_mail_core::unified::{InboxQuery, SearchQuery, Service};
use percent_encoding::percent_decode_str;
use serde_json::{Value, json};
use std::sync::Arc;

#[derive(Clone)]
pub struct App {
    pub service: Arc<Service>,
    /// Feature flag: off = every `/v1/mail` route answers `404 mail.disabled`.
    pub enabled: bool,
    /// `ERI_MAIL_PIN_WRITES`: off = `PUT /senders/categories` answers `403 mail.writes_disabled` and the store is never written.
    pub pin_writes: bool,
}

fn err(e: &MailError) -> Response {
    let status = StatusCode::from_u16(e.status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    (
        status,
        axum::Json(json!({"error": {"code": e.code, "message": e.code}})),
    )
        .into_response()
}

fn ok(v: Value) -> Response {
    (StatusCode::OK, axum::Json(v)).into_response()
}

/// The authenticated person, or the gate error.
fn person(app: &App, h: &HeaderMap) -> Result<String, MailError> {
    if !app.enabled {
        return Err(MailError::new(404, "mail.disabled"));
    }
    let hv = |k: &str| h.get(k).and_then(|v| v.to_str().ok()).unwrap_or("");
    if hv("x-eri-actor-kind") != "person" || hv("x-eri-person").is_empty() {
        return Err(MailError::new(403, "mail.person_only"));
    }
    Ok(hv("x-eri-person").to_string())
}

/// `a=1&a=2&b=x` -> pairs, url-decoded (`+` is a space).
fn pairs(q: Option<String>) -> Vec<(String, String)> {
    q.unwrap_or_default()
        .split('&')
        .filter(|s| !s.is_empty())
        .map(|kv| {
            let (k, v) = kv.split_once('=').unwrap_or((kv, ""));
            let dec = |s: &str| {
                percent_decode_str(&s.replace('+', " "))
                    .decode_utf8_lossy()
                    .into_owned()
            };
            (dec(k), dec(v))
        })
        .collect()
}

fn one<'a>(p: &'a [(String, String)], k: &str) -> Option<&'a str> {
    p.iter().find(|(a, _)| a == k).map(|(_, v)| v.as_str())
}

fn many(p: &[(String, String)], k: &str) -> Vec<String> {
    p.iter()
        .filter(|(a, _)| a == k)
        .map(|(_, v)| v.clone())
        .collect()
}

fn flag(p: &[(String, String)], k: &str) -> bool {
    one(p, k).is_some_and(|v| v.eq_ignore_ascii_case("true"))
}

async fn inbox(State(app): State<App>, h: HeaderMap, RawQuery(q): RawQuery) -> Response {
    let who = match person(&app, &h) {
        Ok(p) => p,
        Err(e) => return err(&e),
    };
    let p = pairs(q);
    let limit = match one(&p, "limit") {
        None => None,
        Some(v) => match v.parse::<usize>() {
            Ok(n) => Some(n),
            Err(_) => return err(&MailError::new(400, "mail.bad_limit")),
        },
    };
    let query = InboxQuery {
        accounts: many(&p, "account"),
        container: Some(one(&p, "container").unwrap_or("INBOX").to_string()),
        labels: many(&p, "label"),
        unread: flag(&p, "unread"),
        starred: flag(&p, "starred"),
        has_attachment: flag(&p, "has_attachment"),
        after: one(&p, "after").map(String::from),
        before: one(&p, "before").map(String::from),
        view: one(&p, "view").map(String::from),
        snoozed: one(&p, "snoozed").map(String::from),
        counts: flag(&p, "counts"),
        cursor: one(&p, "cursor").map(String::from),
        limit,
    };
    let svc = app.service.clone();
    match tokio::task::spawn_blocking(move || svc.list_inbox(&who, &query)).await {
        Ok(Ok(v)) => ok(v),
        Ok(Err(e)) => err(&e),
        Err(_) => err(&MailError::new(500, "mail.internal")),
    }
}

async fn counts(State(app): State<App>, h: HeaderMap, RawQuery(q): RawQuery) -> Response {
    let who = match person(&app, &h) {
        Ok(p) => p,
        Err(e) => return err(&e),
    };
    let p = pairs(q);
    let container = one(&p, "container").unwrap_or("INBOX").to_string();
    let svc = app.service.clone();
    match tokio::task::spawn_blocking(move || svc.counts(&who, Some(&container))).await {
        Ok(v) => ok(v),
        Err(_) => err(&MailError::new(500, "mail.internal")),
    }
}

async fn conversation(
    State(app): State<App>,
    h: HeaderMap,
    Path((mailbox, cid)): Path<(String, String)>,
) -> Response {
    let who = match person(&app, &h) {
        Ok(p) => p,
        Err(e) => return err(&e),
    };
    let svc = app.service.clone();
    match tokio::task::spawn_blocking(move || svc.conversation(&who, &mailbox, &cid)).await {
        Ok(Ok(v)) => ok(v),
        Ok(Err(e)) => err(&e),
        Err(_) => err(&MailError::new(500, "mail.internal")),
    }
}

async fn senders(State(app): State<App>, h: HeaderMap, method: Method, body: Bytes) -> Response {
    let who = match person(&app, &h) {
        Ok(p) => p,
        Err(e) => return err(&e),
    };
    let svc = app.service.clone();
    if method == Method::PUT {
        if !app.pin_writes {
            return err(&MailError::new(403, "mail.writes_disabled"));
        }
        let Ok(b) = serde_json::from_slice::<Value>(&body) else {
            return err(&MailError::new(422, "mail.bad_body"));
        };
        let (Some(address), cat) = (
            b["address"].as_str().map(String::from),
            b["category"].as_str().map(String::from),
        ) else {
            return err(&MailError::new(422, "mail.bad_body"));
        };
        return match tokio::task::spawn_blocking(move || {
            svc.pin_sender(&who, &address, cat.as_deref())
        })
        .await
        {
            Ok(Ok(n)) => ok(json!({"mailboxes": n})),
            Ok(Err(e)) => err(&e),
            Err(_) => err(&MailError::new(500, "mail.internal")),
        };
    }
    if method != Method::GET {
        return err(&MailError::new(405, "mail.method"));
    }
    match tokio::task::spawn_blocking(move || svc.pinned_senders(&who)).await {
        Ok(v) => ok(v),
        Err(_) => err(&MailError::new(500, "mail.internal")),
    }
}

async fn search(State(app): State<App>, h: HeaderMap, RawQuery(q): RawQuery) -> Response {
    let who = match person(&app, &h) {
        Ok(p) => p,
        Err(e) => return err(&e),
    };
    let p = pairs(q);
    let limit = match one(&p, "limit") {
        None => None,
        Some(v) => match v.parse::<usize>() {
            Ok(n) => Some(n),
            Err(_) => return err(&MailError::new(400, "mail.bad_limit")),
        },
    };
    let sq = SearchQuery {
        q: one(&p, "q").unwrap_or("").chars().take(500).collect(),
        accounts: many(&p, "account"),
        sort: one(&p, "sort").map(String::from),
        unread: flag(&p, "unread"),
        starred: flag(&p, "starred"),
        has_attachment: flag(&p, "has_attachment"),
        after: one(&p, "after").map(String::from),
        before: one(&p, "before").map(String::from),
        container: one(&p, "container").map(String::from),
        cursor: one(&p, "cursor").map(String::from),
        limit,
    };
    let svc = app.service.clone();
    match tokio::task::spawn_blocking(move || svc.search(&who, &sq)).await {
        Ok(Ok(v)) => ok(v),
        Ok(Err(e)) => err(&e),
        Err(_) => err(&MailError::new(500, "mail.internal")),
    }
}

/// `/health`: always 200 while the process serves, with what is switched on (no person, no path, no count).
async fn health(State(app): State<App>) -> Response {
    ok(
        json!({"status": "ok", "service": "eri-mail", "enabled": app.enabled, "pin_writes": app.pin_writes}),
    )
}

/// The inner routes, trusting the identity headers: NEVER bind this directly, wrap it with [`guarded`].
pub fn router(app: App) -> Router {
    Router::new()
        .route("/v1/mail/inbox", get(inbox))
        .route("/v1/mail/inbox/counts", get(counts))
        .route("/v1/mail/conversations/{mailbox}/{cid}", get(conversation))
        .route("/v1/mail/senders/categories", any(senders))
        .route("/v1/mail/search", get(search))
        .with_state(app)
}

/// The service switched off: only `/health` and `404 mail.disabled` on every other path. Reads no store, no key, no secret.
pub fn disabled_router() -> Router {
    Router::new()
        .route(
            "/health",
            get(|| async {
                ok(json!({"status": "ok", "service": "eri-mail", "enabled": false, "pin_writes": false}))
            }),
        )
        .fallback(|| async { err(&MailError::new(404, "mail.disabled")) })
}

/// What the gate needs besides the routes.
#[derive(Clone)]
pub struct Gate {
    pub auth: std::sync::Arc<actorauth::ActorAuth>,
    pub enabled: bool,
}

/// The service as it is bound: `/health` open, everything else behind the signed actor. With the flag on, a request without a
/// valid signature is `403 mail.actor_required`, whatever headers it carries. With the flag off nothing is served but
/// `404 mail.disabled` (and `/health`).
pub fn guarded(inner: Router, app: &App, gate: Gate) -> Router {
    let api = inner.layer(axum::middleware::from_fn_with_state(gate, verify));
    Router::new()
        .route("/health", get(health))
        .with_state(app.clone())
        .merge(api)
}

async fn verify(
    State(gate): State<Gate>,
    mut req: axum::extract::Request,
    next: axum::middleware::Next,
) -> Response {
    match gate
        .auth
        .verify(req.method().as_str(), req.uri().path(), req.headers())
    {
        Ok(actor) => actorauth::stamp(req.headers_mut(), &actor),
        Err(why) => {
            eri_obs::tracing::warn!(reason = why, "actor refused");
            if gate.enabled {
                return err(&MailError::new(403, "mail.actor_required"));
            }
            // off: the routes answer 404 `mail.disabled` to everyone; never let a caller's own headers through
            actorauth::stamp(req.headers_mut(), &actorauth::Actor::default());
        }
    }
    next.run(req).await
}

#[cfg(test)]
mod key_file_tests {
    use super::read_key_file;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn a_key_file_open_to_others_is_refused_like_the_python_store() {
        let d = std::env::temp_dir().join(format!("eri-mail-keymode-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        let f = d.join("key");
        std::fs::write(&f, "invented-key\n").unwrap();
        for (mode, ok) in [
            (0o600, true),
            (0o640, true),
            (0o604, false),
            (0o602, false),
            (0o601, false),
            (0o644, false),
        ] {
            std::fs::set_permissions(&f, std::fs::Permissions::from_mode(mode)).unwrap();
            assert_eq!(read_key_file(&f).is_ok(), ok, "mode {mode:o}");
        }
        assert!(read_key_file(&d.join("missing")).is_err());
    }
}
