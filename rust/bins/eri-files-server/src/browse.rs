// SPDX-License-Identifier: MPL-2.0
//! Browsing (F2): instant filename search, paginated folder pages, thumbnails and quick previews.
//!
//! Every route here goes through `space_for` (the caller must be able to READ the space) and every
//! item is looked up WITH its space: an item id from another space is "no such item", never a
//! different answer from "no such id". The search takes the list of readable spaces into the SQL.
//! Nothing here keeps a background job that outlives its request: thumbnails are made when a client
//! asks (the web page asks only for rows on screen) and a dropped request cancels what it can.

use crate::App;
use crate::api::{ApiErr, err, from_core, item_json, uid_of, uuid_str};
use crate::auth::Principal;
use crate::media::{self, Kind, MediaErr};
use crate::scope::{Scope, scope_for};
use axum::Json;
use axum::extract::{Path, Query, State};
use axum::http::{HeaderMap, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use eri_files_core::Meta;
use eri_files_core::namesearch::Cancel;
use serde_json::{Value, json};
use std::collections::HashMap;
use std::sync::Arc;
use std::time::Duration;

type A = State<Arc<App>>;
type Pr = axum::Extension<Arc<Principal>>;
type Q = Query<HashMap<String, String>>;
type R = Result<Response, ApiErr>;

pub fn routes() -> axum::Router<Arc<App>> {
    axum::Router::new()
        .route("/v1/files/search", get(search_all))
        .route("/v1/files/{space}/search", get(search_one))
        .route("/v1/files/{space}/tree", get(tree))
        .route("/v1/files/{space}/items/{uid}/thumb", get(thumb))
        .route("/v1/files/{space}/items/{uid}/preview", get(preview))
}

/// Cancels its token when the request that owns it is dropped (client gone, navigation, a newer
/// keystroke): the query stops at its next step and a decode that has not started never does.
pub(crate) struct CancelOnDrop(pub(crate) Arc<Cancel>);
impl Drop for CancelOnDrop {
    fn drop(&mut self) {
        self.0.cancel();
    }
}

fn busy() -> ApiErr {
    err(
        StatusCode::SERVICE_UNAVAILABLE,
        "busy",
        "too many requests at once, try again",
    )
}

async fn blocking<T: Send + 'static>(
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

// ---- search ---------------------------------------------------------------------------------

fn limit_of(q: &HashMap<String, String>, default: usize, max: usize) -> usize {
    q.get("limit")
        .and_then(|l| l.parse::<usize>().ok())
        .unwrap_or(default)
        .clamp(1, max)
}

async fn run_search(app: Arc<App>, scopes: Vec<Scope>, text: String, limit: usize) -> R {
    if text.trim().is_empty() {
        return Err(err(StatusCode::BAD_REQUEST, "bad_request", "q is required"));
    }
    let _permit = tokio::time::timeout(Duration::from_secs(5), app.queries.acquire())
        .await
        .map_err(|_| busy())?
        .map_err(|_| busy())?;
    let cancel = Arc::new(Cancel::new());
    let _guard = CancelOnDrop(cancel.clone());
    let store = app.store.clone();
    let by_id: HashMap<i64, Scope> = scopes.iter().map(|s| (s.sp.id, s.clone())).collect();
    let ids: Vec<i64> = scopes
        .iter()
        .filter(|s| !s.folder_only())
        .map(|s| s.sp.id)
        .collect();
    let only: Vec<Scope> = scopes.into_iter().filter(Scope::folder_only).collect();
    let items = blocking(move || {
        let mut hits = store
            .search_names_in(&ids, &text, limit, Some(&cancel))
            .map_err(|e| from_core(e, &store))?;
        // somebody who sees only some folders searches inside those folders, never the space
        for sc in &only {
            let more = store
                .search_names_scoped(sc.sp.id, &sc.root_ids(), &text, limit, Some(&cancel))
                .map_err(|e| from_core(e, &store))?;
            hits.extend(more);
        }
        hits.truncate(limit);
        Ok(hits
            .iter()
            .filter_map(|m| {
                let sc = by_id.get(&m.space)?;
                let mut j = sc.out(&store, m);
                let (path, root) = sc.path_of(&store, m);
                j["path"] = json!(path);
                if let Some(r) = root {
                    j["root"] = json!(r);
                }
                j["space"] = json!(sc.sp.name);
                j["doc"] = crate::api::doc_json(&store, m.id).unwrap_or(Value::Null);
                if sc.folder_only() && j["doc"].is_object() {
                    j["doc"]["duplicate_of"] = Value::Null;
                }
                Some(j)
            })
            .collect::<Vec<_>>())
    })
    .await?;
    Ok(Json(json!({"items": items, "limit": limit})).into_response())
}

/// Search across every space the caller can read (or the one named by `space`).
async fn search_all(State(app): A, axum::Extension(pr): Pr, Query(q): Q) -> R {
    let text = q.get("q").cloned().unwrap_or_default();
    let spaces: Vec<Scope> = match q.get("space") {
        Some(n) => vec![scope_for(&app, &pr, n)?],
        None => app
            .store
            .spaces()
            .iter()
            .filter_map(|s| scope_for(&app, &pr, &s.name).ok())
            .collect(),
    };
    let limit = limit_of(&q, 50, 200);
    run_search(app, spaces, text, limit).await
}

async fn search_one(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(space): Path<String>,
    Query(q): Q,
) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    let text = q.get("q").cloned().unwrap_or_default();
    let limit = limit_of(&q, 50, 200);
    run_search(app, vec![sc], text, limit).await
}

