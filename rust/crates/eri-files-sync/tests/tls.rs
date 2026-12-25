// SPDX-License-Identifier: MPL-2.0
//! `https://` for the sync client against a REAL eri-files-server in this process, behind a small TLS-terminating proxy with a
//! throwaway certificate (the way Caddy sits in front of the server): the name is checked, an unknown authority is refused, a
//! trusted private authority works for plain calls, a resumable upload and a download.

use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use eri_sync_core::transport::{PutBase, TErr, Transport};
use eri_sync_core::types::Hash;
use eri_sync_fs::http::HttpTransport;
use rustls::pki_types::{PrivateKeyDer, pem::PemObject};
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};

struct Srv {
    base: String,
    store: Arc<Store>,
    token: String,
    dir: PathBuf,
    _rt: tokio::runtime::Runtime,
}
impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn tmpdir(tag: &str) -> PathBuf {
    static N: AtomicUsize = AtomicUsize::new(0);
    let p = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erifsync-{tag}-{}-{}",
            std::process::id(),
            N.fetch_add(1, Ordering::Relaxed)
        ));
    let _ = std::fs::remove_dir_all(&p);
    std::fs::create_dir_all(&p).unwrap();
    p
}

fn start() -> Srv {
    let dir = tmpdir("srv");
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let map = dir.join("identity.json");
    std::fs::write(&map, r#"{"alice@example.com":"alice"}"#).unwrap();
    let mapp = map.display().to_string();
    let cfg = Config::from_source(
        &[
            ("ERI_FILES_IDENTITY_MAP_FILE", mapp.as_str()),
            ("ERI_FILES_VOLUMES", vol.as_str()),
            ("ERI_FILES_RESERVE_MB", "0"),
        ][..],
    )
    .unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    store
        .add_space("personal-alice", "personal", "alice", "main", None)
        .unwrap();
    let token = eri_files_server::auth::new_token().unwrap();
    store.add_device("alice-laptop", "alice", &token).unwrap();
    let app = Arc::new(App::new(store.clone(), cfg, Default::default()));
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .unwrap();
    let l = rt
        .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
        .unwrap();
    let addr = l.local_addr().unwrap();
    rt.spawn(async move {
        let _ = axum::serve(l, router(app, true)).await;
    });
    Srv {
        base: format!("http://{addr}"),
        store,
        token,
        dir,
        _rt: rt,
    }
}

impl Srv {
    /// A write by "another device", through the same sealed API.
    fn put(&self, path: &str, data: &[u8]) {
        let sp = self.store.space("personal-alice").unwrap();
        let st = self.store.stage_path(&sp);
        std::fs::write(&st, data).unwrap();
        let rel: Vec<String> = path.split('/').map(str::to_owned).collect();
        for n in 1..rel.len() {
            let _ = self
                .store
                .commit_mkdir(&sp, &rel[..n], &Actor::new("other")); // exists already: fine
        }
        self.store
            .commit_put(&sp, &rel, &st, &Put::new(&Base::Any, &Actor::new("other")))
            .unwrap();
    }
}

/// A TLS front for `backend` (a loopback address): one request per connection, as the client sends them (`Connection: close`).
#[allow(deprecated)] // ring's default provider, as the client uses
fn tls_front(backend: String, cert_pem: String, key_pem: String) -> u16 {
    let certs: Vec<_> = rustls::pki_types::CertificateDer::pem_slice_iter(cert_pem.as_bytes())
        .map(|c| c.unwrap())
        .collect();
    let key = PrivateKeyDer::from_pem_slice(key_pem.as_bytes()).unwrap();
    let cfg = Arc::new(
        rustls::ServerConfig::builder_with_provider(Arc::new(
            rustls::crypto::ring::default_provider(),
        ))
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(certs, key)
        .unwrap(),
    );
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    std::thread::spawn(move || {
        for tcp in l.incoming().flatten() {
            let (cfg, backend) = (cfg.clone(), backend.clone());
            std::thread::spawn(move || {
                let conn = rustls::ServerConnection::new(cfg).unwrap();
                let mut tls = rustls::StreamOwned::new(conn, tcp);
                // the request: head, then Content-Length bytes
                let mut req = Vec::new();
                let mut b = [0u8; 8192];
                let head_end = loop {
                    let n = match tls.read(&mut b) {
                        Ok(0) | Err(_) => return, // a client that refused the certificate
                        Ok(n) => n,
                    };
                    req.extend_from_slice(&b[..n]);
                    if let Some(i) = req.windows(4).position(|w| w == b"\r\n\r\n") {
                        break i + 4;
                    }
                };
                let head = String::from_utf8_lossy(&req[..head_end]).to_lowercase();
                let want: usize = head
                    .lines()
                    .find_map(|l| l.strip_prefix("content-length:"))
                    .and_then(|v| v.trim().parse().ok())
                    .unwrap_or(0);
                while req.len() < head_end + want {
                    let n = tls.read(&mut b).unwrap();
                    if n == 0 {
                        break;
                    }
                    req.extend_from_slice(&b[..n]);
                }
                let mut up = TcpStream::connect(&backend).unwrap();
                up.write_all(&req).unwrap();
                let mut resp = Vec::new();
                up.read_to_end(&mut resp).unwrap();
                tls.write_all(&resp).unwrap();
                tls.flush().unwrap();
                tls.conn.send_close_notify();
                let _ = tls.flush();
            });
        }
    });
    port
}

struct Front {
    port: u16,
    cert_pem: String,
}

fn front(s: &Srv) -> Front {
    let ck = rcgen::generate_simple_self_signed(vec!["localhost".to_owned()]).unwrap();
    let cert_pem = ck.cert.pem();
    let port = tls_front(
        s.base.trim_start_matches("http://").to_owned(),
        cert_pem.clone(),
        ck.signing_key.serialize_pem(),
    );
    Front { port, cert_pem }
}

/// A failure of the TLS handshake itself, not a missing server: the front is up and answered, the client said no.
fn refused_by_tls<T: std::fmt::Debug>(r: Result<T, TErr>) {
    match r {
        Err(TErr::Net(m)) => {
            assert!(
                !m.contains("refused") && !m.contains("No such"),
                "that is not a handshake failure: {m}"
            );
            assert!(
                m.to_lowercase().contains("certificate") || m.contains("invalid peer"),
                "unexpected failure: {m}"
            );
        }
        other => panic!("expected a refused certificate, got {other:?}"),
    }
}

fn bytes(n: usize) -> Vec<u8> {
    (0..n).map(|i| (i * 31 % 251) as u8).collect()
}

#[test]
fn a_trusted_private_authority_works_for_listing_download_and_resumable_upload() {
    let s = start();
    s.put("hello.txt", b"hello over tls");
    let f = front(&s);
    let url = format!("https://localhost:{}", f.port);
    let mut t = HttpTransport::new(&url, "personal-alice", &s.token)
        .unwrap()
        .with_ca_pem(f.cert_pem.as_bytes())
        .unwrap();
    let head = t.head().expect("head over tls");
    let page = t.list(&head.root, None).unwrap();
    let item = page
        .items
        .iter()
        .find(|i| i.name == "hello.txt")
        .expect("the file");
    let mut got = Vec::new();
    t.get(&item.id, &mut got).unwrap();
    assert_eq!(got, b"hello over tls");
    // a resumable upload (every file, 700 bytes at a time) through the same TLS front
    t.resume_threshold = 1;
    t.resume_chunk = 700;
    let data = bytes(5_000);
    let id = format!("00000000-0000-4000-8000-{:012}", 7);
    let up = t
        .put(
            &id,
            "up.bin",
            &PutBase::Create,
            &Hash::of(&data),
            data.len() as u64,
            &mut &data[..],
        )
        .expect("upload over tls");
    assert_eq!(up.hash, Some(Hash::of(&data)));
}

#[test]
fn an_unknown_authority_is_refused() {
    let s = start();
    let f = front(&s);
    // the certificate is not trusted: the handshake fails and the answer is "no connection", never data
    let mut t = HttpTransport::new(
        &format!("https://localhost:{}", f.port),
        "personal-alice",
        &s.token,
    )
    .unwrap();
    refused_by_tls(t.head());
}

#[test]
fn a_certificate_for_another_name_is_refused() {
    let s = start();
    let f = front(&s);
    // the authority IS trusted, but the address names 127.0.0.1 and the certificate says localhost
    let mut t = HttpTransport::new(
        &format!("https://127.0.0.1:{}", f.port),
        "personal-alice",
        &s.token,
    )
    .unwrap()
    .with_ca_pem(f.cert_pem.as_bytes())
    .unwrap();
    refused_by_tls(t.head());
}

#[test]
fn a_bad_ca_file_is_an_error_not_a_silent_fallback() {
    let t = HttpTransport::new("https://localhost:1", "x", "t").unwrap();
    assert!(t.with_ca_pem(b"not a certificate").is_err());
    // and plain http keeps working with the same call
    let t = HttpTransport::new("http://localhost:1", "x", "t").unwrap();
    assert!(t.with_ca_pem(b"anything").is_ok());
}

#[test]
fn plain_http_is_only_for_this_machine() {
    for ok in [
        "http://localhost:1",
        "http://127.0.0.1:8081",
        "http://[::1]:8081",
        "https://files.example.org",
    ] {
        assert!(HttpTransport::new(ok, "x", "t").is_ok(), "{ok}");
    }
    for bad in [
        "http://192.0.2.7:8081",
        "http://files.example.org",
        "http://10.0.0.5",
        "http://0.0.0.0:80",
    ] {
        let e = HttpTransport::new(bad, "x", "t").err().unwrap_or_default();
        assert!(e.contains("https://"), "{bad}: {e}");
    }
}
