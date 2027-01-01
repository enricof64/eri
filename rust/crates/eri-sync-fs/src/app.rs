// SPDX-License-Identifier: MPL-2.0
//! What the `eri-sync` command is made of: its configuration file, the clock and the id source of the
//! engine, and the loop that runs rounds until the folder and the server agree.

use crate::dirfs::{AREA, DEFAULT_SETTLE_SECS, DirFs, HeldState, SENTINEL, write_identity};
use crate::http::HttpTransport;
use crate::sqlite::SqliteState;
use eri_sync_core::PlanCfg;
use eri_sync_core::engine::{Engine, EngineCfg, EngineErr, Env, RoundReport};
use eri_sync_core::ignore::IgnoreRules;
use eri_sync_core::plan::{Direction, MassAction, MassDecision, MassHeld};
use eri_sync_core::rooted::Rooted;
use eri_sync_core::state::{Delta, StateStore};
use eri_sync_core::transport::{TErr, Transport};
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

#[derive(Serialize, Deserialize, Clone, Debug, Default)]
pub struct Config {
    pub url: String,
    pub space: String,
    /// The device token. Empty when it is kept in the macOS Keychain ([`Config::token_keychain`]): then this file holds no secret.
    #[serde(default)]
    pub token: String,
    /// The Keychain item that holds the token (read at start through `/usr/bin/security`, the secret never on a command line).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub token_keychain: Option<KeychainRef>,
    /// The caller hands the token over on every run (the Android library): the file never holds it, because shared storage can be read
    /// by other apps. Without a token from the caller such a folder cannot start.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub token_external: bool,
    pub device: String,
    /// The folder's own files are the user's to upload on the very first sync.
    pub first_sync: bool,
    /// The volume folds case/normalization (APFS default, NTFS).
    pub case_insensitive: bool,
    /// A PEM file with the certificate authority of a server whose certificate is not from a public one (`https://`).
    #[serde(default)]
    pub ca_file: Option<String>,
    /// Names that are never synced (globs, see `eri_sync_core::ignore`). `None`: the defaults for a Downloads-style folder
    /// (`DEFAULT_IGNORE`: partial downloads, temporary and lock files, system metadata). `Some(list)`: exactly that list
    /// (an empty list ignores nothing).
    #[serde(default)]
    pub ignore: Option<Vec<String>>,
    /// How long (seconds) a file must have been quiet before it is read; `None`: `DEFAULT_SETTLE_SECS`.
    #[serde(default)]
    pub settle_secs: Option<i64>,
    /// Sync only this folder of the space (its path, `Da sistemare/Downloads`) instead of the whole space: the folder is the root
    /// of the session. The path is what was last seen; the folder is followed by `folder_id` when it is renamed or moved.
    #[serde(default)]
    pub folder: Option<String>,
    /// The folder's id on the server, found when the folder was chosen.
    #[serde(default)]
    pub folder_id: Option<String>,
    /// `two-way` (default), `upload-only` (a mirror: this folder is the primary, nothing comes back), `upload-keep` (like upload-only but a local deletion never reaches the server) or `download-only` (a
    /// read-only copy: nothing is sent). See `eri_sync_core::plan::Direction`.
    #[serde(default)]
    pub direction: Option<String>,
}

impl Config {
    pub fn direction(&self) -> Result<Direction, String> {
        match &self.direction {
            None => Ok(Direction::TwoWay),
            Some(d) => Direction::parse(d).ok_or_else(|| {
                format!(
                    "unknown direction \"{d}\" (two-way, upload-only, upload-keep or download-only)"
                )
            }),
        }
    }

    pub fn ignore_rules(&self) -> IgnoreRules {
        match &self.ignore {
            Some(l) => IgnoreRules::new(l),
            None => IgnoreRules::defaults(),
        }
    }
}

/// What `release-mount` did.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MountRelease {
    /// The folder is not held as a mount point nor as suspiciously empty.
    NotHeld,
    /// A volume is mounted there now: nothing changed (it is never synced into).
    StillMounted,
    /// Nothing changed: releasing would delete `missing` files on the server; ask again with the confirmation.
    NeedsConfirm { missing: usize },
    /// Released: the next sync deletes `missing` files on the server (into its trash).
    Released { missing: usize },
}

/// A generic-password item of the macOS Keychain.
#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct KeychainRef {
    pub service: String,
    pub account: String,
}