// ---- folder pages ---------------------------------------------------------------------------

/// One page of a folder. `after` is the name the previous page ended with; `next` is the cursor of
/// the following page, `null` at the end. The query is keyset-paginated in SQL: a page costs a page.
async fn tree(State(app): A, axum::Extension(pr): Pr, Path(space): Path<String>, Query(q): Q) -> R {
    let sc = scope_for(&app, &pr, &space)?;
    let parent = q.get("parent").and_then(|p| uid_of(p));
    if sc.folder_only() && parent.is_none() {
        // the root of a space is not listable by somebody who sees only some of its folders
        return Err(err(StatusCode::NOT_FOUND, "not_found", "no such folder"));
    }
    let limit = limit_of(&q, 500, 2000);
    let after = q.get("after").cloned().filter(|a| !a.is_empty());
    let _permit = tokio::time::timeout(Duration::from_secs(5), app.queries.acquire())
        .await
        .map_err(|_| busy())?
        .map_err(|_| busy())?;
    let cancel = Arc::new(Cancel::new());
    let _guard = CancelOnDrop(cancel.clone());
    let store = app.store.clone();
    let (puid, etag, mut items) = blocking(move || {
        let s = store;
        let dir = match parent {
            Some(u) => s
                .get_uid(&u)
                .map_err(|e| from_core(e, &s))?
                .filter(|m| m.space == sc.sp.id && m.is_dir)
                .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such folder"))?,
            None => s
                .get(sc.sp.root_item)
                .map_err(|e| from_core(e, &s))?
                .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such space"))?,
        };
        if parent.is_some() {
            sc.item_ok(&s, &dir, false)?;
        } else if !sc.base.0 {
            return Err(err(StatusCode::NOT_FOUND, "not_found", "no such space"));
        }
        let kids = s
            .children_page(sc.sp.id, dir.id, after.as_deref(), limit + 1, Some(&cancel))
            .map_err(|e| from_core(e, &s))?;
        let puid = dir.uid_string();
        let mut items: Vec<Value> = kids.iter().map(|k| item_json(&s, k, Some(&puid))).collect();
        let mut etag = dir.etag();
        if sc.folder_only() {
            // the children of a folder the person may see are inside by construction; only the folder revisions are sealed
            let root = s
                .rel_to_root(dir.id, &sc.roots)
                .ok()
                .flatten()
                .map(|(r, _)| uuid_str(&r));
            for (j, k) in items.iter_mut().zip(&kids) {
                if k.is_dir {
                    let view = s.dir_rev_view(&k.uid, k.dir_rev);
                    j["dir_rev"] = json!(view);
                    j["etag"] = json!(format!("d{view}"));
                }
                j["root"] = json!(root);
            }
            etag = format!("d{}", s.dir_rev_view(&dir.uid, dir.dir_rev));
        }
        Ok((puid, etag, items))
    })
    .await?;
    let more = items.len() > limit;
    items.truncate(limit);
    let next = if more {
        items
            .last()
            .and_then(|i| i["name"].as_str())
            .map(str::to_owned)
    } else {
        None
    };
    Ok(Json(json!({"parent": puid, "etag": etag, "items": items, "next": next})).into_response())
}

// ---- thumbnails and previews ----------------------------------------------------------------

pub(crate) struct Located {
    pub(crate) meta: Meta,
    pub(crate) root: std::path::PathBuf,
    pub(crate) path: std::path::PathBuf,
    pub(crate) meta_dir: std::path::PathBuf,
}

