// SPDX-License-Identifier: MPL-2.0
//! The admin API: a separate listener, off by default, with its own bearer token. It is what the settings page talks to: it reads the
//! state, edits the overrides (validated by the same parser as the settings file, versioned, with rollback), creates and revokes
//! client tokens and shows usage. It never returns a key value, a token hash or a provider URL: a key is `configured` or not, and the
//! operator only picks the NAME of the secret.

use crate::app::App;
use crate::clients;
use crate::limits::Bucket;
use crate::liveconfig::ALLOWED;
use crate::time::iso;
use axum::extract::{DefaultBodyLimit, Path, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, post, put};
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::{Value, json};
use std::sync::{Arc, Mutex};

fn err(status: StatusCode, code: &str, msg: &str) -> Response {
    (status, Json(json!({"error": code, "message": msg}))).into_response()
}

pub fn router(app: Arc<App>) -> Router {
    Router::new()
        .route("/admin/v1/state", get(state))
        .route("/admin/v1/usage", get(usage))
        .route("/admin/v1/config", put(put_config))
        .route("/admin/v1/config/versions", get(versions))
        .route("/admin/v1/config/rollback", post(rollback))
        .route("/admin/v1/reload", post(reload))
        .route("/admin/v1/cache/purge", post(purge))
        .route("/admin/v1/tokens", get(tokens).post(add_token))
        .route(
            "/admin/v1/tokens/{name}",
            delete(revoke_token).put(update_token),
        )
        .layer(DefaultBodyLimit::max(64 * 1024))
        .with_state(app)
}

/// Failed attempts anywhere share one slow bucket: guessing the admin token cannot be fast.
fn failures() -> &'static Mutex<Bucket> {
    static B: std::sync::OnceLock<Mutex<Bucket>> = std::sync::OnceLock::new();
    B.get_or_init(|| Mutex::new(Bucket::new(0.2, 10)))
}

/// Constant-time equality of two hex digests.
fn same(a: &str, b: &str) -> bool {
    a.len() == b.len()
        && a.bytes()
            .zip(b.bytes())
            .fold(0u8, |acc, (x, y)| acc | (x ^ y))
            == 0
}

fn auth(app: &App, h: &HeaderMap) -> Result<(), Response> {
    let ok = app.admin_hash.as_deref().is_some_and(|want| {
        h.get("authorization")
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.strip_prefix("Bearer "))
            .is_some_and(|t| same(&clients::hash(t.trim()), want))
    });
    if ok {
        return Ok(());
    }
    // a throttle on failures only (a valid token is never slowed down)
    let slow = failures()
        .lock()
        .unwrap_or_else(|p| p.into_inner())
        .take()
        .is_err();
    Err(if slow {
        err(
            StatusCode::TOO_MANY_REQUESTS,
            "rate_limited",
            "Too many failed attempts.",
        )
    } else {
        err(
            StatusCode::UNAUTHORIZED,
            "unauthorized",
            "A valid admin token is required.",
        )
    })
}

macro_rules! guard {
    ($app:expr, $h:expr) => {
        if let Err(r) = auth(&$app, &$h) {
            return r;
        }
    };
}

fn overlay_of(app: &App) -> (i64, Value) {
    match app.engine.store.config_active() {
        Some((id, text)) => (id, serde_json::from_str(&text).unwrap_or(Value::Null)),
        None => (0, Value::Null),
    }
}

