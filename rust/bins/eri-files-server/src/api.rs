// SPDX-License-Identifier: MPL-2.0
//! The native JSON API, `/v1/files/...`. Same commit path as the WebDAV bridge; the revision a
//! client sends back (`base_content_rev`, `base_place_rev`, `If-Match`) is the one the journal and
//! the ETag carry. Errors are typed: `412 stale_revision` (with the current item), `409 name_exists`
//! / `cycle` / `parent_missing`, `410 resync`, `507 quota`.

use crate::App;
use crate::auth::Principal;
use crate::scope::{Scope, scope_for};
use axum::Json;
use axum::body::Body;
use axum::extract::{Path, Query, State};
use axum::http::{HeaderMap, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, patch, post};
use eri_files_core::model::{hex, parse_hex};
use eri_files_core::{Actor, Base, DirGuard, Error, Meta, OpCtx, OpLookup, Put, SpaceInfo, Store};
use futures_util::StreamExt;
use rusqlite::params;
use serde_json::{Value, json};
use std::collections::HashMap;
use std::sync::Arc;
use tokio::io::AsyncWriteExt;

type A = State<Arc<App>>;
type Pr = axum::Extension<Arc<Principal>>;

/// The journal actor of a request: `api`, or `filing:<person>` for a delegated filing session (SPEC §999.7), so a human move is
/// distinguishable from a filer move (correction detection and the loop guard depend on it).
fn actor_for(pr: &Principal) -> Actor {
    Actor(
        pr.filer
            .as_ref()
            .map_or_else(|| "api".to_owned(), crate::auth::Filer::actor),
    )
}

fn forbidden(why: &str) -> ApiErr {
    err(StatusCode::FORBIDDEN, "forbidden", why)
}
type Q = Query<HashMap<String, String>>;
type R = Result<Response, ApiErr>;

pub struct ApiErr(
    pub(crate) StatusCode,
    pub(crate) &'static str,
    pub(crate) String,
    pub(crate) Option<Value>,
);

impl IntoResponse for ApiErr {
    fn into_response(self) -> Response {
        let mut e = json!({"code": self.1, "message": self.2});
        if let Some(c) = self.3 {
            // a quota refusal carries its numbers beside the code; every other error carries the current item
            if self.1 == "quota" {
                if let (Some(o), Some(extra)) = (e.as_object_mut(), c.as_object()) {
                    o.extend(extra.clone());
                }
            } else {
                e["current"] = c;
            }
        }
        (self.0, Json(json!({ "error": e }))).into_response()
    }
}

pub(crate) fn err(s: StatusCode, code: &'static str, m: &str) -> ApiErr {
    ApiErr(s, code, m.to_owned(), None)
}

pub(crate) fn from_core(e: Error, store: &Store) -> ApiErr {
    match e {
        Error::NotFound => err(StatusCode::NOT_FOUND, "not_found", "not found"),
        Error::ParentMissing => err(
            StatusCode::CONFLICT,
            "parent_missing",
            "parent folder missing",
        ),
        Error::NameExists => err(
            StatusCode::CONFLICT,
            "name_exists",
            "a name with the same key exists in the folder",
        ),
        Error::ItemMismatch(cur) => ApiErr(
            StatusCode::CONFLICT,
            "item_mismatch",
            "another item is at that path than the one you expected (`expected_item`)".into(),
            cur.map(|m| item_json(store, &m, None)),
        ),
        Error::Cycle => err(
            StatusCode::CONFLICT,
            "cycle",
            "a folder cannot move into itself",
        ),
        Error::Stale(cur) => ApiErr(
            StatusCode::PRECONDITION_FAILED,
            "stale_revision",
            "the item changed since the revision you sent".into(),
            cur.map(|m| item_json(store, &m, None)),
        ),
        Error::SizeMismatch { .. } => err(
            StatusCode::BAD_REQUEST,
            "size_mismatch",
            "received bytes differ from the declared size",
        ),
        Error::HashMismatch => err(
            StatusCode::BAD_REQUEST,
            "hash_mismatch",
            "received bytes differ from the declared hash",
        ),
        Error::Quota {
            used,
            limit,
            incoming,
        } => ApiErr(
            StatusCode::INSUFFICIENT_STORAGE,
            "quota",
            "space quota exceeded".to_owned(),
            Some(json!({"used_bytes": used, "quota_bytes": limit, "incoming_bytes": incoming})),
        ),
        Error::NoSpace => err(
            StatusCode::INSUFFICIENT_STORAGE,
            "no_space",
            "the volume is full",
        ),
        Error::InvalidName => err(
            StatusCode::BAD_REQUEST,
            "invalid_name",
            "invalid name or path",
        ),
        Error::ExternalChange(p) => err(
            StatusCode::CONFLICT,
            "external_change",
            &format!(
                "`{p}` was changed outside ERI Files; nothing was written (see the anomaly report)"
            ),
        ),
        Error::OpIdReused => err(
            StatusCode::CONFLICT,
            "op_id_reused",
            "this operation id was already used for a different request",
        ),
        Error::DirRevRequired => err(
            StatusCode::PRECONDITION_REQUIRED,
            "dir_rev_required",
            "deleting a non-empty folder needs base_dir_rev (the folder revision you saw)",
        ),
        Error::Resync => err(
            StatusCode::GONE,
            "resync",
            "the cursor is too old or from another epoch: list the tree again",
        ),
        other => {
            eri_obs::tracing::error!(kind = "store", "request failed");
            let _ = other;
            err(
                StatusCode::INTERNAL_SERVER_ERROR,
                "internal",
                "internal error",
            )
        }
    }
}

/// The operation id of a mutation: a UUID chosen by the client, kept with the result so a retry
/// returns it instead of writing twice. `fingerprint` describes the request; the same id with
/// another fingerprint is a 409.
fn op_ctx(id: Option<&str>, fingerprint: String) -> Result<Option<OpCtx>, ApiErr> {
    let Some(id) = id else { return Ok(None) };
    let ok = id.len() == 36
        && id.bytes().enumerate().all(|(i, b)| {
            if [8, 13, 18, 23].contains(&i) {
                b == b'-'
            } else {
                b.is_ascii_hexdigit()
            }
        });
    if !ok {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "op_id must be a UUID",
        ));
    }
    Ok(Some(OpCtx {
        id: id.to_ascii_lowercase(),
        fingerprint,
    }))
}

macro_rules! blocking {
    ($app:expr, |$s:ident| $body:expr) => {{
        let $s = $app.store.clone();
        match tokio::task::spawn_blocking(move || $body).await {
            Ok(v) => v,
            Err(_) => {
                return Err(err(
                    StatusCode::INTERNAL_SERVER_ERROR,
                    "internal",
                    "internal error",
                ));
            }
        }
    }};
}

pub fn routes() -> axum::Router<Arc<App>> {
    axum::Router::new()
        .route("/v1/files/spaces", get(spaces))
        .route("/v1/files/stats", get(stats))
        .route("/v1/files/devices", get(devices_list).post(devices_new))
        .route("/v1/files/devices/{id}", delete(devices_revoke))
        .route("/v1/files/{space}/changes", get(changes))
        .route("/v1/files/{space}/items/{uid}", get(item_get))
        .route("/v1/files/{space}/lookup", post(lookup))
        .route("/v1/files/{space}/items/{uid}/content", get(item_content))
        .route("/v1/files/{space}/items/{uid}/versions", get(versions))
        .route("/v1/files/{space}/content", get(path_content).put(path_put))
        .route("/v1/files/{space}/ops", post(ops))
        .route("/v1/files/{space}/ops/{op_id}", get(op_lookup))
        .route("/v1/files/{space}/uploads", post(upload_open))
        .route(
            "/v1/files/{space}/uploads/{id}",
            patch(upload_patch).head(upload_head).delete(upload_abort),
        )
        .route("/v1/files/{space}/uploads/{id}/commit", post(upload_commit))
        .route(
            "/v1/files/{space}/versions/{vid}/content",
            get(version_content),
        )
        .route(
            "/v1/files/{space}/versions/{vid}/restore",
            post(version_restore),
        )
        .route("/v1/files/{space}/trash", get(trash).delete(trash_empty))
        .route("/v1/files/{space}/trash/{id}", delete(trash_purge))
        .route("/v1/files/{space}/trash/{id}/restore", post(trash_restore))
        .route("/v1/files/{space}/docs", get(docs))
        .route("/v1/files/{space}/docs/{uid}", patch(doc_patch))
        .route(
            "/v1/files/{space}/docs/{uid}/reprocess",
            post(doc_reprocess),
        )
        .route("/v1/files/{space}/deadlines", get(deadlines))
        .route("/v1/files/{space}/deadlines/{id}", patch(deadline_patch))
        .route("/v1/files/{space}/scan", post(scan))
        .route("/v1/files/{space}/reconcile", post(reconcile))
        .route("/v1/files/{space}/anomalies", get(anomalies))
        .route(
            "/v1/files/{space}/anomalies/{id}/accept",
            post(anomaly_accept),
        )
}

pub(crate) fn space_for(
    app: &App,
    pr: &Principal,
    name: &str,
    write: bool,
) -> Result<SpaceInfo, ApiErr> {
    let s = app
        .store
        .space(name)
        .filter(|s| pr.access(&app.store, s).read)
        .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such space"))?;
    if write && !pr.access(&app.store, &s).write {
        return Err(err(
            StatusCode::FORBIDDEN,
            "forbidden",
            "read-only access to this space",
        ));
    }
    Ok(s)
}

pub fn uid_of(s: &str) -> Option<[u8; 16]> {
    uuid_parse(s)
}

fn uuid_parse(s: &str) -> Option<[u8; 16]> {
    let h: String = s.chars().filter(|c| *c != '-').collect();
    let v = parse_hex(&h)?;
    <[u8; 16]>::try_from(v.as_slice()).ok()
}

pub(crate) fn rel_of(path: &str) -> Vec<String> {
    path.split('/')
        .filter(|c| !c.is_empty())
        .map(str::to_owned)
        .collect()
}

pub fn item_json(store: &Store, m: &Meta, parent_uid: Option<&str>) -> Value {
    let parent = parent_uid
        .map(str::to_owned)
        .or_else(|| store.get(m.parent).ok().flatten().map(|p| p.uid_string()));
    json!({
        "id": m.uid_string(), "name": m.name, "is_dir": m.is_dir, "size": m.size,
        "mtime": m.mtime_ns / 1_000_000_000, "content_rev": m.content_rev, "place_rev": m.place_rev,
        "etag": m.etag(), "hash": m.hash.as_deref().map(hex), "parent": parent,
        "index_policy": m.index_policy,
        // a folder's revision: what a recursive delete must be based on (`base_dir_rev`)
        "dir_rev": if m.is_dir { json!(m.dir_rev) } else { Value::Null },
    })
}

