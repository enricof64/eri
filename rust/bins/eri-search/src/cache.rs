// SPDX-License-Identifier: MPL-2.0
//! The result cache and the single-flight table. A cached answer is keyed by a hash of the normalised query (the text itself is
//! never stored), holds no client identity, is bounded, and is only ever filled from a real, non-empty, non-degraded answer: errors
//! are never cached. Calls served from it do not touch the caps.

use crate::providers::ProviderOut;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, VecDeque};
use std::sync::{Arc, Mutex};
use tokio::sync::oneshot;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Cached {
    pub provider: String,
    pub out: ProviderOut,
}

/// The normalised query plus every parameter that changes the answer, hashed.
pub fn key(
    text: &str,
    language: &Option<String>,
    count: usize,
    page: u32,
    freshness: &str,
    categories: &Option<String>,
) -> String {
    let norm = normalise(text);
    let raw = format!(
        "{norm}\x1f{}\x1f{count}\x1f{page}\x1f{freshness}\x1f{}",
        language.as_deref().unwrap_or(""),
        categories.as_deref().unwrap_or("")
    );
    let h = Sha256::digest(raw.as_bytes());
    h.iter().map(|b| format!("{b:02x}")).collect()
}

/// Near-identical variants share a key: lowercase, single spaces, no punctuation around the words, and no tracking parameters
/// (`utm_*`, `fbclid`, `gclid`, `ref`) in the URLs a query may contain.
pub fn normalise(text: &str) -> String {
    let words: Vec<String> = text
        .split_whitespace()
        .map(|w| {
            let w = w.trim_matches(|c: char| {
                matches!(
                    c,
                    '?' | '!' | '.' | ',' | ';' | ':' | '"' | '\'' | '(' | ')'
                )
            });
            match w.split_once('?') {
                Some((base, qs)) if base.contains("://") => {
                    let keep: Vec<&str> = qs
                        .split('&')
                        .filter(|p| {
                            let k = p.split('=').next().unwrap_or("");
                            !(k.starts_with("utm_") || matches!(k, "fbclid" | "gclid" | "ref"))
                        })
                        .collect();
                    if keep.is_empty() {
                        base.to_string()
                    } else {
                        format!("{base}?{}", keep.join("&"))
                    }
                }
                _ => w.to_string(),
            }
        })
        .filter(|w| !w.is_empty())
        .collect();
    words.join(" ").to_lowercase()
}

struct Entry<T> {
    expires: i64,
    value: T,
}

struct Inner<T> {
    map: HashMap<String, Entry<T>>,
    order: VecDeque<String>,
}

pub struct Cache<T: Clone = Cached> {
    max: usize,
    inner: Mutex<Inner<T>>,
}

impl<T: Clone> Cache<T> {
    pub fn new(max: usize) -> Cache<T> {
        Cache {
            max: max.max(1),
            inner: Mutex::new(Inner {
                map: HashMap::new(),
                order: VecDeque::new(),
            }),
        }
    }

    pub fn get(&self, key: &str, now: i64) -> Option<T> {
        let mut g = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        match g.map.get(key) {
            Some(e) if e.expires > now => Some(e.value.clone()),
            Some(_) => {
                g.map.remove(key);
                None
            }
            None => None,
        }
    }

    /// Insert; the oldest entry goes when the bound is reached.
    pub fn put(&self, key: String, expires: i64, value: T) {
        let mut g = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        if g.map
            .insert(key.clone(), Entry { expires, value })
            .is_none()
        {
            g.order.push_back(key);
        }
        while g.map.len() > self.max {
            let Some(old) = g.order.pop_front() else {
                break;
            };
            g.map.remove(&old);
        }
        if g.order.len() > self.max * 2 {
            let live: Vec<String> = g
                .order
                .iter()
                .filter(|k| g.map.contains_key(*k))
                .cloned()
                .collect();
            g.order = live.into();
        }
    }

    pub fn len(&self) -> usize {
        self.inner
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .map
            .len()
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    pub fn clear(&self) {
        let mut g = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        g.map.clear();
        g.order.clear();
    }
}

type Waiters<T> = Arc<Mutex<HashMap<String, Vec<oneshot::Sender<T>>>>>;

/// Concurrent identical queries share one provider call: the first caller runs it, the others wait for its answer.
pub struct Flights<T: Clone> {
    waiting: Waiters<T>,
}

pub enum Role<T: Clone> {
    Leader(Guard<T>),
    Follower(oneshot::Receiver<T>),
}

impl<T: Clone> Default for Flights<T> {
    fn default() -> Self {
        Flights {
            waiting: Arc::new(Mutex::new(HashMap::new())),
        }
    }
}

impl<T: Clone> Flights<T> {
    pub fn join(&self, key: &str) -> Role<T> {
        let mut g = self.waiting.lock().unwrap_or_else(|p| p.into_inner());
        match g.get_mut(key) {
            Some(v) => {
                let (tx, rx) = oneshot::channel();
                v.push(tx);
                Role::Follower(rx)
            }
            None => {
                g.insert(key.to_string(), vec![]);
                Role::Leader(Guard {
                    waiting: self.waiting.clone(),
                    key: key.to_string(),
                })
            }
        }
    }
}

/// Held by the leader. `finish` hands the answer to every follower; dropping it without finishing (the caller went away) releases
/// them with no answer, and they run on their own.
pub struct Guard<T: Clone> {
    waiting: Waiters<T>,
    key: String,
}

impl<T: Clone> Guard<T> {
    pub fn finish(self, value: &T) {
        let list = self
            .waiting
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .remove(&self.key)
            .unwrap_or_default();
        for tx in list {
            let _ = tx.send(value.clone());
        }
        // `drop` below finds nothing left to remove
    }
}

impl<T: Clone> Drop for Guard<T> {
    fn drop(&mut self) {
        self.waiting
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .remove(&self.key);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn near_identical_queries_share_a_key() {
        let k = |t: &str| key(t, &None, 10, 1, "", &None);
        assert_eq!(k("Best  laptops 2026?"), k("best laptops 2026"));
        assert_eq!(k("\"best laptops 2026\""), k("best laptops 2026."));
        assert_eq!(
            k("see https://example.org/a?utm_source=x&id=7"),
            k("see https://example.org/a?id=7&utm_medium=y")
        );
        assert_ne!(k("best laptops 2026"), k("best laptops 2027"));
        assert_ne!(
            key("a", &None, 10, 1, "", &None),
            key("a", &None, 5, 1, "", &None)
        );
    }
}
