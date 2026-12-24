// SPDX-License-Identifier: MPL-2.0
//! The engine: cache, single-flight, then the chain. The chain tries the providers of a query's order one by one until one answers:
//!
//! - a provider with no key, or that cannot serve the requested page, is skipped;
//! - a provider whose breaker is open, whose throttle is empty, or whose daily or monthly cap (or the global spend ceiling) is
//!   reached, is skipped, and the reason is kept;
//! - a failure is classified and feeds the breaker;
//! - a SearXNG whose pool is thin (fewer than `min_engines` engines answered) is a fallback of last resort: the next provider is
//!   tried first, and a pool seen thin is moved to the end of the chain for `thin_recheck_secs`.
//!
//! When nothing answers the error names every provider and why.

use crate::cache::{self, Cache, Cached, Flights, Role};
use crate::clients::{Caller, Clients};
use crate::config::Config;
use crate::http::Client;
use crate::limits::{Breaker, Bucket};
use crate::liveconfig::Base;
use crate::metrics::Metrics;
use crate::providers::{Adapter, Class, ErrorKind, ProviderOut, Query, registry};
use crate::routing::QType;
use crate::store::{Limits, MICRO, Store};
use crate::time::{Clock, day_key, month_key};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::{Arc, Mutex, RwLock};
use std::time::{Duration, Instant};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    Skipped(&'static str),
    Failed(ErrorKind),
    Empty,
    Degraded,
    Answered,
}

#[derive(Clone, Debug)]
pub struct Attempt {
    pub provider: &'static str,
    pub outcome: Outcome,
}

#[derive(Clone, Debug)]
pub struct Answered {
    pub out: ProviderOut,
    pub provider: &'static str,
    pub degraded: bool,
    pub attempts: Vec<Attempt>,
}

#[derive(Clone, Debug)]
pub struct Failure {
    pub attempts: Vec<Attempt>,
    /// set when the gateway refused to look (a repeated query), not when providers failed
    pub refused: Option<&'static str>,
}

#[derive(Clone, Debug)]
pub struct Served {
    pub answered: Answered,
    pub cached: bool,
    /// how many times this consumer asked this same query in the loop-guard window (1 = the first time)
    pub repeats: u32,
}

type Shared = Arc<Result<Answered, Failure>>;

/// What was last seen of a provider's pool of engines (SearXNG).
#[derive(Clone, Debug, Default)]
pub struct Pool {
    pub engines_ok: usize,
    pub unresponsive: Vec<(String, String)>,
    pub at: i64,
    pub thin_until: i64,
}

pub struct Engine {
    live: RwLock<Arc<Config>>,
    /// the settings file as text and the environment: what a reload merges the stored overrides into
    pub base: Base,
    adapters: BTreeMap<&'static str, Box<dyn Adapter>>,
    http: Client,
    pub clock: Clock,
    pub store: Store,
    pub cache: Cache,
    flights: Flights<Shared>,
    pub breaker: Breaker,
    buckets: RwLock<HashMap<&'static str, Bucket>>,
    pub metrics: Metrics,
    pub clients: Clients,
    pools: Mutex<HashMap<&'static str, Pool>>,
    alerted: Mutex<HashSet<String>>,
    loops: Mutex<HashMap<String, std::collections::VecDeque<i64>>>,
    /// why the stored overrides were not applied at the last (re)load, if so
    config_error: Mutex<Option<String>>,
}

fn make_buckets(cfg: &Config) -> HashMap<&'static str, Bucket> {
    cfg.providers
        .iter()
        .filter(|p| p.rate_per_sec > 0.0)
        .map(|p| (p.name, Bucket::new(p.rate_per_sec, p.burst)))
        .collect()
}

impl Engine {
    pub fn new(cfg: Config, clock: Clock) -> Result<Engine, String> {
        Self::with_base(cfg, clock, Base::empty())
    }

