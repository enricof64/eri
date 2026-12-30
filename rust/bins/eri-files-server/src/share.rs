// SPDX-License-Identifier: MPL-2.0
//! Family sharing, advisory locks and the revocation hook (F4, spec 992.13 to 992.16).
//!
//! * Members are authenticated scopes with `read` or `write`; there are no anonymous or link grants here.
//!   Managing them needs ownership of the space (write through its own scope); a member cannot even list them.
//! * Locks are advice: `POST /locks` can answer 409 `locked`, but no write, move or delete in this server ever looks
//!   at a lock. The one place a client learns it wrote over somebody's lock is `locked_by` on `item_get`.
//! * `POST /v1/files/auth/invalidate` drops cached Second Brain verdicts at once (admin only).

use crate::App;
use crate::api::{ApiErr, err, from_core, space_for, uid_of};
use crate::auth::Principal;
use crate::scope::scope_for;
use axum::Json;
use axum::extract::{Path, Query, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post, put};
use eri_files_core::members::{LockOutcome, Role, valid_member};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::sync::Arc;

type A = State<Arc<App>>;
type Pr = axum::Extension<Arc<Principal>>;
type R = Result<Response, ApiErr>;

pub fn routes() -> axum::Router<Arc<App>> {
    axum::Router::new()
        .route("/v1/files/auth/invalidate", post(invalidate))
        .route("/v1/files/{space}/members", get(members_list))
        .route(
            "/v1/files/{space}/members/{member}",
            put(member_set).delete(member_remove),
        )
        .route(
            "/v1/files/{space}/items/{uid}/members",
            get(folder_members_list),
        )
        .route(
            "/v1/files/{space}/items/{uid}/members/{member}",
            put(folder_member_set).delete(folder_member_remove),
        )
        .route(
            "/v1/files/{space}/items/{uid}/service-members/{member}",
            put(service_member_set).delete(service_member_remove),
        )
        .route(
            "/v1/files/{space}/service-members",
            get(service_members_list),
        )
        .route("/v1/files/{space}/visible", post(visible))
        .route("/v1/files/shared", get(shared))
        .route("/v1/files/{space}/invitations", post(offer_create))
        .route("/v1/files/invitations", get(offers_list))
        .route(
            "/v1/files/invitations/{id}",
            axum::routing::delete(offer_withdraw),
        )
        .route("/v1/files/invitations/{id}/accept", post(offer_accept))
        .route("/v1/files/invitations/{id}/decline", post(offer_decline))
        .route("/v1/files/{space}/locks", get(locks_list).post(lock_take))
        .route(
            "/v1/files/{space}/locks/{token}",
            put(lock_refresh).delete(lock_release),
        )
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

/// The space, for somebody who OWNS it (changes who has access). Not-found for a person who cannot even read it.
fn space_owned(app: &App, pr: &Principal, name: &str) -> Result<eri_files_core::SpaceInfo, ApiErr> {
    let sp = space_for(app, pr, name, false)?;
    if !pr.access(&app.store, &sp).manage {
        return Err(err(
            StatusCode::FORBIDDEN,
            "forbidden",
            "only the owner of a space can change who has access",
        ));
    }
    Ok(sp)
}

// ---- members ---------------------------------------------------------------------------------------

async fn members_list(State(app): A, axum::Extension(pr): Pr, Path(space): Path<String>) -> R {
    let sp = space_owned(&app, &pr, &space)?;
    let st = app.store.clone();
    let v = blk(move || st.members(sp.id).map_err(|e| from_core(e, &st))).await?;
    let out: Vec<Value> = v
        .into_iter()
        .map(|m| json!({"member": m.member, "role": m.role.as_str(), "granted_by": m.granted_by, "ts": m.ts}))
        .collect();
    Ok(Json(json!({"owner": sp.scope, "members": out})).into_response())
}

async fn member_set(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, member)): Path<(String, String)>,
    Json(b): Json<Value>,
) -> R {
    let sp = space_owned(&app, &pr, &space)?;
    let member = member.to_ascii_lowercase();
    let role = b["role"].as_str().and_then(Role::parse).ok_or_else(|| {
        err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "role is read or write",
        )
    })?;
    // a person can give away only what they could use themselves: a read-only token cannot hand out write
    if role == Role::Write && !pr.admin && !pr.can_write(&sp.scope) {
        return Err(err(
            StatusCode::FORBIDDEN,
            "forbidden",
            "you cannot grant write here",
        ));
    }
    if !valid_member(&member) || member == sp.scope {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "that is not a scope that can be a member",
        ));
    }
    let (st, by) = (app.store.clone(), pr.subject.clone());
    let m2 = member.clone();
    blk(move || {
        st.set_member(sp.id, &sp.scope, &m2, role, &by)
            .map_err(|e| from_core(e, &st))
    })
    .await?;
    Ok(Json(json!({"member": member, "role": role.as_str()})).into_response())
}

