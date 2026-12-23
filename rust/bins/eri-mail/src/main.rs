// SPDX-License-Identifier: MPL-2.0
//! `eri-mail serve`: the ERI Mail core service. Port 8799 by default (see docs/dev/eri-mail.md for the port table).
//!
//! Variables: `ERI_MAIL_LISTEN` (default `127.0.0.1:8799`), `ERI_MAIL_ENABLED` (flag; off = `404 mail.disabled`),
//! `ERI_MAIL_PIN_WRITES` (flag, off by default: the only write of this slice, the sender pin),
//! `ERI_MAIL_STORE_DIR`, `ERI_MAIL_KEY_FILE` (the key file of the Python store, mode 0600), `ERI_MAIL_MAILBOXES_FILE`
//! (`mailboxes.json`: person -> mailbox chips; until the Brain API provides them).

use eri_config::Env;
use eri_mail_core::crypto::MasterKey;
use eri_mail_core::unified::Service;
use eri_mail_server::{App, router, send_wiring};
use eri_obs::tracing::info;
use std::process::ExitCode;
use std::sync::Arc;

const SERVICE: &str = "eri-mail";

fn run() -> Result<(), String> {
    let env = Env;
    let listen = eri_config::get_or(&env, "ERI_MAIL_LISTEN", "127.0.0.1:8799");
    let enabled = eri_config::flag(&env, "ERI_MAIL_ENABLED");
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
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .max_blocking_threads(8)
        .enable_all()
        .build()
        .map_err(|e| e.to_string())?;
    rt.block_on(async {
        let l = tokio::net::TcpListener::bind(&listen)
            .await
            .map_err(|e| format!("bind {listen}: {e}"))?;
        info!(enabled, "listening");
        let mut r = router(app);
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
        axum::serve(l, r).await.map_err(|e| e.to_string())
    })
}

fn main() -> ExitCode {
    eri_obs::init(SERVICE);
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("{SERVICE}: {e}");
            ExitCode::FAILURE
        }
    }
}
