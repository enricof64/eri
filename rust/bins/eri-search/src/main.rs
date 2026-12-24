// SPDX-License-Identifier: MPL-2.0
//! `eri-search serve` runs the gateway, `eri-search health` is the container health check (no shell, no curl in the image).
//! The configuration file is `--config PATH` or `ERI_SEARCH_CONFIG` (default `/etc/eri-search/config.toml`).

use eri_config::Env;
use eri_search::app::App;
use eri_search::config::Config;
use eri_search::engine::Engine;
use eri_search::time::Clock;
use std::io::{Read, Write};
use std::process::ExitCode;
use std::time::Duration;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let r = match args.first().map(String::as_str).unwrap_or("serve") {
        "health" => load(&args).and_then(|c| health(&c)),
        "serve" => load(&args).and_then(serve),
        "check-config" => {
            load(&args).map(|c| println!("config ok: {} providers", c.providers.len()))
        }
        _ => Err("usage: eri-search serve | health | check-config [--config PATH]".into()),
    };
    match r {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("eri-search: {e}");
            ExitCode::from(1)
        }
    }
}

fn config_path(args: &[String]) -> String {
    match args.iter().position(|a| a == "--config") {
        Some(i) => args.get(i + 1).cloned().unwrap_or_default(),
        None => eri_config::get_or(&Env, "ERI_SEARCH_CONFIG", "/etc/eri-search/config.toml"),
    }
}

fn load(args: &[String]) -> Result<Config, String> {
    let path = config_path(args);
    let text = std::fs::read_to_string(&path)
        .map_err(|e| format!("{path}: cannot read ({})", e.kind()))?;
    Config::from_toml(&text, &Env)
}

fn health(cfg: &Config) -> Result<(), String> {
    let port = cfg.listen.rsplit(':').next().unwrap_or("8811");
    let mut s =
        std::net::TcpStream::connect(format!("127.0.0.1:{port}")).map_err(|e| e.to_string())?;
    s.set_read_timeout(Some(Duration::from_secs(2))).ok();
    s.write_all(b"GET /health HTTP/1.0\r\n\r\n")
        .map_err(|e| e.to_string())?;
    let mut out = String::new();
    s.read_to_string(&mut out).map_err(|e| e.to_string())?;
    if out.starts_with("HTTP/1.0 200") || out.starts_with("HTTP/1.1 200") {
        Ok(())
    } else {
        Err("unhealthy".into())
    }
}

fn serve(cfg: Config) -> Result<(), String> {
    eri_obs::init("eri-search");
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .map_err(|e| e.to_string())?;
    rt.block_on(async move {
        let l = tokio::net::TcpListener::bind(&cfg.listen)
            .await
            .map_err(|e| format!("{}: {e}", cfg.listen))?;
        let per_day = cfg.probe_per_day;
        let app = App::new(Engine::new(cfg, Clock::system())?);
        if per_day > 0 {
            let a = app.clone();
            tokio::spawn(async move {
                tokio::time::sleep(Duration::from_secs(60)).await;
                loop {
                    a.engine.probe().await;
                    tokio::time::sleep(Duration::from_secs(86_400 / u64::from(per_day))).await;
                }
            });
        }
        eri_obs::tracing::info!("eri-search listening");
        eri_search::server::serve(l, app, shutdown_signal(), Duration::from_secs(10))
            .await
            .map_err(|e| e.to_string())
    })
}

async fn shutdown_signal() {
    use tokio::signal::unix::{SignalKind, signal};
    let (Ok(mut term), Ok(mut int)) = (
        signal(SignalKind::terminate()),
        signal(SignalKind::interrupt()),
    ) else {
        std::future::pending::<()>().await;
        return;
    };
    tokio::select! { _ = term.recv() => {}, _ = int.recv() => {} }
    eri_obs::tracing::info!("shutting down");
}
