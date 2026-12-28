// SPDX-License-Identifier: MPL-2.0
//! `/v1/pim/admin/*`: what the Brain's erase and export call, service credential only.
//!
//! * `POST /v1/pim/admin/erase-scope` `{"scopes": [...], "dry_run": true}`: every row the scopes hold in schema `pim` (people with
//!   everything about them, address books and cards, calendars and events, device tokens, scheduling rows, the change journal, the
//!   importer's traces, photo bytes nobody else uses), then the plain-file mirror is rewritten so the files are gone too. Dry run is the
//!   default and runs the same statements, rolled back. Counts only in the answer.
//! * `POST /v1/pim/admin/export-scope` `{"scopes": [...]}`: the scopes' data as one zip in the mirror's own layout: every card as
//!   vCard and a combined file, every event as iCalendar, and `brain-data/<scope>.json` with the people, notes, timeline, commitments,
//!   photo links, relations, reminders and special dates. Device tokens (secrets) are not in it.
//!
//! The callers are the Brain's `/v1/admin/erase` and the export: an administrator's decision, taken there with a confirmation and
//! an audit row. A person's credential, an agent and a space actor all get `403 pim.service_only`.

use crate::relations::body_json;
use crate::{App, Verified, detail, ok};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{Extension, State};
use axum::http::{StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::post;
use eri_pim_core::mirror;
use serde_json::{Map, Value, json};

pub fn routes() -> Router<App> {
    Router::new()
        .route("/v1/pim/admin/erase-scope", post(erase_scope))
        .route("/v1/pim/admin/export-scope", post(export_scope))
}

/// A scope is a plain identifier (the Brain's own rule).
pub(crate) fn plain_scope(s: &str) -> bool {
    (1..=64).contains(&s.len())
        && s.chars()
            .next()
            .is_some_and(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
        && s.chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || matches!(c, '_' | '.' | '-'))
}

pub(crate) fn service_only(app: &App, h: &Extension<Verified>) -> Result<(), Response> {
    if !app.enabled {
        return Err(detail(404, "pim.disabled"));
    }
    match &h.0.0 {
        Ok(a) if a.service => Ok(()),
        Ok(_) => Err(detail(403, "pim.service_only")),
        Err(_) => Err(detail(403, "pim.actor_required")),
    }
}

fn scopes_of(m: &Map<String, Value>) -> Result<Vec<String>, Response> {
    let Some(Value::Array(a)) = m.get("scopes") else {
        return Err(detail(422, "pim.scopes_required"));
    };
    let mut out: Vec<String> = Vec::new();
    for v in a {
        match v.as_str().map(str::trim) {
            Some(s) if plain_scope(s) => {
                if !out.iter().any(|x| x == s) {
                    out.push(s.to_string());
                }
            }
            _ => return Err(detail(422, "pim.scope_invalid")),
        }
    }
    if out.is_empty() || out.len() > 16 {
        return Err(detail(422, "pim.scopes_required"));
    }
    Ok(out)
}

/// Rewrite the plain-file mirror now (the deleted rows must be gone from the files too). `none` when no mirror is configured,
/// `written` when the files are current, `pending` when the write failed (the writer retries; `/health` says so).
pub(crate) async fn rewrite_mirror(app: &App) -> &'static str {
    app.mirror.touch();
    let Some(dir) = app.export_dir.clone() else {
        return "none";
    };
    match crate::mirror_writer::sync_once(&app.store, &dir, &app.mirror, true).await {
        Ok(_) => "written",
        Err(_) => "pending",
    }
}

pub(crate) fn counts_json(c: &eri_pim_store::erase::Counts) -> Value {
    let mut m = Map::new();
    for (k, v) in c {
        m.insert((*k).to_string(), json!(v));
    }
    Value::Object(m)
}

async fn erase_scope(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    if let Err(r) = service_only(&app, &h) {
        return r;
    }
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let scopes = match scopes_of(&m) {
        Ok(s) => s,
        Err(r) => return r,
    };
    let dry = m.get("dry_run").and_then(Value::as_bool).unwrap_or(true);
    match app.store.erase_scopes(&scopes, dry).await {
        Ok(c) => {
            let removed: i64 = c.iter().map(|(_, n)| n).sum();
            let mirror = if dry {
                "untouched"
            } else {
                rewrite_mirror(&app).await
            };
            ok(
                json!({"dry_run": dry, "counts": counts_json(&c), "removed": removed, "mirror": mirror}),
            )
        }
        Err(_) => detail(500, "pim.database"),
    }
}

async fn export_scope(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    if let Err(r) = service_only(&app, &h) {
        return r;
    }
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let scopes = match scopes_of(&m) {
        Ok(s) => s,
        Err(r) => return r,
    };
    let built = async {
        let tree = app
            .store
            .export_tree_of(&scopes, &crate::mirror_writer_now())
            .await
            .map_err(|e| e.to_string())?;
        let files = mirror::export(&tree).map_err(|e| e.to_string())?;
        mirror::to_zip(&files).map_err(|e| e.to_string())
    }
    .await;
    match built {
        Ok(b) => (
            StatusCode::OK,
            [(header::CONTENT_TYPE, "application/zip")],
            b,
        )
            .into_response(),
        Err(_) => detail(500, "pim.export_failed"),
    }
}
