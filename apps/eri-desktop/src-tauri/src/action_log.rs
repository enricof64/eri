// SPDX-License-Identifier: AGPL-3.0-only
//! Computer use, phase 3: the local, append-only log of what the app did (or refused) on the computer. METADATA ONLY, by construction:
//! the entry type has no field that could hold file contents, typed text, clipboard, screenshots or command output (design 4.5).
//! One JSON object per line in `actions.jsonl` next to `config.json` (0600 on Unix), 30 days, pruned on open. The design names a
//! SQLite file; a JSON-lines file keeps this PR free of a new native dependency and is enough for "recent actions" and undo hooks (which
//! phase 4 adds with the first tools that can be undone).
#![allow(dead_code)]

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::io::Write;
use std::path::{Path, PathBuf};

pub const FILE: &str = "actions.jsonl";
pub const KEEP_DAYS: u64 = 30;
const TARGET_MAX: usize = 300;
const MAX_FILE_BYTES: u64 = 8 * 1024 * 1024;

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Entry {
    /// unix seconds
    pub ts: u64,
    pub tool: String,
    /// `computer_policy::Kind::name()`
    pub class: String,
    /// `run` | `ask_approved` | `ask_denied` | `ask_expired` | `refused:<why>` | `stopped`
    pub decision: String,
    /// who decided: `policy:L2`, `person`, `kill_switch`
    pub decided_by: String,
    /// SHA-256 of the arguments as the server sent them (to tell two calls apart without keeping them)
    pub args_hash: String,
    /// canonical path, app name or host: redacted and clipped, never content
    pub target: String,
    pub turn_id: String,
    /// `ok` | `error:<code>` | `cancelled`
    pub status: String,
    /// sizes and codes only
    pub bytes: Option<u64>,
    pub exit_code: Option<i32>,
}

pub fn hash_args(args_json: &str) -> String {
    format!("{:x}", Sha256::digest(args_json.as_bytes()))
}

/// Clips and redacts a target before it is written.
pub fn clean_target(t: &str) -> String {
    let (r, _) = crate::computer_policy::redact(t);
    r.chars().filter(|c| !c.is_control()).take(TARGET_MAX).collect()
}

pub fn path(config_path: &Path) -> PathBuf {
    config_path.with_file_name(FILE)
}

pub fn append(config_path: &Path, e: &Entry) -> Result<(), String> {
    let p = path(config_path);
    if let Some(d) = p.parent() {
        std::fs::create_dir_all(d).map_err(|e| e.to_string())?;
    }
    let mut e = e.clone();
    e.target = clean_target(&e.target);
    let line = serde_json::to_string(&e).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    let mut f = {
        use std::os::unix::fs::OpenOptionsExt;
        std::fs::OpenOptions::new().append(true).create(true).mode(0o600).open(&p)
    }
    .map_err(|e| e.to_string())?;
    #[cfg(not(unix))]
    let mut f = std::fs::OpenOptions::new().append(true).create(true).open(&p).map_err(|e| e.to_string())?;
    writeln!(f, "{line}").map_err(|e| e.to_string())
}

/// Newest last. Lines that do not parse are skipped (a half-written last line after a crash must not hide the rest).
pub fn read_all(config_path: &Path) -> Vec<Entry> {
    std::fs::read_to_string(path(config_path))
        .map(|s| s.lines().filter_map(|l| serde_json::from_str(l).ok()).collect())
        .unwrap_or_default()
}

pub fn recent(config_path: &Path, n: usize) -> Vec<Entry> {
    let all = read_all(config_path);
    let skip = all.len().saturating_sub(n);
    all.into_iter().skip(skip).collect()
}