/// The token stored in [`KeychainRef`]. `ERI_SYNC_SECURITY_BIN` replaces `/usr/bin/security` (the tests' stand-in).
pub fn keychain_token(r: &KeychainRef) -> Result<String, String> {
    let bin = std::env::var("ERI_SYNC_SECURITY_BIN").unwrap_or_else(|_| "/usr/bin/security".into());
    let out = std::process::Command::new(bin)
        .args([
            "find-generic-password",
            "-s",
            &r.service,
            "-a",
            &r.account,
            "-w",
        ])
        .stdin(std::process::Stdio::null())
        .output()
        .map_err(|e| format!("the Keychain could not be read: {e}"))?;
    let t = String::from_utf8_lossy(&out.stdout).trim().to_owned();
    if !out.status.success() || t.is_empty() {
        return Err(format!(
            "the Keychain has no token for \"{}\" ({})",
            r.account, r.service
        ));
    }
    Ok(t)
}

/// Where a folder's sync keeps its files. Without a state folder everything lives in `<folder>/.eri-sync` (the original layout:
/// the sentinel `.eri-root` marks the folder). With one, the folder holds nothing of ours: state, status, lock, trash and uploads
/// are in the state folder and the folder is recognised by its identity record (volume and inode, `eri-sync rebind` to accept
/// another folder).
#[derive(Clone, Debug)]
pub struct Place {
    pub dir: PathBuf,
    pub area: PathBuf,
    pub external: bool,
}

impl Place {
    pub fn new(dir: &Path, state_dir: Option<&Path>) -> Place {
        match state_dir {
            Some(s) => Place {
                dir: dir.to_owned(),
                area: s.to_owned(),
                external: true,
            },
            None => Place {
                dir: dir.to_owned(),
                area: dir.join(AREA),
                external: false,
            },
        }
    }

    pub fn dirfs(&self) -> DirFs {
        if self.external {
            DirFs::with_external_area(&self.dir, &self.area)
        } else {
            DirFs::new(&self.dir)
        }
    }
}

pub fn config_path(area: &Path) -> PathBuf {
    area.join("config.json")
}

pub fn load_config(area: &Path) -> Result<Config, String> {
    let t = std::fs::read_to_string(config_path(area)).map_err(|e| {
        format!(
            "no sync configuration in {} ({e}); run `eri-sync init` first",
            area.display()
        )
    })?;
    let mut c: Config = serde_json::from_str(&t)
        .map_err(|e| format!("unreadable {}: {e}", config_path(area).display()))?;
    if c.token.is_empty() && !c.token_external {
        let r = c
            .token_keychain
            .as_ref()
            .ok_or("the sync configuration has no token")?;
        c.token = keychain_token(r)?;
    }
    Ok(c)
}

pub fn save_config(area: &Path, c: &Config) -> Result<(), String> {
    std::fs::create_dir_all(area).map_err(|e| e.to_string())?;
    let p = config_path(area);
    let tmp = p.with_extension("json.tmp");
    // a token that lives in the Keychain was read into `c` for this process only: it never goes back into the file
    let mut c = c.clone();
    if c.token_keychain.is_some() || c.token_external {
        c.token.clear();
    }
    {
        use std::io::Write;
        let mut o = std::fs::OpenOptions::new();
        o.write(true).create(true).truncate(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
            o.mode(0o600); // born private: it may hold the device token, so there is no window with the default mode
            let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600)); // a leftover file keeps its old mode otherwise
        }
        let mut f = o.open(&tmp).map_err(|e| e.to_string())?;
        f.write_all(&serde_json::to_vec_pretty(&c).map_err(|e| e.to_string())?)
            .map_err(|e| e.to_string())?;
    }
    std::fs::rename(tmp, p).map_err(|e| e.to_string())
}

/// Create the configuration of a folder, and the sentinel (state in the folder) or the identity record (state outside it).
pub fn init(p: &Place, c: &Config) -> Result<(), String> {
    std::fs::create_dir_all(&p.dir).map_err(|e| e.to_string())?;
    if config_path(&p.area).exists() {
        return Err("this folder is already set up for sync".into());
    }
    save_config(&p.area, c)?;
    if p.external {
        write_identity(&p.dir, &p.area)
    } else {
        std::fs::write(p.dir.join(SENTINEL), format!("{}\n", c.space)).map_err(|e| e.to_string())
    }
}