async fn member_remove(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, member)): Path<(String, String)>,
) -> R {
    let sp = space_owned(&app, &pr, &space)?;
    let (st, member) = (app.store.clone(), member.to_ascii_lowercase());
    let gone = blk(move || {
        st.remove_member(sp.id, &member)
            .map_err(|e| from_core(e, &st))
    })
    .await?;
    if gone {
        Ok(StatusCode::NO_CONTENT.into_response())
    } else {
        Err(err(StatusCode::NOT_FOUND, "not_found", "no such member"))
    }
}

// ---- folder members ------------------------------------------------------------------------------------

/// Folder sharing is off: its routes do not exist (the app reads the presence of `GET /v1/files/shared`).
fn sharing_on(app: &App) -> Result<(), ApiErr> {
    if app.store.folder_sharing() {
        Ok(())
    } else {
        Err(err(StatusCode::NOT_FOUND, "not_found", "not found"))
    }
}

/// A folder of the space the owner manages, by its public id.
fn folder_of(
    st: &eri_files_core::Store,
    space: i64,
    uid: &str,
) -> Result<eri_files_core::Meta, ApiErr> {
    uid_of(uid)
        .and_then(|u| st.get_uid(&u).ok().flatten())
        .filter(|m| m.space == space && m.parent != 0)
        .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such folder"))
}

/// The folder, for somebody who may change who has it: the owner of the space, or an admin of the folder or of one of its parents
/// (the maximum over the whole chain). 404 when the person does not see the folder at all, 403 when they see it and may not.
fn folder_gate(
    sc: &crate::scope::Scope,
    st: &eri_files_core::Store,
    uid: &str,
) -> Result<eri_files_core::Meta, ApiErr> {
    let m = folder_of(st, sc.sp.id, uid)?;
    if sc.manage {
        return Ok(m);
    }
    let not_found = || err(StatusCode::NOT_FOUND, "not_found", "no such folder");
    if !sc.rights(st, m.id)?.0 {
        return Err(not_found());
    }
    if !st
        .can_manage_folder(false, &sc.grants, m.id)
        .map_err(|e| from_core(e, st))?
    {
        // somebody who sees the space gets the same 403 as always; a person who holds nothing but folders does not even see the route
        return Err(if sc.base.0 {
            err(
                StatusCode::FORBIDDEN,
                "forbidden",
                "only the owner or an admin of this folder can change who has access",
            )
        } else {
            not_found()
        });
    }
    Ok(m)
}

/// The sheet of a folder: who has it directly, and who has it through a parent folder or the space (`from`). A grant lower than an
/// inherited one is a no-op; the sheet shows both so the owner sees why.
async fn folder_members_list(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid)): Path<(String, String)>,
) -> R {
    sharing_on(&app)?;
    let sc = scope_for(&app, &pr, &space)?;
    let sp = sc.sp.clone();
    let st = app.store.clone();
    let out = blk(move || {
        let m = folder_gate(&sc, &st, &uid)?;
        let direct = st
            .folder_members_on(sp.id, &m.uid)
            .map_err(|e| from_core(e, &st))?;
        // an admin who is not the owner sees what reaches the folder from inside their own reach only: a parent above the folder they
        // were given, and the space level, are not theirs to learn about
        let roots = sc.root_ids();
        let above = st
            .folder_members_above(sp.id, m.id)
            .map_err(|e| from_core(e, &st))?;
        let space_level = if sc.manage {
            st.members(sp.id).map_err(|e| from_core(e, &st))?
        } else {
            Vec::new()
        };
        let mut inherited: Vec<Value> = above
            .iter()
            .filter(|(u, ..)| {
                sc.manage
                    || st
                        .get_uid(u)
                        .ok()
                        .flatten()
                        .is_some_and(|a| st.is_inside(a.id, &roots).unwrap_or(false))
            })
            .map(|(u, name, mm)| {
                json!({"member": mm.member, "role": mm.role.as_str(), "from": {"id": crate::api::uuid_str(u), "name": name}})
            })
            .collect();
        inherited.extend(space_level.iter().map(
            |mm| json!({"member": mm.member, "role": mm.role.as_str(), "from": "space"}),
        ));
        Ok(json!({
            "owner": sp.scope,
            "item": m.uid_string(),
            "members": direct.iter().map(|d| json!({"member": d.member, "role": d.role.as_str(), "granted_by": d.granted_by, "ts": d.ts})).collect::<Vec<_>>(),
            "inherited": inherited,
        }))
    })
    .await?;
    Ok(Json(out).into_response())
}