pub(crate) fn doc_json(store: &Store, item: i64) -> Option<Value> {
    store
        .read(|c| {
            use rusqlite::OptionalExtension;
            let d = c
                .query_row(
                    "SELECT doc_type,correspondent,title,doc_date,lang,amount,currency,status,confidence,duplicate_of,summary,source FROM doc WHERE item=?1",
                    [item],
                    |r| {
                        Ok(json!({"doc_type": r.get::<_, Option<String>>(0)?, "correspondent": r.get::<_, Option<String>>(1)?,
                            "title": r.get::<_, Option<String>>(2)?, "doc_date": r.get::<_, Option<String>>(3)?,
                            "lang": r.get::<_, Option<String>>(4)?, "amount": r.get::<_, Option<String>>(5)?,
                            "currency": r.get::<_, Option<String>>(6)?, "status": r.get::<_, String>(7)?,
                            "confidence": r.get::<_, Option<f64>>(8)?, "duplicate_of": r.get::<_, Option<i64>>(9)?,
                            "summary": r.get::<_, Option<String>>(10)?, "source": r.get::<_, String>(11)?}))
                    },
                )
                .optional()?;
            let Some(mut d) = d else { return Ok(None) };
            let mut st = c.prepare("SELECT tag FROM item_tag WHERE item=?1 ORDER BY tag")?;
            let tags: Vec<String> = st.query_map([item], |r| r.get(0))?.collect::<Result<_, _>>()?;
            d["tags"] = json!(tags);
            let mut st = c.prepare("SELECT id,due,kind,description,done FROM deadline WHERE item=?1 ORDER BY due")?;
            let dl: Vec<Value> = st
                .query_map([item], |r| Ok(json!({"id": r.get::<_, i64>(0)?, "due": r.get::<_, String>(1)?, "kind": r.get::<_, String>(2)?, "description": r.get::<_, String>(3)?, "done": r.get::<_, i64>(4)? != 0})))?
                .collect::<Result<_, _>>()?;
            d["deadlines"] = json!(dl);
            Ok(Some(d))
        })
        .ok()
        .flatten()
}

// ---- spaces, stats, devices ----------------------------------------------------------------

/// `?heads=1`: only what a poller needs (epoch, head, root, role). The usage sums (`SUM(size)` over every item and every version of the
/// space) are skipped: a client asking every few seconds must not scan the whole space each time.
async fn spaces(State(app): A, axum::Extension(pr): Pr, Query(q): Q) -> R {
    let heads_only = q.get("heads").is_some_and(|v| v == "1");
    let v = blocking!(app, |s| {
        let mut out = Vec::new();
        for sp in s.spaces() {
            if pr.filer.as_ref().is_some_and(|f| !f.in_space(&sp.name)) {
                continue; // a delegated session sees only the spaces it was narrowed to
            }
            let acc = pr.access(&s, &sp);
            let grants = if acc.read && acc.write {
                Vec::new()
            } else {
                s.grants_for(sp.id, &pr.readable, &pr.writable)
                    .unwrap_or_default()
            };
            let roots: Vec<Value> = s
                .top_roots(&grants)
                .unwrap_or_default()
                .iter()
                .map(|g| json!(uuid_str(&g.uid)))
                .collect();
            if !acc.read {
                // folders only: the owner and the folders, nothing about the space as a whole (no root, no sizes, no head)
                if !roots.is_empty() {
                    out.push(json!({"name": sp.name, "kind": sp.kind, "scope": sp.scope, "writable": false, "manage": false,
                        "role": "folder", "shared_roots": roots, "root": Value::Null}));
                }
                continue;
            }
            let head = s
                .changes(sp.id, sp.epoch, i64::MAX - 1, 1)
                .map(|(_, h)| h)
                .unwrap_or(0);
            if heads_only {
                out.push(json!({"name": sp.name, "kind": sp.kind, "scope": sp.scope, "writable": acc.write, "manage": acc.manage,
                    "role": if acc.manage { "owner" } else if acc.write { "write" } else { "read" },
                    "epoch": sp.epoch, "head": head, "root": uid_hex(&s, sp.root_item), "shared_roots": roots}));
                continue;
            }
            let used = s.usage(sp.id).unwrap_or(0);
            out.push(json!({"name": sp.name, "kind": sp.kind, "scope": sp.scope, "writable": acc.write, "manage": acc.manage,
                "role": if acc.manage { "owner" } else if acc.write { "write" } else { "read" },
                "quota_bytes": sp.quota_bytes, "used_bytes": used, "versions_bytes": s.versions_usage(sp.id).unwrap_or(0),
                "epoch": sp.epoch, "head": head, "root": uid_hex(&s, sp.root_item), "shared_roots": roots}));
        }
        out
    });
    // what the server offers beyond files (from the configuration only): the apps show "edit" for office files when `edit_office` is true
    Ok(Json(
        json!({ "spaces": v, "capabilities": {"edit_office": crate::wopi::edit_office(&app)} }),
    )
    .into_response())
}

fn uid_hex(s: &Store, id: i64) -> Option<String> {
    s.get(id).ok().flatten().map(|m| m.uid_string())
}

pub async fn metrics(State(app): A) -> String {
    let st = app.store.clone();
    let m = tokio::task::spawn_blocking(move || st.stats().unwrap_or_default())
        .await
        .unwrap_or_default();
    let mut out = String::new();
    let mut keys: Vec<_> = m.iter().collect();
    keys.sort();
    for (k, v) in keys {
        out.push_str(&format!("eri_files_{k} {v}\n"));
    }
    out.push_str(&format!(
        "eri_files_commits_total {}\n",
        app.store
            .counters
            .commits
            .load(std::sync::atomic::Ordering::Relaxed)
    ));
    out.push_str(&format!(
        "eri_files_uptime_seconds {}\n",
        app.started.elapsed().as_secs()
    ));
    out
}

async fn stats(State(app): A, axum::Extension(pr): Pr) -> R {
    if !pr.admin {
        return Err(err(StatusCode::FORBIDDEN, "forbidden", "admin only"));
    }
    let v = blocking!(
        app,
        |s| json!({"stats": s.stats().unwrap_or_default(), "jobs": s.job_counts().unwrap_or_default()})
    );
    Ok(Json(v).into_response())
}

/// The scope string of a new credential (`alice` or `alice+family`), checked against who asks. The owner of the credential is its FIRST
/// scope, and a person who is not the installation's owner can only mint for themselves: every scope must be one they can write, the
/// first must be their own, `all` is the owner's alone, and a read-only credential never carries `all`. Returns (scope, owner).
fn credential_scope(pr: &Principal, raw: &str, readonly: bool) -> Result<(String, String), ApiErr> {
    let bad = |m: &'static str| err(StatusCode::BAD_REQUEST, "bad_request", m);
    let mut scopes: Vec<String> = Vec::new();
    for x in raw.split('+') {
        let x = x.trim().to_lowercase();
        let ok = !x.is_empty()
            && x.len() <= 64
            && x.bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || b"-_.".contains(&c));
        if !ok {
            return Err(bad("a scope is lower-case letters, digits, - _ ."));
        }
        if !scopes.contains(&x) {
            scopes.push(x);
        }
    }
    if scopes.is_empty() || scopes.len() > 8 {
        return Err(bad("one to eight scopes"));
    }
    let forbidden = |m: &'static str| err(StatusCode::FORBIDDEN, "forbidden", m);
    if scopes
        .iter()
        .any(|x| x == crate::auth::PROJECTS_SERVICE_SCOPE)
    {
        return Err(forbidden(
            "that scope is a service credential, minted on the host only",
        ));
    }
    if scopes.iter().any(|x| x == "all") && (!pr.admin || readonly) {
        return Err(forbidden(
            "the owner scope is for the owner, and never read-only",
        ));
    }
    if !scopes.iter().all(|x| pr.can_write(x)) {
        return Err(forbidden("only scopes you can write"));
    }
    if !pr.admin && scopes[0] != pr.subject {
        return Err(forbidden("a device or an invitation is for yourself"));
    }
    Ok((scopes.join("+"), scopes[0].clone()))
}

fn clean_name(v: &Value) -> Option<String> {
    let n = v.as_str().unwrap_or("").trim();
    (n.chars().count() <= 80 && !n.chars().any(char::is_control)).then(|| n.to_owned())
}

fn no_store(mut r: Response) -> Response {
    r.headers_mut().insert(
        header::CACHE_CONTROL,
        header::HeaderValue::from_static("no-store"),
    );
    r
}

/// Devices of the caller; the installation's owner sees them all. A person never sees another person's devices, even when both can
/// read a shared scope.
async fn devices_list(State(app): A, axum::Extension(pr): Pr) -> R {
    let v = blocking!(app, |s| s.device_list().unwrap_or_default());
    let out: Vec<Value> = v
        .into_iter()
        .filter(|d| pr.admin || d.owner == pr.subject)
        .map(|d| json!({"id": d.id, "name": d.name, "scope": d.scope, "owner": d.owner, "readonly": d.readonly, "created": d.created, "last_used": d.last_used, "expires": d.expires, "revoked": d.revoked}))
        .collect();
    Ok(Json(json!({ "devices": out })).into_response())
}

/// A device token is shown once.
async fn devices_new(State(app): A, axum::Extension(pr): Pr, Json(b): Json<Value>) -> R {
    // a short-lived session must not turn itself into a credential that outlives it: minting a device needs an explicit step-up claim
    if pr.devices_blocked {
        return Err(err(
            StatusCode::FORBIDDEN,
            "forbidden",
            "this session may not create a device (it needs a step-up)",
        ));
    }
    let Some(name) = clean_name(&b["name"]).filter(|n| !n.is_empty()) else {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "a name is required",
        ));
    };
    let readonly = b["readonly"].as_bool().unwrap_or(false);
    let (scope, owner) = credential_scope(&pr, b["scope"].as_str().unwrap_or(""), readonly)?;
    let tok = crate::auth::new_token()
        .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "no entropy"))?;
    let (t2, ow2) = (tok.clone(), owner.clone());
    let id = blocking!(app, |s| s
        .add_device_for(&name, &scope, &t2, &ow2, readonly)
        .map_err(|e| from_core(e, &s)))?;
    eri_obs::tracing::info!(event = "device_added", id, owner = %owner, by = %pr.subject);
    Ok(no_store(
        (
            StatusCode::CREATED,
            Json(json!({"id": id, "token": tok, "note": "shown once"})),
        )
            .into_response(),
    ))
}

async fn devices_revoke(State(app): A, axum::Extension(pr): Pr, Path(id): Path<i64>) -> R {
    let who = pr.clone();
    let ok = blocking!(app, |s| {
        let mine = s
            .device_list()
            .unwrap_or_default()
            .into_iter()
            .any(|d| d.id == id && (who.admin || d.owner == who.subject));
        mine && s.revoke_device(id).unwrap_or(false)
    });
    if ok {
        eri_obs::tracing::info!(event = "device_revoked", id, by = %pr.subject);
        Ok(StatusCode::NO_CONTENT.into_response())
    } else {
        Err(err(StatusCode::NOT_FOUND, "not_found", "no such device"))
    }
}

// ---- reading -------------------------------------------------------------------------------

