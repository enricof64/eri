// SPDX-License-Identifier: MPL-2.0
//! The SearXNG-compatible answer of `GET /search?format=json`: the keys consumers read (`results[].url|title|content`, `answers`,
//! `infoboxes`, `query`, `number_of_results`, `unresponsive_engines`), with the usual neighbours present and empty so a client that
//! indexes into them does not fail. Pinned by `tests/golden/searxng_compat.json`.

use crate::providers::ProviderOut;
use serde_json::{Value, json};

pub fn searxng_json(query: &str, out: &ProviderOut, provider: &str, category: &str) -> Value {
    let results: Vec<Value> = out
        .hits
        .iter()
        .enumerate()
        .map(|(i, h)| {
            let engine = if h.engine.is_empty() {
                provider
            } else {
                &h.engine
            };
            json!({
                "url": h.url,
                "title": h.title,
                "content": h.content,
                "engine": engine,
                "engines": [engine],
                "category": category,
                "score": 1.0 / (i as f64 + 1.0),
            })
        })
        .collect();
    json!({
        "query": query,
        "number_of_results": results.len(),
        "results": results,
        "answers": out.answers,
        "corrections": [],
        "infoboxes": out.infoboxes.iter().map(|(t, c)| json!({"infobox": t, "content": c})).collect::<Vec<_>>(),
        "suggestions": [],
        "unresponsive_engines": out.unresponsive.iter().map(|(e, r)| json!([e, r])).collect::<Vec<_>>(),
    })
}
