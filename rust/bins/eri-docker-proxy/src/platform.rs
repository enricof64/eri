// SPDX-License-Identifier: MPL-2.0
//! Host platform profile (ERI_HOST_PLATFORM) for the bind-mount checks.
//!
//! Same data and semantics as `docker_proxy/hostplatform.py` and code-runner:
//! the one file `apps/eri-cli/core/policy/platforms.json`; forbidden paths are
//! `core` plus the selected profile; unset means the file's `default`
//! (`generic`); an unknown value means `strict` (core and every profile:
//! never fewer forbidden paths). The file is compiled into the binary (the Python image copies it
//! next to the module); `ERI_PLATFORMS_FILE` replaces it at runtime, and a
//! file that cannot be read or parsed stops the proxy at startup.

use crate::py;
use crate::pyjson::{self, Value};

pub const ENV: &str = "ERI_HOST_PLATFORM";
pub const STRICT: &str = "strict";

/// apps/eri-cli/core/policy/platforms.json at build time.
pub static BUILTIN: &str = include_str!("../../../../apps/eri-cli/core/policy/platforms.json");

/// The parsed profiles file.
pub fn load(override_file: Option<&str>) -> Result<Value, String> {
    let text = match override_file {
        Some(path) => std::fs::read_to_string(path)
            .map_err(|e| format!("platform profiles unreadable: {e}"))?,
        None => BUILTIN.to_string(),
    };
    let v =
        pyjson::loads(&text).map_err(|_| "platform profiles unreadable: not JSON".to_string())?;
    if v.get("profiles").and_then(Value::as_dict).is_none() || v.get("core").is_none() {
        return Err("platform profiles unreadable: no `profiles`/`core`".into());
    }
    Ok(v)
}

fn strings(v: Option<&Value>) -> Vec<String> {
    v.and_then(Value::as_list)
        .map(|l| {
            l.iter()
                .filter_map(|x| x.as_str().map(str::to_string))
                .collect()
        })
        .unwrap_or_default()
}

/// (profile name, forbidden bind paths) for an ERI_HOST_PLATFORM value.
pub fn resolve(value: Option<&str>, data: &Value) -> (String, Vec<String>) {
    let profiles = data.get("profiles").and_then(Value::as_dict).unwrap_or(&[]);
    let mut name = py::strip(value.unwrap_or("")).to_lowercase();
    if name.is_empty() {
        name = data
            .get("default")
            .and_then(Value::as_str)
            .unwrap_or("generic")
            .to_string();
    }
    let chosen: Vec<&Value> = match profiles.iter().find(|(k, _)| *k == name) {
        Some((_, p)) => vec![p],
        None => {
            name = STRICT.into();
            profiles.iter().map(|(_, p)| p).collect()
        }
    };
    let mut paths = strings(data.get("core").and_then(|c| c.get("bind_forbidden")));
    for p in chosen {
        paths.extend(strings(p.get("bind_forbidden")));
    }
    let mut seen = std::collections::HashSet::new();
    paths.retain(|p| seen.insert(p.clone()));
    (name, paths)
}

#[cfg(test)]
mod tests {
    use super::*;

    const BEFORE: [&str; 15] = [
        "/boot",
        "/mnt/user",
        "/etc",
        "/proc",
        "/sys",
        "/dev",
        "/run",
        "/var/run",
        "/var/lib/docker",
        "/root",
        "/usr",
        "/bin",
        "/sbin",
        "/lib",
        "/lib64",
    ];

    #[test]
    fn unraid_is_exactly_the_rules_before_the_split() {
        let d = load(None).unwrap();
        let (name, paths) = resolve(Some("unraid"), &d);
        assert_eq!(name, "unraid");
        let mut a = paths.clone();
        a.sort();
        let mut b: Vec<String> = BEFORE.iter().map(|s| s.to_string()).collect();
        b.sort();
        assert_eq!(a, b);
    }

    #[test]
    fn generic_default_and_strict() {
        let d = load(None).unwrap();
        for v in [None, Some(""), Some(" generic ")] {
            let (name, paths) = resolve(v, &d);
            assert_eq!(name, "generic");
            assert!(
                !paths
                    .iter()
                    .any(|p| p.starts_with("/mnt") || p.starts_with("/boot/config"))
            );
        }
        let (name, strict) = resolve(Some("unraidd"), &d);
        assert_eq!(name, "strict");
        assert!(strict.iter().any(|p| p == "/mnt/user"));
    }

    #[test]
    fn a_broken_override_refuses_to_start() {
        assert!(load(Some("/nonexistent/platforms.json")).is_err());
    }
}