/// "This is the folder": record the folder as it is now as the one the state belongs to (it was recreated, or its volume
/// came back under another identity). Only for a folder whose state lives outside it.
pub fn rebind(p: &Place) -> Result<(), String> {
    if !p.external {
        return Err("rebind is for a folder with a state folder (`--state-dir`)".into());
    }
    load_config(&p.area)?;
    let _pass = pass_lock(&p.area)?;
    write_identity(&p.dir, &p.area)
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
    /// The person's answer for a held set was applied in this pass (in some round, not necessarily the last).
    pub mass_applied: Option<(MassAction, String)>,
}

/// What the shell shows, written to `.eri-sync/status.json` (atomically) before and after every sync pass. The shell
/// never reads the database: this file is the contract between the engine and any UI (`eri-sync status --json` prints it).
#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq, Eq)]
pub struct StatusFile {
    pub version: u32,
    /// `never`, `syncing`, `idle` (in step), `waiting` (work left, nothing wrong), `offline` (server unreachable: work is
    /// kept and retried with the same operation ids), `revoked`, `root_missing`, `needs_confirmation` (mass delete),
    /// `disk_full`, `volume_lost` (the folder's or the state's volume vanished: the process stops, `message` says which).
    pub state: String,
    /// Unix seconds of the last write.
    pub updated: i64,
    /// Unix seconds of the last pass that ended in step.
    pub last_in_step: Option<i64>,
    pub space: String,
    pub device: String,
    pub rounds: u32,
    /// Files waiting for a person (`eri-sync release`): path -> why.
    pub quarantined: Vec<StatusPath>,
    /// Files the engine will not touch (a name that cannot exist here, a case collision): path -> why.
    pub blocked: Vec<StatusPath>,
    /// Operations whose answer was lost and are asked about first thing next pass.
    pub pending_ops: usize,
    /// Operations given up on for this device.
    pub parked: usize,
    /// The guard's sentence when a mass delete waits for a yes.
    pub message: Option<String>,
    /// `two-way`, `upload-only` or `download-only` (empty in a status file written by an older client: two-way).
    #[serde(default)]
    pub direction: String,
    /// A machine-readable reason next to `state`: `mass_delete_held` while a set of deletions waits for a person (state
    /// `needs_confirmation`). Absent otherwise.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
    /// The set of deletions held for a person (with `reason: mass_delete_held`): what a "Confirm / Restore" screen shows.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mass_delete: Option<MassDeleteStatus>,
    /// What became of the last answer given for a held set (`once --confirm-mass-delete=D` / `--restore-mass-delete=D`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mass_delete_answer: Option<MassDeleteAnswer>,
}

/// A held set of deletions, as `status.json` describes it.
#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq, Eq)]
pub struct MassDeleteStatus {
    /// What an answer names (`--confirm-mass-delete=<digest>`): 16 hex digits, changes whenever the set does.
    pub digest: String,
    /// Files in the set, both sides.
    pub count: usize,
    /// Files that would be deleted on the server (they are gone here).
    pub on_server: usize,
    /// Files that would be deleted here (the server deleted them), to the sync trash.
    pub here: usize,
    /// Files the folder knows; `percent` is `count` of these.
    pub known: usize,
    pub percent: u32,
    /// Deletions already made without a confirmation in the last 24 hours (the `window` reason counts them with the set).
    pub recent: usize,
    /// `share` (more than 10 files and more than 20% of the folder), `cap` (more than 200 files), `window` (the same over
    /// 24 hours) or `resync` (every deletion after a resync waits).
    pub why: String,
    /// The first 50 deletions by path.
    pub paths: Vec<MassDeletePath>,
    /// Deletions of the set not listed in `paths`.
    pub more: usize,
}

#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq, Eq)]
pub struct MassDeletePath {
    pub path: String,
    /// `server` (gone here, would be deleted on the server) or `here` (gone on the server, would be deleted here).
    pub side: String,
    #[serde(default)]
    pub is_dir: bool,
    /// Files this entry carries (a folder: every file below it).
    pub files: usize,
}

#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq, Eq)]
pub struct MassDeleteAnswer {
    pub digest: String,
    /// `confirm` or `restore`.
    pub action: String,
    /// `applied`: the set matched and the answer was carried out; `stale`: the set changed since (a new digest is in
    /// `mass_delete`), nothing was deleted or restored; `nothing_held`: no set was waiting any more, the pass ran normally.
    pub result: String,
}

