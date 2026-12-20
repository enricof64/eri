// SPDX-License-Identifier: MPL-2.0
//! eri-docker-proxy: see the library documentation (src/lib.rs) and
//! docs/dev/rust.md. Configuration: the DOCKER_PROXY_* variables of the Python
//! code-docker-proxy, plus ERI_LOG_LEVEL and DOCKER_PROXY_DRAIN_TIMEOUT.
//!
//!     eri-docker-proxy             serve
//!     eri-docker-proxy --health    exit 0 when the listen socket accepts a connection
//!     eri-docker-proxy --version

use std::process::ExitCode;
use std::sync::Arc;
use std::time::Duration;

use eri_config::{Env, Source};
use eri_docker_proxy::config::{Config, py_float};
use eri_docker_proxy::platform;
use eri_docker_proxy::server::Proxy;
use eri_obs::tracing::{error, info, warn};
use tokio::net::{TcpListener, UnixListener};
use tokio::signal::unix::{SignalKind, signal};
use tokio::task::JoinSet;

const SERVICE: &str = "eri-docker-proxy";

enum Listen {
    Unix(String),
    Tcp(String),
}

fn listen_of(spec: &str) -> Result<Listen, String> {
    if let Some(path) = spec.strip_prefix("unix://") {
        Ok(Listen::Unix(path.to_string()))
    } else if let Some(hp) = spec.strip_prefix("tcp://") {
        let (host, port) = hp
            .rsplit_once(':')
            .ok_or("DOCKER_PROXY_LISTEN tcp:// needs host:port")?;
        let host = if host.is_empty() { "0.0.0.0" } else { host };
        Ok(Listen::Tcp(format!("{host}:{port}")))
    } else {
        Err("DOCKER_PROXY_LISTEN must be unix:// or tcp://".into())
    }
}

fn main() -> ExitCode {
    let arg = std::env::args().nth(1);
    match arg.as_deref() {
        Some("--version") => {
            println!("{SERVICE} {}", env!("CARGO_PKG_VERSION"));
            return ExitCode::SUCCESS;
        }
        Some("--health") => return health(),
        Some(other) => {
            eprintln!(
                "usage: {SERVICE} [--health | --version] (unknown argument {:?})",
                eri_obs::clip(other, 40)
            );
            return ExitCode::from(2);
        }
        None => {}
    }
    eri_obs::init(SERVICE);
    let (name, forbidden) = match Config::platform_paths(&Env) {
        Ok(x) => x,
        Err(e) => {
            error!(problem = e.as_str(), "config: platform profiles");
            return ExitCode::from(2);
        }
    };
    if name == platform::STRICT {
        warn!(
            profile = "strict",
            "ERI_HOST_PLATFORM is not a known platform profile: using the rules of every profile together"
        );
    }
    let cfg = match Config::from_env(&Env, forbidden) {
        Ok(c) => c,
        Err(e) => {
            error!(variable = e.0, "config: invalid value");
            return ExitCode::from(2);
        }
    };
    let problems = cfg.problems();
    if !problems.is_empty() {
        for p in &problems {
            // a problem names a variable or a configured value (an image, a root): operator data, not user data
            error!(problem = p.as_str(), "config");
        }
        return ExitCode::from(2);
    }
    let drain = Env
        .raw("DOCKER_PROXY_DRAIN_TIMEOUT")
        .and_then(|v| py_float(&v))
        .filter(|x| x.is_finite() && *x >= 0.0)
        .unwrap_or(8.0);
    let rt = match tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
    {
        Ok(rt) => rt,
        Err(e) => {
            error!(
                error = e.kind().to_string().as_str(),
                "cannot start the runtime"
            );
            return ExitCode::FAILURE;
        }
    };
    match rt.block_on(serve(cfg, name, Duration::from_secs_f64(drain))) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            error!(problem = e.as_str(), "cannot serve");
            ExitCode::FAILURE
        }
    }
}

fn health() -> ExitCode {
    let spec = Env
        .raw("DOCKER_PROXY_LISTEN")
        .unwrap_or_else(|| Config::default().listen);
    let ok = match listen_of(&spec) {
        Ok(Listen::Unix(path)) => std::os::unix::net::UnixStream::connect(path).is_ok(),
        Ok(Listen::Tcp(addr)) => std::net::TcpStream::connect(addr).is_ok(),
        Err(_) => false,
    };
    if ok {
        ExitCode::SUCCESS
    } else {
        ExitCode::FAILURE
    }
}

