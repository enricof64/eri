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
    let cfg = Config::from_toml(&toml, env).unwrap_or_else(|e| panic!("config: {e}"));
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

/// The gateway with a fetcher that resolves from a table and connects to `target` whatever address it was given (it records them).
pub struct Dial {
    pub target: std::net::SocketAddr,
    pub seen: Mutex<Vec<(std::net::IpAddr, u16)>>,
}

impl eri_search::http::Dialer for Dial {
    fn dial<'a>(
        &'a self,
        ip: std::net::IpAddr,
        port: u16,
    ) -> std::pin::Pin<
        Box<dyn std::future::Future<Output = std::io::Result<tokio::net::TcpStream>> + Send + 'a>,
    > {
        self.seen.lock().unwrap().push((ip, port));
        Box::pin(async move { tokio::net::TcpStream::connect(self.target).await })
    }
}

/// name -> answers, one list per lookup (the last one repeats); counts the lookups.
pub struct Table {
    pub answers: Mutex<std::collections::HashMap<String, Vec<Vec<std::net::IpAddr>>>>,
    pub lookups: AtomicUsize,
}

impl eri_search::fetch::Resolver for Table {
    fn resolve<'a>(
        &'a self,
        host: &'a str,
    ) -> std::pin::Pin<
        Box<dyn std::future::Future<Output = std::io::Result<Vec<std::net::IpAddr>>> + Send + 'a>,
    > {
        self.lookups.fetch_add(1, Ordering::SeqCst);
        let mut g = self.answers.lock().unwrap();
        let r = match g.get_mut(host) {
            Some(v) if v.len() > 1 => Ok(v.remove(0)),
            Some(v) => Ok(v[0].clone()),
            None => Err(std::io::Error::other("no such name")),
        };
        Box::pin(async move { r })
    }
}

pub fn table(rows: &[(&str, Vec<Vec<&str>>)]) -> Arc<Table> {
    let mut m = std::collections::HashMap::new();
    for (h, lookups) in rows {
        m.insert(
            h.to_string(),
            lookups
                .iter()
                .map(|l| l.iter().map(|a| a.parse().unwrap()).collect())
                .collect(),
        );
    }
    Arc::new(Table {
        answers: Mutex::new(m),
        lookups: AtomicUsize::new(0),
    })
}

pub async fn gateway_fetch(
    toml: &str,
    env: &[(&str, &str)],
    target: std::net::SocketAddr,
    t: Arc<Table>,
) -> (Gw, Arc<Dial>) {
    use eri_search::fetch::Fetcher;
    let toml = format!(
        "[clients]\nallow_cidrs = [\"127.0.0.0/8\"]\ndefault_rate_per_min = 0\n[server]\ndata_dir = \":memory:\"\n{toml}"
    );
    let cfg = Config::from_toml(&toml, env).unwrap_or_else(|e| panic!("config: {e}"));
    let (clock, now) = Clock::fixed(T0);
    let dial = Arc::new(Dial {
        target,
        seen: Mutex::new(vec![]),
    });
    let fetcher = Fetcher::with(
        cfg.fetch.clone(),
        clock.clone(),
        Client::new().with_dialer(dial.clone()),
        t,
    );
    let app = App::with_fetcher(Engine::new(cfg, clock).expect("engine"), fetcher);
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = l.local_addr().unwrap();
    let a2 = app.clone();
    tokio::spawn(async move {
        let _ =
            eri_search::server::serve(l, a2, std::future::pending(), Duration::from_secs(1)).await;
    });
    (
        Gw {
            addr,
            app,
            now,
            client: Client::new(),
        },
        dial,
    )
}

type PageMap = std::collections::HashMap<String, (u16, Vec<(String, String)>, Vec<u8>)>;

/// A fake web site: path -> (status, headers, body). Records every path asked and every User-Agent and Host seen.
pub struct Site {
    pub addr: std::net::SocketAddr,
    pub pages: Arc<Mutex<PageMap>>,
    pub paths: Arc<Mutex<Vec<String>>>,
    pub heads: Arc<Mutex<Vec<String>>>,
}

impl Site {
    pub fn page(&self, path: &str, status: u16, headers: &[(&str, &str)], body: &str) {
        self.pages.lock().unwrap().insert(
            path.to_string(),
            (
                status,
                headers
                    .iter()
                    .map(|(k, v)| (k.to_string(), v.to_string()))
                    .collect(),
                body.as_bytes().to_vec(),
            ),
        );
    }
    pub fn html(&self, path: &str, body: &str) {
        self.page(
            path,
            200,
            &[("content-type", "text/html; charset=utf-8")],
            body,
        );
    }
    pub fn count(&self, path: &str) -> usize {
        self.paths
            .lock()
            .unwrap()
            .iter()
            .filter(|p| *p == path)
            .count()
    }
}

