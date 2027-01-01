// SPDX-License-Identifier: MPL-2.0
//! The sync engine behind a C ABI, one pass per call (`include/eri_sync.h`, E7 of `docs/dev/eri-files-shared-folders.md`).
//!
//! The Android app runs one pass from a WorkManager job: it hands over the folder, the server, the space and the token as a JSON
//! text, and gets the folder's status back as JSON. Nothing stays alive between two calls except what the engine keeps in the
//! folder itself (its state database), so the system may kill the process at any moment: the engine is built for it (operation ids,
//! atomic installs, `docs/dev/eri-files-sync.md`).
//!
//! Rules of the boundary, the same as `eri-files-sync-ffi`:
//!
//! * every export takes plain C values and returns a JSON string the caller frees with `eri_sync_free_string`;
//! * every export is wrapped in `catch_unwind`: a panic becomes `{"error":{"code":"internal"}}`, never an unwind across the C frame;
//! * the token is scrubbed from every message that leaves.
//!
//! This file and `jni_entry.rs` are the only ones with `unsafe`.

use eri_sync_fs::app::{self, Config, Session};
use serde::Deserialize;
use serde_json::{Value, json};
use std::ffi::{CStr, CString, c_char};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::PathBuf;

#[cfg(feature = "jni")]
mod jni_entry;

/// Bumped on any incompatible change of the header.
pub const ABI_VERSION: u32 = 1;

/// What the app hands over for one pass.
#[derive(Deserialize, Debug)]
pub struct PassConfig {
    /// The folder on the phone.
    pub dir: String,
    pub url: String,
    pub space: String,
    pub token: String,
    pub device: String,
    /// The first pass of a folder that already holds files: they are the person's, upload them. Ignored once the folder is set up.
    #[serde(default)]
    pub adopt: bool,
    #[serde(default)]
    pub ca_file: Option<String>,
    /// The volume folds case (FAT and exFAT cards and drives, emulated shared storage): two names that differ only by case cannot
    /// both exist. Read only when the folder is set up. Default **true**: a wrong `true` blocks a rare pair of names, a wrong
    /// `false` could overwrite a file on a collision.
    #[serde(default = "yes")]
    pub case_insensitive: bool,
    /// Rounds of one pass (default 40, the command's).
    #[serde(default = "default_rounds")]
    pub rounds: u32,
    /// Kept so an older app's config still parses; it no longer confirms anything (a blind yes would also cover whatever
    /// the held set grew into). Use `confirm_mass_delete_digest`.
    #[serde(default)]
    pub confirm_mass_delete: bool,
    /// The person's yes for exactly the set of deletions held (`status.mass_delete.digest`).
    #[serde(default)]
    pub confirm_mass_delete_digest: Option<String>,
    /// The person's "restore" for exactly the set held: the deletions are undone (the files come back).
    #[serde(default)]
    pub restore_mass_delete_digest: Option<String>,
    /// Where the sync keeps its own files (database, status, lock, trash): outside the synced folder, in the app's private
    /// storage, so nothing of ours sits among the person's files. Empty: inside the folder (`<dir>/.eri-sync`). The folder is
    /// then recognised by an identity record; `rebind` (the app's decision) accepts a recreated folder.
    #[serde(default)]
    pub state_dir: Option<String>,
    /// Sync only this folder of the space (its path, `Inbox/Downloads`) instead of the whole space. Read only when the folder is
    /// set up; the engine then follows the folder by id.
    #[serde(default)]
    pub folder: Option<String>,
    /// `two-way` (default), `upload-only` (a mirror: nothing comes back) or `download-only` (nothing is sent). Read only when the
    /// folder is set up.
    #[serde(default)]
    pub direction: Option<String>,
}

fn yes() -> bool {
    true
}

fn default_rounds() -> u32 {
    40
}

struct Fail {
    code: &'static str,
    msg: String,
}
fn fail(code: &'static str, msg: impl Into<String>) -> Fail {
    Fail {
        code,
        msg: msg.into(),
    }
}

fn scrub(s: &str, token: &str) -> String {
    if token.is_empty() {
        s.to_owned()
    } else {
        s.replace(token, "***")
    }
}

