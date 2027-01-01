// SPDX-License-Identifier: MPL-2.0
//! The `/v1/files` API of eri-files-server over HTTP/1.1, `Connection: close`, blocking sockets (no async runtime in the sync
//! engine). `https://` goes through rustls (the `ring` provider) with the Mozilla roots built in and, for a server behind a private
//! certificate authority, extra roots from a PEM file (`HttpTransport::with_ca_pem`). The name in the certificate is always checked.

use eri_sync_core::transport::{Changes, Head, OpAnswer, Page, PutBase, TErr, TResult, Transport};
use eri_sync_core::types::{Hash, RItem, Rid};
use percent_encoding::{NON_ALPHANUMERIC, utf8_percent_encode};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

/// Files at least this big go through the resumable `/uploads` route (8 MiB): a cut transfer continues from the
/// byte the server holds instead of restarting. Smaller ones are one `PUT /content`.
pub const RESUME_THRESHOLD: u64 = 8 << 20;
/// Bytes per `PATCH` (4 MiB): the most a cut connection can cost to send again.
pub const RESUME_CHUNK: u64 = 4 << 20;

/// An upload session the server holds for one operation id: the bytes it already has are not sent again.
#[derive(Clone, Debug, serde::Serialize, serde::Deserialize, PartialEq, Eq)]
struct UpSession {
    id: String,
    path: String,
    hash: String,
    size: u64,
}

pub struct HttpTransport {
    host: String,
    port: u16,
    /// `Some` for `https://`.
    tls: Option<Arc<rustls::ClientConfig>>,
    space: String,
    token: String,
    pub timeout: Duration,
    /// `put` of at least this many bytes is resumable (`u64::MAX`: never).
    pub resume_threshold: u64,
    pub resume_chunk: u64,
    /// Where sessions survive a restart of the client (`<dir>/<operation id>.json`); `None`: in memory only.
    pub resume_dir: Option<PathBuf>,
    sessions: HashMap<String, UpSession>,
}

struct Resp {
    status: u16,
    headers: Vec<(String, String)>,
    reader: BufReader<Box<dyn Read>>,
}

/// The TCP stream, or the TCP stream under TLS: what a request is written to and its answer read from.
trait Wire: Read + Write {}
impl<T: Read + Write> Wire for T {}

impl Resp {
    fn header(&self, k: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(h, _)| h.eq_ignore_ascii_case(k))
            .map(|(_, v)| v.as_str())
    }
    /// The body as a stream that says when it was cut: by `Content-Length` or chunked framing, and nothing else. A body
    /// with neither would end "at the end of the connection", which a cut connection cannot be told apart from: refused.
    fn stream(self) -> std::io::Result<BodyReader> {
        let chunked = match self.header("transfer-encoding") {
            None => false,
            Some(v) if v.eq_ignore_ascii_case("chunked") => true,
            Some(_) => return Err(bad("unsupported Transfer-Encoding")),
        };
        let len = match self.header("content-length") {
            Some(v) if !chunked => Some(
                v.parse::<u64>()
                    .map_err(|_| bad("unreadable Content-Length"))?,
            ),
            _ => None,
        };
        let state = if chunked {
            Framing::Chunked {
                left: 0,
                done: false,
            }
        } else if let Some(n) = len {
            Framing::Length(n)
        } else if matches!(self.status, 100..=199 | 204 | 304) {
            Framing::Length(0)
        } else {
            return Err(bad("the answer has no Content-Length and is not chunked"));
        };
        Ok(BodyReader {
            r: self.reader,
            state,
        })
    }
    fn body(self) -> std::io::Result<Vec<u8>> {
        let mut b = Vec::new();
        self.stream()?.read_to_end(&mut b)?;
        Ok(b)
    }
}

fn bad(m: &str) -> std::io::Error {
    std::io::Error::new(std::io::ErrorKind::InvalidData, m.to_owned())
}

enum Framing {
    Length(u64),
    /// `left`: bytes still to come of the current chunk; `done`: the last chunk and its trailer were read.
    Chunked {
        left: u64,
        done: bool,
    },
}

/// The body of an answer: ends exactly where the framing says, and a connection that ends before that is an
/// `UnexpectedEof` error, never a shorter body.
struct BodyReader {
    r: BufReader<Box<dyn Read>>,
    state: Framing,
}

impl BodyReader {
    fn eof() -> std::io::Error {
        std::io::ErrorKind::UnexpectedEof.into()
    }
    fn line(&mut self) -> std::io::Result<String> {
        let mut l = String::new();
        // a chunk header or trailer line is short; a server sending megabytes of it is not speaking HTTP
        if (&mut self.r).take(8192).read_line(&mut l)? == 0 || !l.ends_with('\n') {
            return Err(Self::eof());
        }
        Ok(l.trim_end().to_owned())
    }
}

