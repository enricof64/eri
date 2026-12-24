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