async fn folder_member_set(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid, member)): Path<(String, String, String)>,
    Json(b): Json<Value>,
) -> R {
    sharing_on(&app)?;
    let sc = scope_for(&app, &pr, &space)?;
    let sp = sc.sp.clone();
    let member = member.to_ascii_lowercase();
    let role = b["role"]
        .as_str()
        .and_then(Role::parse_folder)
        .ok_or_else(|| {
            err(
                StatusCode::BAD_REQUEST,
                "bad_request",
                "role is read, write or admin",
            )
        })?;
    if !valid_member(&member) || member == sp.scope {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "that is not a scope that can be a member",
        ));
    }
    let (st, by, m2) = (app.store.clone(), pr.subject.clone(), member.clone());
    let own = pr.readable.contains(&member) || pr.writable.contains(&member);
    let (owner_may_write, can_write) =
        (pr.admin || pr.can_write(&sp.scope), pr.can_write(&sp.scope));
    blk(move || {
        let m = folder_gate(&sc, &st, &uid)?;
        // a folder admin does not change their own access (no lock-out, no self-promotion through a second scope of theirs)
        if !sc.manage && own {
            return Err(err(
                StatusCode::FORBIDDEN,
                "forbidden",
                "you cannot change your own access",
            ));
        }
        // a person can give away only what they could use themselves: a read-only token cannot hand out write or admin
        if role != Role::Read {
            let may = if sc.manage {
                owner_may_write
            } else {
                can_write || sc.rights(&st, m.id)?.1
            };
            if !may {
                return Err(err(
                    StatusCode::FORBIDDEN,
                    "forbidden",
                    "you cannot grant write here",
                ));
            }
        }
        st.set_folder_member(sp.id, &sp.scope, &m.uid, &m2, role, &by)
            .map_err(|e| from_core(e, &st))
    })
    .await?;
    Ok(Json(json!({"member": member, "role": role.as_str()})).into_response())
}

async fn folder_member_remove(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid, member)): Path<(String, String, String)>,
) -> R {
    sharing_on(&app)?;
    let sc = scope_for(&app, &pr, &space)?;
    let sp = sc.sp.clone();
    let (st, member) = (app.store.clone(), member.to_ascii_lowercase());
    let own = pr.readable.contains(&member) || pr.writable.contains(&member);
    let gone = blk(move || {
        let m = folder_gate(&sc, &st, &uid)?;
        if !sc.manage && own {
            return Err(err(
                StatusCode::FORBIDDEN,
                "forbidden",
                "you cannot change your own access",
            ));
        }
        st.remove_folder_member(sp.id, &m.uid, &member)
            .map_err(|e| from_core(e, &st))
    })
    .await?;
    if gone {
        Ok(StatusCode::NO_CONTENT.into_response())
    } else {
        Err(err(StatusCode::NOT_FOUND, "not_found", "no such member"))
    }
}

// ---- service grants and batch visibility (SPEC 1001 F2, F3) ----------------------------------------------

/// The installation's owner credential only, and only for a space that exists. These routes write grants on behalf of a service (the
/// projects reconciler) and never on behalf of a person, so there is no folder-admin path here.
fn service_space(
    app: &App,
    pr: &Principal,
    name: &str,
) -> Result<eri_files_core::SpaceInfo, ApiErr> {
    sharing_on(app)?;
    let refuse = || {
        err(
            StatusCode::FORBIDDEN,
            "forbidden",
            "service credential only",
        )
    };
    if !(pr.admin || pr.projects_service) {
        return Err(refuse());
    }
    let sp = app
        .store
        .space(name)
        .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such space"))?;
    // the narrow credential writes grants inside the Projects spaces only
    if !pr.admin && sp.kind != eri_files_core::links::KIND {
        return Err(refuse());
    }
    Ok(sp)
}

fn tag_of(v: Option<&str>) -> Result<String, ApiErr> {
    match v {
        Some(t) if eri_files_core::folder::valid_service_tag(t) => Ok(t.to_owned()),
        _ => Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "granted_by is a tag like project:<id>",
        )),
    }
}

/// `PUT .../items/{uid}/service-members/{member}` `{role, granted_by}`. Writes a grant tagged `granted_by`; a row that already
/// carries another tag (a manual share, another service) is NEVER replaced: 409 `held_by_other` with that tag.
async fn service_member_set(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid, member)): Path<(String, String, String)>,
    Json(b): Json<Value>,
) -> R {
    let sp = service_space(&app, &pr, &space)?;
    let by = tag_of(b["granted_by"].as_str())?;
    let member = member.to_ascii_lowercase();
    let role = b["role"]
        .as_str()
        .and_then(Role::parse_folder)
        .ok_or_else(|| {
            err(
                StatusCode::BAD_REQUEST,
                "bad_request",
                "role is read, write or admin",
            )
        })?;
    if !valid_member(&member) || member == sp.scope {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "that is not a scope that can be a member",
        ));
    }
    let st = app.store.clone();
    let (by2, m2) = (by.clone(), member.clone());
    let held = blk(move || {
        let m = folder_of(&st, sp.id, &uid)?;
        let wrote = st
            .set_service_grant(sp.id, &sp.scope, &m.uid, &m2, role, &by2)
            .map_err(|e| from_core(e, &st))?;
        if wrote {
            return Ok(None);
        }
        let other = st
            .folder_members_on(sp.id, &m.uid)
            .map_err(|e| from_core(e, &st))?
            .into_iter()
            .find(|d| d.member == m2)
            .map(|d| d.granted_by);
        Ok(Some(other.unwrap_or_default()))
    })
    .await?;
    if let Some(other) = held {
        let mut r = Json(json!({"error": "held_by_other", "member": member, "granted_by": other}))
            .into_response();
        *r.status_mut() = StatusCode::CONFLICT;
        return Ok(r);
    }
    Ok(Json(json!({"member": member, "role": role.as_str(), "granted_by": by})).into_response())
}