impl Read for BodyReader {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        if buf.is_empty() {
            return Ok(0);
        }
        match self.state {
            Framing::Length(0) => Ok(0),
            Framing::Length(n) => {
                let want = buf.len().min(usize::try_from(n).unwrap_or(usize::MAX));
                let got = self.r.read(&mut buf[..want])?;
                if got == 0 {
                    return Err(Self::eof());
                }
                self.state = Framing::Length(n - got as u64);
                Ok(got)
            }
            Framing::Chunked { done: true, .. } => Ok(0),
            Framing::Chunked { left: 0, .. } => {
                let l = self.line()?;
                let size = l.split(';').next().unwrap_or("").trim();
                let size =
                    u64::from_str_radix(size, 16).map_err(|_| bad("unreadable chunk size"))?;
                if size == 0 {
                    // trailer lines, up to the empty one
                    while !self.line()?.is_empty() {}
                    self.state = Framing::Chunked {
                        left: 0,
                        done: true,
                    };
                    return Ok(0);
                }
                self.state = Framing::Chunked {
                    left: size,
                    done: false,
                };
                self.read(buf)
            }
            Framing::Chunked { left, .. } => {
                let want = buf.len().min(usize::try_from(left).unwrap_or(usize::MAX));
                let got = self.r.read(&mut buf[..want])?;
                if got == 0 {
                    return Err(Self::eof());
                }
                let left = left - got as u64;
                if left == 0 && !self.line()?.is_empty() {
                    return Err(bad("chunk not followed by CRLF"));
                }
                self.state = Framing::Chunked { left, done: false };
                Ok(got)
            }
        }
    }
}

/// The reading side of a [`Wire`] (the request is written; from here on only the answer is read).
struct ReadHalf(Box<dyn Wire>);
impl Read for ReadHalf {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        self.0.read(buf)
    }
}

/// The client configuration: the Mozilla roots plus the certificates of [`pem`] (a private authority).
fn tls_config(pem: &[u8]) -> Result<Arc<rustls::ClientConfig>, String> {
    let mut roots =
        rustls::RootCertStore::from_iter(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    if !pem.is_empty() {
        use rustls::pki_types::{CertificateDer, pem::PemObject};
        let mut n = 0;
        for c in CertificateDer::pem_slice_iter(pem) {
            roots
                .add(c.map_err(|e| format!("unreadable certificate: {e}"))?)
                .map_err(|e| format!("unusable certificate: {e}"))?;
            n += 1;
        }
        if n == 0 {
            return Err("no certificate in the CA file".into());
        }
    }
    // deprecated only for "no post-quantum key exchange": the sync client needs none, and `ring` is the provider this workspace allows
    #[allow(deprecated)]
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let cfg = rustls::ClientConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .map_err(|e| e.to_string())?
        .with_root_certificates(roots)
        .with_no_client_auth();
    Ok(Arc::new(cfg))
}

/// Every transport failure is a `TErr::Net` (retry later, never a verdict on the data) whose text starts with its class:
/// `tls:` (certificate, handshake), `server:` (429/5xx), `bad_answer:` (an answer that cannot be read) or `net:` (the rest).
/// 401/403 are `TErr::Forbidden` (class `auth`). See [`error_class`].
fn classed(class: &str, e: impl std::fmt::Display) -> TErr {
    TErr::Net(format!("{class}: {e}"))
}

fn net(e: impl std::fmt::Display) -> TErr {
    classed("net", e)
}

/// A failed read or write: a rustls error inside it is `tls`, a body that cannot be framed is `bad_answer`, the rest `net`.
fn io_err(e: std::io::Error) -> TErr {
    if e.get_ref().is_some_and(|i| i.is::<rustls::Error>()) {
        classed("tls", e)
    } else if e.kind() == std::io::ErrorKind::InvalidData {
        classed("bad_answer", e)
    } else {
        net(e)
    }
}

/// The answer was received but is not what the API sends (unreadable, truncated, fields missing): never "deleted".
fn unreadable(what: &str) -> TErr {
    classed("bad_answer", what)
}

/// What a UI can tell apart: `auth` (401/403, the device is refused), `tls`, `server` (429/5xx), `bad_answer`, `net`;
/// `other` for the rest.
pub fn error_class(e: &TErr) -> &'static str {
    match e {
        TErr::Forbidden => "auth",
        TErr::Net(m) => ["tls", "server", "bad_answer"]
            .into_iter()
            .find(|c| m.strip_prefix(c).is_some_and(|r| r.starts_with(':')))
            .unwrap_or("net"),
        _ => "other",
    }
}