impl MassDeleteStatus {
    pub fn of(m: &MassHeld) -> MassDeleteStatus {
        MassDeleteStatus {
            digest: m.digest.clone(),
            count: m.count,
            on_server: m.on_server,
            here: m.here,
            known: m.known,
            percent: m.percent,
            recent: m.recent,
            why: m.why.to_owned(),
            paths: m
                .paths
                .iter()
                .map(|p| MassDeletePath {
                    path: p.path.clone(),
                    side: p.side.to_owned(),
                    is_dir: p.is_dir,
                    files: p.files,
                })
                .collect(),
            more: m.entries.saturating_sub(m.paths.len()),
        }
    }
}

/// The reason next to `needs_confirmation` when a set of deletions is held.
pub const REASON_MASS_DELETE_HELD: &str = "mass_delete_held";

/// Parse `confirm` / `restore` and a digest into an answer (the digest: 16 hex digits, as `status.json` gives it).
pub fn mass_decision(action: &str, digest: &str) -> Result<MassDecision, String> {
    let d = digest.trim();
    if d.len() != 16 || !d.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(format!(
            "\"{d}\" is not a set digest: use the 16 hex digits of `mass_delete.digest` in status.json"
        ));
    }
    let action = match action {
        "confirm" => MassAction::Confirm,
        "restore" => MassAction::Restore,
        _ => return Err(format!("unknown answer \"{action}\"")),
    };
    Ok(MassDecision::new(&d.to_ascii_lowercase(), action))
}

#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq, Eq)]
pub struct StatusPath {
    pub path: String,
    pub why: String,
}

pub fn status_path(area: &Path) -> PathBuf {
    area.join("status.json")
}

pub fn read_status(area: &Path) -> Option<StatusFile> {
    serde_json::from_slice(&std::fs::read(status_path(area)).ok()?).ok()
}

fn write_status(area: &Path, s: &StatusFile) {
    let p = status_path(area);
    let tmp = p.with_extension("json.tmp");
    if let Ok(b) = serde_json::to_vec_pretty(s)
        && write_synced(&tmp, &b).is_ok()
    {
        let _ = std::fs::rename(tmp, p); // a status that cannot be written never stops a sync
    }
}

/// The bytes are on disk before the rename makes them the status: a reader never sees a half-written file.
fn write_synced(p: &Path, b: &[u8]) -> std::io::Result<()> {
    use std::io::Write;
    let mut f = std::fs::File::create(p)?;
    f.write_all(b)?;
    f.sync_all()
}

/// Prefix of the error `sync_once` returns once the volume is gone (the CLI answers with exit code 6).
pub const VOLUME_LOST: &str = "volume_lost";

/// Remembers which volumes the folder and the state folder were on when the session opened, and tells when either is gone or
/// has become another volume (a remount under the same path is a different device until this process is restarted).
#[derive(Clone, Debug)]
pub struct VolumeGuard {
    paths: Vec<(PathBuf, Option<u64>)>,
}

fn device_of(p: &Path) -> std::io::Result<Option<u64>> {
    let m = std::fs::metadata(p)?;
    if !m.is_dir() {
        return Err(std::io::Error::other("not a directory"));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        Ok(Some(m.dev()))
    }
    #[cfg(not(unix))]
    Ok(None)
}

impl VolumeGuard {
    pub fn new(place: &Place) -> VolumeGuard {
        let paths = [&place.dir, &place.area]
            .into_iter()
            .map(|p| (p.clone(), device_of(p).ok().flatten()))
            .collect();
        VolumeGuard { paths }
    }

    /// `Err(reason)` when the folder or the state folder is unreachable or on another device than at the start.
    pub fn check(&self) -> Result<(), String> {
        for (p, dev) in &self.paths {
            match device_of(p) {
                Err(e) => return Err(format!("{} is not reachable ({e})", p.display())),
                Ok(now) if now != *dev => {
                    return Err(format!(
                        "{} is on another volume than at the start",
                        p.display()
                    ));
                }
                Ok(_) => {}
            }
        }
        Ok(())
    }
}

fn now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_secs() as i64)
}

/// One pass of the engine at a time per folder, across processes: the engine assumes a single writer of `.eri-sync/state.sqlite`
/// (two would plan from the same state and send the same operations twice). The lock is a file held for the length of a pass (or
/// of a `release`), taken with the system's advisory lock, so a killed process never leaves it behind.
pub fn pass_lock(area: &Path) -> Result<std::fs::File, String> {
    std::fs::create_dir_all(area).map_err(|e| e.to_string())?;
    let f = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(area.join("lock"))
        .map_err(|e| e.to_string())?;
    match f.try_lock() {
        Ok(()) => Ok(f),
        Err(std::fs::TryLockError::WouldBlock) => Err(format!(
            "another eri-sync is already working on {}",
            area.display()
        )),
        Err(std::fs::TryLockError::Error(e)) => Err(e.to_string()),
    }
}

