// SPDX-License-Identifier: MPL-2.0
//! Previews beyond pictures and text (F2b).
//!
//! * `office`: docx, xlsx, pptx, odt, ods, odp as bounded JSON, read-only, no macro or embedded object ever read.
//! * PDF is NOT here: it is rendered in the browser by a vendored pdf.js from `/content`, so the server never
//!   decodes a PDF (spec 0993).
//!
//! Authorization is the same as every other preview: the caller reaches this only through `browse::preview`, after
//! `locate` has checked the item belongs to a space the caller may read.

pub mod office;
pub mod office_pdf;

use crate::browse::{Located, media_headers};
use crate::media::MediaErr;
use axum::http::{HeaderMap, StatusCode, header};
use eri_files_core::namesearch::Cancel;
use std::sync::Arc;

pub(crate) async fn office_json(
    app: &Arc<crate::App>,
    l: &Located,
    kind: office::OfficeKind,
    etag: &str,
    headers: &HeaderMap,
) -> Result<axum::response::Response, MediaErr> {
    let quoted = format!("\"{etag}\"");
    let b = media_headers(axum::response::Response::builder())
        .header(header::ETAG, &quoted)
        .header("X-Preview-Kind", "office");
    if headers
        .get(header::IF_NONE_MATCH)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v == quoted)
    {
        return b
            .status(StatusCode::NOT_MODIFIED)
            .body(axum::body::Body::empty())
            .map_err(|_| MediaErr::Failed("response".into()));
    }
    if l.meta.size > office::MAX_FILE_BYTES {
        return Err(MediaErr::TooLarge);
    }
    let (root, path) = (l.root.clone(), l.path.clone());
    let cancel = Arc::new(Cancel::new());
    let _guard = crate::browse::CancelOnDrop(cancel.clone());
    let c2 = cancel.clone();
    let v = tokio::time::timeout(
        std::time::Duration::from_secs(30),
        app.media.run_bounded(cancel, move || {
            let f = eri_files_core::fsops::open_under(&root, &path)
                .map_err(|e| MediaErr::Failed(e.to_string()))?;
            office::render(f, kind, &c2)
        }),
    )
    .await
    .map_err(|_| MediaErr::Busy)??;
    let body = serde_json::to_vec(&v).map_err(|e| MediaErr::Failed(e.to_string()))?;
    b.status(StatusCode::OK)
        .header(header::CONTENT_TYPE, "application/json")
        .header(header::CONTENT_LENGTH, body.len())
        .body(axum::body::Body::from(body))
        .map_err(|_| MediaErr::Failed("response".into()))
}

/// `GET .../preview?format=pdf` for an office file: the PDF the document editor made of it (spec 1015), from the cache or converted
/// now. The caller has already passed the read check (`locate`). Every error means "keep the text preview".
pub(crate) async fn office_pdf_response(
    app: &Arc<crate::App>,
    pr: &Arc<crate::auth::Principal>,
    space: &str,
    l: &Located,
    headers: &HeaderMap,
) -> Result<axum::response::Response, office_pdf::PdfErr> {
    use office_pdf::{PdfErr, cache_key, cache_path};
    let w = app
        .wopi
        .as_ref()
        .filter(|w| w.cfg.preview)
        .ok_or(PdfErr::Unsupported)?;
    let ext = office_pdf::ext_of(&l.meta.name).ok_or(PdfErr::Unsupported)?;
    let key = cache_key(
        &l.meta.uid,
        l.meta.hash.as_deref(),
        l.meta.content_rev,
        l.meta.size,
        &ext,
    );
    let quoted = format!("\"{key}\"");
    let reply = |pdf: Vec<u8>| {
        let b = media_headers(axum::response::Response::builder())
            .header(header::ETAG, &quoted)
            .header("X-Preview-Kind", "office-pdf");
        if headers
            .get(header::IF_NONE_MATCH)
            .and_then(|v| v.to_str().ok())
            .is_some_and(|v| v == quoted)
        {
            return b
                .status(StatusCode::NOT_MODIFIED)
                .body(axum::body::Body::empty())
                .map_err(|_| PdfErr::Failed("response".into()));
        }
        b.status(StatusCode::OK)
            .header(header::CONTENT_TYPE, "application/pdf")
            .header(header::CONTENT_LENGTH, pdf.len())
            .body(axum::body::Body::from(pdf))
            .map_err(|_| PdfErr::Failed("response".into()))
    };
    let cp = cache_path(&l.meta_dir, &key);
    let cached = tokio::task::spawn_blocking(move || std::fs::read(cp).ok())
        .await
        .ok()
        .flatten()
        .filter(|b| office_pdf::looks_like_pdf(b));
    if let Some(b) = cached {
        return reply(b);
    }
    if l.meta.size > w.cfg.preview_max_bytes {
        return Err(PdfErr::TooLarge);
    }
    if w.cfg.deny_nobrain {
        let (st, m) = (app.store.clone(), l.meta.clone());
        if tokio::task::spawn_blocking(move || st.is_nobrain(&m).unwrap_or(true))
            .await
            .unwrap_or(true)
        {
            return Err(PdfErr::Unsupported);
        }
    }
    let now = eri_files_core::time::now_secs();
    if w.pdf.recently_failed(&key, now) {
        return Err(PdfErr::Failed("failed a moment ago".into()));
    }
    let _slot = tokio::time::timeout(office_pdf::SLOT_WAIT, w.pdf.slots.acquire())
        .await
        .map_err(|_| PdfErr::Busy)?
        .map_err(|_| PdfErr::Busy)?;
    let timeout = w.cfg.preview_timeout;
    // a read-only token for the editor's one fetch, bound to this person, space and file; it dies soon after the conversion's limit
    let tok = w
        .tokens
        .mint(
            crate::wopi::Session {
                pr: pr.clone(),
                space: space.to_owned(),
                uid: l.meta.uid,
                write: false,
                exp: now + i64::try_from(timeout.as_secs()).unwrap_or(30) + 30,
            },
            now,
        )
        .ok_or(PdfErr::Busy)?;
    let src = format!(
        "{}/wopi/files/{}/preview-source?access_token={tok}",
        w.cfg.public_url,
        crate::api::uuid_str(&l.meta.uid)
    );
    // the editor keys its own conversions: ours is content-based, letters, digits and dashes only
    let (body, auth) = office_pdf::build_request(
        &ext,
        &format!("eri{key}"),
        &src,
        w.cfg.preview_jwt_secret.as_ref().map(|s| s.0.as_str()),
    );
    let editor = w.cfg.editor_url.clone();
    let job = tokio::task::spawn_blocking(move || {
        office_pdf::convert_blocking(&editor, timeout, (&body, auth.as_deref()))
    });
    let done = tokio::time::timeout(timeout + std::time::Duration::from_secs(2), job).await;
    match done {
        Ok(Ok(Ok(pdf))) => {
            let (md, k2, p2) = (l.meta_dir.clone(), key.clone(), pdf.clone());
            let _ = tokio::task::spawn_blocking(move || office_pdf::store(&md, &k2, &p2)).await;
            reply(pdf)
        }
        other => {
            w.pdf.note_failed(&key, now);
            let why = match other {
                Ok(Ok(Err(e))) => e,
                Ok(_) => "the conversion task failed".to_owned(),
                Err(_) => "the conversion timed out".to_owned(),
            };
            // the reason carries no URL and no name (the client of the editor never puts one in its errors)
            eri_obs::tracing::warn!(event = "office_pdf_failed", reason = %why, "office PDF preview failed");
            Err(PdfErr::Failed(why))
        }
    }
}
