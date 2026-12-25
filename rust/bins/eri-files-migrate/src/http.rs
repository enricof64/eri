// SPDX-License-Identifier: MPL-2.0
//! A small blocking HTTP/1.1 client (`Connection: close`, one request per connection) over `std::net::TcpStream`, with TLS through
//! rustls (the `ring` provider, the Mozilla roots built in, extra roots from a PEM file for a private authority). The name in the
//! certificate is always checked.
//!
//! Errors are short codes (`net`, `tls`, `bad_url`, ...): never a URL, a header, a body or a name, so that a log line cannot leak
//! what the person is moving.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::sync::Arc;
use std::time::Duration;

/// A failure, as a code that is safe to print.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Error(pub String);

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for Error {}

pub type Result<T> = std::result::Result<T, Error>;

pub fn err(code: &str) -> Error {
    Error(code.to_string())
}

fn net(e: &std::io::Error) -> Error {
    match e.kind() {
        std::io::ErrorKind::TimedOut | std::io::ErrorKind::WouldBlock => err("timeout"),
        _ => err("net"),
    }
}

trait Wire: Read + Write {}
impl<T: Read + Write> Wire for T {}

struct ReadHalf(Box<dyn Wire>);
impl Read for ReadHalf {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        self.0.read(buf)
    }
}

/// The client configuration: the Mozilla roots plus the certificates of `pem` (a private authority).
pub fn tls_config(pem: &[u8]) -> Result<Arc<rustls::ClientConfig>> {
    let mut roots =
        rustls::RootCertStore::from_iter(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    if !pem.is_empty() {
        use rustls::pki_types::{CertificateDer, pem::PemObject};
        let mut n = 0;
        for c in CertificateDer::pem_slice_iter(pem) {
            roots
                .add(c.map_err(|_| err("ca_unreadable"))?)
                .map_err(|_| err("ca_unusable"))?;
            n += 1;
        }
        if n == 0 {
            return Err(err("ca_empty"));
        }
    }
    // deprecated only for "no post-quantum key exchange": `ring` is the provider this workspace allows
    #[allow(deprecated)]
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let cfg = rustls::ClientConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .map_err(|_| err("tls"))?
        .with_root_certificates(roots)
        .with_no_client_auth();
    Ok(Arc::new(cfg))
}

/// How the requests identify themselves.
#[derive(Clone)]
pub enum Auth {
    None,
    /// the complete `Authorization` header value (never printed)
    Header(String),
}

impl Auth {
    pub fn basic(user: &str, password: &str) -> Auth {
        use base64::Engine;
        Auth::Header(format!(
            "Basic {}",
            base64::engine::general_purpose::STANDARD.encode(format!("{user}:{password}"))
        ))
    }
    pub fn bearer(token: &str) -> Auth {
        Auth::Header(format!("Bearer {token}"))
    }
}

#[derive(Clone)]
pub struct Client {
    host: String,
    port: u16,
    tls: Option<Arc<rustls::ClientConfig>>,
    /// the path every target is under, no trailing slash (`""` for the root)
    pub base_path: String,
    auth: Auth,
    pub timeout: Duration,
}

/// `localhost`, `127.0.0.0/8`, `::1`.
pub fn is_loopback_host(host: &str) -> bool {
    let h = host.trim_start_matches('[').trim_end_matches(']');
    h.eq_ignore_ascii_case("localhost")
        || h.parse::<std::net::IpAddr>()
            .is_ok_and(|ip| ip.is_loopback())
}

/// `http://host[:port][/path]` -> (secure, host, port, path)
pub fn split_url(url: &str) -> Result<(bool, String, u16, String)> {
    let (secure, rest) = match (url.strip_prefix("http://"), url.strip_prefix("https://")) {
        (Some(r), _) => (false, r),
        (_, Some(r)) => (true, r),
        _ => return Err(err("bad_url")),
    };
    let (hp, path) = match rest.find('/') {
        Some(i) => (&rest[..i], rest[i..].trim_end_matches('/')),
        None => (rest, ""),
    };
    if hp.is_empty() || hp.contains('@') || path.contains(['\r', '\n', ' ']) {
        return Err(err("bad_url"));
    }
    let (host, port) = match hp.rsplit_once(':') {
        Some((h, p)) => (h.to_owned(), p.parse::<u16>().map_err(|_| err("bad_url"))?),
        None => (hp.to_owned(), if secure { 443 } else { 80 }),
    };
    Ok((secure, host, port, path.to_owned()))
}

pub struct Response {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    reader: BufReader<Box<dyn Read>>,
}

impl Response {
    pub fn header(&self, k: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(h, _)| h.eq_ignore_ascii_case(k))
            .map(|(_, v)| v.as_str())
    }

    /// The body as a stream that ends where the message ends (Content-Length, chunked, or the end of the connection).
    pub fn into_reader(self) -> Box<dyn Read> {
        let chunked = self
            .header("transfer-encoding")
            .is_some_and(|v| v.to_ascii_lowercase().contains("chunked"));
        let len = self
            .header("content-length")
            .and_then(|v| v.parse::<u64>().ok());
        let r = self.reader;
        if chunked {
            Box::new(Chunked {
                r,
                left: 0,
                done: false,
            })
        } else if let Some(n) = len {
            Box::new(r.take(n))
        } else {
            Box::new(EofOk(r))
        }
    }

    /// The whole body, at most `max` bytes (more is an error).
    pub fn body(self, max: u64) -> Result<Vec<u8>> {
        let declared = self
            .header("content-length")
            .and_then(|v| v.parse::<u64>().ok());
        let mut b = Vec::new();
        let r = self.into_reader();
        r.take(max + 1).read_to_end(&mut b).map_err(|e| net(&e))?;
        if b.len() as u64 > max {
            return Err(err("too_large"));
        }
        if declared.is_some_and(|n| n != b.len() as u64) {
            return Err(err("short_body"));
        }
        Ok(b)
    }
}