/// Exit code of `watch` when another `watch` already holds the folder.
pub const EXIT_ALREADY_WATCHING: u8 = 6;

/// The error text that goes with [`EXIT_ALREADY_WATCHING`] (the shell matches the code, a person reads this).
pub const ALREADY_WATCHING: &str = "another eri-sync watch is already running on";

/// One `watch` per folder for the whole life of the process, across processes: taken when `watch` starts and held until it ends
/// (the system releases it when the process dies, whatever the way, so there is never a stale PID file to judge). Separate from
/// [`pass_lock`], which only keeps single passes apart (`once`, `release` still run next to a `watch`). The error is
/// [`ALREADY_WATCHING`] + the state folder; `Ok` must be kept alive (not dropped) as long as the watch runs.
pub fn watch_lock(area: &Path) -> Result<std::fs::File, String> {
    std::fs::create_dir_all(area).map_err(|e| e.to_string())?;
    let f = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(area.join("watch.lock"))
        .map_err(|e| e.to_string())?;
    match f.try_lock() {
        Ok(()) => Ok(f),
        Err(std::fs::TryLockError::WouldBlock) => {
            Err(format!("{ALREADY_WATCHING} {}", area.display()))
        }
        Err(std::fs::TryLockError::Error(e)) => Err(e.to_string()),
    }
}

/// Written by `release` so that a running `watch` reads the new state before its next pass.
fn reopen_marker(area: &Path) -> PathBuf {
    area.join("reopen")
}

/// The folder this session syncs: its id and its path in the space NOW (it may have been renamed or moved: the id is what
/// the configuration trusts, the path is asked again). Offline, the last known path serves.
fn folder_root(
    t: &mut HttpTransport,
    place: &Place,
    c: &Config,
) -> Result<(eri_sync_core::Rid, String), String> {
    let cached = c.folder.clone().unwrap_or_default();
    let Some(id) = c.folder_id.clone().map(eri_sync_core::Rid) else {
        return Err("this folder has no folder id: run `eri-sync init` again".into());
    };
    match t.folder_path(&id) {
        Ok(Some(p)) => {
            if p != cached
                && let Ok(mut c2) = load_config(&place.area)
            {
                c2.folder = Some(p.clone());
                let _ = save_config(&place.area, &c2);
            }
            Ok((id, p))
        }
        Ok(None) => Err(format!(
            "the folder \"{cached}\" no longer exists on the server (or is not a folder for this device): nothing is synced and nothing is deleted"
        )),
        Err(TErr::Net(_) | TErr::Other(_)) => Ok((id, cached)),
        Err(e) => Err(format!("cannot reach the folder \"{cached}\": {e:?}")),
    }
}

/// Look the folder up by path (the owner's view) and remember its id: `init --folder`.
pub fn resolve_folder(c: &mut Config, ca: Option<&[u8]>) -> Result<(), String> {
    let Some(path) = c.folder.clone() else {
        return Ok(());
    };
    let mut t = HttpTransport::new(&c.url, &c.space, &c.token)?;
    if let Some(pem) = ca {
        t = t.with_ca_pem(pem)?;
    }
    match t.find_folder(&path) {
        Ok(Some(id)) => {
            c.folder_id = Some(id.0);
            c.folder = Some(path.trim_matches('/').to_owned());
            Ok(())
        }
        Ok(None) => Err(format!(
            "there is no folder \"{path}\" in the space \"{}\"",
            c.space
        )),
        Err(e) => Err(format!("cannot look the folder up: {e:?}")),
    }
}

pub struct Session {
    pub place: Place,
    pub fs: DirFs,
    pub store: SqliteState,
    pub tr: Box<dyn Transport>,
    pub engine: Engine,
    pub guard: VolumeGuard,
    /// The database generation `engine.st` was loaded at (or last written at by this process).
    loaded_gen: u64,
}

impl Session {
    /// `mass`: a person's answer for one held set of deletions (by its digest), or none.
    pub fn open(place: &Place, mass: Option<MassDecision>) -> Result<Session, String> {
        Session::open_with_token(place, mass, None)
    }