/// `DELETE .../service-members/{member}?granted_by=` removes the grant only if it carries that tag: 204, 404 (no grant) or
/// 409 `held_by_other` (a manual grant stays).
async fn service_member_remove(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid, member)): Path<(String, String, String)>,
    Query(q): Query<HashMap<String, String>>,
) -> R {
    let sp = service_space(&app, &pr, &space)?;
    let by = tag_of(q.get("granted_by").map(String::as_str))?;
    let (st, member) = (app.store.clone(), member.to_ascii_lowercase());
    let res = blk(move || {
        let m = folder_of(&st, sp.id, &uid)?;
        st.remove_service_grant(sp.id, &m.uid, &member, &by)
            .map_err(|e| from_core(e, &st))
    })
    .await?;
    match res {
        Some(true) => Ok(StatusCode::NO_CONTENT.into_response()),
        Some(false) => {
            let mut r = Json(json!({"error": "held_by_other"})).into_response();
            *r.status_mut() = StatusCode::CONFLICT;
            Ok(r)
        }
        None => Err(err(StatusCode::NOT_FOUND, "not_found", "no such member")),
    }
}

/// `GET /v1/files/{space}/service-members?granted_by=project:<id>`: every live grant of the space carrying the tag.
async fn service_members_list(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Query(q): Query<HashMap<String, String>>,
) -> R {
    let sp = service_space(&app, &pr, &space)?;
    let by = tag_of(q.get("granted_by").map(String::as_str))?;
    let st = app.store.clone();
    let rows = blk(move || st.service_grants(sp.id, &by).map_err(|e| from_core(e, &st))).await?;
    Ok(Json(json!({"grants": rows.iter().map(|(u, m, r)| json!({
        "item": crate::api::uuid_str(u), "member": m, "role": r.as_str()
    })).collect::<Vec<_>>()}))
    .into_response())
}

/// `POST /v1/files/{space}/visible` `{uids: [..<=100]}` -> `{visible: [..]}`: which of these items the CALLER may read. One batch for
/// a search layer to re-check its hits; an unknown, trashed, foreign or hidden uid is simply absent (no distinction, nothing learned).
async fn visible(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Json(b): Json<Value>,
) -> R {
    sharing_on(&app)?;
    let sc = scope_for(&app, &pr, &space)?;
    let uids: Vec<&str> = b["uids"]
        .as_array()
        .map(|a| a.iter().filter_map(Value::as_str).collect())
        .ok_or_else(|| err(StatusCode::BAD_REQUEST, "bad_request", "uids is a list"))?;
    if uids.len() > 100 || uids.len() != b["uids"].as_array().map_or(0, Vec::len) {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "uids is a list of at most 100 ids",
        ));
    }
    let uids: Vec<String> = uids.into_iter().map(str::to_owned).collect();
    let st = app.store.clone();
    let out = blk(move || {
        let mut v = Vec::new();
        for u in &uids {
            let Some(m) = uid_of(u).and_then(|k| st.get_uid(&k).ok().flatten()) else {
                continue;
            };
            if m.space != sc.sp.id {
                continue;
            }
            if sc.rights(&st, m.id)?.0 {
                v.push(m.uid_string());
            }
        }
        Ok(v)
    })
    .await?;
    Ok(Json(json!({"visible": out})).into_response())
}

