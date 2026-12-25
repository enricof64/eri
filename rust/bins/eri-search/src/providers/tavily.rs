// SPDX-License-Identifier: MPL-2.0
use super::*;
use serde_json::json;

pub struct Tavily;

impl Adapter for Tavily {
    fn name(&self) -> &'static str {
        "tavily"
    }
    fn key_env(&self) -> Option<&'static str> {
        Some("TAVILY_API_KEY")
    }
    fn default_base(&self) -> &'static str {
        "https://api.tavily.com"
    }
    fn default_class(&self) -> Class {
        Class::Quota
    }
    fn request(&self, key: Option<&str>, _opt: &str, q: &Query) -> HttpReq {
        let mut b = json!({"query": q.text, "max_results": count(q), "search_depth": "basic", "include_answer": "basic"});
        if q.wants_news() {
            b["topic"] = json!("news");
        }
        if let Some(f) = q.freshness {
            b["time_range"] = json!(f.as_str());
        }
        HttpReq {
            method: "POST",
            path: "/search".into(),
            headers: vec![
                (
                    "Authorization",
                    format!("Bearer {}", key.unwrap_or_default()),
                ),
                ("Content-Type", "application/json".into()),
            ],
            body: Some(b.to_string().into_bytes()),
        }
    }
    fn parse(&self, status: u16, body: &[u8], q: &Query) -> Result<ProviderOut, ErrorKind> {
        let d = json(status, body)?;
        let hits = d
            .get("results")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter(|x| x.is_object())
            .map(|x| Hit {
                title: clip(x.get("title"), 300),
                url: clip(x.get("url"), 2000),
                content: clip(x.get("content"), 400),
                engine: "tavily".into(),
            })
            .take(count(q))
            .collect();
        let ans = clip(d.get("answer"), 600);
        Ok(ProviderOut {
            hits,
            answers: if ans.is_empty() { vec![] } else { vec![ans] },
            ..Default::default()
        })
    }
}