async fn state(State(app): State<Arc<App>>, h: HeaderMap) -> Response {
    guard!(app, h);
    let cfg = app.engine.cfg();
    let (version, overlay) = overlay_of(&app);
    let on: Vec<&str> = cfg.providers.iter().map(|p| p.name).collect();
    let providers: Vec<Value> = cfg
        .providers
        .iter()
        .map(|p| {
            json!({
                "name": p.name,
                "class": p.class.as_str(),
                "key": p.key_env.as_ref().map(|e| json!({"env": e, "configured": p.key.is_some()})),
                "daily_cap": p.daily_cap, "monthly_cap": p.monthly_cap, "cost_per_call": p.cost_per_call,
                "allow_over_cap": p.allow_over_cap, "rate_per_sec": p.rate_per_sec, "burst": p.burst,
                "throttle_wait_ms": p.throttle_wait_ms, "timeout_ms": p.timeout_ms,
            })
        })
        .collect();
    let profiles: serde_json::Map<String, Value> = cfg
        .profiles
        .iter()
        .map(|(n, p)| (n.clone(), json!({"kind": p.qtype.as_str(), "order": p.order, "ttl_secs": p.ttl_secs, "count": p.count})))
        .collect();
    Json(json!({
        "config_version": version,
        "config_error": app.engine.config_error(),
        "overlay": overlay,
        "allowed_keys": ALLOWED,
        "available_providers": crate::providers::names(),
        "enabled_providers": on,
        "routing": {"policy": if cfg.policy == crate::config::Policy::ApiFirst { "api_first" } else { "free_first" },
            "order": cfg.order, "min_engines": cfg.min_engines, "types": cfg.type_order,
            "thin_recheck_secs": cfg.thin_recheck_secs, "probe_per_day": cfg.probe_per_day},
        "providers": providers,
        "profiles": profiles,
        "budget": {"monthly_ceiling": cfg.budget_ceiling, "alert_at": cfg.alert_at},
        "breaker": {"threshold": cfg.breaker.threshold, "base_secs": cfg.breaker.base_secs, "max_secs": cfg.breaker.max_secs},
        "cache": {"enabled": cfg.cache.enabled, "max_entries": cfg.cache.max_entries, "persist": cfg.cache.persist},
        "loop_guard": {"max_repeats": cfg.loop_max_repeats, "window_secs": cfg.loop_window_secs},
        "clients": {"default_rate_per_min": cfg.default_rate_per_min, "default_monthly_budget": cfg.default_monthly_budget},
        "fetch": {"enabled": cfg.fetch.enabled},
        "restart_required": ["server.listen", "server.data_dir", "providers.*.base_url", "fetch.*", "clients.allow_cidrs", "cache.max_entries", "cache.persist"],
    }))
    .into_response()
}

async fn usage(State(app): State<Arc<App>>, h: HeaderMap) -> Response {
    guard!(app, h);
    let now = app.engine.clock.now();
    let mut v = app.engine.usage();
    v["clients"] = Value::Array(
        app.engine
            .store
            .token_list()
            .iter()
            .map(|t| {
                json!({"name": t.name, "created": iso(t.created), "revoked": t.revoked.is_some(),
                "rate_per_min": t.rate_per_min, "monthly_budget": t.monthly_budget,
                "quota_calls_this_month": app.engine.store.client_used(&t.name, now)})
            })
            .collect(),
    );
    Json(v).into_response()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PutConfig {
    overlay: Value,
    #[serde(default)]
    note: String,
}

fn apply(app: &App, overlay: &Value, note: &str) -> Response {
    let cfg = match app.engine.base.build(overlay) {
        Ok(c) => c,
        Err(m) => return err(StatusCode::UNPROCESSABLE_ENTITY, "invalid_config", &m),
    };
    let note: String = note.chars().filter(|c| !c.is_control()).take(120).collect();
    let id = match app
        .engine
        .store
        .config_put(app.engine.clock.now(), &note, &overlay.to_string())
    {
        Ok(id) => id,
        Err(m) => return err(StatusCode::INTERNAL_SERVER_ERROR, "store", &m),
    };
    app.engine.reload(cfg);
    eri_obs::tracing::info!(version = id, "configuration changed");
    Json(json!({"version": id})).into_response()
}

async fn put_config(
    State(app): State<Arc<App>>,
    h: HeaderMap,
    body: Result<Json<PutConfig>, axum::extract::rejection::JsonRejection>,
) -> Response {
    guard!(app, h);
    let Ok(Json(b)) = body else {
        return err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "The body must be JSON: {\"overlay\": {...}, \"note\": \"...\"}.",
        );
    };
    apply(&app, &b.overlay, &b.note)
}

