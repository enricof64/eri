// SPDX-License-Identifier: MPL-2.0
//! The plain-file mirror writer: keeps `ERI_PIM_EXPORT_DIR` current. It runs in the single writer, driven by the change
//! log (`sync_seq` against `export_state`) and by the Brain-data write counter; it writes only what changed, each file
//! atomically (`eri_pim_core::mirror::apply`).

use crate::{App, MirrorShared};
use eri_pim_core::mirror;
use eri_pim_store::Store;
use std::path::Path;
use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};

fn now_rfc3339() -> String {
    crate::mirror_writer_now()
}

/// Write the mirror if anything is behind. Returns whether it wrote.
pub async fn sync_once(
    store: &Store,
    dir: &Path,
    shared: &MirrorShared,
    force: bool,
) -> Result<bool, String> {
    let states = store.collection_states().await.map_err(|e| e.to_string())?;
    let writes = shared.brain_writes.load(Ordering::SeqCst);
    let behind = force
        || states.iter().any(|s| s.sync_seq > s.exported_seq)
        || writes != shared.brain_exported.load(Ordering::SeqCst);
    if !behind {
        return Ok(false);
    }
    let tree = store
        .load_tree(&now_rfc3339())
        .await
        .map_err(|e| e.to_string())?;
    let files = mirror::export(&tree).map_err(|e| e.to_string())?;
    let d = dir.to_path_buf();
    tokio::task::spawn_blocking(move || mirror::apply(&d, &files))
        .await
        .map_err(|e| e.to_string())?
        .map_err(|e| e.to_string())?;
    for s in &states {
        store
            .mark_exported(&s.kind, &s.key, s.sync_seq, None)
            .await
            .map_err(|e| e.to_string())?;
    }
    for b in &tree.brain_data {
        store
            .mark_exported("brain_data", &b.scope, writes as i64, None)
            .await
            .map_err(|e| e.to_string())?;
    }
    shared.brain_exported.store(writes, Ordering::SeqCst);
    if shared.brain_writes.load(Ordering::SeqCst) == writes
        && let Ok(mut d) = shared.brain_dirty_since.lock()
    {
        *d = None;
    }
    if let Ok(mut t) = shared.last_ok.lock() {
        *t = Some(Instant::now());
    }
    if let Ok(mut e) = shared.last_error.lock() {
        *e = None;
    }
    Ok(true)
}

/// The loop of the service: wakes on a write and every `interval`. The first pass always writes (the files may be older
/// than the database after a restart or a restore).
pub async fn run(app: App, interval: Duration) {
    let Some(dir) = app.export_dir.clone() else {
        return;
    };
    let mut first = true;
    loop {
        match sync_once(&app.store, &dir, &app.mirror, first).await {
            Ok(wrote) => {
                if wrote {
                    eri_obs::tracing::info!("mirror written");
                }
                first = false;
                if !wrote && let Ok(mut t) = app.mirror.last_ok.lock() {
                    *t = Some(Instant::now());
                }
            }
            Err(_) => {
                // the reason is kept for /health (a database or disk error text, never a value of a card)
                if let Ok(mut e) = app.mirror.last_error.lock() {
                    *e = Some("the mirror could not be written".into());
                }
                eri_obs::tracing::error!("mirror write failed");
            }
        }
        let _ = tokio::time::timeout(interval, app.mirror.wake.notified()).await;
    }
}