async fn changes(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Query(q): Q,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    if sc.folder_only() {
        return changes_scoped(&app, &sc, &q).await;
    }
    let sp = sc.sp;
    // cursor = "<epoch>.<seq>"; none = from the start of this epoch
    let (epoch, seq) = match q.get("cursor") {
        Some(c) => {
            let (e, s) = c.split_once('.').ok_or_else(|| {
                err(
                    StatusCode::BAD_REQUEST,
                    "bad_cursor",
                    "cursor must be <epoch>.<seq>",
                )
            })?;
            (
                e.parse::<i64>().unwrap_or(-1),
                s.parse::<i64>().unwrap_or(0),
            )
        }
        None => (sp.epoch, 0),
    };
    let limit = q
        .get("limit")
        .and_then(|l| l.parse::<usize>().ok())
        .unwrap_or(500)
        .min(2000);
    let r: Result<Result<_, ApiErr>, i64> =
        blocking!(app, |s| match s.changes(sp.id, epoch, seq, limit) {
            Err(Error::Resync) => Err(s.journal_head(sp.id).unwrap_or(0)),
            other => Ok(other.map_err(|e| from_core(e, &s))),
        });
    let (rows, head) = match r {
        Ok(v) => v?,
        // 410: the body names where to resume after listing the tree (read before the listing)
        Err(head) => {
            return Ok((
                StatusCode::GONE,
                Json(json!({"error": {"code": "resync",
                    "message": "the cursor is too old or from another epoch: list the tree again"},
                    "epoch": sp.epoch, "head": head, "cursor": format!("{}.{}", sp.epoch, head)})),
            )
                .into_response());
        }
    };
    let last = rows.last().map_or(seq, |c| c.seq);
    let items: Vec<Value> = rows
        .iter()
        .map(|c| {
            json!({"seq": c.seq, "op": c.op, "id": uuid_str(&c.item), "is_dir": c.is_dir, "parent": c.parent.as_ref().map(uuid_str),
                "name": c.name, "content_rev": c.content_rev, "place_rev": c.place_rev, "size": c.size,
                "hash": c.hash.as_deref().map(hex), "ts": c.ts, "actor": c.actor})
        })
        .collect();
    Ok(Json(json!({"epoch": sp.epoch, "cursor": format!("{}.{}", sp.epoch, last), "head": head, "more": last < head, "changes": items})).into_response())
}

/// The feed of somebody who sees only some folders of the space. The cursor is SEALED (no sequence number of the space leaves the
/// server), a page carries no `seq` and no `head`, and a start without a cursor is a 410: the person lists the folder first and
/// resumes from the cursor of that answer, never from the beginning of the journal.
async fn changes_scoped(app: &Arc<App>, sc: &Scope, q: &HashMap<String, String>) -> R {
    let limit = q
        .get("limit")
        .and_then(|l| l.parse::<usize>().ok())
        .unwrap_or(500)
        .clamp(1, 2000);
    let (sc2, cur) = (sc.clone(), q.get("cursor").cloned());
    let r = blocking!(app, |s| {
        let stamp = sc2.stamp();
        let resync = |s: &Store| -> Value {
            let head = s.journal_head(sc2.sp.id).unwrap_or(0);
            let tok = s
                .seal_cursor(sc2.sp.id, sc2.sp.epoch, head, stamp)
                .unwrap_or_default();
            json!({"error": {"code": "resync",
                "message": "the cursor is missing, too old or no longer valid: list the folder again"}, "cursor": tok})
        };
        let Some(c) = cur else {
            return Ok(Err(resync(&s)));
        };
        let Some((epoch, seq)) = s.open_cursor(&c, sc2.sp.id, stamp) else {
            return Ok(Err(resync(&s)));
        };
        match s.changes_scoped(sc2.sp.id, epoch, seq, limit, &sc2.root_ids()) {
            Err(Error::Resync) => Ok(Err(resync(&s))),
            Err(e) => Err(sc2.err(e, &s)),
            Ok(f) => {
                let items: Vec<Value> = f
                    .rows
                    .iter()
                    .map(|c| {
                        json!({"op": c.op, "id": uuid_str(&c.item), "is_dir": c.is_dir, "parent": c.parent.as_ref().map(uuid_str),
                            "name": c.name, "content_rev": c.content_rev, "place_rev": c.place_rev, "size": c.size,
                            "hash": c.hash.as_deref().map(hex), "ts": c.ts, "actor": c.actor})
                    })
                    .collect();
                let cursor = s
                    .seal_cursor(sc2.sp.id, sc2.sp.epoch, f.next, stamp)
                    .map_err(|e| sc2.err(e, &s))?;
                Ok(Ok(
                    json!({"cursor": cursor, "more": f.more, "changes": items}),
                ))
            }
        }
    });
    match r? {
        Ok(v) => Ok(Json(v).into_response()),
        Err(body) => Ok((StatusCode::GONE, Json(body)).into_response()),
    }
}

pub(crate) fn uuid_str(u: &[u8; 16]) -> String {
    let h = hex(u);
    format!(
        "{}-{}-{}-{}-{}",
        &h[0..8],
        &h[8..12],
        &h[12..16],
        &h[16..20],
        &h[20..32]
    )
}

async fn item_get(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid)): Path<(String, String)>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    let u = uid_of(&uid).ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item"))?;
    let v = blocking!(app, |s| {
        let m = s
            .get_uid(&u)
            .map_err(|e| from_core(e, &s))?
            .filter(|m| m.space == sc.sp.id)
            .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item"))?;
        sc.item_ok(&s, &m, false)?;
        let mut j = sc.out(&s, &m);
        // the place's policy as it applies NOW, inherited from the folders above (`index_policy` is only the item's own): what a caller
        // such as the filer needs to know before it moves the file
        j["nobrain"] = json!(s.is_nobrain(&m).unwrap_or(true));
        let (path, root) = sc.path_of(&s, &m);
        j["path"] = json!(path);
        if let Some(r) = root {
            j["root"] = json!(r);
        }
        j["doc"] = doc_json(&s, m.id).unwrap_or(Value::Null);
        if sc.folder_only() && j["doc"].is_object() {
            // another item's internal id: not for somebody who sees one folder
            j["doc"]["duplicate_of"] = Value::Null;
        }
        j["versions"] = json!(s.versions(m.id).map(|v| v.len()).unwrap_or(0));
        // advisory only (spec 992.16): who has it open, never a reason to refuse a write
        j["locked_by"] = s.lock_on(m.id).ok().flatten().map_or(
            Value::Null,
            |l| json!({"owner": l.owner, "expires": l.expires}),
        );
        Ok::<_, ApiErr>(j)
    })?;
    Ok(Json(v).into_response())
}

/// Most ids one `lookup` answers.
const LOOKUP_MAX: usize = 500;

/// `POST /v1/files/{space}/lookup` `{"ids": [...]}`: the current state of many items in one request (a sync client that read the journal
/// needs each changed item as it is NOW, and one `GET /items/{id}` per change is a round trip each). Answers `items` (the same JSON as a
/// listing, in the order asked) and `missing`: ids that are unknown, in another space, deleted or not visible to the caller, without
/// saying which (a folder-only person learns nothing about the rest of the space).
async fn lookup(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Json(b): Json<Value>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    let ids: Vec<String> = b["ids"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|v| v.as_str().map(str::to_owned))
                .collect()
        })
        .unwrap_or_default();
    if ids.is_empty() || ids.len() > LOOKUP_MAX {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "ids: 1 to 500 item ids",
        ));
    }
    let v = blocking!(app, |s| {
        let (mut items, mut missing) = (Vec::new(), Vec::new());
        for id in &ids {
            let found = uid_of(id)
                .and_then(|u| s.get_uid(&u).ok().flatten())
                .filter(|m| m.space == sc.sp.id && sc.item_ok(&s, m, false).is_ok());
            match found {
                Some(m) => items.push(sc.out(&s, &m)),
                None => missing.push(json!(id)),
            }
        }
        json!({ "items": items, "missing": missing })
    });
    Ok(Json(v).into_response())
}

async fn versions(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid)): Path<(String, String)>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    let u = uid_of(&uid).ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item"))?;
    let v = blocking!(app, |s| {
        let m = s
            .get_uid(&u)
            .map_err(|e| from_core(e, &s))?
            .filter(|m| m.space == sc.sp.id)
            .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item"))?;
        sc.item_ok(&s, &m, false)?;
        let rows = s.versions(m.id).map_err(|e| from_core(e, &s))?;
        // the recorded BLAKE3 of each version, so a client can check what `.../versions/{vid}/content` returned
        Ok::<_, ApiErr>(
            rows.into_iter()
                .map(|(id, rev, size, ts)| {
                    let hash = s
                        .version_row(sc.sp.id, id)
                        .ok()
                        .flatten()
                        .and_then(|r| r.hash)
                        .map(|h| hex(&h));
                    json!({"id": id, "rev": rev, "size": size, "ts": ts, "hash": hash})
                })
                .collect::<Vec<Value>>(),
        )
    })?;
    Ok(Json(json!({ "versions": v })).into_response())
}

/// `GET /v1/files/{space}/versions/{vid}/content`: the bytes of one kept version (a file's earlier content), with `Range` like the
/// current-content routes. Needs read on the item the version belongs to; a version of another space, of an item the person cannot
/// see, of a deleted item, or one that retention or a purge removed is 404 (the three cases look the same). The ETag is
/// `"{rev}-{hash16}"`, the value the item had while this content was current, and the recorded BLAKE3 is in the `X-Content-Hash` header.
async fn version_content(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, vid)): Path<(String, i64)>,
    headers: HeaderMap,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    let no = || err(StatusCode::NOT_FOUND, "not_found", "no such version");
    let (root, path, row, name) = blocking!(app, |s| {
        let row = s
            .version_row(sc.sp.id, vid)
            .map_err(|e| from_core(e, &s))?
            .ok_or_else(no)?;
        let m = s
            .get(row.item)
            .map_err(|e| from_core(e, &s))?
            .filter(|m| m.space == sc.sp.id && !m.is_dir)
            .ok_or_else(no)?;
        // the same 404 whether the item is hidden from the person or the version does not exist
        sc.item_ok(&s, &m, false).map_err(|_| no())?;
        let vroot = s.meta_dir(&sc.sp.volume).ok_or_else(no)?.join("versions");
        let p = vroot.join(&row.rel);
        Ok::<_, ApiErr>((vroot, p, row, m.name))
    })?;
    let etag = match &row.hash {
        Some(h) => format!("{}-{}", row.rev, hex(&h[..h.len().min(8)])),
        None => format!("{}-v{vid}", row.rev),
    };
    let mut resp = serve_file(root, path, row.size, &etag, &headers, &name).await?;
    if let Some(h) = &row.hash
        && let Ok(v) = header::HeaderValue::from_str(&hex(h))
    {
        resp.headers_mut().insert("X-Content-Hash", v);
    }
    Ok(resp)
}