async fn versions(State(app): State<Arc<App>>, h: HeaderMap) -> Response {
    guard!(app, h);
    let active = app.engine.store.config_active().map(|a| a.0).unwrap_or(0);
    Json(json!({"active": active, "versions": app.engine.store.config_versions().iter()
        .map(|v| json!({"id": v.id, "created": iso(v.created), "note": v.note})).collect::<Vec<_>>()}))
    .into_response()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Rollback {
    id: i64,
}

/// Rolling back stores the old overrides as a NEW version, so the history stays whole.
async fn rollback(
    State(app): State<Arc<App>>,
    h: HeaderMap,
    body: Result<Json<Rollback>, axum::extract::rejection::JsonRejection>,
) -> Response {
    guard!(app, h);
    let Ok(Json(b)) = body else {
        return err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "The body must be JSON: {\"id\": N}.",
        );
    };
    let Some(text) = app.engine.store.config_get(b.id) else {
        return err(StatusCode::NOT_FOUND, "not_found", "No such version.");
    };
    let overlay: Value = serde_json::from_str(&text).unwrap_or(Value::Null);
    apply(&app, &overlay, &format!("rollback to version {}", b.id))
}

/// Re-read the stored overrides and the secrets (after a key file was replaced).
async fn reload(State(app): State<Arc<App>>, h: HeaderMap) -> Response {
    guard!(app, h);
    match app.engine.apply_stored() {
        Ok(v) => Json(json!({"version": v})).into_response(),
        Err(m) => err(StatusCode::UNPROCESSABLE_ENTITY, "invalid_config", &m),
    }
}

async fn purge(State(app): State<Arc<App>>, h: HeaderMap) -> Response {
    guard!(app, h);
    app.engine.cache.clear();
    app.engine.store.cache_clear();
    Json(json!({"purged": true})).into_response()
}

async fn tokens(State(app): State<Arc<App>>, h: HeaderMap) -> Response {
    guard!(app, h);
    let now = app.engine.clock.now();
    Json(json!({"tokens": app.engine.store.token_list().iter().map(|t| json!({
        "name": t.name, "created": iso(t.created), "revoked": t.revoked.is_some(),
        "rate_per_min": t.rate_per_min, "monthly_budget": t.monthly_budget,
        "quota_calls_this_month": app.engine.store.client_used(&t.name, now)})).collect::<Vec<_>>()}))
    .into_response()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewToken {
    name: String,
    #[serde(default)]
    rate_per_min: Option<u64>,
    #[serde(default)]
    monthly_budget: Option<u64>,
}

async fn add_token(
    State(app): State<Arc<App>>,
    h: HeaderMap,
    body: Result<Json<NewToken>, axum::extract::rejection::JsonRejection>,
) -> Response {
    guard!(app, h);
    let Ok(Json(b)) = body else {
        return err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "The body must be JSON with a `name`.",
        );
    };
    if !clients::valid_name(&b.name) {
        return err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "name: 2 to 40 characters, lowercase letters, digits, - and _.",
        );
    }
    let Ok(token) = clients::generate() else {
        return err(
            StatusCode::INTERNAL_SERVER_ERROR,
            "random",
            "No source of randomness.",
        );
    };
    match app.engine.store.token_add(
        &b.name,
        &clients::hash(&token),
        app.engine.clock.now(),
        b.rate_per_min,
        b.monthly_budget,
    ) {
        // shown once: the response is the only place the token ever exists in clear
        Ok(()) => (
            StatusCode::CREATED,
            Json(json!({"name": b.name, "token": token})),
        )
            .into_response(),
        Err(m) => err(StatusCode::CONFLICT, "exists", &m),
    }
}

async fn revoke_token(
    State(app): State<Arc<App>>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> Response {
    guard!(app, h);
    if app.engine.store.token_revoke(&name, app.engine.clock.now()) {
        Json(json!({"revoked": name})).into_response()
    } else {
        err(
            StatusCode::NOT_FOUND,
            "not_found",
            "No active token with this name.",
        )
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Limits {
    #[serde(default)]
    rate_per_min: Option<u64>,
    #[serde(default)]
    monthly_budget: Option<u64>,
}

async fn update_token(
    State(app): State<Arc<App>>,
    h: HeaderMap,
    Path(name): Path<String>,
    body: Result<Json<Limits>, axum::extract::rejection::JsonRejection>,
) -> Response {
    guard!(app, h);
    let Ok(Json(b)) = body else {
        return err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "The body must be JSON.",
        );
    };
    if app
        .engine
        .store
        .token_update(&name, b.rate_per_min, b.monthly_budget)
    {
        Json(json!({"updated": name})).into_response()
    } else {
        err(
            StatusCode::NOT_FOUND,
            "not_found",
            "No active token with this name.",
        )
    }
}
