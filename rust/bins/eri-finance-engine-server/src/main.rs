// SPDX-License-Identifier: MPL-2.0
//! eri-finance-engine
//!
//!     eri-finance-engine run       one JSON request on stdin, one JSON answer on stdout
//!                                  (exit 0: ok, 1: the request was refused, 2: usage)
//!     eri-finance-engine serve     loopback HTTP listener (default 127.0.0.1:8802)
//!     eri-finance-engine --health  exit 0 when the listener answers /health
//!     eri-finance-engine --version
//!
//! Configuration: FINANCE_ENGINE_LISTEN, FINANCE_ENGINE_TIMEOUT_SECS,
//! FINANCE_ENGINE_CONCURRENCY, FINANCE_ENGINE_THREADS, ERI_LOG_LEVEL.
//! Contract: docs/dev/eri-finance-engine.md.

use std::io::{Read, Write};
use std::net::TcpStream;
use std::process::ExitCode;
use std::time::Duration;

use eri_config::{Env, Source};
use eri_finance_engine_server::{
    DEFAULT_LISTEN, SERVICE, Settings, parse_listen, router, run_stdio,
};
use eri_obs::tracing::{error, info};

fn listen_spec() -> String {
    eri_config::get_or(&Env, "FINANCE_ENGINE_LISTEN", DEFAULT_LISTEN)
}

fn configure_threads(src: &(impl Source + ?Sized)) -> Result<(), String> {
    let default = std::thread::available_parallelism()
        .map_or(2, usize::from)
        .min(8);
    let n: usize =
        eri_config::parse_or(src, "FINANCE_ENGINE_THREADS", default).map_err(|e| e.to_string())?;
    if !(1..=64).contains(&n) {
        return Err("FINANCE_ENGINE_THREADS must be between 1 and 64".into());
    }
    rayon::ThreadPoolBuilder::new()
        .num_threads(n)
        .build_global()
        .map_err(|_| "could not start the compute pool".to_string())
}

fn health() -> ExitCode {
    let Ok(addr) = parse_listen(&listen_spec()) else {
        return ExitCode::from(2);
    };
    let Ok(mut s) = TcpStream::connect_timeout(&addr, Duration::from_secs(2)) else {
        return ExitCode::FAILURE;
    };
    let _ = s.set_read_timeout(Some(Duration::from_secs(2)));
    if s.write_all(b"GET /health HTTP/1.0\r\n\r\n").is_err() {
        return ExitCode::FAILURE;
    }
    let mut buf = String::new();
    let _ = s.read_to_string(&mut buf);
    if buf.starts_with("HTTP/1.0 200") || buf.starts_with("HTTP/1.1 200") {
        ExitCode::SUCCESS
    } else {
        ExitCode::FAILURE
    }
}

fn main() -> ExitCode {
    let arg = std::env::args().nth(1);
    match arg.as_deref() {
        Some("--version") => {
            println!("{SERVICE} {}", env!("CARGO_PKG_VERSION"));
            ExitCode::SUCCESS
        }
        Some("--health") => health(),
        Some("run") => {
            let settings = match Settings::from_env(&Env) {
                Ok(s) => s,
                Err(e) => {
                    eprintln!("{e}");
                    return ExitCode::from(2);
                }
            };
            if let Err(e) = configure_threads(&Env) {
                eprintln!("{e}");
                return ExitCode::from(2);
            }
            match run_stdio(
                &mut std::io::stdin().lock(),
                &mut std::io::stdout().lock(),
                settings.timeout,
            ) {
                Ok(true) => ExitCode::SUCCESS,
                Ok(false) => ExitCode::from(1),
                Err(_) => ExitCode::from(2),
            }
        }
        Some("serve") => serve(),
        other => {
            eprintln!(
                "usage: {SERVICE} run | serve | --health | --version (got {:?})",
                other.map(|o| eri_obs::clip(o, 40))
            );
            ExitCode::from(2)
        }
    }
}

fn serve() -> ExitCode {
    eri_obs::init(SERVICE);
    let settings = match Settings::from_env(&Env) {
        Ok(s) => s,
        Err(e) => {
            error!(problem = e.as_str(), "config: invalid value");
            return ExitCode::from(2);
        }
    };
    let addr = match parse_listen(&listen_spec()) {
        Ok(a) => a,
        Err(e) => {
            error!(problem = e.as_str(), "config: invalid listen address");
            return ExitCode::from(2);
        }
    };
    if let Err(e) = configure_threads(&Env) {
        error!(problem = e.as_str(), "config: invalid value");
        return ExitCode::from(2);
    }
    let Ok(rt) = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
    else {
        error!("could not start the runtime");
        return ExitCode::from(2);
    };
    rt.block_on(async move {
        let listener = match tokio::net::TcpListener::bind(addr).await {
            Ok(l) => l,
            Err(_) => {
                error!("could not bind the listen address");
                return ExitCode::from(2);
            }
        };
        info!(listen = addr.to_string().as_str(), "listening");
        let shutdown = async {
            use tokio::signal::unix::{SignalKind, signal};
            let (Ok(mut term), Ok(mut int)) = (
                signal(SignalKind::terminate()),
                signal(SignalKind::interrupt()),
            ) else {
                std::future::pending::<()>().await;
                return;
            };
            tokio::select! { _ = term.recv() => {}, _ = int.recv() => {} }
        };
        match axum::serve(listener, router(settings))
            .with_graceful_shutdown(shutdown)
            .await
        {
            Ok(()) => {
                info!("stopped");
                ExitCode::SUCCESS
            }
            Err(_) => ExitCode::FAILURE,
        }
    })
}
