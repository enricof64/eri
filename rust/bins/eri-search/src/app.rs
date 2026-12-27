// SPDX-License-Identifier: MPL-2.0
//! The HTTP surface: `GET /search` (SearXNG-compatible), `POST /v1/search` (typed), `GET /health`.

use crate::clients::{Caller, Denied};
use crate::compat::searxng_json;
use crate::engine::{Attempt, Engine, Outcome, Served};
use crate::fetch::{Fetcher, envelope};
use crate::providers::{Freshness, Query};
use crate::routing;
use axum::extract::{ConnectInfo, DefaultBodyLimit, State};
use axum::http::HeaderMap;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::HashMap;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;

const MAX_BODY: usize = 16 * 1024;

pub struct App {
    pub engine: Engine,
    pub fetcher: Fetcher,
    pub admin: crate::admin::Admin,
    /// `POST /v1/admin/restart` notifies this; the process stops accepting and ends cleanly
    pub restart: tokio::sync::Notify,
    kill_env: bool,
}

impl App {
    pub fn new(engine: Engine) -> Arc<App> {
        Self::with_admin(engine, crate::admin::Admin::default())
    }

    pub fn with_admin(engine: Engine, admin: crate::admin::Admin) -> Arc<App> {
        let fetcher = Fetcher::new(engine.cfg.fetch.clone(), engine.clock.clone());
        Self::build(engine, fetcher, admin)
    }

    /// With a given fetcher (tests give it a table resolver and a dialer).
    pub fn with_fetcher(engine: Engine, fetcher: Fetcher) -> Arc<App> {
        Self::build(engine, fetcher, crate::admin::Admin::default())
    }

    fn build(engine: Engine, fetcher: Fetcher, admin: crate::admin::Admin) -> Arc<App> {
        let kill_env = eri_config::flag(&eri_config::Env, "ERI_SEARCH_KILL");
        Arc::new(App {
            engine,
            fetcher,
            admin,
            restart: tokio::sync::Notify::new(),
            kill_env,
        })
    }

    /// The kill switch: `ERI_SEARCH_KILL=1` at start, or the configured file existing right now (create it to stop, remove it to resume).
    pub fn killed(&self) -> bool {
        self.kill_env
            || self
                .engine
                .cfg
                .kill_switch_file
                .as_deref()
                .is_some_and(|p| std::path::Path::new(p).exists())
    }
}

pub fn router(app: Arc<App>) -> Router {
    Router::new()
        .route("/health", get(health))
        .route("/search", get(searxng_search))
        .route("/v1/search", post(native_search))
        .route("/v1/fetch", post(native_fetch))
        .route("/fetch", get(get_fetch))
        .route("/v1/usage", get(usage))
        .route("/metrics", get(metrics))
        .merge(crate::admin::router())
        .layer(DefaultBodyLimit::max(MAX_BODY))
        .with_state(app)
}

fn err(status: StatusCode, code: &str, msg: &str) -> Response {
    (status, Json(json!({"error": code, "message": msg}))).into_response()
}

async fn health(State(app): State<Arc<App>>) -> Json<Value> {
    Json(json!({
        "status": "ok",
        "kill_switch": app.killed(),
        "providers": app.engine.cfg.providers.iter().map(|p| p.name).collect::<Vec<_>>(),
    }))
}

struct Params {
    text: String,
    language: Option<String>,
    count: Option<usize>,
    page: u32,
    freshness: Option<Freshness>,
    categories: Option<String>,
    profile: Option<String>,
    refresh: bool,
}

fn language(s: &str) -> Option<String> {
    let first = s
        .split(['-', '_'])
        .next()
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    (first.len() == 2 && first.chars().all(|c| c.is_ascii_lowercase())).then_some(first)
}

fn categories(s: &str) -> Option<String> {
    let c: Vec<&str> = s
        .split(',')
        .map(str::trim)
        .filter(|x| !x.is_empty() && x.len() <= 20 && x.chars().all(|c| c.is_ascii_lowercase()))
        .take(4)
        .collect();
    (!c.is_empty()).then(|| c.join(","))
}

/// How old the answer is, in seconds; null when an entry from an older version carries no time.
fn age(s: &crate::engine::Served, now: i64) -> Value {
    if s.fetched_at <= 0 {
        Value::Null
    } else {
        json!((now - s.fetched_at).max(0))
    }
}

