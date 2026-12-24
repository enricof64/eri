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
//!   ERI_PIM_SYNC_CA_FILE      extra trust anchors (PEM) for a remote behind a private authority
//! ```

use eri_config::Env;
use eri_connect_http::HttpTransport;
use eri_pim_sync::Report;
use eri_pim_sync::adapter::RemoteCalendar;
use eri_pim_sync::google::GoogleAdapter;
use eri_pim_sync::types::{Direction, GlobalFlags};
use eri_pim_sync_run::api::{HttpPim, Link};
use eri_pim_sync_run::runner::{Remotes, Runner};
use eri_pim_sync_run::tokens::BrainTokens;
use std::process::ExitCode;
use std::time::Duration;

struct Live {
    http: HttpTransport,
    brain: String,
    brain_token: String,
}

impl Remotes for Live {
    fn with_remote(
        &self,
        link: &Link,
        f: &mut dyn FnMut(&dyn RemoteCalendar) -> Report,
    ) -> Result<Report, String> {
        match link.kind.as_str() {
            "google" => {
                let writes = Direction::parse(&link.direction).is_some_and(Direction::writes);
                let tokens = BrainTokens::new(
                    self.http.clone(),
                    &self.brain,
                    &self.brain_token,
                    &link.owner,
                    &link.account_ref,
                    writes,
                );
                let adapter = GoogleAdapter::new(&self.http, &tokens, &link.remote_ref);
                Ok(f(&adapter))
            }
            // CalDAV links are stored and shown, but the credentials of a connector are not wired to the runner yet
            _ => Err("remote_kind_not_wired".into()),
        }
    }
}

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
    let live = Live {
        http,
        brain: eri_config::get_or(&Env, "ERI_BRAIN_API_URL", "http://eri-brain-api:8050"),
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
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("eri-pim-sync-run: {e}");
            ExitCode::FAILURE
        }
    }
}
