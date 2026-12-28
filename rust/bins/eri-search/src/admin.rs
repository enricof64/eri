// SPDX-License-Identifier: MPL-2.0
//! The admin API, for the settings page: `GET|PUT|DELETE /v1/admin/settings`, `GET /v1/admin/usage`, `GET|POST|DELETE
//! /v1/admin/tokens`, `POST /v1/admin/cache/clear`, `POST /v1/admin/restart`.
//!
//! Rules, in code:
//! - It exists only when `ERI_SEARCH_ADMIN_TOKEN` (or `_FILE`) is set; without it every admin route is a 404. The admin token is not
//!   a client token and a client token is not an admin token. The network allow-list does not admit an admin.
//! - The settings are a small, closed set (policy, order, caps, cost, cache, budget, profile TTLs, client defaults). A URL, a listen
//!   address or a key can NOT be set here: the operator's file names the hosts, the environment holds the keys. A provider's key is
//!   referenced by the NAME of its variable (`key_env`, `..._KEY`); the API never returns, accepts or stores a value.
//! - A saved change is written to `settings.json` next to the database and merged over the operator's file at the next start;
//!   `restart_required` says so, and `POST /v1/admin/restart` ends the process cleanly (the container's restart policy brings it back).
//!   An invalid change is refused before it is written, with the same checks as the start-up.

