// SPDX-License-Identifier: MPL-2.0
//! The real HTTP client of the Rust senders: a small HTTP/1.1 client over the same [`Connector`] as the SMTP sender (rustls with
//! `ring`, or a plain stream for a loopback test). It implements [`Http`] (Gmail: paths below a fixed base URL) and [`JmapHttp`]
//! (JMAP: full URLs from the session resource).
//!
//! Deliberately narrow: one request per connection (`Connection: close`), no redirect is ever followed, no cookie, no proxy, a
//! response body cap, a connect timeout and an overall timeout. A failure BEFORE the request bytes are written is
//! [`HttpFail::Connect`] (nothing reached the server); anything after is [`HttpFail::Lost`] (the server may have acted: the
//! sender turns it into `unknown`). The bearer is sent only in the `Authorization` header and appears in no error or log line.
use crate::gmail::{Http, HttpFail, HttpResponse};
use crate::jmap::JmapHttp;
use crate::sender::BoxFut;
use crate::smtp::{Connector, Stream};
use serde_json::Value;
use std::sync::Arc;
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

/// A response larger than this is `Lost` (a JMAP session or a Gmail answer is a few KB).
const MAX_BODY: usize = 8 * 1024 * 1024;
const MAX_HEAD: usize = 64 * 1024;

pub struct HttpClient {
    conn: Arc<dyn Connector>,
    /// Gmail: the base URL the relative paths of [`Http`] are appended to (e.g. `https://host/gmail/v1/users/me`).
    base: String,
    /// `http://` is refused unless this is set (a loopback test): a bearer never travels in clear by default.
    allow_plain: bool,
    connect_timeout: Duration,
    total_timeout: Duration,
}

struct Url<'a> {
    tls: bool,
    host: &'a str,
    port: u16,
    path: &'a str,
}

fn parse(u: &str) -> Option<Url<'_>> {
    let (tls, rest) = if let Some(r) = u.strip_prefix("https://") {
        (true, r)
    } else {
        (false, u.strip_prefix("http://")?)
    };
    let (auth, path) = match rest.find('/') {
        Some(i) => (&rest[..i], &rest[i..]),
        None => (rest, "/"),
    };
    if auth.is_empty() || auth.contains('@') || path.contains(['\r', '\n', ' ']) {
        return None;
    }
    let (host, port) = match auth.rsplit_once(':') {
        Some((h, p)) if !h.ends_with(']') || h.starts_with('[') => {
            (h.trim_matches(['[', ']']), p.parse().ok()?)
        }
        _ => (auth, if tls { 443 } else { 80 }),
    };
    Some(Url {
        tls,
        host,
        port,
        path,
    })
}

impl HttpClient {
    pub fn new(conn: Arc<dyn Connector>, base: &str) -> Self {
        HttpClient {
            conn,
            base: base.trim_end_matches('/').to_string(),
            allow_plain: false,
            connect_timeout: Duration::from_secs(10),
            total_timeout: Duration::from_secs(60),
        }
    }

    /// Allow `http://` (a loopback test or a server on a private link). Off by default.
    pub fn allow_plain(mut self) -> Self {
        self.allow_plain = true;
        self
    }

    pub fn timeouts(mut self, connect: Duration, total: Duration) -> Self {
        self.connect_timeout = connect;
        self.total_timeout = total;
        self
    }

    async fn request(
        &self,
        method: &str,
        url: &str,
        bearer: &str,
        content_type: &str,
        body: &[u8],
    ) -> Result<HttpResponse, HttpFail> {
        let u = parse(url).ok_or(HttpFail::Connect)?;
        if !u.tls && !self.allow_plain {
            return Err(HttpFail::Connect);
        }
        if bearer.contains(['\r', '\n']) || content_type.contains(['\r', '\n']) {
            return Err(HttpFail::Connect);
        }
        let mut s: Box<dyn Stream> = tokio::time::timeout(
            self.connect_timeout,
            self.conn.connect(u.host, u.port, u.tls),
        )
        .await
        .map_err(|_| HttpFail::Connect)?
        .map_err(|_| HttpFail::Connect)?;
        let default_port = if u.tls { 443 } else { 80 };
        let host = if u.port == default_port {
            u.host.to_string()
        } else {
            format!("{}:{}", u.host, u.port) // HTTP/1.1: the port belongs in Host when it is not the scheme's default
        };
        let mut head = format!(
            "{method} {} HTTP/1.1\r\nHost: {host}\r\nAccept: application/json\r\nConnection: close\r\nAuthorization: Bearer {bearer}\r\nUser-Agent: eri-mail\r\n",
            u.path
        );
        if method == "POST" {
            head += &format!(
                "Content-Type: {content_type}\r\nContent-Length: {}\r\n",
                body.len()
            );
        }
        head += "\r\n";
        // from the first byte written the server may have acted
        let io = async {
            s.write_all(head.as_bytes()).await?;
            s.write_all(body).await?;
            s.flush().await?;
            let mut raw = Vec::new();
            let mut limited = (&mut s).take((MAX_HEAD + MAX_BODY + 1) as u64);
            limited.read_to_end(&mut raw).await?;
            Ok::<_, std::io::Error>(raw)
        };
        let raw = tokio::time::timeout(self.total_timeout, io)
            .await
            .map_err(|_| HttpFail::Lost)?
            .map_err(|_| HttpFail::Lost)?;
        parse_response(&raw).ok_or(HttpFail::Lost)
    }
}

