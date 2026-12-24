// SPDX-License-Identifier: MPL-2.0
//! The TLS side of the transport against a throw-away server on loopback with a throw-away certificate (invented names).
//! A certificate the client does not trust is refused with the code `tls` and nothing is sent; the right authority is accepted.
use eri_connect_http::HttpTransport;
use eri_pim_sync::transport::{ReadVerb, SyncRequest, SyncTransport};
use rustls::pki_types::{CertificateDer, PrivateKeyDer, pem::PemObject};
use std::io::{Read, Write};
use std::net::TcpListener;
use std::sync::Arc;
use std::time::Duration;

fn serve_tls(answer: &'static [u8]) -> (u16, String) {
    let ck = rcgen::generate_simple_self_signed(vec!["localhost".to_string()]).unwrap();
    let cert_pem = ck.cert.pem();
    let cert = CertificateDer::from_pem_slice(cert_pem.as_bytes()).unwrap();
    let key = PrivateKeyDer::from_pem_slice(ck.signing_key.serialize_pem().as_bytes()).unwrap();
    #[allow(deprecated)]
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let cfg = rustls::ServerConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(vec![cert], key)
        .unwrap();
    let cfg = Arc::new(cfg);
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    std::thread::spawn(move || {
        for _ in 0..2 {
            let Ok((tcp, _)) = l.accept() else { return };
            tcp.set_read_timeout(Some(Duration::from_secs(5))).ok();
            let conn = rustls::ServerConnection::new(cfg.clone()).unwrap();
            let mut s = rustls::StreamOwned::new(conn, tcp);
            let mut buf = [0u8; 4096];
            if s.read(&mut buf).unwrap_or(0) > 0 {
                s.write_all(answer).ok();
                s.conn.send_close_notify();
                s.flush().ok();
            }
        }
    });
    (port, cert_pem)
}

fn get(port: u16) -> SyncRequest {
    SyncRequest::read(
        ReadVerb::Get,
        format!("https://localhost:{port}/v1/x"),
        vec![("Authorization".into(), "Bearer invented".into())],
        vec![],
    )
}

#[test]
fn https_is_spoken_when_the_authority_is_trusted_and_refused_when_it_is_not() {
    let (port, pem) = serve_tls(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok");
    // not trusted: refused as `tls`
    let plain = HttpTransport::default();
    assert_eq!(plain.send(&get(port)).unwrap_err().0, "tls");
    // trusted through the private authority
    let t = HttpTransport {
        ca_pem: pem.into_bytes(),
        ..HttpTransport::default()
    };
    let r = t.send(&get(port)).unwrap();
    assert_eq!((r.status, r.body.as_slice()), (200, &b"ok"[..]));
}
