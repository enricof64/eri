// SPDX-License-Identifier: MPL-2.0
//! What the `eri-sync` command is made of: its configuration file, the clock and the id source of the
//! engine, and the loop that runs rounds until the folder and the server agree.

use crate::dirfs::{AREA, DirFs, SENTINEL};
use crate::http::HttpTransport;
use crate::sqlite::SqliteState;
use eri_sync_core::PlanCfg;
use eri_sync_core::engine::{Engine, EngineCfg, EngineErr, Env, RoundReport};
use eri_sync_core::state::{Delta, StateStore};
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct Config {
    pub url: String,
    pub space: String,
    pub token: String,
    pub device: String,
    /// The folder's own files are the user's to upload on the very first sync.
    pub first_sync: bool,
    /// The volume folds case/normalization (APFS default, NTFS).
    pub case_insensitive: bool,
}

pub fn config_path(dir: &Path) -> PathBuf {
    dir.join(AREA).join("config.json")
}

pub fn load_config(dir: &Path) -> Result<Config, String> {
    let t = std::fs::read_to_string(config_path(dir)).map_err(|e| {
        format!(
            "no sync configuration in {} ({e}); run `eri-sync init` first",
            dir.display()
        )
    })?;
    serde_json::from_str(&t).map_err(|e| format!("unreadable {}: {e}", config_path(dir).display()))
}

pub fn save_config(dir: &Path, c: &Config) -> Result<(), String> {
    std::fs::create_dir_all(dir.join(AREA)).map_err(|e| e.to_string())?;
    let p = config_path(dir);
    let tmp = p.with_extension("json.tmp");
    std::fs::write(
        &tmp,
        serde_json::to_vec_pretty(c).map_err(|e| e.to_string())?,
    )
    .map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600)); // it holds the device token
    }
    std::fs::rename(tmp, p).map_err(|e| e.to_string())
}

/// Create the sentinel and the configuration of a folder. `adopt`: its present files are the user's.
pub fn init(dir: &Path, c: &Config) -> Result<(), String> {
    std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    if config_path(dir).exists() {
        return Err("this folder is already set up for sync".into());
    }
    save_config(dir, c)?;
    std::fs::write(dir.join(SENTINEL), format!("{}\n", c.space)).map_err(|e| e.to_string())
}

struct RealEnv;

impl Env for RealEnv {
    fn new_op_id(&mut self) -> String {
        uuid::Uuid::now_v7().to_string()
    }
    fn now_secs(&mut self) -> Option<i64> {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .ok()
            .map(|d| d.as_secs() as i64)
    }
    fn stamp(&mut self) -> String {
        stamp(
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map_or(0, |d| d.as_secs() as i64),
        )
    }
}

/// `2026-12-19 10-04` (UTC), without a date library.
pub fn stamp(secs: i64) -> String {
    let (days, rem) = (secs.div_euclid(86_400), secs.rem_euclid(86_400));
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = yoe + era * 400 + i64::from(m <= 2);
    format!(
        "{y:04}-{m:02}-{d:02} {:02}-{:02}",
        rem / 3600,
        rem % 3600 / 60
    )
}

#[derive(Debug, Default)]
pub struct Outcome {
    pub rounds: u32,
    pub converged: bool,
    pub last: RoundReport,
}

pub struct Session {
    pub dir: PathBuf,
    pub fs: DirFs,
    pub store: SqliteState,
    pub tr: HttpTransport,
    pub engine: Engine,
}

impl Session {
    pub fn open(dir: &Path, confirm_mass_delete: bool) -> Result<Session, String> {
        let c = load_config(dir)?;
        let mut store = SqliteState::open(&dir.join(AREA).join("state.sqlite"))?;
        let plan = PlanCfg {
            device: c.device.clone(),
            ci_volume: c.case_insensitive,
            strict_names: cfg!(target_os = "macos"),
            confirm_mass: confirm_mass_delete,
            ..PlanCfg::default()
        };
        let engine = Engine::open(
            &mut store,
            EngineCfg {
                plan,
                first_sync: c.first_sync,
                debug: false,
            },
        )?;
        Ok(Session {
            dir: dir.to_owned(),
            fs: DirFs::new(dir),
            store,
            tr: HttpTransport::new(&c.url, &c.space, &c.token)?,
            engine,
        })
    }

    /// Rounds until the folder, the server and the base agree (or `max_rounds`). A network error ends the
    /// attempt (the caller retries later with the same operation ids).
    pub fn sync_once(&mut self, max_rounds: u32) -> Result<Outcome, String> {
        let mut out = Outcome::default();
        for _ in 0..max_rounds {
            let r = self
                .engine
                .round(&mut self.tr, &mut self.fs, &mut self.store, &mut RealEnv)
                .map_err(|e| match e {
                    EngineErr::Crash => "interrupted".to_owned(),
                    EngineErr::Fatal(s) => s,
                })?;
            out.rounds += 1;
            if std::env::var("ERI_SYNC_DEBUG").is_ok() {
                eprintln!(
                    "round {}: planned={} done={} replanned={} deferred={} quiet={} net_error={} err={}",
                    out.rounds,
                    r.planned,
                    r.done,
                    r.replanned,
                    r.deferred,
                    r.quiet,
                    r.net_error,
                    self.engine.last_error()
                );
            }
            let stop = r.quiet || r.net_error || r.root_missing || r.revoked || r.guard.is_some();
            out.converged = r.quiet;
            out.last = r;
            if stop {
                break;
            }
        }
        // the first sync is done: a later lost database is no longer "the user's files"
        if out.converged && self.engine.cfg.first_sync {
            self.engine.cfg.first_sync = false;
            if let Ok(mut c) = load_config(&self.dir) {
                c.first_sync = false;
                let _ = save_config(&self.dir, &c);
            }
        }
        Ok(out)
    }

    /// Let a quarantined file be decided: it is marked `released` and the next round uploads it, whatever the evidence
    /// (the server's deletion record, an ambiguous resync) says. The marker goes once the file is bound.
    pub fn release(&mut self, path: &str) -> Result<bool, String> {
        let Some(q) = self.engine.st.quarantine.get(path) else {
            return Ok(false);
        };
        let d = Delta::QPut(
            path.to_owned(),
            eri_sync_core::state::Quarantined {
                hash: q.hash,
                why: eri_sync_core::plan::WHY_RELEASED.to_owned(),
            },
        );
        self.store.commit(std::slice::from_ref(&d))?;
        self.engine.st.apply(&d);
        Ok(true)
    }
}

pub fn wait(secs: u64) {
    std::thread::sleep(Duration::from_secs(secs));
}