/// `localhost`, `127.0.0.0/8` or `::1` (with or without brackets).
pub fn is_loopback_host(host: &str) -> bool {
    let h = host.trim_start_matches('[').trim_end_matches(']');
    h.eq_ignore_ascii_case("localhost")
        || h.parse::<std::net::IpAddr>()
            .is_ok_and(|ip| ip.is_loopback())
}

/// A plain `http://` address to a host that is not this machine would carry the device token in the clear: refused
/// (`Some(reason)`). `https://` and `http://` to loopback (`localhost`, `127.0.0.0/8`, `::1`) are fine.
pub fn plain_http_refused(base: &str) -> Option<String> {
    let rest = base.strip_prefix("http://")?;
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    let authority = authority.rsplit_once('@').map_or(authority, |(_, h)| h);
    let host = match authority.strip_prefix('[') {
        Some(v6) => v6.split(']').next().unwrap_or(""),
        None => authority.rsplit_once(':').map_or(authority, |(h, _)| h),
    };
    let host = host.trim_end_matches('.').to_ascii_lowercase();
    let loopback = host == "localhost"
        || host
            .parse::<std::net::IpAddr>()
            .is_ok_and(|ip| ip.is_loopback());
    (!loopback).then(|| {
        "a plain http:// address is only allowed for this machine (localhost): use https:// so the token is not sent in the clear".to_owned()
    })
}

impl HttpTransport {
    /// `base`: `https://host[:port]`, or `http://host[:port]` when the host is this machine (loopback): a token sent over plain
    /// HTTP to another machine is readable by anyone on the path, so that address is refused.
    pub fn new(base: &str, space: &str, token: &str) -> Result<HttpTransport, String> {
        if let Some(why) = plain_http_refused(base) {
            return Err(why);
        }
        let (secure, rest) = match (base.strip_prefix("http://"), base.strip_prefix("https://")) {
            (Some(r), _) => (false, r),
            (_, Some(r)) => (true, r),
            _ => return Err("the address must start with http:// or https://".into()),
        };
        let hp = rest.trim_end_matches('/');
        let (host, port) = match hp.rsplit_once(':') {
            Some((h, p)) if !p.ends_with(']') => {
                (h.to_owned(), p.parse::<u16>().map_err(|_| "bad port")?)
            }
            _ => (hp.to_owned(), if secure { 443 } else { 80 }),
        };
        if !secure && !is_loopback_host(&host) {
            return Err("plain http:// is only accepted for this machine (localhost); use https:// for a server".into());
        }
        Ok(HttpTransport {
            host,
            port,
            tls: if secure { Some(tls_config(&[])?) } else { None },
            space: space.to_owned(),
            token: token.to_owned(),
            timeout: Duration::from_secs(30),
            resume_threshold: RESUME_THRESHOLD,
            resume_chunk: RESUME_CHUNK,
            resume_dir: None,
            sessions: HashMap::new(),
        })
    }

    /// Trust these roots as well as the built-in ones (a private certificate authority: PEM, one or more certificates).
    /// No effect on a plain `http://` address.
    pub fn with_ca_pem(mut self, pem: &[u8]) -> Result<HttpTransport, String> {
        if self.tls.is_some() {
            self.tls = Some(tls_config(pem)?);
        }
        Ok(self)
    }

    fn send(
        &self,
        method: &str,
        target: &str,
        headers: &[(&str, String)],
        len: Option<u64>,
        body: &mut dyn Read,
    ) -> TResult<Resp> {
        // every address of the name in turn ("localhost" is ::1 and 127.0.0.1): the first that answers
        let mut last = net("no address");
        let mut connected = None;
        for addr in (self.host.as_str(), self.port)
            .to_socket_addrs()
            .map_err(net)?
        {
            match TcpStream::connect_timeout(&addr, self.timeout) {
                Ok(c) => {
                    connected = Some(c);
                    break;
                }
                Err(e) => last = net(e),
            }
        }
        let s = connected.ok_or(last)?;
        s.set_read_timeout(Some(self.timeout)).map_err(net)?;
        s.set_write_timeout(Some(self.timeout)).map_err(net)?;
        let mut head = format!(
            "{method} {target} HTTP/1.1\r\nHost: {}:{}\r\nAuthorization: Bearer {}\r\nConnection: close\r\n",
            self.host, self.port, self.token
        );
        for (k, v) in headers {
            head.push_str(&format!("{k}: {v}\r\n"));
        }
        if let Some(n) = len {
            head.push_str(&format!("Content-Length: {n}\r\n"));
        }
        head.push_str("\r\n");
        let mut s: Box<dyn Wire> = match &self.tls {
            None => Box::new(s),
            Some(cfg) => {
                let name = rustls::pki_types::ServerName::try_from(self.host.clone())
                    .map_err(|_| net(format!("{} is not a valid server name", self.host)))?;
                let conn = rustls::ClientConnection::new(cfg.clone(), name).map_err(net)?;
                Box::new(rustls::StreamOwned::new(conn, s))
            }
        };
        s.write_all(head.as_bytes()).map_err(io_err)?;
        if let Some(n) = len {
            let sent = std::io::copy(&mut body.take(n), &mut s).map_err(io_err)?;
            if sent != n {
                return Err(net("the file ended before its declared size"));
            }
        }
        s.flush().map_err(io_err)?;
        let mut r = BufReader::new(Box::new(ReadHalf(s)) as Box<dyn Read>);
        let mut line = String::new();
        r.read_line(&mut line).map_err(io_err)?;
        let status: u16 = line
            .split_whitespace()
            .nth(1)
            .and_then(|c| c.parse().ok())
            .ok_or_else(|| net("no status line"))?;
        let mut headers = Vec::new();
        loop {
            line.clear();
            if r.read_line(&mut line).map_err(io_err)? == 0 {
                return Err(net("connection closed in the headers"));
            }
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            if let Some((k, v)) = l.split_once(':') {
                headers.push((k.trim().to_owned(), v.trim().to_owned()));
            }
        }
        Ok(Resp {
            status,
            headers,
            reader: r,
        })
    }

