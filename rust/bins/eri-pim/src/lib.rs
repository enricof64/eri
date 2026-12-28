// SPDX-License-Identifier: MPL-2.0
//! The ERI PIM service (phase 1): the single writer of schema `pim`.
//!
//! * `/v1/crm/*`: the routes of `docs/dev/eri-pim-contract.md`, served from the native store (the Python adapters of `brain-api`
//!   become thin proxies to them in phase 2). Calendar routes arrive with the calendar.
//! * `/health`: liveness plus the freshness of the plain-file mirror (red above `ERI_PIM_EXPORT_MAX_LAG`).
//! * `GET /v1/pim/export.zip`: the whole mirror as one zip (service callers only).
//! * The DAV listener (`dav`): CardDAV for phones and Macs, device tokens only.
//!
//! **Who is calling** comes from the headers `X-ERI-Person`, `X-ERI-Actor-Kind` (`person` | `service`) and `X-ERI-Space` (set =
//! a work space). That is a PLACEHOLDER for the signed actor of `eri-authz` / `eri-actorsig`, exactly as in `eri-mail`: **this
//! port must never be reachable except from the trusted internal network until the signed actor is wired**
//! (docs/dev/eri-pim.md, "Phase 1"). A request that carries no person is refused. Errors carry stable text only; no value
//! of a request is ever logged.

pub mod actorauth;
pub mod admin;
pub mod assistant_card;
pub mod calapi;
pub mod contact;
pub mod contacts_export;
pub mod contacts_import;
pub mod crm;
pub mod dav;
pub mod forgetops;
pub mod import_cmd;
pub mod interactions;
pub mod merge;
pub mod mirror_writer;
pub mod ops;
pub mod photos;
pub mod profile;
pub mod relations;
pub mod review;
pub mod sched;
pub mod scopeops;
pub mod syncapi;

pub use actorauth::{Actor, Verified};

use axum::Router;
use axum::extract::State;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use chrono::NaiveDate;
use eri_pim_store::Store;
use serde_json::{Value, json};
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Instant;

pub type Clock = Arc<dyn Fn() -> NaiveDate + Send + Sync>;

pub fn system_clock() -> Clock {
    Arc::new(|| {
        chrono::DateTime::from_timestamp(
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map_or(0, |d| d.as_secs() as i64),
            0,
        )
        .map_or(NaiveDate::MIN, |d| d.date_naive())
    })
}

/// Freshness bookkeeping shared by the routes and the mirror writer.
#[derive(Default)]
pub struct MirrorShared {
    /// Brain-data writes made by this process (every write bumps it; the writer rewrites the scope files)
    pub brain_writes: AtomicU64,
    pub brain_exported: AtomicU64,
    pub brain_dirty_since: std::sync::Mutex<Option<Instant>>,
    pub last_error: std::sync::Mutex<Option<String>>,
    pub last_ok: std::sync::Mutex<Option<Instant>>,
    pub wake: tokio::sync::Notify,
    /// request counters, request ids and the pruning job's numbers (`ops.rs`)
    pub ops: ops::Ops,
}

impl MirrorShared {
    /// A write happened: the files are behind until the writer catches up.
    pub fn touch(&self) {
        self.brain_writes.fetch_add(1, Ordering::SeqCst);
        if let Ok(mut d) = self.brain_dirty_since.lock() {
            d.get_or_insert_with(Instant::now);
        }
        self.wake.notify_one();
    }
}

#[derive(Clone)]
pub struct App {
    /// scheduling: the one place that may invite (off by default)
    pub sched: Arc<sched::Sched>,
    /// who is calling the internal API: the signed actor (no unsigned path)
    pub auth: Arc<actorauth::ActorAuth>,
    pub store: Store,
    /// feature flag: off = every route but `/health` answers `404 pim.disabled`
    pub enabled: bool,
    pub clock: Clock,
    pub mirror: Arc<MirrorShared>,
    /// where the mirror is written (None: no mirror configured)
    pub export_dir: Option<std::path::PathBuf>,
    pub export_max_lag_secs: f64,
    /// the zone in which floating times, all-day dates and bare local times of a request are read (`ERI_PIM_TZ`)
    pub local_tz: chrono_tz::Tz,
}

/// `{"detail": ...}` like the framework the Python routes use, so a client reads both the same way.
pub fn detail(status: u16, msg: &str) -> Response {
    (
        StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR),
        axum::Json(json!({"detail": msg})),
    )
        .into_response()
}

pub fn ok(v: Value) -> Response {
    (StatusCode::OK, axum::Json(v)).into_response()
}

