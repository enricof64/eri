// SPDX-License-Identifier: MPL-2.0
//! `eri-search serve` runs the gateway, `eri-search health` is the container health check (no shell, no curl in the image).
//! The configuration file is `--config PATH` or `ERI_SEARCH_CONFIG` (default `/etc/eri-search/config.toml`).

use eri_config::Env;
use eri_search::app::App;
use eri_search::config::Config;
use eri_search::engine::Engine;
use eri_search::liveconfig::Base;
use eri_search::time::Clock;
use std::io::{Read, Write};
use std::process::ExitCode;
use std::time::Duration;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let r = match args.first().map(String::as_str).unwrap_or("serve") {
        "--version" | "version" => {
            println!("eri-search {}", env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        "health" => load(&args).and_then(|c| health(&c)),
        "serve" => load_base(&args).and_then(serve),
        "token" => load(&args).and_then(|c| token(&c, &args)),
        "check-config" => {
            load(&args).map(|c| println!("config ok: {} providers", c.providers.len()))
        }
        _ => Err("usage: eri-search serve | health | check-config | token add --name N [--rate PER_MIN] [--budget CALLS_PER_MONTH] | token revoke --name N | token list  [--config PATH]".into()),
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

fn load_base(args: &[String]) -> Result<Base, String> {
    let path = config_path(args);
    let text = std::fs::read_to_string(&path)
        .map_err(|e| format!("{path}: cannot read ({})", e.kind()))?;
    Ok(Base::new(text, std::sync::Arc::new(Env)))
}

fn flag_value(args: &[String], name: &str) -> Option<String> {
    args.iter()
        .position(|a| a == name)
        .and_then(|i| args.get(i + 1))
        .cloned()
}

/// `token add|revoke|list`: works on the service's own database, also while the service runs.
fn token(cfg: &Config, args: &[String]) -> Result<(), String> {
    use eri_search::clients;
    let now = Clock::system().now();
    let store = eri_search::store::Store::open(&format!(
        "{}/eri-search.sqlite3",
        cfg.data_dir.trim_end_matches('/')
    ))?;
    let number = |name: &str| -> Result<Option<u64>, String> {
        flag_value(args, name)
            .map(|v| {
                v.parse::<u64>()
                    .map_err(|_| format!("{name}: not a number"))
            })
            .transpose()
    };
    match args.get(1).map(String::as_str) {
        Some("add") => {
            let name = flag_value(args, "--name").ok_or("--name is required")?;
            if !clients::valid_name(&name) {
                return Err("--name: 2 to 40 characters, lowercase letters, digits, - and _".into());
            }
            let tok = clients::generate()?;
            store.token_add(&name, &clients::hash(&tok), now, number("--rate")?, number("--budget")?)?;
            println!("{tok}");
            eprintln!("token for '{name}' created; it is shown once and cannot be recovered");
            Ok(())
        }
        Some("revoke") => {
            let name = flag_value(args, "--name").ok_or("--name is required")?;
            if store.token_revoke(&name, now) {
                eprintln!("token '{name}' revoked");
                Ok(())
            } else {
                Err(format!("no active token named '{name}'"))
            }
        }
        Some("list") => {
            for t in store.token_list() {
                println!(
                    "{}\tcreated={}\t{}\trate_per_min={}\tmonthly_budget={}\tquota_calls_this_month={}",
                    t.name,
                    eri_search::time::day_key(t.created),
                    if t.revoked.is_some() { "revoked" } else { "active" },
                    t.rate_per_min.map_or("default".into(), |x| x.to_string()),
                    t.monthly_budget.map_or("default".into(), |x| x.to_string()),
                    store.client_used(&t.name, now),
                );
            }
            Ok(())
        }
        _ => Err("usage: eri-search token add --name N [--rate PER_MIN] [--budget CALLS_PER_MONTH] | revoke --name N | list".into()),
    }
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

fn serve(base: Base) -> Result<(), String> {
    eri_obs::init("eri-search");
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .map_err(|e| e.to_string())?;
    rt.block_on(async move {
        // the file alone decides the addresses; the stored overrides decide the rest
        let file = Config::from_toml(&base.toml, &Env)?;
        let l = tokio::net::TcpListener::bind(&file.listen).await.map_err(|e| format!("{}: {e}", file.listen))?;
        let admin = match &file.admin_listen {
            None => None,
            Some(addr) => {
                let tok = eri_config::secret(&Env, "ERI_SEARCH_ADMIN_TOKEN").map_err(|e| e.to_string())?;
                let tok = tok.filter(|t| t.len() >= 24).ok_or("ERI_SEARCH_ADMIN_TOKEN: at least 24 characters, required when admin.listen is set")?;
                let al = tokio::net::TcpListener::bind(addr).await.map_err(|e| format!("{addr}: {e}"))?;
                Some((al, tok))
            }
        };
        let engine = Engine::boot(base, Clock::system())?;
        let per_day = engine.cfg().probe_per_day;
        let fetcher = eri_search::fetch::Fetcher::new(engine.cfg().fetch.clone(), engine.clock.clone());
        let app = App::with_admin(engine, fetcher, admin.as_ref().map(|(_, t)| t.as_str()));
        if per_day > 0 {
            let a = app.clone();
            tokio::spawn(async move {
                tokio::time::sleep(Duration::from_secs(60)).await;
                loop {
                    // the number of probes a day may be changed from the settings page: read it each time
                    let n = a.engine.cfg().probe_per_day;
                    if n > 0 {
                        a.engine.probe().await;
                    }
                    tokio::time::sleep(Duration::from_secs(86_400 / u64::from(n.max(1)))).await;
                }
            });
        }
        let (stop_tx, stop_rx) = tokio::sync::watch::channel(false);
        tokio::spawn(async move {
            shutdown_signal().await;
            let _ = stop_tx.send(true);
        });
        let wait = |mut rx: tokio::sync::watch::Receiver<bool>| async move {
            let _ = rx.wait_for(|v| *v).await;
        };
        let admin_task = admin.map(|(al, _)| {
            eri_obs::tracing::info!("admin API listening");
            let (a, rx) = (app.clone(), stop_rx.clone());
            tokio::spawn(async move { eri_search::server::serve_admin(al, a, wait(rx), Duration::from_secs(5)).await })
        });
        eri_obs::tracing::info!("eri-search listening");
        let r = eri_search::server::serve(l, app, wait(stop_rx), Duration::from_secs(10)).await.map_err(|e| e.to_string());
        if let Some(t) = admin_task {
            let _ = t.await;
        }
        r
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
