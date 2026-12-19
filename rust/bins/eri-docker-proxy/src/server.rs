// SPDX-License-Identifier: MPL-2.0
//! The HTTP/1.1 proxy: one request per client connection, policy from `rules`.
//!
//! A port of `docker_proxy/server.py`. Wire handling, kept deliberately strict:
//!
//! - the request head is read once (max 64 KiB, 100 headers, 8 KiB a line, no
//!   control characters); `Content-Length` together with `Transfer-Encoding`,
//!   different lengths or any coding other than `chunked` are rejected (no
//!   request smuggling);
//! - the body is read in full (max DOCKER_PROXY_MAX_BODY), validated, and sent
//!   upstream with an exact `Content-Length`;
//! - upstream gets `Connection: close` and the response is relayed byte for
//!   byte until EOF, then the client connection is closed;
//! - attach is a hijacked stream (`Upgrade: tcp`): after the policy check the
//!   two sockets are spliced in both directions, propagating half-close;
//! - container operations are forwarded to the container's full ID as returned
//!   by the label check, so a name cannot be swapped between check and action;
//! - head, body and the whole request have deadlines (slow clients get 408 and
//!   free their slot); at most DOCKER_PROXY_MAX_CONNECTIONS are served at once.
//!
//! Hand-written on tokio rather than on an HTTP library: the accepted inputs,
//! the answers and the bytes sent upstream must be those of the Python proxy
//! (shared/docker-proxy-golden), and the binary stays small.

use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio::net::UnixStream;
use tokio::sync::Semaphore;

use crate::config::Config;
use crate::py;
use crate::pyjson::{self, Value};
use crate::rules::{self, Fail, Route};

/// The request head limit (and the StreamReader limit of the Python proxy).
pub const MAX_HEAD: usize = 64 * 1024;
const MAX_CHUNKS: usize = 4096;
const MAX_TRAILERS: usize = 32;
const HOP: [&str; 10] = [
    "connection",
    "keep-alive",
    "proxy-connection",
    "transfer-encoding",
    "te",
    "trailer",
    "upgrade",
    "content-length",
    "proxy-authorization",
    "proxy-authenticate",
];