/// The file `uid` of space `space`, after the read check: the item must belong to THIS space.
async fn locate(app: &Arc<App>, pr: &Principal, space: &str, uid: &str) -> Result<Located, ApiErr> {
    let sc = scope_for(app, pr, space)?;
    let sp = sc.sp.clone();
    let u = uid_of(uid).ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item"))?;
    let store = app.store.clone();
    blocking(move || {
        let m = store
            .get_uid(&u)
            .map_err(|e| from_core(e, &store))?
            .filter(|m| m.space == sp.id && !m.is_dir)
            .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such file"))?;
        sc.item_ok(&store, &m, false)?;
        let rel = store.path_of(m.id).map_err(|e| from_core(e, &store))?;
        let path = store
            .phys(&sp, &rel)
            .ok_or_else(|| err(StatusCode::BAD_REQUEST, "invalid_name", "bad path"))?;
        let meta_dir = store
            .meta_dir(&sp.volume)
            .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such volume"))?;
        Ok(Located {
            meta: m,
            root: sp.root.clone(),
            path,
            meta_dir,
        })
    })
    .await
}

pub(crate) fn media_headers(b: axum::http::response::Builder) -> axum::http::response::Builder {
    b.header("X-Content-Type-Options", "nosniff")
        .header(
            header::CONTENT_SECURITY_POLICY,
            "sandbox; default-src 'none'",
        )
        .header("Cross-Origin-Resource-Policy", "same-origin")
        // private: a shared cache must never serve one user's picture to another
        .header(header::CACHE_CONTROL, "private, max-age=300")
}

fn media_err(e: MediaErr) -> ApiErr {
    match e {
        MediaErr::Unsupported => err(
            StatusCode::UNSUPPORTED_MEDIA_TYPE,
            "unsupported",
            "no preview for this file",
        ),
        MediaErr::TooLarge => err(
            StatusCode::UNPROCESSABLE_ENTITY,
            "too_large",
            "the picture is too large to preview",
        ),
        MediaErr::Busy | MediaErr::Cancelled => busy(),
        MediaErr::Failed(_) => err(
            StatusCode::UNPROCESSABLE_ENTITY,
            "undecodable",
            "the file could not be decoded",
        ),
    }
}

fn pdf_err(e: crate::preview::office_pdf::PdfErr) -> ApiErr {
    use crate::preview::office_pdf::PdfErr;
    match e {
        PdfErr::Unsupported => err(
            StatusCode::UNSUPPORTED_MEDIA_TYPE,
            "unsupported",
            "no PDF preview for this file",
        ),
        PdfErr::TooLarge => err(
            StatusCode::PAYLOAD_TOO_LARGE,
            "too_large",
            "the file is too large for the PDF preview",
        ),
        PdfErr::Busy => busy(),
        PdfErr::Failed(_) => err(
            StatusCode::BAD_GATEWAY,
            "conversion_failed",
            "the document could not be converted",
        ),
    }
}

async fn jpeg_of(app: &Arc<App>, l: &Located, edge: u32) -> Result<Vec<u8>, ApiErr> {
    if l.meta.size > media::MAX_INPUT_BYTES {
        return Err(media_err(MediaErr::TooLarge));
    }
    let cancel = Arc::new(Cancel::new());
    let _guard = CancelOnDrop(cancel.clone());
    // the timeout only abandons the WAIT: a decode that already runs finishes (it is bounded by the caps)
    tokio::time::timeout(
        Duration::from_secs(20),
        app.media.jpeg(
            l.root.clone(),
            l.path.clone(),
            l.meta_dir.clone(),
            l.meta.hash.clone(),
            edge,
            cancel,
        ),
    )
    .await
    .map_err(|_| busy())?
    .map_err(media_err)
}

fn jpeg_response(bytes: Vec<u8>, etag: &str, headers: &HeaderMap) -> R {
    let quoted = format!("\"{etag}\"");
    let b = media_headers(Response::builder()).header(header::ETAG, &quoted);
    if headers
        .get(header::IF_NONE_MATCH)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v == quoted)
    {
        return b
            .status(StatusCode::NOT_MODIFIED)
            .body(axum::body::Body::empty())
            .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "response"));
    }
    b.status(StatusCode::OK)
        .header(header::CONTENT_TYPE, "image/jpeg")
        .header(header::CONTENT_LENGTH, bytes.len())
        .body(axum::body::Body::from(bytes))
        .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "response"))
}

