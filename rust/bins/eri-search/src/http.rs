// SPDX-License-Identifier: MPL-2.0
//! The outgoing HTTP client: one connection per request (HTTP/1.1, `Connection: close`), rustls with the web PKI roots for `https`,
//! a deadline for the whole exchange, a cap on the answer, no redirects, no retries. The target is a [`Base`] taken from the operator's
//! config, never from a request.

use crate::providers::HttpReq;
use http_body_util::{BodyExt, Full};
use hyper::Request;
use hyper_util::rt::TokioIo;
use rustls::pki_types::ServerName;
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

#[derive(Clone)]
pub struct Client {
    tls: Arc<rustls::ClientConfig>,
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
        Client { tls: Arc::new(cfg) }
    }

    /// One exchange, bounded by `timeout` as a whole.
    pub async fn send(
        &self,
        base: &Base,
        req: HttpReq,
        timeout: Duration,
    ) -> Result<(u16, Vec<u8>), TransportError> {
        tokio::time::timeout(timeout, self.exchange(base, req))
            .await
            .unwrap_or(Err(TransportError::Timeout))
    }

    async fn exchange(&self, base: &Base, req: HttpReq) -> Result<(u16, Vec<u8>), TransportError> {
        let tcp = TcpStream::connect((base.host.as_str(), base.port))
            .await
            .map_err(|_| TransportError::Connect)?;
        let _ = tcp.set_nodelay(true);
        if base.tls {
            let name = ServerName::try_from(base.host.clone()).map_err(|_| TransportError::Tls)?;
            let s = TlsConnector::from(self.tls.clone())
                .connect(name, tcp)
                .await
                .map_err(|_| TransportError::Tls)?;
            run(TokioIo::new(s), base, req).await
        } else {
            run(TokioIo::new(tcp), base, req).await
        }
    }
}

async fn run<T>(io: T, base: &Base, req: HttpReq) -> Result<(u16, Vec<u8>), TransportError>
where
    T: hyper::rt::Read + hyper::rt::Write + Unpin + Send + 'static,
{
    let (mut sender, conn) = hyper::client::conn::http1::handshake(io)
        .await
        .map_err(|_| TransportError::Protocol)?;
    let driver = tokio::spawn(async move {
        let _ = conn.await;
    });
    let host = if (base.tls && base.port == 443) || (!base.tls && base.port == 80) {
        base.host.clone()
    } else {
        format!("{}:{}", base.host, base.port)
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
    let mut body = res.into_body();
    let mut out = Vec::new();
    while let Some(f) = body.frame().await {
        let f = f.map_err(|_| TransportError::Protocol)?;
        if let Some(d) = f.data_ref() {
            if out.len() + d.len() > MAX_BODY {
                driver.abort();
                return Err(TransportError::TooLarge);
            }
            out.extend_from_slice(d);
        }
    }
    driver.abort();
    Ok((status, out))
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
