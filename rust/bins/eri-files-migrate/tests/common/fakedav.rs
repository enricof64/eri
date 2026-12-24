// SPDX-License-Identifier: MPL-2.0
//! A fake WebDAV server over plain TCP for the tests: an in-memory tree under a base path, PROPFIND (depth 1, chunked answer),
//! GET with `Range` and `If-Range`, HEAD, Basic authentication, and a record of every method that arrived. Every write verb is
//! answered 405 (and recorded: the tests assert that none ever came).

use std::collections::BTreeMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::{Arc, Mutex};

#[derive(Clone)]
pub enum Node {
    Dir,
    File {
        data: Vec<u8>,
        mtime: i64,
        etag: String,
    },
    /// listed with no length and no collection mark: what a link looks like
    Link,
}

#[derive(Default)]
pub struct Inner {
    /// path under the base, `/a/b`, no trailing slash; the root is `""`
    pub nodes: BTreeMap<String, Node>,
    pub methods: Vec<String>,
    pub ranges: Vec<String>,
    /// the expected `Authorization` header
    pub auth: Option<String>,
    /// the first GET of these paths sends half the body and closes the connection
    pub cut_once: Vec<String>,
    /// after the first complete GET of these paths the file is replaced (as if someone saved it meanwhile)
    pub mutate_after_get: BTreeMap<String, Vec<u8>>,
    pub gets: usize,
}

pub struct FakeDav {
    pub base: String,
    pub port: u16,
    pub inner: Arc<Mutex<Inner>>,
}

pub fn http_date(secs: i64) -> String {
    chrono::DateTime::from_timestamp(secs, 0)
        .unwrap()
        .format("%a, %d %b %Y %H:%M:%S GMT")
        .to_string()
}

fn enc(s: &str) -> String {
    let mut o = String::new();
    for b in s.bytes() {
        if b.is_ascii_alphanumeric() || b"-._~/".contains(&b) {
            o.push(b as char);
        } else {
            o.push_str(&format!("%{b:02X}"));
        }
    }
    o
}

fn xml(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;")
}

impl FakeDav {
    pub fn start(base: &str) -> FakeDav {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        let inner = Arc::new(Mutex::new(Inner::default()));
        inner.lock().unwrap().nodes.insert(String::new(), Node::Dir);
        let (i2, b2) = (inner.clone(), base.to_owned());
        std::thread::spawn(move || {
            for s in l.incoming().flatten() {
                let (i3, b3) = (i2.clone(), b2.clone());
                std::thread::spawn(move || {
                    let _ = serve(s, &i3, &b3);
                });
            }
        });
        FakeDav {
            base: base.to_owned(),
            port,
            inner,
        }
    }

    pub fn url(&self) -> String {
        format!("http://127.0.0.1:{}{}", self.port, self.base)
    }

    pub fn dir(&self, path: &str) {
        let mut g = self.inner.lock().unwrap();
        let mut acc = String::new();
        for c in path.split('/').filter(|c| !c.is_empty()) {
            acc.push('/');
            acc.push_str(c);
            g.nodes.entry(acc.clone()).or_insert(Node::Dir);
        }
    }

    pub fn file(&self, path: &str, data: &[u8], mtime: i64) {
        if let Some((parent, _)) = path.rsplit_once('/') {
            self.dir(parent);
        }
        let etag = format!("\"{}-{}\"", data.len(), mtime);
        self.inner.lock().unwrap().nodes.insert(
            path.to_owned(),
            Node::File {
                data: data.to_vec(),
                mtime,
                etag,
            },
        );
    }

    pub fn link(&self, path: &str) {
        if let Some((parent, _)) = path.rsplit_once('/') {
            self.dir(parent);
        }
        self.inner
            .lock()
            .unwrap()
            .nodes
            .insert(path.to_owned(), Node::Link);
    }

    pub fn methods(&self) -> Vec<String> {
        self.inner.lock().unwrap().methods.clone()
    }
}

