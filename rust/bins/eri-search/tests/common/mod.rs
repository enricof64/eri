// SPDX-License-Identifier: MPL-2.0
//! Test harness: fake provider servers (axum on loopback, no network), the gateway on a loopback port, a tiny client.
#![allow(dead_code)]

use axum::Router;
use axum::body::Body;
use axum::extract::{Request, State};
use axum::response::Response;
use eri_search::app::App;
use eri_search::config::Config;
use eri_search::engine::Engine;
use eri_search::http::{Base, Client};
use eri_search::providers::HttpReq;
use eri_search::time::Clock;
use serde_json::Value;
use std::sync::Arc;
use std::sync::Mutex;
use std::sync::atomic::{AtomicI64, AtomicUsize, Ordering};
use std::time::Duration;

pub type Seen = Arc<Mutex<Vec<(String, String, String, String)>>>;

pub struct Fake {
    pub addr: std::net::SocketAddr,
    pub status: Arc<AtomicUsize>,
    pub body: Arc<Mutex<String>>,
    pub hits: Arc<AtomicUsize>,
    pub delay_ms: Arc<AtomicUsize>,
    /// (method, path with query, lowercase header lines, body)
    pub seen: Seen,
}

impl Fake {
    pub fn url(&self) -> String {
        format!("http://{}", self.addr)
    }
    pub fn set(&self, status: u16, body: &str) {
        self.status.store(status as usize, Ordering::SeqCst);
        *self.body.lock().unwrap() = body.to_string();
    }
    pub fn count(&self) -> usize {
        self.hits.load(Ordering::SeqCst)
    }
    pub fn last(&self) -> (String, String, String, String) {
        self.seen
            .lock()
            .unwrap()
            .last()
            .cloned()
            .expect("no request seen")
    }
}

#[derive(Clone)]
struct St {
    status: Arc<AtomicUsize>,
    body: Arc<Mutex<String>>,
    hits: Arc<AtomicUsize>,
    delay: Arc<AtomicUsize>,
    seen: Seen,
}

async fn handle(State(s): State<St>, req: Request) -> Response {
    s.hits.fetch_add(1, Ordering::SeqCst);
    let d = s.delay.load(Ordering::SeqCst) as u64;
    if d > 0 {
        tokio::time::sleep(Duration::from_millis(d)).await;
    }
    let (parts, body) = req.into_parts();
    let bytes = axum::body::to_bytes(body, 1 << 20)
        .await
        .unwrap_or_default();
    let heads: String = parts
        .headers
        .iter()
        .map(|(k, v)| format!("{}: {}\n", k.as_str(), v.to_str().unwrap_or("")))
        .collect();
    s.seen.lock().unwrap().push((
        parts.method.to_string(),
        parts
            .uri
            .path_and_query()
            .map(|p| p.to_string())
            .unwrap_or_default(),
        heads,
        String::from_utf8_lossy(&bytes).into_owned(),
    ));
    let status = s.status.load(Ordering::SeqCst) as u16;
    Response::builder()
        .status(status)
        .header("content-type", "application/json")
        .body(Body::from(s.body.lock().unwrap().clone()))
        .unwrap()
}

/// A fake provider answering every request with `status` and `body` (both changeable).
pub async fn fake(status: u16, body: &str) -> Fake {
    let st = St {
        status: Arc::new(AtomicUsize::new(status as usize)),
        body: Arc::new(Mutex::new(body.to_string())),
        hits: Arc::new(AtomicUsize::new(0)),
        delay: Arc::new(AtomicUsize::new(0)),
        seen: Arc::new(Mutex::new(vec![])),
    };
    let app = Router::new().fallback(handle).with_state(st.clone());
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = l.local_addr().unwrap();
    tokio::spawn(async move {
        let _ = axum::serve(l, app).await;
    });
    Fake {
        addr,
        status: st.status,
        body: st.body,
        hits: st.hits,
        delay_ms: st.delay,
        seen: st.seen,
    }
}

pub fn searxng_body(engines: &[&str], unresponsive: &[(&str, &str)]) -> String {
    let results: Vec<Value> = engines
        .iter()
        .enumerate()
        .map(|(i, e)| {
            serde_json::json!({"url": format!("https://example.org/{e}/{i}"), "title": format!("Title {e}"),
                "content": format!("Snippet from {e}"), "engine": e})
        })
        .collect();
    serde_json::json!({"results": results, "answers": [], "unresponsive_engines": unresponsive})
        .to_string()
}

pub fn brave_body() -> String {
    serde_json::json!({"web": {"results": [
        {"title": "Brave one", "url": "https://example.org/b1", "description": "First  brave   snippet"},
        {"title": "Brave two", "url": "https://example.org/b2", "description": "Second"}]}})
    .to_string()
}

pub fn tavily_body() -> String {
    serde_json::json!({"answer": "A short answer.", "results": [
        {"title": "Tavily one", "url": "https://example.org/t1", "content": "Tavily snippet"}]})
    .to_string()
}

pub fn exa_body() -> String {
    serde_json::json!({"results": [
        {"title": "Exa one", "url": "https://example.org/e1", "highlights": ["first part", "second part"]}]})
    .to_string()
}

pub struct Gw {
    pub addr: std::net::SocketAddr,
    pub app: Arc<App>,
    pub now: Arc<AtomicI64>,
    client: Client,
}

pub const T0: i64 = 1_798_070_400 + 3600; // 2026-12-24 01:00 UTC