    /// With the settings file and environment the stored overrides are merged into on every reload.
    pub fn with_base(cfg: Config, clock: Clock, base: Base) -> Result<Engine, String> {
        let adapters: BTreeMap<_, _> = registry().into_iter().map(|a| (a.name(), a)).collect();
        let path = if cfg.data_dir == ":memory:" {
            ":memory:".to_string()
        } else {
            std::fs::create_dir_all(&cfg.data_dir)
                .map_err(|e| format!("server.data_dir: {}", e.kind()))?;
            format!("{}/eri-search.sqlite3", cfg.data_dir.trim_end_matches('/'))
        };
        let store = Store::open(&path)?;
        store.prune(clock.now());
        let cache = Cache::new(cfg.cache.max_entries);
        if cfg.cache.enabled && cfg.cache.persist {
            for (k, exp, body) in store.cache_load(clock.now(), cfg.cache.max_entries) {
                if let Ok(c) = serde_json::from_str::<Cached>(&body)
                    && adapters.contains_key(c.provider.as_str())
                {
                    cache.put(k, exp, c);
                }
            }
        }
        let buckets = make_buckets(&cfg);
        for p in &cfg.providers {
            if p.class == Class::Quota && p.daily_cap == 0 && p.monthly_cap == 0 {
                eri_obs::tracing::warn!(
                    provider = p.name,
                    "quota provider without a cap: set daily_cap or monthly_cap"
                );
            }
        }
        let clients = Clients::new(
            cfg.allow_cidrs.clone(),
            cfg.internal_name.clone(),
            cfg.default_rate_per_min,
            cfg.default_monthly_budget,
        );
        Ok(Engine {
            breaker: Breaker::new(cfg.breaker),
            live: RwLock::new(Arc::new(cfg)),
            base,
            adapters,
            http: Client::new(),
            clock,
            store,
            cache,
            flights: Flights::default(),
            buckets: RwLock::new(buckets),
            metrics: Metrics::default(),
            clients,
            pools: Mutex::new(HashMap::new()),
            alerted: Mutex::new(HashSet::new()),
            loops: Mutex::new(HashMap::new()),
            config_error: Mutex::new(None),
        })
    }

    /// Start from the settings file and the overrides stored by the settings page (if they no longer validate, the file alone is used
    /// and `config_error` says why).
    pub fn boot(base: Base, clock: Clock) -> Result<Engine, String> {
        let cfg = Config::from_toml(&base.toml, &*base.env)?;
        let e = Self::with_base(cfg, clock, base)?;
        if let Err(m) = e.apply_stored() {
            eri_obs::tracing::error!(error = m.as_str(), "stored configuration not applied");
        }
        Ok(e)
    }

    pub fn config_error(&self) -> Option<String> {
        self.config_error
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .clone()
    }

    /// Re-read the active overrides and the secrets and put them in force. Returns the version applied (0 = none stored).
    pub fn apply_stored(&self) -> Result<i64, String> {
        let (id, overlay) = match self.store.config_active() {
            Some((id, text)) => (
                id,
                serde_json::from_str(&text).unwrap_or(serde_json::Value::Null),
            ),
            None => (0, serde_json::Value::Null),
        };
        match self.base.build(&overlay) {
            Ok(cfg) => {
                self.reload(cfg);
                *self.config_error.lock().unwrap_or_else(|p| p.into_inner()) = None;
                Ok(id)
            }
            Err(m) => {
                *self.config_error.lock().unwrap_or_else(|p| p.into_inner()) = Some(m.clone());
                Err(m)
            }
        }
    }

    /// The settings in force. A call keeps the snapshot it started with, so a reload never changes a request half way.
    pub fn cfg(&self) -> Arc<Config> {
        self.live.read().unwrap_or_else(|p| p.into_inner()).clone()
    }

    /// Put new settings in force: the order, caps, profiles, limits and breaker are replaced; counters, cache and pools are kept.
    /// Fixed at start (a restart changes them): listen address, data directory, provider URLs, the fetcher.
    pub fn reload(&self, cfg: Config) {
        *self.buckets.write().unwrap_or_else(|p| p.into_inner()) = make_buckets(&cfg);
        self.breaker.set_cfg(cfg.breaker);
        self.clients
            .update(cfg.default_rate_per_min, cfg.default_monthly_budget);
        *self.live.write().unwrap_or_else(|p| p.into_inner()) = Arc::new(cfg);
    }