    fn json(&self, method: &str, path: &str, body: Option<Value>) -> TResult<(u16, Value)> {
        let target = format!("/v1/files{path}");
        let bytes = body.map(|b| b.to_string().into_bytes());
        let (hdr, len): (Vec<(&str, String)>, Option<u64>) = match &bytes {
            Some(b) => (
                vec![("Content-Type", "application/json".into())],
                Some(b.len() as u64),
            ),
            None => (vec![], None),
        };
        let r = self.send(
            method,
            &target,
            &hdr,
            len,
            &mut bytes.as_deref().unwrap_or(&[]),
        )?;
        answer(r)
    }

    fn sp(&self) -> String {
        utf8_percent_encode(&self.space, NON_ALPHANUMERIC).to_string()
    }

    /// Where a folder stands in the space now (`Da sistemare/Downloads`), by id. `None`: no such folder (gone, or not a
    /// folder) for this device. This is the owner's view: a person who sees only granted folders has no such path.
    pub fn folder_path(&mut self, id: &Rid) -> TResult<Option<String>> {
        let (st, v) = self.json("GET", &format!("/{}/items/{}", self.sp(), id.0), None)?;
        match st {
            200 if v["is_dir"].as_bool() == Some(true) => {
                Ok(v["path"].as_str().map(|p| p.trim_matches('/').to_owned()))
            }
            200 => Ok(None),
            404 => match refusal(st, &v) {
                TErr::Forbidden => Err(TErr::Forbidden),
                _ => Ok(None),
            },
            _ => Err(refusal(st, &v)),
        }
    }

    /// The folder at `path` of the space (names compared as the server spells them), found by walking down from the root.
    pub fn find_folder(&mut self, path: &str) -> TResult<Option<Rid>> {
        let mut cur = self.head()?.root;
        for name in path.split('/').filter(|c| !c.is_empty()) {
            let mut after: Option<String> = None;
            let mut found = None;
            loop {
                let pg = self.list(&cur, after.as_deref())?;
                if let Some(it) = pg.items.iter().find(|i| i.is_dir && i.name == name) {
                    found = Some(it.id.clone());
                    break;
                }
                match pg.next {
                    Some(n) => after = Some(n),
                    None => break,
                }
            }
            match found {
                Some(f) => cur = f,
                None => return Ok(None),
            }
        }
        Ok(Some(cur))
    }
}

/// An answer as `(status, JSON)`. The JSON is what the server said, or an error: a success (2xx) whose body is cut, unframed,
/// empty or not JSON is a `bad_answer`, never an empty value (an empty value reads as "nothing there"). A refusal is read by
/// its status; only 404 and 412, whose meaning is in `error.code` ("gone", "someone else changed it"), must carry it. A 401
/// or 403 is a verdict on the token and needs no body at all.
fn answer(r: Resp) -> TResult<(u16, Value)> {
    let status = r.status;
    let body = r.body();
    if matches!(status, 401 | 403) {
        return Ok((status, Value::Null));
    }
    let b = body.map_err(io_err)?;
    let v = serde_json::from_slice::<Value>(&b);
    match (status, v) {
        (200..=299, Ok(v)) => Ok((status, v)),
        (200..=299, Err(_)) => Err(unreadable("the answer is not JSON")),
        (404 | 412, Ok(v)) if v["error"]["code"].is_string() => Ok((status, v)),
        (404 | 412, _) => Err(unreadable("a refusal without its code")),
        (_, Ok(v)) => Ok((status, v)),
        (_, Err(_)) => Ok((status, Value::Null)),
    }
}