/// Why a request ended without being forwarded.
#[derive(Debug)]
enum Stop {
    /// 400 with this message.
    BadRequest(&'static str),
    /// 408 with this message.
    Timeout(&'static str),
    /// A policy decision (403/400).
    Fail(Fail),
    /// Python would have died on an exception here (EOF in the middle of the
    /// request, a parse error of a daemon answer, …): close without an answer.
    Close(&'static str),
}

impl From<Fail> for Stop {
    fn from(f: Fail) -> Self {
        match f {
            Fail::Crash(what) => Stop::Close(what),
            other => Stop::Fail(other),
        }
    }
}

/// Buffered reader with the semantics of asyncio's StreamReader that matter here.
pub struct Reader<R> {
    inner: R,
    buf: Vec<u8>,
    eof: bool,
}

enum ReadErr {
    /// The separator is past the limit (asyncio LimitOverrunError).
    Overrun,
    /// EOF before the separator / the byte count (asyncio IncompleteReadError).
    Incomplete,
}

impl<R: AsyncRead + Unpin> Reader<R> {
    pub fn new(inner: R) -> Self {
        Self {
            inner,
            buf: Vec::with_capacity(4096),
            eof: false,
        }
    }

    async fn fill(&mut self) -> std::io::Result<()> {
        let mut chunk = [0u8; 16 * 1024];
        let n = self.inner.read(&mut chunk).await?;
        if n == 0 {
            self.eof = true;
        } else {
            self.buf.extend_from_slice(&chunk[..n]);
        }
        Ok(())
    }

    /// `readuntil(sep)` with a limit of [`MAX_HEAD`].
    async fn read_until(&mut self, sep: &[u8]) -> Result<Vec<u8>, ReadErr> {
        let mut from = 0;
        loop {
            if self.buf.len() >= from + sep.len() {
                if let Some(i) = find(&self.buf[from..], sep).map(|i| i + from) {
                    if i > MAX_HEAD {
                        return Err(ReadErr::Overrun);
                    }
                    let out: Vec<u8> = self.buf.drain(..i + sep.len()).collect();
                    return Ok(out);
                }
                from = self.buf.len() + 1 - sep.len();
                if from > MAX_HEAD {
                    return Err(ReadErr::Overrun);
                }
            }
            if self.eof {
                return Err(ReadErr::Incomplete);
            }
            if self.fill().await.is_err() {
                return Err(ReadErr::Incomplete);
            }
        }
    }

    async fn read_exact(&mut self, n: usize) -> Result<Vec<u8>, ReadErr> {
        while self.buf.len() < n {
            if self.eof || self.fill().await.is_err() {
                return Err(ReadErr::Incomplete);
            }
        }
        Ok(self.buf.drain(..n).collect())
    }

    /// Whatever is buffered, else one read (empty = EOF).
    async fn read_some(&mut self) -> std::io::Result<Vec<u8>> {
        if self.buf.is_empty() && !self.eof {
            self.fill().await?;
        }
        Ok(std::mem::take(&mut self.buf))
    }
}

fn find(hay: &[u8], needle: &[u8]) -> Option<usize> {
    hay.windows(needle.len()).position(|w| w == needle)
}

/// The latin-1 text of `bytes` (every byte is one character, like Python's decode).
pub fn latin1(bytes: &[u8]) -> String {
    bytes.iter().map(|&b| char::from(b)).collect()
}

/// The latin-1 bytes of `text`, or `None` for a character above U+00FF
/// (Python's `encode("latin-1")` raises UnicodeEncodeError).
pub fn to_latin1(text: &str) -> Option<Vec<u8>> {
    text.chars()
        .map(|c| u8::try_from(u32::from(c)).ok())
        .collect()
}

type Headers = Vec<(String, String)>;

/// A control character (bare CR/LF included, NUL, DEL) other than TAB: in a
/// header value it would become a second header line towards the daemon.
fn ctl(s: &str) -> bool {
    s.chars()
        .any(|c| ((c as u32) < 0x20 && c != '\t') || c == '\u{7f}')
}

async fn read_head<R: AsyncRead + Unpin>(
    r: &mut Reader<R>,
    cfg: &Config,
) -> Result<(String, String, Headers), Stop> {
    let raw = match r.read_until(b"\r\n\r\n").await {
        Ok(raw) => raw,
        Err(ReadErr::Overrun) => return Err(Stop::BadRequest("request head too large")),
        Err(ReadErr::Incomplete) => return Err(Stop::Close("incomplete request head")),
    };
    if raw.len() > MAX_HEAD {
        return Err(Stop::BadRequest("request head too large"));
    }
    let text = latin1(&raw);
    let mut lines: Vec<&str> = text.split("\r\n").collect();
    lines.truncate(lines.len().saturating_sub(2));
    if lines.len().saturating_sub(1) > cfg.max_headers {
        return Err(Stop::BadRequest("too many headers"));
    }
    if lines
        .iter()
        .any(|l| l.chars().count() > cfg.max_header_line)
    {
        return Err(Stop::BadRequest("header line too long"));
    }
    if lines.iter().any(|l| ctl(l)) {
        return Err(Stop::BadRequest("control character in the request head"));
    }
    let first = lines.first().copied().unwrap_or("");
    let parts: Vec<&str> = first.split(' ').collect();
    if parts.len() != 3 || !(parts[2] == "HTTP/1.1" || parts[2] == "HTTP/1.0") {
        return Err(Stop::BadRequest("bad request line"));
    }
    if !py::method_ok(parts[0]) {
        return Err(Stop::BadRequest("bad method"));
    }
    let mut headers = Vec::with_capacity(lines.len());
    for line in lines.iter().skip(1) {
        let Some((name, value)) = line.split_once(':') else {
            return Err(Stop::BadRequest("bad header line"));
        };
        if name.is_empty() || name != py::strip(name) || name.contains([' ', '\t']) {
            return Err(Stop::BadRequest("bad header line"));
        }
        headers.push((name.to_string(), py::strip(value).to_string()));
    }
    Ok((parts[0].to_string(), parts[1].to_string(), headers))
}

fn header_values<'a>(headers: &'a Headers, name: &str) -> Vec<&'a str> {
    headers
        .iter()
        .filter(|(k, _)| py::lower_eq(k, name))
        .map(|(_, v)| v.as_str())
        .collect()
}

/// Strip ASCII whitespace (bytes.strip()).
fn bstrip(b: &[u8]) -> &[u8] {
    let ws = |c: &u8| matches!(c, b' ' | b'\t' | b'\n' | b'\r' | 0x0b | 0x0c);
    let start = b.iter().position(|c| !ws(c)).unwrap_or(b.len());
    let end = b.iter().rposition(|c| !ws(c)).map_or(start, |e| e + 1);
    &b[start..end]
}

async fn read_body<R: AsyncRead + Unpin>(
    r: &mut Reader<R>,
    headers: &Headers,
    limit: i128,
) -> Result<Vec<u8>, Stop> {
    let incomplete = |e: ReadErr| match e {
        ReadErr::Overrun => Stop::Close("chunk line over the limit"),
        ReadErr::Incomplete => Stop::Close("incomplete request body"),
    };
    let cl = header_values(headers, "content-length");
    let te = header_values(headers, "transfer-encoding");
    if !cl.is_empty() && !te.is_empty() {
        return Err(Stop::BadRequest(
            "both Content-Length and Transfer-Encoding",
        ));
    }
    if !te.is_empty() {
        if te.len() != 1 || !py::lower_eq(te[0], "chunked") {
            return Err(Stop::BadRequest("unsupported transfer coding"));
        }
        let mut body = Vec::new();
        let mut chunks = 0usize;
        loop {
            let line = r.read_until(b"\r\n").await.map_err(incomplete)?;
            let line = &line[..line.len() - 2];
            let size_line = bstrip(line.split(|&b| b == b';').next().unwrap_or(b""));
            if size_line.is_empty()
                || size_line.len() > 8
                || !size_line.iter().all(u8::is_ascii_hexdigit)
            {
                return Err(Stop::BadRequest("bad chunk size"));
            }
            let size = usize::from_str_radix(std::str::from_utf8(size_line).unwrap_or("0"), 16)
                .unwrap_or(0);
            if (body.len() + size) as i128 > limit {
                return Err(Stop::BadRequest("body too large"));
            }
            if size == 0 {
                for _ in 0..=MAX_TRAILERS {
                    if r.read_until(b"\r\n").await.map_err(incomplete)? == b"\r\n" {
                        return Ok(body);
                    }
                }
                return Err(Stop::BadRequest("too many trailers"));
            }
            chunks += 1;
            if chunks > MAX_CHUNKS {
                return Err(Stop::BadRequest("too many chunks"));
            }
            body.extend(r.read_exact(size).await.map_err(incomplete)?);
            if r.read_exact(2).await.map_err(incomplete)? != b"\r\n" {
                return Err(Stop::BadRequest("bad chunk terminator"));
            }
        }
    }
    if !cl.is_empty() {
        if cl.iter().any(|v| *v != cl[0])
            || cl[0].is_empty()
            || !cl[0].bytes().all(|b| b.is_ascii_digit())
        {
            return Err(Stop::BadRequest("bad Content-Length"));
        }
        let n = cl[0]
            .trim_start_matches('0')
            .parse::<u128>()
            .map(|n| n as i128)
            .unwrap_or(if cl[0].bytes().all(|b| b == b'0') {
                0
            } else {
                i128::MAX
            });
        if n > limit {
            return Err(Stop::BadRequest("body too large"));
        }
        return if n == 0 {
            Ok(Vec::new())
        } else {
            r.read_exact(n as usize).await.map_err(incomplete)
        };
    }
    Ok(Vec::new())
}

/// A response written by the proxy itself: `{"message": …}` as `json.dumps` writes it.
pub fn response(status: u16, reason: &str, message: &str) -> Vec<u8> {
    let mut body = String::from("{\"message\": ");
    pyjson::dump_str(message, &mut body);
    body.push('}');
    let mut out = format!(
        "HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        body.len()
    )
    .into_bytes();
    out.extend_from_slice(body.as_bytes());
    out
}

fn upstream_head(
    method: &str,
    target: &str,
    headers: &Headers,
    body: &[u8],
    upgrade: bool,
) -> Option<Vec<u8>> {
    let mut out = vec![format!("{method} {target} HTTP/1.1")];
    for (k, v) in headers {
        if HOP.iter().any(|h| py::lower_eq(k, h)) || py::lower_eq(k, "host") {
            continue;
        }
        out.push(format!("{k}: {v}"));
    }
    out.push("Host: docker".into());
    if upgrade {
        out.push("Connection: Upgrade".into());
        out.push("Upgrade: tcp".into());
    } else {
        out.push("Connection: close".into());
    }
    if !body.is_empty() || method == "POST" || method == "PUT" {
        out.push(format!("Content-Length: {}", body.len()));
    }
    to_latin1(&(out.join("\r\n") + "\r\n\r\n"))
}

/// Python's `str(OSError)`: `[Errno 2] No such file or directory`.
fn os_error_text(e: &std::io::Error) -> String {
    match e.raw_os_error() {
        Some(code) => {
            let text = e.to_string();
            let strerror = text
                .split(" (os error ")
                .next()
                .unwrap_or(&text)
                .to_string();
            format!("[Errno {code}] {strerror}")
        }
        None => e.to_string(),
    }
}

/// A route template for logs: the version prefix and every name, id or image
/// reference replaced by a placeholder.
pub fn log_template(target: &str) -> String {
    let path = target.split('?').next().unwrap_or("");
    let mut segs: Vec<&str> = path.split('/').collect();
    if segs.get(1).is_some_and(|s| {
        s.starts_with('v')
            && s[1..].contains('.')
            && s[1..].chars().all(|c| c.is_ascii_digit() || c == '.')
    }) {
        segs.remove(1);
    }
    let known = [
        "_ping",
        "version",
        "containers",
        "networks",
        "images",
        "create",
        "json",
        "start",
        "attach",
        "wait",
        "kill",
        "resize",
        "logs",
        "exec",
        "build",
        "info",
        "events",
        "volumes",
        "system",
        "swarm",
        "services",
        "secrets",
        "plugins",
        "commit",
        "auth",
        "session",
        "archive",
        "export",
        "update",
        "rename",
        "restart",
        "pause",
        "unpause",
        "prune",
        "push",
        "pull",
        "tag",
        "load",
        "df",
        "connect",
        "disconnect",
        "init",
    ];
    let out: Vec<String> = segs
        .iter()
        .enumerate()
        .map(|(i, s)| {
            if i == 0 || s.is_empty() || known.contains(s) {
                (*s).to_string()
            } else {
                "{x}".to_string()
            }
        })
        .collect();
    eri_obs::clip(&out.join("/"), 80)
}

/// The counters and limits shared by every connection.
pub struct Proxy {
    pub cfg: Config,
    sem: Semaphore,
    pub allowed: AtomicU64,
    pub denied: AtomicU64,
}

impl Proxy {
    pub fn new(cfg: Config) -> Arc<Self> {
        let slots = usize::try_from(cfg.max_connections.max(1)).unwrap_or(64);
        Arc::new(Proxy {
            sem: Semaphore::new(slots),
            cfg,
            allowed: AtomicU64::new(0),
            denied: AtomicU64::new(0),
        })
    }