/// Serve a file with `Range` support (one range), as a stream.
pub(crate) async fn serve_file(
    root: std::path::PathBuf,
    path: std::path::PathBuf,
    size: u64,
    etag: &str,
    headers: &HeaderMap,
    name: &str,
) -> R {
    let (start, end) = match headers
        .get(header::RANGE)
        .and_then(|v| v.to_str().ok())
        .and_then(|r| r.strip_prefix("bytes="))
    {
        Some(r) => {
            let (a, b) = r.split_once('-').unwrap_or((r, ""));
            let (a, b) = (a.trim(), b.trim());
            if a.is_empty() {
                let n: u64 = b
                    .parse()
                    .map_err(|_| err(StatusCode::RANGE_NOT_SATISFIABLE, "range", "bad range"))?;
                (size.saturating_sub(n), size.saturating_sub(1))
            } else {
                let s: u64 = a
                    .parse()
                    .map_err(|_| err(StatusCode::RANGE_NOT_SATISFIABLE, "range", "bad range"))?;
                let e = if b.is_empty() {
                    size.saturating_sub(1)
                } else {
                    b.parse::<u64>().unwrap_or(0).min(size.saturating_sub(1))
                };
                (s, e)
            }
        }
        None => (0, size.saturating_sub(1)),
    };
    let partial = headers.contains_key(header::RANGE);
    if size > 0 && start > end {
        return Err(err(
            StatusCode::RANGE_NOT_SATISFIABLE,
            "range",
            "unsatisfiable range",
        ));
    }
    // opened component by component without following a link: a file swapped for a symlink is "missing", never served
    let mut f = tokio::fs::File::from_std(
        tokio::task::spawn_blocking(move || eri_files_core::fsops::open_under(&root, &path))
            .await
            .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "open"))?
            .map_err(|_| err(StatusCode::NOT_FOUND, "not_found", "content missing"))?,
    );
    use tokio::io::{AsyncReadExt, AsyncSeekExt};
    f.seek(std::io::SeekFrom::Start(start))
        .await
        .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "seek"))?;
    let len = if size == 0 { 0 } else { end - start + 1 };
    let body = Body::from_stream(tokio_util_stream(f.take(len)));
    let mut b = Response::builder()
        .status(if partial {
            StatusCode::PARTIAL_CONTENT
        } else {
            StatusCode::OK
        })
        .header(header::CONTENT_LENGTH, len)
        .header(header::ACCEPT_RANGES, "bytes")
        .header(header::ETAG, format!("\"{etag}\""))
        .header(header::CONTENT_TYPE, "application/octet-stream")
        .header(
            header::CONTENT_DISPOSITION,
            format!(
                "attachment; filename*=UTF-8''{}",
                percent_encoding::utf8_percent_encode(name, percent_encoding::NON_ALPHANUMERIC)
            ),
        )
        .header("X-Content-Type-Options", "nosniff");
    if partial {
        b = b.header(header::CONTENT_RANGE, format!("bytes {start}-{end}/{size}"));
    }
    b.body(body)
        .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "response"))
}

fn tokio_util_stream<R: tokio::io::AsyncRead + Unpin + Send + 'static>(
    r: R,
) -> impl futures_util::Stream<Item = std::io::Result<bytes::Bytes>> + Send {
    futures_util::stream::unfold(r, |mut r| async move {
        use tokio::io::AsyncReadExt;
        let mut buf = vec![0_u8; 64 * 1024];
        match r.read(&mut buf).await {
            Ok(0) => None,
            Ok(n) => {
                buf.truncate(n);
                Some((Ok(bytes::Bytes::from(buf)), r))
            }
            Err(e) => Some((Err(e), r)),
        }
    })
}

async fn item_content(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid)): Path<(String, String)>,
    headers: HeaderMap,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    let u = uid_of(&uid).ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item"))?;
    let root = sc.sp.root.clone();
    let (path, m) = blocking!(app, |s| {
        let m = s
            .get_uid(&u)
            .map_err(|e| from_core(e, &s))?
            .filter(|m| m.space == sc.sp.id && !m.is_dir)
            .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such file"))?;
        sc.item_ok(&s, &m, false)?;
        let rel = s.path_of(m.id).map_err(|e| from_core(e, &s))?;
        let p = s
            .phys(&sc.sp, &rel)
            .ok_or_else(|| err(StatusCode::BAD_REQUEST, "invalid_name", "bad path"))?;
        Ok::<_, ApiErr>((p, m))
    })?;
    serve_file(root, path, m.size, &m.etag(), &headers, &m.name).await
}

async fn path_content(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Query(q): Q,
    headers: HeaderMap,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    let rel = sc.abs(
        &app.store,
        q.get("root").map(String::as_str),
        rel_of(q.get("path").map_or("", String::as_str)),
    )?;
    let root = sc.sp.root.clone();
    let (path, m) = blocking!(app, |s| {
        let m = s
            .lookup(sc.sp.id, &rel)
            .map_err(|e| from_core(e, &s))?
            .filter(|m| !m.is_dir)
            .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such file"))?;
        sc.item_ok(&s, &m, false)?;
        let p = s
            .phys(&sc.sp, &rel)
            .ok_or_else(|| err(StatusCode::BAD_REQUEST, "invalid_name", "bad path"))?;
        Ok::<_, ApiErr>((p, m))
    })?;
    serve_file(root, path, m.size, &m.etag(), &headers, &m.name).await
}

// ---- writing -------------------------------------------------------------------------------

fn base_from(headers: &HeaderMap) -> Base {
    let h = |n: &str| {
        headers
            .get(n)
            .and_then(|v| v.to_str().ok())
            .map(str::to_owned)
    };
    if let Some(m) = h("if-match") {
        return Base::IfMatch(m);
    }
    if h("if-none-match").as_deref() == Some("*") {
        return Base::IfNoneMatch;
    }
    let n = |k: &str| h(k).and_then(|v| v.parse::<i64>().ok());
    if n("x-base-content-rev").is_some() || n("x-base-place-rev").is_some() {
        return Base::Revs {
            content: n("x-base-content-rev"),
            place: n("x-base-place-rev"),
            item: None,
        };
    }
    Base::Any
}

/// Stream a request body into `.eri/tmp`, hashing is done by the commit. Aborted = nothing left.
pub(crate) async fn stage_body(
    app: &App,
    sp: &SpaceInfo,
    body: Body,
    max: u64,
    headroom: u64,
) -> Result<std::path::PathBuf, ApiErr> {
    let st = app.store.clone();
    let sp2 = sp.clone();
    let staged = tokio::task::spawn_blocking(move || st.stage_path(&sp2))
        .await
        .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "stage"))?;
    let mut f = tokio::fs::File::create(&staged)
        .await
        .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "stage"))?;
    let mut n = 0_u64;
    let mut s = body.into_data_stream();
    let mut fail: Option<ApiErr> = None;
    while let Some(chunk) = s.next().await {
        match chunk {
            Ok(c) => {
                n += c.len() as u64;
                if n > max {
                    fail = Some(err(
                        StatusCode::PAYLOAD_TOO_LARGE,
                        "too_large",
                        "upload too large",
                    ));
                    break;
                }
                if n > headroom {
                    fail = Some(err(
                        StatusCode::INSUFFICIENT_STORAGE,
                        "quota",
                        "not enough quota or free space for this upload",
                    ));
                    break;
                }
                if f.write_all(&c).await.is_err() {
                    fail = Some(err(
                        StatusCode::INSUFFICIENT_STORAGE,
                        "no_space",
                        "write failed",
                    ));
                    break;
                }
            }
            Err(_) => {
                fail = Some(err(
                    StatusCode::BAD_REQUEST,
                    "aborted",
                    "upload interrupted",
                ));
                break;
            }
        }
    }
    if fail.is_none() && f.sync_all().await.is_err() {
        fail = Some(err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "sync"));
    }
    drop(f);
    if let Some(e) = fail {
        let _ = tokio::fs::remove_file(&staged).await;
        return Err(e);
    }
    Ok(staged)
}

async fn path_put(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Query(q): Q,
    headers: HeaderMap,
    body: Body,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let given = rel_of(q.get("path").map_or("", String::as_str));
    if sc.folder_only() && given.is_empty() {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "path is required",
        ));
    }
    let rel = sc.abs(&app.store, q.get("root").map(String::as_str), given)?;
    // a write lands in a folder the person may write to, or it is refused before a single byte is read
    sc.path_ok(&app.store, &rel, true)?;
    sc.reserved_ok(&rel)?;
    let sp = sc.sp.clone();
    let declared = headers
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u64>().ok());
    let want_hash = headers
        .get("x-content-blake3")
        .and_then(|v| v.to_str().ok())
        .and_then(parse_hex);
    let base = base_from(&headers);
    if pr.filer.is_some() && !matches!(base, Base::IfNoneMatch) {
        return Err(forbidden(
            "a delegated session only creates: send If-None-Match: *",
        )); // never overwrites
    }
    let op = op_ctx(
        headers.get("x-op-id").and_then(|v| v.to_str().ok()),
        format!(
            "put|{}|{}|{}",
            rel.join("/"),
            declared.map_or(String::new(), |n| n.to_string()),
            want_hash.as_deref().map(hex).unwrap_or_default()
        ),
    )?;
    // quota and free space (less what open resumable uploads have promised) are checked before a single byte is read; a body of
    // unknown length is then cut off at the headroom that is left, mid-stream, not only at the commit
    let (st, sp2, rel2) = (app.store.clone(), sp.clone(), rel.clone());
    let headroom = tokio::task::spawn_blocking(move || -> eri_files_core::Result<u64> {
        let (ps, pv) = crate::uploads::pending(&st, &sp2, None);
        if let Some(n) = declared {
            st.quota_check_reserved(&sp2, 0, n, ps, pv)?;
        }
        let replacing = st
            .lookup(sp2.id, &rel2)?
            .filter(|m| !m.is_dir)
            .map_or(0, |m| m.size);
        st.upload_headroom(&sp2, replacing, ps, pv)
    })
    .await
    .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "quota"))?
    .map_err(|e| sc.scrub(from_core(e, &app.store), &app.store))?;
    let staged = stage_body(&app, &sp, body, app.cfg.max_upload, headroom).await?;
    let actor = actor_for(&pr);
    let m = blocking!(app, |s| {
        let a = actor;
        let mut o = Put::new(&base, &a);
        o.expected_size = declared;
        o.expected_hash = want_hash.as_deref();
        o.op = op.as_ref();
        s.commit_put(&sp, &rel, &staged, &o)
            .map_err(|e| sc.err(e, &s))
            .map(|m| sc.out(&s, &m))
    })?;
    Ok((StatusCode::OK, Json(m)).into_response())
}

/// A delegated `move` stays on one side of every boundary that decides who or what reads the file: the same `.nobrain` state (inherited
/// from the folders above, either direction) and the same folder-grant audience. The marker file itself is never its to move.
/// A path that does not resolve is left to the commit, which says why.
fn delegated_move_ok(
    s: &eri_files_core::Store,
    sp: &eri_files_core::SpaceInfo,
    from: &[String],
    to: &[String],
) -> Result<(), ApiErr> {
    let no = || {
        forbidden(
            "a delegated move stays inside the same `.nobrain` and sharing boundary: the person decides that",
        )
    };
    let Some(src) = s.lookup(sp.id, from).ok().flatten() else {
        return Ok(());
    };
    if src.name.eq_ignore_ascii_case(".nobrain") {
        return Err(no());
    }
    let dest_dir = match to.split_last() {
        Some((_, head)) if !head.is_empty() => s.lookup(sp.id, head).ok().flatten(),
        _ => s.get(sp.root_item).ok().flatten(),
    };
    let (Some(dest), Some(src_dir)) = (dest_dir, s.get(src.parent).ok().flatten()) else {
        return Ok(());
    };
    if !dest.is_dir {
        return Ok(());
    }
    let nb = |m: &eri_files_core::Meta| s.is_nobrain(m).map_err(|_| no());
    if nb(&src_dir)? != nb(&dest)? {
        return Err(no());
    }
    let aud = |m: &eri_files_core::Meta| s.audience_of(m.id).map_err(|_| no());
    if aud(&src_dir)? != aud(&dest)? {
        return Err(no());
    }
    Ok(())
}

