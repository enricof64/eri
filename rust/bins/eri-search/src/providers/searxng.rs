// SPDX-License-Identifier: MPL-2.0
use super::*;
use std::collections::BTreeSet;

/// The internal metasearch. No key, no fixed host: the operator names its URL. `unresponsive_engines` is read to tell a healthy pool
/// from one that is blocked (CAPTCHA, access denied, too many requests, suspended).
pub struct Searxng;

impl Adapter for Searxng {
    fn name(&self) -> &'static str {
        "searxng"
    }
    fn key_env(&self) -> Option<&'static str> {
        None
    }
    fn default_base(&self) -> &'static str {
        ""
    }
    fn default_class(&self) -> Class {
        Class::Free
    }
    fn max_page(&self) -> u32 {
        50
    }
    fn request(&self, _key: Option<&str>, _opt: &str, q: &Query) -> HttpReq {
        let mut p = format!("q={}&format=json&safesearch=0", enc(&q.text));
        if let Some(l) = &q.language {
            p.push_str(&format!("&language={}", enc(l)));
        }
        if q.page > 1 {
            p.push_str(&format!("&pageno={}", q.page));
        }
        if let Some(c) = &q.categories {
            p.push_str(&format!("&categories={}", enc(c)));
        }
        if let Some(f) = q.freshness {
            p.push_str(&format!("&time_range={}", f.as_str()));
        }
        HttpReq {
            method: "GET",
            path: format!("/search?{p}"),
            headers: vec![("Accept", "application/json".into())],
            body: None,
        }
    }
    fn parse(&self, status: u16, body: &[u8], q: &Query) -> Result<ProviderOut, ErrorKind> {
        let d = json(status, body)?;
        let mut engines = BTreeSet::new();
        let mut hits = Vec::new();
        for x in d
            .get("results")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter(|x| x.is_object())
        {
            let engine = clip(x.get("engine"), 40);
            if !engine.is_empty() {
                engines.insert(engine.clone());
            }
            hits.push(Hit {
                title: clip(x.get("title"), 300),
                url: clip(x.get("url"), 2000),
                content: clip(x.get("content"), 400),
                engine,
            });
        }
        let mut seen = BTreeSet::new();
        hits.retain(|h| !h.url.is_empty() && seen.insert(h.url.clone()));
        hits.truncate(q.count.max(1));
        let answers = d
            .get("answers")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .take(2)
            .map(|a| match a {
                Value::String(s) => s.clone(),
                o => clip(o.get("answer"), 600),
            })
            .filter(|s| !s.is_empty())
            .collect();
        let infoboxes = d
            .get("infoboxes")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .take(1)
            .map(|i| (clip(i.get("infobox"), 200), clip(i.get("content"), 400)))
            .collect();
        // [["bing","CAPTCHA"],["duckduckgo","Suspended: too many requests"]]; older versions use objects
        let unresponsive = d
            .get("unresponsive_engines")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter_map(|e| {
                let a = e.as_array()?;
                Some((clip(a.first(), 40), clip(a.get(1), 80)))
            })
            .collect();
        Ok(ProviderOut {
            hits,
            answers,
            infoboxes,
            engines_ok: Some(engines.len()),
            unresponsive,
            confident: None,
        })
    }
}
