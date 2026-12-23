// SPDX-License-Identifier: MPL-2.0
//! The single-writer guarantee, the export and rebuild commands, and `GET /v1/pim/export.zip`.

use crate::{App, Verified, detail};
use axum::extract::{Extension, State};
use axum::http::{StatusCode, header};
use axum::response::{IntoResponse, Response};
use deadpool_postgres::{Manager, ManagerConfig, Pool, RecyclingMethod, Runtime};
use eri_pim_core::mirror::{self, File};
use eri_pim_store::{Store, WRITER_LOCK_KEY};
use std::path::Path;
use tokio_postgres::NoTls;

/// A pool for the service (no TLS: the database sits on the internal network, as for the Python services).
pub fn pool(dsn: &str, max: usize) -> Result<Pool, String> {
    let cfg: tokio_postgres::Config = dsn
        .parse()
        .map_err(|_| "the database URL does not parse".to_string())?;
    Pool::builder(Manager::from_config(
        cfg,
        NoTls,
        ManagerConfig {
            recycling_method: RecyclingMethod::Fast,
        },
    ))
    .max_size(max.max(1))
    .runtime(Runtime::Tokio1)
    .build()
    .map_err(|e| e.to_string())
}

/// Take the single-writer lock: a session advisory lock on a dedicated connection that lives as long as the returned
/// guard. A second service (or a `rebuild`) on the same database gets `Err` and must not write. If the connection dies, the
/// lock is gone and the service must stop: `watch` does that.
pub struct WriterLock {
    client: tokio_postgres::Client,
}

pub async fn take_writer_lock(dsn: &str) -> Result<WriterLock, String> {
    let cfg: tokio_postgres::Config = dsn
        .parse()
        .map_err(|_| "the database URL does not parse".to_string())?;
    let (client, conn) = cfg
        .connect(NoTls)
        .await
        .map_err(|_| "cannot connect to the database".to_string())?;
    tokio::spawn(async move {
        let _ = conn.await;
    });
    let got: bool = client
        .query_one("SELECT pg_try_advisory_lock($1)", &[&WRITER_LOCK_KEY])
        .await
        .map_err(|_| "cannot take the writer lock".to_string())?
        .get(0);
    if !got {
        return Err("another eri-pim already holds the writer lock on this database".into());
    }
    Ok(WriterLock { client })
}

impl WriterLock {
    /// Check the lock connection is alive; the caller exits the process when it is not.
    pub async fn alive(&self) -> bool {
        self.client.query_one("SELECT 1", &[]).await.is_ok()
    }
}

/// `GET /v1/pim/export.zip`: the whole mirror in one zip. Service callers only: it holds every scope.
pub async fn export_zip(State(app): State<App>, h: Extension<Verified>) -> Response {
    if !app.enabled {
        return detail(404, "pim.disabled");
    }
    match &h.0.0 {
        Ok(a) if a.service => {}
        _ => return detail(403, "pim.service_only"),
    }
    match export_bytes(&app.store).await {
        Ok(b) => (
            StatusCode::OK,
            [
                (header::CONTENT_TYPE, "application/zip"),
                (
                    header::CONTENT_DISPOSITION,
                    "attachment; filename=\"eri-pim-export.zip\"",
                ),
            ],
            b,
        )
            .into_response(),
        Err(_) => detail(500, "pim.export_failed"),
    }
}

pub async fn export_bytes(store: &Store) -> Result<Vec<u8>, String> {
    let tree = store
        .load_tree(&crate::mirror_writer_now())
        .await
        .map_err(|e| e.to_string())?;
    let files = mirror::export(&tree).map_err(|e| e.to_string())?;
    mirror::to_zip(&files).map_err(|e| e.to_string())
}

/// What `rebuild` printed and decided.
#[derive(Debug)]
pub struct RebuildOutcome {
    pub people: usize,
    pub collections: usize,
    pub items: usize,
    /// every line of the report, one file each: nothing skipped is silent
    pub report_lines: Vec<String>,
    /// true when any file was skipped or substituted
    pub needs_attention: bool,
}

pub fn read_source(path: &Path) -> Result<Vec<File>, String> {
    if path.is_dir() {
        mirror::read_dir(path).map_err(|e| e.to_string())
    } else {
        let b = std::fs::read(path).map_err(|_| "cannot read the export".to_string())?;
        mirror::from_zip(&b).map_err(|e| e.to_string())
    }
}

/// Rebuild the database from a mirror (a folder or a zip). The schema must exist (the migration is the Python tooling's)
/// and be empty. The caller holds the writer lock.
pub async fn rebuild(
    store: &Store,
    files: &[File],
    accept_edited: bool,
    dry_run: bool,
) -> Result<RebuildOutcome, String> {
    let (tree, rep) = mirror::rebuild(files, accept_edited).map_err(|e| e.to_string())?;
    let mut lines = Vec::new();
    for (what, list) in [
        ("missing", &rep.missing),
        ("edited (checksum differs)", &rep.edited),
        ("edited 4.0 file (original used)", &rep.edited_rendering),
        (
            "restored from the 4.0 file, bytes differ",
            &rep.from_rendering,
        ),
        ("unparsable", &rep.unparsable),
        (
            "orphan (not listed in a manifest, not imported)",
            &rep.orphans,
        ),
    ] {
        for f in list.iter() {
            lines.push(format!("{what}: {f}"));
        }
    }
    let attention = !lines.is_empty();
    let st = if dry_run {
        eri_pim_store::mirror::RestoreStats {
            people: tree.brain_data.iter().map(|b| b.persons.len()).sum(),
            collections: tree.collections.len(),
            items: rep.restored,
        }
    } else {
        store.restore_tree(&tree).await.map_err(|e| e.to_string())?
    };
    Ok(RebuildOutcome {
        people: st.people,
        collections: st.collections,
        items: st.items,
        report_lines: lines,
        needs_attention: attention,
    })
}