/// The gateway with loopback in the allow-list: the tests of the chain do not need a token.
pub async fn gateway(toml: &str, env: &[(&str, &str)]) -> Gw {
    gateway_with(toml, env, true).await
}

pub async fn gateway_with(toml: &str, env: &[(&str, &str)], allow_loopback: bool) -> Gw {
    let toml = if toml.contains("[server]") {
        toml.replacen("[server]", "[server]\ndata_dir = \":memory:\"", 1)
    } else {
        format!("[server]\ndata_dir = \":memory:\"\n{toml}")
    };
    let toml = match (allow_loopback, toml.contains("[clients]")) {
        (false, _) => toml,
        (true, true) => toml.replacen("[clients]", "[clients]\nallow_cidrs = [\"127.0.0.0/8\"]", 1),
        (true, false) => format!("[clients]\nallow_cidrs = [\"127.0.0.0/8\"]\n{toml}"),
    };
    let cfg = Config::from_toml(&toml, env).expect("config");
    let (clock, now) = Clock::fixed(T0);
    let app = App::new(Engine::new(cfg, clock).expect("engine"));
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = l.local_addr().unwrap();
    let a2 = app.clone();
    tokio::spawn(async move {
        let _ =
            eri_search::server::serve(l, a2, std::future::pending(), Duration::from_secs(1)).await;
    });
    Gw {
        addr,
        app,
        now,
        client: Client::new(),
    }
}

impl Gw {
    pub fn new(addr: std::net::SocketAddr, app: Arc<App>, now: Arc<AtomicI64>) -> Gw {
        Gw {
            addr,
            app,
            now,
            client: Client::new(),
        }
    }
    pub async fn raw(&self, req: HttpReq) -> (u16, Value) {
        let base = Base::parse(&format!("http://{}", self.addr)).unwrap();
        let (s, b) = self
            .client
            .send(&base, req, Duration::from_secs(10))
            .await
            .expect("gateway reachable");
        let v = serde_json::from_slice(&b).unwrap_or(Value::Null);
        (s, v)
    }
    pub async fn get(&self, path: &str) -> (u16, Value) {
        self.get_with(path, vec![]).await
    }
    pub async fn get_with(&self, path: &str, headers: Vec<(&'static str, String)>) -> (u16, Value) {
        self.raw(HttpReq {
            method: "GET",
            path: path.into(),
            headers,
            body: None,
        })
        .await
    }
    pub async fn get_text(&self, path: &str) -> String {
        self.get_text_with(path, vec![]).await
    }
    pub async fn get_text_with(&self, path: &str, headers: Vec<(&'static str, String)>) -> String {
        let base = Base::parse(&format!("http://{}", self.addr)).unwrap();
        let req = HttpReq {
            method: "GET",
            path: path.into(),
            headers,
            body: None,
        };
        let (_, b) = self
            .client
            .send(&base, req, Duration::from_secs(10))
            .await
            .expect("gateway reachable");
        String::from_utf8_lossy(&b).into_owned()
    }
    pub async fn post(&self, path: &str, body: &str) -> (u16, Value) {
        self.post_with(path, body, vec![]).await
    }
    pub async fn post_with(
        &self,
        path: &str,
        body: &str,
        mut headers: Vec<(&'static str, String)>,
    ) -> (u16, Value) {
        headers.push(("Content-Type", "application/json".into()));
        self.raw(HttpReq {
            method: "POST",
            path: path.into(),
            headers,
            body: Some(body.as_bytes().to_vec()),
        })
        .await
    }
}

/// A config with the four providers pointed at fakes. `px` are extra lines inside each provider's table (searxng, brave, tavily, exa),
/// `extra` is appended (routing, caps, cache...).
pub fn toml_p(f: [&Fake; 4], px: [&str; 4], extra: &str) -> String {
    let names = ["searxng", "brave", "tavily", "exa"];
    let mut out = String::new();
    for i in 0..4 {
        // a quota provider with no cap is not asked (the gateway cannot know the free tier): give the tests a generous default
        let cap = if i > 0 && !px[i].contains("_cap") {
            "monthly_cap = 1000000\n"
        } else {
            ""
        };
        out.push_str(&format!(
            "[providers.{}]\nbase_url = \"{}\"\n{cap}{}\n",
            names[i],
            f[i].url(),
            px[i]
        ));
    }
    out.push_str(extra);
    out.push('\n');
    out
}

pub const KEYS: &[(&str, &str)] = &[
    ("BRAVE_API_KEY", "brave-secret-xyz"),
    ("TAVILY_API_KEY", "tavily-secret-xyz"),
    ("EXA_API_KEY", "exa-secret-xyz"),
];

pub struct Rig {
    pub searx: Fake,
    pub brave: Fake,
    pub tavily: Fake,
    pub exa: Fake,
}

pub async fn rig() -> Rig {
    Rig {
        searx: fake(
            200,
            &searxng_body(&["bing", "duckduckgo", "wikipedia"], &[]),
        )
        .await,
        brave: fake(200, &brave_body()).await,
        tavily: fake(200, &tavily_body()).await,
        exa: fake(200, &exa_body()).await,
    }
}

impl Rig {
    pub fn toml(&self, extra: &str) -> String {
        self.toml_p(["", "", "", ""], extra)
    }
    pub fn toml_p(&self, px: [&str; 4], extra: &str) -> String {
        toml_p(
            [&self.searx, &self.brave, &self.tavily, &self.exa],
            px,
            extra,
        )
    }
}