    pub fn client(&self) -> &Client {
        &self.http
    }

    pub fn adapter(&self, name: &str) -> Option<&dyn Adapter> {
        self.adapters.get(name).map(|b| b.as_ref())
    }

    pub fn pool(&self, name: &str) -> Option<Pool> {
        self.pools
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .get(name)
            .cloned()
    }

    /// Count this ask in the consumer's window; how many times it was asked, this one included.
    fn note_loop(&self, cfg: &Config, consumer: &str, key: &str, now: i64) -> u32 {
        let mut g = self.loops.lock().unwrap_or_else(|p| p.into_inner());
        if g.len() > 20_000 {
            g.clear();
        }
        let e = g.entry(format!("{consumer}|{key}")).or_default();
        while e.front().is_some_and(|t| *t <= now - cfg.loop_window_secs) {
            e.pop_front();
        }
        e.push_back(now);
        e.len() as u32
    }

    /// The profile of a query: the one the caller named, or the one its kind of query gets by default.
    fn profile_of<'c>(
        &self,
        cfg: &'c Config,
        q: &Query,
    ) -> (&'c crate::config::ProfileCfg, QType, &'static str) {
        let (qtype, rule) = cfg
            .classifier
            .classify(&q.text, q.categories.as_deref(), q.freshness);
        if let Some(p) = q.profile.as_deref().and_then(|n| cfg.profiles.get(n)) {
            return (p, p.qtype, "profile");
        }
        let name = match qtype {
            QType::News => "news",
            QType::Local => "local",
            QType::Code => "code",
            QType::Encyclopedic => "reference",
            QType::General => "general",
        };
        (&cfg.profiles[name], qtype, rule)
    }

    /// Cache, then single-flight, then the chain. The caller's name is a metrics label; its budget limits quota-provider calls.
    pub async fn search(&self, q: &Query, who: &Caller) -> Result<Served, Failure> {
        let cfg = self.cfg();
        let cfg = &*cfg;
        let consumer = who.name.as_str();
        let now = self.clock.now();
        let (profile, qtype, rule) = self.profile_of(cfg, q);
        let fresh = q.freshness.map(|f| f.as_str()).unwrap_or("");
        let key = cache::key(&q.text, &q.language, q.count, q.page, fresh, &q.categories);
        let use_cache = cfg.cache.enabled;
        let repeats = if cfg.loop_max_repeats > 0 {
            self.note_loop(cfg, consumer, &key, now)
        } else {
            1
        };
        if repeats > cfg.loop_max_repeats && cfg.loop_max_repeats > 0 {
            self.metrics
                .inc("eri_search_loop_refused_total", &[("consumer", consumer)]);
            return Err(Failure {
                attempts: vec![],
                refused: Some("repeated_query"),
            });
        }
        if repeats > 1 {
            self.metrics
                .inc("eri_search_loop_flagged_total", &[("consumer", consumer)]);
        }
        if use_cache {
            if let Some(c) = self.cache.get(&key, now)
                && let Some(provider) = self.adapters.get(c.provider.as_str()).map(|a| a.name())
            {
                {
                    self.metrics
                        .inc("eri_search_cache_total", &[("result", "hit")]);
                    self.metrics.inc(
                        "eri_search_requests_total",
                        &[
                            ("consumer", consumer),
                            ("provider", provider),
                            ("cached", "true"),
                        ],
                    );
                    return Ok(Served {
                        answered: Answered {
                            out: c.out,
                            provider,
                            degraded: false,
                            attempts: vec![],
                        },
                        cached: true,
                        repeats,
                    });
                }
            }
            self.metrics
                .inc("eri_search_cache_total", &[("result", "miss")]);
        }
        let result: Shared = match self.flights.join(&key) {
            Role::Follower(rx) => match rx.await {
                Ok(shared) => {
                    self.metrics.inc("eri_search_dedup_total", &[]);
                    shared
                }
                // the leader went away: run on our own
                Err(_) => Arc::new(self.chain(cfg, q, profile, qtype, rule, who).await),
            },
            Role::Leader(guard) => {
                let r: Shared = Arc::new(self.chain(cfg, q, profile, qtype, rule, who).await);
                if use_cache
                    && let Ok(a) = r.as_ref()
                    && !a.degraded
                    && !a.out.hits.is_empty()
                {
                    {
                        {
                            let ttl = profile.ttl_secs;
                            let c = Cached {
                                provider: a.provider.to_string(),
                                out: a.out.clone(),
                            };
                            if cfg.cache.persist
                                && let Ok(body) = serde_json::to_string(&c)
                            {
                                self.store.cache_put(&key, self.clock.now() + ttl, &body);
                            }
                            self.cache.put(key.clone(), self.clock.now() + ttl, c);
                        }
                    }
                }
                guard.finish(&r);
                r
            }
        };
        match result.as_ref() {
            Ok(a) => {
                self.metrics.inc(
                    "eri_search_requests_total",
                    &[
                        ("consumer", consumer),
                        ("provider", a.provider),
                        ("cached", "false"),
                    ],
                );
                Ok(Served {
                    answered: a.clone(),
                    cached: false,
                    repeats,
                })
            }
            Err(f) => {
                self.metrics.inc(
                    "eri_search_requests_total",
                    &[
                        ("consumer", consumer),
                        ("provider", "none"),
                        ("cached", "false"),
                    ],
                );
                Err(f.clone())
            }
        }
    }

    /// The order to try: the policy's order for the query type, with providers whose pool was seen thin moved to the end.
    fn order(
        &self,
        cfg: &Config,
        profile: &crate::config::ProfileCfg,
        qtype: QType,
        now: i64,
    ) -> Vec<&'static str> {
        let base = cfg.order_for(profile, qtype);
        let thin = |n: &str| self.pool(n).is_some_and(|p| p.thin_until > now);
        let mut out: Vec<&'static str> = base.iter().copied().filter(|n| !thin(n)).collect();
        out.extend(base.iter().copied().filter(|n| thin(n)));
        out
    }

    fn observe(&self, cfg: &Config, name: &'static str, out: &ProviderOut, now: i64) {
        let Some(n) = out.engines_ok else { return };
        let thin = n < cfg.min_engines || (n == 0 && !out.unresponsive.is_empty());
        self.pools.lock().unwrap_or_else(|p| p.into_inner()).insert(
            name,
            Pool {
                engines_ok: n,
                unresponsive: out.unresponsive.clone(),
                at: now,
                thin_until: if thin { now + cfg.thin_recheck_secs } else { 0 },
            },
        );
        self.metrics.set(
            "eri_search_pool_engines_ok",
            &[("provider", name)],
            n as f64,
        );
        self.metrics.set(
            "eri_search_pool_engines_unresponsive",
            &[("provider", name)],
            out.unresponsive.len() as f64,
        );
        self.metrics.set(
            "eri_search_pool_thin",
            &[("provider", name)],
            if thin { 1.0 } else { 0.0 },
        );
    }

    fn alert_check(&self, cfg: &Config, name: &str, now: i64, used: crate::store::Used) {
        let Some(pc) = cfg.provider(name) else {
            return;
        };
        let at = cfg.alert_at;
        let warn = |period: &str, key: String, used: u64, cap: u64| {
            if cap > 0 && (used as f64) >= (cap as f64) * at {
                let first = self
                    .alerted
                    .lock()
                    .unwrap_or_else(|p| p.into_inner())
                    .insert(format!("{name}|{period}|{key}"));
                if first {
                    eri_obs::tracing::warn!(
                        provider = name,
                        period = period,
                        used = used,
                        cap = cap,
                        "provider cap alert threshold reached"
                    );
                }
            }
        };
        warn("day", day_key(now), used.day, pc.daily_cap);
        warn("month", month_key(now), used.month, pc.monthly_cap);
    }

    async fn chain(
        &self,
        cfg: &Config,
        q: &Query,
        profile: &crate::config::ProfileCfg,
        qtype: QType,
        rule: &'static str,
        who: &Caller,
    ) -> Result<Answered, Failure> {
        let mut attempts = Vec::new();
        let mut degraded: Option<(&'static str, ProviderOut)> = None;
        let mut empty: Option<(&'static str, ProviderOut)> = None;
        for name in self.order(cfg, profile, qtype, self.clock.now()) {
            let (Some(pc), Some(ad)) = (cfg.provider(name), self.adapter(name)) else {
                continue;
            };
            let now = self.clock.now();
            let skip = |why: &'static str, attempts: &mut Vec<Attempt>| {
                self.metrics.inc(
                    "eri_search_skipped_total",
                    &[("provider", name), ("reason", why)],
                );
                attempts.push(Attempt {
                    provider: name,
                    outcome: Outcome::Skipped(why),
                })
            };
            if q.page > ad.max_page() {
                skip("page_unsupported", &mut attempts);
                continue;
            }
            if ad.key_env().is_some() && pc.key.is_none() {
                skip("no_key", &mut attempts);
                continue;
            }
            // A quota provider with no cap at all is unlimited, and the gateway cannot know the provider's free tier: it is not
            // asked until the operator sets a cap, or lifts the rule on purpose with `allow_over_cap`.
            if pc.class == Class::Quota
                && pc.daily_cap == 0
                && pc.monthly_cap == 0
                && !pc.allow_over_cap
            {
                skip("no_cap", &mut attempts);
                continue;
            }
            if self.breaker.open_for(name, now) > 0 {
                skip("circuit_open", &mut attempts);
                continue;
            }
            let first = self
                .buckets
                .read()
                .unwrap_or_else(|p| p.into_inner())
                .get(name)
                .map(|b| b.take());
            if let Some(Err(wait)) = first {
                if wait * 1000.0 > pc.throttle_wait_ms as f64 {
                    skip("throttled", &mut attempts);
                    continue;
                }
                tokio::time::sleep(Duration::from_secs_f64(wait)).await;
                let again = self
                    .buckets
                    .read()
                    .unwrap_or_else(|p| p.into_inner())
                    .get(name)
                    .map(|b| b.take());
                if matches!(again, Some(Err(_))) {
                    skip("throttled", &mut attempts);
                    continue;
                }
            }
            let quota = pc.class == Class::Quota;
            let cost_micro = if quota {
                (pc.cost_per_call * MICRO).round() as u64
            } else {
                0
            };
            let limits = Limits {
                daily_cap: pc.daily_cap,
                monthly_cap: pc.monthly_cap,
                enforce_caps: !pc.allow_over_cap,
                cost_micro,
                ceiling_micro: (cfg.budget_ceiling * MICRO).round() as u64,
                client: (quota && who.budget > 0).then(|| (who.name.clone(), who.budget)),
            };
            match self.store.reserve(name, now, &limits) {
                Ok(used) => self.alert_check(cfg, name, now, used),
                Err(why) => {
                    skip(why.as_str(), &mut attempts);
                    continue;
                }
            }
            self.metrics.inc(
                "eri_search_provider_calls_total",
                &[("provider", name), ("class", pc.class.as_str())],
            );
            if cost_micro > 0 {
                self.metrics.add(
                    "eri_search_estimated_cost_total",
                    &[("provider", name)],
                    pc.cost_per_call,
                );
            }
            let key = pc.key.as_ref().map(|k| k.expose());
            let t0 = Instant::now();
            let res = self
                .http
                .send(
                    &pc.base,
                    ad.request(key, &pc.content, q),
                    Duration::from_millis(pc.timeout_ms),
                )
                .await;
            let parsed = match res {
                Ok((status, body)) => ad.parse(status, &body, q).map_err(|k| (k, Some(status))),
                Err(_) => Err((ErrorKind::Unavailable, None)),
            };
            // never the query, never a body: provider, status, latency
            let status = match &parsed {
                Err((_, Some(s))) => *s,
                Err((_, None)) => 0,
                Ok(_) => 200,
            };
            eri_obs::tracing::info!(
                provider = name,
                status = status,
                ms = t0.elapsed().as_millis() as u64,
                "provider call"
            );
            let now = self.clock.now();
            match parsed {
                Err((kind, _)) => {
                    self.breaker.failure(name, kind, now);
                    self.metrics.inc(
                        "eri_search_errors_total",
                        &[("provider", name), ("kind", kind.as_str())],
                    );
                    attempts.push(Attempt {
                        provider: name,
                        outcome: Outcome::Failed(kind),
                    });
                }
                Ok(out) => {
                    self.breaker.success(name);
                    self.observe(cfg, name, &out, now);
                    let mut out = out;
                    for h in out.hits.iter_mut().filter(|h| h.url.starts_with('/')) {
                        h.url = format!("{}{}", pc.public_url, h.url);
                    }
                    // a thin SearXNG pool, or a local library with no good hit: a fallback of last resort
                    let thin = out.engines_ok.is_some_and(|n| n < cfg.min_engines)
                        || out.confident == Some(false);
                    if out.hits.is_empty() {
                        attempts.push(Attempt {
                            provider: name,
                            outcome: Outcome::Empty,
                        });
                        empty.get_or_insert((name, out));
                    } else if thin {
                        attempts.push(Attempt {
                            provider: name,
                            outcome: Outcome::Degraded,
                        });
                        degraded.get_or_insert((name, out));
                    } else {
                        attempts.push(Attempt {
                            provider: name,
                            outcome: Outcome::Answered,
                        });
                        // the routing decision: type, rule, provider; never the query
                        self.metrics.inc(
                            "eri_search_routing_total",
                            &[("type", qtype.as_str()), ("rule", rule), ("provider", name)],
                        );
                        eri_obs::tracing::info!(
                            qtype = qtype.as_str(),
                            rule = rule,
                            provider = name,
                            "routing decision"
                        );
                        return Ok(Answered {
                            out,
                            provider: name,
                            degraded: false,
                            attempts,
                        });
                    }
                }
            }
        }
        if let Some((provider, out)) = degraded {
            self.metrics.inc(
                "eri_search_routing_total",
                &[
                    ("type", qtype.as_str()),
                    ("rule", rule),
                    ("provider", provider),
                ],
            );
            return Ok(Answered {
                out,
                provider,
                degraded: true,
                attempts,
            });
        }
        if let Some((provider, out)) = empty {
            return Ok(Answered {
                out,
                provider,
                degraded: false,
                attempts,
            });
        }
        Err(Failure {
            attempts,
            refused: None,
        })
    }

    /// A light health probe of the free providers that report their pool (SearXNG): one request, no cap taken, no cache. The
    /// scheduler (main) calls it at most `probe_per_day` times a day.
    pub async fn probe(&self) -> Vec<(&'static str, usize, usize)> {
        let cfg = self.cfg();
        let mut seen = vec![];
        for pc in cfg.providers.iter().filter(|p| p.class == Class::Free) {
            let Some(ad) = self.adapter(pc.name) else {
                continue;
            };
            let q = Query {
                text: cfg.probe_query.clone(),
                language: Some("en".into()),
                count: 5,
                page: 1,
                freshness: None,
                categories: None,
                profile: None,
                now: self.clock.now(),
            };
            let throttled = self
                .buckets
                .read()
                .unwrap_or_else(|p| p.into_inner())
                .get(pc.name)
                .map(|b| b.take());
            if matches!(throttled, Some(Err(_))) {
                continue;
            }
            let t0 = Instant::now();
            let r = self
                .http
                .send(
                    &pc.base,
                    ad.request(None, &pc.content, &q),
                    Duration::from_millis(pc.timeout_ms),
                )
                .await;
            let parsed = r.ok().and_then(|(s, b)| ad.parse(s, &b, &q).ok());
            eri_obs::tracing::info!(
                provider = pc.name,
                ok = parsed.is_some(),
                ms = t0.elapsed().as_millis() as u64,
                "provider probe"
            );
            if let Some(out) = parsed {
                self.observe(&cfg, pc.name, &out, self.clock.now());
                seen.push((pc.name, out.engines_ok.unwrap_or(0), out.unresponsive.len()));
            }
        }
        seen
    }

    /// Everything `/v1/usage` and `/metrics` say about providers: names and numbers only.
    pub fn usage(&self) -> serde_json::Value {
        let cfg = self.cfg();
        use serde_json::json;
        let now = self.clock.now();
        let at = cfg.alert_at;
        let providers: Vec<_> = cfg
            .providers
            .iter()
            .map(|p| {
                let used = self.store.used(p.name, now);
                let cap_ratio = |u: u64, c: u64| if c > 0 { u as f64 / c as f64 } else { 0.0 };
                let (rd, rm) = (cap_ratio(used.day, p.daily_cap), cap_ratio(used.month, p.monthly_cap));
                let open = self.breaker.open_for(p.name, now);
                let pool = self.pool(p.name);
                let keyless = self.adapter(p.name).is_some_and(|a| a.key_env().is_some()) && p.key.is_none();
                let capped = (p.daily_cap > 0 && used.day >= p.daily_cap) || (p.monthly_cap > 0 && used.month >= p.monthly_cap);
                let state = if keyless {
                    "no_key"
                } else if p.class == Class::Quota && p.daily_cap == 0 && p.monthly_cap == 0 && !p.allow_over_cap {
                    "no_cap"
                } else if capped && !p.allow_over_cap {
                    "capped"
                } else if open > 0 {
                    "open"
                } else if pool.as_ref().is_some_and(|x| x.thin_until > now) {
                    "thin"
                } else if rd >= at || rm >= at {
                    "alert"
                } else {
                    "ok"
                };
                self.metrics.set("eri_search_cap_used_ratio", &[("provider", p.name), ("period", "day")], rd);
                self.metrics.set("eri_search_cap_used_ratio", &[("provider", p.name), ("period", "month")], rm);
                self.metrics.set("eri_search_cap_alert", &[("provider", p.name)], if rd >= at || rm >= at { 1.0 } else { 0.0 });
                self.metrics.set("eri_search_breaker_open", &[("provider", p.name)], if open > 0 { 1.0 } else { 0.0 });
                json!({
                    "provider": p.name,
                    "class": p.class.as_str(),
                    "state": state,
                    "day": {"used": used.day, "cap": p.daily_cap},
                    "month": {"used": used.month, "cap": p.monthly_cap},
                    "breaker_open_secs": open,
                    "last_error": self.breaker.last_error(p.name).map(|k| k.as_str()),
                    "pool": pool.map(|x| json!({"engines_ok": x.engines_ok,
                        "unresponsive": x.unresponsive.iter().map(|(e, r)| json!({"engine": e, "reason": r})).collect::<Vec<_>>()})),
                })
            })
            .collect();
        let hits = self
            .metrics
            .get("eri_search_cache_total", &[("result", "hit")]);
        let misses = self
            .metrics
            .get("eri_search_cache_total", &[("result", "miss")]);
        let spent = self.store.spent(now);
        self.metrics.set("eri_search_budget_spent", &[], spent);
        self.metrics
            .set("eri_search_budget_ceiling", &[], cfg.budget_ceiling);
        self.metrics
            .set("eri_search_cache_entries", &[], self.cache.len() as f64);
        json!({
            "providers": providers,
            "cache": {"entries": self.cache.len(), "hits": hits, "misses": misses,
                "hit_rate": if hits + misses > 0.0 { hits / (hits + misses) } else { 0.0 }},
            "budget": {"spent": spent, "ceiling": cfg.budget_ceiling},
        })
    }
}