/// Under TLS a server that just closes ends with "no close_notify" (`UnexpectedEof`): the end of the body.
struct EofOk<R: Read>(R);
impl<R: Read> Read for EofOk<R> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        match self.0.read(buf) {
            Err(e) if e.kind() == std::io::ErrorKind::UnexpectedEof => Ok(0),
            o => o,
        }
    }
}

struct Chunked<R: BufRead> {
    r: R,
    left: u64,
    done: bool,
}

impl<R: BufRead> Read for Chunked<R> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        if self.done || buf.is_empty() {
            return Ok(0);
        }
        if self.left == 0 {
            let mut line = String::new();
            self.r.read_line(&mut line)?;
            if line.trim().is_empty() {
                // the CRLF that ends the previous chunk
                line.clear();
                self.r.read_line(&mut line)?;
            }
            let size = line.trim().split(';').next().unwrap_or("");
            let n = u64::from_str_radix(size, 16)
                .map_err(|_| std::io::Error::from(std::io::ErrorKind::InvalidData))?;
            if n == 0 {
                self.done = true;
                return Ok(0);
            }
            self.left = n;
        }
        let want = usize::try_from(self.left.min(buf.len() as u64)).unwrap_or(buf.len());
        let n = self.r.read(&mut buf[..want])?;
        if n == 0 {
            return Err(std::io::ErrorKind::UnexpectedEof.into());
        }
        self.left -= n as u64;
        Ok(n)
    }
}

impl Client {
    /// Refuses `http://` with credentials unless the host is this machine. See [`Client::new_allowing_plain`].
    pub fn new(url: &str, auth: Auth, ca_pem: &[u8]) -> Result<Client> {
        Client::new_allowing_plain(url, auth, ca_pem, false)
    }

    /// `allow_plain`: accept a Basic password over plain `http://` to another machine (`--allow-plain-http`). Without it the
    /// password is never sent unencrypted off this machine. A bearer token to the installation's own server
    /// (`http://eri-files:8795` on the internal network) stays allowed.
    pub fn new_allowing_plain(
        url: &str,
        auth: Auth,
        ca_pem: &[u8],
        allow_plain: bool,
    ) -> Result<Client> {
        let (secure, host, port, base_path) = split_url(url)?;
        if !secure
            && !allow_plain
            && matches!(&auth, Auth::Header(h) if h.starts_with("Basic "))
            && !is_loopback_host(&host)
        {
            return Err(err("plain_http_with_credentials"));
        }
        Ok(Client {
            host,
            port,
            tls: if secure {
                Some(tls_config(ca_pem)?)
            } else {
                None
            },
            base_path,
            auth,
            timeout: Duration::from_secs(60),
        })
    }