    fn secs(x: f64) -> Duration {
        Duration::try_from_secs_f64(x.max(0.0)).unwrap_or(Duration::from_secs(3600))
    }

    /// Serve one client connection to its end.
    pub async fn handle<S>(self: Arc<Self>, stream: S)
    where
        S: AsyncRead + AsyncWrite + Unpin + Send + 'static,
    {
        // Waiting for a slot is bounded too: a flood of idle connections must
        // not queue forever behind the ones that hold every slot.
        let permit =
            match tokio::time::timeout(Self::secs(self.cfg.request_timeout), self.sem.acquire())
                .await
            {
                Ok(Ok(p)) => p,
                _ => return, // the stream is dropped: closed without an answer
            };
        let (rd, mut wr) = tokio::io::split(stream);
        let mut reader = Reader::new(rd);
        let result = self.serve(&mut reader, &mut wr).await;
        if let Err(what) = result {
            eri_obs::tracing::error!(what, "request failed, connection closed");
        }
        let _ = wr.shutdown().await;
        drop(permit);
    }

    async fn deny<W: AsyncWrite + Unpin>(
        &self,
        w: &mut W,
        method: &str,
        target: &str,
        status: u16,
        reason: &str,
        code: &str,
    ) {
        self.denied.fetch_add(1, Ordering::Relaxed);
        eri_obs::tracing::warn!(
            method = eri_obs::clip(method, 10),
            route = log_template(target),
            status,
            code,
            "request denied"
        );
        let phrase = match status {
            403 => "Forbidden",
            408 => "Request Timeout",
            _ => "Bad Request",
        };
        let _ = w
            .write_all(&response(
                status,
                phrase,
                &format!("docker-proxy: denied: {reason}"),
            ))
            .await;
        let _ = w.flush().await;
    }

