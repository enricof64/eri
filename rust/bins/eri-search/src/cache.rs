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
    /// when the provider answered (unix seconds); 0 for an entry stored before this field existed
    #[serde(default)]
    pub at: i64,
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

/// Words that carry no search intent, dropped from the cache key only (never from the query that is sent). English and Italian,
/// accent-folded. Words that change the meaning (`not`, `no`, `non`, `senza`, `without`) and the order words below stay.
const STOPWORDS: &[&str] = &[
    "a", "an", "the", "of", "in", "on", "at", "for", "and", "or", "is", "are", "was", "were", "be",
    "what", "whats", "how", "do", "does", "did", "can", "i", "me", "my", "with", "by", "about",
    "il", "lo", "la", "le", "gli", "i", "un", "uno", "una", "l", "d", "dell", "dello", "della",
    "dei", "degli", "delle", "di", "del", "e", "o", "per", "che", "come", "cosa", "con", "su",
    "sul", "sulla", "nel", "nella", "nei", "sono",
];

/// A query with one of these words keeps its word order in the key: "from A to B" is not "from B to A".
const ORDER_WORDS: &[&str] = &[
    "from", "to", "vs", "versus", "da", "verso", "contro", "before", "after", "prima", "dopo",
    "tra", "fra", "between",
];

fn fold(c: char) -> char {
    match c {
        '\u{e0}'..='\u{e5}' | '\u{c0}'..='\u{c5}' => 'a',
        '\u{e7}' | '\u{c7}' => 'c',
        '\u{e8}'..='\u{eb}' | '\u{c8}'..='\u{cb}' => 'e',
        '\u{ec}'..='\u{ef}' | '\u{cc}'..='\u{cf}' => 'i',
        '\u{f1}' | '\u{d1}' => 'n',
        '\u{f2}'..='\u{f6}' | '\u{d2}'..='\u{d6}' => 'o',
        '\u{f9}'..='\u{fc}' | '\u{d9}'..='\u{dc}' => 'u',
        '\u{fd}' | '\u{ff}' | '\u{dd}' => 'y',
        c => c,
    }
}

/// A URL token without its tracking parameters (`utm_*`, `fbclid`, `gclid`, `ref`), lowercase, no edge punctuation.
fn url_token(w: &str) -> String {
    let w = w.trim_matches(|c: char| {
        matches!(
            c,
            '?' | '!' | '.' | ',' | ';' | ':' | '"' | '\'' | '(' | ')'
        )
    });
    let w = w.to_lowercase();
    match w.split_once('?') {
        Some((base, qs)) => {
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
        None => w,
    }
}

/// The words of a query as the cache sees them: casefolded, accents folded, punctuation turned into spaces (`+ # @ $ % :` stay,
/// so `c++`, `#tag` and `site:` survive), URLs kept whole minus their tracking parameters.
pub fn tokens(text: &str) -> Vec<String> {
    let mut out = vec![];
    for w in text.split_whitespace() {
        if w.contains("://") {
            let u = url_token(w);
            if !u.is_empty() {
                out.push(u);
            }
            continue;
        }
        let s: String = w
            .chars()
            .flat_map(|c| c.to_lowercase())
            .map(fold)
            .map(|c| {
                if c.is_alphanumeric() || matches!(c, '+' | '#' | '@' | '$' | '%' | ':') {
                    c
                } else {
                    ' '
                }
            })
            .collect();
        out.extend(
            s.split_whitespace()
                .map(|x| x.trim_matches(':'))
                .filter(|x| !x.is_empty())
                .map(str::to_string),
        );
    }
    out
}

/// The cache form of a query. Near-identical variants share it: case, accents, punctuation, spacing, common stopwords, word order
/// (unless the query has an order word, see `ORDER_WORDS`) and tracking parameters do not matter. Used for the key only.
pub fn normalise(text: &str) -> String {
    let all = tokens(text);
    let directional = text.contains("->")
        || text.contains('\u{2192}')
        || all.iter().any(|t| ORDER_WORDS.contains(&t.as_str()));
    let mut words: Vec<String> = all
        .iter()
        .filter(|t| !STOPWORDS.contains(&t.as_str()))
        .cloned()
        .collect();
    if words.is_empty() {
        words = all;
    }
    if !directional {
        words.sort();
    }
    words.join(" ")
}

const VOLATILE: &[&str] = &[
    "weather",
    "forecast",
    "snow",
    "snowfall",
    "today",
    "tomorrow",
    "tonight",
    "now",
    "current",
    "currently",
    "live",
    "score",
    "scores",
    "price",
    "prices",
    "stock",
    "stocks",
    "crypto",
    "bitcoin",
    "ethereum",
    "quote",
    "quotes",
    "traffic",
    "availability",
    "available",
    "latest",
    "breaking",
    "news",
    "headlines",
    "meteo",
    "neve",
    "piste",
    "oggi",
    "domani",
    "stasera",
    "adesso",
    "ora",
    "prezzo",
    "prezzi",
    "quotazione",
    "quotazioni",
    "borsa",
    "traffico",
    "disponibilita",
    "disponibile",
    "ultime",
    "ultima",
    "punteggio",
    "diretta",
    "demain",
    "aujourd",
    "actualites",
    "prix",
    "neige",
];
const VOLATILE_PREFIX: &[&str] = &["previsio", "notizi", "forecast"];

/// True when the answer to this query goes stale within the hour or so (weather, prices, scores, news, traffic, "today"):
/// such a query is cached for a short time only, whatever its profile says. Cheap word lists, no model.
pub fn time_sensitive(text: &str) -> bool {
    tokens(text)
        .iter()
        .any(|t| VOLATILE.contains(&t.as_str()) || VOLATILE_PREFIX.iter().any(|p| t.starts_with(p)))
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
        // accents, punctuation, stopwords and word order do not matter
        assert_eq!(
            k("Qual è il Caffè migliore, a Torino?"),
            k("caffe torino migliore qual")
        );
        assert_eq!(k("what is the best laptop"), k("best laptop"));
        assert_eq!(k("laptop best"), k("best laptop"));
        // meaning does stay apart
        assert_ne!(k("laptop with ssd"), k("laptop without ssd"));
        assert_ne!(k("train from paris to lyon"), k("train from lyon to paris"));
        assert_ne!(k("c++ vector"), k("c vector"));
        assert_eq!(k("the"), k("The?"));
        assert_ne!(k("best laptops 2026"), k("best laptops 2027"));
        assert_ne!(
            key("a", &None, 10, 1, "", &None),
            key("a", &None, 5, 1, "", &None)
        );
    }

    #[test]
    fn volatile_queries_are_recognised() {
        for q in [
            "weather in Nova today",
            "previsioni meteo Luna domani",
            "bitcoin price",
            "ultime notizie sciopero",
            "snow report piste",
            "Luna FC live score",
        ] {
            assert!(time_sensitive(q), "{q}");
        }
        for q in [
            "how does a heat pump work",
            "storia della repubblica di Nova",
            "rust borrow checker explained",
            "ricetta torta di mele",
        ] {
            assert!(!time_sensitive(q), "{q}");
        }
    }
}
