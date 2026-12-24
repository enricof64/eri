// SPDX-License-Identifier: MPL-2.0
//! The HTTP surface: `GET /search` (SearXNG-compatible), `POST /v1/search` (typed), `GET /health`.

use crate::compat::searxng_json;
use crate::engine::{Attempt, Engine, Outcome, Served};
use crate::providers::{Freshness, Query};
use crate::routing;
use axum::extract::{DefaultBodyLimit, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::HashMap;
use std::sync::Arc;
use std::time::Duration;

const MAX_BODY: usize = 16 * 1024;
/// the metrics label of a caller until clients exist
const CONSUMER: &str = "anonymous";

pub struct App {
    pub engine: Engine,
    kill_env: bool,
}

impl App {
    pub fn new(engine: Engine) -> Arc<App> {
        let kill_env = eri_config::flag(&eri_config::Env, "ERI_SEARCH_KILL");
        Arc::new(App { engine, kill_env })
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
        .route("/v1/usage", get(usage))
        .route("/metrics", get(metrics))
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

async fn run(app: &Arc<App>, p: Params) -> Result<(Served, Query), Response> {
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
    let q = Query {
        text,
        language: p.language,
        count: p.count.unwrap_or(10).clamp(1, cfg.max_results),
        page: p.page.clamp(1, 50),
        freshness: p.freshness,
        categories: p.categories,
        now: app.engine.clock.now(),
    };
    let to = Duration::from_millis(cfg.request_timeout_ms);
    match tokio::time::timeout(to, app.engine.search(&q, CONSUMER)).await {
        Err(_) => Err(err(
            StatusCode::GATEWAY_TIMEOUT,
            "timeout",
            "The search took too long.",
        )),
        Ok(Err(f)) => Err(failure(&f.attempts)),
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
    axum::extract::Query(m): axum::extract::Query<HashMap<String, String>>,
) -> Response {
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
    };
    match run(&app, p).await {
        Ok((srv, q)) => {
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
            Json(searxng_json(&q.text, &a.out, a.provider, cat)).into_response()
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
}

async fn native_search(
    State(app): State<Arc<App>>,
    body: Result<Json<NativeReq>, axum::extract::rejection::JsonRejection>,
) -> Response {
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
    };
    match run(&app, p).await {
        Ok((srv, q)) => Json(json!({
            "query": q.text,
            "provider": srv.answered.provider,
            "cached": srv.cached,
            "degraded": srv.answered.degraded,
            "count": srv.answered.out.hits.len(),
            "results": srv.answered.out.hits.iter().map(|h| json!({"title": h.title, "url": h.url, "content": h.content})).collect::<Vec<_>>(),
            "answers": srv.answered.out.answers,
        }))
        .into_response(),
        Err(r) => r,
    }
}

async fn usage(State(app): State<Arc<App>>) -> Json<Value> {
    Json(app.engine.usage())
}

async fn metrics(State(app): State<Arc<App>>) -> Response {
    let _ = app.engine.usage(); // refreshes the gauges
    (
        [("content-type", "text/plain; version=0.0.4")],
        app.engine.metrics.render(),
    )
        .into_response()
}
