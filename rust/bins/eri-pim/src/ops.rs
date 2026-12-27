// SPDX-License-Identifier: MPL-2.0
//! Operations: request ids, request counters, the `/metrics` text and the tombstone pruning job.
//!
//! Nothing here sees a body, a path value, a header value (but the request id, which is shape-checked) or a name: counters carry
//! the listener and the class of the status only, so a scrape cannot leak a person, a UID or an address.

use crate::{App, MirrorShared};
use axum::extract::{Request, State};
use axum::http::{HeaderName, HeaderValue};
use axum::middleware::Next;
use axum::response::Response;
use eri_pim_store::Store;
use std::fmt::Write as _;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

pub const REQUEST_ID: &str = "x-request-id";

/// Counters shared by both listeners and the background jobs.
#[derive(Default)]
pub struct Ops {
    /// `[listener][class]`: listener 0 = API, 1 = DAV; class 0..4 = 2xx, 3xx, 4xx, 5xx, other
    requests: [[AtomicU64; 5]; 2],
    pub prune_runs: AtomicU64,
    pub prune_removed: AtomicU64,
    pub prune_errors: AtomicU64,
    pub prune_last_ok: std::sync::Mutex<Option<std::time::Instant>>,
    next_id: AtomicU64,
}

/// The id a request carries through the service (a client's own when it looks like an id, else generated).
#[derive(Clone, Debug)]
pub struct RequestId(pub String);

/// An id a client may choose: 1..=64 of `[A-Za-z0-9._:-]`. Anything else (an address, a path, a space) is replaced.
pub fn valid_request_id(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 64
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b':' | b'-'))
}

impl Ops {
    fn fresh_id(&self) -> String {
        let n = self.next_id.fetch_add(1, Ordering::Relaxed);
        let t = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0, |d| d.as_nanos());
        format!(
            "pim-{:x}-{:x}-{n:x}",
            std::process::id(),
            t & 0xffff_ffff_ffff
        )
    }

    fn count(&self, listener: usize, status: u16) {
        let class = match status {
            200..=299 => 0,
            300..=399 => 1,
            400..=499 => 2,
            500..=599 => 3,
            _ => 4,
        };
        self.requests[listener][class].fetch_add(1, Ordering::Relaxed);
    }

    pub fn request_count(&self, listener: usize, class: usize) -> u64 {
        self.requests[listener][class].load(Ordering::Relaxed)
    }
}

/// Outermost layer of a listener: gives the request an id (kept in the extensions, never written over the headers the actor
/// signature covers), counts the answer by class, and puts the id on the response.
pub async fn track(
    listener: usize,
    shared: std::sync::Arc<MirrorShared>,
    mut req: Request,
    next: Next,
) -> Response {
    let id = req
        .headers()
        .get(REQUEST_ID)
        .and_then(|v| v.to_str().ok())
        .filter(|s| valid_request_id(s))
        .map_or_else(|| shared.ops.fresh_id(), str::to_string);
    req.extensions_mut().insert(RequestId(id.clone()));
    let mut resp = next.run(req).await;
    shared.ops.count(listener, resp.status().as_u16());
    if let Ok(v) = HeaderValue::from_str(&id) {
        resp.headers_mut()
            .insert(HeaderName::from_static(REQUEST_ID), v);
    }
    resp
}

pub async fn track_api(State(app): State<App>, req: Request, next: Next) -> Response {
    track(0, app.mirror.clone(), req, next).await
}

pub async fn track_dav(
    State(shared): State<std::sync::Arc<MirrorShared>>,
    req: Request,
    next: Next,
) -> Response {
    track(1, shared, req, next).await
}

fn metric(out: &mut String, name: &str, kind: &str, help: &str) {
    let _ = writeln!(out, "# HELP {name} {help}\n# TYPE {name} {kind}");
}

