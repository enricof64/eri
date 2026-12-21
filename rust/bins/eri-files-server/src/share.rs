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