    async fn serve<R, W>(&self, r: &mut Reader<R>, w: &mut W) -> Result<(), &'static str>
    where
        R: AsyncRead + Unpin,
        W: AsyncWrite + Unpin,
    {
        let mut seen = ("-".to_string(), "-".to_string());
        let total = Self::secs(self.cfg.request_timeout);
        let prepared = match tokio::time::timeout(total, self.prepare(r, w, &mut seen)).await {
            Err(_) => Err(Stop::Timeout("request not completed in time")),
            Ok(x) => x,
        };
        let (method, headers, body, rt, target) = match prepared {
            Ok(Some(p)) => p,
            Ok(None) => return Ok(()), // answered already (404)
            Err(Stop::Timeout(m)) => {
                self.deny(w, &seen.0, &seen.1, 408, m, "timeout").await;
                return Ok(());
            }
            Err(Stop::BadRequest(m)) => {
                self.deny(w, &seen.0, &seen.1, 400, m, "bad_request").await;
                return Ok(());
            }
            Err(Stop::Fail(Fail::Denied {
                status,
                reason,
                code,
            })) => {
                self.deny(w, &seen.0, &seen.1, status, &reason, code).await;
                return Ok(());
            }
            Err(Stop::Fail(Fail::Crash(what)) | Stop::Close(what)) => return Err(what),
        };
        self.allowed.fetch_add(1, Ordering::Relaxed);
        if self.cfg.log_allowed {
            eri_obs::tracing::info!(
                method = eri_obs::clip(&method, 10),
                route = rt.template.as_str(),
                "request allowed"
            );
        }
        self.forward(r, w, &method, &target, &headers, &body, &rt)
            .await
    }

