// SPDX-License-Identifier: MPL-2.0
//! The outgoing HTTP client: one connection per request (HTTP/1.1, `Connection: close`), rustls with the web PKI roots for `https`,
//! a deadline for the whole exchange, a cap on the answer, no redirects, no retries. The target is a [`Base`] taken from the operator's
//! config, never from a request.

use crate::providers::HttpReq;
use http_body_util::{BodyExt, Full};
use hyper::Request;
use hyper_util::rt::TokioIo;
use rustls::pki_types::ServerName;
use std::future::Future;
use std::net::IpAddr;
use std::pin::Pin;
use std::sync::Arc;
use std::time::Duration;
use tokio::net::TcpStream;
use tokio_rustls::TlsConnector;

/// Largest answer read from a provider.
pub const MAX_BODY: usize = 2 * 1024 * 1024;

/// `scheme://host[:port][/prefix]`, parsed once at start-up.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Base {
    pub tls: bool,
    pub host: String,
    pub port: u16,
    pub prefix: String,
}

impl Base {
    pub fn parse(s: &str) -> Result<Base, String> {
        let (tls, rest) = if let Some(r) = s.strip_prefix("https://") {
            (true, r)
        } else if let Some(r) = s.strip_prefix("http://") {
            (false, r)
        } else {
            return Err("must start with http:// or https://".into());
        };
        if rest.contains(['?', '#', '@', ' ']) {
            return Err("must not carry a query, a fragment or credentials".into());
        }
        let (auth, prefix) = match rest.find('/') {
            Some(i) => (&rest[..i], rest[i..].trim_end_matches('/').to_string()),
            None => (rest, String::new()),
        };
        let (host, port) = match auth.rsplit_once(':') {
            Some((h, p)) if !h.ends_with(']') || h.starts_with('[') => {
                (h, p.parse::<u16>().map_err(|_| "the port is not a number")?)
            }
            _ => (auth, if tls { 443 } else { 80 }),
        };
        let host = host.trim_start_matches('[').trim_end_matches(']');
        if host.is_empty() {
            return Err("has no host".into());
        }
        Ok(Base {
            tls,
            host: host.to_string(),
            port,
            prefix,
        })
    }

    /// Plain http is allowed only for a loopback host (a test, a sidecar) or when the operator says the host is on a private network.
    pub fn is_loopback(&self) -> bool {
        self.host == "localhost"
            || self
                .host
                .parse::<std::net::IpAddr>()
                .is_ok_and(|a| a.is_loopback())
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TransportError {
    Connect,
    Tls,
    Timeout,
    Protocol,
    TooLarge,
}

/// How a pinned address is connected to. The real one dials the address; a test one can send it to a fake server.
pub trait Dialer: Send + Sync {
    fn dial<'a>(
        &'a self,
        ip: IpAddr,
        port: u16,
    ) -> Pin<Box<dyn Future<Output = std::io::Result<TcpStream>> + Send + 'a>>;
}

pub struct Direct;

impl Dialer for Direct {
    fn dial<'a>(
        &'a self,
        ip: IpAddr,
        port: u16,
    ) -> Pin<Box<dyn Future<Output = std::io::Result<TcpStream>> + Send + 'a>> {
        Box::pin(async move { TcpStream::connect((ip, port)).await })
    }
}

/// An answer with the few headers the fetcher reads.
#[derive(Debug)]
pub struct Reply {
    pub status: u16,
    /// lowercase name, value; only content-type, content-encoding, location
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
    pub truncated: bool,
}

impl Reply {
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k == name)
            .map(|(_, v)| v.as_str())
    }
}

#[derive(Clone)]
pub struct Client {
    tls: Arc<rustls::ClientConfig>,
    dialer: Arc<dyn Dialer>,
}

impl Default for Client {
    fn default() -> Self {
        Self::new()
    }
}

impl Client {
    pub fn new() -> Self {
        // deprecated upstream only because `ring` has no post-quantum key exchange (see eri-mail-send's tls.rs for the reason)
        #[allow(deprecated)]
        let provider = Arc::new(rustls::crypto::ring::default_provider());
        let cfg = rustls::ClientConfig::builder_with_provider(provider)
            .with_safe_default_protocol_versions()
            .expect("ring supports the default protocol versions")
            .with_root_certificates(rustls::RootCertStore::from_iter(
                webpki_roots::TLS_SERVER_ROOTS.iter().cloned(),
            ))
            .with_no_client_auth();
        Client {
            tls: Arc::new(cfg),
            dialer: Arc::new(Direct),
        }
    }

    /// The same client, connecting through `d` (tests).
    pub fn with_dialer(mut self, d: Arc<dyn Dialer>) -> Self {
        self.dialer = d;
        self
    }

    /// One exchange with a provider, bounded by `timeout` as a whole. The host is resolved by the system: the target comes from the
    /// operator's configuration, never from a request.
    pub async fn send(
        &self,
        base: &Base,
        req: HttpReq,
        timeout: Duration,
    ) -> Result<(u16, Vec<u8>), TransportError> {
        let r = tokio::time::timeout(timeout, self.exchange(base, None, req, MAX_BODY, false))
            .await
            .unwrap_or(Err(TransportError::Timeout))?;
        Ok((r.status, r.body))
    }