fn fetched(s: &crate::engine::Served) -> Value {
    if s.fetched_at <= 0 {
        Value::Null
    } else {
        json!(crate::time::iso(s.fetched_at))
    }
}

/// Who is calling, and may they, now. The same 401 for no token, a wrong one, a revoked one and a stranger.
fn authorize(app: &App, h: &HeaderMap, peer: SocketAddr) -> Result<Caller, Response> {
    let bearer = h
        .get("authorization")
        .and_then(|v| v.to_str().ok())
        .and_then(|v| {
            v.strip_prefix("Bearer ")
                .or_else(|| v.strip_prefix("bearer "))
        })
        .map(str::trim);
    let e = &app.engine;
    let who = e
        .clients
        .identify(&e.store, bearer, Some(peer.ip()))
        .map_err(|_| {
            e.metrics.inc("eri_search_auth_failures_total", &[]);
            let mut r = err(
                StatusCode::UNAUTHORIZED,
                "unauthorized",
                "A valid bearer token is required.",
            );
            r.headers_mut()
                .insert("www-authenticate", "Bearer".parse().expect("static header"));
            r
        })?;
    e.clients.admit(&who).map_err(|d| {
        let wait = match d {
            Denied::RateLimited(w) => w,
            Denied::Unauthorized => 1,
        };
        e.metrics.inc(
            "eri_search_rate_limited_total",
            &[("consumer", who.name.as_str())],
        );
        let mut r = err(
            StatusCode::TOO_MANY_REQUESTS,
            "rate_limited",
            "Too many requests: slow down.",
        );
        r.headers_mut()
            .insert("retry-after", wait.to_string().parse().expect("digits"));
        r
    })?;
    Ok(who)
}

async fn run(app: &Arc<App>, who: &Caller, p: Params) -> Result<(Served, Query), Response> {
    if app.killed() {
        return Err(err(
            StatusCode::SERVICE_UNAVAILABLE,
            "disabled",
            "Web search is switched off by the operator.",
        ));
    }
    let cfg = &app.engine.cfg;
    let text: String = p
        .text
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .chars()
        .take(cfg.max_query_chars)
        .collect();
    if text.is_empty() {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "The query is empty.",
        ));
    }
    let profile = match p.profile.as_deref() {
        None | Some("") => None,
        Some(n) if cfg.profiles.contains_key(n) => Some(n.to_string()),
        Some(_) => {
            return Err(err(
                StatusCode::BAD_REQUEST,
                "bad_request",
                "Unknown profile: use general, news, deep, academic, code, local or reference.",
            ));
        }
    };
    let default_count = profile
        .as_deref()
        .and_then(|n| cfg.profiles[n].count)
        .unwrap_or(10);
    let q = Query {
        text,
        language: p.language,
        count: p.count.unwrap_or(default_count).clamp(1, cfg.max_results),
        page: p.page.clamp(1, 50),
        freshness: p.freshness,
        categories: p.categories,
        profile,
        refresh: p.refresh,
        now: app.engine.clock.now(),
    };
    let to = Duration::from_millis(cfg.request_timeout_ms);
    match tokio::time::timeout(to, app.engine.search(&q, who)).await {
        Err(_) => Err(err(
            StatusCode::GATEWAY_TIMEOUT,
            "timeout",
            "The search took too long.",
        )),
        Ok(Err(f)) => Err(match f.refused {
            Some(_) => err(
                StatusCode::TOO_MANY_REQUESTS,
                "repeated_query",
                "This exact query was asked again and again: it is answered from the cache, or not at all. Use the earlier answer, change the query, or stop.",
            ),
            None => failure(&f.attempts),
        }),
        Ok(Ok(a)) => Ok((a, q)),
    }
}