fn item_of(v: &Value) -> Option<RItem> {
    Some(RItem {
        id: Rid(v["id"].as_str()?.to_owned()),
        parent: v["parent"].as_str().map(|p| Rid(p.to_owned())),
        name: v["name"].as_str()?.to_owned(),
        is_dir: v["is_dir"].as_bool()?,
        hash: v["hash"].as_str().and_then(Hash::from_hex),
        size: v["size"].as_u64().unwrap_or(0),
        content_rev: v["content_rev"].as_i64().unwrap_or(0),
        place_rev: v["place_rev"].as_i64().unwrap_or(0),
        dir_rev: v["dir_rev"].as_i64().unwrap_or(0),
        etag: v["etag"].as_str().unwrap_or("").to_owned(),
    })
}

/// Turn a refusal into a `TErr` (`{"error":{"code","message","current"}}`).
fn refusal(status: u16, v: &Value) -> TErr {
    let e = &v["error"];
    let code = e["code"].as_str().unwrap_or("");
    match (status, code) {
        (412, _) => TErr::Stale(item_of(&e["current"]).map(Box::new)),
        (409, "name_exists") => TErr::NameExists,
        (409, "parent_missing") => TErr::ParentMissing,
        (409, "cycle") => TErr::Cycle,
        (409, "op_id_reused") => TErr::OpIdReused,
        (410, _) => TErr::Resync,
        (428, _) => TErr::DirRevRequired,
        (507, _) => TErr::NoSpace,
        // `no such space`: the space is gone for this device (a revoked share); never "the item is deleted"
        (404, _) if e["message"].as_str().is_some_and(|m| m.contains("space")) => TErr::Forbidden,
        (404, _) => TErr::NotFound,
        (401 | 403, _) => TErr::Forbidden,
        (400, "hash_mismatch" | "size_mismatch") => TErr::HashMismatch,
        (400, "invalid_name") => TErr::InvalidName,
        (429 | 500..=599, _) => classed("server", format!("server answered {status}")),
        _ => TErr::Other(format!("{status} {code}")),
    }
}

impl Transport for HttpTransport {
    fn op_lookup(&mut self, op: &str, sent_epoch: i64, sent_ts: Option<i64>) -> TResult<OpAnswer> {
        let mut q = format!("/{}/ops/{op}?epoch={sent_epoch}", self.sp());
        if let Some(t) = sent_ts {
            q.push_str(&format!("&sent={t}"));
        }
        let (st, v) = self.json("GET", &q, None)?;
        match st {
            200 if !v.is_object() => Err(unreadable("the operation answer is unreadable")),
            200 => Ok(OpAnswer::Applied {
                item: Rid(v["item"].as_str().unwrap_or_default().to_owned()),
                hash: v["hash"].as_str().and_then(Hash::from_hex),
                content_rev: v["content_rev"].as_i64().unwrap_or(0),
                place_rev: v["place_rev"].as_i64().unwrap_or(0),
                deleted: v["deleted"].as_bool().unwrap_or(false),
            }),
            404 if v["error"]["code"] == "unknown_op"
                && v["error"]["epoch"].as_i64() == Some(sent_epoch) =>
            {
                Ok(OpAnswer::NotApplied)
            }
            // op_expired, or another epoch: unknown whatever the clocks say
            404 if v["error"]["code"] == "unknown_op" || v["error"]["code"] == "op_expired" => {
                Ok(OpAnswer::Unknown)
            }
            _ => Err(refusal(st, &v)),
        }
    }

    /// The server's own `POST /reconcile`: a probe path that does not exist makes it answer from its trash and
    /// version evidence alone (`quarantine` / `deleted_on_server`).
    fn deleted_evidence(&mut self, hashes: &[Hash]) -> TResult<std::collections::BTreeSet<Hash>> {
        let mut out = std::collections::BTreeSet::new();
        for chunk in hashes.chunks(5000) {
            let files: Vec<Value> = chunk.iter().map(|h| json!({"path": format!(".eri-probe/{}", h.hex()), "hash": h.hex(), "mtime_ns": 0})).collect();
            let (st, v) = self.json(
                "POST",
                &format!("/{}/reconcile", self.sp()),
                Some(json!({ "files": files })),
            )?;
            if st != 200 {
                return Err(refusal(st, &v));
            }
            let results = v["results"]
                .as_array()
                .filter(|a| a.len() == chunk.len())
                .ok_or_else(|| unreadable("the reconcile answer is unreadable"))?;
            for (h, r) in chunk.iter().zip(results) {
                if r["action"] == "quarantine" && r["reason"] == "deleted_on_server" {
                    out.insert(*h);
                }
            }
        }
        Ok(out)
    }

