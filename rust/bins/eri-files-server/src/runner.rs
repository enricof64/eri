// SPDX-License-Identifier: MPL-2.0
//! Background work, on plain threads (the store is blocking SQLite): the periodic scanner, the
//! pipeline workers and the nightly maintenance. All of it stops when `App::shutdown` is set.

use crate::App;
use eri_files_core::pipeline::{
    Chain, HttpOcr, LlmClassifier, Pipeline, PipelineCfg, RagApiIndexer, RulesClassifier,
};
use eri_files_core::scan::{ExternalPolicy, ScanOpts};
use eri_files_core::time::now_secs;
use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::thread::JoinHandle;
use std::time::Duration;

/// The pipeline the configuration describes. Stage 6 exists only when `ERI_FILES_STAGE6=on`.
pub fn build_pipeline(c: &crate::config::Config) -> Pipeline {
    let llm: Option<Box<dyn eri_files_core::pipeline::Classifier>> = c.llm_url.as_ref().map(|u| {
        Box::new(LlmClassifier {
            base_url: u.clone(),
            api_key: c.llm_key.clone(),
            model: c.llm_model.clone(),
            timeout: Duration::from_secs(120),
        }) as Box<dyn eri_files_core::pipeline::Classifier>
    });
    Pipeline {
        ocr: c.ocr_url.as_ref().map(|u| {
            Box::new(HttpOcr {
                base_url: u.clone(),
                timeout: Duration::from_secs(900),
            }) as Box<dyn eri_files_core::pipeline::Ocr>
        }),
        classifier: Box::new(Chain {
            rules: RulesClassifier::default(),
            llm,
        }),
        indexer: match (&c.rag_url, c.stage6) {
            (Some(u), true) => Some(Box::new(RagApiIndexer {
                base_url: u.clone(),
                token: c.rag_token.clone(),
                timeout: Duration::from_secs(180),
            })),
            _ => None,
        },
        cfg: PipelineCfg {
            review_threshold: c.review_threshold,
            ..PipelineCfg::default()
        },
    }
}

fn nap(app: &App, secs: u64) -> bool {
    for _ in 0..secs {
        if app.shutdown.load(Ordering::Relaxed) {
            return false;
        }
        std::thread::sleep(Duration::from_secs(1));
    }
    !app.shutdown.load(Ordering::Relaxed)
}

pub fn spawn(app: Arc<App>) -> Vec<JoinHandle<()>> {
    let mut hs = Vec::new();
    let pipe = Arc::new(build_pipeline(&app.cfg));
    if app.cfg.pipeline {
        for n in 0..app.cfg.workers {
            let (a, p) = (app.clone(), pipe.clone());
            hs.push(std::thread::spawn(move || {
                let _ = a.store.reset_running_jobs();
                let mut last_reconcile = std::time::Instant::now();
                while !a.shutdown.load(Ordering::Relaxed) {
                    match p.run_one(&a.store) {
                        Ok(true) => {}
                        Ok(false) => {
                            // idle: the first worker takes deleted and `.nobrain` documents out of the RAG (stage 6 only), once a minute
                            if n == 0 && last_reconcile.elapsed() >= Duration::from_secs(60) {
                                last_reconcile = std::time::Instant::now();
                                match p.reconcile_index(&a.store) {
                                    Ok(k) if k > 0 => {
                                        eri_obs::tracing::info!(
                                            removed = k,
                                            "documents removed from the index"
                                        );
                                    }
                                    Err(_) => eri_obs::tracing::warn!(
                                        kind = "reconcile",
                                        "index reconcile failed"
                                    ),
                                    _ => {}
                                }
                            }
                            if !nap(&a, 2) {
                                break;
                            }
                        }
                        Err(_) => {
                            eri_obs::tracing::error!(kind = "pipeline", "worker error");
                            if !nap(&a, 5) {
                                break;
                            }
                        }
                    }
                }
            }));
        }
    }
    if app.cfg.scan_interval_secs > 0 {
        let a = app.clone();
        hs.push(std::thread::spawn(move || {
            if !nap(&a, 30) {
                return;
            }
            loop {
                for sp in a.store.spaces() {
                    match a.store.scan_space(
                        &sp,
                        &ScanOpts {
                            enqueue: a.cfg.pipeline,
                            external: if a.cfg.external_report {
                                ExternalPolicy::Report
                            } else {
                                ExternalPolicy::Accept
                            },
                            ..ScanOpts::default()
                        },
                    ) {
                        Ok(r) => {
                            if r.created + r.modified + r.moved + r.deleted > 0
                                || r.guard_blocked > 0
                                || r.external_changes > 0
                            {
                                eri_obs::tracing::info!(
                                    created = r.created,
                                    modified = r.modified,
                                    moved = r.moved,
                                    deleted = r.deleted,
                                    guard_blocked = r.guard_blocked,
                                    external_changes = r.external_changes,
                                    "scan found changes made outside the server"
                                );
                            }
                        }
                        Err(_) => eri_obs::tracing::warn!(kind = "scan", "scan refused or failed"),
                    }
                }
                if !nap(&a, a.cfg.scan_interval_secs) {
                    break;
                }
            }
        }));
    }
    let a = app;
    hs.push(std::thread::spawn(move || {
        let mut last_day = -1_i64;
        while nap(&a, 60) {
            let now = now_secs();
            crate::sharelinks::sweep(&a, now);
            let day = now / 86_400;
            let hour = u32::try_from((now % 86_400) / 3600).unwrap_or(0);
            if day == last_day || hour != a.cfg.maintenance_hour_utc {
                continue;
            }
            last_day = day;
            maintenance(&a, day);
        }
    }));
    hs
}

/// Nightly: snapshot, version retention, trash purge, journal compaction, a 2% scrub.
pub fn maintenance(a: &App, day: i64) {
    if a.store.snapshot(14).is_err() {
        eri_obs::tracing::error!(kind = "snapshot", "snapshot failed");
    }
    for sp in a.store.spaces() {
        let v = a.store.prune_versions(&sp).unwrap_or_default();
        let t = a
            .store
            .purge_trash(&sp, a.cfg.store.trash_days)
            .unwrap_or_default();
        let j = a.store.compact_journal(&sp, 400).unwrap_or(0);
        let _ = a.store.purge_op_results(eri_files_core::OP_RESULT_DAYS);
        let s = a
            .store
            .verify(&sp, 0.02, u64::try_from(day).unwrap_or(0))
            .unwrap_or_default();
        eri_obs::tracing::info!(
            versions_removed = v.versions_removed,
            trash_removed = t.trash_removed,
            journal_compacted = j,
            scrub_checked = s.checked,
            scrub_changed = s.changed.len(),
            scrub_missing = s.missing.len(),
            "maintenance done"
        );
    }
    // abandoned resumable uploads: no activity for a day, both files together
    let n = crate::uploads::sweep(&a.store, &a.uploads);
    if n > 0 {
        eri_obs::tracing::info!(removed = n, "abandoned uploads removed");
    }
}
