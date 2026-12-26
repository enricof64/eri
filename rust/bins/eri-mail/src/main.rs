// SPDX-License-Identifier: MPL-2.0
//! `eri-mail serve`: the ERI Mail core service. Port 8799 by default (see docs/dev/eri-mail.md for the port table).
//!
//!     eri-mail serve      run the service (default)
//!     eri-mail --version  print the version
//!     eri-mail health     exit 0 when the listen socket answers /health (the container's HEALTHCHECK: the image has no shell)
//!
//! Variables: `ERI_MAIL_LISTEN` (default `127.0.0.1:8799`), `ERI_MAIL_ENABLED` (flag; off = `404 mail.disabled`),
//! `ERI_MAIL_ACTOR_SECRET` or `_FILE` (at least 32 bytes, the secret the Brain signs the actor with; required when enabled),
//! `ERI_MAIL_PIN_WRITES` (flag, off by default: the only write of this slice, the sender pin),
//! `ERI_MAIL_STORE_DIR`, `ERI_MAIL_KEY_FILE` (the key file of the Python store, mode 0600), `ERI_MAIL_MAILBOXES_FILE`
//! (`mailboxes.json`: person -> mailbox chips; until the Brain API provides them).

use eri_config::Env;
use eri_mail_core::crypto::MasterKey;
use eri_mail_core::unified::Service;
use eri_mail_server::{App, Gate, actorauth, disabled_router, guarded, router, send_wiring};
use eri_obs::tracing::info;
use std::process::ExitCode;
use std::sync::Arc;

const SERVICE: &str = "eri-mail";

/// A plain HTTP/1.0 GET of `/health` on the listen address (no TLS, no dependency: the image is `scratch`).
fn health() -> Result<(), String> {
    use std::io::{Read, Write};
    let listen = eri_config::get_or(&Env, "ERI_MAIL_LISTEN", "127.0.0.1:8799")
        .replace("0.0.0.0", "127.0.0.1")
        .replace("[::]", "[::1]");
    let timeout = std::time::Duration::from_secs(3);
    let addr = std::net::ToSocketAddrs::to_socket_addrs(&listen)
        .map_err(|e| e.to_string())?
        .next()
        .ok_or("no address")?;
    let mut s = std::net::TcpStream::connect_timeout(&addr, timeout).map_err(|e| e.to_string())?;
    s.set_read_timeout(Some(timeout))
        .map_err(|e| e.to_string())?;
    s.write_all(b"GET /health HTTP/1.0\r\nHost: health\r\n\r\n")
        .map_err(|e| e.to_string())?;
    let mut head = [0u8; 32];
    let n = s.read(&mut head).map_err(|e| e.to_string())?;
    if head[..n].starts_with(b"HTTP/1.0 200") || head[..n].starts_with(b"HTTP/1.1 200") {
        Ok(())
    } else {
        Err("health did not answer 200".into())
    }
}

fn runtime() -> Result<tokio::runtime::Runtime, String> {
    tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .max_blocking_threads(8)
        .enable_all()
        .build()
        .map_err(|e| e.to_string())
}

fn serve_router(listen: &str, r: axum::Router, enabled: bool) -> Result<(), String> {
    runtime()?.block_on(async {
        let l = tokio::net::TcpListener::bind(listen)
            .await
            .map_err(|e| format!("bind {listen}: {e}"))?;
        info!(enabled, "listening");
        axum::serve(l, r).await.map_err(|e| e.to_string())
    })
}

fn run() -> Result<(), String> {
    let env = Env;
    let listen = eri_config::get_or(&env, "ERI_MAIL_LISTEN", "127.0.0.1:8799");
    let enabled = eri_config::flag(&env, "ERI_MAIL_ENABLED");
    if !enabled {
        // off (the default): no store, no key, no secret is read; only /health and `404 mail.disabled` are served
        return serve_router(&listen, disabled_router(), false);
    }
    // no unsigned mode: no valid secret means no service
    let secret = eri_config::secret(&env, "ERI_MAIL_ACTOR_SECRET")
        .map_err(|e| e.to_string())?
        .unwrap_or_default();
    let auth = actorauth::ActorAuth::new(&secret, actorauth::system_now())?;
    let store = eri_config::require(&env, "ERI_MAIL_STORE_DIR").map_err(|e| e.to_string())?;
    let key_file = eri_config::require(&env, "ERI_MAIL_KEY_FILE").map_err(|e| e.to_string())?;
    let boxes_file =
        eri_config::require(&env, "ERI_MAIL_MAILBOXES_FILE").map_err(|e| e.to_string())?;
    let key_text = std::fs::read_to_string(&key_file)
        .map_err(|_| "the key file cannot be read".to_string())?;
    let master = MasterKey::from_key_text(&key_text)
        .map_err(|_| "the key file is not a valid store key".to_string())?;
    let boxes = std::fs::read_to_string(&boxes_file)
        .map_err(|_| "the mailboxes file cannot be read".to_string())?;
    let clock = Box::new(|| {
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0, |d| d.as_secs() as i64)
    });
    let service = Service::new(store.into(), master, &boxes, clock)?;
    let app = App {
        service: Arc::new(service),
        enabled,
        pin_writes: eri_config::flag(&env, "ERI_MAIL_PIN_WRITES"),
    };
    let send = send_wiring::build(&env)?;
    let rt = runtime()?;
    rt.block_on(async {
        let l = tokio::net::TcpListener::bind(&listen)
            .await
            .map_err(|e| format!("bind {listen}: {e}"))?;
        info!(enabled, "listening");
        let mut r = router(app.clone());
        if let Some(engine) = send {
            let app = eri_mail_send::http::App {
                engine: engine.clone(),
                enabled,
            };
            r = r.merge(eri_mail_send::http::router(app));
            tokio::spawn(eri_mail_send::http::run_ticker(
                engine,
                std::time::Duration::from_secs(5),
            ));
            info!("sending is configured");
        }
        let r = guarded(
            r,
            &app,
            Gate {
                auth: Arc::new(auth),
                enabled,
            },
        );
        axum::serve(l, r).await.map_err(|e| e.to_string())
    })
}

fn main() -> ExitCode {
    eri_obs::init(SERVICE);
    let cmd = std::env::args().nth(1).unwrap_or_else(|| "serve".into());
    let result = match cmd.as_str() {
        "serve" => run(),
        "health" => health(),
        "--version" | "version" => {
            println!("eri-mail {}", env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        _ => Err("usage: eri-mail [serve|health]".to_string()),
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("{SERVICE}: {e}");
            ExitCode::FAILURE
        }
    }
}
