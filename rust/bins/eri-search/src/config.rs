// SPDX-License-Identifier: MPL-2.0
//! Configuration: one TOML file for the shape, the environment (`NAME` or `NAME_FILE`) for the secrets. A wrong or unknown setting
//! stops the service at start-up; the message names the setting, never a secret.

use crate::http::Base;
use crate::providers::{self, Class};
use serde::Deserialize;
use std::collections::BTreeMap;

/// A secret that cannot be printed by accident.
#[derive(Clone)]
pub struct Secret(String);

impl Secret {
    pub fn new(s: String) -> Self {
        Secret(s)
    }
    pub fn expose(&self) -> &str {
        &self.0
    }
}

impl std::fmt::Debug for Secret {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Secret(***)")
    }
}

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
struct RawConfig {
    server: RawServer,
    routing: RawRouting,
    providers: BTreeMap<String, RawProvider>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, default)]
struct RawServer {
    listen: String,
    data_dir: String,
    max_query_chars: usize,
    max_results: usize,
    request_timeout_ms: u64,
    header_timeout_secs: u64,
    max_conns: usize,
    kill_switch_file: String,
}

impl Default for RawServer {
    fn default() -> Self {
        RawServer {
            listen: "127.0.0.1:8811".into(),
            data_dir: "/data".into(),
            max_query_chars: 400,
            max_results: 20,
            request_timeout_ms: 20_000,
            header_timeout_secs: 10,
            max_conns: 256,
            kill_switch_file: String::new(),
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, default)]
struct RawRouting {
    policy: String,
    order: Vec<String>,
    min_engines: usize,
    types: BTreeMap<String, RawType>,
}

impl Default for RawRouting {
    fn default() -> Self {
        RawRouting {
            policy: "free_first".into(),
            order: vec![],
            min_engines: 2,
            types: BTreeMap::new(),
        }
    }
}

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
struct RawType {
    order: Vec<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, default)]
struct RawProvider {
    enabled: bool,
    base_url: String,
    class: String,
    key_env: String,
    timeout_ms: u64,
    daily_cap: u64,
    monthly_cap: u64,
    cost_per_call: f64,
}