    /// `token`: the device token the caller holds, used instead of the one in the file (a folder with `token_external` has none there).
    pub fn open_with_token(
        place: &Place,
        mass: Option<MassDecision>,
        token: Option<String>,
    ) -> Result<Session, String> {
        let mut c = load_config(&place.area)?;
        if let Some(t) = token.filter(|t| !t.is_empty()) {
            c.token = t;
        }
        if c.token.is_empty() {
            return Err("the sync configuration has no token".into());
        }
        let mut store = SqliteState::open(&place.area.join("state.sqlite"))?;
        // read BEFORE the state is: a batch committed in between only makes the next pass reload once more
        let loaded_gen = store.generation();
        let plan = PlanCfg {
            device: c.device.clone(),
            ci_volume: c.case_insensitive,
            strict_names: cfg!(target_os = "macos"),
            mass_decision: mass,
            ignore: c.ignore_rules(),
            direction: c.direction()?,
            ..PlanCfg::default()
        };
        let engine = Engine::open(
            &mut store,
            EngineCfg {
                plan,
                first_sync: c.first_sync,
                // (`ERI_SYNC_DEBUG`: every round's operations are printed too)
                debug: std::env::var("ERI_SYNC_DEBUG").is_ok(),
            },
        )?;
        Ok(Session {
            place: place.clone(),
            fs: {
                let mut f = place.dirfs();
                f.ignore = c.ignore_rules();
                f.settle_secs = c.settle_secs.unwrap_or(DEFAULT_SETTLE_SECS).max(0);
                f
            },
            store,
            tr: {
                let mut t = HttpTransport::new(&c.url, &c.space, &c.token)?;
                if let Some(ca) = &c.ca_file {
                    t = t.with_ca_pem(&std::fs::read(ca).map_err(|e| format!("{ca}: {e}"))?)?;
                }
                // a cut upload continues from the byte the server holds, also after a restart of this process
                t.resume_dir = Some(place.area.join("uploads"));
                match &c.folder {
                    None => Box::new(t),
                    Some(_) => {
                        let (id, path) = folder_root(&mut t, place, &c)?;
                        Box::new(Rooted::new(t, id, &path))
                    }
                }
            },
            engine,
            guard: VolumeGuard::new(place),
            loaded_gen,
        })
    }

    /// Under the pass lock: if another process committed to the database since this one loaded it (a `once`, a `release`, a
    /// `watch` that held the folder before this one), plan from what is on disk now, not from a stale copy.
    fn reload_if_stale(&mut self) -> Result<(), String> {
        let now = self.store.generation();
        if now != self.loaded_gen {
            let cfg = self.engine.cfg.clone();
            self.engine = Engine::open(&mut self.store, cfg)?;
            self.loaded_gen = now;
        }
        Ok(())
    }

    /// Rounds until the folder, the server and the base agree (or `max_rounds`). A network error ends the
    /// attempt (the caller retries later with the same operation ids).
    pub fn sync_once(&mut self, max_rounds: u32) -> Result<Outcome, String> {
        if let Err(why) = self.guard.check() {
            return Err(self.lost(why));
        }
        let _pass = pass_lock(&self.place.area)?;
        self.reload_if_stale()?;
        self.publish("syncing", None, &Outcome::default());
        let out = self.sync_rounds(max_rounds);
        // a pass that failed or found no root may have lost its volume under its feet: say so instead of "waiting"
        if (out.is_err() || matches!(&out, Ok(o) if o.last.root_missing))
            && let Err(why) = self.guard.check()
        {
            return Err(self.lost(why));
        }
        self.loaded_gen = self.store.generation(); // our own commits, made under the lock
        match &out {
            Ok(o) => {
                let r = &o.last;
                let state = if r.root_missing {
                    "root_missing"
                } else if r.revoked {
                    "revoked"
                } else if r.guard.is_some() && r.mass.is_some() {
                    "needs_confirmation"
                } else if r.net_error {
                    "offline"
                } else if r.disk_full {
                    "disk_full"
                } else if o.converged {
                    "idle"
                } else {
                    "waiting"
                };
                self.publish(state, r.guard.clone(), o);
            }
            Err(e) => self.publish("waiting", Some(e.clone()), &Outcome::default()),
        }
        out
    }

    /// What became of the answer this session was opened with (none: no answer was given).
    pub fn mass_answer(&self, o: &Outcome) -> Option<MassDeleteAnswer> {
        let d = self.engine.cfg.plan.mass_decision.as_ref()?;
        let result = match (&o.mass_applied, &o.last.mass, &o.last.guard) {
            (Some(_), _, _) => "applied",
            (None, Some(_), Some(_)) => "stale",
            _ => "nothing_held",
        };
        Some(MassDeleteAnswer {
            digest: d.digest.clone(),
            action: match d.action {
                MassAction::Confirm => "confirm",
                MassAction::Restore => "restore",
            }
            .to_owned(),
            result: result.to_owned(),
        })
    }

