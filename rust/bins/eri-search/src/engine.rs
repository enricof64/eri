// SPDX-License-Identifier: MPL-2.0
//! The chain: try the providers of a query's order one by one until one answers. A provider with no key, or one that cannot serve the
//! requested page, is skipped; a failure is classified; a SearXNG whose pool is thin (fewer than `min_engines` engines answered) is a
//! fallback of last resort, so the next provider is tried first. When nothing answers the error names every provider and why.

use crate::config::Config;
use crate::http::Client;
use crate::providers::{Adapter, ErrorKind, ProviderOut, Query, registry};
use crate::routing;
use crate::time::Clock;
use std::collections::BTreeMap;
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

#[derive(Debug)]
pub struct Answered {
    pub out: ProviderOut,
    pub provider: &'static str,
    pub degraded: bool,
    pub attempts: Vec<Attempt>,
}

#[derive(Debug)]
pub struct Failure {
    pub attempts: Vec<Attempt>,
}

pub struct Engine {
    pub cfg: Config,
    adapters: BTreeMap<&'static str, Box<dyn Adapter>>,
    http: Client,
    pub clock: Clock,
}

impl Engine {
    pub fn new(cfg: Config, clock: Clock) -> Engine {
        let adapters = registry().into_iter().map(|a| (a.name(), a)).collect();
        Engine {
            cfg,
            adapters,
            http: Client::new(),
            clock,
        }
    }

    pub fn client(&self) -> &Client {
        &self.http
    }

    pub fn adapter(&self, name: &str) -> Option<&dyn Adapter> {
        self.adapters.get(name).map(|b| b.as_ref())
    }

    pub async fn search(&self, q: &Query) -> Result<Answered, Failure> {
        let qtype = routing::classify(&q.text, q.categories.as_deref());
        let mut attempts = Vec::new();
        let mut degraded: Option<(&'static str, ProviderOut)> = None;
        let mut empty: Option<(&'static str, ProviderOut)> = None;
        for name in self.cfg.chain_for(qtype.as_str()) {
            let (Some(pc), Some(ad)) = (self.cfg.provider(name), self.adapter(name)) else {
                continue;
            };
            let mut skip = |why: &'static str| {
                attempts.push(Attempt {
                    provider: name,
                    outcome: Outcome::Skipped(why),
                })
            };
            if q.page > ad.max_page() {
                skip("page_unsupported");
                continue;
            }
            if ad.key_env().is_some() && pc.key.is_none() {
                skip("no_key");
                continue;
            }
            let key = pc.key.as_ref().map(|k| k.expose());
            let t0 = Instant::now();
            let res = self
                .http
                .send(
                    &pc.base,
                    ad.request(key, q),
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
            match parsed {
                Err((kind, _)) => attempts.push(Attempt {
                    provider: name,
                    outcome: Outcome::Failed(kind),
                }),
                Ok(out) if out.hits.is_empty() => {
                    attempts.push(Attempt {
                        provider: name,
                        outcome: Outcome::Empty,
                    });
                    empty.get_or_insert((name, out));
                }
                Ok(out) if out.engines_ok.is_some_and(|n| n < self.cfg.min_engines) => {
                    attempts.push(Attempt {
                        provider: name,
                        outcome: Outcome::Degraded,
                    });
                    degraded.get_or_insert((name, out));
                }
                Ok(out) => {
                    attempts.push(Attempt {
                        provider: name,
                        outcome: Outcome::Answered,
                    });
                    return Ok(Answered {
                        out,
                        provider: name,
                        degraded: false,
                        attempts,
                    });
                }
            }
        }
        if let Some((provider, out)) = degraded {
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
        Err(Failure { attempts })
    }
}
