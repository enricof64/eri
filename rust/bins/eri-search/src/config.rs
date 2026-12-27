// SPDX-License-Identifier: MPL-2.0
//! Configuration: one TOML file for the shape, the environment (`NAME` or `NAME_FILE`) for the secrets. A wrong or unknown setting
//! stops the service at start-up; the message names the setting, never a secret.

use crate::clients::Cidr;
use crate::http::Base;
use crate::limits::BreakerCfg;
use crate::providers::{self, Class};
use crate::routing::{Classifier, Extra, QType};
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
    breaker: RawBreaker,
    cache: RawCache,
    budget: RawBudget,
    clients: RawClients,
    profiles: BTreeMap<String, RawProfile>,
    loop_guard: RawLoop,
    fetch: RawFetch,
}

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
struct RawProfile {
    /// an explicit provider order for this profile; empty = the policy's order for its kind of query
    order: Vec<String>,
    ttl_secs: Option<i64>,
    count: Option<usize>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, default)]
struct RawFetch {
    enabled: bool,
    ports: Vec<u16>,
    max_bytes: usize,
    max_chars: usize,
    max_redirects: usize,
    timeout_ms: u64,
    ttl_secs: i64,
    cache_entries: usize,
    respect_robots: bool,
    user_agent: String,
    per_host_per_sec: f64,
    per_host_burst: u32,
    per_consumer_per_min: u64,
    /// when not empty, only these host names (and their subdomains) are fetched
    allow_hosts: Vec<String>,
    deny_hosts: Vec<String>,
}

impl Default for RawFetch {
    fn default() -> Self {
        RawFetch {
            enabled: false,
            ports: vec![80, 443],
            max_bytes: 2 * 1024 * 1024,
            max_chars: 40_000,
            max_redirects: 5,
            timeout_ms: 15_000,
            ttl_secs: 3600,
            cache_entries: 300,
            respect_robots: true,
            user_agent: "eri-search-fetch/1.0".into(),
            per_host_per_sec: 1.0,
            per_host_burst: 3,
            per_consumer_per_min: 20,
            allow_hosts: vec![],
            deny_hosts: vec![],
        }
    }
}

#[derive(Clone, Debug)]
pub struct FetchCfg {
    pub enabled: bool,
    pub ports: Vec<u16>,
    pub max_bytes: usize,
    pub max_chars: usize,
    pub max_redirects: usize,
    pub timeout_ms: u64,
    pub ttl_secs: i64,
    pub cache_entries: usize,
    pub respect_robots: bool,
    pub user_agent: String,
    pub per_host_per_sec: f64,
    pub per_host_burst: u32,
    pub per_consumer_per_min: u64,
    pub allow_hosts: Vec<String>,
    pub deny_hosts: Vec<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, default)]
struct RawLoop {
    /// the same query from one consumer more than this many times in the window is refused (0 = off)
    max_repeats: u32,
    window_secs: i64,
}

