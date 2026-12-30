// SPDX-License-Identifier: MPL-2.0
//! The Projects space (SPEC 1012): links from a project folder to folders that live elsewhere, favourites, the service route that
//! creates a person's space and a project's folder, and the preview of a move.
//!
//! * A link GRANTS NOTHING. Every answer resolves the target with the CALLER's own rights, per request, through the same
//!   `scope_for` + `Scope::rights` the tree routes use. A target that is deleted, trashed, out of reach, unshared or never existed
//!   comes back as the same `{"state":"unavailable"}`: the answer never says which.
//! * Links are not tree entries (no `tree`, `changes`, DAV, search): clients merge `links` into the folder listing themselves.
//! * Off unless `ERI_FILES_FOLDER_LINKS=1`: every route here then answers 404.

use crate::App;
use crate::api::{ApiErr, err, from_core, uid_of, uuid_str};
use crate::auth::Principal;
use crate::scope::{Scope, scope_for};
use axum::Json;
use axum::extract::{Path, Query, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, post};
use eri_files_core::links::{self, Favourite, Link, LinkError};
use eri_files_core::members::valid_member;
use eri_files_core::{Actor, Meta, Store};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::sync::Arc;

type A = State<Arc<App>>;
type Pr = axum::Extension<Arc<Principal>>;
type R = Result<Response, ApiErr>;

pub fn routes() -> axum::Router<Arc<App>> {
    axum::Router::new()
        .route("/v1/files/service/projects/ensure", post(ensure))
        .route("/v1/files/favourites", get(fav_list).put(fav_put))
        .route("/v1/files/favourites/{id}", delete(fav_delete))
        .route(
            "/v1/files/{space}/items/{uid}/links",
            get(links_list).post(link_add),
        )
        .route(
            "/v1/files/{space}/items/{uid}/links/{id}",
            delete(link_delete),
        )
        .route(
            "/v1/files/{space}/items/{uid}/move-preview",
            get(move_preview),
        )
}

fn on(app: &App) -> Result<(), ApiErr> {
    if app.cfg.folder_links {
        Ok(())
    } else {
        Err(err(StatusCode::NOT_FOUND, "not_found", "not found"))
    }
}

async fn blk<T: Send + 'static>(
    f: impl FnOnce() -> Result<T, ApiErr> + Send + 'static,
) -> Result<T, ApiErr> {
    tokio::task::spawn_blocking(f).await.map_err(|_| {
        err(
            StatusCode::INTERNAL_SERVER_ERROR,
            "internal",
            "internal error",
        )
    })?
}

fn link_err(e: LinkError, store: &Store) -> ApiErr {
    let (s, m) = match &e {
        LinkError::NotFound => (StatusCode::NOT_FOUND, "no such folder"),
        LinkError::NotFolder => (
            StatusCode::UNPROCESSABLE_ENTITY,
            "both ends must be folders, and the link must live in a Projects space",
        ),
        LinkError::WouldLoop => (
            StatusCode::CONFLICT,
            "that folder contains this one: the link would loop",
        ),
        LinkError::AlreadyInside => (
            StatusCode::CONFLICT,
            "that folder is already inside this one",
        ),
        LinkError::Exists => (StatusCode::CONFLICT, "this folder is already linked here"),
        LinkError::TooMany => (StatusCode::CONFLICT, "too many entries"),
        LinkError::BadLabel => (StatusCode::BAD_REQUEST, "a label is 1 to 80 characters"),
        LinkError::Store(_) => {
            if let LinkError::Store(c) = e {
                return from_core(c, store);
            }
            unreachable!()
        }
    };
    err(s, e.code(), m)
}

/// The one answer for a folder that is missing, trashed or not readable by the caller: it never says which.
fn gone() -> ApiErr {
    err(StatusCode::NOT_FOUND, "not_found", "no such folder")
}

/// `item_ok`, with its "not visible" answer made identical to a missing folder (a forbidden write stays a 403: the caller may read it).
fn visible(sc: &Scope, st: &Store, m: &Meta, write: bool) -> Result<(), ApiErr> {
    match sc.item_ok(st, m, write) {
        Err(e) if e.0 == StatusCode::NOT_FOUND => Err(gone()),
        r => r,
    }
}