    #[allow(clippy::type_complexity)]
    async fn prepare<R, W>(
        &self,
        r: &mut Reader<R>,
        w: &mut W,
        seen: &mut (String, String),
    ) -> Result<Option<(String, Headers, Vec<u8>, Route, String)>, Stop>
    where
        R: AsyncRead + Unpin,
        W: AsyncWrite + Unpin,
    {
        let cfg = &self.cfg;
        let (method, target, headers) =
            match tokio::time::timeout(Self::secs(cfg.head_timeout), read_head(r, cfg)).await {
                Err(_) => return Err(Stop::Timeout("request head not received in time")),
                Ok(x) => x?,
            };
        *seen = (method.clone(), target.clone());
        let rt = rules::route(&method, &target, cfg)?;
        let body = match tokio::time::timeout(
            Self::secs(cfg.body_timeout),
            read_body(r, &headers, cfg.max_body),
        )
        .await
        {
            Err(_) => return Err(Stop::Timeout("request body not received in time")),
            Ok(x) => x?,
        };
        if rt.action == "create" {
            let payload = match pyjson::loads_bytes(if body.is_empty() { b"null" } else { &body }) {
                Ok(v) => v,
                Err(pyjson::Error::Invalid) => {
                    return Err(Stop::Fail(Fail::Denied {
                        status: 400,
                        reason: "create body is not JSON".into(),
                        code: "create_not_json",
                    }));
                }
                Err(pyjson::Error::TooDeep) => return Err(Stop::Close("RecursionError")),
            };
            rules::check_create(&payload, cfg)?;
        }
        let mut forward_target = if rt.query.is_empty() {
            rt.path.clone()
        } else {
            format!("{}?{}", rt.path, rt.query)
        };
        if rt.action == "labelled" {
            let cref = rt.container.clone().unwrap_or_default();
            let (status, info) = self
                .upstream_json(&format!("{}/containers/{cref}/json", rt.prefix))
                .await?;
            if status == 404 {
                let _ = w
                    .write_all(&response(
                        404,
                        "Not Found",
                        &format!("No such container: {cref}"),
                    ))
                    .await;
                let _ = w.flush().await;
                return Ok(None);
            }
            if status != 200
                || !matches!(info, Some(Value::Dict(_)))
                || !rules::labelled(info.as_ref().unwrap_or(&Value::Null), cfg)
            {
                return Err(Stop::Fail(Fail::Denied {
                    status: 403,
                    reason: "container is not managed by this proxy (label missing)".into(),
                    code: "not_labelled",
                }));
            }
            let info = info.unwrap_or(Value::Null);
            let cid = match info.get("Id") {
                Some(Value::Str(id)) if !id.is_empty() && id.chars().all(py::is_alnum) => {
                    id.clone()
                }
                _ => {
                    return Err(Stop::Fail(Fail::Denied {
                        status: 403,
                        reason: "container inspect without an id".into(),
                        code: "no_id",
                    }));
                }
            };
            if rt.suffix == "/start" {
                rules::check_start(&info, cfg)?; // bind sources are still what create validated
            }
            forward_target = format!("{}/containers/{cid}{}", rt.prefix, rt.suffix);
            if !rt.query.is_empty() {
                forward_target = format!("{forward_target}?{}", rt.query);
            }
        }
        Ok(Some((method, headers, body, rt, forward_target)))
    }