pub async fn site() -> Site {
    type Pages =
        Arc<Mutex<std::collections::HashMap<String, (u16, Vec<(String, String)>, Vec<u8>)>>>;
    #[derive(Clone)]
    struct S {
        pages: Pages,
        paths: Arc<Mutex<Vec<String>>>,
        heads: Arc<Mutex<Vec<String>>>,
    }
    async fn h(State(s): State<S>, req: Request) -> Response {
        let path = req
            .uri()
            .path_and_query()
            .map(|p| p.to_string())
            .unwrap_or_default();
        s.paths.lock().unwrap().push(path.clone());
        s.heads.lock().unwrap().push(
            req.headers()
                .iter()
                .map(|(k, v)| format!("{}: {}\n", k.as_str(), v.to_str().unwrap_or("")))
                .collect(),
        );
        let page = s.pages.lock().unwrap().get(&path).cloned();
        match page {
            Some((st, hs, body)) => {
                let mut b = Response::builder().status(st);
                for (k, v) in hs {
                    b = b.header(k, v);
                }
                b.body(Body::from(body)).unwrap()
            }
            None => Response::builder()
                .status(404)
                .body(Body::from("not found"))
                .unwrap(),
        }
    }
    let s = S {
        pages: Arc::new(Mutex::new(Default::default())),
        paths: Arc::new(Mutex::new(vec![])),
        heads: Arc::new(Mutex::new(vec![])),
    };
    let app = Router::new().fallback(h).with_state(s.clone());
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = l.local_addr().unwrap();
    tokio::spawn(async move {
        let _ = axum::serve(l, app).await;
    });
    Site {
        addr,
        pages: s.pages,
        paths: s.paths,
        heads: s.heads,
    }
}

pub const ADMIN: &str = "admin-token-for-tests-0123456789";

/// The gateway booted the way main does (file + stored overrides), with the admin API on a second port.
pub struct Adm {
    pub gw: Gw,
    pub admin: std::net::SocketAddr,
    client: Client,
}

pub async fn gateway_admin(toml: &str, env: &[(&str, &str)]) -> Adm {
    use eri_search::fetch::Fetcher;
    use eri_search::liveconfig::Base;
    let toml = format!(
        "[clients]\nallow_cidrs = [\"127.0.0.0/8\"]\ndefault_rate_per_min = 0\n[server]\ndata_dir = \":memory:\"\n{toml}"
    );
    let envmap: std::collections::BTreeMap<String, String> = env
        .iter()
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect();
    let base = Base::new(toml, Arc::new(envmap));
    let (clock, now) = Clock::fixed(T0);
    let engine = Engine::boot(base, clock.clone()).expect("boot");
    let fetcher = Fetcher::new(engine.cfg().fetch.clone(), clock);
    let app = App::with_admin(engine, fetcher, Some(ADMIN));
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = l.local_addr().unwrap();
    let al = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let admin = al.local_addr().unwrap();
    let (a1, a2) = (app.clone(), app.clone());
    tokio::spawn(async move {
        let _ =
            eri_search::server::serve(l, a1, std::future::pending(), Duration::from_secs(1)).await;
    });
    tokio::spawn(async move {
        let _ =
            eri_search::server::serve_admin(al, a2, std::future::pending(), Duration::from_secs(1))
                .await;
    });
    Adm {
        gw: Gw {
            addr,
            app,
            now,
            client: Client::new(),
        },
        admin,
        client: Client::new(),
    }
}

impl Adm {
    pub async fn call(
        &self,
        method: &'static str,
        path: &str,
        body: Option<&str>,
        token: Option<&str>,
    ) -> (u16, Value) {
        let base = Base::parse(&format!("http://{}", self.admin)).unwrap();
        let mut headers = vec![("Content-Type", "application/json".to_string())];
        if let Some(t) = token {
            headers.push(("Authorization", format!("Bearer {t}")));
        }
        let req = HttpReq {
            method,
            path: path.into(),
            headers,
            body: body.map(|b| b.as_bytes().to_vec()),
        };
        let (s, b) = self
            .client
            .send(&base, req, Duration::from_secs(10))
            .await
            .expect("admin reachable");
        (s, serde_json::from_slice(&b).unwrap_or(Value::Null))
    }
    pub async fn get(&self, path: &str) -> (u16, Value) {
        self.call("GET", path, None, Some(ADMIN)).await
    }
    pub async fn put(&self, path: &str, body: &str) -> (u16, Value) {
        self.call("PUT", path, Some(body), Some(ADMIN)).await
    }
    pub async fn post(&self, path: &str, body: &str) -> (u16, Value) {
        self.call("POST", path, Some(body), Some(ADMIN)).await
    }
}