fn serve(s: TcpStream, inner: &Arc<Mutex<Inner>>, base: &str) -> std::io::Result<()> {
    let mut w = s.try_clone()?;
    let mut r = BufReader::new(s);
    let mut line = String::new();
    r.read_line(&mut line)?;
    let mut it = line.split_whitespace();
    let (method, target) = (
        it.next().unwrap_or("").to_owned(),
        it.next().unwrap_or("").to_owned(),
    );
    let mut headers: Vec<(String, String)> = Vec::new();
    loop {
        line.clear();
        r.read_line(&mut line)?;
        let l = line.trim_end();
        if l.is_empty() {
            break;
        }
        if let Some((k, v)) = l.split_once(':') {
            headers.push((k.trim().to_ascii_lowercase(), v.trim().to_owned()));
        }
    }
    let h = |k: &str| headers.iter().find(|(n, _)| n == k).map(|(_, v)| v.clone());
    if let Some(n) = h("content-length").and_then(|v| v.parse::<u64>().ok()) {
        std::io::copy(&mut (&mut r).take(n), &mut std::io::sink())?;
    }
    let mut g = inner.lock().unwrap();
    g.methods.push(method.clone());
    if let Some(a) = &g.auth
        && h("authorization").as_deref() != Some(a.as_str())
    {
        return w.write_all(
            b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        );
    }
    if !["PROPFIND", "GET", "HEAD"].contains(&method.as_str()) {
        return w.write_all(
            b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        );
    }
    let path = target.split('?').next().unwrap_or("");
    let dec = percent_decode(path);
    let Some(rel) = dec.strip_prefix(base) else {
        return w.write_all(
            b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        );
    };
    let key = rel.trim_end_matches('/').to_owned();
    let Some(node) = g.nodes.get(&key).cloned() else {
        return w.write_all(
            b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        );
    };
    match (method.as_str(), node) {
        ("PROPFIND", Node::Dir) => {
            let mut out = String::from(r#"<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">"#);
            let prefix = format!("{key}/");
            let kids: Vec<(String, Node)> = g
                .nodes
                .iter()
                .filter(|(p, _)| {
                    !p.is_empty() && p.starts_with(&prefix) && !p[prefix.len()..].contains('/')
                })
                .map(|(p, n)| (p.clone(), n.clone()))
                .collect();
            let item = |p: &str, n: &Node| -> String {
                let href = format!("{base}{}", enc(p));
                match n {
                    Node::Dir => format!(
                        "<d:response><d:href>{}/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>",
                        xml(&href)
                    ),
                    Node::File { data, mtime, etag } => format!(
                        "<d:response><d:href>{}</d:href><d:propstat><d:prop><d:resourcetype/><d:getcontentlength>{}</d:getcontentlength><d:getlastmodified>{}</d:getlastmodified><d:getetag>{}</d:getetag></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>",
                        xml(&href),
                        data.len(),
                        http_date(*mtime),
                        xml(etag)
                    ),
                    Node::Link => format!(
                        "<d:response><d:href>{}</d:href><d:propstat><d:prop><d:resourcetype/></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>",
                        xml(&href)
                    ),
                }
            };
            out.push_str(&item(&key, &Node::Dir));
            for (p, n) in &kids {
                out.push_str(&item(p, n));
            }
            out.push_str("</d:multistatus>");
            // chunked, in two pieces
            let (a, b) = out.split_at(out.len() / 2);
            write!(
                w,
                "HTTP/1.1 207 Multi-Status\r\nContent-Type: application/xml\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n{:x}\r\n{a}\r\n{:x}\r\n{b}\r\n0\r\n\r\n",
                a.len(),
                b.len()
            )
        }
        ("HEAD", Node::File { data, mtime, etag }) => write!(
            w,
            "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nLast-Modified: {}\r\nETag: {etag}\r\nConnection: close\r\n\r\n",
            data.len(),
            http_date(mtime)
        ),
        ("GET", Node::File { data, mtime, etag }) => {
            g.gets += 1;
            let range = h("range");
            let ok_if = h("if-range").is_none_or(|v| v == etag);
            let start = range
                .as_deref()
                .and_then(|r| r.strip_prefix("bytes="))
                .and_then(|r| r.strip_suffix('-'))
                .and_then(|n| n.parse::<usize>().ok())
                .filter(|_| ok_if);
            if let Some(r) = &range {
                g.ranges.push(r.clone());
            }
            let cut = g.cut_once.iter().position(|p| *p == key);
            let mutate = g.mutate_after_get.remove(&key);
            if cut.is_some() {
                g.cut_once.remove(cut.unwrap_or(0));
            }
            drop(g);
            let (status, body, extra) = match start {
                Some(s) if s <= data.len() => (
                    "206 Partial Content",
                    &data[s..],
                    format!(
                        "Content-Range: bytes {s}-{}/{}\r\n",
                        data.len() - 1,
                        data.len()
                    ),
                ),
                _ => ("200 OK", &data[..], String::new()),
            };
            write!(
                w,
                "HTTP/1.1 {status}\r\nContent-Length: {}\r\nLast-Modified: {}\r\nETag: {etag}\r\n{extra}Connection: close\r\n\r\n",
                body.len(),
                http_date(mtime)
            )?;
            if cut.is_some() {
                w.write_all(&body[..body.len() / 2])?;
                return w.flush();
            }
            w.write_all(body)?;
            w.flush()?;
            if let Some(new) = mutate {
                let mut g = inner.lock().unwrap();
                let m = mtime + 100;
                let tag = format!("\"{}-{}\"", new.len(), m);
                g.nodes.insert(
                    key,
                    Node::File {
                        data: new,
                        mtime: m,
                        etag: tag,
                    },
                );
            }
            Ok(())
        }
        _ => w.write_all(
            b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        ),
    }
}

fn percent_decode(s: &str) -> String {
    let b = s.as_bytes();
    let mut o = Vec::new();
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%'
            && i + 3 <= b.len()
            && let Ok(v) = u8::from_str_radix(&s[i + 1..i + 3], 16)
        {
            o.push(v);
            i += 3;
            continue;
        }
        o.push(b[i]);
        i += 1;
    }
    String::from_utf8_lossy(&o).into_owned()
}