/// Drops entries older than `KEEP_DAYS` and, if the file is still over the size cap, the oldest ones. Returns how many were dropped.
pub fn prune(config_path: &Path, now: u64) -> usize {
    let all = read_all(config_path);
    let before = all.len();
    let cutoff = now.saturating_sub(KEEP_DAYS * 86400);
    let mut keep: Vec<Entry> = all.into_iter().filter(|e| e.ts >= cutoff).collect();
    let mut size: u64 = keep.iter().map(|e| serde_json::to_string(e).map(|s| s.len() as u64 + 1).unwrap_or(0)).sum();
    while size > MAX_FILE_BYTES && !keep.is_empty() {
        let e = keep.remove(0);
        size = size.saturating_sub(serde_json::to_string(&e).map(|s| s.len() as u64 + 1).unwrap_or(0));
    }
    if keep.len() == before {
        return 0;
    }
    let text: String = keep.iter().filter_map(|e| serde_json::to_string(e).ok()).map(|l| l + "\n").collect();
    let tmp = path(config_path).with_extension("tmp");
    if std::fs::write(&tmp, text).is_ok() {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600));
        }
        let _ = std::fs::rename(&tmp, path(config_path));
    }
    before - keep.len()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dir(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("eri-al-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        d
    }

    fn e(ts: u64, tool: &str) -> Entry {
        Entry { ts, tool: tool.into(), class: "read".into(), decision: "run".into(), decided_by: "policy:L2".into(), args_hash: hash_args("{}"), target: "/Users/a/Documents/ERI/x.txt".into(),
                turn_id: "t1".into(), status: "ok".into(), bytes: Some(10), exit_code: None }
    }

    #[test]
    fn append_read_recent_and_private_file() {
        let d = dir("a");
        let cfg = d.join("config.json");
        for i in 0..5 {
            append(&cfg, &e(1000 + i, "computer.read_file")).unwrap();
        }
        assert_eq!(read_all(&cfg).len(), 5);
        assert_eq!(recent(&cfg, 2).iter().map(|x| x.ts).collect::<Vec<_>>(), vec![1003, 1004]);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(path(&cfg)).unwrap().permissions().mode() & 0o777, 0o600);
        }
        let _ = std::fs::remove_dir_all(d);
    }

    #[test]
    fn the_entry_has_no_place_for_content() {
        let v = serde_json::to_value(e(1, "t")).unwrap();
        let mut keys: Vec<_> = v.as_object().unwrap().keys().cloned().collect();
        keys.sort();
        assert_eq!(keys, ["args_hash", "bytes", "class", "decided_by", "decision", "exit_code", "status", "target", "tool", "ts", "turn_id"]);
    }

    #[test]
    fn targets_are_redacted_clipped_and_single_line() {
        let long = "x".repeat(1000);
        assert_eq!(clean_target(&long).len(), TARGET_MAX);
        assert!(!clean_target(&format!("run {}{} now", "sbdesk_", "A".repeat(43))).contains("sbdesk_AAAA"));
        assert!(!clean_target("a\nb\u{7}c").contains(['\n', '\u{7}']));
        let d = dir("b");
        let cfg = d.join("config.json");
        let mut x = e(1, "t");
        x.target = format!("password={}", "q".repeat(12));
        append(&cfg, &x).unwrap();
        assert!(!std::fs::read_to_string(path(&cfg)).unwrap().contains("qqqq"));
        let _ = std::fs::remove_dir_all(d);
    }

    #[test]
    fn a_torn_last_line_does_not_hide_the_rest() {
        let d = dir("c");
        let cfg = d.join("config.json");
        append(&cfg, &e(1, "a")).unwrap();
        std::fs::OpenOptions::new().append(true).open(path(&cfg)).unwrap().write_all(b"{\"ts\":2,\"tool\":\"b\"").unwrap();
        assert_eq!(read_all(&cfg).len(), 1);
        let _ = std::fs::remove_dir_all(d);
    }

    #[test]
    fn prune_drops_old_entries_only() {
        let d = dir("d");
        let cfg = d.join("config.json");
        let now = 100 * 86400;
        append(&cfg, &e(now - 40 * 86400, "old")).unwrap();
        append(&cfg, &e(now - 29 * 86400, "kept")).unwrap();
        assert_eq!(prune(&cfg, now), 1);
        assert_eq!(read_all(&cfg).iter().map(|x| x.tool.as_str()).collect::<Vec<_>>(), vec!["kept"]);
        assert_eq!(prune(&cfg, now), 0);
        let _ = std::fs::remove_dir_all(d);
    }

    #[test]
    fn args_hash_is_stable_and_hides_the_args() {
        assert_eq!(hash_args("{\"a\":1}"), hash_args("{\"a\":1}"));
        assert_ne!(hash_args("{\"a\":1}"), hash_args("{\"a\":2}"));
        assert_eq!(hash_args("x").len(), 64);
    }
}