/// The Shared tab in one call: what others gave me (`with_me`) and what I gave (`by_me`), for spaces and for single folders.
/// A folder-only person enters a shared folder from here: `space` and `item`, then `tree?parent=<item>`.
async fn shared(State(app): A, axum::Extension(pr): Pr) -> R {
    sharing_on(&app)?;
    let st = app.store.clone();
    let out = blk(move || {
        let mut with_me: Vec<Value> = Vec::new();
        let mut by_me: Vec<Value> = Vec::new();
        let role_of = |read: bool, write: bool| if write { "write" } else if read { "read" } else { "none" };
        for sp in st.spaces() {
            let acc = pr.access(&st, &sp);
            let owner = pr.can_read(&sp.scope) && !pr.admin;
            let grants = if acc.read && acc.write {
                Vec::new()
            } else {
                st.grants_for(sp.id, &pr.readable, &pr.writable)
                    .unwrap_or_default()
            };
            // the space as a whole, given to me
            if !owner && !pr.admin && acc.read {
                with_me.push(json!({"kind": "space", "space": sp.name, "item": Value::Null, "name": sp.name,
                    "role": role_of(acc.read, acc.write), "owner": sp.scope}));
            }
            // single folders given to me
            if !owner {
                // the topmost grants only: a grant under another one is the same folder of the same share
                for g in &st.top_roots(&grants).unwrap_or_default() {
                    let Some(m) = st.get(g.item).ok().flatten() else { continue };
                    let (r, w) = st
                        .rights((acc.read, acc.write), &grants, g.item)
                        .unwrap_or((false, false));
                    let admin = st.can_manage_folder(false, &grants, g.item).unwrap_or(false);
                    with_me.push(json!({"kind": if m.is_dir { "folder" } else { "file" }, "space": sp.name, "item": m.uid_string(), "name": m.name,
                        "role": if admin { "admin" } else { role_of(r, w) }, "owner": sp.scope}));
                }
            }
            // what I gave: only where I manage the space
            if acc.manage {
                let members = st.members(sp.id).unwrap_or_default();
                if !members.is_empty() {
                    by_me.push(json!({"kind": "space", "space": sp.name, "item": Value::Null, "name": sp.name,
                        "members": members.iter().map(|m| json!({"member": m.member, "role": m.role.as_str()})).collect::<Vec<_>>()}));
                }
                let mut folders: Vec<(String, String, Vec<Value>, bool)> = Vec::new();
                for f in st.folder_shares(sp.id).unwrap_or_default() {
                    let uid = crate::api::uuid_str(&f.uid);
                    let entry = json!({"member": f.member.member, "role": f.member.role.as_str()});
                    match folders.iter_mut().find(|(u, _, _, _)| *u == uid) {
                        Some((_, _, v, _)) => v.push(entry),
                        None => {
                            let dir = st.get(f.item).ok().flatten().map(|m| m.is_dir).unwrap_or(true);
                            folders.push((uid, f.name.clone(), vec![entry], dir))
                        }
                    }
                }
                for (uid, name, members, dir) in folders {
                    by_me.push(json!({"kind": if dir { "folder" } else { "file" }, "space": sp.name, "item": uid, "name": name, "members": members}));
                }
            }
        }
        Ok(json!({"with_me": with_me, "by_me": by_me}))
    })
    .await?;
    Ok(Json(out).into_response())
}

// ---- offers: sharing with an answer (docs/dev/eri-files-identity-and-invites.md) --------------------------------------

/// Tell somebody, without ever holding up the answer.
fn announce(app: &App, person: String, message: String, deep_link: String) {
    let n = app.cfg.notify.clone();
    if n.base.is_none() {
        return;
    }
    tokio::task::spawn_blocking(move || {
        n.send(&person, "ERI Files", &message, &deep_link);
    });
}

fn offer_name(
    st: &eri_files_core::Store,
    o: &eri_files_core::offers::Offer,
) -> Option<(String, String)> {
    let sp = st.space_by_id(o.space)?;
    match o.item_uid {
        None => Some((sp.name.clone(), sp.name)),
        Some(u) => {
            let m = st.get_uid(&u).ok().flatten().filter(|m| m.space == sp.id)?;
            Some((sp.name, m.name))
        }
    }
}

