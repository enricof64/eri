// SPDX-License-Identifier: AGPL-3.0-only
//! Spending caps shared with QuERI (SPEC §789.7): the same file `eri budget` reads and writes, `eri-budget.json` in the agent directory
//! (`ERI_CODING_AGENT_DIR`, else `~/.eri/agent`), format in `eri-pi/cli/src/budget.ts`. The window shows and edits the same numbers.
//!
//! `{ "version": 1, "per_conversation_usd": 2, "per_month_usd": 20, "providers": { "openrouter": { "per_month_usd": 50 } } }`
//! A cap of 0 is the person turning it off. A missing or damaged file means the defaults, never «no caps».

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

pub const FILE: &str = "eri-budget.json";
pub const DEFAULT_PER_CONVERSATION_USD: f64 = 2.0;
pub const DEFAULT_PER_MONTH_USD: f64 = 20.0;
pub const MAX_CAP_USD: f64 = 100_000.0;

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
pub struct Caps {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub per_conversation_usd: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub per_month_usd: Option<f64>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Budget {
    pub version: u8,
    pub per_conversation_usd: f64,
    pub per_month_usd: f64,
    #[serde(default)]
    pub providers: BTreeMap<String, Caps>,
}

impl Default for Budget {
    fn default() -> Self {
        Budget { version: 1, per_conversation_usd: DEFAULT_PER_CONVERSATION_USD, per_month_usd: DEFAULT_PER_MONTH_USD, providers: BTreeMap::new() }
    }
}

fn cap(v: Option<&Value>) -> Option<f64> {
    v.and_then(Value::as_f64).filter(|n| n.is_finite() && (0.0..=MAX_CAP_USD).contains(n))
}

fn id_ok(s: &str) -> bool {
    let b = s.as_bytes();
    (2..=24).contains(&b.len()) && b[0].is_ascii_lowercase() && b.iter().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'-')
}

/// Field by field: what is out of range falls back to the default, so a damaged file never removes the caps.
pub fn parse(raw: &Value) -> Budget {
    let mut b = Budget { per_conversation_usd: cap(raw.get("per_conversation_usd")).unwrap_or(DEFAULT_PER_CONVERSATION_USD), per_month_usd: cap(raw.get("per_month_usd")).unwrap_or(DEFAULT_PER_MONTH_USD), ..Default::default() };
    if let Some(p) = raw.get("providers").and_then(Value::as_object) {
        for (id, v) in p {
            if !id_ok(id) {
                continue;
            }
            let c = Caps { per_conversation_usd: cap(v.get("per_conversation_usd")), per_month_usd: cap(v.get("per_month_usd")) };
            if c != Caps::default() {
                b.providers.insert(id.clone(), c);
            }
        }
    }
    b
}

/// What applies to one source: its override, else the defaults. `(per conversation, per month)`.
pub fn caps_for(b: &Budget, id: &str) -> (f64, f64) {
    let c = b.providers.get(id);
    (c.and_then(|c| c.per_conversation_usd).unwrap_or(b.per_conversation_usd), c.and_then(|c| c.per_month_usd).unwrap_or(b.per_month_usd))
}

/// A budget the page sent, checked like a file read: bad numbers are refused, not repaired.
pub fn validate(b: &Budget) -> Result<(), &'static str> {
    let ok = |n: f64| n.is_finite() && (0.0..=MAX_CAP_USD).contains(&n);
    if !ok(b.per_conversation_usd) || !ok(b.per_month_usd) {
        return Err("cap: dollars, 0-100000");
    }
    for (id, c) in &b.providers {
        if !id_ok(id) || !c.per_conversation_usd.map(ok).unwrap_or(true) || !c.per_month_usd.map(ok).unwrap_or(true) {
            return Err("cap: dollars, 0-100000, for a valid source id");
        }
    }
    Ok(())
}

/// `ERI_CODING_AGENT_DIR`, else `~/.eri/agent` (HOME, or USERPROFILE on Windows): QuERI's own agent directory.
pub fn agent_dir(env: &dyn Fn(&str) -> Option<String>) -> Option<PathBuf> {
    if let Some(d) = env("ERI_CODING_AGENT_DIR").filter(|d| !d.is_empty()) {
        return Some(PathBuf::from(d));
    }
    env("HOME").or_else(|| env("USERPROFILE")).filter(|h| !h.is_empty()).map(|h| PathBuf::from(h).join(".eri").join("agent"))
}