/// Bind the unix socket at `path` with its final mode and group before anyone
/// can connect: bound under a temporary name, then renamed into place.
fn bind_unix(path: &str, mode: u32, gid: Option<u32>) -> Result<UnixListener, String> {
    use std::os::unix::fs::PermissionsExt;
    let p = std::path::Path::new(path);
    if let Some(dir) = p.parent().filter(|d| !d.as_os_str().is_empty()) {
        std::fs::create_dir_all(dir)
            .map_err(|e| format!("cannot create the socket directory: {}", e.kind()))?;
    }
    let tmp = format!("{path}.{}.tmp", std::process::id());
    let _ = std::fs::remove_file(&tmp);
    let listener =
        UnixListener::bind(&tmp).map_err(|e| format!("cannot bind the socket: {}", e.kind()))?;
    std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600))
        .map_err(|e| format!("chmod: {}", e.kind()))?;
    if let Some(g) = gid {
        std::os::unix::fs::chown(&tmp, None, Some(g))
            .map_err(|e| format!("chown: {}", e.kind()))?;
    }
    std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(mode))
        .map_err(|e| format!("chmod: {}", e.kind()))?;
    std::fs::rename(&tmp, path)
        .map_err(|e| format!("cannot move the socket into place: {}", e.kind()))?;
    Ok(listener)
}

async fn serve(cfg: Config, platform_name: String, drain: Duration) -> Result<(), String> {
    let listen = listen_of(&cfg.listen)?;
    let (unix, tcp) = match &listen {
        Listen::Unix(path) => (
            Some(bind_unix(path, cfg.socket_mode, cfg.socket_gid)?),
            None,
        ),
        Listen::Tcp(addr) => (
            None,
            Some(
                TcpListener::bind(addr)
                    .await
                    .map_err(|e| format!("cannot listen: {}", e.kind()))?,
            ),
        ),
    };
    info!(
        version = env!("CARGO_PKG_VERSION"),
        listen = if unix.is_some() { "unix" } else { "tcp" },
        isolated = cfg.isolated,
        images = cfg.images.len() as u64,
        networks = cfg.networks.len() as u64,
        bind_roots = cfg.bind_roots.len() as u64,
        platform = platform_name.as_str(),
        "docker-proxy listening"
    );
    let proxy = Proxy::new(cfg);
    let mut term = signal(SignalKind::terminate()).map_err(|e| format!("signal: {}", e.kind()))?;
    let mut int = signal(SignalKind::interrupt()).map_err(|e| format!("signal: {}", e.kind()))?;
    let mut tasks = JoinSet::new();
    loop {
        tokio::select! {
            _ = term.recv() => break,
            _ = int.recv() => break,
            Some(_) = tasks.join_next(), if !tasks.is_empty() => {}
            conn = async { unix.as_ref().unwrap().accept().await.map(|(s, _)| s) }, if unix.is_some() => {
                if let Ok(s) = conn {
                    tasks.spawn(Arc::clone(&proxy).handle(s));
                }
            }
            conn = async { tcp.as_ref().unwrap().accept().await.map(|(s, _)| s) }, if tcp.is_some() => {
                if let Ok(s) = conn {
                    tasks.spawn(Arc::clone(&proxy).handle(s));
                }
            }
        }
    }
    // SIGTERM: stop accepting, let the requests in flight finish (an attach
    // may last), then stop; docker stop sends SIGKILL after 10 s by default.
    drop(unix);
    drop(tcp);
    let active = tasks.len() as u64;
    let drained = tokio::time::timeout(drain, async { while tasks.join_next().await.is_some() {} })
        .await
        .is_ok();
    tasks.abort_all();
    info!(
        allowed = proxy.allowed.load(std::sync::atomic::Ordering::Relaxed),
        denied = proxy.denied.load(std::sync::atomic::Ordering::Relaxed),
        in_flight = active,
        drained,
        "docker-proxy stopped"
    );
    Ok(())
}