use crate::app::App;
use crate::clients;
use crate::config::{Config, Policy};
use crate::providers;
use axum::extract::{Path, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::Arc;

pub const ADMIN_ENV: &str = "ERI_SEARCH_ADMIN_TOKEN";
const SETTINGS_FILE: &str = "settings.json";

/// What the admin API needs from the process: set once, at start.
#[derive(Default)]
pub struct Admin {
    /// SHA-256 (hex) of the admin token; none = no admin API
    pub token_hash: Option<String>,
    /// the operator's file, as text (a change is validated against it)
    pub base_toml: String,
    /// where the saved settings live; none = the data directory is in memory (tests), nothing can be saved
    pub settings_file: Option<PathBuf>,
    /// the saved settings as they were when the process started (what the running config was built from)
    pub saved_at_start: String,
}

impl Admin {
    pub fn new(token: Option<&str>, base_toml: String, data_dir: &str) -> Admin {
        let settings_file = (data_dir != ":memory:")
            .then(|| PathBuf::from(data_dir.trim_end_matches('/')).join(SETTINGS_FILE));
        let saved_at_start = settings_file
            .as_ref()
            .and_then(|p| std::fs::read_to_string(p).ok())
            .unwrap_or_default();
        Admin {
            token_hash: token.filter(|t| !t.is_empty()).map(clients::hash),
            base_toml,
            settings_file,
            saved_at_start,
        }
    }
}

// ---- the editable settings -----------------------------------------------------------------------------------------------------

#[derive(Deserialize, Serialize, Default, Clone, Debug, PartialEq)]
#[serde(deny_unknown_fields, default)]
pub struct Settings {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub routing: Option<RoutingS>,
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    pub providers: BTreeMap<String, ProviderS>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cache: Option<CacheS>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub budget: Option<BudgetS>,
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    pub profiles: BTreeMap<String, ProfileS>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub clients: Option<ClientsS>,
}

#[derive(Deserialize, Serialize, Default, Clone, Debug, PartialEq)]
#[serde(deny_unknown_fields, default)]
pub struct RoutingS {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub policy: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub order: Option<Vec<String>>,
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    pub types: BTreeMap<String, TypeS>,
}

#[derive(Deserialize, Serialize, Default, Clone, Debug, PartialEq)]
#[serde(deny_unknown_fields, default)]
pub struct TypeS {
    pub order: Vec<String>,
}

#[derive(Deserialize, Serialize, Default, Clone, Debug, PartialEq)]
#[serde(deny_unknown_fields, default)]
pub struct ProviderS {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub enabled: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub daily_cap: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub monthly_cap: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cost_per_call: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub allow_over_cap: Option<bool>,
    /// the NAME of the secret (environment variable), ending in `_KEY`
    #[serde(skip_serializing_if = "Option::is_none")]
    pub key_env: Option<String>,
}

#[derive(Deserialize, Serialize, Default, Clone, Debug, PartialEq)]
#[serde(deny_unknown_fields, default)]
pub struct CacheS {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub enabled: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub max_entries: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub persist: Option<bool>,
}

#[derive(Deserialize, Serialize, Default, Clone, Debug, PartialEq)]
#[serde(deny_unknown_fields, default)]
pub struct BudgetS {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub monthly_ceiling: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub alert_at: Option<f64>,
}

#[derive(Deserialize, Serialize, Default, Clone, Debug, PartialEq)]
#[serde(deny_unknown_fields, default)]
pub struct ProfileS {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub ttl_secs: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub count: Option<usize>,
}

#[derive(Deserialize, Serialize, Default, Clone, Debug, PartialEq)]
#[serde(deny_unknown_fields, default)]
pub struct ClientsS {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub default_rate_per_min: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub default_monthly_budget: Option<u64>,
}

/// A secret NAME: capital letters, digits and `_`, 3 to 64 characters, ending in `_KEY`. Any other variable of the process (a
/// database password, the admin token) cannot be pointed at from here.
pub fn valid_key_name(n: &str) -> bool {
    (3..=64).contains(&n.len())
        && n.ends_with("_KEY")
        && n.starts_with(|c: char| c.is_ascii_uppercase())
        && n.chars()
            .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_')
}

impl Settings {
    /// Checks the things the config does not: key names. Everything else is the start-up's own validation.
    pub fn check(&self) -> Result<(), String> {
        for (name, p) in &self.providers {
            if let Some(k) = &p.key_env
                && !valid_key_name(k)
            {
                return Err(format!(
                    "providers.{name}.key_env: a secret name in capitals ending in _KEY (never the key itself)"
                ));
            }
        }
        Ok(())
    }

    fn table(&self) -> Result<toml::Table, String> {
        let v = serde_json::to_value(self).map_err(|e| e.to_string())?;
        toml::Table::deserialize(v).map_err(|e| e.to_string())
    }
}

fn merge(base: &mut toml::Table, over: toml::Table) {
    for (k, v) in over {
        match (base.get_mut(&k), v) {
            (Some(toml::Value::Table(b)), toml::Value::Table(o)) => merge(b, o),
            (_, v) => {
                base.insert(k, v);
            }
        }
    }
}

/// The operator's file with the saved settings on top; the config the service runs on.
pub fn effective_table(base_toml: &str, saved: &str) -> Result<toml::Table, String> {
    let mut t: toml::Table =
        toml::from_str(base_toml).map_err(|e| format!("config: {}", e.message()))?;
    if !saved.trim().is_empty() {
        let s: Settings =
            serde_json::from_str(saved).map_err(|_| "settings.json: not valid".to_string())?;
        s.check()?;
        merge(&mut t, s.table()?);
    }
    Ok(t)
}

/// Used at start: the file, the saved settings, the config and the admin handle.
pub fn load(
    base_toml: String,
    env: &(impl eri_config::Source + ?Sized),
) -> Result<(Config, Admin), String> {
    let base: Config = Config::from_toml(&base_toml, env)?;
    let token = eri_config::secret(env, ADMIN_ENV).map_err(|e| e.to_string())?;
    let admin = Admin::new(token.as_deref(), base_toml.clone(), &base.data_dir);
    let cfg = if admin.saved_at_start.trim().is_empty() {
        base
    } else {
        Config::from_table(effective_table(&base_toml, &admin.saved_at_start)?, env)?
    };
    Ok((cfg, admin))
}

// ---- HTTP ----------------------------------------------------------------------------------------------------------------------

pub fn router() -> Router<Arc<App>> {
    Router::new()
        .route(
            "/v1/admin/settings",
            get(get_settings).put(put_settings).delete(reset_settings),
        )
        .route("/v1/admin/usage", get(usage))
        .route("/v1/admin/tokens", get(tokens).post(token_add))
        .route("/v1/admin/tokens/{name}", delete(token_revoke))
        .route("/v1/admin/cache/clear", post(cache_clear))
        .route("/v1/admin/restart", post(restart))
}

fn err(status: StatusCode, code: &str, msg: &str) -> Response {
    (status, Json(json!({"error": code, "message": msg}))).into_response()
}

fn same(a: &str, b: &str) -> bool {
    a.len() == b.len()
        && a.bytes()
            .zip(b.bytes())
            .fold(0u8, |acc, (x, y)| acc | (x ^ y))
            == 0
}

/// 404 without an admin token configured (the API does not exist), 401 for a wrong or missing bearer.
fn guard(app: &App, h: &HeaderMap) -> Result<(), Response> {
    let Some(want) = &app.admin.token_hash else {
        return Err(err(StatusCode::NOT_FOUND, "not_found", "No such route."));
    };
    let got = h
        .get("authorization")
        .and_then(|v| v.to_str().ok())
        .and_then(|v| {
            v.strip_prefix("Bearer ")
                .or_else(|| v.strip_prefix("bearer "))
        })
        .map(|t| clients::hash(t.trim()))
        .unwrap_or_default();
    if same(want, &got) {
        Ok(())
    } else {
        app.engine
            .metrics
            .inc("eri_search_auth_failures_total", &[]);
        Err(err(
            StatusCode::UNAUTHORIZED,
            "unauthorized",
            "A valid admin token is required.",
        ))
    }
}

fn saved_now(app: &App) -> String {
    app.admin
        .settings_file
        .as_ref()
        .and_then(|p| std::fs::read_to_string(p).ok())
        .unwrap_or_default()
}

fn policy_str(p: Policy) -> &'static str {
    match p {
        Policy::ApiFirst => "api_first",
        Policy::FreeFirst => "free_first",
    }
}