/// What one entry of `ops` may do for a delegated session (SPEC §999.7): `mkdir` and `move` as granted, never a replacing move; a
/// `delete` or a trash `restore` only of what the session itself created (and last wrote), or (the source of a verified cross-space copy) of an item
/// whose identical copy, made by this session, exists in another space it may use. Anything else is a 403.
fn delegated_op_ok(
    s: &eri_files_core::Store,
    sp: &eri_files_core::SpaceInfo,
    f: &crate::auth::Filer,
    op: &str,
    o: &Value,
) -> Result<(), ApiErr> {
    let mine = Some(f.actor());
    match op {
        "mkdir" if f.may("mkdir") => Ok(()),
        "move" if f.may("move") && o["replace"].as_bool() != Some(true) => Ok(()),
        "restore" if f.may("trash_own") => {
            let id = o["trash_id"].as_i64().unwrap_or(-1);
            if s.last_actor_of_trash(sp.id, id).ok().flatten() == mine {
                Ok(())
            } else {
                Err(forbidden(
                    "a delegated session restores only what it deleted itself",
                ))
            }
        }
        "delete" if f.may("trash_own") => {
            let uid = o["expected_item"]
                .as_str()
                .and_then(uid_of)
                .ok_or_else(|| {
                    forbidden("a delegated delete names the item it expects (expected_item)")
                })?;
            // «its own»: the session CREATED the item and the newest act on it is its own (a file it merely moved is not its to delete)
            if s.last_actor_of_uid(sp.id, &uid).ok().flatten() == mine
                && s.creator_of_uid(sp.id, &uid).ok().flatten() == mine
            {
                return Ok(());
            }
            // the source of a cross-space copy: an identical item written by this session must exist in another allowed space
            let proof = &o["copy_verified"];
            let (Some(other), Some(copy_uid)) = (
                proof["space"].as_str(),
                proof["item"].as_str().and_then(uid_of),
            ) else {
                return Err(forbidden(
                    "a delegated session deletes only what it wrote itself, or a verified copy's source",
                ));
            };
            let osp = s
                .space(other)
                .filter(|x| x.id != sp.id && f.in_space(&x.name));
            let (src, dst) = (
                s.get_uid(&uid).ok().flatten(),
                s.get_uid(&copy_uid).ok().flatten(),
            );
            match (osp, src, dst) {
                (Some(osp), Some(src), Some(dst))
                    if dst.space == osp.id
                        && !src.is_dir
                        && src.hash.is_some()
                        && src.hash == dst.hash
                        && src.size == dst.size
                        && s.last_actor_of_uid(osp.id, &copy_uid).ok().flatten() == mine =>
                {
                    Ok(())
                }
                _ => Err(forbidden(
                    "the copy that justifies this delete was not found or does not match",
                )),
            }
        }
        _ => Err(forbidden(
            "this delegated session may not do that operation",
        )),
    }
}

async fn ops(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Json(b): Json<Value>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let sp = sc.sp.clone();
    let list = b["ops"].as_array().cloned().unwrap_or_default();
    if list.is_empty() || list.len() > 200 {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "ops: 1 to 200 operations",
        ));
    }
    let (actor, filer) = (actor_for(&pr), pr.filer.clone());
    let out = blocking!(app, |s| {
        let a = actor;
        let mut results = Vec::new();
        for o in &list {
            let op = o["op"].as_str().unwrap_or("");
            if let Some(f) = &filer
                && let Err(e) = delegated_op_ok(&s, &sp, f, op, o)
            {
                results.push(json!({"ok": false, "status": e.0.as_u16(), "error": {"code": e.1, "message": e.2}}));
                continue;
            }
            // paths of a person who sees one folder are relative to a granted folder, named by `root` (per operation or per batch)
            let root = o["root"].as_str().or(b["root"].as_str());
            let prep = (|| -> Result<(Vec<String>, Vec<String>), ApiErr> {
                let path = |k: &str| -> Result<Vec<String>, ApiErr> {
                    let given = rel_of(o[k].as_str().unwrap_or(""));
                    if sc.folder_only() && given.is_empty() {
                        return Err(err(
                            StatusCode::BAD_REQUEST,
                            "bad_request",
                            "a path is required",
                        ));
                    }
                    sc.abs(&s, root, given)
                };
                let (p1, p2) = match op {
                    "mkdir" | "delete" => (path("path")?, Vec::new()),
                    "move" => (path("from")?, path("to")?),
                    _ => (Vec::new(), Vec::new()),
                };
                if matches!(op, "mkdir" | "delete" | "move") {
                    sc.reserved_ok(&p1)?;
                    sc.reserved_ok(&p2)?;
                }
                if !sc.plain() {
                    match op {
                        "mkdir" => sc.path_ok(&s, &p1, true)?,
                        "delete" => sc.entry_ok(&s, &p1)?,
                        "move" => {
                            sc.entry_ok(&s, &p1)?;
                            sc.path_ok(&s, &p2, true)?;
                        }
                        "restore" => sc.restore_ok(&s, o["trash_id"].as_i64().unwrap_or(-1))?,
                        _ => {}
                    }
                }
                Ok((p1, p2))
            })();
            let (p1, p2) = match prep {
                Ok(v) => v,
                Err(e) => {
                    results.push(json!({"ok": false, "status": e.0.as_u16(), "error": {"code": e.1, "message": e.2}}));
                    continue;
                }
            };
            // the To sort folder is a system folder (docs/dev/eri-files-sort.md): it can be renamed or moved, never deleted
            if op == "delete"
                && s.lookup(sp.id, &p1)
                    .ok()
                    .flatten()
                    .is_some_and(|m| crate::sort::is_bound_inbox(&s, &m))
            {
                results.push(json!({"ok": false, "status": 409, "error": {"code": "system_folder", "message": "the To sort folder cannot be deleted"}}));
                continue;
            }
            // a delegated session never moves a file across a `.nobrain` boundary or into a place with another audience: that decision is
            // the person's, never the filer's
            if op == "move"
                && filer.is_some()
                && let Err(e) = delegated_move_ok(&s, &sp, &p1, &p2)
            {
                results.push(json!({"ok": false, "status": e.0.as_u16(), "error": {"code": e.1, "message": e.2}}));
                continue;
            }
            // optional: the item id the caller expects at the path (a recreated name is not it)
            let expected = match o.get("expected_item").filter(|v| !v.is_null()) {
                None => None,
                Some(v) => match v.as_str().and_then(uid_of) {
                    Some(u) => Some(u),
                    None => {
                        results.push(json!({"ok": false, "status": 400, "error": {"code": "bad_request", "message": "expected_item must be an item UUID"}}));
                        continue;
                    }
                },
            };
            let revs = Base::Revs {
                content: o["base_content_rev"].as_i64(),
                place: o["base_place_rev"].as_i64(),
                item: expected,
            };
            let ctx = {
                let mut fp = o.clone();
                if let Some(m) = fp.as_object_mut() {
                    m.remove("op_id");
                }
                op_ctx(o["op_id"].as_str(), fp.to_string())
            };
            let ctx = match ctx {
                Ok(c) => c,
                Err(e) => {
                    results.push(json!({"ok": false, "status": e.0.as_u16(), "error": {"code": e.1, "message": e.2}}));
                    continue;
                }
            };
            // a folder-only person saw `dir_rev` as a keyed hash: it is checked here against the folder's real current revision
            let base_dir_rev = match o["base_dir_rev"].as_i64() {
                Some(v) if sc.folder_only() && op == "delete" => {
                    s.lookup(sp.id, &p1).ok().flatten().map(|m| {
                        if s.dir_rev_view(&m.uid, m.dir_rev) == v {
                            m.dir_rev
                        } else {
                            -1
                        }
                    })
                }
                other => other,
            };
            // a person who manages the space is told when what they delete is also on an active public link (a link is a copy: it stays)
            let held: Vec<Value> = if op == "delete" && sc.manage {
                s.lookup(sp.id, &p1)
                    .ok()
                    .flatten()
                    .and_then(|m| s.share_links_holding(m.id).ok())
                    .unwrap_or_default()
                    .into_iter()
                    .map(|l| json!({"id": l.id, "title": l.title, "expires": l.expires}))
                    .collect()
            } else {
                Vec::new()
            };
            let r = match op {
                "mkdir" => s
                    .commit_mkdir_op(&sp, &p1, &a, ctx.as_ref())
                    .map(|m| sc.out(&s, &m)),
                "move" => s
                    .commit_move_op(
                        &sp,
                        &p1,
                        &p2,
                        o["replace"].as_bool().unwrap_or(false),
                        &revs,
                        &a,
                        ctx.as_ref(),
                    )
                    .map(|m| sc.out(&s, &m)),
                // a folder is deleted only against the folder revision the caller saw
                "delete" => s
                    .commit_delete_op(
                        &sp,
                        &p1,
                        &revs,
                        &a,
                        ctx.as_ref(),
                        DirGuard::Required(base_dir_rev),
                    )
                    .map(|m| sc.out(&s, &m)),
                "restore" => s
                    .restore_trash(&sp, o["trash_id"].as_i64().unwrap_or(-1), &a)
                    .map(|m| sc.out(&s, &m)),
                _ => Err(Error::InvalidName),
            };
            results.push(match r {
                Ok(v) if !held.is_empty() => json!({"ok": true, "item": v, "public_links": held}),
                Ok(v) => json!({"ok": true, "item": v}),
                Err(e) => {
                    let ae = sc.err(e, &s);
                    json!({"ok": false, "status": ae.0.as_u16(), "error": {"code": ae.1, "message": ae.2, "current": ae.3}})
                }
            });
        }
        results
    });
    Ok(Json(json!({ "results": out })).into_response())
}

/// Was the operation with this id applied? Only reads (spec 0994). `200` with the stored result, or
/// `404` `unknown_op`; a 404 carries the retention floor, so the client can tell "never applied"
/// from "older than the stored results" (`op_expired`: `?sent=<unix seconds>` at or before the floor, or
/// `?epoch=<n>` that is not the current epoch).
async fn op_lookup(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, op_id)): Path<(String, String)>,
    Query(q): Q,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    let sp = sc.sp.clone();
    let ctx = op_ctx(Some(&op_id), String::new())?.ok_or_else(|| {
        err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "op_id must be a UUID",
        )
    })?;
    let sent = q.get("sent").and_then(|v| v.parse::<i64>().ok());
    let sent_epoch = q.get("epoch").and_then(|v| v.parse::<i64>().ok());
    let r = blocking!(app, |s| {
        let r = s.op_lookup(sp.id, &ctx.id).map_err(|e| from_core(e, &s))?;
        // the stored result of an operation on an item outside the person's folders does not exist for them
        if let OpLookup::Applied(rec) = &r
            && !sc.plain()
        {
            let visible = uid_of(&rec.item)
                .and_then(|u| s.id_by_uid_any(&u).ok().flatten())
                .is_some_and(|(id, space)| {
                    space == sp.id && sc.rights(&s, id).is_ok_and(|(read, _)| read)
                });
            if !visible {
                return s.op_unknown(sp.id).map_err(|e| from_core(e, &s));
            }
        }
        Ok::<_, ApiErr>(r)
    })?;
    Ok(match r {
        OpLookup::Applied(r) => Json(json!({
            "op_id": r.op_id, "kind": r.kind, "item": r.item, "content_rev": r.content_rev,
            "place_rev": r.place_rev, "hash": r.hash, "deleted": r.deleted, "ts": r.ts,
        }))
        .into_response(),
        OpLookup::Unknown { floor_ts, epoch } => {
            // a result sent at or before the floor may have been applied and then forgotten; one sent
            // under another epoch (the index was rebuilt since) is unknown whatever the clocks say
            let expired =
                sent.is_some_and(|t| t <= floor_ts) || sent_epoch.is_some_and(|e| e != epoch);
            let (code, msg) = if expired {
                (
                    "op_expired",
                    "no record, and the operation is older than the stored results: unknown, not 'not applied'",
                )
            } else {
                ("unknown_op", "no record of this operation id")
            };
            (
                StatusCode::NOT_FOUND,
                [("X-Op-Floor", floor_ts.to_string())],
                Json(json!({"error": {"code": code, "message": msg,
                    "op_result_floor": floor_ts, "retention_days": eri_files_core::OP_RESULT_DAYS, "epoch": epoch}})),
            )
                .into_response()
        }
    })
}