    /// Record `volume_lost` (when the status file can still be written) and build the error that ends the process. Nothing is
    /// sent to the server: what the volume held is simply not there.
    fn lost(&self, why: String) -> String {
        self.publish("volume_lost", Some(why.clone()), &Outcome::default());
        format!("{VOLUME_LOST}: {why}")
    }

    fn publish(&self, state: &str, message: Option<String>, o: &Outcome) {
        let prev = read_status(&self.place.area);
        let c = load_config(&self.place.area).ok();
        let direction = c
            .as_ref()
            .and_then(|c| c.direction().ok())
            .unwrap_or_default()
            .as_str()
            .to_owned();
        let st = &self.engine.st;
        let blocked = o
            .last
            .blocked
            .iter()
            .map(|(p, w)| StatusPath {
                path: p.clone(),
                why: w.clone(),
            })
            .collect::<Vec<_>>();
        let done = state == "idle";
        write_status(
            &self.place.area,
            &StatusFile {
                version: 1,
                state: state.to_owned(),
                updated: now(),
                last_in_step: if done {
                    Some(now())
                } else {
                    prev.as_ref().and_then(|p| p.last_in_step)
                },
                space: c.as_ref().map(|c| c.space.clone()).unwrap_or_default(),
                device: c.map(|c| c.device).unwrap_or_default(),
                rounds: o.rounds,
                // (a released file is not waiting for anybody: it is uploaded, and its marker goes once it is bound)
                quarantined: st
                    .quarantine
                    .iter()
                    .filter(|(_, q)| q.why != eri_sync_core::plan::WHY_RELEASED)
                    .map(|(p, q)| StatusPath {
                        path: p.clone(),
                        why: q.why.clone(),
                    })
                    .collect(),
                // while a pass is running, the last known list of blocked paths stays
                blocked: if state == "syncing" {
                    prev.as_ref().map(|p| p.blocked.clone()).unwrap_or_default()
                } else {
                    blocked
                },
                direction,
                pending_ops: st.pending_ops.len(),
                parked: st.parked.len(),
                message,
                reason: (state == "needs_confirmation").then(|| REASON_MASS_DELETE_HELD.to_owned()),
                // while a pass is running, the set last held stays on screen
                mass_delete: if state == "syncing" {
                    prev.as_ref().and_then(|p| p.mass_delete.clone())
                } else if state == "needs_confirmation" {
                    o.last.mass.as_ref().map(MassDeleteStatus::of)
                } else {
                    None
                },
                mass_delete_answer: if state == "syncing" {
                    None
                } else {
                    self.mass_answer(o)
                },
            },
        );
    }

