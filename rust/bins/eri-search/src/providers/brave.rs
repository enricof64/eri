// SPDX-License-Identifier: MPL-2.0
use super::*;

pub struct Brave;

impl Adapter for Brave {
    fn name(&self) -> &'static str {
        "brave"
    }
    fn key_env(&self) -> Option<&'static str> {
        Some("BRAVE_API_KEY")
    }
    fn default_base(&self) -> &'static str {
        "https://api.search.brave.com"
    }
    fn default_class(&self) -> Class {
        Class::Quota
    }
    fn max_page(&self) -> u32 {
        10
    }
    fn request(&self, key: Option<&str>, _opt: &str, q: &Query) -> HttpReq {
        let mut p = format!("q={}&count={}", enc(&q.text), count(q));
        if let Some(l) = &q.language {
            p.push_str(&format!("&search_lang={}", enc(l)));
        }
        if q.page > 1 {
            p.push_str(&format!("&offset={}", q.page - 1));
        }
        if let Some(f) = q.freshness {
            p.push_str(match f {
                Freshness::Day => "&freshness=pd",
                Freshness::Week => "&freshness=pw",
                Freshness::Month => "&freshness=pm",
                Freshness::Year => "&freshness=py",
            });
        }
        let ep = if q.wants_news() { "news" } else { "web" };
        HttpReq {
            method: "GET",
            path: format!("/res/v1/{ep}/search?{p}"),
            headers: vec![
                ("X-Subscription-Token", key.unwrap_or_default().to_string()),
                ("Accept", "application/json".into()),
            ],
            body: None,
        }
    }
    fn parse(&self, status: u16, body: &[u8], q: &Query) -> Result<ProviderOut, ErrorKind> {
        let d = json(status, body)?;
        // web search nests the rows under `web`, news search puts them at the top
        let rows = d
            .pointer("/web/results")
            .or_else(|| d.get("results"))
            .and_then(Value::as_array);
        let hits = rows
            .into_iter()
            .flatten()
            .filter(|x| x.is_object())
            .map(|x| Hit {
                title: clip(x.get("title"), 300),
                url: clip(x.get("url"), 2000),
                content: clip(x.get("description"), 400),
                engine: "brave".into(),
            })
            .take(count(q))
            .collect();
        Ok(ProviderOut {
            hits,
            ..Default::default()
        })
    }
}