impl Default for RawProvider {
    fn default() -> Self {
        RawProvider {
            enabled: true,
            base_url: String::new(),
            class: String::new(),
            key_env: String::new(),
            timeout_ms: 8_000,
            daily_cap: 0,
            monthly_cap: 0,
            cost_per_call: 0.0,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Policy {
    FreeFirst,
    ApiFirst,
}

#[derive(Clone, Debug)]
pub struct ProviderCfg {
    pub name: &'static str,
    pub base: Base,
    pub class: Class,
    pub key: Option<Secret>,
    pub timeout_ms: u64,
    /// 0 = no cap
    pub daily_cap: u64,
    pub monthly_cap: u64,
    pub cost_per_call: f64,
}

#[derive(Clone, Debug)]
pub struct Config {
    pub listen: String,
    pub data_dir: String,
    pub max_query_chars: usize,
    pub max_results: usize,
    pub request_timeout_ms: u64,
    pub header_timeout_secs: u64,
    pub max_conns: usize,
    pub kill_switch_file: Option<String>,
    pub policy: Policy,
    pub min_engines: usize,
    /// providers in the base order (before the policy sorts free from quota)
    pub order: Vec<&'static str>,
    /// per query type: an explicit order, used as written
    pub type_order: BTreeMap<String, Vec<&'static str>>,
    pub providers: Vec<ProviderCfg>,
}

impl Config {
    pub fn from_toml(
        text: &str,
        env: &(impl eri_config::Source + ?Sized),
    ) -> Result<Config, String> {
        let raw: RawConfig =
            toml::from_str(text).map_err(|e| format!("config: {}", e.message()))?;
        Self::build(raw, env)
    }

    fn build(raw: RawConfig, env: &(impl eri_config::Source + ?Sized)) -> Result<Config, String> {
        let reg = providers::registry();
        for k in raw.providers.keys() {
            if !reg.iter().any(|a| a.name() == k) {
                return Err(format!("providers.{k}: unknown provider"));
            }
        }
        let mut provs = Vec::new();
        for a in &reg {
            let d = RawProvider::default();
            let p = raw.providers.get(a.name()).unwrap_or(&d);
            if !p.enabled {
                continue;
            }
            let url = if p.base_url.is_empty() {
                a.default_base()
            } else {
                &p.base_url
            };
            if url.is_empty() {
                // an internal metasearch with no URL is simply not part of this installation
                if raw.providers.contains_key(a.name()) {
                    return Err(format!("providers.{}.base_url: is required", a.name()));
                }
                continue;
            }
            let base =
                Base::parse(url).map_err(|e| format!("providers.{}.base_url: {e}", a.name()))?;
            let class = match p.class.as_str() {
                "" => a.default_class(),
                "free" => Class::Free,
                "quota" => Class::Quota,
                _ => return Err(format!("providers.{}.class: use free or quota", a.name())),
            };
            // a key goes only over TLS, or to a loopback host (a test); a plain-http host is for providers without a key (an
            // internal metasearch on a private network)
            if !base.tls && a.key_env().is_some() && !base.is_loopback() {
                return Err(format!(
                    "providers.{}.base_url: a provider with an API key must use https",
                    a.name()
                ));
            }
            let key = match a.key_env() {
                None => None,
                Some(def) => {
                    let var = if p.key_env.is_empty() {
                        def
                    } else {
                        &p.key_env
                    };
                    eri_config::secret(env, var)
                        .map_err(|e| e.to_string())?
                        .map(Secret::new)
                }
            };
            if !(p.cost_per_call.is_finite() && p.cost_per_call >= 0.0) {
                return Err(format!(
                    "providers.{}.cost_per_call: must be 0 or more",
                    a.name()
                ));
            }
            provs.push(ProviderCfg {
                name: a.name(),
                base,
                class,
                key,
                timeout_ms: p.timeout_ms.clamp(500, 60_000),
                daily_cap: p.daily_cap,
                monthly_cap: p.monthly_cap,
                cost_per_call: p.cost_per_call,
            });
        }
        let known = |n: &str| -> Result<&'static str, String> {
            provs
                .iter()
                .find(|p| p.name == n)
                .map(|p| p.name)
                .ok_or_else(|| format!("routing: '{n}' is not an enabled provider"))
        };
        let order = if raw.routing.order.is_empty() {
            provs.iter().map(|p| p.name).collect()
        } else {
            raw.routing
                .order
                .iter()
                .map(|n| known(n))
                .collect::<Result<Vec<_>, _>>()?
        };
        let mut type_order = BTreeMap::new();
        for (t, v) in &raw.routing.types {
            if !["news", "code", "general", "local"].contains(&t.as_str()) {
                return Err(format!(
                    "routing.types.{t}: use news, code, general or local"
                ));
            }
            type_order.insert(
                t.clone(),
                v.order
                    .iter()
                    .map(|n| known(n))
                    .collect::<Result<Vec<_>, _>>()?,
            );
        }
        let policy = match raw.routing.policy.as_str() {
            "free_first" => Policy::FreeFirst,
            "api_first" => Policy::ApiFirst,
            _ => return Err("routing.policy: use free_first or api_first".into()),
        };
        let s = raw.server;
        if s.listen.parse::<std::net::SocketAddr>().is_err() {
            return Err("server.listen: not an address like 127.0.0.1:8811".into());
        }
        Ok(Config {
            listen: s.listen,
            data_dir: s.data_dir,
            max_query_chars: s.max_query_chars.clamp(16, 2000),
            max_results: s.max_results.clamp(1, 50),
            request_timeout_ms: s.request_timeout_ms.clamp(1_000, 120_000),
            header_timeout_secs: s.header_timeout_secs.clamp(1, 60),
            max_conns: s.max_conns.clamp(1, 10_000),
            kill_switch_file: (!s.kill_switch_file.is_empty()).then_some(s.kill_switch_file),
            policy,
            min_engines: raw.routing.min_engines,
            order,
            type_order,
            providers: provs,
        })
    }

    pub fn provider(&self, name: &str) -> Option<&ProviderCfg> {
        self.providers.iter().find(|p| p.name == name)
    }

    /// The order to try for a query type: the explicit list of that type, else the base order sorted by the policy
    /// (free first, or quota first; the order inside each class is kept).
    pub fn chain_for(&self, qtype: &str) -> Vec<&'static str> {
        if let Some(o) = self.type_order.get(qtype) {
            return o.clone();
        }
        let class = |n: &str| self.provider(n).map(|p| p.class).unwrap_or(Class::Quota);
        let (first, second) = match self.policy {
            Policy::FreeFirst => (Class::Free, Class::Quota),
            Policy::ApiFirst => (Class::Quota, Class::Free),
        };
        let mut out: Vec<&'static str> = self
            .order
            .iter()
            .copied()
            .filter(|n| class(n) == first)
            .collect();
        out.extend(self.order.iter().copied().filter(|n| class(n) == second));
        out
    }
}