/// Every provider, and why it did not answer: the message an operator (or a model) can act on.
fn failure(attempts: &[Attempt]) -> Response {
    let rows: Vec<Value> = attempts
        .iter()
        .map(|a| match a.outcome {
            Outcome::Skipped(why) => {
                json!({"provider": a.provider, "status": "skipped", "reason": why})
            }
            Outcome::Failed(k) => {
                json!({"provider": a.provider, "status": "failed", "reason": k.as_str()})
            }
            Outcome::Empty => {
                json!({"provider": a.provider, "status": "empty", "reason": "no_results"})
            }
            Outcome::Degraded => {
                json!({"provider": a.provider, "status": "degraded", "reason": "weak_answer"})
            }
            Outcome::Answered => {
                json!({"provider": a.provider, "status": "answered", "reason": ""})
            }
        })
        .collect();
    let list = attempts
        .iter()
        .map(|a| {
            let why = match a.outcome {
                Outcome::Skipped(w) => w,
                Outcome::Failed(k) => k.as_str(),
                _ => "no_results",
            };
            format!("{} ({why})", a.provider)
        })
        .collect::<Vec<_>>()
        .join(", ");
    let msg = if list.is_empty() {
        "No search provider is configured.".to_string()
    } else {
        format!("No provider could answer: {list}.")
    };
    (
        StatusCode::SERVICE_UNAVAILABLE,
        Json(json!({"error": "no_provider_available", "message": msg, "providers": rows})),
    )
        .into_response()
}

async fn searxng_search(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    h: HeaderMap,
    axum::extract::Query(m): axum::extract::Query<HashMap<String, String>>,
) -> Response {
    let who = match authorize(&app, &h, peer) {
        Ok(w) => w,
        Err(r) => return r,
    };
    if m.get("format").map(String::as_str).unwrap_or("json") != "json" {
        return err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "Only format=json is served.",
        );
    }
    let p = Params {
        text: m.get("q").cloned().unwrap_or_default(),
        language: m.get("language").and_then(|l| language(l)),
        count: None,
        page: m.get("pageno").and_then(|p| p.parse().ok()).unwrap_or(1),
        freshness: m.get("time_range").and_then(|t| Freshness::parse(t)),
        categories: m.get("categories").and_then(|c| categories(c)),
        profile: m.get("profile").cloned(),
        refresh: m
            .get("fresh")
            .is_some_and(|v| matches!(v.as_str(), "1" | "true" | "yes")),
    };
    match run(&app, &who, p).await {
        Ok((srv, q)) => {
            let (cached, age_s) = (srv.cached, age(&srv, app.engine.clock.now()));
            let a = srv.answered;
            let cat = if app
                .engine
                .cfg
                .classifier
                .classify(&q.text, q.categories.as_deref(), q.freshness)
                .0
                == routing::QType::News
            {
                "news"
            } else {
                "general"
            };
            // the golden SearXNG shape stays as it is: freshness travels in headers
            let mut resp = Json(searxng_json(&q.text, &a.out, a.provider, cat)).into_response();
            let hs = resp.headers_mut();
            hs.insert(
                "x-eri-cached",
                if cached { "1" } else { "0" }
                    .parse()
                    .expect("static header"),
            );
            if let Some(n) = age_s.as_i64() {
                hs.insert("x-eri-age-s", n.to_string().parse().expect("number"));
            }
            resp
        }
        Err(r) => r,
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NativeReq {
    query: String,
    #[serde(default)]
    language: Option<String>,
    #[serde(default)]
    count: Option<usize>,
    #[serde(default)]
    freshness: Option<String>,
    #[serde(default)]
    page: Option<u32>,
    #[serde(default)]
    categories: Option<String>,
    #[serde(default)]
    profile: Option<String>,
    /// bypass the cache for this call (the answer is still stored)
    #[serde(default)]
    fresh: bool,
}

async fn native_search(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    h: HeaderMap,
    body: Result<Json<NativeReq>, axum::extract::rejection::JsonRejection>,
) -> Response {
    let who = match authorize(&app, &h, peer) {
        Ok(w) => w,
        Err(r) => return r,
    };
    let Ok(Json(r)) = body else {
        return err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "The body must be JSON with a `query`.",
        );
    };
    let freshness = match r.freshness.as_deref() {
        None | Some("") => None,
        Some(f) => match Freshness::parse(f) {
            Some(x) => Some(x),
            None => {
                return err(
                    StatusCode::BAD_REQUEST,
                    "bad_request",
                    "freshness is day, week, month or year.",
                );
            }
        },
    };
    let p = Params {
        text: r.query,
        language: r.language.as_deref().and_then(language),
        count: r.count,
        page: r.page.unwrap_or(1),
        freshness,
        categories: r.categories.as_deref().and_then(categories),
        profile: r.profile,
        refresh: r.fresh,
    };
    match run(&app, &who, p).await {
        Ok((srv, q)) => Json(json!({
            "query": q.text,
            "provider": srv.answered.provider,
            "cached": srv.cached,
            "fetched_at": fetched(&srv),
            "age_s": age(&srv, app.engine.clock.now()),
            "repeated": srv.repeats > 1,
            "degraded": srv.answered.degraded,
            "count": srv.answered.out.hits.len(),
            "results": srv.answered.out.hits.iter().map(|h| json!({"title": h.title, "url": h.url, "content": h.content})).collect::<Vec<_>>(),
            "answers": srv.answered.out.answers,
        }))
        .into_response(),
        Err(r) => r,
    }
}