/// The running configuration, as the settings page shows it. Names and numbers only.
fn view(app: &App) -> Value {
    let cfg = &app.engine.cfg;
    let reg = providers::registry();
    let provs: Vec<Value> = reg
        .iter()
        .map(|a| match cfg.provider(a.name()) {
            Some(p) => json!({
                "name": p.name,
                "enabled": true,
                "class": format!("{:?}", p.class).to_ascii_lowercase(),
                "key_env": p.key_env,
                "needs_key": a.key_env().is_some(),
                "key_present": p.key.is_some(),
                "daily_cap": p.daily_cap,
                "monthly_cap": p.monthly_cap,
                "cost_per_call": p.cost_per_call,
                "allow_over_cap": p.allow_over_cap,
            }),
            None => json!({
                "name": a.name(),
                "enabled": false,
                "needs_key": a.key_env().is_some(),
                "key_env": a.key_env().unwrap_or(""),
            }),
        })
        .collect();
    let types: BTreeMap<&str, Vec<&str>> = ["news", "code", "local", "encyclopedic", "general"]
        .iter()
        .filter_map(|t| crate::routing::QType::parse(t).map(|q| (*t, cfg.chain_for(q))))
        .collect();
    let profiles: BTreeMap<&str, Value> = cfg
        .profiles
        .iter()
        .map(|(n, p)| {
            (
                n.as_str(),
                json!({"ttl_secs": p.ttl_secs, "count": p.count}),
            )
        })
        .collect();
    json!({
        "policy": policy_str(cfg.policy),
        "order": cfg.order,
        "chains": types,
        "providers": provs,
        "cache": {"enabled": cfg.cache.enabled, "max_entries": cfg.cache.max_entries, "persist": cfg.cache.persist, "volatile_ttl_secs": cfg.cache.volatile_ttl_secs},
        "budget": {"monthly_ceiling": cfg.budget_ceiling, "alert_at": cfg.alert_at},
        "profiles": profiles,
        "clients": {"default_rate_per_min": cfg.default_rate_per_min, "default_monthly_budget": cfg.default_monthly_budget},
    })
}

async fn get_settings(State(app): State<Arc<App>>, h: HeaderMap) -> Response {
    if let Err(r) = guard(&app, &h) {
        return r;
    }
    let saved = saved_now(&app);
    let overlay: Value = serde_json::from_str(&saved).unwrap_or_else(|_| json!({}));
    Json(json!({
        "effective": view(&app),
        "saved": overlay,
        "can_save": app.admin.settings_file.is_some(),
        "restart_required": saved != app.admin.saved_at_start,
        "secrets_note": "keys are read from the environment by NAME; this API never returns or accepts a value",
    }))
    .into_response()
}

async fn put_settings(
    State(app): State<Arc<App>>,
    h: HeaderMap,
    body: Result<Json<Settings>, axum::extract::rejection::JsonRejection>,
) -> Response {
    if let Err(r) = guard(&app, &h) {
        return r;
    }
    let Some(file) = app.admin.settings_file.clone() else {
        return err(
            StatusCode::CONFLICT,
            "no_storage",
            "The data directory is not persistent: nothing can be saved.",
        );
    };
    let Ok(Json(s)) = body else {
        return err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "Unknown or wrong setting. Settable: routing (policy, order, types), providers (enabled, daily_cap, monthly_cap, cost_per_call, allow_over_cap, key_env), cache, budget, profiles (ttl_secs, count), clients.",
        );
    };
    if let Err(e) = s.check() {
        return err(StatusCode::BAD_REQUEST, "bad_request", &e);
    }
    let text = match serde_json::to_string_pretty(&s) {
        Ok(t) => t,
        Err(_) => {
            return err(
                StatusCode::BAD_REQUEST,
                "bad_request",
                "Cannot encode the settings.",
            );
        }
    };
    // the same checks as the start-up, on the file the next start will read
    let checked = effective_table(&app.admin.base_toml, &text)
        .and_then(|t| Config::from_table(t, &eri_config::Env));
    if let Err(e) = checked {
        return err(StatusCode::BAD_REQUEST, "invalid_settings", &e);
    }
    if write_atomic(&file, text.as_bytes()).is_err() {
        return err(
            StatusCode::INTERNAL_SERVER_ERROR,
            "storage",
            "Could not save the settings.",
        );
    }
    Json(json!({"saved": true, "restart_required": text != app.admin.saved_at_start}))
        .into_response()
}