// ---- resumable uploads ---------------------------------------------------------------------

fn upload_paths(
    app: &App,
    sp: &SpaceInfo,
    id: &str,
) -> Option<(std::path::PathBuf, std::path::PathBuf)> {
    if id.is_empty() || id.len() > 64 || !id.bytes().all(|b| b.is_ascii_hexdigit() || b == b'-') {
        return None;
    }
    let tmp = app.store.meta_dir(&sp.volume)?.join("tmp");
    Some((
        tmp.join(format!("upl-{id}")),
        tmp.join(format!("upl-{id}.json")),
    ))
}

/// Like [`upload_paths`], for an upload that is used (HEAD, PATCH, commit): one that has expired, or that lost one of its two files,
/// is removed whole and answers the same clean 404 as one that never existed, so a client restarts instead of resuming a ghost.
fn live_upload(
    app: &App,
    sp: &SpaceInfo,
    id: &str,
) -> Result<(std::path::PathBuf, std::path::PathBuf), ApiErr> {
    let gone = || err(StatusCode::NOT_FOUND, "not_found", "no such upload");
    let (data, meta) = upload_paths(app, sp, id).ok_or_else(gone)?;
    if !data.exists() || !meta.exists() || crate::uploads::is_stale(&data, &meta) {
        if !app.uploads.is_busy(id) {
            crate::uploads::remove_both(&data, &meta);
        }
        return Err(gone());
    }
    Ok((data, meta))
}

fn busy_upload(offset: Option<u64>) -> ApiErr {
    ApiErr(
        StatusCode::CONFLICT,
        "upload_busy",
        "another request is working on this upload".into(),
        offset.map(|o| json!({"offset": o})),
    )
}

/// The space path an open upload would be committed to, after the rights of the caller are checked AGAIN (every call of an upload
/// is a request of its own: a grant removed since it was opened ends it). A person with the space gets the stored path unchanged.
/// An upload opened by a folder-only person belongs to that person.
fn upload_target(
    sc: &Scope,
    store: &Store,
    pr: &Principal,
    doc: &Value,
) -> Result<Vec<String>, ApiErr> {
    let given = rel_of(doc["path"].as_str().unwrap_or(""));
    if sc.plain() {
        sc.reserved_ok(&given)?;
        return Ok(given);
    }
    if doc["owner"].as_str().is_some_and(|o| o != pr.subject) {
        return Err(err(StatusCode::NOT_FOUND, "not_found", "no such upload"));
    }
    let abs = sc.abs(store, doc["root"].as_str(), given)?;
    sc.path_ok(store, &abs, true)?;
    sc.reserved_ok(&abs)?;
    Ok(abs)
}

async fn read_upload_doc(meta: &std::path::Path) -> Result<Value, ApiErr> {
    Ok(serde_json::from_slice(
        &tokio::fs::read(meta)
            .await
            .map_err(|_| err(StatusCode::NOT_FOUND, "not_found", "no such upload"))?,
    )
    .unwrap_or(Value::Null))
}

async fn upload_open(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Json(b): Json<Value>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let sp = sc.sp.clone();
    let size = b["size"]
        .as_u64()
        .ok_or_else(|| err(StatusCode::BAD_REQUEST, "bad_request", "size is required"))?;
    if pr.filer.is_some() && b["create_only"].as_bool() != Some(true) {
        return Err(forbidden(
            "a delegated session only creates: open the upload with create_only",
        ));
    }
    if size > app.cfg.max_upload {
        return Err(err(
            StatusCode::PAYLOAD_TOO_LARGE,
            "too_large",
            "upload too large",
        ));
    }
    let path = b["path"].as_str().unwrap_or("").to_owned();
    if rel_of(&path).is_empty() {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "path is required",
        ));
    }
    // optional: the modification time the committed file keeps (an import preserves the source's), nanoseconds since the epoch
    let mtime_ns = match b.get("mtime_ns") {
        None | Some(Value::Null) => None,
        Some(v) => {
            let horizon = i64::try_from(
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map_or(0, |d| d.as_nanos()),
            )
            .unwrap_or(i64::MAX)
            .saturating_add(86_400_000_000_000);
            match v.as_i64() {
                Some(n) if (0..=horizon).contains(&n) => Some(n),
                _ => {
                    return Err(err(
                        StatusCode::BAD_REQUEST,
                        "bad_request",
                        "mtime_ns must be nanoseconds since the epoch, not in the future",
                    ));
                }
            }
        }
    };
    // a hash that cannot be parsed would silently turn "verify at commit" into "trust the client": refuse it now
    if let Some(h) = b.get("hash").filter(|v| !v.is_null())
        && !h
            .as_str()
            .and_then(parse_hex)
            .is_some_and(|h| h.len() == 32)
    {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "hash must be the BLAKE3 of the content as 64 hex characters",
        ));
    }
    let id = uuid_str(&eri_files_core::store::new_uid());
    let (data, meta) = upload_paths(&app, &sp, &id)
        .ok_or_else(|| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "path"))?;
    let (st, sp2, d2) = (app.store.clone(), sp.clone(), data.clone());
    let m2 = meta.clone();
    {
        // also for a person with the whole space: a reserved `.eri-*` name is refused when the upload is opened, not at its commit
        let probe = json!({"path": path, "root": b["root"], "owner": pr.subject});
        upload_target(&sc, &app.store, &pr, &probe)?;
    }
    let doc = json!({"path": path, "root": b["root"], "owner": pr.subject, "space": sp.id, "size": size, "hash": b["hash"], "base_content_rev": b["base_content_rev"], "base_place_rev": b["base_place_rev"], "create_only": b["create_only"], "op_id": b["op_id"], "mtime_ns": mtime_ns});
    // the declared size is RESERVED now (quota and free space, on top of what the other open uploads have promised), not
    // found missing at the end of a long transfer; the count of open uploads is capped per person and for the server
    let (gate, owner) = (app.uploads.clone(), pr.subject.clone());
    let (per_person, global) = (app.cfg.max_open_uploads_person, app.cfg.max_open_uploads);
    let capped = tokio::task::spawn_blocking(move || -> Result<Option<&'static str>, Error> {
        // one open at a time: two requests can never both pass on the same headroom
        let _g = gate.open_lock.lock().unwrap_or_else(|e| e.into_inner());
        let open = crate::uploads::open_uploads(&st);
        if open.len() >= global {
            return Ok(Some(
                "the server holds too many open uploads, try again later",
            ));
        }
        if open.iter().filter(|u| u.owner == owner).count() >= per_person {
            return Ok(Some("too many open uploads: finish or cancel some first"));
        }
        let (ps, pv) = crate::uploads::pending(&st, &sp2, None);
        st.quota_check_reserved(&sp2, 0, size, ps, pv)?;
        std::fs::File::create(&d2)?;
        std::fs::write(&m2, doc.to_string())?;
        Ok(None)
    })
    .await
    .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "open"))?
    .map_err(|e| sc.err(e, &app.store))?;
    if let Some(why) = capped {
        return Err(err(StatusCode::TOO_MANY_REQUESTS, "too_many_uploads", why));
    }
    Ok((StatusCode::CREATED, Json(json!({"id": id, "offset": 0}))).into_response())
}

async fn upload_head(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, id)): Path<(String, String)>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let sp = sc.sp.clone();
    let (data, meta) = live_upload(&app, &sp, &id)?;
    if !sc.plain() {
        upload_target(&sc, &app.store, &pr, &read_upload_doc(&meta).await?)?;
    }
    let md = tokio::fs::metadata(&data)
        .await
        .map_err(|_| err(StatusCode::NOT_FOUND, "not_found", "no such upload"))?;
    Ok((
        StatusCode::NO_CONTENT,
        [("Upload-Offset", md.len().to_string())],
    )
        .into_response())
}

async fn upload_patch(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, id)): Path<(String, String)>,
    headers: HeaderMap,
    body: Body,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let sp = sc.sp.clone();
    // one request at a time per upload: a second PATCH at the same offset must not interleave its bytes with the first
    let _busy = app.uploads.try_busy(&id).ok_or_else(|| busy_upload(None))?;
    let (data, meta) = live_upload(&app, &sp, &id)?;
    let doc = read_upload_doc(&meta).await?;
    if !sc.plain() {
        upload_target(&sc, &app.store, &pr, &doc)?;
    }
    let size = doc["size"].as_u64().unwrap_or(0);
    let cur = tokio::fs::metadata(&data)
        .await
        .map_err(|_| err(StatusCode::NOT_FOUND, "not_found", "no such upload"))?
        .len();
    // at chunk time too: what is still to come must still fit (a direct upload may have used the room since the open)
    if size > cur {
        let (st, sp2, id2) = (app.store.clone(), sp.clone(), id.clone());
        tokio::task::spawn_blocking(move || {
            let (ps, pv) = crate::uploads::pending(&st, &sp2, Some(&id2));
            st.quota_check_reserved(&sp2, 0, size - cur, ps, pv)
        })
        .await
        .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "quota"))?
        .map_err(|e| sc.err(e, &app.store))?;
    }
    let off: u64 = headers
        .get("upload-offset")
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse().ok())
        .unwrap_or(u64::MAX);
    if off != cur {
        return Err(ApiErr(
            StatusCode::CONFLICT,
            "offset",
            "Upload-Offset does not match the stored length".into(),
            Some(json!({"offset": cur})),
        ));
    }
    let mut f = tokio::fs::OpenOptions::new()
        .append(true)
        .open(&data)
        .await
        .map_err(|_| err(StatusCode::NOT_FOUND, "not_found", "no such upload"))?;
    let mut n = cur;
    let mut s = body.into_data_stream();
    while let Some(c) = s.next().await {
        let Ok(c) = c else { break }; // an interrupted PATCH keeps what arrived: the client asks HEAD and resumes
        n += c.len() as u64;
        if n > size {
            return Err(err(
                StatusCode::BAD_REQUEST,
                "size_mismatch",
                "more bytes than declared",
            ));
        }
        f.write_all(&c)
            .await
            .map_err(|_| err(StatusCode::INSUFFICIENT_STORAGE, "no_space", "write failed"))?;
    }
    // an fsync that fails is not "stored": the client must not move its offset past bytes that may not be on disk
    f.sync_all()
        .await
        .map_err(|_| err(StatusCode::INSUFFICIENT_STORAGE, "no_space", "sync failed"))?;
    Ok((StatusCode::NO_CONTENT, [("Upload-Offset", n.to_string())]).into_response())
}