/// The Prometheus text format, counts only.
pub async fn render(app: &App) -> String {
    let mut o = String::new();
    metric(
        &mut o,
        "eri_pim_enabled",
        "gauge",
        "1 when the service flag is on",
    );
    let _ = writeln!(o, "eri_pim_enabled {}", u8::from(app.enabled));
    let db = tokio::time::timeout(Duration::from_secs(2), app.store.ping()).await;
    metric(
        &mut o,
        "eri_pim_database_up",
        "gauge",
        "1 when a round trip to the database worked",
    );
    match &db {
        Ok(Ok(ms)) => {
            let _ = writeln!(o, "eri_pim_database_up 1");
            metric(
                &mut o,
                "eri_pim_database_ping_milliseconds",
                "gauge",
                "latency of the last round trip",
            );
            let _ = writeln!(o, "eri_pim_database_ping_milliseconds {ms}");
        }
        _ => {
            let _ = writeln!(o, "eri_pim_database_up 0");
        }
    }
    metric(
        &mut o,
        "eri_pim_http_requests_total",
        "counter",
        "answers by listener and status class",
    );
    for (li, l) in ["api", "dav"].iter().enumerate() {
        for (ci, c) in ["2xx", "3xx", "4xx", "5xx", "other"].iter().enumerate() {
            let _ = writeln!(
                o,
                "eri_pim_http_requests_total{{listener=\"{l}\",class=\"{c}\"}} {}",
                app.mirror.ops.request_count(li, ci)
            );
        }
    }
    metric(
        &mut o,
        "eri_pim_prune_runs_total",
        "counter",
        "tombstone pruning passes",
    );
    let _ = writeln!(
        o,
        "eri_pim_prune_runs_total {}",
        app.mirror.ops.prune_runs.load(Ordering::Relaxed)
    );
    metric(
        &mut o,
        "eri_pim_prune_removed_total",
        "counter",
        "change-log rows removed by pruning",
    );
    let _ = writeln!(
        o,
        "eri_pim_prune_removed_total {}",
        app.mirror.ops.prune_removed.load(Ordering::Relaxed)
    );
    metric(
        &mut o,
        "eri_pim_prune_errors_total",
        "counter",
        "pruning passes that failed",
    );
    let _ = writeln!(
        o,
        "eri_pim_prune_errors_total {}",
        app.mirror.ops.prune_errors.load(Ordering::Relaxed)
    );
    if db.as_ref().is_ok_and(|r| r.is_ok()) {
        if let Ok(c) = app.store.ops_counts().await {
            for (n, h, v) in [
                (
                    "eri_pim_addressbooks",
                    "address books",
                    c.addressbooks as f64,
                ),
                (
                    "eri_pim_calendars",
                    "calendars and task lists",
                    c.calendars as f64,
                ),
                ("eri_pim_people", "people", c.people as f64),
                (
                    "eri_pim_change_log_rows",
                    "rows in the change log",
                    c.change_log_rows as f64,
                ),
                (
                    "eri_pim_tombstones",
                    "delete rows still in the change log",
                    c.tombstones as f64,
                ),
                (
                    "eri_pim_change_log_oldest_seconds",
                    "age of the oldest change-log row",
                    c.oldest_change_secs,
                ),
            ] {
                metric(&mut o, n, "gauge", h);
                let _ = writeln!(o, "{n} {v}");
            }
            metric(
                &mut o,
                "eri_pim_sched_ledger_rows",
                "gauge",
                "scheduling ledger rows by status",
            );
            for (s, n) in &c.ledger {
                // the status is a fixed set from the schema's CHECK; still keep the label shape safe
                if s.bytes().all(|b| b.is_ascii_lowercase() || b == b'_') {
                    let _ = writeln!(o, "eri_pim_sched_ledger_rows{{status=\"{s}\"}} {n}");
                }
            }
        }
        if app.export_dir.is_some()
            && app.enabled
            && let Ok(states) = app.store.collection_states().await
        {
            let lag = states
                .iter()
                .map(|s| s.pending_age_secs)
                .fold(0.0f64, f64::max);
            let pending = states
                .iter()
                .filter(|s| s.sync_seq > s.exported_seq)
                .count();
            metric(
                &mut o,
                "eri_pim_export_lag_seconds",
                "gauge",
                "age of the oldest change not yet in the plain files",
            );
            let _ = writeln!(o, "eri_pim_export_lag_seconds {lag}");
            metric(
                &mut o,
                "eri_pim_export_pending_collections",
                "gauge",
                "collections behind their files",
            );
            let _ = writeln!(o, "eri_pim_export_pending_collections {pending}");
        }
    }
    o
}

/// Background: remove change-log rows older than `retain_days` (never below 90: the contract of the sync tokens), every `every`.
pub fn spawn_pruner(
    store: Store,
    shared: std::sync::Arc<MirrorShared>,
    retain_days: i64,
    every: Duration,
    respect_export: bool,
) {
    let days = retain_days.max(90);
    tokio::spawn(async move {
        loop {
            shared.ops.prune_runs.fetch_add(1, Ordering::Relaxed);
            match store.prune_change_log(days, respect_export).await {
                Ok(r) => {
                    shared
                        .ops
                        .prune_removed
                        .fetch_add(r.removed, Ordering::Relaxed);
                    if let Ok(mut t) = shared.ops.prune_last_ok.lock() {
                        *t = Some(std::time::Instant::now());
                    }
                    if r.removed > 0 {
                        eri_obs::tracing::info!(
                            removed = r.removed,
                            collections = r.collections,
                            "change log pruned"
                        );
                    }
                }
                Err(_) => {
                    shared.ops.prune_errors.fetch_add(1, Ordering::Relaxed);
                    eri_obs::tracing::error!("change log pruning failed");
                }
            }
            tokio::time::sleep(every).await;
        }
    });
}
