// SPDX-License-Identifier: MPL-2.0
//! Settings that can change while the service runs. The settings FILE stays the base (addresses, provider URLs, the fetcher and
//! the network allow-list can only be changed there, by a restart); what an operator may change from the settings page is an
//! overlay of JSON, validated by the same parser as the file, stored with a version number, and merged over the file. The overlay
//! can only reach the keys listed in [`ALLOWED`]: it can never name a URL, an address, a file or a secret value.

use crate::config::Config;
use eri_config::Source;
use std::sync::Arc;

/// The settings file as text, and the environment the secrets are read from.
#[derive(Clone)]
pub struct Base {
    pub toml: String,
    pub env: Arc<dyn Source + Send + Sync>,
}

impl Base {
    pub fn empty() -> Base {
        Base {
            toml: String::new(),
            env: Arc::new(std::collections::BTreeMap::<String, String>::new()),
        }
    }

    pub fn new(toml: String, env: Arc<dyn Source + Send + Sync>) -> Base {
        Base { toml, env }
    }

    /// The configuration for `overlay` (a JSON object, or null for none) merged over the file.
    pub fn build(&self, overlay: &serde_json::Value) -> Result<Config, String> {
        let merged = merge(&self.toml, overlay)?;
        Config::from_toml(&merged, &*self.env)
    }
}

/// The keys an overlay may set. A path ending in `*` allows any single name there (a provider, a profile, a type).
pub const ALLOWED: &[&str] = &[
    "routing.policy",
    "routing.order",
    "routing.min_engines",
    "routing.thin_recheck_secs",
    "routing.probe_per_day",
    "routing.types.*.order",
    "routing.classifier.news_words",
    "routing.classifier.code_words",
    "routing.classifier.local_words",
    "routing.classifier.lookup_phrases",
    "routing.classifier.short_words",
    "providers.*.enabled",
    "providers.*.class",
    "providers.*.key_env",
    "providers.*.timeout_ms",
    "providers.*.daily_cap",
    "providers.*.monthly_cap",
    "providers.*.cost_per_call",
    "providers.*.allow_over_cap",
    "providers.*.rate_per_sec",
    "providers.*.burst",
    "providers.*.throttle_wait_ms",
    "profiles.*.order",
    "profiles.*.ttl_secs",
    "profiles.*.count",
    "budget.monthly_ceiling",
    "budget.alert_at",
    "breaker.threshold",
    "breaker.base_secs",
    "breaker.max_secs",
    "cache.enabled",
    "loop_guard.max_repeats",
    "loop_guard.window_secs",
    "clients.default_rate_per_min",
    "clients.default_monthly_budget",
];

fn allowed(path: &str) -> bool {
    let parts: Vec<&str> = path.split('.').collect();
    ALLOWED.iter().any(|a| {
        let a: Vec<&str> = a.split('.').collect();
        a.len() == parts.len() && a.iter().zip(&parts).all(|(x, y)| *x == "*" || x == y)
    })
}

/// Every leaf path of an overlay that is not allowed (a key outside the list, a null, a non-object root).
fn refused(v: &serde_json::Value, prefix: &str, out: &mut Vec<String>) {
    match v {
        serde_json::Value::Object(m) => {
            for (k, x) in m {
                let p = if prefix.is_empty() {
                    k.clone()
                } else {
                    format!("{prefix}.{k}")
                };
                if !k
                    .chars()
                    .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
                {
                    out.push(p);
                    continue;
                }
                match x {
                    serde_json::Value::Object(_) => refused(x, &p, out),
                    serde_json::Value::Null => out.push(p),
                    _ if allowed(&p) => {}
                    _ => out.push(p),
                }
            }
        }
        _ => out.push(prefix.to_string()),
    }
}

/// A secret name: an environment variable name, nothing else (no path, no value).
fn secret_name_ok(n: &str) -> bool {
    (3..=64).contains(&n.len())
        && n.chars()
            .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_')
        && !n.starts_with(|c: char| c.is_ascii_digit())
}

/// The file's TOML with the overlay merged over it, as TOML text.
pub fn merge(base_toml: &str, overlay: &serde_json::Value) -> Result<String, String> {
    let mut base: toml::Table =
        toml::from_str(base_toml).map_err(|e| format!("config: {}", e.message()))?;
    if !overlay.is_null() {
        let mut bad = vec![];
        refused(overlay, "", &mut bad);
        if !bad.is_empty() {
            bad.sort();
            return Err(format!(
                "these settings cannot be changed here: {}",
                bad.join(", ")
            ));
        }
        if let Some(ps) = overlay.get("providers").and_then(|p| p.as_object()) {
            for (name, p) in ps {
                if let Some(k) = p.get("key_env").and_then(|k| k.as_str())
                    && !k.is_empty()
                    && !secret_name_ok(k)
                {
                    return Err(format!(
                        "providers.{name}.key_env: a variable name such as BRAVE_API_KEY_2, not a value"
                    ));
                }
            }
        }
        let over: toml::Value = toml::Value::try_from(overlay)
            .map_err(|_| "the overrides cannot be read".to_string())?;
        if let toml::Value::Table(t) = over {
            deep(&mut base, t);
        }
    }
    toml::to_string(&base).map_err(|_| "the configuration cannot be written".to_string())
}

fn deep(base: &mut toml::Table, over: toml::Table) {
    for (k, v) in over {
        match (base.get_mut(&k), v) {
            (Some(toml::Value::Table(b)), toml::Value::Table(o)) => deep(b, o),
            (_, v) => {
                base.insert(k, v);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_overlay_reaches_only_the_allowed_keys() {
        let b = Base::empty();
        assert!(b.build(&json!({"routing": {"policy": "free_first"}, "providers": {"brave": {"monthly_cap": 500}}})).is_ok());
        for bad in [
            json!({"providers": {"brave": {"base_url": "http://127.0.0.1/"}}}),
            json!({"server": {"listen": "0.0.0.0:80"}}),
            json!({"fetch": {"enabled": true}}),
            json!({"clients": {"allow_cidrs": ["0.0.0.0/0"]}}),
            json!({"providers": {"brave": {"monthly_cap": null}}}),
            json!({"providers": {"br ave": {"monthly_cap": 1}}}),
            json!(["x"]),
        ] {
            let e = b.build(&bad).unwrap_err();
            assert!(e.contains("cannot be changed here"), "{bad}: {e}");
        }
        assert!(
            b.build(&json!({"providers": {"brave": {"key_env": "../etc/passwd"}}}))
                .unwrap_err()
                .contains("key_env")
        );
        assert!(
            b.build(&json!({"providers": {"brave": {"key_env": "BRAVE_API_KEY_2"}}}))
                .is_ok()
        );
        // the parser still validates what is allowed
        assert!(
            b.build(&json!({"routing": {"policy": "sideways"}}))
                .unwrap_err()
                .contains("policy")
        );
    }

    #[test]
    fn the_overlay_wins_over_the_file_and_leaves_the_rest() {
        let base = Base::new(
            "[providers.brave]\nmonthly_cap = 100\ndaily_cap = 5\n".into(),
            Arc::new(std::collections::BTreeMap::new()),
        );
        let c = base
            .build(&json!({"providers": {"brave": {"monthly_cap": 900}}}))
            .unwrap();
        let p = c.provider("brave").unwrap();
        assert_eq!((p.monthly_cap, p.daily_cap), (900, 5));
    }
}