async fn upload_abort(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, id)): Path<(String, String)>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let sp = sc.sp.clone();
    if let Some((d, m)) = upload_paths(&app, &sp, &id) {
        let _busy = app.uploads.try_busy(&id).ok_or_else(|| busy_upload(None))?;
        // a person who may not use the upload cannot cancel it either (it answers as if it did not exist)
        if !sc.plain() {
            upload_target(&sc, &app.store, &pr, &read_upload_doc(&m).await?)?;
        }
        let _ = tokio::fs::remove_file(d).await;
        let _ = tokio::fs::remove_file(m).await;
    }
    Ok(StatusCode::NO_CONTENT.into_response())
}

async fn upload_commit(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, id)): Path<(String, String)>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let sp = sc.sp.clone();
    let _busy = app.uploads.try_busy(&id).ok_or_else(|| busy_upload(None))?;
    let (data, meta) = live_upload(&app, &sp, &id)?;
    let doc = read_upload_doc(&meta).await?;
    let size = doc["size"].as_u64().unwrap_or(0);
    let hash = doc["hash"].as_str().and_then(parse_hex);
    // the target is resolved NOW, from the granted folder as it is now: a folder moved since still receives its own uploads
    let rel = upload_target(&sc, &app.store, &pr, &doc)?;
    let base = if doc["create_only"].as_bool().unwrap_or(false) {
        Base::IfNoneMatch
    } else if doc["base_content_rev"].is_i64() || doc["base_place_rev"].is_i64() {
        Base::Revs {
            content: doc["base_content_rev"].as_i64(),
            place: doc["base_place_rev"].as_i64(),
            item: None,
        }
    } else {
        Base::Any
    };
    let op = op_ctx(
        doc["op_id"].as_str(),
        format!(
            "upload|{}|{size}|{}",
            rel.join("/"),
            hash.as_deref().map(hex).unwrap_or_default()
        ),
    )?;
    let mtime_ns = doc["mtime_ns"].as_i64();
    let actor = actor_for(&pr);
    let m = blocking!(app, |s| {
        let a = actor;
        let mut o = Put::new(&base, &a);
        o.expected_size = Some(size);
        o.expected_hash = hash.as_deref();
        o.op = op.as_ref();
        if let Some(ns) = mtime_ns.and_then(|n| u64::try_from(n).ok()) {
            // the staged file carries the time into the tree (the commit renames it); a failure leaves the commit time
            if let Ok(f) = std::fs::OpenOptions::new().write(true).open(&data) {
                let _ = f.set_modified(std::time::UNIX_EPOCH + std::time::Duration::from_nanos(ns));
            }
        }
        let r = s
            .commit_put(&sp, &rel, &data, &o)
            .map_err(|e| sc.err(e, &s))
            .map(|m| sc.out(&s, &m));
        if !matches!(&r, Err(ApiErr(StatusCode::INTERNAL_SERVER_ERROR, ..))) {
            let _ = std::fs::remove_file(&meta);
        }
        r
    })?;
    Ok(Json(m).into_response())
}

// ---- versions, trash -----------------------------------------------------------------------

async fn version_restore(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, vid)): Path<(String, i64)>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let sp = sc.sp.clone();
    let v = blocking!(app, |s| {
        if !sc.plain() {
            // the version belongs to an item: the person must be able to write where that item is
            let m = s
                .version_item(sp.id, vid)
                .map_err(|e| from_core(e, &s))?
                .and_then(|id| s.get_any(id).ok().flatten())
                .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such version"))?;
            sc.item_ok(&s, &m, true)?;
        }
        s.restore_version(&sp, vid, &Actor::new("api"))
            .map_err(|e| sc.err(e, &s))
            .map(|m| sc.out(&s, &m))
    })?;
    Ok(Json(v).into_response())
}

/// Default and largest page of the trash list.
const TRASH_PAGE_DEFAULT: i64 = 200;
const TRASH_PAGE_MAX: i64 = 1000;

/// `GET /v1/files/{space}/trash[?limit=&offset=]`: one page, newest first. `next_offset` is present when more rows follow.
async fn trash(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Query(q): Q,
) -> R {
    let limit = q
        .get("limit")
        .and_then(|l| l.parse::<i64>().ok())
        .unwrap_or(TRASH_PAGE_DEFAULT)
        .clamp(1, TRASH_PAGE_MAX);
    let offset = q
        .get("offset")
        .and_then(|l| l.parse::<i64>().ok())
        .unwrap_or(0)
        .max(0);
    let sc = scope_for(&app, &pr, &space)?;
    if sc.folder_only() {
        // only what used to be inside the granted folders, with its path below the folder (decided from the deleted item's own
        // parent chain, never from the path text it had when it was deleted)
        let v = blocking!(app, |s| s
            .trash_scoped(sc.sp.id, &sc.roots)
            .map_err(|e| from_core(e, &s)))?;
        let total = v.len();
        let skip = usize::try_from(offset).unwrap_or(usize::MAX);
        let take = usize::try_from(limit).unwrap_or(usize::MAX);
        let out: Vec<Value> = v
            .into_iter()
            .skip(skip)
            .take(take)
            .map(|(id, root, rel, size, d, ts)| json!({"id": id, "root": uuid_str(&root), "path": rel.join("/"), "size": size, "is_dir": d, "ts": ts}))
            .collect();
        let more = skip.saturating_add(out.len()) < total;
        return Ok(trash_json(out, more, offset).into_response());
    }
    let sp = sc.sp.clone();
    // one row more than asked tells whether another page follows
    let v = blocking!(app, |s| s
        .trash_page(sp.id, limit + 1, offset)
        .map_err(|e| from_core(e, &s)))?;
    let more = i64::try_from(v.len()).unwrap_or(i64::MAX) > limit;
    let out: Vec<Value> = v
        .into_iter()
        .take(usize::try_from(limit).unwrap_or(usize::MAX))
        .map(|(id, p, size, d, ts)| json!({"id": id, "path": p, "size": size, "is_dir": d, "ts": ts}))
        .collect();
    Ok(trash_json(out, more, offset).into_response())
}

fn trash_json(out: Vec<Value>, more: bool, offset: i64) -> Json<Value> {
    let n = i64::try_from(out.len()).unwrap_or(0);
    if more {
        Json(json!({ "trash": out, "next_offset": offset + n }))
    } else {
        Json(json!({ "trash": out }))
    }
}

async fn trash_restore(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, id)): Path<(String, i64)>,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let sp = sc.sp.clone();
    let (actor, filer) = (actor_for(&pr), pr.filer.clone());
    let v = blocking!(app, |s| {
        if let Some(f) = &filer
            && s.last_actor_of_trash(sp.id, id).ok().flatten().as_deref()
                != Some(f.actor().as_str())
        {
            return Err(forbidden(
                "a delegated session restores only what it deleted itself",
            ));
        }
        sc.restore_ok(&s, id)?;
        s.restore_trash(&sp, id, &actor)
            .map_err(|e| sc.err(e, &s))
            .map(|m| sc.out(&s, &m))
    })?;
    Ok(Json(v).into_response())
}

/// `DELETE /v1/files/{space}/trash/{id}[?op_id=<uuid>]`: delete one trash entry for good. Needs write on the entry's former place
/// (404 when it was not inside what the person sees, 403 when it is read-only). Idempotent with `op_id`.
async fn trash_purge(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, id)): Path<(String, i64)>,
    Query(q): Q,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let ctx = op_ctx(
        q.get("op_id").map(String::as_str),
        format!("purge_trash:{id}"),
    )?;
    let sp = sc.sp.clone();
    let r = blocking!(app, |s| {
        // a retry that already took effect answers as the first call did, not 404
        if let Some(c) = &ctx
            && let Some(r) = s.purge_replay(&sp, c).map_err(|e| sc.err(e, &s))?
        {
            return Ok(r);
        }
        sc.purge_ok(&s, id)?;
        s.purge_trash_entries(&sp, &[id], true, ctx.as_ref())
            .map_err(|e| sc.err(e, &s))
    })?;
    Ok(Json(json!({"removed": r.removed, "bytes": r.bytes})).into_response())
}

/// `DELETE /v1/files/{space}/trash[?op_id=<uuid>]`: empty the trash. A person with write on the whole space empties all of it; a
/// person with write only on some folders empties the entries that used to be inside them, and nothing else.
async fn trash_empty(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Query(q): Q,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    sc.write_gate()?;
    let ctx = op_ctx(q.get("op_id").map(String::as_str), "empty_trash".to_owned())?;
    let sp = sc.sp.clone();
    let r = blocking!(app, |s| {
        if let Some(c) = &ctx
            && let Some(r) = s.purge_replay(&sp, c).map_err(|e| sc.err(e, &s))?
        {
            return Ok(r);
        }
        let mut ids: Vec<i64> = Vec::new();
        for (id, ..) in s.trash_list(sp.id).map_err(|e| from_core(e, &s))? {
            if sc.purge_ok(&s, id).is_ok() {
                ids.push(id);
            }
        }
        s.purge_trash_entries(&sp, &ids, false, ctx.as_ref())
            .map_err(|e| sc.err(e, &s))
    })?;
    Ok(Json(json!({"removed": r.removed, "bytes": r.bytes})).into_response())
}

// ---- documents -----------------------------------------------------------------------------

async fn docs(State(app): A, axum::Extension(pr): Pr, Path(space): Path<String>, Query(q): Q) -> R {
    let sp = space_for(&app, &pr, &space, false)?;
    let limit = q
        .get("limit")
        .and_then(|l| l.parse::<i64>().ok())
        .unwrap_or(50)
        .clamp(1, 200);
    let offset = q
        .get("offset")
        .and_then(|l| l.parse::<i64>().ok())
        .unwrap_or(0)
        .max(0);
    let like = |k: &str| {
        q.get(k).filter(|v| !v.is_empty()).map(|v| {
            format!(
                "%{}%",
                v.replace('\\', "\\\\")
                    .replace('%', "\\%")
                    .replace('_', "\\_")
            )
        })
    };
    let (status, ty, corr, tag, text) = (
        q.get("status").cloned(),
        like("type"),
        like("correspondent"),
        q.get("tag").cloned(),
        like("q"),
    );
    // the archive search finds a file name without regard to case or diacritics, like the Browse search
    let text_fold = q.get("q").filter(|v| !v.is_empty()).map(|v| {
        format!(
            "%{}%",
            eri_files_core::names::search_key(v)
                .replace('\\', "\\\\")
                .replace('%', "\\%")
                .replace('_', "\\_")
        )
    });
    let v = blocking!(app, |s| {
        s.read(|c| {
        let mut st = c.prepare(
            "SELECT i.id FROM doc d JOIN item i ON i.id=d.item WHERE i.space=?1 AND i.deleted=0
               AND (?2 IS NULL OR d.status=?2)
               AND (?3 IS NULL OR d.doc_type LIKE ?3 ESCAPE '\\')
               AND (?4 IS NULL OR d.correspondent LIKE ?4 ESCAPE '\\')
               AND (?5 IS NULL OR EXISTS(SELECT 1 FROM item_tag t WHERE t.item=i.id AND t.tag=?5))
               AND (?6 IS NULL OR i.name_key LIKE lower(?6) ESCAPE '\\' OR i.search_key LIKE ?9 ESCAPE '\\' OR d.title LIKE ?6 ESCAPE '\\' OR d.summary LIKE ?6 ESCAPE '\\' OR d.correspondent LIKE ?6 ESCAPE '\\')
             ORDER BY d.updated DESC, i.id DESC LIMIT ?7 OFFSET ?8",
        )?;
        let ids: Vec<i64> = st
            .query_map(params![sp.id, status, ty, corr, tag, text, limit, offset, text_fold], |r| r.get(0))?
            .collect::<Result<_, _>>()?;
        Ok(ids)
    }).map_err(|e| from_core(e, &s)).map(|ids| {
        ids.into_iter()
            .filter_map(|id| {
                let m = s.get(id).ok().flatten()?;
                let mut j = item_json(&s, &m, None);
                j["path"] = json!(s.path_of(id).unwrap_or_default().join("/"));
                j["doc"] = doc_json(&s, id).unwrap_or(Value::Null);
                Some(j)
            })
            .collect::<Vec<_>>()
    })
    })?;
    Ok(Json(json!({ "items": v, "limit": limit, "offset": offset })).into_response())
}