/// The neutral label of a link whose target the viewer cannot read.
const NEUTRAL_LABEL: &str = "Link";

/// What the CALLER may know of a target: its place when they may read it, `None` for every other reason.
fn resolve(app: &App, pr: &Principal, space: i64, uid: &[u8; 16]) -> Option<Value> {
    let st = &app.store;
    let sp = st.space_by_id(space)?;
    let m = st
        .get_uid(uid)
        .ok()
        .flatten()
        .filter(|m| m.is_dir && m.space == sp.id)?;
    let sc = scope_for(app, pr, &sp.name).ok()?;
    let (read, _) = sc.rights(st, m.id).ok()?;
    if !read {
        return None;
    }
    // the parent's name only to someone who may read the parent itself (a grant on a sub-folder does not reach upwards)
    let parent = st
        .get(m.parent)
        .ok()
        .flatten()
        .filter(|p| sc.rights(st, p.id).is_ok_and(|(r, _)| r))
        .map(|p| {
            if p.parent == 0 {
                sp.name.clone()
            } else {
                p.name
            }
        });
    Some(json!({"space": sp.name, "id": uuid_str(&m.uid), "name": m.name, "parent_name": parent}))
}

fn link_json(app: &App, pr: &Principal, l: &Link, show_who: bool) -> Value {
    let t = resolve(app, pr, l.target_space, &l.target_uid);
    // the stored label may be the target's own name (the default): it is shown only to someone who can read the target now
    let label = if t.is_some() {
        l.label.as_str()
    } else {
        NEUTRAL_LABEL
    };
    let mut v = json!({"id": l.id, "label": label, "ts": l.ts,
        "state": if t.is_some() { "ok" } else { "unavailable" }, "target": t});
    if show_who {
        v["created_by"] = json!(l.created_by);
    }
    v
}

fn fav_json(app: &App, pr: &Principal, f: &Favourite) -> Value {
    // private to its owner: the owner's own label stays, only the place (parent) is gated by `resolve`
    let t = resolve(app, pr, f.target_space, &f.target_uid);
    json!({"id": f.id, "label": f.label, "ts": f.ts, "state": if t.is_some() { "ok" } else { "unavailable" }, "target": t})
}

/// A live folder of the space, by its public id.
fn folder(st: &Store, space: i64, uid: &str) -> Result<Meta, ApiErr> {
    uid_of(uid)
        .and_then(|u| st.get_uid(&u).ok().flatten())
        .filter(|m| m.space == space && m.is_dir)
        .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such folder"))
}

// ---- links ---------------------------------------------------------------------------------------------

async fn links_list(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid)): Path<(String, String)>,
) -> R {
    on(&app)?;
    let v = blk(move || {
        let sc = scope_for(&app, &pr, &space)?;
        let m = folder(&app.store, sc.sp.id, &uid)?;
        visible(&sc, &app.store, &m, false)?;
        let (_, w) = sc.rights(&app.store, m.id)?;
        let rows = app
            .store
            .links(sc.sp.id, &m.uid)
            .map_err(|e| from_core(e, &app.store))?;
        let out: Vec<Value> = rows.iter().map(|l| link_json(&app, &pr, l, w)).collect();
        Ok(json!({"folder": uuid_str(&m.uid), "writable": w, "links": out}))
    })
    .await?;
    Ok(Json(v).into_response())
}

