// SPDX-License-Identifier: MPL-2.0
//! Transport of the ERI Finance engine: bytes in, bytes out.
//!
//! - `run_stdio`: one request on stdin, one response on stdout.
//! - `router`: `POST /v1/run` and `GET /health` on a loopback listener.
//!
//! The service has no network egress and touches no file: it only reads its
//! input and writes its output. Everything numeric lives in `eri-finance-engine`.

use std::io::Read;
use std::net::{IpAddr, SocketAddr};
use std::sync::Arc;
use std::time::{Duration, Instant};

use axum::Router;
use axum::body::Bytes;
use axum::extract::{DefaultBodyLimit, State};
use axum::http::{HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use eri_finance_engine::{ExecCtx, api};
use tokio::sync::Semaphore;

pub const SERVICE: &str = "eri-finance-engine";
pub const DEFAULT_LISTEN: &str = "127.0.0.1:8802";

#[derive(Clone)]
pub struct Settings {
    pub timeout: Duration,
    pub concurrency: usize,
}

impl Settings {
    /// `FINANCE_ENGINE_TIMEOUT_SECS` (1-120, default 20) and
    /// `FINANCE_ENGINE_CONCURRENCY` (1-8, default 2). A wrong value stops the
    /// service at startup (fail closed); the message names the variable only.
    pub fn from_env(src: &(impl eri_config::Source + ?Sized)) -> Result<Self, String> {
        let t: u64 = eri_config::parse_or(src, "FINANCE_ENGINE_TIMEOUT_SECS", 20)
            .map_err(|e| e.to_string())?;
        let c: usize = eri_config::parse_or(src, "FINANCE_ENGINE_CONCURRENCY", 2)
            .map_err(|e| e.to_string())?;
        if !(1..=120).contains(&t) {
            return Err("FINANCE_ENGINE_TIMEOUT_SECS must be between 1 and 120".into());
        }
        if !(1..=8).contains(&c) {
            return Err("FINANCE_ENGINE_CONCURRENCY must be between 1 and 8".into());
        }
        Ok(Self {
            timeout: Duration::from_secs(t),
            concurrency: c,
        })
    }
}

/// Only loopback addresses may be bound: the engine has no authentication, so
/// the boundary is the network namespace (see the integration notes).
pub fn parse_listen(spec: &str) -> Result<SocketAddr, String> {
    let addr: SocketAddr = spec.parse().map_err(|_| {
        "FINANCE_ENGINE_LISTEN must be ip:port, for example 127.0.0.1:8802".to_string()
    })?;
    let loopback = match addr.ip() {
        IpAddr::V4(a) => a.is_loopback(),
        IpAddr::V6(a) => a.is_loopback(),
    };
    if !loopback {
        return Err("FINANCE_ENGINE_LISTEN must be a loopback address".into());
    }
    Ok(addr)
}

#[derive(Clone)]
struct AppState {
    settings: Settings,
    slots: Arc<Semaphore>,
}

pub fn router(settings: Settings) -> Router {
    let state = AppState {
        slots: Arc::new(Semaphore::new(settings.concurrency)),
        settings,
    };
    Router::new()
        .route("/v1/run", post(run))
        .route("/health", get(health))
        .layer(DefaultBodyLimit::max(api::MAX_REQUEST_BYTES))
        .with_state(state)
}

async fn health() -> Response {
    json_response(StatusCode::OK, br#"{"status":"ok"}"#.to_vec())
}

fn json_response(status: StatusCode, body: Vec<u8>) -> Response {
    let mut r = (status, body).into_response();
    r.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("application/json"),
    );
    r
}

fn status_of(code: &str) -> StatusCode {
    match code {
        "bad_request" => StatusCode::BAD_REQUEST,
        "limit_exceeded" => StatusCode::PAYLOAD_TOO_LARGE,
        "timeout" => StatusCode::GATEWAY_TIMEOUT,
        "busy" => StatusCode::TOO_MANY_REQUESTS,
        "internal" => StatusCode::INTERNAL_SERVER_ERROR,
        _ => StatusCode::UNPROCESSABLE_ENTITY,
    }
}

fn error_body(code: &'static str, message: &str) -> Vec<u8> {
    serde_json::to_vec(&serde_json::json!({
        "schema": api::SCHEMA, "ok": false, "error": {"code": code, "message": message}
    }))
    .unwrap_or_default()
}

async fn run(State(st): State<AppState>, body: Bytes) -> Response {
    let t0 = Instant::now();
    let Ok(permit) = st.slots.clone().try_acquire_owned() else {
        eri_obs::tracing::warn!(route = "/v1/run", status = 429, "engine busy");
        return json_response(
            StatusCode::TOO_MANY_REQUESTS,
            error_body(
                "busy",
                "the engine is at its concurrency limit, retry shortly",
            ),
        );
    };
    let deadline = Instant::now() + st.settings.timeout;
    let job = tokio::task::spawn_blocking(move || {
        let ctx = ExecCtx::new(Some(deadline));
        let out = api::handle(&body, &ctx);
        drop(permit);
        out
    });
    let (status, bytes) =
        match tokio::time::timeout(st.settings.timeout + Duration::from_secs(2), job).await {
            Ok(Ok((bytes, true))) => (StatusCode::OK, bytes),
            Ok(Ok((bytes, false))) => {
                let code = serde_json::from_slice::<serde_json::Value>(&bytes)
                    .ok()
                    .and_then(|v| v["error"]["code"].as_str().map(str::to_owned))
                    .unwrap_or_default();
                (status_of(&code), bytes)
            }
            Ok(Err(_)) => (
                StatusCode::INTERNAL_SERVER_ERROR,
                error_body("internal", "the computation failed"),
            ),
            Err(_) => (
                StatusCode::GATEWAY_TIMEOUT,
                error_body("timeout", "the computation exceeded its time budget"),
            ),
        };
    eri_obs::tracing::info!(
        route = "/v1/run",
        status = i64::from(status.as_u16()),
        ms = i64::try_from(t0.elapsed().as_millis()).unwrap_or(i64::MAX),
        "request"
    );
    json_response(status, bytes)
}

/// Reads at most the request limit plus one byte from `input`, answers on `out`.
/// Returns whether the request succeeded.
pub fn run_stdio(
    input: &mut impl std::io::Read,
    out: &mut impl std::io::Write,
    timeout: Duration,
) -> std::io::Result<bool> {
    let mut buf = Vec::new();
    input
        .take(api::MAX_REQUEST_BYTES as u64 + 1)
        .read_to_end(&mut buf)?;
    let ctx = ExecCtx::new(Some(Instant::now() + timeout));
    let (bytes, ok) = api::handle(&buf, &ctx);
    out.write_all(&bytes)?;
    out.write_all(b"\n")?;
    out.flush()?;
    Ok(ok)
}