/// A person corrects a document: it becomes `source=person`, is never overwritten by a re-run, and
/// teaches the classifier (corrections are the few-shot examples of the next prompts).
async fn doc_patch(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid)): Path<(String, String)>,
    Json(b): Json<Value>,
) -> R {
    let sp = space_for(&app, &pr, &space, true)?;
    let u = uid_of(&uid).ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item"))?;
    blocking!(app, |s| {
        let m = s
            .get_uid(&u)
            .map_err(|e| from_core(e, &s))?
            .filter(|m| m.space == sp.id && !m.is_dir)
            .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item"))?;
        let c = s.writer_conn().map_err(|e| from_core(e, &s))?;
        c.execute(
            "INSERT OR IGNORE INTO doc(item,status,updated) VALUES(?1,'new',?2)",
            params![m.id, eri_files_core::time::now_secs()],
        )
        .ok();
        for f in [
            "doc_type",
            "correspondent",
            "title",
            "doc_date",
            "lang",
            "amount",
            "currency",
            "summary",
        ] {
            if let Some(v) = b.get(f) {
                let nv: Option<String> = v
                    .as_str()
                    .map(|x| x.trim().to_owned())
                    .filter(|x| !x.is_empty());
                if f == "doc_date"
                    && nv
                        .as_deref()
                        .is_some_and(|d| eri_files_core::time::parse_date(d).is_none())
                {
                    return Err(err(
                        StatusCode::BAD_REQUEST,
                        "bad_date",
                        "doc_date must be YYYY-MM-DD",
                    ));
                }
                let was: Option<String> = c
                    .query_row(&format!("SELECT {f} FROM doc WHERE item=?1"), [m.id], |r| {
                        r.get(0)
                    })
                    .ok()
                    .flatten();
                c.execute(
                    &format!("UPDATE doc SET {f}=?1 WHERE item=?2"),
                    params![nv, m.id],
                )
                .ok();
                c.execute(
                    "INSERT INTO correction(item,field,was,now,ts) VALUES(?1,?2,?3,?4,?5)",
                    params![m.id, f, was, nv, eri_files_core::time::now_secs()],
                )
                .ok();
                if let (Some(x), "correspondent" | "doc_type") = (&nv, f) {
                    c.execute(
                        "INSERT OR IGNORE INTO term(kind,name) VALUES(?1,?2)",
                        params![f, x],
                    )
                    .ok();
                }
            }
        }
        if let Some(tags) = b["tags"].as_array() {
            c.execute("DELETE FROM item_tag WHERE item=?1", [m.id]).ok();
            for t in tags
                .iter()
                .filter_map(|t| t.as_str())
                .map(|t| t.trim().to_lowercase())
                .filter(|t| !t.is_empty())
                .take(20)
            {
                c.execute(
                    "INSERT OR IGNORE INTO item_tag(item,tag) VALUES(?1,?2)",
                    params![m.id, t],
                )
                .ok();
            }
        }
        c.execute(
            "UPDATE doc SET source='person',status='done',confidence=1.0,updated=?1 WHERE item=?2",
            params![eri_files_core::time::now_secs(), m.id],
        )
        .ok();
        Ok::<_, ApiErr>(())
    })?;
    item_get(State(app), axum::Extension(pr), Path((space, uid))).await
}

async fn doc_reprocess(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid)): Path<(String, String)>,
) -> R {
    let sp = space_for(&app, &pr, &space, true)?;
    let u = uid_of(&uid).ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item"))?;
    blocking!(app, |s| {
        let m = s
            .get_uid(&u)
            .map_err(|e| from_core(e, &s))?
            .filter(|m| m.space == sp.id && !m.is_dir)
            .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item"))?;
        s.requeue(m.id).map_err(|e| from_core(e, &s))
    })?;
    Ok(StatusCode::ACCEPTED.into_response())
}

async fn deadlines(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Query(q): Q,
) -> R {
    let sp = space_for(&app, &pr, &space, false)?;
    let days = q
        .get("days")
        .and_then(|d| d.parse::<i64>().ok())
        .unwrap_or(60)
        .clamp(0, 3650);
    let v = blocking!(app, |s| {
        eri_files_core::pipeline::upcoming(&s, sp.id, days).map_err(|e| from_core(e, &s)).map(|rows| {
        rows.into_iter()
            .map(|(id, due, kind, desc, item)| {
                let m = s.get(item).ok().flatten();
                json!({"id": id, "due": due, "kind": kind, "description": desc, "item": m.as_ref().map(Meta::uid_string),
                    "name": m.as_ref().map(|m| m.name.clone()), "path": s.path_of(item).unwrap_or_default().join("/")})
            })
            .collect::<Vec<_>>()
    })
    })?;
    Ok(Json(json!({ "deadlines": v })).into_response())
}

async fn deadline_patch(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, id)): Path<(String, i64)>,
    Json(b): Json<Value>,
) -> R {
    let sp = space_for(&app, &pr, &space, true)?;
    let done = b["done"].as_bool().unwrap_or(true);
    let n = blocking!(app, |s| {
        let c = s.writer_conn().map_err(|e| from_core(e, &s))?;
        Ok::<_, ApiErr>(c.execute("UPDATE deadline SET done=?1 WHERE id=?2 AND item IN (SELECT id FROM item WHERE space=?3)", params![i64::from(done), id, sp.id]).unwrap_or(0))
    })?;
    if n == 0 {
        Err(err(StatusCode::NOT_FOUND, "not_found", "no such deadline"))
    } else {
        Ok(StatusCode::NO_CONTENT.into_response())
    }
}

/// Scan a space now. Under `ERI_FILES_EXTERNAL_WRITES=report` (the default) a changed hash is
/// reported, not adopted, unless the caller says `?accept=1` (a person who looked at it).
async fn scan(State(app): A, axum::Extension(pr): Pr, Path(space): Path<String>, Query(q): Q) -> R {
    let sp = space_for(&app, &pr, &space, true)?;
    let pipeline = app.cfg.pipeline;
    let accept = q.get("accept").is_some_and(|v| v == "1") || !app.cfg.external_report;
    let r = blocking!(app, |s| s
        .scan_space(
            &sp,
            &eri_files_core::scan::ScanOpts {
                enqueue: pipeline,
                external: if accept {
                    eri_files_core::scan::ExternalPolicy::Accept
                } else {
                    eri_files_core::scan::ExternalPolicy::Report
                },
                ..Default::default()
            }
        )
        .map_err(|e| from_core(e, &s)))?;
    Ok(Json(json!({"created": r.created, "modified": r.modified, "moved": r.moved, "deleted": r.deleted, "unchanged": r.unchanged,
        "collisions": r.collisions.len(), "guard_blocked": r.guard_blocked, "external_changes": r.external_changes})).into_response())
}

/// After a `410 resync` (or a lost client database) the client lists its folder and asks what each
/// file means. Nothing is written. A file the server does not have is `upload` only when it is
/// newer than `since_ns` (the last moment the client knew it was in sync); everything else that is
/// missing is `quarantine`, with the reason: reported, never auto-uploaded, never deleted.
async fn reconcile(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Json(b): Json<Value>,
) -> R {
    use eri_files_core::sync::{LocalFile, Verdict};
    let sp = space_for(&app, &pr, &space, true)?;
    let list = b["files"].as_array().cloned().unwrap_or_default();
    if list.len() > 20_000 {
        return Err(err(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "reconcile: at most 20000 files per call",
        ));
    }
    let mut files = Vec::with_capacity(list.len());
    for f in &list {
        let (Some(path), Some(hash), Some(mtime)) = (
            f["path"].as_str(),
            f["hash"].as_str().and_then(parse_hex),
            f["mtime_ns"].as_i64(),
        ) else {
            return Err(err(
                StatusCode::BAD_REQUEST,
                "bad_request",
                "every file needs path, hash (hex BLAKE3) and mtime_ns",
            ));
        };
        files.push(LocalFile {
            path: path.to_owned(),
            hash,
            mtime_ns: mtime,
        });
    }
    let since = b["since_ns"].as_i64();
    let paths: Vec<String> = files.iter().map(|f| f.path.clone()).collect();
    let verdicts = blocking!(app, |s| s
        .reconcile(&sp, &files, since)
        .map_err(|e| from_core(e, &s)))?;
    let out: Vec<Value> = paths
        .iter()
        .zip(verdicts)
        .map(|(path, v)| match v {
            Verdict::Same => json!({"path": path, "action": "same"}),
            Verdict::Conflict => json!({"path": path, "action": "conflict"}),
            Verdict::Upload => json!({"path": path, "action": "upload"}),
            Verdict::Quarantine(why) => {
                json!({"path": path, "action": "quarantine", "reason": why})
            }
        })
        .collect();
    Ok(Json(json!({ "results": out })).into_response())
}

/// Things the index did not do itself (out-of-band changes, an intent recovery refused to guess).
async fn anomalies(State(app): A, axum::Extension(pr): Pr, Path(space): Path<String>) -> R {
    let sp = space_for(&app, &pr, &space, false)?;
    let v = blocking!(app, |s| s.anomalies(sp.id).map_err(|e| from_core(e, &s)))?;
    let out: Vec<Value> = v
        .into_iter()
        .map(|(id, kind, path, detail, ts)| json!({"id": id, "kind": kind, "path": path, "detail": detail, "ts": ts}))
        .collect();
    Ok(Json(json!({ "anomalies": out })).into_response())
}

async fn anomaly_accept(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, id)): Path<(String, i64)>,
) -> R {
    let sp = space_for(&app, &pr, &space, true)?;
    blocking!(app, |s| s
        .accept_anomaly(&sp, id, &Actor::new("api"))
        .map_err(|e| from_core(e, &s)))?;
    Ok(StatusCode::NO_CONTENT.into_response())
}
