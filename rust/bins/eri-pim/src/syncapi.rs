// SPDX-License-Identifier: MPL-2.0
//! `/v1/pim/sync/*`: links between a native calendar and an external one, and the port the sync runner uses on the native side
//! (docs/dev/eri-pim-twoway-sync.md).
//!
//! * **Two audiences, never mixed.** The link routes (`/v1/pim/sync/links...`) are PERSON-only: the caller is a person acting for their
//!   own calendars, not a service, an agent token or an impersonation. The runner routes (`/v1/pim/sync/runner/...`) are SERVICE-only.
//! * **Off by default.** `pim.sync` of `brain_settings` (the migration writes it as off): off, every route answers `404 pim.sync_disabled`.
//! * **Nothing here contacts anyone.** The runner applies remote changes through this port with the origin `sync` (never pushed back);
//!   no route sends a message. The runner holds no database connection: this is its only way to the native calendar.
//! * **Preview first.** A link can be set to write only after a preview of it has run (`pim.sync.dry_run_first`).

use crate::{Actor, App, Verified, detail, ok};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{Extension, Path, Query, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use eri_pim_store::StoreError;
use eri_pim_store::sync::{LinkPatch, LinkRow, NewLink};
use serde_json::{Value, json};
use std::collections::HashMap;

type R<T> = Result<T, Response>;

pub fn routes() -> Router<App> {
    Router::new()
        .route("/v1/pim/sync/links", get(list_links).post(create_link))
        .route(
            "/v1/pim/sync/links/{id}",
            get(link_state).patch(patch_link).delete(delete_link),
        )
        .route("/v1/pim/sync/links/{id}/confirm", post(confirm))
        .route("/v1/pim/sync/runner/links", get(runner_links))
        .route("/v1/pim/sync/runner/{id}/journal", get(runner_journal))
        .route(
            "/v1/pim/sync/runner/{id}/objects/{uid}",
            get(runner_get).put(runner_put).delete(runner_delete),
        )
        .route(
            "/v1/pim/sync/runner/{id}/conflict-copies/{uid}",
            post(runner_conflict),
        )
        .route(
            "/v1/pim/sync/runner/{id}/state",
            get(runner_state).put(runner_state_put),
        )
        .route("/v1/pim/sync/runner/{id}/runs", post(runner_run))
        .route("/v1/pim/sync/runner/{id}/confirmed", get(runner_confirmed))
}

fn db<T>(r: Result<T, StoreError>) -> R<T> {
    r.map_err(|e| match e {
        StoreError::NotFound => detail(404, "pim.not_found"),
        StoreError::Conflict => detail(409, "pim.sync.exists"),
        _ => detail(500, "pim.database"),
    })
}

async fn gate(app: &App, h: &Extension<Verified>) -> R<Actor> {
    if !app.enabled {
        return Err(detail(404, "pim.disabled"));
    }
    let Ok(act) = &h.0.0 else {
        return Err(detail(403, "pim.actor_required"));
    };
    if !db(app.store.sync_flag().await)? {
        return Err(detail(404, "pim.sync_disabled"));
    }
    Ok(act.clone())
}

/// A person acting for themselves: not a service credential, not an agent token, not an impersonation.
async fn person(app: &App, h: &Extension<Verified>) -> R<Actor> {
    let a = gate(app, h).await?;
    if a.service
        || !a.impersonator.is_empty()
        || matches!(
            a.via.as_str(),
            "mcp-token" | "impersonation" | "service-token"
        )
    {
        return Err(detail(403, "pim.sync.person_only"));
    }
    Ok(a)
}

async fn service(app: &App, h: &Extension<Verified>) -> R<Actor> {
    let a = gate(app, h).await?;
    if !a.service {
        return Err(detail(403, "pim.service_only"));
    }
    Ok(a)
}

async fn owned(app: &App, a: &Actor, id: &str) -> R<LinkRow> {
    let l = db(app.store.sync_link(id).await)?.ok_or_else(|| detail(404, "pim.not_found"))?;
    if !a.can_use(&l.owner_scope) {
        // not theirs: the same answer as a link that does not exist
        return Err(detail(404, "pim.not_found"));
    }
    Ok(l)
}

fn link_json(l: &LinkRow) -> Value {
    json!({
        "id": l.id, "kind": l.kind, "calendar_id": l.calendar_id, "owner": l.owner_scope,
        "remote_ref": l.remote_ref, "account_ref": l.account_ref, "base_url": l.base_url,
        "enabled": l.enabled, "direction": l.direction, "notify": l.notify, "invited": l.invited,
        "window_back_days": l.window_back_days, "max_writes_per_run": l.max_writes_per_run,
        "interval_secs": l.interval_secs, "dry_run": l.dry_run,
    })
}

fn body(b: &Bytes) -> R<serde_json::Map<String, Value>> {
    match serde_json::from_slice::<Value>(b) {
        Ok(Value::Object(m)) => Ok(m),
        _ => Err(detail(422, "pim.sync.bad_body")),
    }
}

fn s(m: &serde_json::Map<String, Value>, k: &str) -> Option<String> {
    m.get(k).and_then(Value::as_str).map(str::to_string)
}

fn n(m: &serde_json::Map<String, Value>, k: &str) -> R<Option<i32>> {
    match m.get(k) {
        None | Some(Value::Null) => Ok(None),
        Some(v) => v
            .as_i64()
            .and_then(|x| i32::try_from(x).ok())
            .map(Some)
            .ok_or_else(|| detail(422, "pim.sync.bad_body")),
    }
}

fn scope_of(a: &Actor, q: &HashMap<String, String>) -> String {
    q.get("user_id")
        .map(|u| u.trim().to_lowercase())
        .filter(|u| !u.is_empty())
        .unwrap_or_else(|| a.default_scope())
}

// ------------------------------------------------------------------------------------------------------------ a person's links

async fn list_links(
    State(app): State<App>,
    h: Extension<Verified>,
    Query(q): Query<HashMap<String, String>>,
) -> Response {
    let r: R<Response> = async {
        let a = person(&app, &h).await?;
        let scope = scope_of(&a, &q);
        if !a.can_use(&scope) {
            return Err(detail(403, "pim.scope_not_allowed"));
        }
        let links = db(app.store.sync_links(Some(&scope), false).await)?;
        Ok(ok(
            json!({"links": links.iter().map(link_json).collect::<Vec<_>>()}),
        ))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn create_link(
    State(app): State<App>,
    h: Extension<Verified>,
    Query(q): Query<HashMap<String, String>>,
    b: Bytes,
) -> Response {
    let r: R<Response> = async {
        let a = person(&app, &h).await?;
        let scope = scope_of(&a, &q);
        if !a.can_use(&scope) {
            return Err(detail(403, "pim.scope_not_allowed"));
        }
        let m = body(&b)?;
        let kind = s(&m, "kind").unwrap_or_default();
        if kind != "google" && kind != "caldav" {
            return Err(detail(422, "pim.sync.bad_kind"));
        }
        let remote_ref = s(&m, "remote_ref").unwrap_or_default();
        let base_url = s(&m, "base_url").unwrap_or_default();
        if remote_ref.trim().is_empty()
            || (kind == "caldav"
                && !(base_url.starts_with("http://") || base_url.starts_with("https://")))
        {
            return Err(detail(422, "pim.sync.bad_remote"));
        }
        let slug = s(&m, "calendar").unwrap_or_else(|| "calendar".into());
        let cal = db(app.store.calendar_at(&a.person, &scope, &slug).await)?
            .ok_or_else(|| detail(404, "pim.sync.no_calendar"))?;
        if !cal.writable() || !cal.components.iter().any(|c| c == "VEVENT") {
            return Err(detail(403, "pim.sync.calendar_not_writable"));
        }
        let id = format!("lnk-{}", uuid::Uuid::now_v7().simple());
        let l = db(app
            .store
            .sync_link_create(&NewLink {
                id,
                calendar_id: cal.id,
                owner_scope: scope,
                kind,
                remote_ref,
                account_ref: s(&m, "account_ref").unwrap_or_default(),
                base_url,
            })
            .await)?;
        Ok((StatusCode::CREATED, axum::Json(link_json(&l))).into_response())
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn patch_link(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<String>,
    b: Bytes,
) -> Response {
    let r: R<Response> = async {
        let a = person(&app, &h).await?;
        let cur = owned(&app, &a, &id).await?;
        let m = body(&b)?;
        let one_of = |k: &str, ok_: &[&str]| -> R<Option<String>> {
            match s(&m, k) {
                None => Ok(None),
                Some(v) if ok_.contains(&v.as_str()) => Ok(Some(v)),
                Some(_) => Err(detail(422, "pim.sync.bad_value")),
            }
        };
        let flag = |k: &str| -> R<Option<bool>> {
            match m.get(k) {
                None | Some(Value::Null) => Ok(None),
                Some(v) => v
                    .as_bool()
                    .map(Some)
                    .ok_or_else(|| detail(422, "pim.sync.bad_body")),
            }
        };
        let p = LinkPatch {
            enabled: flag("enabled")?,
            direction: one_of("direction", &["read", "write", "both"])?,
            notify: one_of("notify", &["suppress", "remote_schedules"])?,
            invited: one_of("invited", &["hold", "pass_through"])?,
            window_back_days: n(&m, "window_back_days")?.filter(|d| (0..=3650).contains(d)),
            max_writes_per_run: n(&m, "max_writes_per_run")?.filter(|d| (0..=10_000).contains(d)),
            interval_secs: n(&m, "interval_secs")?.filter(|d| *d >= 60),
            dry_run: flag("dry_run")?,
        };
        let writes_after = p.direction.as_deref().unwrap_or(&cur.direction) != "read";
        let real_after = !p.dry_run.unwrap_or(cur.dry_run);
        if (writes_after || real_after)
            && (p.direction.is_some() || p.dry_run.is_some())
            && !db(app.store.sync_has_dry_run(&cur.id).await)?
        {
            // a person sees "would create N, update N, delete N" before the first real write
            return Err(detail(409, "pim.sync.dry_run_first"));
        }
        let l = db(app.store.sync_link_patch(&cur.id, &p).await)?;
        Ok(ok(link_json(&l)))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn delete_link(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<String>,
) -> Response {
    let r: R<Response> = async {
        let a = person(&app, &h).await?;
        let l = owned(&app, &a, &id).await?;
        db(app.store.sync_link_delete(&l.id).await)?;
        Ok(ok(json!({"deleted": true})))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn link_state(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<String>,
) -> Response {
    let r: R<Response> = async {
        let a = person(&app, &h).await?;
        let l = owned(&app, &a, &id).await?;
        let st = db(app.store.sync_state_get(&l.id).await)?;
        let runs = db(app.store.sync_runs(&l.id, 20).await)?;
        let copies = db(app.store.sync_conflict_copies(l.calendar_id).await)?;
        let summary = st.as_ref().map(|s| {
            json!({
                "first_sync_done": s.get("first_sync_done").cloned().unwrap_or(Value::Bool(false)),
                "objects": s.get("objects").and_then(Value::as_object).map_or(0, serde_json::Map::len),
                "not_before": s.get("not_before").cloned().unwrap_or(Value::Null),
                "failures": s.get("failures").cloned().unwrap_or(json!(0)),
            })
        });
        Ok(ok(json!({
            "link": link_json(&l),
            "state": summary,
            "runs": runs.iter().map(|(at, mode, rep, err)| json!({"at": at, "mode": mode, "report": rep, "error": err})).collect::<Vec<_>>(),
            // conflict copies are ordinary local events, never synced: listed so the person can look and delete them
            "conflict_copies": copies.iter().map(|(uid, of)| json!({"uid": uid, "of": of})).collect::<Vec<_>>(),
        })))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn confirm(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<String>,
    b: Bytes,
) -> Response {
    let r: R<Response> = async {
        let a = person(&app, &h).await?;
        let l = owned(&app, &a, &id).await?;
        let m = body(&b)?;
        let (Some(uid), Some(what)) = (s(&m, "uid"), s(&m, "what")) else {
            return Err(detail(422, "pim.sync.bad_body"));
        };
        db(app
            .store
            .sync_confirm_add(&l.id, &uid, &what, &a.person)
            .await)?;
        Ok(ok(json!({"confirmed": true})))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

// ------------------------------------------------------------------------------------------------------------ the runner's port

async fn runner_link(app: &App, h: &Extension<Verified>, id: &str) -> R<LinkRow> {
    service(app, h).await?;
    db(app.store.sync_link(id).await)?.ok_or_else(|| detail(404, "pim.not_found"))
}

async fn runner_links(State(app): State<App>, h: Extension<Verified>) -> Response {
    let r: R<Response> = async {
        service(&app, &h).await?;
        let links = db(app.store.sync_links(None, true).await)?;
        Ok(ok(
            json!({"links": links.iter().map(link_json).collect::<Vec<_>>()}),
        ))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn runner_journal(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<String>,
    Query(q): Query<HashMap<String, String>>,
) -> Response {
    let r: R<Response> = async {
        let l = runner_link(&app, &h, &id).await?;
        let after: i64 = q.get("after").and_then(|v| v.parse().ok()).unwrap_or(0);
        let rows = db(app.store.sync_journal(l.calendar_id, after, 5000).await)?;
        let out: Vec<Value> = rows
            .iter()
            .map(|r| {
                json!({
                    "seq": r.seq, "uid": r.uid, "op": r.op, "origin": r.origin, "at": r.at,
                    "ics": r.raw.as_ref().map(|b| String::from_utf8_lossy(b).into_owned()),
                })
            })
            .collect();
        Ok(ok(json!({"changes": out})))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn runner_get(
    State(app): State<App>,
    h: Extension<Verified>,
    Path((id, uid)): Path<(String, String)>,
) -> Response {
    let r: R<Response> = async {
        let l = runner_link(&app, &h, &id).await?;
        match db(app.store.sync_get(l.calendar_id, &uid).await)? {
            Some(b) => Ok(ok(json!({"ics": String::from_utf8_lossy(&b)}))),
            None => Err(detail(404, "pim.not_found")),
        }
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn runner_put(
    State(app): State<App>,
    h: Extension<Verified>,
    Path((id, uid)): Path<(String, String)>,
    b: Bytes,
) -> Response {
    let r: R<Response> = async {
        let l = runner_link(&app, &h, &id).await?;
        let seq = db(app
            .store
            .sync_apply_upsert(l.calendar_id, &uid, &b, &l.id)
            .await)?;
        app.mirror.touch();
        Ok(ok(json!({"seq": seq})))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn runner_delete(
    State(app): State<App>,
    h: Extension<Verified>,
    Path((id, uid)): Path<(String, String)>,
) -> Response {
    let r: R<Response> = async {
        let l = runner_link(&app, &h, &id).await?;
        let seq = db(app
            .store
            .sync_apply_delete(l.calendar_id, &uid, &l.id)
            .await)?;
        app.mirror.touch();
        Ok(ok(json!({"seq": seq})))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn runner_conflict(
    State(app): State<App>,
    h: Extension<Verified>,
    Path((id, uid)): Path<(String, String)>,
    b: Bytes,
) -> Response {
    let r: R<Response> = async {
        let l = runner_link(&app, &h, &id).await?;
        let seq = db(app
            .store
            .sync_conflict_copy(l.calendar_id, &uid, &b, &l.id)
            .await)?;
        app.mirror.touch();
        Ok(ok(json!({"seq": seq})))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn runner_state(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<String>,
) -> Response {
    let r: R<Response> = async {
        let l = runner_link(&app, &h, &id).await?;
        let st = db(app.store.sync_state_get(&l.id).await)?;
        Ok(ok(json!({"state": st})))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn runner_state_put(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<String>,
    b: Bytes,
) -> Response {
    let r: R<Response> = async {
        let l = runner_link(&app, &h, &id).await?;
        let v: Value = serde_json::from_slice(&b).map_err(|_| detail(422, "pim.sync.bad_body"))?;
        db(app.store.sync_state_put(&l.id, &v).await)?;
        Ok(ok(json!({"saved": true})))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn runner_run(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<String>,
    b: Bytes,
) -> Response {
    let r: R<Response> = async {
        let l = runner_link(&app, &h, &id).await?;
        let m = body(&b)?;
        let mode = match s(&m, "mode").as_deref() {
            Some("dry_run") => "dry_run",
            Some("apply") => "apply",
            _ => return Err(detail(422, "pim.sync.bad_body")),
        };
        let report = m.get("report").cloned().unwrap_or(Value::Null);
        db(app
            .store
            .sync_run_add(&l.id, mode, &report, s(&m, "error").as_deref())
            .await)?;
        Ok(ok(json!({"saved": true})))
    }
    .await;
    r.unwrap_or_else(|e| e)
}

async fn runner_confirmed(
    State(app): State<App>,
    h: Extension<Verified>,
    Path(id): Path<String>,
) -> Response {
    let r: R<Response> = async {
        let l = runner_link(&app, &h, &id).await?;
        let c = db(app.store.sync_confirmed(&l.id).await)?;
        Ok(ok(
            json!({"confirmed": c.iter().map(|(u, w)| json!([u, w])).collect::<Vec<_>>()}),
        ))
    }
    .await;
    r.unwrap_or_else(|e| e)
}