    /// A small GET to the daemon (label check): (status, parsed body).
    async fn upstream_json(&self, path: &str) -> Result<(i128, Option<Value>), Stop> {
        let mut s = UnixStream::connect(&self.cfg.upstream)
            .await
            .map_err(|_| Stop::Close("upstream unavailable"))?;
        let req = to_latin1(&format!(
            "GET {path} HTTP/1.1\r\nHost: docker\r\nConnection: close\r\n\r\n"
        ))
        .ok_or(Stop::Close("UnicodeEncodeError"))?;
        s.write_all(&req)
            .await
            .map_err(|_| Stop::Close("upstream write"))?;
        let mut raw = Vec::new();
        s.read_to_end(&mut raw)
            .await
            .map_err(|_| Stop::Close("upstream read"))?;
        let (head, body) = match find(&raw, b"\r\n\r\n") {
            Some(i) => (&raw[..i], &raw[i + 4..]),
            None => (&raw[..], &b""[..]),
        };
        let mut words = head.splitn(3, |&b| b == b' ');
        words.next();
        let status_word = words.next().ok_or(Stop::Close("IndexError"))?;
        let status = std::str::from_utf8(status_word)
            .ok()
            .filter(|s| s.is_ascii())
            .and_then(py::int)
            .ok_or(Stop::Close("ValueError"))?;
        let body = if latin1(head)
            .to_ascii_lowercase()
            .contains("transfer-encoding: chunked")
        {
            dechunk(body)?
        } else {
            body.to_vec()
        };
        let parsed = match pyjson::loads_bytes(if body.is_empty() { b"null" } else { &body }) {
            Ok(v) => Some(v),
            Err(pyjson::Error::Invalid) => None,
            Err(pyjson::Error::TooDeep) => return Err(Stop::Close("RecursionError")),
        };
        Ok((status, parsed))
    }