async fn reset_settings(State(app): State<Arc<App>>, h: HeaderMap) -> Response {
    if let Err(r) = guard(&app, &h) {
        return r;
    }
    if let Some(f) = &app.admin.settings_file {
        let _ = std::fs::remove_file(f);
    }
    Json(json!({"saved": false, "restart_required": !app.admin.saved_at_start.is_empty()}))
        .into_response()
}

fn write_atomic(path: &std::path::Path, data: &[u8]) -> std::io::Result<()> {
    let tmp = path.with_extension("json.tmp");
    std::fs::write(&tmp, data)?;
    std::fs::rename(&tmp, path)
}

async fn usage(State(app): State<Arc<App>>, h: HeaderMap) -> Response {
    if let Err(r) = guard(&app, &h) {
        return r;
    }
    Json(app.engine.usage()).into_response()
}

async fn tokens(State(app): State<Arc<App>>, h: HeaderMap) -> Response {
    if let Err(r) = guard(&app, &h) {
        return r;
    }
    let now = app.engine.clock.now();
    let rows: Vec<Value> = app
        .engine
        .store
        .token_list()
        .into_iter()
        .map(|t| {
            json!({
                "name": t.name,
                "created": crate::time::day_key(t.created),
                "revoked": t.revoked.is_some(),
                "rate_per_min": t.rate_per_min,
                "monthly_budget": t.monthly_budget,
                "quota_calls_this_month": app.engine.store.client_used(&t.name, now),
            })
        })
        .collect();
    Json(json!({"tokens": rows})).into_response()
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

async fn token_add(
    State(app): State<Arc<App>>,
    h: HeaderMap,
    body: Result<Json<NewToken>, axum::extract::rejection::JsonRejection>,
) -> Response {
    if let Err(r) = guard(&app, &h) {
        return r;
    }
    let Ok(Json(n)) = body else {
        return err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "Send {\"name\": ..., \"rate_per_min\"?, \"monthly_budget\"?}.",
        );
    };
    if !clients::valid_name(&n.name) {
        return err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "name: 2 to 40 characters, lowercase letters, digits, - and _",
        );
    }
    let Ok(tok) = clients::generate() else {
        return err(
            StatusCode::INTERNAL_SERVER_ERROR,
            "random",
            "No source of randomness.",
        );
    };
    let now = app.engine.clock.now();
    if app
        .engine
        .store
        .token_list()
        .iter()
        .any(|t| t.name == n.name && t.revoked.is_none())
    {
        return err(
            StatusCode::CONFLICT,
            "exists",
            "A token with this name is active: revoke it first.",
        );
    }
    match app.engine.store.token_add(
        &n.name,
        &clients::hash(&tok),
        now,
        n.rate_per_min,
        n.monthly_budget,
    ) {
        // the one and only time the value is shown
        Ok(()) => (
            StatusCode::CREATED,
            Json(json!({"name": n.name, "token": tok, "shown_once": true})),
        )
            .into_response(),
        Err(_) => err(
            StatusCode::INTERNAL_SERVER_ERROR,
            "storage",
            "Could not save the token.",
        ),
    }
}

async fn token_revoke(
    State(app): State<Arc<App>>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> Response {
    if let Err(r) = guard(&app, &h) {
        return r;
    }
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

async fn cache_clear(State(app): State<Arc<App>>, h: HeaderMap) -> Response {
    if let Err(r) = guard(&app, &h) {
        return r;
    }
    app.engine.cache.clear();
    app.engine.store.cache_clear();
    Json(json!({"cleared": true})).into_response()
}

async fn restart(State(app): State<Arc<App>>, h: HeaderMap) -> Response {
    if let Err(r) = guard(&app, &h) {
        return r;
    }
    app.restart.notify_one();
    (StatusCode::ACCEPTED, Json(json!({"restarting": true}))).into_response()
}
