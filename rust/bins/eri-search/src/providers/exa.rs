// SPDX-License-Identifier: MPL-2.0
use super::*;
use serde_json::json;

pub struct Exa;

impl Adapter for Exa {
    fn name(&self) -> &'static str {
        "exa"
    }
    fn key_env(&self) -> Option<&'static str> {
        Some("EXA_API_KEY")
    }
    fn default_base(&self) -> &'static str {
        "https://api.exa.ai"
    }
    fn default_class(&self) -> Class {
        Class::Quota
    }
    fn request(&self, key: Option<&str>, _opt: &str, q: &Query) -> HttpReq {
        let mut b = json!({"query": q.text, "numResults": count(q), "type": "auto",
            "contents": {"highlights": {"maxCharacters": 400}}});
        if q.wants_news() {
            b["category"] = json!("news");
        }
        if let Some(f) = q.freshness {
            let (y, m, d) = crate::time::civil(q.now - f.seconds());
            b["startPublishedDate"] = json!(format!("{y:04}-{m:02}-{d:02}T00:00:00.000Z"));
        }
        HttpReq {
            method: "POST",
            path: "/search".into(),
            headers: vec![
                ("x-api-key", key.unwrap_or_default().to_string()),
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
            .map(|x| {
                let hl = x
                    .get("highlights")
                    .and_then(Value::as_array)
                    .map(|a| {
                        a.iter()
                            .filter_map(Value::as_str)
                            .collect::<Vec<_>>()
                            .join(" ... ")
                    })
                    .unwrap_or_default();
                let content = if hl.is_empty() {
                    clip(x.get("text").or_else(|| x.get("summary")), 400)
                } else {
                    clip(Some(&Value::String(hl)), 400)
                };
                Hit {
                    title: clip(x.get("title"), 300),
                    url: clip(x.get("url"), 2000),
                    content,
                    engine: "exa".into(),
                }
            })
            .take(count(q))
            .collect();
        Ok(ProviderOut {
            hits,
            ..Default::default()
        })
    }
}
