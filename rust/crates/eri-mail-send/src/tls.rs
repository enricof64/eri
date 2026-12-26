// SPDX-License-Identifier: MPL-2.0
//! The TLS connector of the SMTP sender: rustls with the `ring` provider (TLS 1.2 and 1.3, the web PKI roots of `webpki-roots`).
//! A certificate or handshake failure is `InvalidData`, which the sender reports as the final `mail.tls_failed` (a bad certificate
//! does not heal by retrying); a failure to reach the host stays the retryable `mail.unreachable`.
use crate::sender::BoxFut;
use crate::smtp::{Connector, Stream};
use rustls::pki_types::ServerName;
use std::io;
use std::sync::Arc;
use tokio_rustls::TlsConnector;

pub struct RustlsConnector {
    cfg: Arc<rustls::ClientConfig>,
}

impl RustlsConnector {
    /// The public web PKI.
    pub fn webpki() -> Self {
        Self::with_roots(rustls::RootCertStore::from_iter(
            webpki_roots::TLS_SERVER_ROOTS.iter().cloned(),
        ))
    }

    /// Only these roots (a private CA, or a test).
    pub fn with_roots(roots: rustls::RootCertStore) -> Self {
        // deprecated upstream only because `ring` has no post-quantum key exchange; aws-lc would, but its build brings OpenSSL-licensed
        // code that deny.toml does not allow. Classical X25519/P-256 is what mail servers speak today.
        #[allow(deprecated)]
        let provider = Arc::new(rustls::crypto::ring::default_provider());
        let cfg = rustls::ClientConfig::builder_with_provider(provider)
            .with_safe_default_protocol_versions()
            .expect("ring supports the default protocol versions")
            .with_root_certificates(roots)
            .with_no_client_auth();
        RustlsConnector { cfg: Arc::new(cfg) }
    }

    async fn wrap(&self, host: &str, s: Box<dyn Stream>) -> io::Result<Box<dyn Stream>> {
        let name = ServerName::try_from(host.to_string())
            .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "name"))?;
        let t = TlsConnector::from(self.cfg.clone())
            .connect(name, s)
            .await
            .map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))?;
        Ok(Box::new(t))
    }
}

impl Connector for RustlsConnector {
    fn connect<'a>(
        &'a self,
        host: &'a str,
        port: u16,
        implicit_tls: bool,
    ) -> BoxFut<'a, io::Result<Box<dyn Stream>>> {
        Box::pin(async move {
            let tcp: Box<dyn Stream> =
                Box::new(tokio::net::TcpStream::connect((host, port)).await?);
            if implicit_tls {
                self.wrap(host, tcp).await
            } else {
                Ok(tcp)
            }
        })
    }

    fn upgrade<'a>(
        &'a self,
        host: &'a str,
        s: Box<dyn Stream>,
    ) -> BoxFut<'a, io::Result<Box<dyn Stream>>> {
        Box::pin(self.wrap(host, s))
    }
}