pub fn path() -> Option<PathBuf> {
    agent_dir(&|k| std::env::var(k).ok()).map(|d| d.join(FILE))
}

pub fn load_from(path: &Path) -> Budget {
    std::fs::read(path).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).map(|v| parse(&v)).unwrap_or_default()
}

pub fn save_to(path: &Path, b: &Budget) -> Result<(), String> {
    validate(b)?;
    if let Some(d) = path.parent() {
        std::fs::create_dir_all(d).map_err(|e| e.to_string())?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            if !d.join(FILE).exists() && d.read_dir().map(|mut r| r.next().is_none()).unwrap_or(false) {
                let _ = std::fs::set_permissions(d, std::fs::Permissions::from_mode(0o700));
            }
        }
    }
    let tmp = path.with_extension("tmp");
    std::fs::write(&tmp, format!("{}\n", serde_json::to_string_pretty(&Budget { version: 1, ..b.clone() }).map_err(|e| e.to_string())?)).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600));
    }
    std::fs::rename(&tmp, path).map_err(|e| e.to_string())
}

pub fn load() -> Budget {
    path().map(|p| load_from(&p)).unwrap_or_default()
}

pub fn save(b: &Budget) -> Result<(), String> {
    save_to(&path().ok_or("no home folder")?, b)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn defaults_and_a_damaged_file_keep_the_caps() {
        assert_eq!(load_from(Path::new("/nonexistent/eri-budget.json")), Budget::default());
        let b = parse(&json!({"per_conversation_usd": -1, "per_month_usd": "x", "providers": {"Bad Id": {"per_month_usd": 1}, "openrouter": {"per_month_usd": 50, "per_conversation_usd": null}, "x": 1}}));
        assert_eq!((b.per_conversation_usd, b.per_month_usd), (2.0, 20.0));
        assert_eq!(b.providers.len(), 1);
        assert_eq!(caps_for(&b, "openrouter"), (2.0, 50.0));
        assert_eq!(caps_for(&b, "other"), (2.0, 20.0));
    }

    #[test]
    fn the_file_is_the_one_qur_i_writes() {
        // the exact shape of `eri budget set --provider openrouter --per-month 35` (eri-pi/cli/test/budget.test.ts)
        let b = parse(&json!({"version":1,"per_conversation_usd":2,"per_month_usd":20,"providers":{"openrouter":{"per_month_usd":35}}}));
        assert_eq!(caps_for(&b, "openrouter"), (2.0, 35.0));
        let j = serde_json::to_value(&b).unwrap();
        assert_eq!(j["providers"]["openrouter"], json!({"per_month_usd": 35.0}), "an unset field is absent, not null");
    }

    #[test]
    fn a_page_cannot_save_nonsense_and_the_file_is_private() {
        let mut b = Budget::default();
        b.per_month_usd = f64::NAN;
        assert!(validate(&b).is_err());
        b.per_month_usd = 1e9;
        assert!(validate(&b).is_err());
        b = Budget::default();
        b.providers.insert("Bad Id".into(), Caps::default());
        assert!(validate(&b).is_err());
        let dir = std::env::temp_dir().join(format!("eri-budget-test-{}", std::process::id())).join("agent");
        let p = dir.join(FILE);
        let mut ok = Budget::default();
        ok.per_conversation_usd = 0.0; // switched off, valid
        save_to(&p, &ok).unwrap();
        assert_eq!(load_from(&p), ok);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(&p).unwrap().permissions().mode() & 0o777, 0o600);
        }
        let _ = std::fs::remove_dir_all(dir.parent().unwrap());
    }

    #[test]
    fn the_directory_is_quer_is() {
        let env = |m: Vec<(&'static str, &'static str)>| move |k: &str| m.iter().find(|(a, _)| *a == k).map(|(_, v)| v.to_string());
        assert_eq!(agent_dir(&env(vec![("ERI_CODING_AGENT_DIR", "/x/agent"), ("HOME", "/h")])), Some(PathBuf::from("/x/agent")));
        assert_eq!(agent_dir(&env(vec![("HOME", "/h")])), Some(PathBuf::from("/h/.eri/agent")));
        assert_eq!(agent_dir(&env(vec![("USERPROFILE", "/u")])), Some(PathBuf::from("/u/.eri/agent")));
        assert_eq!(agent_dir(&env(vec![])), None);
    }
}
