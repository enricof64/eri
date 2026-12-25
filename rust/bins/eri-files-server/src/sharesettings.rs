// SPDX-License-Identifier: MPL-2.0
//! Stored settings for public links (docs/dev/eri-files-share-links.md, "settings"): what the administrator changes at runtime
//! instead of editing environment variables and restarting. The environment stays the bootstrap default; a stored value overrides
//! it, always inside the hard ceilings below, and clearing a field gives the environment value back.
//!
//! The file lives in the volume's `.eri` directory (NOT inside `shares`, the only part the gateway mounts) and is replaced
//! atomically. A file that cannot be read or is not valid is ignored: the server then runs on the environment alone.

use crate::config::{Config, MAX_LIFE_DAYS, OverLimit};
use serde_json::{Map, Value, json};
use std::os::unix::fs::OpenOptionsExt;
use std::path::PathBuf;
use std::sync::RwLock;

/// Hard ceilings: no stored value goes above these, whatever the administrator sends.
pub const MAX_LIMIT_MB: u64 = 100_000_000;
pub const MAX_ACTIVE_CEILING: u64 = 1_000_000;

/// The fields a stored file may hold, in the order they are reported. Each is optional; `null` or absent = the environment value.
const FIELDS: [&str; 8] = [
    "default_days",
    "max_days",
    "max_mb",
    "max_active",
    "quota_mb",
    "scan",
    "over_limit",
    "scan_max_mb",
];

#[derive(Default)]
pub struct ShareSettings {
    path: Option<PathBuf>,
    stored: RwLock<Map<String, Value>>,
}

fn bad(m: impl Into<String>) -> String {
    m.into()
}

fn int(v: &Value, name: &str, lo: u64, hi: u64) -> Result<u64, String> {
    v.as_u64()
        .filter(|n| (lo..=hi).contains(n))
        .ok_or_else(|| bad(format!("{name} must be a whole number from {lo} to {hi}")))
}

impl ShareSettings {
    /// Reads the stored file (if any). `path` is `None` when the server has no share volume: nothing is then persisted.
    pub fn load(path: Option<PathBuf>) -> ShareSettings {
        let stored = path
            .as_ref()
            .and_then(|p| std::fs::read_to_string(p).ok())
            .and_then(|t| serde_json::from_str::<Value>(&t).ok())
            .and_then(|v| v.as_object().cloned())
            .unwrap_or_default();
        let s = ShareSettings {
            path,
            stored: RwLock::new(Map::new()),
        };
        // a stored file is checked against the same rules as a write, against the environment of THIS start: a value that is no
        // longer valid (the environment moved, the file was edited by hand) is dropped, not trusted
        *s.stored.write().unwrap_or_else(|e| e.into_inner()) = stored;
        s
    }

    fn snapshot(&self) -> Map<String, Value> {
        self.stored
            .read()
            .unwrap_or_else(|e| e.into_inner())
            .clone()
    }

    /// The stored fields only (what the administrator set).
    pub fn stored(&self) -> Value {
        Value::Object(self.snapshot())
    }

    /// The configuration the requests should see: the environment config with the stored values on top, inside the ceilings.
    /// An invalid stored value is skipped, so a bad file never makes a link more permissive than the environment allows.
    pub fn effective(&self, env: &Config) -> Config {
        let mut c = env.clone();
        let s = self.snapshot();
        if let Some(d) = s
            .get("max_days")
            .and_then(|v| int(v, "", 1, MAX_LIFE_DAYS as u64).ok())
        {
            c.share_max_life_secs = d as i64 * 86_400;
        }
        let max = (c.share_max_life_secs / 86_400).clamp(1, MAX_LIFE_DAYS);
        if let Some(d) = s
            .get("default_days")
            .and_then(|v| int(v, "", 1, MAX_LIFE_DAYS as u64).ok())
        {
            c.share_default_days = d as i64;
        }
        c.share_default_days = c.share_default_days.clamp(1, max);
        if let Some(n) = s
            .get("max_mb")
            .and_then(|v| int(v, "", 0, MAX_LIMIT_MB).ok())
        {
            c.share_max_bytes = n * 1024 * 1024;
        }
        if let Some(n) = s
            .get("quota_mb")
            .and_then(|v| int(v, "", 0, MAX_LIMIT_MB).ok())
        {
            c.share_quota_bytes = n * 1024 * 1024;
        }
        if let Some(n) = s
            .get("max_active")
            .and_then(|v| int(v, "", 0, MAX_ACTIVE_CEILING).ok())
        {
            c.share_max_active = n;
        }
        match s.get("over_limit").and_then(Value::as_str) {
            Some("block") => c.share_over_limit = OverLimit::Block,
            Some("allow_unscanned") => c.share_over_limit = OverLimit::AllowUnscanned,
            _ => {}
        }
        // the scan can be required from here, never dropped: switching it off stays an environment decision
        if s.get("scan") == Some(&Value::Bool(true)) {
            c.share_scan = true;
        }
        let env_mb = env.share_scan_max_bytes / (1024 * 1024);
        if let Some(n) = s
            .get("scan_max_mb")
            .and_then(|v| int(v, "", 1, env_mb.max(1)).ok())
        {
            c.share_scan_max_bytes = n * 1024 * 1024;
        }
        c
    }