async fn link_add(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid)): Path<(String, String)>,
    Json(b): Json<Value>,
) -> R {
    on(&app)?;
    let v = blk(move || {
        let st = &app.store;
        let sc = scope_for(&app, &pr, &space)?;
        let m = folder(st, sc.sp.id, &uid)?;
        visible(&sc, st, &m, true)?; // write on the project folder
        let tname = b["target_space"].as_str().unwrap_or_default();
        // a missing space, a missing folder and an unreadable one all answer alike: a link to what you cannot see is a probe
        let tsc = scope_for(&app, &pr, tname).map_err(|_| gone())?;
        let tm = folder(st, tsc.sp.id, b["target"].as_str().unwrap_or_default())?;
        visible(&tsc, st, &tm, false)?; // read on the target
        let own = pr.access(st, &tsc.sp).manage;
        if !own && b["allow_shared"].as_bool() != Some(true) {
            return Err(err(
                StatusCode::FORBIDDEN,
                "shared_target",
                "that folder is shared with you, not yours: confirm to link it",
            ));
        }
        // the label the creator typed; without one, the target's name AT THIS MOMENT (the creator can read it). Either way it is
        // only ever shown to a viewer who can read the target when they ask (see `link_json`).
        let label = b["label"]
            .as_str()
            .map_or_else(|| tm.name.clone(), str::to_owned);
        let l = st
            .add_link(sc.sp.id, &m.uid, tsc.sp.id, &tm.uid, &label, &pr.subject)
            .map_err(|e| link_err(e, st))?;
        Ok(link_json(&app, &pr, &l, true))
    })
    .await?;
    let mut r = Json(v).into_response();
    *r.status_mut() = StatusCode::CREATED;
    Ok(r)
}

async fn link_delete(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid, id)): Path<(String, String, i64)>,
) -> R {
    on(&app)?;
    let gone = blk(move || {
        let sc = scope_for(&app, &pr, &space)?;
        let m = folder(&app.store, sc.sp.id, &uid)?;
        visible(&sc, &app.store, &m, true)?;
        app.store
            .remove_link(sc.sp.id, &m.uid, id)
            .map_err(|e| from_core(e, &app.store))
    })
    .await?;
    if gone {
        Ok(StatusCode::NO_CONTENT.into_response())
    } else {
        Err(err(StatusCode::NOT_FOUND, "not_found", "no such link"))
    }
}

// ---- favourites ----------------------------------------------------------------------------------------

async fn fav_list(State(app): A, axum::Extension(pr): Pr) -> R {
    on(&app)?;
    let v = blk(move || {
        let rows = app
            .store
            .favourites(&pr.subject)
            .map_err(|e| from_core(e, &app.store))?;
        Ok(rows
            .iter()
            .map(|f| fav_json(&app, &pr, f))
            .collect::<Vec<_>>())
    })
    .await?;
    Ok(Json(json!({"favourites": v})).into_response())
}

async fn fav_put(State(app): A, axum::Extension(pr): Pr, Json(b): Json<Value>) -> R {
    on(&app)?;
    let v = blk(move || {
        let st = &app.store;
        let sc = scope_for(&app, &pr, b["space"].as_str().unwrap_or_default())?;
        let m = folder(st, sc.sp.id, b["id"].as_str().unwrap_or_default())?;
        visible(&sc, st, &m, false)?;
        let label = b["label"]
            .as_str()
            .map_or_else(|| m.name.clone(), str::to_owned);
        let f = st
            .add_favourite(&pr.subject, sc.sp.id, &m.uid, &label)
            .map_err(|e| link_err(e, st))?;
        Ok(fav_json(&app, &pr, &f))
    })
    .await?;
    let mut r = Json(v).into_response();
    *r.status_mut() = StatusCode::CREATED;
    Ok(r)
}

async fn fav_delete(State(app): A, axum::Extension(pr): Pr, Path(id): Path<i64>) -> R {
    on(&app)?;
    let gone = blk(move || {
        app.store
            .remove_favourite(&pr.subject, id)
            .map_err(|e| from_core(e, &app.store))
    })
    .await?;
    if gone {
        Ok(StatusCode::NO_CONTENT.into_response())
    } else {
        Err(err(StatusCode::NOT_FOUND, "not_found", "no such favourite"))
    }
}

// ---- the service route ---------------------------------------------------------------------------------