    /// One exchange with an address that was checked and is pinned: the connection goes to `ip`, the name is only used for the
    /// `Host` header and for the certificate. Up to `max_body` bytes of the body are kept; `truncated` says there was more.
    pub async fn fetch_pinned(
        &self,
        base: &Base,
        ip: IpAddr,
        req: HttpReq,
        timeout: Duration,
        max_body: usize,
    ) -> Result<Reply, TransportError> {
        tokio::time::timeout(timeout, self.exchange(base, Some(ip), req, max_body, true))
            .await
            .unwrap_or(Err(TransportError::Timeout))
    }

    async fn exchange(
        &self,
        base: &Base,
        pin: Option<IpAddr>,
        req: HttpReq,
        max_body: usize,
        truncate: bool,
    ) -> Result<Reply, TransportError> {
        let tcp = match pin {
            Some(ip) => self.dialer.dial(ip, base.port).await,
            None => TcpStream::connect((base.host.as_str(), base.port)).await,
        }
        .map_err(|_| TransportError::Connect)?;
        let _ = tcp.set_nodelay(true);
        if base.tls {
            let name = ServerName::try_from(base.host.clone()).map_err(|_| TransportError::Tls)?;
            let s = TlsConnector::from(self.tls.clone())
                .connect(name, tcp)
                .await
                .map_err(|_| TransportError::Tls)?;
            run(TokioIo::new(s), base, req, max_body, truncate).await
        } else {
            run(TokioIo::new(tcp), base, req, max_body, truncate).await
        }
    }
}

async fn run<T>(
    io: T,
    base: &Base,
    req: HttpReq,
    max_body: usize,
    truncate: bool,
) -> Result<Reply, TransportError>
where
    T: hyper::rt::Read + hyper::rt::Write + Unpin + Send + 'static,
{
    let (mut sender, conn) = hyper::client::conn::http1::handshake(io)
        .await
        .map_err(|_| TransportError::Protocol)?;
    let driver = tokio::spawn(async move {
        let _ = conn.await;
    });
    // an IPv6 literal goes in brackets in a Host header
    let name = if base.host.contains(':') {
        format!("[{}]", base.host)
    } else {
        base.host.clone()
    };
    let host = if (base.tls && base.port == 443) || (!base.tls && base.port == 80) {
        name
    } else {
        format!("{name}:{}", base.port)
    };
    let mut b = Request::builder()
        .method(req.method)
        .uri(format!("{}{}", base.prefix, req.path))
        .header("Host", host)
        .header("Connection", "close")
        .header("User-Agent", "eri-search")
        .header("Accept-Encoding", "identity");
    for (k, v) in &req.headers {
        b = b.header(*k, v.as_str());
    }
    let body = bytes::Bytes::from(req.body.unwrap_or_default());
    let r = b
        .body(Full::new(body))
        .map_err(|_| TransportError::Protocol)?;
    let res = sender
        .send_request(r)
        .await
        .map_err(|_| TransportError::Protocol)?;
    let status = res.status().as_u16();
    let headers: Vec<(String, String)> = ["content-type", "content-encoding", "location"]
        .iter()
        .filter_map(|n| {
            res.headers()
                .get(*n)
                .and_then(|v| v.to_str().ok())
                .map(|v| (n.to_string(), v.to_string()))
        })
        .collect();
    let mut body = res.into_body();
    let mut out = Vec::new();
    let mut truncated = false;
    while let Some(f) = body.frame().await {
        let f = f.map_err(|_| TransportError::Protocol)?;
        if let Some(d) = f.data_ref() {
            if out.len() + d.len() > max_body {
                if !truncate {
                    driver.abort();
                    return Err(TransportError::TooLarge);
                }
                out.extend_from_slice(&d[..max_body - out.len()]);
                truncated = true;
                break;
            }
            out.extend_from_slice(d);
        }
    }
    driver.abort();
    Ok(Reply {
        status,
        headers,
        body: out,
        truncated,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base_urls() {
        let b = Base::parse("https://api.example.org").unwrap();
        assert_eq!((b.tls, b.port, b.prefix.as_str()), (true, 443, ""));
        let b = Base::parse("http://searxng:8080/").unwrap();
        assert_eq!((b.tls, b.host.as_str(), b.port), (false, "searxng", 8080));
        let b = Base::parse("http://127.0.0.1:9/pre/").unwrap();
        assert!(b.is_loopback());
        assert_eq!(b.prefix, "/pre");
        assert!(Base::parse("ftp://x").is_err());
        assert!(Base::parse("https://u:p@x").is_err());
        assert!(Base::parse("https://x/?a=1").is_err());
        assert!(
            !Base::parse("http://[2001:db8::1]:80")
                .unwrap()
                .is_loopback()
        );
    }
}