    /// Merges a patch into the stored values (`null` clears a field), checks the result and writes it. Returns the new stored values.
    /// Unknown fields are refused rather than ignored, so a typo does not look like a change that took effect.
    pub fn patch(&self, env: &Config, patch: &Value) -> Result<Value, String> {
        let p = patch
            .as_object()
            .ok_or_else(|| bad("a JSON object is required"))?;
        let mut next = self.snapshot();
        for (k, v) in p {
            if !FIELDS.contains(&k.as_str()) {
                return Err(bad(format!("unknown setting `{k}`")));
            }
            if v.is_null() {
                next.remove(k);
                continue;
            }
            match k.as_str() {
                "default_days" | "max_days" => {
                    int(v, k, 1, MAX_LIFE_DAYS as u64)?;
                }
                "max_mb" | "quota_mb" => {
                    int(v, k, 0, MAX_LIMIT_MB)?;
                }
                "max_active" => {
                    int(v, k, 0, MAX_ACTIVE_CEILING)?;
                }
                "scan_max_mb" => {
                    let env_mb = (env.share_scan_max_bytes / (1024 * 1024)).max(1);
                    int(v, k, 1, env_mb).map_err(|_| {
                        bad(format!(
                            "scan_max_mb must be a whole number from 1 to {env_mb} (the scanner's own limit)"
                        ))
                    })?;
                }
                "scan" if v != &Value::Bool(true) => {
                    return Err(bad(
                        "scan can only be set to true here: switching the virus scan off is a decision of the server's environment (ERI_FILES_SHARE_SCAN)",
                    ));
                }
                "over_limit" if !matches!(v.as_str(), Some("allow_unscanned" | "block")) => {
                    return Err(bad("over_limit must be allow_unscanned or block"));
                }
                _ => {}
            }
            next.insert(k.clone(), v.clone());
        }
        // the default must fit in the ceiling it will run under
        let max = match next.get("max_days").and_then(Value::as_i64) {
            Some(d) => d,
            None => env.share_max_life_secs / 86_400,
        }
        .clamp(1, MAX_LIFE_DAYS);
        if let Some(d) = next.get("default_days").and_then(Value::as_i64)
            && d > max
        {
            return Err(bad(format!(
                "default_days ({d}) cannot be above max_days ({max})"
            )));
        }
        self.write(&next)?;
        *self.stored.write().unwrap_or_else(|e| e.into_inner()) = next.clone();
        Ok(Value::Object(next))
    }

    /// Forgets every stored value: back to the environment.
    pub fn reset(&self) -> Result<(), String> {
        self.write(&Map::new())?;
        self.stored
            .write()
            .unwrap_or_else(|e| e.into_inner())
            .clear();
        Ok(())
    }