pub fn router(app: App) -> Router {
    // every route but `/health` has a caller, or is refused: the signature is checked before a handler runs
    let api = Router::new()
        .route("/v1/pim/export.zip", get(admin::export_zip))
        .merge(crm::routes())
        .merge(assistant_card::routes())
        .merge(calapi::routes())
        .merge(relations::routes())
        .merge(interactions::routes())
        .merge(photos::routes())
        .merge(merge::routes())
        .merge(review::routes())
        .merge(sched::routes::routes())
        .merge(syncapi::routes())
        .merge(scopeops::routes())
        .merge(forgetops::routes())
        .layer(axum::middleware::from_fn_with_state(app.clone(), verify));
    Router::new()
        .route("/health", get(health))
        .route("/metrics", get(metrics))
        .merge(api)
        .layer(axum::middleware::from_fn_with_state(
            app.clone(),
            ops::track_api,
        ))
        .with_state(app)
}

async fn verify(
    State(app): State<App>,
    mut req: axum::extract::Request,
    next: axum::middleware::Next,
) -> Response {
    let v = app
        .auth
        .verify(req.method().as_str(), req.uri().path(), req.headers());
    if let Err(why) = &v.0 {
        let rid = req
            .extensions()
            .get::<ops::RequestId>()
            .map_or("", |r| r.0.as_str());
        eri_obs::tracing::warn!(reason = *why, request_id = rid, "actor refused");
        // off, a route answers 404 `pim.disabled` whoever asks; on, nothing is served without a caller
        if app.enabled {
            return detail(403, "pim.actor_required");
        }
    }
    req.extensions_mut().insert(v);
    next.run(req).await
}

/// Prometheus text. Unsigned like `/health`: the API listener is internal and never published; counts only, no names.
async fn metrics(State(app): State<App>) -> Response {
    (
        [(
            axum::http::header::CONTENT_TYPE,
            "text/plain; version=0.0.4; charset=utf-8",
        )],
        ops::render(&app).await,
    )
        .into_response()
}

async fn health(State(app): State<App>) -> Response {
    // a round trip to the database, bounded: a stuck pool must not hang the probe
    let db = tokio::time::timeout(std::time::Duration::from_secs(2), app.store.ping()).await;
    let (db_ok, db_ms) = match db {
        Ok(Ok(ms)) => (true, Some(ms)),
        _ => (false, None),
    };
    let mut lag = 0.0f64;
    let mut pending = 0usize;
    let mut err: Option<String> = app.mirror.last_error.lock().ok().and_then(|e| e.clone());
    if app.export_dir.is_some() && app.enabled {
        match app.store.collection_states().await {
            Ok(states) => {
                for s in states {
                    if s.sync_seq > s.exported_seq {
                        pending += 1;
                        lag = lag.max(s.pending_age_secs);
                    }
                    if err.is_none() {
                        err = s.last_error;
                    }
                }
            }
            Err(_) => err = Some("database unreachable".into()),
        }
        if app.mirror.brain_writes.load(Ordering::SeqCst)
            != app.mirror.brain_exported.load(Ordering::SeqCst)
        {
            pending += 1;
            if let Some(t) = app.mirror.brain_dirty_since.lock().ok().and_then(|d| *d) {
                lag = lag.max(t.elapsed().as_secs_f64());
            }
        }
    }
    let age = app
        .mirror
        .last_ok
        .lock()
        .ok()
        .and_then(|t| t.map(|t| t.elapsed().as_secs_f64()));
    let red = !db_ok
        || (app.export_dir.is_some()
            && app.enabled
            && (lag > app.export_max_lag_secs || err.is_some()));
    let body = json!({
        "status": if red { "degraded" } else { "ok" },
        "enabled": app.enabled,
        "database": {"ok": db_ok, "latency_ms": db_ms},
        "export": {"configured": app.export_dir.is_some(), "lag_seconds": lag.round(), "pending": pending,
                   "last_success_seconds_ago": age.map(|a| a.round()), "max_lag_seconds": app.export_max_lag_secs, "last_error": err},
    });
    (
        if red {
            StatusCode::SERVICE_UNAVAILABLE
        } else {
            StatusCode::OK
        },
        axum::Json(body),
    )
        .into_response()
}

pub(crate) fn mirror_writer_now() -> String {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |d| d.as_secs() as i64);
    chrono::DateTime::from_timestamp(secs, 0)
        .map_or_else(String::new, |d| d.format("%Y-%m-%dT%H:%M:%SZ").to_string())
}
