// SPDX-License-Identifier: MPL-2.0
//! `eri-files`: the server and its commands.
//!
//!     eri-files serve                          run the server (ERI_FILES_* variables, docs/dev/eri-files.md)
//!     eri-files health                         exit 0 when the listen socket answers /health
//!     eri-files space-add --name N --scope S [--kind personal|family|work] [--volume V] [--quota-gb G] [--dir PATH]
//!     eri-files space-move --space N --to-volume V [--dry-run] [--verify]   re-home a space (server stopped)
//!     eri-files adopt --space N --dir PATH [--scope S] [--volume V] [--no-hash] [--pipeline]
//!                                              index an existing folder IN PLACE; the folder is only read
//!     eri-files scan --space N                 look for changes made outside the server
//!     eri-files rebuild                        recreate the index from the trees (new epoch, ids kept)
//!     eri-files export --space N --to DIR [--sidecar]
//!     eri-files verify --space N [--fraction 0.02]
//!     eri-files snapshot                       the daily snapshot, now
//!     eri-files device-add --name N --scope S  a device token (shown once)
//!     eri-files devices-expiring [--days 30]   live devices that run out soon (id, scope, expiry; never a token)
//!     eri-files identity-import --file FILE [--apply]   attach the identities an import wrote (dry run without --apply)
//!     eri-files relink-seed --file FILE --mirror-dir DIR [--apply]   text cache + ledger for relinked documents (dry run without --apply)
//!     eri-files golden-check --ids FILE --work DIR [--shares TSV]   the cutover href test (private doc_id list)
//!     eri-files gen-corpus --out DIR [--count 200] [--seed 42]
//!     eri-files eval-classify --dir DIR --labels-template CSV        the sheet to fill in (one row per file)
//!     eri-files eval-classify --dir DIR --labels CSV --work DIR [--seed-correspondents]
//!
//! Nothing here moves, renames or deletes a file of a user's tree: the tree is only ever read, except
//! by a commit that a client asked for.

use eri_config::Env;
use eri_files_core::scan::ScanOpts;
use eri_files_core::{Store, maint};
use eri_files_server::config::Config;
use eri_files_server::{App, corpus, golden, router, runner};
use eri_obs::tracing::{error, info, warn};
use std::collections::HashMap;
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;
use std::sync::atomic::Ordering;

const SERVICE: &str = "eri-files";

struct Args {
    cmd: String,
    kv: HashMap<String, String>,
    flags: Vec<String>,
}

impl Args {
    fn parse() -> Args {
        let mut it = std::env::args().skip(1);
        let cmd = it.next().unwrap_or_default();
        let (mut kv, mut flags) = (HashMap::new(), Vec::new());
        let rest: Vec<String> = it.collect();
        let mut i = 0;
        while i < rest.len() {
            if let Some(k) = rest[i].strip_prefix("--") {
                if rest.get(i + 1).is_some_and(|v| !v.starts_with("--")) {
                    kv.insert(k.to_owned(), rest[i + 1].clone());
                    i += 1;
                } else {
                    flags.push(k.to_owned());
                }
            }
            i += 1;
        }
        Args { cmd, kv, flags }
    }
    fn get(&self, k: &str) -> Result<&str, String> {
        self.kv
            .get(k)
            .map(String::as_str)
            .ok_or_else(|| format!("--{k} is required"))
    }
    fn flag(&self, k: &str) -> bool {
        self.flags.iter().any(|f| f == k)
    }
}

fn main() -> ExitCode {
    eri_obs::init(SERVICE);
    let a = Args::parse();
    match run(&a) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("{SERVICE}: {e}");
            ExitCode::from(1)
        }
    }
}

fn open(cfg: &Config) -> Result<Arc<Store>, String> {
    let s = Store::open(cfg.volumes.clone(), cfg.store.clone()).map_err(|e| e.to_string())?;
    // a device without an expiry (an older build wrote it) gets one: nothing stays a permanent credential
    if let Ok(n) = s.repair_device_expiry()
        && n > 0
    {
        eprintln!("eri-files: {n} device(s) without an expiry were given one");
    }
    Ok(Arc::new(s))
}