    fn write(&self, m: &Map<String, Value>) -> Result<(), String> {
        let Some(p) = &self.path else {
            return Err(bad("this server has no share volume to keep settings in"));
        };
        let io = |_: std::io::Error| bad("the settings could not be written");
        if let Some(d) = p.parent() {
            std::fs::create_dir_all(d).map_err(io)?;
        }
        let tmp = p.with_extension("json.tmp");
        {
            use std::io::Write;
            let mut f = std::fs::OpenOptions::new()
                .write(true)
                .create(true)
                .truncate(true)
                .mode(0o600)
                .open(&tmp)
                .map_err(io)?;
            f.write_all(json!(m).to_string().as_bytes()).map_err(io)?;
            f.sync_all().map_err(io)?;
        }
        std::fs::rename(&tmp, p).map_err(io)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn env(extra: &[(&str, &str)]) -> Config {
        let mut v = vec![("ERI_FILES_VOLUMES", "main=/unused")];
        v.extend_from_slice(extra);
        Config::from_source(&v[..]).unwrap()
    }

    fn tmp(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("erif-sset-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        d.join("share-settings.json")
    }

    #[test]
    fn nothing_stored_means_the_environment() {
        let e = env(&[("ERI_FILES_SHARE_MAX_LIFE_DAYS", "30")]);
        let s = ShareSettings::load(None);
        let c = s.effective(&e);
        assert_eq!(c.share_max_life_secs, 30 * 86_400);
        assert_eq!(c.share_default_days, 7);
        assert_eq!(c.share_max_bytes, 0);
    }

    #[test]
    fn a_stored_value_overrides_the_environment_inside_the_ceilings() {
        let p = tmp("override");
        let e = env(&[("ERI_FILES_SHARE_MAX_MB", "10")]);
        let s = ShareSettings::load(Some(p.clone()));
        s.patch(
            &e,
            &json!({"max_days": 14, "default_days": 3, "max_mb": 5, "max_active": 4, "over_limit": "block"}),
        )
        .unwrap();
        let c = s.effective(&e);
        assert_eq!(
            (
                c.share_max_life_secs,
                c.share_default_days,
                c.share_max_bytes,
                c.share_max_active
            ),
            (14 * 86_400, 3, 5 * 1024 * 1024, 4)
        );
        assert_eq!(c.share_over_limit, OverLimit::Block);
        // it survives a restart, and clearing a field gives the environment value back
        let again = ShareSettings::load(Some(p.clone()));
        assert_eq!(again.effective(&e).share_max_active, 4);
        again.patch(&e, &json!({"max_mb": null})).unwrap();
        assert_eq!(again.effective(&e).share_max_bytes, 10 * 1024 * 1024);
        again.reset().unwrap();
        assert_eq!(again.stored(), json!({}));
        let _ = std::fs::remove_dir_all(p.parent().unwrap());
    }

    #[test]
    fn the_hard_ceilings_hold() {
        let p = tmp("ceil");
        let e = env(&[]);
        let s = ShareSettings::load(Some(p.clone()));
        for bad in [
            json!({"max_days": 91}),
            json!({"max_days": 0}),
            json!({"max_days": -1}),
            json!({"max_days": "30"}),
            json!({"default_days": 91}),
            json!({"max_mb": MAX_LIMIT_MB + 1}),
            json!({"max_active": MAX_ACTIVE_CEILING + 1}),
            json!({"scan": false}),
            json!({"scan_max_mb": 5000}),
            json!({"over_limit": "maybe"}),
            json!({"typo_days": 3}),
            json!({"max_days": 5, "default_days": 6}),
            json!([1]),
        ] {
            assert!(s.patch(&e, &bad).is_err(), "{bad}");
        }
        assert_eq!(s.stored(), json!({}), "a refused patch stores nothing");
        // the scan can be tightened, never dropped, and the scanner's limit only lowered
        let off = env(&[("ERI_FILES_SHARE_SCAN", "0")]);
        s.patch(&off, &json!({"scan": true, "scan_max_mb": 100}))
            .unwrap();
        let c = s.effective(&off);
        assert!(c.share_scan);
        assert_eq!(c.share_scan_max_bytes, 100 * 1024 * 1024);
        let _ = std::fs::remove_dir_all(p.parent().unwrap());
    }

    #[test]
    fn a_hand_edited_file_never_goes_past_the_ceilings() {
        let p = tmp("hand");
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(
            &p,
            r#"{"max_days":400,"scan":false,"max_mb":"x","default_days":80,"over_limit":"block"}"#,
        )
        .unwrap();
        let e = env(&[("ERI_FILES_SHARE_MAX_LIFE_DAYS", "20")]);
        let c = ShareSettings::load(Some(p.clone())).effective(&e);
        assert_eq!(c.share_max_life_secs, 20 * 86_400, "400 is ignored");
        assert_eq!(c.share_default_days, 20, "a default is cut to the ceiling");
        assert!(c.share_scan, "false is ignored");
        assert_eq!(c.share_max_bytes, 0);
        assert_eq!(c.share_over_limit, OverLimit::Block);
        std::fs::write(&p, "not json").unwrap();
        assert_eq!(ShareSettings::load(Some(p.clone())).stored(), json!({}));
        let _ = std::fs::remove_dir_all(p.parent().unwrap());
    }
}