/// Offer a space (no `item`) or a folder (`item`: its public id) to a person. The checks are exactly those of the direct grant routes
/// (`PUT .../members/{member}`): who may change access, a read-only person cannot hand out write, a folder admin cannot change their own
/// access. What differs: nothing is granted until the person says yes.
async fn offer_create(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Json(b): Json<Value>,
) -> R {
    let bad = |m: &'static str| err(StatusCode::BAD_REQUEST, "bad_request", m);
    let member = b["member"]
        .as_str()
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    if !valid_member(&member) || member == pr.subject {
        return Err(bad("that is not a person that can be offered a share"));
    }
    // a shared group cannot answer: nobody is `family`, people are
    if app
        .cfg
        .identity_shared_scopes
        .iter()
        .any(|g| g.eq_ignore_ascii_case(&member))
    {
        return Err(bad(
            "offer to a person, not to a shared group (use the member routes for a group)",
        ));
    }
    let item = b["item"].as_str().map(str::to_owned);
    let role_s = b["role"].as_str().unwrap_or("");
    let (st, by) = (app.store.clone(), pr.subject.clone());
    let m2 = member.clone();
    let mut basis = "owner";
    let (sp, role, uid) = if let Some(uid) = item {
        sharing_on(&app)?;
        let role = Role::parse_folder(role_s).ok_or_else(|| bad("role is read, write or admin"))?;
        let sc = scope_for(&app, &pr, &space)?;
        let sp = sc.sp.clone();
        if member == sp.scope {
            return Err(bad("that is not a person that can be offered a share"));
        }
        let own = pr.readable.contains(&member) || pr.writable.contains(&member);
        let (owner_may_write, can_write) =
            (pr.admin || pr.can_write(&sp.scope), pr.can_write(&sp.scope));
        if !sc.manage {
            basis = "folder";
        }
        let (st2, uid2) = (st.clone(), uid.clone());
        let u = blk(move || {
            let m = folder_gate(&sc, &st2, &uid2)?;
            if !sc.manage && own {
                return Err(err(
                    StatusCode::FORBIDDEN,
                    "forbidden",
                    "you cannot change your own access",
                ));
            }
            if role != Role::Read {
                let may = if sc.manage {
                    owner_may_write
                } else {
                    can_write || sc.rights(&st2, m.id)?.1
                };
                if !may {
                    return Err(err(
                        StatusCode::FORBIDDEN,
                        "forbidden",
                        "you cannot grant write here",
                    ));
                }
            }
            Ok(m.uid)
        })
        .await?;
        (sp, role, Some(u))
    } else {
        let sp = space_owned(&app, &pr, &space)?;
        let role = Role::parse(role_s).ok_or_else(|| bad("role is read or write"))?;
        if role == Role::Write && !pr.admin && !pr.can_write(&sp.scope) {
            return Err(err(
                StatusCode::FORBIDDEN,
                "forbidden",
                "you cannot grant write here",
            ));
        }
        if member == sp.scope {
            return Err(bad("that is not a person that can be offered a share"));
        }
        (sp, role, None)
    };
    let sid = sp.id;
    let id = blk(move || {
        st.offer_share(sid, uid.as_ref(), &m2, role, &by, basis)
            .map_err(|e| from_core(e, &st))
    })
    .await?;
    let Some(id) = id else {
        return Err(err(
            StatusCode::CONFLICT,
            "already_offered",
            "this is already offered to that person and waiting for an answer",
        ));
    };
    eri_obs::tracing::info!(event = "offer_created", id, by = %pr.subject, role = role.as_str());
    let shown = match b["item"].as_str() {
        Some(_) => "a folder".to_owned(),
        None => sp.name.clone(),
    };
    announce(
        &app,
        member.clone(),
        format!(
            "{} offered you {shown} in ERI Files. Open to accept or decline.",
            pr.subject
        ),
        format!("brain://files/invitations?id={id}"),
    );
    Ok((
        StatusCode::CREATED,
        Json(json!({"id": id, "member": member, "role": role.as_str(), "status": "pending", "expires": eri_files_core::time::now_secs() + eri_files_core::offers::OFFER_TTL_SECS})),
    )
        .into_response())
}

/// Your inbox (`received`: what is waiting for YOUR answer) and what you offered (`sent`, with how it went). The owner of the
/// installation sees every offer in `sent`.
async fn offers_list(State(app): A, axum::Extension(pr): Pr) -> R {
    let st = app.store.clone();
    let out = blk(move || {
        let now = eri_files_core::time::now_secs();
        let (mut received, mut sent) = (Vec::new(), Vec::new());
        for o in st.offers().map_err(|e| from_core(e, &st))? {
            let Some((space, name)) = offer_name(&st, &o) else { continue };
            let state = o.state(now).to_owned();
            let kind = if o.item_uid.is_some() { "folder" } else { "space" };
            let item = o.item_uid.map(|u| crate::api::uuid_str(&u));
            let base = json!({"id": o.id, "kind": kind, "space": space, "item": item, "name": name, "role": o.role.as_str(),
                "status": state, "created": o.created, "expires": o.expires});
            if o.member == pr.subject && state == "pending" {
                let mut v = base.clone();
                v["from"] = json!(o.invited_by);
                received.push(v);
            }
            if pr.admin || o.invited_by == pr.subject {
                let mut v = base;
                v["member"] = json!(o.member);
                sent.push(v);
            }
        }
        Ok(json!({"received": received, "sent": sent}))
    })
    .await?;
    Ok(Json(out).into_response())
}

/// Withdraw an offer nobody has answered yet: the person who made it, somebody who manages the space, or the owner.
async fn offer_withdraw(State(app): A, axum::Extension(pr): Pr, Path(id): Path<i64>) -> R {
    let st = app.store.clone();
    let ok = blk(move || {
        let Some(o) = st.offer(id).map_err(|e| from_core(e, &st))? else {
            return Ok(false);
        };
        let may = pr.admin
            || o.invited_by == pr.subject
            || st
                .space_by_id(o.space)
                .is_some_and(|sp| pr.access(&st, &sp).manage);
        Ok(may && st.withdraw_offer(id).map_err(|e| from_core(e, &st))?)
    })
    .await?;
    if ok {
        eri_obs::tracing::info!(event = "offer_withdrawn", id);
        Ok(StatusCode::NO_CONTENT.into_response())
    } else {
        Err(err(
            StatusCode::NOT_FOUND,
            "not_found",
            "no such invitation",
        ))
    }
}