fn etag_of(m: &Meta, edge: u32) -> String {
    format!(
        "{}-{edge}",
        m.hash
            .as_deref()
            .map_or_else(|| format!("r{}", m.content_rev), eri_files_core::model::hex)
    )
}

/// `GET /v1/files/{space}/items/{uid}/thumb?size=128|256|512`: a JPEG, from the cache or made now.
async fn thumb(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid)): Path<(String, String)>,
    Query(q): Q,
    headers: HeaderMap,
) -> R {
    let edge = q
        .get("size")
        .map_or(Some(256), |s| s.parse::<u32>().ok())
        .filter(|e| media::THUMB_SIZES.contains(e))
        .ok_or_else(|| {
            err(
                StatusCode::BAD_REQUEST,
                "bad_request",
                "size must be 128, 256 or 512",
            )
        })?;
    let l = locate(&app, &pr, &space, &uid).await?;
    if media::kind_of(&l.meta.name) != Kind::Image {
        return Err(media_err(MediaErr::Unsupported));
    }
    let bytes = jpeg_of(&app, &l, edge).await?;
    jpeg_response(bytes, &etag_of(&l.meta, edge), &headers)
}

/// `GET /v1/files/{space}/items/{uid}/preview`: what Space-bar shows. Images come back as a JPEG of at
/// most 1600 px (always re-encoded here); text and Markdown as the first 64 KiB of `text/plain`
/// (`X-Preview-Kind`, `X-Preview-Truncated`; the page renders Markdown with its own sanitizer). Other
/// files, binaries and PDF (no renderer in this build) are 415.
async fn preview(
    State(app): A,
    axum::Extension(pr): Pr,
    Path((space, uid)): Path<(String, String)>,
    Query(q): Q,
    headers: HeaderMap,
) -> R {
    let l = locate(&app, &pr, &space, &uid).await?;
    // `?format=pdf`: the page-for-page PDF of an office file (spec 1015); any error means "use the text preview"
    if q.get("format").map(String::as_str) == Some("pdf") {
        return crate::preview::office_pdf_response(&app, &pr, &space, &l, &headers)
            .await
            .map_err(pdf_err);
    }
    match media::kind_of(&l.meta.name) {
        Kind::Image => {
            let bytes = jpeg_of(&app, &l, media::PREVIEW_EDGE).await?;
            let mut r = jpeg_response(bytes, &etag_of(&l.meta, media::PREVIEW_EDGE), &headers)?;
            r.headers_mut().insert(
                "X-Preview-Kind",
                "image"
                    .parse()
                    .unwrap_or_else(|_| header::HeaderValue::from_static("image")),
            );
            Ok(r)
        }
        k @ (Kind::Text | Kind::Markdown) => {
            let _permit = tokio::time::timeout(Duration::from_secs(5), app.queries.acquire())
                .await
                .map_err(|_| busy())?
                .map_err(|_| busy())?;
            let (root, path) = (l.root.clone(), l.path.clone());
            let read = tokio::time::timeout(
                Duration::from_secs(5),
                blocking(move || {
                    eri_files_core::fsops::open_under(&root, &path)
                        .and_then(media::read_text)
                        .map_err(|_| err(StatusCode::NOT_FOUND, "not_found", "content missing"))
                }),
            )
            .await
            .map_err(|_| busy())??;
            let Some((text, truncated)) = read else {
                return Err(media_err(MediaErr::Unsupported));
            };
            media_headers(Response::builder())
                .status(StatusCode::OK)
                .header(header::CONTENT_TYPE, "text/plain; charset=utf-8")
                .header(
                    "X-Preview-Kind",
                    if k == Kind::Markdown {
                        "markdown"
                    } else {
                        "text"
                    },
                )
                .header("X-Preview-Truncated", if truncated { "1" } else { "0" })
                .body(axum::body::Body::from(text))
                .map_err(|_| err(StatusCode::INTERNAL_SERVER_ERROR, "internal", "response"))
        }
        // the browser renders a PDF itself (vendored pdf.js) from `/content`: the server never decodes one
        Kind::Pdf => Err(err(
            StatusCode::UNSUPPORTED_MEDIA_TYPE,
            "client_render",
            "PDF is rendered in the browser from the content route",
        )),
        Kind::Office(k) => {
            let etag = etag_of(&l.meta, 0);
            crate::preview::office_json(&app, &l, k, &etag, &headers)
                .await
                .map_err(media_err)
        }
        Kind::None => Err(media_err(MediaErr::Unsupported)),
    }
}