    /// One request. `target` is the absolute path (already percent-encoded, under `base_path` if the caller wants it).
    /// `body`: `(length, reader)`.
    pub fn send(
        &self,
        method: &str,
        target: &str,
        headers: &[(&str, String)],
        body: Option<(u64, &mut dyn Read)>,
    ) -> Result<Response> {
        let mut last = err("no_address");
        let mut connected = None;
        for addr in (self.host.as_str(), self.port)
            .to_socket_addrs()
            .map_err(|_| err("dns"))?
        {
            match TcpStream::connect_timeout(&addr, self.timeout) {
                Ok(c) => {
                    connected = Some(c);
                    break;
                }
                Err(e) => last = net(&e),
            }
        }
        let s = connected.ok_or(last)?;
        s.set_read_timeout(Some(self.timeout))
            .map_err(|e| net(&e))?;
        s.set_write_timeout(Some(self.timeout))
            .map_err(|e| net(&e))?;
        let mut head = format!(
            "{method} {target} HTTP/1.1\r\nHost: {}:{}\r\nConnection: close\r\nUser-Agent: eri-files-migrate\r\n",
            self.host, self.port
        );
        if let Auth::Header(h) = &self.auth {
            head.push_str(&format!("Authorization: {h}\r\n"));
        }
        for (k, v) in headers {
            if k.contains(['\r', '\n']) || v.contains(['\r', '\n']) {
                return Err(err("bad_header"));
            }
            head.push_str(&format!("{k}: {v}\r\n"));
        }
        if let Some((n, _)) = &body {
            head.push_str(&format!("Content-Length: {n}\r\n"));
        }
        head.push_str("\r\n");
        let mut s: Box<dyn Wire> = match &self.tls {
            None => Box::new(s),
            Some(cfg) => {
                let name = rustls::pki_types::ServerName::try_from(self.host.clone())
                    .map_err(|_| err("bad_url"))?;
                let conn =
                    rustls::ClientConnection::new(cfg.clone(), name).map_err(|_| err("tls"))?;
                Box::new(rustls::StreamOwned::new(conn, s))
            }
        };
        s.write_all(head.as_bytes()).map_err(|e| net(&e))?;
        if let Some((n, r)) = body {
            let sent = std::io::copy(&mut r.take(n), &mut s).map_err(|e| net(&e))?;
            if sent != n {
                return Err(err("short_source"));
            }
        }
        s.flush().map_err(|e| net(&e))?;
        let mut r = BufReader::new(Box::new(ReadHalf(s)) as Box<dyn Read>);
        let mut line = String::new();
        r.read_line(&mut line).map_err(|e| net(&e))?;
        let status: u16 = line
            .split_whitespace()
            .nth(1)
            .and_then(|c| c.parse().ok())
            .ok_or_else(|| err("no_status"))?;
        let mut headers = Vec::new();
        loop {
            line.clear();
            if r.read_line(&mut line).map_err(|e| net(&e))? == 0 {
                return Err(err("closed_in_headers"));
            }
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            if let Some((k, v)) = l.split_once(':') {
                headers.push((k.trim().to_owned(), v.trim().to_owned()));
            }
        }
        Ok(Response {
            status,
            headers,
            reader: r,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn credentials_never_go_over_plain_http_off_this_machine() {
        let basic = || Auth::basic("owner", "secret-for-test");
        for bad in ["http://192.0.2.7/dav", "http://files.example.org/dav"] {
            assert_eq!(
                Client::new(bad, basic(), &[]).err().map(|e| e.0),
                Some("plain_http_with_credentials".into()),
                "{bad}"
            );
            assert!(
                Client::new(bad, Auth::bearer("t"), &[]).is_ok(),
                "{bad}: the internal server takes a token over http"
            );
            assert!(
                Client::new_allowing_plain(bad, basic(), &[], true).is_ok(),
                "{bad}: explicit opt-in"
            );
            // without credentials there is nothing to leak
            assert!(Client::new(bad, Auth::None, &[]).is_ok(), "{bad}");
        }
        for ok in [
            "http://127.0.0.1:8080/dav",
            "http://localhost/dav",
            "https://files.example.org/dav",
        ] {
            assert!(Client::new(ok, basic(), &[]).is_ok(), "{ok}");
        }
    }

    #[test]
    fn urls_split_and_refuse_odd_ones() {
        assert_eq!(
            split_url("https://h.example/dav/files/x/").unwrap(),
            (true, "h.example".into(), 443, "/dav/files/x".into())
        );
        assert_eq!(
            split_url("http://127.0.0.1:8080").unwrap(),
            (false, "127.0.0.1".into(), 8080, String::new())
        );
        assert!(split_url("ftp://h").is_err());
        assert!(split_url("https://u:p@h/").is_err());
    }

    #[test]
    fn chunked_bodies_are_decoded() {
        let raw = b"4\r\nWiki\r\n5\r\npedia\r\n0\r\n\r\n".to_vec();
        let mut c = Chunked {
            r: BufReader::new(&raw[..]),
            left: 0,
            done: false,
        };
        let mut out = String::new();
        c.read_to_string(&mut out).unwrap();
        assert_eq!(out, "Wikipedia");
    }
}