/// Everything the engine reports about a pass that ran (also for "the server did not answer": that is a state, not an error).
fn pass(cfg: &PassConfig) -> Result<Value, Fail> {
    if cfg.dir.is_empty() || cfg.url.is_empty() || cfg.space.is_empty() || cfg.token.is_empty() {
        return Err(fail("bad_config", "dir, url, space and token are required"));
    }
    let dir = PathBuf::from(&cfg.dir);
    let state = cfg
        .state_dir
        .as_deref()
        .filter(|s| !s.is_empty())
        .map(PathBuf::from);
    let place = app::Place::new(&dir, state.as_deref());
    let c = Config {
        url: cfg.url.clone(),
        space: cfg.space.clone(),
        token: cfg.token.clone(),
        token_keychain: None,
        token_external: true,
        device: cfg.device.clone(),
        first_sync: cfg.adopt,
        case_insensitive: cfg.case_insensitive,
        ca_file: cfg.ca_file.clone(),
        ..Config::default()
    };
    if app::config_path(&place.area).exists() {
        // set up already: the connection details may have moved on (a new token, a new address), the folder's history may not
        let mut cur = app::load_config(&place.area).map_err(|e| fail("bad_config", e))?;
        if cur.space != c.space {
            return Err(fail(
                "bad_config",
                "this folder is paired with another space",
            ));
        }
        cur.url = c.url;
        // the app holds the token and sends it on every pass: it is not kept in the folder (shared storage can be read by other apps),
        // and a folder set up by an earlier version loses the copy it had
        cur.token = c.token;
        cur.token_external = true;
        cur.device = c.device;
        cur.ca_file = c.ca_file;
        app::save_config(&place.area, &cur).map_err(|e| fail("io", e))?;
    } else {
        let mut c = c;
        c.folder = cfg.folder.clone().filter(|f| !f.is_empty());
        c.direction = cfg.direction.clone().filter(|d| !d.is_empty());
        c.direction().map_err(|e| fail("bad_config", e))?;
        let ca = match &c.ca_file {
            Some(p) => Some(std::fs::read(p).map_err(|e| fail("bad_config", format!("{p}: {e}")))?),
            None => None,
        };
        app::resolve_folder(&mut c, ca.as_deref()).map_err(|e| fail("bad_config", e))?;
        app::init(&place, &c).map_err(|e| fail("io", e))?;
    }
    let answer = match (
        cfg.confirm_mass_delete_digest
            .as_deref()
            .filter(|d| !d.is_empty()),
        cfg.restore_mass_delete_digest
            .as_deref()
            .filter(|d| !d.is_empty()),
    ) {
        (None, None) => None,
        (Some(_), Some(_)) => {
            return Err(fail(
                "bad_argument",
                "confirm_mass_delete_digest and restore_mass_delete_digest exclude each other",
            ));
        }
        (Some(d), None) => {
            Some(app::mass_decision("confirm", d).map_err(|e| fail("bad_argument", e))?)
        }
        (None, Some(d)) => {
            Some(app::mass_decision("restore", d).map_err(|e| fail("bad_argument", e))?)
        }
    };
    let mut s = Session::open_with_token(&place, answer, Some(cfg.token.clone()))
        .map_err(|e| fail("bad_config", e))?;
    let o = s.sync_once(cfg.rounds.clamp(1, 200)).map_err(|e| {
        if e.contains("already working") {
            fail("busy", e)
        } else {
            fail("transport", e)
        }
    })?;
    Ok(json!({
        "rounds": o.rounds,
        "converged": o.converged,
        "status": status_value(&place.area),
    }))
}

fn status_area(dir: &std::path::Path) -> PathBuf {
    let inside = dir.join(eri_sync_fs::dirfs::AREA);
    if !inside.join("status.json").exists() && dir.join("status.json").exists() {
        dir.to_owned()
    } else {
        inside
    }
}

/// `area`: the folder that holds `status.json` (the sync's state folder).
fn status_value(area: &std::path::Path) -> Value {
    let st = app::read_status(area).unwrap_or_default();
    let st = if st.version == 0 {
        app::StatusFile {
            version: 1,
            state: "never".into(),
            ..st
        }
    } else {
        st
    };
    serde_json::to_value(st).unwrap_or(Value::Null)
}