impl Default for RawLoop {
    fn default() -> Self {
        RawLoop {
            max_repeats: 4,
            window_secs: 60,
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, default)]
struct RawClients {
    /// networks whose peers need no token (the internal docker network); empty = every caller needs a token
    allow_cidrs: Vec<String>,
    internal_name: String,
    default_rate_per_min: u64,
    /// default monthly budget of quota-provider calls for a token without its own (0 = none)
    default_monthly_budget: u64,
}

impl Default for RawClients {
    fn default() -> Self {
        RawClients {
            allow_cidrs: vec![],
            internal_name: "internal".into(),
            default_rate_per_min: 60,
            default_monthly_budget: 0,
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, default)]
struct RawBreaker {
    threshold: u32,
    base_secs: i64,
    max_secs: i64,
}

impl Default for RawBreaker {
    fn default() -> Self {
        RawBreaker {
            threshold: 2,
            base_secs: 30,
            max_secs: 900,
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, default)]
struct RawCache {
    enabled: bool,
    max_entries: usize,
    persist: bool,
    /// ceiling, in seconds, for the answers to time-sensitive queries (weather, prices, scores, news, "today")
    volatile_ttl_secs: i64,
}

impl Default for RawCache {
    fn default() -> Self {
        RawCache {
            enabled: true,
            max_entries: 2000,
            persist: true,
            volatile_ttl_secs: 1800,
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, default)]
struct RawBudget {
    /// monthly ceiling of the estimated spend over all quota providers, in the unit of `cost_per_call`; 0 = no ceiling
    monthly_ceiling: f64,
    /// share of a cap (0-1) at which a provider is reported as `alert`
    alert_at: f64,
}

impl Default for RawBudget {
    fn default() -> Self {
        RawBudget {
            monthly_ceiling: 0.0,
            alert_at: 0.8,
        }
    }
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
    /// a thin SearXNG pool is not asked again for this long (it moves to the end of the chain)
    thin_recheck_secs: i64,
    /// light health probes of the free providers per day, 0 to 2
    probe_per_day: u32,
    probe_query: String,
    classifier: RawClassifier,
}

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
struct RawClassifier {
    news_words: Vec<String>,
    code_words: Vec<String>,
    local_words: Vec<String>,
    lookup_phrases: Vec<String>,
    short_words: Option<usize>,
}

impl Default for RawRouting {
    fn default() -> Self {
        RawRouting {
            policy: "api_first".into(),
            order: vec![],
            min_engines: 2,
            types: BTreeMap::new(),
            thin_recheck_secs: 300,
            probe_per_day: 2,
            probe_query: "what is the capital of france".into(),
            classifier: RawClassifier::default(),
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
    /// shown in links of a local library instead of `base_url` (which may be an internal address)
    public_url: String,
    /// provider-specific: for `kiwix`, the name of the book to search
    content: String,
    class: String,
    key_env: String,
    timeout_ms: u64,
    daily_cap: u64,
    monthly_cap: u64,
    cost_per_call: f64,
    /// lift the hard cap (the operator accepts going over the free tier); default off
    allow_over_cap: bool,
    rate_per_sec: f64,
    burst: u32,
    throttle_wait_ms: u64,
}

impl Default for RawProvider {
    fn default() -> Self {
        RawProvider {
            enabled: true,
            base_url: String::new(),
            public_url: String::new(),
            content: String::new(),
            class: String::new(),
            key_env: String::new(),
            timeout_ms: 8_000,
            daily_cap: 0,
            monthly_cap: 0,
            cost_per_call: 0.0,
            allow_over_cap: false,
            rate_per_sec: 0.0,
            burst: 3,
            throttle_wait_ms: 500,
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
    pub public_url: String,
    pub content: String,
    pub class: Class,
    pub key: Option<Secret>,
    /// the NAME of the environment variable (or `_FILE` secret) the key comes from; never the key
    pub key_env: String,
    pub timeout_ms: u64,
    /// 0 = no cap
    pub daily_cap: u64,
    pub monthly_cap: u64,
    pub cost_per_call: f64,
    pub allow_over_cap: bool,
    /// 0 = no throttle
    pub rate_per_sec: f64,
    pub burst: u32,
    pub throttle_wait_ms: u64,
}

/// A caller profile: which kind of query it is, how long its answers are cached, how many results it wants.
#[derive(Clone, Debug)]
pub struct ProfileCfg {
    pub qtype: QType,
    pub order: Option<Vec<&'static str>>,
    pub ttl_secs: i64,
    pub count: Option<usize>,
}

/// name, kind of query, default TTL, default result count. Fixed set; the config may change order, TTL and count.
const PROFILES: &[(&str, QType, i64, Option<usize>)] = &[
    ("general", QType::General, 86_400, None),
    ("news", QType::News, 1200, None),
    ("deep", QType::General, 86_400, Some(20)),
    ("academic", QType::General, 172_800, None),
    ("code", QType::Code, 172_800, None),
    ("local", QType::Local, 1200, None),
    ("reference", QType::Encyclopedic, 172_800, None),
];

#[derive(Clone, Debug)]
pub struct CacheCfg {
    pub enabled: bool,
    pub max_entries: usize,
    pub persist: bool,
    pub volatile_ttl_secs: i64,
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
    pub classifier: Classifier,
    pub thin_recheck_secs: i64,
    pub probe_per_day: u32,
    pub probe_query: String,
    pub breaker: BreakerCfg,
    pub cache: CacheCfg,
    pub budget_ceiling: f64,
    pub alert_at: f64,
    pub allow_cidrs: Vec<Cidr>,
    pub internal_name: String,
    pub default_rate_per_min: u64,
    pub default_monthly_budget: u64,
    pub profiles: BTreeMap<String, ProfileCfg>,
    pub loop_max_repeats: u32,
    pub loop_window_secs: i64,
    pub fetch: FetchCfg,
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

    /// Like `from_toml`, from a parsed table (the base file with the saved settings merged in).
    pub fn from_table(
        t: toml::Table,
        env: &(impl eri_config::Source + ?Sized),
    ) -> Result<Config, String> {
        let raw = RawConfig::deserialize(t).map_err(|e| format!("config: {}", e.message()))?;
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
                "local" => Class::Local,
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
            let mut key_var = String::new();
            let key = match a.key_env() {
                None => None,
                Some(def) => {
                    let var = if p.key_env.is_empty() {
                        def
                    } else {
                        &p.key_env
                    };
                    key_var = var.to_string();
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
                public_url: if p.public_url.is_empty() {
                    url.trim_end_matches('/').to_string()
                } else {
                    p.public_url.trim_end_matches('/').to_string()
                },
                content: p.content.clone(),
                base,
                class,
                key,
                key_env: key_var,
                timeout_ms: p.timeout_ms.clamp(500, 60_000),
                daily_cap: p.daily_cap,
                monthly_cap: p.monthly_cap,
                cost_per_call: p.cost_per_call,
                allow_over_cap: p.allow_over_cap,
                rate_per_sec: if p.rate_per_sec.is_finite() {
                    p.rate_per_sec.max(0.0)
                } else {
                    0.0
                },
                burst: p.burst.clamp(1, 1000),
                throttle_wait_ms: p.throttle_wait_ms.min(10_000),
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
            if !QType::parse(t).is_some() {
                return Err(format!(
                    "routing.types.{t}: use news, code, local, encyclopedic or general"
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
        for k in raw.profiles.keys() {
            if !PROFILES.iter().any(|p| p.0 == k) {
                return Err(format!(
                    "profiles.{k}: unknown profile (general, news, deep, academic, code, local, reference)"
                ));
            }
        }
        let mut profiles = BTreeMap::new();
        for (name, qtype, ttl, count) in PROFILES {
            let d = RawProfile::default();
            let p = raw.profiles.get(*name).unwrap_or(&d);
            profiles.insert(
                name.to_string(),
                ProfileCfg {
                    qtype: *qtype,
                    order: if p.order.is_empty() {
                        None
                    } else {
                        Some(
                            p.order
                                .iter()
                                .map(|n| known(n))
                                .collect::<Result<Vec<_>, _>>()?,
                        )
                    },
                    ttl_secs: p.ttl_secs.unwrap_or(*ttl).clamp(1, 30 * 86_400),
                    count: p.count.or(*count).map(|c| c.clamp(1, 50)),
                },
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
            classifier: Classifier::new(&Extra {
                news: raw.routing.classifier.news_words,
                code: raw.routing.classifier.code_words,
                local: raw.routing.classifier.local_words,
                lookup: raw.routing.classifier.lookup_phrases,
                short_words: raw.routing.classifier.short_words.unwrap_or(3).min(8),
            }),
            thin_recheck_secs: raw.routing.thin_recheck_secs.clamp(10, 86_400),
            probe_per_day: raw.routing.probe_per_day.min(2),
            probe_query: raw.routing.probe_query,
            breaker: BreakerCfg {
                threshold: raw.breaker.threshold.clamp(1, 100),
                base_secs: raw.breaker.base_secs.clamp(1, 3600),
                max_secs: raw.breaker.max_secs.clamp(1, 86_400),
            },
            cache: CacheCfg {
                enabled: raw.cache.enabled,
                max_entries: raw.cache.max_entries.clamp(1, 100_000),
                persist: raw.cache.persist,
                volatile_ttl_secs: raw.cache.volatile_ttl_secs.clamp(1, 30 * 86_400),
            },
            budget_ceiling: if raw.budget.monthly_ceiling.is_finite() {
                raw.budget.monthly_ceiling.max(0.0)
            } else {
                0.0
            },
            alert_at: raw.budget.alert_at.clamp(0.1, 1.0),
            allow_cidrs: raw
                .clients
                .allow_cidrs
                .iter()
                .map(|c| Cidr::parse(c).map_err(|e| format!("clients.allow_cidrs: {e}")))
                .collect::<Result<_, _>>()?,
            internal_name: if crate::clients::valid_name(&raw.clients.internal_name) {
                raw.clients.internal_name
            } else {
                return Err("clients.internal_name: lowercase letters, digits, - and _".into());
            },
            default_rate_per_min: raw.clients.default_rate_per_min,
            default_monthly_budget: raw.clients.default_monthly_budget,
            profiles,
            loop_max_repeats: raw.loop_guard.max_repeats,
            loop_window_secs: raw.loop_guard.window_secs.clamp(1, 3600),
            fetch: {
                let f = raw.fetch;
                if f.user_agent.is_empty()
                    || f.user_agent.chars().any(|c| c.is_control())
                    || f.user_agent.len() > 200
                {
                    return Err("fetch.user_agent: 1 to 200 printable characters".into());
                }
                FetchCfg {
                    enabled: f.enabled,
                    ports: if f.ports.is_empty() {
                        vec![80, 443]
                    } else {
                        f.ports
                    },
                    max_bytes: f.max_bytes.clamp(1024, 20 * 1024 * 1024),
                    max_chars: f.max_chars.clamp(500, 500_000),
                    max_redirects: f.max_redirects.min(5),
                    timeout_ms: f.timeout_ms.clamp(1000, 60_000),
                    ttl_secs: f.ttl_secs.clamp(1, 30 * 86_400),
                    cache_entries: f.cache_entries.clamp(1, 10_000),
                    respect_robots: f.respect_robots,
                    user_agent: f.user_agent,
                    per_host_per_sec: if f.per_host_per_sec.is_finite() {
                        f.per_host_per_sec.max(0.0)
                    } else {
                        1.0
                    },
                    per_host_burst: f.per_host_burst.clamp(1, 100),
                    per_consumer_per_min: f.per_consumer_per_min,
                    allow_hosts: f
                        .allow_hosts
                        .iter()
                        .map(|h| h.trim().to_lowercase())
                        .filter(|h| !h.is_empty())
                        .collect(),
                    deny_hosts: f
                        .deny_hosts
                        .iter()
                        .map(|h| h.trim().to_lowercase())
                        .filter(|h| !h.is_empty())
                        .collect(),
                }
            },
        })
    }

    /// The order for a query: the profile's own order, else the policy's order for the type.
    pub fn order_for(&self, profile: &ProfileCfg, qtype: QType) -> Vec<&'static str> {
        match &profile.order {
            Some(o) => o.clone(),
            None => self.chain_for(qtype),
        }
    }

    pub fn provider(&self, name: &str) -> Option<&ProviderCfg> {
        self.providers.iter().find(|p| p.name == name)
    }

    /// The order to try for a query type: the explicit list of that type if the operator wrote one; else the base order sorted by the
    /// policy (quota first for `api_first`, free first for `free_first`; the order inside each class is kept). Local libraries lead
    /// the lookup type only, and are left out of every other default order.
    pub fn chain_for(&self, qtype: QType) -> Vec<&'static str> {
        if let Some(o) = self.type_order.get(qtype.as_str()) {
            return o.clone();
        }
        let class = |n: &str| self.provider(n).map(|p| p.class).unwrap_or(Class::Quota);
        let (first, second) = match self.policy {
            Policy::FreeFirst => (Class::Free, Class::Quota),
            Policy::ApiFirst => (Class::Quota, Class::Free),
        };
        let pick = |c: Class| self.order.iter().copied().filter(move |n| class(n) == c);
        let mut out: Vec<&'static str> = vec![];
        if qtype == QType::Encyclopedic {
            out.extend(pick(Class::Local));
        }
        out.extend(pick(first));
        out.extend(pick(second));
        out
    }
}
