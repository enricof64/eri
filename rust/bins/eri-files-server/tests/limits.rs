// SPDX-License-Identifier: MPL-2.0
//! Request limits: a stalled upload body is aborted, a slow non-upload request is cut, the worker counts are configurable.

use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use std::io::{Read, Write};
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};

struct Srv {
    addr: std::net::SocketAddr,
    tok: String,
    dir: PathBuf,
    app: Arc<App>,
    store: Arc<Store>,
    _rt: tokio::runtime::Runtime,
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn start(extra: &[(&str, &str)]) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-lim-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let mut env = vec![
        ("ERI_FILES_VOLUMES", vol.as_str()),
        ("ERI_FILES_RESERVE_MB", "0"),
    ];
    env.extend_from_slice(extra);
    let cfg = Config::from_source(&env[..]).unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    store
        .add_space("personal-alice", "personal", "alice", "main", None)
        .unwrap();
    let tok = eri_files_server::auth::new_token().unwrap();
    store.add_device("phone", "alice", &tok).unwrap();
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
    let a2 = app.clone();
    rt.spawn(async move {
        let _ = axum::serve(l, router(a2, true)).await;
    });
    Srv {
        addr,
        tok,
        dir,
        app,
        store,
        _rt: rt,
    }
}

fn raw(s: &Srv, head: &str, partial_body: &[u8], wait: Duration) -> (String, Duration) {
    let mut c = std::net::TcpStream::connect(s.addr).unwrap();
    c.set_read_timeout(Some(wait)).unwrap();
    c.write_all(head.as_bytes()).unwrap();
    c.write_all(partial_body).unwrap();
    let t = Instant::now();
    let mut buf = vec![0_u8; 4096];
    let n = c.read(&mut buf).unwrap_or(0);
    (String::from_utf8_lossy(&buf[..n]).into_owned(), t.elapsed())
}

#[test]
fn an_upload_body_that_stalls_is_aborted_and_leaves_nothing_staged() {
    let s = start(&[("ERI_FILES_BODY_IDLE_SECS", "1")]);
    let head = format!(
        "PUT /v1/files/personal-alice/content?path=slow.bin HTTP/1.1\\r\\nHost: x\\r\\nAuthorization: Bearer {}\\r\\nContent-Length: 100\\r\\n\\r\\n",
        s.tok
    )
    .replace("\\r\\n", "\r\n");
    let (resp, took) = raw(&s, &head, &[1_u8; 10], Duration::from_secs(8));
    assert!(resp.starts_with("HTTP/1.1 400"), "{resp}");
    assert!(took < Duration::from_secs(5), "{took:?}");
    assert!(
        s.store
            .lookup(
                s.store.space("personal-alice").unwrap().id,
                &["slow.bin".to_owned()]
            )
            .unwrap()
            .is_none()
    );
    let staged: Vec<_> = std::fs::read_dir(s.dir.join("vol/.eri/tmp"))
        .map(|rd| rd.flatten().collect())
        .unwrap_or_default();
    assert!(staged.is_empty(), "{staged:?}");
}

#[test]
fn a_slow_request_without_an_upload_is_cut_after_the_timeout() {
    let s = start(&[("ERI_FILES_REQUEST_TIMEOUT_SECS", "1")]);
    let sp = s.store.space("personal-alice").unwrap();
    let staged = s.store.stage_path(&sp);
    let img = image::RgbImage::from_pixel(20, 20, image::Rgb([1, 2, 3]));
    let mut out = std::io::Cursor::new(Vec::new());
    img.write_to(&mut out, image::ImageFormat::Png).unwrap();
    std::fs::write(&staged, out.into_inner()).unwrap();
    let uid = s
        .store
        .commit_put(
            &sp,
            &["p.png".to_owned()],
            &staged,
            &Put::new(&Base::Any, &Actor::new("t")),
        )
        .unwrap()
        .uid;
    s.app.media.test_delay_ms.store(3000, Ordering::SeqCst);
    let h = eri_files_core::model::hex(&uid);
    let id = format!(
        "{}-{}-{}-{}-{}",
        &h[..8],
        &h[8..12],
        &h[12..16],
        &h[16..20],
        &h[20..]
    );
    let head = format!(
        "GET /v1/files/personal-alice/items/{id}/thumb HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {}\r\n\r\n",
        s.tok
    );
    let (resp, took) = raw(&s, &head, b"", Duration::from_secs(8));
    assert!(resp.starts_with("HTTP/1.1 503"), "{resp}");
    assert!(took < Duration::from_millis(2500), "{took:?}");
}

#[test]
fn the_worker_counts_are_configurable_with_sensible_defaults() {
    let base = [("ERI_FILES_VOLUMES", "main=/srv/x")];
    let d = Config::from_source(&base[..]).unwrap();
    assert!(d.runtime_threads >= 2);
    assert_eq!(
        (d.blocking_threads, d.request_timeout_secs, d.body_idle_secs),
        (32, 120, 60)
    );
    let c = Config::from_source(
        &[
            ("ERI_FILES_VOLUMES", "main=/srv/x"),
            ("ERI_FILES_RUNTIME_THREADS", "6"),
            ("ERI_FILES_BLOCKING_THREADS", "64"),
        ][..],
    )
    .unwrap();
    assert_eq!((c.runtime_threads, c.blocking_threads), (6, 64));
}
