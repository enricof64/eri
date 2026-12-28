// SPDX-License-Identifier: MPL-2.0
//! `eri-pim-sync-run`: the runner of ERI Calendar two-way sync. OFF by default in three places: the switch `pim.sync` of the Brain
//! settings (eri-pim answers 404 while it is off), `ERI_PIM_SYNC_WRITE` (no write reaches a remote without it) and, per link, `enabled`
//! and `direction`.
//!
//! ```text
//! eri-pim-sync-run [--once]
//!   ERI_PIM_URL               the eri-pim internal API              (default http://eri-pim:8800)
//!   ERI_PIM_ACTOR_SECRET      the secret the actor signature uses   (or ERI_PIM_ACTOR_SECRET_FILE)
//!   ERI_BRAIN_API_URL         the Brain API (access tokens)         (default http://eri-brain-api:8050)
//!   ERI_BRAIN_SERVICE_TOKEN   its service credential                (or ERI_BRAIN_SERVICE_TOKEN_FILE)
//!   ERI_PIM_SYNC_WRITE        1 = writes to remotes are allowed     (default off)
//!   ERI_PIM_SYNC_KILL         1 = no link reads or writes
//!   ERI_PIM_SYNC_KILL_FILE    a path: while the file exists, the same as ERI_PIM_SYNC_KILL (works without a restart)
//!   ERI_PIM_SYNC_TICK         seconds between passes                (default 30)
//!   ERI_PIM_SYNC_DELETE_GRACE_SECS  a deletion waits this long before it crosses to the other side (default 3600; 0 = at once)
//!   ERI_PIM_SYNC_READONLY_REFS      comma list of remote calendars (their `remote_ref`) that are only ever read: work calendars
//!   ERI_PIM_SYNC_CA_FILE      extra trust anchors (PEM) for a remote behind a private authority
//! ```

use eri_config::Env;
use eri_connect_http::HttpTransport;
use eri_pim_sync::types::GlobalFlags;
use eri_pim_sync_run::api::HttpPim;
use eri_pim_sync_run::caldav_creds::BrainCaldavCreds;
use eri_pim_sync_run::remotes::{Live, Verified};
use eri_pim_sync_run::runner::Runner;
use std::process::ExitCode;
use std::time::Duration;

fn run() -> Result<(), String> {
    let once = std::env::args().any(|a| a == "--once");
    let secret = eri_config::secret(&Env, "ERI_PIM_ACTOR_SECRET")
        .map_err(|e| e.to_string())?
        .ok_or("ERI_PIM_ACTOR_SECRET (or _FILE) is not set")?;
    let brain_token = eri_config::secret(&Env, "ERI_BRAIN_SERVICE_TOKEN")
        .map_err(|e| e.to_string())?
        .unwrap_or_default();
    let mut http = HttpTransport::default();
    if let Some(p) = eri_config::get(&Env, "ERI_PIM_SYNC_CA_FILE") {
        http.ca_pem =
            std::fs::read(&p).map_err(|_| "ERI_PIM_SYNC_CA_FILE is not readable".to_string())?;
    }
    let pim = HttpPim::new(
        &eri_config::get_or(&Env, "ERI_PIM_URL", "http://eri-pim:8800"),
        &secret,
        HttpTransport::default(),
    );
    let brain = eri_config::get_or(&Env, "ERI_BRAIN_API_URL", "http://eri-brain-api:8050");
    let live = Live {
        caldav: BrainCaldavCreds {
            http: http.clone(),
            base: brain.clone(),
            service_token: brain_token.clone(),
        },
        verified: Verified::default(),
        http,
        brain,
        brain_token,
    };
    let tick: u64 =
        eri_config::parse_or(&Env, "ERI_PIM_SYNC_TICK", 30u64).map_err(|e| e.to_string())?;
    let kill_file = eri_config::get(&Env, "ERI_PIM_SYNC_KILL_FILE");
    loop {
        let flags = GlobalFlags {
            write_enabled: eri_config::flag(&Env, "ERI_PIM_SYNC_WRITE"),
            kill_switch: eri_config::flag(&Env, "ERI_PIM_SYNC_KILL")
                || kill_file
                    .as_deref()
                    .is_some_and(|p| std::path::Path::new(p).exists()),
        };
        let r = Runner {
            pim: &pim,
            remotes: &live,
            flags,
        };
        for (id, o) in r.tick(chrono::Utc::now()) {
            // ids and outcome codes only
            println!("{id} {o:?}");
        }
        if once {
            return Ok(());
        }
        std::thread::sleep(Duration::from_secs(tick.max(5)));
    }
}

fn main() -> ExitCode {
    if std::env::args().nth(1).is_some_and(|a| a == "--version") {
        println!("eri-pim-sync-run {}", env!("CARGO_PKG_VERSION"));
        return ExitCode::SUCCESS;
    }
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("eri-pim-sync-run: {e}");
            ExitCode::FAILURE
        }
    }
}