    fn head(&mut self) -> TResult<Head> {
        let (st, v) = self.json("GET", "/spaces", None)?;
        if st != 200 {
            return Err(refusal(st, &v));
        }
        // a list of spaces that is missing is an unreadable answer; only a readable list without ours means "revoked"
        let spaces = v["spaces"]
            .as_array()
            .ok_or_else(|| unreadable("the list of spaces is unreadable"))?;
        let me = spaces
            .iter()
            .find(|s| s["name"] == self.space.as_str())
            .ok_or(TErr::Forbidden)?;
        Ok(Head {
            epoch: me["epoch"]
                .as_i64()
                .ok_or_else(|| unreadable("the space has no epoch"))?,
            seq: me["head"]
                .as_i64()
                .ok_or_else(|| unreadable("the space has no head"))?,
            root: Rid(me["root"]
                .as_str()
                .ok_or_else(|| unreadable("the space has no root"))?
                .to_owned()),
        })
    }

    fn list(&mut self, parent: &Rid, after: Option<&str>) -> TResult<Page> {
        let mut q = format!("/{}/tree?parent={}&limit=500", self.sp(), parent.0);
        if let Some(a) = after {
            q.push_str(&format!(
                "&after={}",
                utf8_percent_encode(a, NON_ALPHANUMERIC)
            ));
        }
        let (st, v) = self.json("GET", &q, None)?;
        if st != 200 {
            return Err(refusal(st, &v));
        }
        // every entry must read: one that does not would be missing from the folder, and a missing entry is a deletion
        let items = v["items"]
            .as_array()
            .ok_or_else(|| unreadable("the folder listing is unreadable"))?
            .iter()
            .map(|i| item_of(i).ok_or_else(|| unreadable("a folder entry is unreadable")))
            .collect::<TResult<Vec<_>>>()?;
        let next = match &v["next"] {
            Value::Null => None,
            Value::String(n) => Some(n.clone()),
            _ => return Err(unreadable("the page marker is unreadable")),
        };
        Ok(Page { items, next })
    }

    fn changes(&mut self, epoch: i64, cursor: i64) -> TResult<Changes> {
        let (st, v) = self.json(
            "GET",
            &format!("/{}/changes?cursor={epoch}.{cursor}&limit=500", self.sp()),
            None,
        )?;
        if st != 200 {
            return Err(refusal(st, &v));
        }
        let touched = v["changes"]
            .as_array()
            .ok_or_else(|| unreadable("the change list is unreadable"))?
            .iter()
            .map(|c| {
                c["id"]
                    .as_str()
                    .map(|s| Rid(s.to_owned()))
                    .ok_or_else(|| unreadable("a change entry is unreadable"))
            })
            .collect::<TResult<_>>()?;
        let cur = v["cursor"]
            .as_str()
            .and_then(|c| c.split_once('.'))
            .and_then(|(_, s)| s.parse::<i64>().ok())
            .ok_or_else(|| unreadable("the change cursor is unreadable"))?;
        Ok(Changes {
            epoch: v["epoch"].as_i64().unwrap_or(epoch),
            touched,
            cursor: cur,
            more: v["more"].as_bool().unwrap_or(false),
        })
    }

    fn stat(&mut self, id: &Rid) -> TResult<Option<RItem>> {
        let (st, v) = self.json("GET", &format!("/{}/items/{}", self.sp(), id.0), None)?;
        match st {
            200 => item_of(&v)
                .map(Some)
                .ok_or_else(|| unreadable("the item is unreadable")),
            404 => match refusal(st, &v) {
                TErr::Forbidden => Err(TErr::Forbidden), // the whole space vanished: not a deletion
                _ => Ok(None),
            },
            _ => Err(refusal(st, &v)),
        }
    }

    fn mkdir(&mut self, op: &str, path: &str) -> TResult<RItem> {
        self.one_op(json!({"op": "mkdir", "path": path, "op_id": op}))
    }

    fn mv(
        &mut self,
        op: &str,
        from: &str,
        to: &str,
        base_place_rev: Option<i64>,
    ) -> TResult<RItem> {
        self.one_op(json!({"op": "move", "from": from, "to": to, "base_place_rev": base_place_rev, "op_id": op}))
    }

    fn delete(
        &mut self,
        op: &str,
        path: &str,
        base_content_rev: Option<i64>,
        base_dir_rev: Option<i64>,
    ) -> TResult<RItem> {
        self.one_op(json!({"op": "delete", "path": path, "base_content_rev": base_content_rev, "base_dir_rev": base_dir_rev, "op_id": op}))
    }