fn find(h: &[u8], pat: &[u8]) -> Option<usize> {
    h.windows(pat.len()).position(|w| w == pat)
}

fn dechunk(mut b: &[u8]) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    loop {
        let i = find(b, b"\r\n")?;
        let size = usize::from_str_radix(
            std::str::from_utf8(&b[..i]).ok()?.split(';').next()?.trim(),
            16,
        )
        .ok()?;
        b = &b[i + 2..];
        if size == 0 {
            return Some(out);
        }
        if b.len() < size + 2 || out.len() + size > MAX_BODY {
            return None;
        }
        out.extend_from_slice(&b[..size]);
        if &b[size..size + 2] != b"\r\n" {
            return None; // a chunk not closed by CRLF: the stream is damaged
        }
        b = &b[size + 2..];
    }
}

/// Status, `Retry-After`, the JSON body (anything else is `Null`) and Google's machine reason when the body carries one.
fn parse_response(raw: &[u8]) -> Option<HttpResponse> {
    let end = find(raw, b"\r\n\r\n")?;
    if end > MAX_HEAD {
        return None;
    }
    let head = std::str::from_utf8(&raw[..end]).ok()?;
    let mut lines = head.split("\r\n");
    let status: u16 = lines.next()?.split(' ').nth(1)?.parse().ok()?;
    let (mut retry, mut chunked, mut len) = (None, false, None);
    for l in lines {
        let (k, v) = l.split_once(':')?;
        let (k, v) = (k.trim().to_ascii_lowercase(), v.trim());
        match k.as_str() {
            "retry-after" => retry = v.parse::<u64>().ok(),
            "transfer-encoding" => chunked = v.to_ascii_lowercase().contains("chunked"),
            "content-length" => len = v.parse::<usize>().ok(),
            _ => {}
        }
    }
    let rest = &raw[end + 4..];
    let body: Vec<u8> = if chunked {
        dechunk(rest)?
    } else if let Some(n) = len {
        if rest.len() < n || n > MAX_BODY {
            return None; // a truncated body: the connection died mid-answer
        }
        rest[..n].to_vec()
    } else {
        if rest.len() > MAX_BODY {
            return None;
        }
        rest.to_vec()
    };
    let body: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
    let reason = body
        .pointer("/error/errors/0/reason")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    Some(HttpResponse {
        status,
        retry_after_s: retry,
        reason,
        body,
    })
}

impl Http for HttpClient {
    fn post_json<'a>(
        &'a self,
        path: &'a str,
        bearer: &'a str,
        body: String,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>> {
        Box::pin(async move {
            let url = format!("{}{path}", self.base);
            self.request("POST", &url, bearer, "application/json", body.as_bytes())
                .await
        })
    }
    fn get<'a>(
        &'a self,
        path_and_query: &'a str,
        bearer: &'a str,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>> {
        Box::pin(async move {
            let url = format!("{}{path_and_query}", self.base);
            self.request("GET", &url, bearer, "", b"").await
        })
    }
}

impl JmapHttp for HttpClient {
    fn get_json<'a>(
        &'a self,
        url: &'a str,
        bearer: &'a str,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>> {
        Box::pin(async move { self.request("GET", url, bearer, "", b"").await })
    }
    fn post_json<'a>(
        &'a self,
        url: &'a str,
        bearer: &'a str,
        body: String,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>> {
        Box::pin(async move {
            self.request("POST", url, bearer, "application/json", body.as_bytes())
                .await
        })
    }
    fn post_blob<'a>(
        &'a self,
        url: &'a str,
        bearer: &'a str,
        content_type: &'a str,
        body: Vec<u8>,
    ) -> BoxFut<'a, Result<HttpResponse, HttpFail>> {
        Box::pin(async move { self.request("POST", url, bearer, content_type, &body).await })
    }
}
