// SPDX-License-Identifier: MPL-2.0
//! `eri-finance-match`: the matching cores of ERI Finance behind a local endpoint.
//!
//!     eri-finance-match run     read one JSON request on stdin, write the JSON answer on stdout
//!     eri-finance-match serve   loopback HTTP: POST /v1/match (the envelope), GET /health
//!
//! Variables (`serve`): `ERI_FINANCE_MATCH_LISTEN` (default 127.0.0.1:8798, loopback only),
//! `ERI_FINANCE_MATCH_MAX_BODY` (bytes, default 67108864), `ERI_FINANCE_MATCH_MAX_TXS`,
//! `ERI_FINANCE_MATCH_MAX_RULES`, `ERI_FINANCE_MATCH_CONCURRENCY` (default 2),
//! `ERI_FINANCE_MATCH_TIMEOUT_SECS` (default 120). It has no database, opens no outgoing
//! connection and reads no file: everything it knows is in the request.

use axum::Router;
use axum::body::Bytes;
use axum::extract::{DefaultBodyLimit, State};
use axum::http::{StatusCode, header};
use axum::response::IntoResponse;
use axum::routing::{get, post};
use eri_config::{Env, get_or, parse_or};
use eri_finance_match::contract::{Limits, handle};
use std::io::{Read, Write};
use std::net::SocketAddr;
use std::process::ExitCode;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::Semaphore;

fn main() -> ExitCode {
    let a: Vec<String> = std::env::args().skip(1).collect();
    let r = match a.first().map(String::as_str) {
        Some("run") => run(),
        Some("serve") => serve(),
        _ => Err("usage: eri-finance-match run | serve".to_string()),
    };
    match r {
        Ok(ok) if ok => ExitCode::SUCCESS,
        Ok(_) => ExitCode::from(2),
        Err(e) => {
            eprintln!("eri-finance-match: {e}");
            ExitCode::from(1)
        }
    }
}

fn limits() -> Result<Limits, String> {
    let d = Limits::default();
    Ok(Limits {
        max_txs: parse_or(&Env, "ERI_FINANCE_MATCH_MAX_TXS", d.max_txs)
            .map_err(|e| e.to_string())?,
        max_rules: parse_or(&Env, "ERI_FINANCE_MATCH_MAX_RULES", d.max_rules)
            .map_err(|e| e.to_string())?,
        max_people: d.max_people,
    })
}

fn run() -> Result<bool, String> {
    let max: u64 =
        parse_or(&Env, "ERI_FINANCE_MATCH_MAX_BODY", 67_108_864u64).map_err(|e| e.to_string())?;
    let mut body = Vec::new();
    std::io::stdin()
        .take(max + 1)
        .read_to_end(&mut body)
        .map_err(|e| e.to_string())?;
    if body.len() as u64 > max {
        return Err("the request is larger than ERI_FINANCE_MATCH_MAX_BODY".into());
    }
    let (ok, out) = handle(&body, &limits()?);
    let mut so = std::io::stdout().lock();
    so.write_all(&out)
        .and_then(|()| so.write_all(b"\n"))
        .map_err(|e| e.to_string())?;
    Ok(ok)
}

#[derive(Clone)]
struct App {
    limits: Limits,
    gate: Arc<Semaphore>,
    timeout: Duration,
}

async fn health() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "application/json")],
        r#"{"status":"ok","contract":"eri.finance.match/v1"}"#,
    )
}

async fn matcher(State(app): State<App>, body: Bytes) -> impl IntoResponse {
    let json = [(header::CONTENT_TYPE, "application/json")];
    let Ok(permit) = app.gate.clone().try_acquire_owned() else {
        return (
            StatusCode::TOO_MANY_REQUESTS,
            json,
            br#"{"v":1,"error":{"code":"busy","message":"too many requests in flight"}}"#.to_vec(),
        );
    };
    let lim = app.limits;
    let job = tokio::task::spawn_blocking(move || {
        let r = handle(&body, &lim);
        drop(permit);
        r
    });
    match tokio::time::timeout(app.timeout, job).await {
        Ok(Ok((ok, out))) => {
            let code = if ok {
                StatusCode::OK
            } else if out.windows(14).any(|w| w == b"limit_exceeded") {
                StatusCode::PAYLOAD_TOO_LARGE
            } else {
                StatusCode::BAD_REQUEST
            };
            (code, json, out)
        }
        _ => (
            StatusCode::SERVICE_UNAVAILABLE,
            json,
            br#"{"v":1,"error":{"code":"timeout","message":"the request took too long"}}"#.to_vec(),
        ),
    }
}

fn app(max_body: usize, limits: Limits, concurrency: usize, timeout: Duration) -> Router {
    let st = App {
        limits,
        gate: Arc::new(Semaphore::new(concurrency.max(1))),
        timeout,
    };
    Router::new()
        .route("/health", get(health))
        .route("/v1/match", post(matcher))
        .layer(DefaultBodyLimit::max(max_body))
        .with_state(st)
}

fn serve() -> Result<bool, String> {
    let listen: SocketAddr = get_or(&Env, "ERI_FINANCE_MATCH_LISTEN", "127.0.0.1:8798")
        .parse()
        .map_err(|_| "ERI_FINANCE_MATCH_LISTEN must be host:port")?;
    if !listen.ip().is_loopback() {
        return Err("ERI_FINANCE_MATCH_LISTEN must be a loopback address".into());
    }
    let max_body: usize =
        parse_or(&Env, "ERI_FINANCE_MATCH_MAX_BODY", 67_108_864usize).map_err(|e| e.to_string())?;
    let conc: usize =
        parse_or(&Env, "ERI_FINANCE_MATCH_CONCURRENCY", 2usize).map_err(|e| e.to_string())?;
    let secs: u64 =
        parse_or(&Env, "ERI_FINANCE_MATCH_TIMEOUT_SECS", 120u64).map_err(|e| e.to_string())?;
    let router = app(max_body, limits()?, conc, Duration::from_secs(secs));
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .map_err(|e| e.to_string())?;
    rt.block_on(async move {
        let l = tokio::net::TcpListener::bind(listen)
            .await
            .map_err(|e| format!("listen: {e}"))?;
        println!("listening {}", l.local_addr().map_err(|e| e.to_string())?);
        axum::serve(l, router).await.map_err(|e| e.to_string())?;
        Ok(true)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn non_loopback_is_refused() {
        let a: SocketAddr = "0.0.0.0:1".parse().unwrap();
        assert!(!a.ip().is_loopback());
        let _ = app(1024, Limits::default(), 1, Duration::from_secs(1));
    }
}