    #[allow(clippy::too_many_arguments)]
    async fn forward<R, W>(
        &self,
        r: &mut Reader<R>,
        w: &mut W,
        method: &str,
        target: &str,
        headers: &Headers,
        body: &[u8],
        rt: &Route,
    ) -> Result<(), &'static str>
    where
        R: AsyncRead + Unpin,
        W: AsyncWrite + Unpin,
    {
        let up = match UnixStream::connect(&self.cfg.upstream).await {
            Ok(s) => s,
            Err(e) => {
                let msg = format!("docker-proxy: upstream unavailable: {}", os_error_text(&e));
                let _ = w.write_all(&response(502, "Bad Gateway", &msg)).await;
                let _ = w.flush().await;
                return Ok(());
            }
        };
        let mut head =
            upstream_head(method, target, headers, body, rt.upgrade).ok_or("UnicodeEncodeError")?;
        head.extend_from_slice(body);
        let (mut ur, mut uw) = up.into_split();
        if uw.write_all(&head).await.is_err() {
            return Err("upstream write");
        }
        if !rt.upgrade {
            pipe(&mut ur, w).await;
            return Ok(());
        }
        // The daemon ends the stream when the container exits; stdin is copied
        // the other way until the client half-closes, which is passed on.
        let down = async {
            loop {
                match r.read_some().await {
                    Ok(chunk) if chunk.is_empty() => {
                        let _ = uw.shutdown().await;
                        break;
                    }
                    Ok(chunk) => {
                        if uw.write_all(&chunk).await.is_err() {
                            break;
                        }
                    }
                    Err(_) => break,
                }
            }
            std::future::pending::<()>().await
        };
        tokio::select! {
            () = pipe(&mut ur, w) => {}
            () = down => {}
        }
        Ok(())
    }
}

/// Copy `src` to `dst` until EOF or an error.
async fn pipe<R: AsyncRead + Unpin, W: AsyncWrite + Unpin>(src: &mut R, dst: &mut W) {
    let mut buf = vec![0u8; 64 * 1024];
    loop {
        match src.read(&mut buf).await {
            Ok(0) | Err(_) => return,
            Ok(n) => {
                if dst.write_all(&buf[..n]).await.is_err() || dst.flush().await.is_err() {
                    return;
                }
            }
        }
    }
}

/// The loose de-chunking of a daemon answer (`_dechunk` in server.py).
fn dechunk(mut data: &[u8]) -> Result<Vec<u8>, Stop> {
    let mut out = Vec::new();
    while !data.is_empty() {
        let (line, rest) = match find(data, b"\r\n") {
            Some(i) => (&data[..i], &data[i + 2..]),
            None => (data, &b""[..]),
        };
        let size_text = line.split(|&b| b == b';').next().unwrap_or(b"");
        let size_text = if size_text.is_empty() {
            &b"0"[..]
        } else {
            size_text
        };
        let size = std::str::from_utf8(bstrip(size_text))
            .ok()
            .filter(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_hexdigit()))
            .and_then(|s| usize::from_str_radix(s, 16).ok())
            .ok_or(Stop::Close("ValueError"))?;
        if size == 0 {
            break;
        }
        out.extend_from_slice(&rest[..size.min(rest.len())]);
        data = rest.get(size + 2..).unwrap_or(&[]);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn responses_like_json_dumps() {
        let r = response(
            403,
            "Forbidden",
            "docker-proxy: denied: endpoint not allowed: G\u{c9}T /x",
        );
        let text = String::from_utf8(r).unwrap();
        assert!(text.ends_with("\r\n\r\n{\"message\": \"docker-proxy: denied: endpoint not allowed: G\\u00c9T /x\"}"), "{text}");
        assert!(text.contains("Content-Length: 70\r\n"), "{text}");
    }

    #[test]
    fn os_errors_like_python() {
        let e = std::io::Error::from_raw_os_error(2);
        assert_eq!(os_error_text(&e), "[Errno 2] No such file or directory");
    }

    #[test]
    fn templates_hide_names() {
        assert_eq!(
            log_template("/v1.47/containers/postgres/kill?signal=KILL"),
            "/containers/{x}/kill"
        );
        assert_eq!(
            log_template("/v1.47/images/registry.example/x:1/json"),
            "/images/{x}/{x}/json"
        );
        assert_eq!(log_template("/_ping"), "/_ping");
    }

    #[test]
    fn dechunk_is_loose() {
        assert_eq!(
            dechunk(b"3\r\nabc\r\n0\r\n\r\n").ok(),
            Some(b"abc".to_vec())
        );
        assert!(dechunk(b"zz\r\n").is_err());
    }
}
