// SPDX-License-Identifier: MPL-2.0
//! `eri-share serve` runs the gateway (ERI_SHARE_* variables, docs/dev/eri-files-share-links.md); `eri-share health` is the container
//! health check (no shell, no curl in the image).

use eri_config::Env;
use eri_share::app::{App, router};
use eri_share::config::Config;
use std::io::{Read, Write};
use std::net::SocketAddr;
use std::process::ExitCode;
use std::sync::Arc;

fn main() -> ExitCode {
    let a = std::env::args().nth(1).unwrap_or_default();
    let r = match a.as_str() {
        "health" => health(),
        "serve" | "" => serve(),
        _ => Err("usage: eri-share serve | health".into()),
    };
    match r {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("eri-share: {e}");
            ExitCode::from(1)
        }
    }
}

fn health() -> Result<(), String> {
    let cfg = Config::from_source(&Env)?;
    let port = cfg.listen.rsplit(':').next().unwrap_or("8800").to_owned();
    let mut s =
        std::net::TcpStream::connect(format!("127.0.0.1:{port}")).map_err(|e| e.to_string())?;
    s.set_read_timeout(Some(std::time::Duration::from_secs(2)))
        .ok();
    s.write_all(b"GET /healthz HTTP/1.0\r\n\r\n")
        .map_err(|e| e.to_string())?;
    let mut out = String::new();
    s.read_to_string(&mut out).map_err(|e| e.to_string())?;
    if out.starts_with("HTTP/1.0 200") || out.starts_with("HTTP/1.1 200") {
        Ok(())
    } else {
        Err("unhealthy".into())
    }
}

fn serve() -> Result<(), String> {
    eri_obs::init("eri-share");
    let cfg = Config::from_source(&Env)?;
    let app = Arc::new(App::new(cfg.clone())?);
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(4)
        .enable_all()
        .build()
        .map_err(|e| e.to_string())?;
    rt.block_on(async move {
        let l = tokio::net::TcpListener::bind(&cfg.listen)
            .await
            .map_err(|e| format!("{}: {e}", cfg.listen))?;
        let a2 = app.clone();
        tokio::spawn(async move {
            loop {
                a2.events.sweep(&a2.cfg.bundles, a2.cfg.events_total_max);
                tokio::time::sleep(std::time::Duration::from_secs(600)).await;
            }
        });
        eri_obs::tracing::info!("eri-share listening");
        axum::serve(
            l,
            router(app).into_make_service_with_connect_info::<SocketAddr>(),
        )
        .await
        .map_err(|e| e.to_string())
    })
}