    fn put(
        &mut self,
        op: &str,
        path: &str,
        base: &PutBase,
        hash: &Hash,
        size: u64,
        body: &mut dyn Read,
    ) -> TResult<RItem> {
        if size >= self.resume_threshold {
            return self.put_resumable(op, path, base, hash, size, body);
        }
        let target = format!(
            "/v1/files/{}/content?path={}",
            self.sp(),
            utf8_percent_encode(path, NON_ALPHANUMERIC)
        );
        let mut h = vec![
            ("X-Op-Id", op.to_owned()),
            ("X-Content-Blake3", hash.hex()),
            ("Content-Type", "application/octet-stream".into()),
        ];
        match base {
            PutBase::Create => h.push(("If-None-Match", "*".into())),
            PutBase::Etag(e) => h.push(("If-Match", format!("\"{e}\""))),
        }
        let r = self.send("PUT", &target, &h, Some(size), body)?;
        let (st, v) = answer(r)?;
        if st == 200 {
            return item_of(&v).ok_or_else(|| unreadable("the item is unreadable"));
        }
        Err(refusal(st, &v))
    }

    fn get(&mut self, id: &Rid, out: &mut dyn Write) -> TResult<()> {
        let target = format!("/v1/files/{}/items/{}/content", self.sp(), id.0);
        let r = self.send("GET", &target, &[], None, &mut std::io::empty())?;
        if r.status != 200 {
            let (st, v) = answer(r)?;
            return Err(refusal(st, &v));
        }
        // the framing (length or chunks) says where the file ends: a cut transfer is an error, never a shorter file
        let mut body = r.stream().map_err(io_err)?;
        std::io::copy(&mut body, out).map_err(io_err)?;
        Ok(())
    }
}

impl HttpTransport {
    fn one_op(&mut self, op: Value) -> TResult<RItem> {
        let (st, v) = self.json(
            "POST",
            &format!("/{}/ops", self.sp()),
            Some(json!({ "ops": [op] })),
        )?;
        if st != 200 {
            return Err(refusal(st, &v));
        }
        let r = &v["results"][0];
        if r["ok"].as_bool() == Some(true) {
            return item_of(&r["item"]).ok_or_else(|| unreadable("the item is unreadable"));
        }
        let status = r["status"].as_u64().unwrap_or(500) as u16;
        Err(refusal(status, &json!({ "error": r["error"] })))
    }
}

/// `{content_rev}-{hash16}` -> `content_rev` (the etag the server hands out for a file).
fn rev_of_etag(etag: &str) -> Option<i64> {
    etag.split('-').next().and_then(|r| r.parse().ok())
}

fn session_file(dir: &std::path::Path, op: &str) -> Option<PathBuf> {
    // an operation id is a UUID; anything else never becomes a file name
    op.bytes()
        .all(|b| b.is_ascii_alphanumeric() || b == b'-')
        .then(|| dir.join(format!("{op}.json")))
}

impl HttpTransport {
    fn load_session(&mut self, op: &str, want: &UpSession) -> Option<UpSession> {
        let found = self.sessions.get(op).cloned().or_else(|| {
            let f = session_file(self.resume_dir.as_deref()?, op)?;
            serde_json::from_slice::<UpSession>(&std::fs::read(f).ok()?).ok()
        })?;
        // the same bytes for the same path, or it is somebody else's story: start again
        (found.hash == want.hash && found.size == want.size && found.path == want.path)
            .then_some(found)
    }

    fn store_session(&mut self, op: &str, s: &UpSession) {
        self.sessions.insert(op.to_owned(), s.clone());
        if let Some(f) = self
            .resume_dir
            .as_deref()
            .and_then(|d| std::fs::create_dir_all(d).ok().and(session_file(d, op)))
        {
            let tmp = f.with_extension("tmp");
            if std::fs::write(&tmp, serde_json::to_vec(s).unwrap_or_default()).is_ok() {
                let _ = std::fs::rename(tmp, f);
            }
        }
    }

    fn forget_session(&mut self, op: &str) {
        self.sessions.remove(op);
        if let Some(f) = self.resume_dir.as_deref().and_then(|d| session_file(d, op)) {
            let _ = std::fs::remove_file(f);
        }
    }

    /// How many bytes the server holds of upload `id` (`None`: it does not know it any more).
    fn upload_offset(&self, id: &str) -> TResult<Option<u64>> {
        let t = format!("/v1/files/{}/uploads/{id}", self.sp());
        let r = self.send("HEAD", &t, &[], None, &mut std::io::empty())?;
        match r.status {
            204 | 200 => Ok(Some(
                r.header("upload-offset")
                    .and_then(|v| v.parse().ok())
                    .ok_or_else(|| net("no Upload-Offset"))?,
            )),
            404 => Ok(None),
            st => Err(refusal(st, &Value::Null)),
        }
    }

