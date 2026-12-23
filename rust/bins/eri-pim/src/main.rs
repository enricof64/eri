// SPDX-License-Identifier: MPL-2.0
//! `eri-pim`: the ERI PIM service and its commands.
//!
//! ```text
//! eri-pim serve                                   the service (API listener, DAV placeholder, mirror writer)
//! eri-pim provision <scope>                       give a person a default address book (idempotent)
//! eri-pim export --out FILE.zip                   the whole mirror as one zip
//! eri-pim rebuild <folder|zip> [--accept-edited] [--dry-run]   rebuild an EMPTY database from a mirror
//! ```
//!
//! Variables: `ERI_PIM_DATABASE_URL` (or `_FILE`), `ERI_PIM_ENABLED` (flag, off), `ERI_PIM_API_LISTEN` (default
//! `127.0.0.1:8800`), `ERI_PIM_DAV_LISTEN` (default `127.0.0.1:8801`, a placeholder), `ERI_PIM_EXPORT_DIR`,
//! `ERI_PIM_EXPORT_MAX_LAG` (300 s), `ERI_PIM_EXPORT_INTERVAL` (5 s), `ERI_PIM_DEFAULT_CC` (digits, e.g. 39).
//! The service never runs DDL and exits if another writer holds the lock.

use eri_config::Env;
use eri_pim_server::{
    App, MirrorShared, admin, dav_placeholder, mirror_writer, router, system_clock,
};
use eri_pim_store::Store;
use std::process::ExitCode;
use std::sync::Arc;
use std::time::Duration;

const SERVICE: &str = "eri-pim";

fn dsn() -> Result<String, String> {
    eri_config::secret(&Env, "ERI_PIM_DATABASE_URL")
        .map_err(|e| e.to_string())?
        .ok_or_else(|| "ERI_PIM_DATABASE_URL is not set".to_string())
}

fn store(dsn: &str) -> Result<Store, String> {
    Ok(Store::new(
        admin::pool(dsn, 8)?,
        &eri_config::get_or(&Env, "ERI_PIM_DEFAULT_CC", ""),
    ))
}

async fn serve() -> Result<(), String> {
    let dsn = dsn()?;
    let lock = admin::take_writer_lock(&dsn).await?;
    let store = store(&dsn)?;
    store.check_schema().await.map_err(|e| e.to_string())?;
    let enabled = eri_config::flag(&Env, "ERI_PIM_ENABLED")
        && store.flag_enabled().await.map_err(|e| e.to_string())?;
    let app = App {
        store,
        enabled,
        clock: system_clock(),
        mirror: Arc::new(MirrorShared::default()),
        export_dir: eri_config::get(&Env, "ERI_PIM_EXPORT_DIR").map(Into::into),
        export_max_lag_secs: eri_config::parse_or(&Env, "ERI_PIM_EXPORT_MAX_LAG", 300.0f64)
            .map_err(|e| e.to_string())?,
    };
    let interval = Duration::from_secs(
        eri_config::parse_or(&Env, "ERI_PIM_EXPORT_INTERVAL", 5u64).map_err(|e| e.to_string())?,
    );
    let api = eri_config::get_or(&Env, "ERI_PIM_API_LISTEN", "127.0.0.1:8800");
    let dav = eri_config::get_or(&Env, "ERI_PIM_DAV_LISTEN", "127.0.0.1:8801");
    let l_api = tokio::net::TcpListener::bind(&api)
        .await
        .map_err(|e| format!("bind {api}: {e}"))?;
    let l_dav = tokio::net::TcpListener::bind(&dav)
        .await
        .map_err(|e| format!("bind {dav}: {e}"))?;
    eri_obs::tracing::info!(enabled, "listening");
    if enabled {
        tokio::spawn(mirror_writer::run(app.clone(), interval));
    }
    // the lock lives on its own connection: if that connection is lost another writer could start, so stop
    let guard = tokio::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_secs(10)).await;
            if !lock.alive().await {
                eri_obs::tracing::error!("the writer lock connection is lost: stopping");
                std::process::exit(2);
            }
        }
    });
    let a = axum::serve(l_api, router(app));
    let d = axum::serve(l_dav, dav_placeholder());
    tokio::select! {
        r = a => r.map_err(|e| e.to_string()),
        r = d => r.map_err(|e| e.to_string()),
        _ = guard => Err("the writer-lock watcher stopped".into()),
    }
}

async fn command(args: &[String]) -> Result<u8, String> {
    let dsn = dsn()?;
    let store = store(&dsn)?;
    store.check_schema().await.map_err(|e| e.to_string())?;
    // `export` only reads (one consistent snapshot) and may run beside the service, so a backup job can use it; `provision` and
    // `rebuild` write and take the writer lock, which a running service holds
    let _lock = if matches!(
        args.first().map(String::as_str),
        Some("provision" | "rebuild")
    ) {
        Some(admin::take_writer_lock(&dsn).await?)
    } else {
        None
    };
    match args.first().map(String::as_str) {
        Some("provision") => {
            let scope = args.get(1).ok_or("usage: eri-pim provision <scope>")?.to_lowercase();
            let id = store.provision_scope(&scope).await.map_err(|e| e.to_string())?;
            println!("address book {id} ready for the scope");
            Ok(0)
        }
        Some("export") => {
            let out = args.iter().position(|a| a == "--out").and_then(|i| args.get(i + 1)).ok_or("usage: eri-pim export --out FILE.zip")?;
            let b = admin::export_bytes(&store).await?;
            std::fs::write(out, &b).map_err(|_| "cannot write the zip".to_string())?;
            println!("exported {} bytes", b.len());
            Ok(0)
        }
        Some("rebuild") => {
            let src = args.get(1).ok_or("usage: eri-pim rebuild <folder|zip> [--accept-edited] [--dry-run]")?;
            let files = admin::read_source(std::path::Path::new(src))?;
            let o = admin::rebuild(&store, &files, args.iter().any(|a| a == "--accept-edited"), args.iter().any(|a| a == "--dry-run")).await?;
            for l in &o.report_lines {
                println!("{l}");
            }
            println!("{} people, {} collections, {} items{}", o.people, o.collections, o.items, if args.iter().any(|a| a == "--dry-run") { " (dry run: nothing written)" } else { " restored" });
            Ok(if o.needs_attention { 3 } else { 0 })
        }
        _ => Err("commands: serve | provision <scope> | export --out FILE | rebuild <folder|zip> [--accept-edited] [--dry-run]".into()),
    }
}

fn main() -> ExitCode {
    eri_obs::init(SERVICE);
    let args: Vec<String> = std::env::args().skip(1).collect();
    let rt = match tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
    {
        Ok(r) => r,
        Err(e) => {
            eprintln!("{SERVICE}: {e}");
            return ExitCode::FAILURE;
        }
    };
    let r = rt.block_on(async {
        match args.first().map(String::as_str) {
            Some("serve") | None => serve().await.map(|()| 0),
            _ => command(&args).await,
        }
    });
    match r {
        Ok(0) => ExitCode::SUCCESS,
        Ok(n) => ExitCode::from(n),
        Err(e) => {
            eprintln!("{SERVICE}: {e}");
            ExitCode::FAILURE
        }
    }
}
