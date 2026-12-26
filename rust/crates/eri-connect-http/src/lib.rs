// SPDX-License-Identifier: MPL-2.0
//! A read-only HTTP/1.1 transport for the import connectors, over `std::net::TcpStream`.
//!
//! * **Only what the traits allow.** The import transport takes its verb from `eri_pim_import::transport::Method` (GET, PROPFIND,
//!   REPORT). The sync transport takes it from `eri_pim_sync::transport::Verb`, whose write verbs can be put in a request only
//!   with a `WriteGrant` (a calendar enabled for write, the global flag on): this file never names a verb of its own.
//! * **`http://` and `https://`.** An `https://` URL is reached over TLS (rustls with the `ring` provider, the Mozilla roots, plus the
//!   certificates of `ca_pem` for a private authority); the certificate is always checked and nothing is silently downgraded to
//!   plain text. Failures are the codes `tls` (the handshake or the certificate) and `bad_url`.
//! * **No redirects followed**, no cookies, one request per connection, bounded response (64 MiB) and bounded time.
//! * Errors are codes, never a URL, a header or a body.

use eri_pim_import::transport::{Request, Response, Transport, TransportError};
use eri_pim_sync::transport::{SyncRequest, SyncResponse, SyncTransport, SyncTransportError};
use std::io::{Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::sync::Arc;
use std::time::Duration;

const MAX_RESPONSE: usize = 64 << 20;
const MAX_HEADER: usize = 64 << 10;

#[derive(Debug, Clone)]
pub struct HttpTransport {
    pub timeout: Duration,
    /// extra trust anchors (PEM) for an `https://` source behind a private authority; empty = the public roots only
    pub ca_pem: Vec<u8>,
}

impl Default for HttpTransport {
    fn default() -> Self {
        HttpTransport {
            timeout: Duration::from_secs(60),
            ca_pem: Vec::new(),
        }
    }
}

fn err(code: &str) -> TransportError {
    TransportError(code.to_string())
}

/// `http(s)://host[:port]/path?query` -> (secure, host, port, path-and-query)
fn split(url: &str) -> Result<(bool, String, u16, String), TransportError> {
    let (secure, rest) = match (url.strip_prefix("http://"), url.strip_prefix("https://")) {
        (Some(r), _) => (false, r),
        (_, Some(r)) => (true, r),
        _ => return Err(err("bad_url")),
    };
    let default_port = if secure { 443 } else { 80 };
    let (hostport, path) = match rest.find('/') {
        Some(i) => (&rest[..i], &rest[i..]),
        None => (rest, "/"),
    };
    if hostport.is_empty() || hostport.contains('@') || path.contains(['\r', '\n', ' ']) {
        return Err(err("bad_url"));
    }
    let (host, port) = match hostport.rsplit_once(':') {
        Some((h, p)) if !h.ends_with(']') || h.starts_with('[') => {
            (h.to_string(), p.parse::<u16>().map_err(|_| err("bad_url"))?)
        }
        _ => (hostport.to_string(), default_port),
    };
    Ok((secure, host, port, path.to_string()))
}

type Headers = Vec<(String, String)>;

trait Wire: Read + Write {}
impl<T: Read + Write> Wire for T {}

/// A TLS failure (the handshake, the certificate) is `tls`; anything else keeps the code of the step.
fn wire_err(e: &std::io::Error, step: &str) -> TransportError {
    if e.get_ref()
        .is_some_and(|i| i.is::<rustls::Error>() || i.to_string().contains("certificate"))
    {
        err("tls")
    } else {
        err(step)
    }
}

/// The Mozilla roots plus the certificates of `ca_pem`.
fn tls_config(ca_pem: &[u8]) -> Result<Arc<rustls::ClientConfig>, TransportError> {
    let mut roots =
        rustls::RootCertStore::from_iter(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    if !ca_pem.is_empty() {
        use rustls::pki_types::{CertificateDer, pem::PemObject};
        let mut n = 0;
        for c in CertificateDer::pem_slice_iter(ca_pem) {
            roots
                .add(c.map_err(|_| err("tls"))?)
                .map_err(|_| err("tls"))?;
            n += 1;
        }
        if n == 0 {
            return Err(err("tls"));
        }
    }
    // deprecated only for "no post-quantum key exchange": a calendar client needs none, and `ring` is the provider this workspace allows
    #[allow(deprecated)]
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let cfg = rustls::ClientConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .map_err(|_| err("tls"))?
        .with_root_certificates(roots)
        .with_no_client_auth();
    Ok(Arc::new(cfg))
}

impl HttpTransport {
    /// A request to ERI's OWN internal API (the eri-pim service), with any method: the sync runner's way to the native calendar. It is
    /// not a way to a remote calendar (those go through `SyncTransport`, whose write verbs need a grant) and it is never given a URL
    /// that came from a remote.
    pub fn call_internal(
        &self,
        method: &str,
        url: &str,
        headers: &[(String, String)],
        body: &[u8],
    ) -> Result<(u16, Headers, Vec<u8>), TransportError> {
        // the method comes from the caller (the runner names its own); the transport names none and only checks its shape
        if method.is_empty() || !method.bytes().all(|b| b.is_ascii_uppercase()) {
            return Err(err("bad_method"));
        }
        self.exchange(method, url, headers, body)
    }

    /// One request on its own connection: (status, response headers, body).
    fn exchange(
        &self,
        method: &str,
        url: &str,
        headers: &[(String, String)],
        body: &[u8],
    ) -> Result<(u16, Headers, Vec<u8>), TransportError> {
        let (secure, host, port, path) = split(url)?;
        let mut head = format!(
            "{} {} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nAccept-Encoding: identity\r\n",
            method,
            path,
            if port == if secure { 443 } else { 80 } {
                host.clone()
            } else {
                format!("{host}:{port}")
            }
        );
        for (k, v) in headers {
            if k.contains(['\r', '\n', ':'])
                || v.contains(['\r', '\n'])
                || k.eq_ignore_ascii_case("host")
                || k.eq_ignore_ascii_case("content-length")
            {
                return Err(err("bad_header"));
            }
            head.push_str(&format!("{k}: {v}\r\n"));
        }
        if !body.is_empty() {
            head.push_str(&format!("Content-Length: {}\r\n", body.len()));
        }
        head.push_str("\r\n");
        // every address the name resolves to, in order: `localhost` is often `::1` first and the server only on IPv4
        let addrs: Vec<_> = (host.as_str(), port)
            .to_socket_addrs()
            .map_err(|_| err("dns"))?
            .collect();
        if addrs.is_empty() {
            return Err(err("dns"));
        }
        let s = addrs
            .iter()
            .find_map(|a| TcpStream::connect_timeout(a, self.timeout).ok())
            .ok_or_else(|| err("connect"))?;
        s.set_read_timeout(Some(self.timeout))
            .map_err(|_| err("socket"))?;
        s.set_write_timeout(Some(self.timeout))
            .map_err(|_| err("socket"))?;
        let mut s: Box<dyn Wire> = if secure {
            let name = rustls::pki_types::ServerName::try_from(host.clone())
                .map_err(|_| err("bad_url"))?;
            let conn = rustls::ClientConnection::new(tls_config(&self.ca_pem)?, name)
                .map_err(|_| err("tls"))?;
            Box::new(rustls::StreamOwned::new(conn, s))
        } else {
            Box::new(s)
        };
        // one write: a server that answers before it has read the body must not reset the connection under us
        let mut out = head.into_bytes();
        out.extend_from_slice(body);
        s.write_all(&out).map_err(|e| wire_err(&e, "write"))?;
        let mut buf = Vec::new();
        let mut chunk = [0u8; 16 * 1024];
        loop {
            match s.read(&mut chunk) {
                Ok(0) => break,
                Ok(n) => {
                    buf.extend_from_slice(&chunk[..n]);
                    if buf.len() > MAX_RESPONSE + MAX_HEADER {
                        return Err(err("too_large"));
                    }
                }
                // a server that closes without a TLS close_notify has still said all it had to say: the length checks of
                // `parse_response` catch a body that was cut short
                Err(e)
                    if secure
                        && e.kind() == std::io::ErrorKind::UnexpectedEof
                        && !buf.is_empty() =>
                {
                    break;
                }
                Err(e) => return Err(wire_err(&e, "read")),
            }
        }
        parse_response(&buf)
    }
}

impl Transport for HttpTransport {
    fn send(&self, r: &Request) -> Result<Response, TransportError> {
        let (status, _, body) = self.exchange(r.method.as_str(), &r.url, &r.headers, &r.body)?;
        Ok(Response { status, body })
    }
}

/// The sync transport: the same wire code, with the response headers (an `ETag` answers a write) and the verbs of
/// `eri_pim_sync::transport::Verb`.
impl SyncTransport for HttpTransport {
    fn send(&self, r: &SyncRequest) -> Result<SyncResponse, SyncTransportError> {
        let (status, headers, body) = self
            .exchange(r.verb().as_str(), r.url(), r.headers(), r.body())
            .map_err(|e| SyncTransportError(e.0))?;
        Ok(SyncResponse {
            status,
            headers,
            body,
        })
    }
}

fn find(b: &[u8], pat: &[u8]) -> Option<usize> {
    b.windows(pat.len()).position(|w| w == pat)
}

fn parse_response(buf: &[u8]) -> Result<(u16, Headers, Vec<u8>), TransportError> {
    let he = find(buf, b"\r\n\r\n").ok_or_else(|| err("bad_response"))?;
    if he > MAX_HEADER {
        return Err(err("bad_response"));
    }
    let head = std::str::from_utf8(&buf[..he]).map_err(|_| err("bad_response"))?;
    let mut lines = head.split("\r\n");
    let status: u16 = lines
        .next()
        .and_then(|l| l.split_whitespace().nth(1))
        .and_then(|c| c.parse().ok())
        .ok_or_else(|| err("bad_response"))?;
    if (300..400).contains(&status) {
        return Err(err("redirect_refused"));
    }
    let mut chunked = false;
    let mut len: Option<usize> = None;
    let mut headers: Headers = vec![];
    for l in lines {
        let Some((k, v)) = l.split_once(':') else {
            continue;
        };
        headers.push((k.trim().to_string(), v.trim().to_string()));
        match k.trim().to_ascii_lowercase().as_str() {
            "transfer-encoding" if v.to_ascii_lowercase().contains("chunked") => chunked = true,
            "content-length" => len = v.trim().parse().ok(),
            "content-encoding" if !v.trim().eq_ignore_ascii_case("identity") => {
                return Err(err("encoded_response"));
            }
            _ => {}
        }
    }
    let body = &buf[he + 4..];
    let body = if chunked {
        dechunk(body)?
    } else {
        match len {
            Some(n) if n <= body.len() => body[..n].to_vec(),
            Some(_) => return Err(err("truncated")),
            None => body.to_vec(),
        }
    };
    if body.len() > MAX_RESPONSE {
        return Err(err("too_large"));
    }
    Ok((status, headers, body))
}

fn dechunk(mut b: &[u8]) -> Result<Vec<u8>, TransportError> {
    let mut out = Vec::new();
    loop {
        let e = find(b, b"\r\n").ok_or_else(|| err("bad_chunk"))?;
        let size = usize::from_str_radix(
            std::str::from_utf8(&b[..e])
                .map_err(|_| err("bad_chunk"))?
                .split(';')
                .next()
                .unwrap_or("")
                .trim(),
            16,
        )
        .map_err(|_| err("bad_chunk"))?;
        b = &b[e + 2..];
        if size == 0 {
            return Ok(out);
        }
        if b.len() < size + 2 {
            return Err(err("truncated"));
        }
        out.extend_from_slice(&b[..size]);
        b = &b[size + 2..];
        if out.len() > MAX_RESPONSE {
            return Err(err("too_large"));
        }
    }
}