async fn usage(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    h: HeaderMap,
) -> Response {
    let who = match authorize(&app, &h, peer) {
        Ok(w) => w,
        Err(r) => return r,
    };
    let mut v = app.engine.usage();
    v["client"] = json!({
        "name": who.name,
        "quota_calls_this_month": app.engine.store.client_used(&who.name, app.engine.clock.now()),
        "monthly_budget": who.budget,
        "rate_per_min": who.rate_per_min,
    });
    Json(v).into_response()
}

async fn metrics(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    h: HeaderMap,
) -> Response {
    if let Err(r) = authorize(&app, &h, peer) {
        return r;
    }
    let _ = app.engine.usage(); // refreshes the gauges
    (
        [("content-type", "text/plain; version=0.0.4")],
        app.engine.metrics.render(),
    )
        .into_response()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FetchReq {
    url: String,
    #[serde(default)]
    max_chars: Option<usize>,
}

async fn do_fetch(app: &Arc<App>, who: &Caller, url: &str, max_chars: Option<usize>) -> Response {
    if app.killed() {
        return err(
            StatusCode::SERVICE_UNAVAILABLE,
            "disabled",
            "Web search is switched off by the operator.",
        );
    }
    if !app.fetcher.cfg.enabled {
        return err(
            StatusCode::SERVICE_UNAVAILABLE,
            "fetch_disabled",
            "Page fetching is not enabled on this installation.",
        );
    }
    let m = &app.engine.metrics;
    let t0 = std::time::Instant::now();
    match app.fetcher.fetch(url, max_chars, who).await {
        Ok(f) => {
            m.inc(
                "eri_search_fetch_total",
                &[
                    ("consumer", who.name.as_str()),
                    ("result", if f.cached { "cached" } else { "ok" }),
                ],
            );
            eri_obs::tracing::info!(
                status = 200,
                ms = t0.elapsed().as_millis() as u64,
                cached = f.cached,
                "page fetch"
            );
            Json(json!({
                "url": f.url,
                "final_url": f.final_url,
                "title": f.title,
                "fetched_at": crate::time::iso(f.fetched_at),
                "content_type": f.content_type,
                "truncated": f.truncated,
                "cached": f.cached,
                "chars": f.markdown.chars().count(),
                "untrusted": true,
                "content": envelope(&f),
            }))
            .into_response()
        }
        Err(e) => {
            m.inc(
                "eri_search_fetch_total",
                &[("consumer", who.name.as_str()), ("result", e.code)],
            );
            eri_obs::tracing::info!(
                status = e.status,
                ms = t0.elapsed().as_millis() as u64,
                kind = e.code,
                "page fetch refused"
            );
            err(
                StatusCode::from_u16(e.status).unwrap_or(StatusCode::BAD_GATEWAY),
                e.code,
                &e.message,
            )
        }
    }
}

async fn native_fetch(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    h: HeaderMap,
    body: Result<Json<FetchReq>, axum::extract::rejection::JsonRejection>,
) -> Response {
    let who = match authorize(&app, &h, peer) {
        Ok(w) => w,
        Err(r) => return r,
    };
    let Ok(Json(r)) = body else {
        return err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "The body must be JSON with a `url`.",
        );
    };
    do_fetch(&app, &who, &r.url, r.max_chars).await
}

async fn get_fetch(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    h: HeaderMap,
    axum::extract::Query(m): axum::extract::Query<HashMap<String, String>>,
) -> Response {
    let who = match authorize(&app, &h, peer) {
        Ok(w) => w,
        Err(r) => return r,
    };
    let Some(url) = m.get("url") else {
        return err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "A `url` is required.",
        );
    };
    do_fetch(
        &app,
        &who,
        url,
        m.get("max_chars").and_then(|c| c.parse().ok()),
    )
    .await
}