/// `POST /v1/files/service/projects/ensure` `{scope, project_id, name}`. The installation's owner credential only: creates (idempotently)
/// the person's Projects space and the folder bound to the project. A client never creates a space.
async fn ensure(State(app): A, axum::Extension(pr): Pr, Json(b): Json<Value>) -> R {
    on(&app)?;
    if !(pr.admin || pr.projects_service) {
        return Err(err(
            StatusCode::FORBIDDEN,
            "forbidden",
            "service credential only",
        ));
    }
    let v = blk(move || {
        let st = &app.store;
        let scope = b["scope"].as_str().unwrap_or_default().to_ascii_lowercase();
        let bad = || {
            err(
                StatusCode::BAD_REQUEST,
                "bad_request",
                "scope, project_id and name are required",
            )
        };
        if !valid_member(&scope) {
            return Err(bad());
        }
        let (pid, name) = (
            b["project_id"].as_str().ok_or_else(bad)?,
            b["name"].as_str().ok_or_else(bad)?,
        );
        let sname = links::space_name_for(&scope).ok_or_else(bad)?;
        let sp = match st.space(&sname) {
            Some(s) if s.kind != links::KIND || s.scope != scope => {
                return Err(err(
                    StatusCode::CONFLICT,
                    "conflict",
                    "a space with that name exists and is not this person's Projects space",
                ));
            }
            Some(s) => s,
            None => {
                let vol = app.cfg.volumes[0].0.clone();
                st.add_space(&sname, links::KIND, &scope, &vol, None)
                    .map_err(|e| from_core(e, st))?
            }
        };
        let (m, created) = st
            .ensure_project_folder(&sp, pid, name, &Actor::new("projects"))
            .map_err(|e| from_core(e, st))?;
        Ok(json!({"space": sp.name, "id": uuid_str(&m.uid), "name": m.name, "created": created}))
    })
    .await?;
    Ok(Json(v).into_response())
}

// ---- the preview of a move -----------------------------------------------------------------------------

/// `GET .../items/{uid}/move-preview?to=<folder uid>`: what moving this folder INTO another folder of the same space would touch.
/// Read-only. A move to another space does not exist (SPEC 1012.6): `can_move:false, reason:"other_space"`.
async fn move_preview(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid)): Path<(String, String)>,
    Query(q): Query<HashMap<String, String>>,
) -> R {
    on(&app)?;
    let v = blk(move || {
        let st = &app.store;
        let sc = scope_for(&app, &pr, &space)?;
        let m = folder(st, sc.sp.id, &uid)?;
        visible(&sc, st, &m, false)?;
        let (_, can_write) = sc.rights(st, m.id)?;
        let to = q.get("to").map(String::as_str).unwrap_or_default();
        let dest = uid_of(to)
            .and_then(|u| st.get_uid(&u).ok().flatten())
            .filter(|d| d.is_dir);
        let Some(dest) = dest else {
            return Err(err(
                StatusCode::NOT_FOUND,
                "not_found",
                "no such destination",
            ));
        };
        let dsc = match scope_for(
            &app,
            &pr,
            &st.space_by_id(dest.space)
                .map(|s| s.name)
                .unwrap_or_default(),
        ) {
            Ok(s) => s,
            Err(_) => {
                return Err(err(
                    StatusCode::NOT_FOUND,
                    "not_found",
                    "no such destination",
                ));
            }
        };
        // an unreadable destination answers like a missing one
        match dsc.container_ok(st, &dest) {
            Err(e) if e.0 == StatusCode::NOT_FOUND => {
                return Err(err(
                    StatusCode::NOT_FOUND,
                    "not_found",
                    "no such destination",
                ));
            }
            r => r?,
        }
        let (files, folders, bytes, truncated) = st
            .subtree_counts(m.id, 20_000)
            .map_err(|e| from_core(e, st))?;
        // who else holds a share or a link on the folder is for someone who may write it, not for a plain reader
        let (shares, linked) = if can_write {
            (
                json!(
                    st.folder_members_on(sc.sp.id, &m.uid)
                        .map(|v| v.len())
                        .unwrap_or(0)
                ),
                json!(st.links_to(sc.sp.id, &m.uid).unwrap_or(0)),
            )
        } else {
            (Value::Null, Value::Null)
        };
        let reason = if dest.space != m.space {
            Some("other_space")
        } else if dest.id == m.id
            || eri_files_core::folder::chain_ids(st, dest.id).is_ok_and(|c| c.contains(&m.id))
        {
            Some("would_loop")
        } else if dest.id == m.parent {
            Some("already_there")
        } else {
            None
        };
        Ok(
            json!({"can_move": reason.is_none(), "reason": reason, "name": m.name, "to": dest.name,
            "files": files, "folders": folders, "bytes": bytes, "truncated": truncated,
            "shares": shares, "linked_from": linked}),
        )
    })
    .await?;
    Ok(Json(v).into_response())
}