    fn sync_rounds(&mut self, max_rounds: u32) -> Result<Outcome, String> {
        let mut out = Outcome::default();
        for _ in 0..max_rounds {
            let r = self
                .engine
                .round(
                    self.tr.as_mut(),
                    &mut self.fs,
                    &mut self.store,
                    &mut RealEnv,
                )
                .map_err(|e| match e {
                    EngineErr::Crash => "interrupted".to_owned(),
                    EngineErr::Fatal(s) => s,
                })?;
            out.rounds += 1;
            if let (Some(a), Some(m)) = (r.mass_applied, &r.mass)
                && out.mass_applied.is_none()
            {
                out.mass_applied = Some((a, m.digest.clone()));
            }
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
                for p in &r.plan {
                    eprintln!("  {}", p.chars().take(300).collect::<String>());
                }
            }
            let stop = r.quiet || r.net_error || r.root_missing || r.revoked || r.guard.is_some();
            // quiet, but an entry that could not be read is not in step: "waiting", with the paths in `blocked`
            out.converged = r.quiet && r.unreadable == 0;
            out.last = r;
            if stop {
                break;
            }
        }
        // the first sync is done: a later lost database is no longer "the user's files"
        if out.last.quiet && self.engine.cfg.first_sync {
            self.engine.cfg.first_sync = false;
            if let Ok(mut c) = load_config(&self.place.area) {
                c.first_sync = false;
                let _ = save_config(&self.place.area, &c);
            }
        }
        Ok(out)
    }

    /// Let a folder held as a mount point (or as suspiciously empty) be an ordinary folder again. It only happens with
    /// `confirm`: then what the server holds under it and the folder does not is deleted on the server by the next sync.
    pub fn release_mount(&mut self, path: &str, confirm: bool) -> Result<MountRelease, String> {
        let _pass = pass_lock(&self.place.area)?;
        self.reload_if_stale()?;
        let rel = path.trim_matches('/');
        match self.fs.held_state(rel) {
            HeldState::NotHeld => return Ok(MountRelease::NotHeld),
            HeldState::MountedNow => return Ok(MountRelease::StillMounted),
            HeldState::Held(_) => {}
        }
        let st = &self.engine.st;
        let missing = st
            .base
            .values()
            .filter(|b| !b.is_dir)
            .filter_map(|b| st.rpath(&b.rid))
            .filter(|p| eri_sync_core::names::is_under(p, rel) && p != rel)
            .filter(|p| std::fs::symlink_metadata(self.place.dir.join(p)).is_err())
            .count();
        if !confirm {
            return Ok(MountRelease::NeedsConfirm { missing });
        }
        self.fs.release_held(rel);
        let _ = std::fs::write(reopen_marker(&self.place.area), b"1"); // a running `watch` forgets it too
        Ok(MountRelease::Released { missing })
    }

    /// Let a quarantined file be decided: it is marked `released` and the next round uploads it, whatever the evidence
    /// (the server's deletion record, an ambiguous resync) says. The marker goes once the file is bound.
    pub fn release(&mut self, path: &str) -> Result<bool, String> {
        let _pass = pass_lock(&self.place.area)?; // not in the middle of a pass of another process
        self.reload_if_stale()?;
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
        self.loaded_gen = self.store.generation();
        let _ = std::fs::write(reopen_marker(&self.place.area), b"1"); // a running `watch` picks the decision up
        Ok(true)
    }

    /// True once (and the marker is gone) when another process decided something (`release`): the caller opens the folder
    /// again, so the engine plans from the state on disk.
    pub fn take_reopen(&self) -> bool {
        std::fs::remove_file(reopen_marker(&self.place.area)).is_ok()
    }
}

pub fn wait(secs: u64) {
    std::thread::sleep(Duration::from_secs(secs));
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp() -> PathBuf {
        let d = std::env::temp_dir().join(format!(
            "eri-vol-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(d.join("docs/.eri-sync")).unwrap();
        d
    }

    #[test]
    fn the_guard_passes_while_the_folder_is_there_and_fails_when_it_vanishes() {
        let d = tmp();
        let p = Place::new(&d.join("docs"), None);
        let g = VolumeGuard::new(&p);
        assert!(g.check().is_ok());
        std::fs::remove_dir_all(d.join("docs")).unwrap(); // what a force-detached volume looks like
        let why = g.check().unwrap_err();
        assert!(why.contains("not reachable"), "{why}");
        let _ = std::fs::remove_dir_all(d);
    }

    #[test]
    fn the_guard_sees_a_vanished_state_folder_outside_the_folder() {
        let d = tmp();
        let st = d.join("state");
        std::fs::create_dir_all(&st).unwrap();
        let g = VolumeGuard::new(&Place::new(&d.join("docs"), Some(&st)));
        assert!(g.check().is_ok());
        std::fs::remove_dir_all(&st).unwrap();
        assert!(g.check().is_err());
        let _ = std::fs::remove_dir_all(d);
    }

    #[test]
    fn a_file_in_place_of_the_folder_is_lost_too() {
        let d = tmp();
        let p = Place::new(&d.join("docs"), None);
        let g = VolumeGuard::new(&p);
        std::fs::remove_dir_all(d.join("docs")).unwrap();
        std::fs::write(d.join("docs"), b"x").unwrap();
        assert!(g.check().is_err());
        let _ = std::fs::remove_dir_all(d);
    }

    #[test]
    fn the_status_is_written_whole_with_its_reason() {
        let d = tmp();
        let area = d.join("docs/.eri-sync");
        write_status(
            &area,
            &StatusFile {
                version: 1,
                state: "volume_lost".into(),
                message: Some("folder is not reachable".into()),
                ..StatusFile::default()
            },
        );
        let s = read_status(&area).unwrap();
        assert_eq!(s.state, "volume_lost");
        assert!(s.message.unwrap().contains("reachable"));
        assert!(!area.join("status.json.tmp").exists());
        let _ = std::fs::remove_dir_all(d);
    }
}
