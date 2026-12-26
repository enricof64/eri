// SPDX-License-Identifier: MPL-2.0
//! A fake document manager over plain TCP: the lists the importer reads (users, correspondents, types, tags, custom fields,
//! documents with pages whose `next` names ANOTHER host), the metadata and the original download of each document. A record of
//! every method and path that arrived: the tests assert that only GET came and count the downloads per document.

use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{BufRead, BufReader, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::{Arc, Mutex};

#[derive(Default)]
pub struct Inner {
    pub token: String,
    pub lists: BTreeMap<String, Vec<Value>>,
    pub docs: Vec<Value>,
    pub files: BTreeMap<i64, Vec<u8>>,
    pub methods: Vec<String>,
    pub paths: Vec<String>,
    pub page_size: usize,
    /// answer every request with the HTML 400 page of a host that is not allowed
    pub html400: bool,
    /// documents whose metadata names another checksum than the bytes
    pub bad_checksum: BTreeSet<i64>,
}

pub struct FakePl {
    pub port: u16,
    pub inner: Arc<Mutex<Inner>>,
}

pub fn md5_hex(d: &[u8]) -> String {
    eri_files_migrate::md5::hex_of(d)
}

impl FakePl {
    pub fn start(token: &str) -> FakePl {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        let inner = Arc::new(Mutex::new(Inner {
            token: token.to_owned(),
            page_size: 2,
            ..Inner::default()
        }));
        let i2 = inner.clone();
        std::thread::spawn(move || {
            for s in l.incoming().flatten() {
                let i3 = i2.clone();
                std::thread::spawn(move || {
                    let _ = serve(s, &i3);
                });
            }
        });
        FakePl { port, inner }
    }

    pub fn url(&self) -> String {
        format!("http://127.0.0.1:{}", self.port)
    }

    pub fn list(&self, path: &str, rows: Vec<Value>) {
        self.inner
            .lock()
            .unwrap()
            .lists
            .insert(path.to_owned(), rows);
    }

    pub fn doc(&self, d: Value, bytes: &[u8]) {
        let id = d["id"].as_i64().unwrap();
        let mut g = self.inner.lock().unwrap();
        g.docs.retain(|x| x["id"] != d["id"]);
        g.docs.push(d);
        g.files.insert(id, bytes.to_vec());
    }

    /// Change a field of a document, as if someone edited it in the document manager.
    pub fn edit(&self, id: i64, key: &str, v: Value) {
        let mut g = self.inner.lock().unwrap();
        for d in g.docs.iter_mut().filter(|d| d["id"] == id) {
            d[key] = v.clone();
        }
    }

    pub fn methods(&self) -> Vec<String> {
        self.inner.lock().unwrap().methods.clone()
    }

    pub fn downloads(&self, id: i64) -> usize {
        let p = format!("/api/documents/{id}/download/");
        self.inner
            .lock()
            .unwrap()
            .paths
            .iter()
            .filter(|x| x.starts_with(&p))
            .count()
    }

    pub fn total_downloads(&self) -> usize {
        self.inner
            .lock()
            .unwrap()
            .paths
            .iter()
            .filter(|x| x.contains("/download/"))
            .count()
    }

    pub fn requests(&self) -> usize {
        self.inner.lock().unwrap().paths.len()
    }
}

fn reply(
    w: &mut TcpStream,
    status: u16,
    ctype: &str,
    body: &[u8],
    extra: &str,
) -> std::io::Result<()> {
    write!(
        w,
        "HTTP/1.1 {status} X\r\nContent-Type: {ctype}\r\nContent-Length: {}\r\nConnection: close\r\n{extra}\r\n",
        body.len()
    )?;
    w.write_all(body)
}

fn page(rows: &[Value], query: &str, size: usize, path: &str, port: u16) -> Value {
    let n: usize = query
        .split('&')
        .find_map(|p| p.strip_prefix("page="))
        .and_then(|v| v.parse().ok())
        .unwrap_or(1);
    let from = (n - 1) * size;
    let slice: Vec<&Value> = rows.iter().skip(from).take(size).collect();
    let next = if from + size < rows.len() {
        // absolute, and naming another host: the importer must keep path and query only
        json!(format!(
            "https://public.example.test:{port}{path}?page_size={size}&page={}",
            n + 1
        ))
    } else {
        Value::Null
    };
    json!({"count": rows.len(), "next": next, "results": slice})
}

fn serve(s: TcpStream, inner: &Arc<Mutex<Inner>>) -> std::io::Result<()> {
    let mut w = s.try_clone()?;
    let mut rd = BufReader::new(s);
    let mut line = String::new();
    rd.read_line(&mut line)?;
    let mut it = line.split_whitespace();
    let (method, target) = (
        it.next().unwrap_or("").to_owned(),
        it.next().unwrap_or("").to_owned(),
    );
    let mut auth = String::new();
    loop {
        let mut h = String::new();
        rd.read_line(&mut h)?;
        if h.trim().is_empty() {
            break;
        }
        if let Some(v) = h.to_ascii_lowercase().strip_prefix("authorization:") {
            auth = v.trim().to_owned();
        }
    }
    let (path, query) = target.split_once('?').unwrap_or((&target, ""));
    let g = {
        let mut g = inner.lock().unwrap();
        g.methods.push(method.clone());
        g.paths.push(target.clone());
        g
    };
    if g.html400 {
        return reply(
            &mut w,
            400,
            "text/html",
            b"<title>Bad Request (400)</title>",
            "",
        );
    }
    if auth != format!("token {}", g.token.to_ascii_lowercase()) {
        return reply(&mut w, 401, "application/json", b"{}", "");
    }
    if method != "GET" {
        return reply(&mut w, 405, "application/json", b"{}", "");
    }
    if path == "/api/documents/" {
        let v = page(&g.docs, query, g.page_size, path, w.local_addr()?.port());
        return reply(
            &mut w,
            200,
            "application/json",
            v.to_string().as_bytes(),
            "",
        );
    }
    if let Some(rows) = g.lists.get(path) {
        let v = page(rows, query, 100, path, 0);
        return reply(
            &mut w,
            200,
            "application/json",
            v.to_string().as_bytes(),
            "",
        );
    }
    let id = path
        .strip_prefix("/api/documents/")
        .and_then(|r| r.split('/').next())
        .and_then(|i| i.parse::<i64>().ok());
    if let (Some(id), Some(bytes)) = (id, id.and_then(|i| g.files.get(&i))) {
        if path.ends_with("/metadata/") {
            let sum = if g.bad_checksum.contains(&id) {
                md5_hex(b"other")
            } else {
                md5_hex(bytes)
            };
            let v = json!({"original_checksum": sum, "original_size": bytes.len()});
            return reply(
                &mut w,
                200,
                "application/json",
                v.to_string().as_bytes(),
                "",
            );
        }
        if path.ends_with("/download/") && query.contains("original=true") {
            return reply(&mut w, 200, "application/octet-stream", bytes, "");
        }
    }
    reply(&mut w, 404, "application/json", b"{}", "")
}
