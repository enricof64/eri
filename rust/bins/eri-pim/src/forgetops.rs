// SPDX-License-Identifier: MPL-2.0
//! `/v1/pim/admin/*` for "forget this person" and the trash window, service credential only (the Brain's orchestrator is the caller:
//! it asks the person to confirm, empties the other stores first and audits the run).
//!
//! * `POST /v1/pim/admin/person-refs` `{"scope", "person_id"}`: `found`, `kind`, `deleted` (in the trash) and the importer's
//!   `legacy_ref`, which the other stores need BEFORE the rows are gone.
//! * `POST /v1/pim/admin/forget-person` `{"scope", "person_id", "dry_run": true}`: the hard delete of one person and everything about
//!   them (cards with a delete tombstone for the devices, notes, timeline, commitments, photo links, special dates, relations, aliases,
//!   reminders, tags, photo bytes nobody else uses, the importer's undo traces), then the plain-file mirror is rewritten so the files are
//!   gone too. `404 pim.not_found`; `409 pim.person_is_self` (the person the account is).
//! * `POST /v1/pim/admin/deleted-people` `{"older_than_days", "limit"}`: the people moved to the trash before that, oldest first.

use crate::relations::body_json;
use crate::scopeops::{counts_json, plain_scope, rewrite_mirror, service_only};
use crate::{App, Verified, detail, ok};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{Extension, State};
use axum::response::Response;
use axum::routing::post;
use eri_pim_store::forget::Forgotten;
use serde_json::{Map, Value, json};

pub fn routes() -> Router<App> {
    Router::new()
        .route("/v1/pim/admin/person-refs", post(person_refs))
        .route("/v1/pim/admin/forget-person", post(forget_person))
        .route("/v1/pim/admin/deleted-people", post(deleted_people))
}

fn target(m: &Map<String, Value>) -> Result<(String, i64), Response> {
    let scope = m
        .get("scope")
        .and_then(Value::as_str)
        .map(str::trim)
        .unwrap_or("");
    let id = m.get("person_id").and_then(Value::as_i64).unwrap_or(0);
    if !plain_scope(scope) || id < 1 {
        return Err(detail(422, "pim.person_invalid"));
    }
    Ok((scope.to_string(), id))
}

async fn person_refs(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    if let Err(r) = service_only(&app, &h) {
        return r;
    }
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (scope, id) = match target(&m) {
        Ok(t) => t,
        Err(r) => return r,
    };
    match app.store.person_refs(&scope, id).await {
        Ok(Some(r)) => ok(
            json!({"found": true, "kind": r.kind, "deleted": r.deleted, "legacy_ref": r.legacy_ref}),
        ),
        Ok(None) => ok(json!({"found": false})),
        Err(_) => detail(500, "pim.database"),
    }
}

async fn forget_person(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    if let Err(r) = service_only(&app, &h) {
        return r;
    }
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (scope, id) = match target(&m) {
        Ok(t) => t,
        Err(r) => return r,
    };
    let dry = m.get("dry_run").and_then(Value::as_bool).unwrap_or(true);
    // the trash purge names its retention: the person must still be that old in the trash when the delete runs
    let trashed = match m.get("only_if_trashed_days") {
        None | Some(Value::Null) => None,
        Some(v) => match v.as_i64() {
            Some(d) if d >= 1 => Some(d),
            _ => return detail(422, "pim.days_invalid"),
        },
    };
    match app
        .store
        .forget_person_if_trashed(&scope, id, "forget", dry, trashed)
        .await
    {
        Ok(Forgotten::NotInTrash) => ok(
            json!({"dry_run": dry, "skipped": true, "reason": "not_in_trash", "counts": {}, "removed": 0, "mirror": "untouched"}),
        ),
        Ok(Forgotten::Done(c)) => {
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
        Ok(Forgotten::NotFound) => detail(404, "pim.not_found"),
        Ok(Forgotten::Refused(code)) => detail(409, code),
        Err(_) => detail(500, "pim.database"),
    }
}

async fn deleted_people(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    if let Err(r) = service_only(&app, &h) {
        return r;
    }
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let days = m
        .get("older_than_days")
        .and_then(Value::as_i64)
        .unwrap_or(30);
    let limit = m.get("limit").and_then(Value::as_i64).unwrap_or(50);
    if days < 1 {
        return detail(422, "pim.days_invalid");
    }
    match app.store.deleted_people(days, limit).await {
        Ok(v) => ok(
            json!({"people": v.iter().map(|(s, i)| json!({"scope": s, "id": i})).collect::<Vec<_>>()}),
        ),
        Err(_) => detail(500, "pim.database"),
    }
}