/// Only the person the offer is for answers it, as themselves (`Principal::subject`): the owner credential and a shared scope cannot.
async fn offer_answer(app: Arc<App>, pr: Arc<Principal>, id: i64, accept: bool) -> R {
    let st = app.store.clone();
    let who = pr.subject.clone();
    let not_found = || err(StatusCode::NOT_FOUND, "not_found", "no such invitation");
    // accepting writes a grant: a read-only credential (a read-only device or session) may look at an offer, never take it
    if accept && !pr.can_write(&who) {
        return Err(err(
            StatusCode::FORBIDDEN,
            "forbidden",
            "a read-only credential cannot accept a share",
        ));
    }
    let auth = app.auth.clone();
    let o = blk(move || {
        let Some(o) = st.offer(id).map_err(|e| from_core(e, &st))? else {
            return Ok(None);
        };
        if o.member != who || who.is_empty() {
            return Ok(None);
        }
        if accept {
            if o.item_uid.is_some() && !st.folder_sharing() {
                return Ok(None);
            }
            st.accept_offer_with(id, &who, &|o, sp| {
                auth.may_manage_scope(&o.invited_by, &sp.scope)
            })
            .map_err(|e| from_core(e, &st))
        } else {
            Ok(st
                .decline_offer(id, &who)
                .map_err(|e| from_core(e, &st))?
                .then_some(o))
        }
    })
    .await?
    .ok_or_else(not_found)?;
    eri_obs::tracing::info!(event = if accept { "offer_accepted" } else { "offer_declined" }, id, by = %pr.subject);
    announce(
        &app,
        o.invited_by.clone(),
        format!(
            "{} {} your share in ERI Files.",
            pr.subject,
            if accept { "accepted" } else { "declined" }
        ),
        "brain://files/invitations".to_owned(),
    );
    let names = offer_name(&app.store, &o);
    Ok(Json(json!({"id": id, "status": if accept { "accepted" } else { "declined" },
        "space": names.as_ref().map(|n| n.0.clone()), "item": o.item_uid.map(|u| crate::api::uuid_str(&u)), "role": o.role.as_str()}))
    .into_response())
}

async fn offer_accept(State(app): A, axum::Extension(pr): Pr, Path(id): Path<i64>) -> R {
    offer_answer(app, pr, id, true).await
}

async fn offer_decline(State(app): A, axum::Extension(pr): Pr, Path(id): Path<i64>) -> R {
    offer_answer(app, pr, id, false).await
}

// ---- locks -------------------------------------------------------------------------------------------

/// A lock is addressed by its token: the person must be able to write where the locked file is (404 otherwise: the token is a secret
/// and a lock outside the person's folders does not exist for them).
fn lock_item_ok(
    sc: &crate::scope::Scope,
    st: &eri_files_core::Store,
    space: i64,
    token: &str,
) -> Result<(), ApiErr> {
    if sc.plain() {
        return Ok(());
    }
    let l = st
        .locks(space, None)
        .map_err(|e| from_core(e, st))?
        .into_iter()
        .find(|l| l.token == token)
        .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such lock"))?;
    let m = st
        .get_any(l.item)
        .map_err(|e| from_core(e, st))?
        .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such lock"))?;
    sc.item_ok(st, &m, true)
}

fn lock_json(
    l: &eri_files_core::members::Lock,
    store: &eri_files_core::Store,
    with_token: bool,
) -> Value {
    let uid = store.get(l.item).ok().flatten().map(|m| m.uid_string());
    let mut v = json!({"item": uid, "owner": l.owner, "since": l.ts, "expires": l.expires});
    if with_token {
        v["token"] = json!(l.token);
    }
    v
}

fn ttl_of(b: &Value) -> i64 {
    b["ttl_s"]
        .as_i64()
        .unwrap_or(eri_files_core::members::LOCK_DEFAULT_TTL)
}

async fn lock_take(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Json(b): Json<Value>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let sp = sc.sp.clone();
    let uid = b["item"]
        .as_str()
        .and_then(uid_of)
        .ok_or_else(|| err(StatusCode::BAD_REQUEST, "bad_request", "item is required"))?;
    let (st, owner, ttl) = (app.store.clone(), pr.subject.clone(), ttl_of(&b));
    let (out, store2) = blk(move || {
        let m = st
            .get_uid(&uid)
            .map_err(|e| from_core(e, &st))?
            .filter(|m| m.space == sp.id && !m.is_dir)
            .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such file"))?;
        sc.item_ok(&st, &m, true)?;
        let r = st
            .lock_take(sp.id, m.id, &owner, ttl)
            .map_err(|e| from_core(e, &st))?;
        Ok((r, st.clone()))
    })
    .await?;
    match out {
        LockOutcome::Taken(l) => {
            Ok((StatusCode::OK, Json(lock_json(&l, &store2, true))).into_response())
        }
        LockOutcome::Held(l) => Ok((
            StatusCode::CONFLICT,
            Json(
                json!({"error": {"code": "locked", "message": "somebody else holds this lock",
                "lock": lock_json(&l, &store2, false)}}),
            ),
        )
            .into_response()),
    }
}