fn error_json(f: &Fail, token: &str) -> Value {
    json!({"error": {"code": f.code, "message": scrub(&f.msg, token)}})
}

fn to_c(v: Value) -> *mut c_char {
    CString::new(v.to_string())
        .unwrap_or_else(|_| {
            c"{\"error\":{\"code\":\"internal\",\"message\":\"nul in output\"}}".to_owned()
        })
        .into_raw()
}

/// The whole of an export, as a Rust string in and a Rust string out (what the JNI entry uses, too).
pub fn pass_json(config_json: &str) -> String {
    let cfg: PassConfig = match serde_json::from_str(config_json) {
        Ok(c) => c,
        Err(e) => {
            // a parse message may quote the text, which holds the token: say only where, never what
            let at = format!("line {} column {}", e.line(), e.column());
            return error_json(
                &fail("bad_argument", format!("unreadable config ({at})")),
                "",
            )
            .to_string();
        }
    };
    let token = cfg.token.clone();
    match catch_unwind(AssertUnwindSafe(|| pass(&cfg))) {
        Ok(Ok(mut v)) => {
            if let Some(o) = v.as_object_mut() {
                o.insert("ok".into(), Value::Bool(true));
            }
            v.to_string()
        }
        Ok(Err(f)) => error_json(&f, &token).to_string(),
        Err(_) => error_json(&fail("internal", "panic"), &token).to_string(),
    }
}

/// The folder's status file, without running a pass: `{"ok":true,"status":{...}}`.
pub fn status_json(dir: &str) -> String {
    match catch_unwind(AssertUnwindSafe(|| {
        status_value(&status_area(std::path::Path::new(dir)))
    })) {
        Ok(v) => json!({"ok": true, "status": v}).to_string(),
        Err(_) => error_json(&fail("internal", "panic"), "").to_string(),
    }
}

/// `p` as `&str`, or the error JSON text.
///
/// # Safety
/// `p` is null or points to a NUL-terminated string valid for the duration of the call (the header's contract).
unsafe fn arg<'a>(p: *const c_char, what: &str) -> Result<&'a str, String> {
    if p.is_null() {
        return Err(error_json(&fail("bad_argument", format!("{what} is null")), "").to_string());
    }
    // SAFETY: non-null, and the caller guarantees a valid NUL-terminated string (see this function's contract).
    unsafe { CStr::from_ptr(p) }.to_str().map_err(|_| {
        error_json(&fail("bad_argument", format!("{what} is not UTF-8")), "").to_string()
    })
}

fn out(s: String) -> *mut c_char {
    to_c(serde_json::from_str(&s).unwrap_or(Value::Null))
}

/// Version of the ABI.
#[unsafe(no_mangle)]
pub extern "C" fn eri_sync_abi_version() -> u32 {
    ABI_VERSION
}

/// One pass of the engine over one folder. See the header for the config and the answer.
///
/// # Safety
/// `config_json` is null or a valid NUL-terminated string.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn eri_sync_pass(config_json: *const c_char) -> *mut c_char {
    // SAFETY: the contract of this function.
    match unsafe { arg(config_json, "config_json") } {
        Ok(s) => out(pass_json(s)),
        Err(e) => out(e),
    }
}

/// The status file of a folder, without running a pass. `dir` is the synced folder (its status is `<dir>/.eri-sync/status.json`)
/// or, for a folder whose state lives elsewhere (`state_dir` of a pass), that state folder itself.
///
/// # Safety
/// `dir` is null or a valid NUL-terminated string.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn eri_sync_status(dir: *const c_char) -> *mut c_char {
    // SAFETY: the contract of this function.
    match unsafe { arg(dir, "dir") } {
        Ok(s) => out(status_json(s)),
        Err(e) => out(e),
    }
}

/// Release a string returned by any export. A null pointer is ignored.
///
/// # Safety
/// `p` is null or a pointer returned by this library and not yet freed.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn eri_sync_free_string(p: *mut c_char) {
    if !p.is_null() {
        // SAFETY: the pointer came from `CString::into_raw` in `to_c` and is freed exactly once (the contract).
        drop(unsafe { CString::from_raw(p) });
    }
}