    /// The offset of an upload that a cut connection may have left a PATCH in flight on: the server keeps appending what it
    /// already received for a moment, so ask until two answers in a row agree (at most about a second).
    fn settled_offset(&self, id: &str) -> TResult<Option<u64>> {
        let mut last = self.upload_offset(id)?;
        for _ in 0..20 {
            std::thread::sleep(Duration::from_millis(50));
            let now = self.upload_offset(id)?;
            if now == last {
                break;
            }
            last = now;
        }
        Ok(last)
    }

    /// `POST /uploads`, `HEAD`, `PATCH` from the held offset, `POST commit`. A dropped connection leaves the session
    /// (and its file) for the next call with the same operation id; a definite refusal discards it.
    fn put_resumable(
        &mut self,
        op: &str,
        path: &str,
        base: &PutBase,
        hash: &Hash,
        size: u64,
        body: &mut dyn Read,
    ) -> TResult<RItem> {
        let want = UpSession {
            id: String::new(),
            path: path.to_owned(),
            hash: hash.hex(),
            size,
        };
        let mut offset = 0;
        let mut sess = None;
        if let Some(s) = self.load_session(op, &want) {
            match self.settled_offset(&s.id)? {
                Some(o) if o <= size => {
                    offset = o;
                    sess = Some(s);
                }
                _ => self.forget_session(op), // the server dropped it: from the start
            }
        }
        let sess = match sess {
            Some(s) => s,
            None => {
                let mut b = json!({"path": path, "size": size, "hash": hash.hex(), "op_id": op});
                match base {
                    PutBase::Create => b["create_only"] = json!(true),
                    PutBase::Etag(e) => {
                        b["base_content_rev"] = json!(rev_of_etag(e).ok_or_else(|| {
                            TErr::Other(format!("an etag without a revision: {e}"))
                        })?)
                    }
                }
                let (st, v) = self.json("POST", &format!("/{}/uploads", self.sp()), Some(b))?;
                if st != 201 {
                    return Err(refusal(st, &v));
                }
                let s = UpSession {
                    id: v["id"]
                        .as_str()
                        .ok_or_else(|| TErr::Other("no upload id".into()))?
                        .to_owned(),
                    ..want
                };
                self.store_session(op, &s);
                s
            }
        };
        // `at`: how far `body` has been read. The bytes the server already holds are skipped on the way in.
        let mut at = 0u64;
        let mut offset_races = 0;
        while offset < size {
            if offset > at {
                let n = std::io::copy(&mut (&mut *body).take(offset - at), &mut std::io::sink())
                    .map_err(net)?;
                if n != offset - at {
                    return Err(net("the file is shorter than the part already sent"));
                }
                at = offset;
            } else if offset < at {
                // the server holds less than this reader has handed out: the next attempt reads the file again
                return Err(net("the server holds less than was sent"));
            }
            let n = (size - offset).min(self.resume_chunk.max(1));
            let t = format!("/v1/files/{}/uploads/{}", self.sp(), sess.id);
            let r = self.send(
                "PATCH",
                &t,
                &[
                    ("Upload-Offset", offset.to_string()),
                    ("Content-Type", "application/octet-stream".into()),
                ],
                Some(n),
                body,
            )?;
            at += n;
            match r.status {
                204 | 200 => {
                    offset = r
                        .header("upload-offset")
                        .and_then(|v| v.parse().ok())
                        .ok_or_else(|| net("no Upload-Offset"))?;
                }
                _ => {
                    let (st, v) = answer(r)?;
                    // 409 offset: the server was still taking in the end of a cut PATCH when this one arrived; ask again where it is
                    if st == 409 && v["error"]["code"] == "offset" && offset_races < 5 {
                        offset_races += 1;
                        match self.upload_offset(&sess.id)? {
                            Some(o) if o <= size => {
                                offset = o;
                                continue;
                            }
                            _ => {}
                        }
                    }
                    let e = refusal(st, &v);
                    if !matches!(e, TErr::Net(_)) {
                        self.discard_upload(op, &sess.id);
                    }
                    return Err(e);
                }
            }
        }
        let (st, v) = self.json(
            "POST",
            &format!("/{}/uploads/{}/commit", self.sp(), sess.id),
            None,
        )?;
        if st == 200 {
            self.forget_session(op);
            return item_of(&v).ok_or_else(|| TErr::Other("unreadable item".into()));
        }
        let e = refusal(st, &v);
        if !matches!(e, TErr::Net(_)) {
            // the server kept the upload when it could not commit it; the answer is final for THIS attempt
            self.discard_upload(op, &sess.id);
        }
        Err(e)
    }

    fn discard_upload(&mut self, op: &str, id: &str) {
        let _ = self.send(
            "DELETE",
            &format!("/v1/files/{}/uploads/{id}", self.sp()),
            &[],
            None,
            &mut std::io::empty(),
        );
        self.forget_session(op);
    }
}