async fn lock_refresh(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, token)): Path<(String, String)>,
    Json(b): Json<Value>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let sp = sc.sp.clone();
    let (st, ttl) = (app.store.clone(), ttl_of(&b));
    let l = blk(move || {
        lock_item_ok(&sc, &st, sp.id, &token)?;
        st.lock_refresh(sp.id, &token, ttl)
            .map_err(|e| from_core(e, &st))
            .map(|l| (l, st.clone()))
    })
    .await?;
    match l {
        (Some(l), st) => Ok(Json(lock_json(&l, &st, true)).into_response()),
        _ => Err(err(
            StatusCode::NOT_FOUND,
            "not_found",
            "no such lock (it may have expired)",
        )),
    }
}

async fn lock_release(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, token)): Path<(String, String)>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let sp = sc.sp.clone();
    let st = app.store.clone();
    // by token: whoever holds the token releases it. (There is no "owner force-clears a lock" route: a lock expires by itself.)
    let gone = blk(move || {
        lock_item_ok(&sc, &st, sp.id, &token)?;
        st.lock_release(sp.id, Some(&token), None)
            .map_err(|e| from_core(e, &st))
    })
    .await?;
    if gone {
        Ok(StatusCode::NO_CONTENT.into_response())
    } else {
        Err(err(StatusCode::NOT_FOUND, "not_found", "no such lock"))
    }
}

async fn locks_list(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Query(q): Query<HashMap<String, String>>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    let sp = sc.sp.clone();
    let item = q
        .get("item")
        .map(|u| uid_of(u).ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item")))
        .transpose()?;
    let st = app.store.clone();
    let v = blk(move || {
        let id = match item {
            Some(u) => Some(
                st.get_uid(&u)
                    .map_err(|e| from_core(e, &st))?
                    .filter(|m| m.space == sp.id)
                    .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item"))
                    .and_then(|m| sc.item_ok(&st, &m, false).map(|()| m))?
                    .id,
            ),
            None => None,
        };
        let mut ls = st.locks(sp.id, id).map_err(|e| from_core(e, &st))?;
        if !sc.plain() {
            // only the locks on what the person may see
            ls.retain(|l| sc.rights(&st, l.item).is_ok_and(|(read, _)| read));
        }
        // the token is a secret of the holder: never listed
        Ok(ls
            .iter()
            .map(|l| lock_json(l, &st, false))
            .collect::<Vec<_>>())
    })
    .await?;
    Ok(Json(json!({ "locks": v })).into_response())
}

// ---- revocation ----------------------------------------------------------------------------------------

async fn invalidate(State(app): A, axum::Extension(pr): Pr, Json(b): Json<Value>) -> R {
    if !pr.admin {
        return Err(err(StatusCode::FORBIDDEN, "forbidden", "admin only"));
    }
    // a session token's device (or one token by its jti) is denied until its tokens would have expired anyway: revocation without waiting
    // for `exp`. The ids are the ones in the claims; nothing here is a secret.
    if let Some(d) = b["device"].as_str().or_else(|| b["jti"].as_str()) {
        let kind = if b["device"].is_string() {
            "dev"
        } else {
            "jti"
        };
        if d.is_empty()
            || d.len() > 64
            || !d
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_')
        {
            return Err(err(
                StatusCode::BAD_REQUEST,
                "bad_request",
                "device or jti is a short id",
            ));
        }
        let until =
            eri_files_core::time::now_secs() + app.auth.session.max_ttl + crate::session::LEEWAY;
        app.auth
            .session
            .denylist
            .deny(&format!("{kind}:{d}"), until);
        eri_obs::tracing::info!(event = "session_denied", kind);
        return Ok(Json(json!({"denied": d, "until": until})).into_response());
    }
    let n = if b["all"].as_bool() == Some(true) {
        app.auth.invalidate(None)
    } else {
        let h = b["token_sha256"].as_str().unwrap_or("");
        if h.len() != 64 || !h.bytes().all(|c| c.is_ascii_hexdigit()) {
            return Err(err(
                StatusCode::BAD_REQUEST,
                "bad_request",
                "token_sha256 (64 hex) or all:true is required",
            ));
        }
        app.auth.invalidate(Some(h))
    };
    Ok(Json(json!({"dropped": n})).into_response())
}