fn run(a: &Args) -> Result<(), String> {
    match a.cmd.as_str() {
        "--version" | "version" => {
            println!("{SERVICE} {}", env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        "gen-corpus" => {
            let n: usize =
                a.kv.get("count")
                    .and_then(|c| c.parse().ok())
                    .unwrap_or(200);
            let seed: u64 = a.kv.get("seed").and_then(|c| c.parse().ok()).unwrap_or(42);
            corpus::generate(&PathBuf::from(a.get("out")?), n, seed).map_err(|e| e.to_string())?;
            println!("wrote {n} documents and labels.csv");
            Ok(())
        }
        "golden-check" => {
            let cfg = Config::from_source(&[("ERI_FILES_VOLUMES", "golden=/unused")][..])?;
            let shares = a.kv.get("shares").map(PathBuf::from);
            let r = golden::run(
                &PathBuf::from(a.get("ids")?),
                &PathBuf::from(a.get("work")?),
                &cfg,
                shares.as_deref(),
            )?;
            println!(
                "GOLDEN ids={} identical={} missing={} extra_visible={} under_mounts={} skipped_non_utf8={} propfinds={} without_etag_or_mtime={}",
                r.ids,
                r.identical,
                r.missing,
                r.extra,
                r.under_mounts,
                r.skipped_non_utf8,
                r.propfinds,
                r.without_etag_or_mtime
            );
            if r.missing > 0 {
                return Err(
                    "the compat root does NOT reproduce every doc_id: do not cut over".into(),
                );
            }
            Ok(())
        }
        "eval-classify" if a.kv.contains_key("labels-template") => {
            let n = corpus::labels_template(
                &PathBuf::from(a.get("dir")?),
                &PathBuf::from(a.get("labels-template")?),
            )
            .map_err(|e| e.to_string())?;
            println!(
                "wrote a sheet with {n} files: fill the doc_type and correspondent columns, then run eval-classify --labels"
            );
            Ok(())
        }
        "eval-classify" => {
            let layered = LayeredEnv(vec![("ERI_FILES_VOLUMES".into(), "eval=/unused".into())]);
            let cfg = Config::from_source(&layered)?;
            let e = corpus::evaluate(
                &PathBuf::from(a.get("dir")?),
                &PathBuf::from(a.get("labels")?),
                &PathBuf::from(a.get("work")?),
                &cfg,
                a.flag("seed-correspondents"),
            )?;
            let pct = |n: usize| {
                if e.total == 0 {
                    0.0
                } else {
                    100.0 * n as f64 / e.total as f64
                }
            };
            println!(
                "EVAL documents={} doc_type_correct={} ({:.1}%) correspondent_correct={} ({:.1}%) in_review={} not_read={} tree_changed={}",
                e.total,
                e.type_ok,
                pct(e.type_ok),
                e.corr_ok,
                pct(e.corr_ok),
                e.review,
                e.unread,
                e.tree_changed
            );
            for (t, n, ok) in &e.per_type {
                println!("  {t}: {ok}/{n}");
            }
            if e.tree_changed > 0 {
                return Err(
                    "the folder changed during the evaluation: this must never happen".into(),
                );
            }
            Ok(())
        }
        _ => run_store(a),
    }
}

/// Process environment plus fixed overrides.
struct LayeredEnv(Vec<(String, String)>);
impl eri_config::Source for LayeredEnv {
    fn raw(&self, key: &str) -> Option<String> {
        self.0
            .iter()
            .find(|(k, _)| k == key)
            .map(|(_, v)| v.clone())
            .or_else(|| Env.raw(key))
    }
}

fn run_store(a: &Args) -> Result<(), String> {
    let cfg = Config::from_source(&Env)?;
    match a.cmd.as_str() {
        "serve" => serve(cfg),
        "health" => {
            let addr = cfg.listen.replace("0.0.0.0", "127.0.0.1");
            let r = eri_files_core::httpc::request(
                "GET",
                &format!("http://{addr}/health"),
                &[],
                b"",
                std::time::Duration::from_secs(3),
                1024,
            )?;
            if r.status == 200 {
                Ok(())
            } else {
                Err(format!("health answered {}", r.status))
            }
        }
        "space-add" => {
            let s = open(&cfg)?;
            let vol =
                a.kv.get("volume")
                    .cloned()
                    .unwrap_or_else(|| cfg.volumes[0].0.clone());
            let quota =
                a.kv.get("quota-gb")
                    .and_then(|g| g.parse::<u64>().ok())
                    .map(|g| g * 1024 * 1024 * 1024);
            let dir = a.kv.get("dir").map(PathBuf::from);
            let sp = s
                .add_space_at(
                    a.get("name")?,
                    a.kv.get("kind").map_or("personal", String::as_str),
                    a.get("scope")?,
                    &vol,
                    quota,
                    dir.as_deref(),
                )
                .map_err(|e| e.to_string())?;
            println!(
                "space `{}` ready (scope {}, epoch {})",
                sp.name, sp.scope, sp.epoch
            );
            Ok(())
        }
        "space-move" => {
            let s = open(&cfg)?;
            let opts = eri_files_core::MoveOpts {
                dry_run: a.flag("dry-run"),
                verify: a.flag("verify"),
            };
            let r = s
                .move_space(a.get("space")?, a.get("to-volume")?, opts)
                .map_err(|e| e.to_string())?;
            println!("SPACE-MOVE {r}");
            Ok(())
        }
        "adopt" => {
            let s = open(&cfg)?;
            let name = a.get("space")?;
            let vol =
                a.kv.get("volume")
                    .cloned()
                    .unwrap_or_else(|| cfg.volumes[0].0.clone());
            let scope = a.kv.get("scope").map_or(name, String::as_str);
            let sp = s
                .add_space_at(
                    name,
                    "personal",
                    scope,
                    &vol,
                    None,
                    Some(&PathBuf::from(a.get("dir")?)),
                )
                .map_err(|e| e.to_string())?;
            let t = std::time::Instant::now();
            let r = s
                .scan_space(
                    &sp,
                    &ScanOpts {
                        hash: !a.flag("no-hash"),
                        guard: false,
                        enqueue: a.flag("pipeline"),
                        ..ScanOpts::default()
                    },
                )
                .map_err(|e| e.to_string())?;
            println!(
                "ADOPT files={} dirs={} bytes={} hashed_bytes={} symlinks_skipped={} non_utf8_skipped={} collisions={} secs={:.2} peak_rss_mib={:.1}",
                r.files,
                r.dirs,
                r.bytes,
                r.hashed_bytes,
                r.symlinks_skipped,
                r.non_utf8_skipped,
                r.collisions.len(),
                t.elapsed().as_secs_f64(),
                peak_rss_mib()
            );
            Ok(())
        }
        "scan" => {
            let s = open(&cfg)?;
            let sp = s.space(a.get("space")?).ok_or("no such space")?;
            let r = s
                .scan_space(&sp, &ScanOpts::default())
                .map_err(|e| e.to_string())?;
            println!(
                "SCAN created={} modified={} moved={} deleted={} unchanged={} guard_blocked={}",
                r.created, r.modified, r.moved, r.deleted, r.unchanged, r.guard_blocked
            );
            Ok(())
        }
        "rebuild" => {
            let (_s, r) = maint::rebuild(cfg.volumes.clone(), cfg.store.clone())
                .map_err(|e| e.to_string())?;
            println!(
                "REBUILD spaces={} files={} ids_reused={} docs_restored={} old_index={}",
                r.spaces,
                r.scan.files,
                r.ids_reused,
                r.docs_restored,
                r.old_db
                    .map_or_else(|| "-".into(), |p| p.display().to_string())
            );
            Ok(())
        }
        "export" => {
            let s = open(&cfg)?;
            let sp = s.space(a.get("space")?).ok_or("no such space")?;
            let r = s
                .export_space(&sp, &PathBuf::from(a.get("to")?), a.flag("sidecar"))
                .map_err(|e| e.to_string())?;
            println!(
                "EXPORT files={} dirs={} bytes={} mismatches={}",
                r.files,
                r.dirs,
                r.bytes,
                r.mismatches.len()
            );
            if r.mismatches.is_empty() {
                Ok(())
            } else {
                Err("some exported files differ from the index".into())
            }
        }
        "verify" => {
            let s = open(&cfg)?;
            let sp = s.space(a.get("space")?).ok_or("no such space")?;
            let f: f64 =
                a.kv.get("fraction")
                    .and_then(|f| f.parse().ok())
                    .unwrap_or(1.0);
            let r = s.verify(&sp, f, 0).map_err(|e| e.to_string())?;
            println!(
                "VERIFY checked={} ok={} changed={} missing={}",
                r.checked,
                r.ok,
                r.changed.len(),
                r.missing.len()
            );
            if r.changed.is_empty() && r.missing.is_empty() {
                Ok(())
            } else {
                Err("differences found".into())
            }
        }
        "reindex-names" => {
            // recompute every filename search key (after a change of the folding, or to be sure)
            let s = open(&cfg)?;
            s.force_reindex_names().map_err(|e| e.to_string())?;
            println!(
                "REINDEX-NAMES inconsistent_after={}",
                s.names_inconsistent().map_err(|e| e.to_string())?
            );
            Ok(())
        }
        "snapshot" => {
            let s = open(&cfg)?;
            println!("{}", s.snapshot(14).map_err(|e| e.to_string())?.display());
            Ok(())
        }
        "identity-import" => {
            let s = open(&cfg)?;
            let text = std::fs::read_to_string(a.get("file")?).map_err(|_| "file unreadable")?;
            let apply = a.flag("apply");
            println!("mode={}", if apply { "apply" } else { "dry-run" });
            for (k, v) in eri_files_server::identity_import::run(&s, &text, apply) {
                println!("{k}={v}");
            }
            Ok(())
        }
        "relink-seed" => {
            let s = open(&cfg)?;
            let text = std::fs::read_to_string(a.get("file")?).map_err(|_| "file unreadable")?;
            let apply = a.flag("apply");
            println!("mode={}", if apply { "apply" } else { "dry-run" });
            for (k, v) in eri_files_core::seed::run(
                &s,
                &text,
                std::path::Path::new(a.get("mirror-dir")?),
                apply,
            ) {
                println!("{k}={v}");
            }
            Ok(())
        }
        "devices-expiring" => {
            let s = open(&cfg)?;
            let days: i64 = a.kv.get("days").and_then(|d| d.parse().ok()).unwrap_or(30);
            let list = s
                .devices_expiring(days * 86_400)
                .map_err(|e| e.to_string())?;
            println!("devices_expiring={}", list.len());
            for (id, name, scope, exp) in list {
                println!("id={id} name={name} scope={scope} expires={exp}");
            }
            Ok(())
        }
        "device-add" => {
            let s = open(&cfg)?;
            let tok = eri_files_server::auth::new_token().map_err(|e| e.to_string())?;
            s.add_device(a.get("name")?, a.get("scope")?, &tok)
                .map_err(|e| e.to_string())?;
            println!("{tok}");
            Ok(())
        }
        other => Err(format!(
            "unknown command `{other}` (see the header of main.rs / docs/dev/eri-files.md)"
        )),
    }
}

/// Peak resident set of this process (VmHWM), in MiB.
fn peak_rss_mib() -> f64 {
    std::fs::read_to_string("/proc/self/status")
        .ok()
        .and_then(|s| {
            s.lines()
                .find(|l| l.starts_with("VmHWM:"))
                .and_then(|l| l.split_whitespace().nth(1)?.parse::<f64>().ok())
        })
        .map_or(0.0, |kb| kb / 1024.0)
}

fn serve(cfg: Config) -> Result<(), String> {
    let store = open(&cfg)?;
    let caps: Vec<String> = cfg
        .volumes
        .iter()
        .map(|(n, _)| {
            format!(
                "{n}:{}",
                if store.volume_caps(n).is_some_and(|c| c.reflink) {
                    "reflink"
                } else {
                    "copy"
                }
            )
        })
        .collect();
    let resolved = store.recover().map_err(|e| e.to_string())?;
    let compat = cfg.compat()?;
    let app = Arc::new(App::new(store.clone(), cfg.clone(), compat));
    info!(
        volumes = caps.join(","),
        recovered_commits = resolved,
        pipeline = cfg.pipeline,
        stage6 = cfg.stage6,
        "eri-files starting"
    );
    if cfg.stage6 {
        warn!(
            "stage 6 (RAG writer) is ON: it must be on only after the cutover from Nextcloud and Paperless"
        );
    }
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(cfg.runtime_threads)
        .max_blocking_threads(cfg.blocking_threads)
        .enable_all()
        .build()
        .map_err(|e| e.to_string())?;
    let handles = runner::spawn(app.clone());
    let res: Result<(), String> = rt.block_on(async {
        let main_l = tokio::net::TcpListener::bind(&cfg.listen)
            .await
            .map_err(|e| format!("bind {}: {e}", cfg.listen))?;
        let mut tasks = tokio::task::JoinSet::new();
        let (a1, f1) = (app.clone(), app.shutdown.clone());
        tasks.spawn(async move {
            axum::serve(
                main_l,
                router(a1, false).into_make_service_with_connect_info::<std::net::SocketAddr>(),
            )
            .with_graceful_shutdown(shutdown(f1))
            .await
        });
        if let Some(addr) = &cfg.internal_listen {
            if !listen_is_loopback(addr) {
                warn!(
                    kind = "internal_listen",
                    "ERI_FILES_INTERNAL_LISTEN is {addr}, not a loopback address: a trusted identity header is accepted there, keep it off any network a client can reach"
                );
            }
            let l = tokio::net::TcpListener::bind(addr)
                .await
                .map_err(|e| format!("bind {addr}: {e}"))?;
            let (a2, f2) = (app.clone(), app.shutdown.clone());
            tasks.spawn(async move {
                axum::serve(
                    l,
                    router(a2, true).into_make_service_with_connect_info::<std::net::SocketAddr>(),
                )
                .with_graceful_shutdown(shutdown(f2))
                .await
            });
        }
        info!("listening");
        while let Some(r) = tasks.join_next().await {
            if let Ok(Err(e)) = r {
                error!(kind = "serve", "listener stopped: {}", e);
            }
        }
        Ok(())
    });
    app.shutdown.store(true, Ordering::Relaxed);
    for h in handles {
        let _ = h.join();
    }
    res
}

async fn shutdown(flag: Arc<std::sync::atomic::AtomicBool>) {
    use tokio::signal::unix::{SignalKind, signal};
    let (Ok(mut t), Ok(mut i)) = (
        signal(SignalKind::terminate()),
        signal(SignalKind::interrupt()),
    ) else {
        return;
    };
    tokio::select! { _ = t.recv() => {}, _ = i.recv() => {} }
    flag.store(true, Ordering::Relaxed);
}

/// True when the listen address is `127.0.0.0/8` or `::1` (or a name that is `localhost`).
pub(crate) fn listen_is_loopback(addr: &str) -> bool {
    let host = addr
        .rsplit_once(':')
        .map_or(addr, |(h, _)| h)
        .trim_start_matches('[')
        .trim_end_matches(']');
    if host.eq_ignore_ascii_case("localhost") {
        return true;
    }
    host.parse::<std::net::IpAddr>()
        .is_ok_and(|ip| ip.is_loopback())
}

#[cfg(test)]
mod listen_tests {
    use super::listen_is_loopback as l;

    #[test]
    fn loopback_only() {
        assert!(l("127.0.0.1:8081"));
        assert!(l("[::1]:8081"));
        assert!(l("localhost:8081"));
        assert!(!l("0.0.0.0:8081"));
        assert!(!l("192.0.2.7:8081"));
        assert!(!l("[::]:8081"));
    }
}
