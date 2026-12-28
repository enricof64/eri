// SPDX-License-Identifier: MPL-2.0
//! What a WebDAV editor app needs from the server, over real HTTP: Basic auth with an app password, `ETag` and
//! `If-Match` (412 on a stale write), one new version per PUT, `LOCK` / `UNLOCK` with the `If` header, `Range`,
//! the properties a file browser reads, and the quota properties. All names and bytes are invented.

use eri_files_core::httpc;
use eri_files_core::{Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

struct Srv {
    base: String,
    store: Arc<Store>,
    dir: PathBuf,
    basic: String,
    _rt: tokio::runtime::Runtime,
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn b64(data: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut o = String::new();
    for c in data.chunks(3) {
        let n = (u32::from(c[0]) << 16)
            | (u32::from(*c.get(1).unwrap_or(&0)) << 8)
            | u32::from(*c.get(2).unwrap_or(&0));
        for i in 0..4 {
            if i <= c.len() {
                o.push(T[((n >> (18 - 6 * i)) & 63) as usize] as char);
            } else {
                o.push('=');
            }
        }
    }
    o
}

fn start(quota: Option<u64>) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-dav-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let cfg = Config::from_source(
        &[
            ("ERI_FILES_VOLUMES", vol.as_str()),
            ("ERI_FILES_RESERVE_MB", "0"),
        ][..],
    )
    .unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    store
        .add_space("personal-nova", "personal", "nova", "main", quota)
        .unwrap();
    let tok = eri_files_server::auth::new_token().unwrap();
    store.add_device("nova-phone", "nova", &tok).unwrap();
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
        dir,
        // any user name, the device token as the password
        basic: format!("Basic {}", b64(format!("anyone:{tok}").as_bytes())),
        _rt: rt,
    }
}

const SP: &str = "/dav/personal-nova";

fn call(s: &Srv, method: &str, path: &str, extra: &[(&str, &str)], body: &[u8]) -> httpc::Resp {
    let mut h: Vec<(&str, &str)> = vec![("Authorization", &s.basic)];
    h.extend_from_slice(extra);
    httpc::request(
        method,
        &format!("{}{path}", s.base),
        &h,
        body,
        Duration::from_secs(30),
        8 * 1024 * 1024,
    )
    .unwrap()
}

fn etag(r: &httpc::Resp) -> String {
    r.header("etag").expect("etag header").to_owned()
}

fn versions_of(s: &Srv, name: &str) -> usize {
    let sp = s.store.space("personal-nova").unwrap();
    let m = s
        .store
        .lookup(sp.id, &[name.to_owned()])
        .unwrap()
        .expect("file exists");
    s.store.versions(m.id).unwrap().len()
}

#[test]
fn basic_auth_with_an_app_password_and_a_challenge_without() {
    let s = start(None);
    let r = httpc::request(
        "PROPFIND",
        &format!("{}{SP}/", s.base),
        &[("Depth", "0")],
        b"",
        Duration::from_secs(10),
        1 << 20,
    )
    .unwrap();
    assert_eq!(r.status, 401);
    assert!(r.header("www-authenticate").unwrap().starts_with("Basic"));
    assert_eq!(
        call(&s, "PROPFIND", &format!("{SP}/"), &[("Depth", "0")], b"").status,
        207
    );
    let bad = format!("Basic {}", b64(b"anyone:not-a-token"));
    let r = httpc::request(
        "PROPFIND",
        &format!("{}{SP}/", s.base),
        &[("Depth", "0"), ("Authorization", &bad)],
        b"",
        Duration::from_secs(10),
        1 << 20,
    )
    .unwrap();
    assert_eq!(r.status, 401);
}

#[test]
fn every_put_is_a_new_version_and_a_stale_if_match_is_412() {
    let s = start(None);
    let f = format!("{SP}/plan.docx");
    let r = call(&s, "PUT", &f, &[], b"one");
    assert_eq!(r.status, 201);
    let e1 = etag(&r);
    let r = call(&s, "PUT", &f, &[("If-Match", &e1)], b"two");
    assert_eq!(r.status, 204);
    let e2 = etag(&r);
    assert_ne!(e1, e2, "a new content has a new ETag");
    // the editor that still holds the first ETag must not overwrite
    assert_eq!(
        call(&s, "PUT", &f, &[("If-Match", &e1)], b"stale").status,
        412
    );
    assert_eq!(call(&s, "GET", &f, &[], b"").body, b"two");
    // a plain PUT (an app that sends no precondition) still works and keeps the old content as a version
    assert_eq!(call(&s, "PUT", &f, &[], b"three").status, 204);
    assert_eq!(versions_of(&s, "plan.docx"), 2);
    // create-only
    assert_eq!(
        call(&s, "PUT", &f, &[("If-None-Match", "*")], b"x").status,
        412
    );
    // a precondition on a file that does not exist
    assert_eq!(
        call(
            &s,
            "PUT",
            &format!("{SP}/none.docx"),
            &[("If-Match", "\"1-aa\"")],
            b"x"
        )
        .status,
        412
    );
}

const LOCK_BODY: &[u8] = br#"<?xml version="1.0"?><D:lockinfo xmlns:D="DAV:"><D:lockscope><D:exclusive/></D:lockscope><D:locktype><D:write/></D:locktype><D:owner>nova</D:owner></D:lockinfo>"#;

#[test]
fn lock_put_unlock_as_an_editor_does_it() {
    let s = start(None);
    let f = format!("{SP}/budget.xlsx");
    assert_eq!(call(&s, "PUT", &f, &[], b"v1").status, 201);
    let r = call(
        &s,
        "LOCK",
        &f,
        &[
            ("Content-Type", "application/xml"),
            ("Timeout", "Second-300"),
        ],
        LOCK_BODY,
    );
    assert_eq!(r.status, 200);
    let tok = r
        .header("lock-token")
        .unwrap()
        .trim_matches(|c| c == '<' || c == '>')
        .to_owned();
    assert!(String::from_utf8_lossy(&r.body).contains("lockdiscovery"));
    // whoever does not present the token is refused, the holder is not
    assert_eq!(call(&s, "PUT", &f, &[], b"no token").status, 423);
    let cond = format!("(<{tok}>)");
    assert_eq!(
        call(&s, "PUT", &f, &[("If", &cond)], b"v2 locked").status,
        204
    );
    // a refresh keeps the same token
    let r = call(
        &s,
        "LOCK",
        &f,
        &[("If", &cond), ("Timeout", "Second-300")],
        b"",
    );
    assert_eq!(r.status, 200);
    assert!(String::from_utf8_lossy(&r.body).contains(&tok));
    let lt = format!("<{tok}>");
    assert_eq!(
        call(&s, "UNLOCK", &f, &[("Lock-Token", &lt)], b"").status,
        204
    );
    assert_eq!(call(&s, "PUT", &f, &[], b"v3").status, 204);
    assert_eq!(call(&s, "GET", &f, &[], b"").body, b"v3");
}

#[test]
fn ranges_and_the_properties_a_file_browser_reads() {
    let s = start(None);
    assert_eq!(
        call(&s, "PUT", &format!("{SP}/notes.txt"), &[], b"0123456789").status,
        201
    );
    let r = call(
        &s,
        "GET",
        &format!("{SP}/notes.txt"),
        &[("Range", "bytes=2-5")],
        b"",
    );
    assert_eq!(r.status, 206);
    assert_eq!(r.body, b"2345");
    assert_eq!(r.header("content-range"), Some("bytes 2-5/10"));
    assert_eq!(r.header("accept-ranges"), Some("bytes"));
    let o = call(&s, "OPTIONS", &format!("{SP}/notes.txt"), &[], b"");
    let dav = o.header("dav").unwrap().to_owned();
    assert!(dav.contains('2'), "class 2 (locks) is advertised: {dav}");
    let r = call(&s, "PROPFIND", &format!("{SP}/"), &[("Depth", "1")], b"");
    assert_eq!(r.status, 207);
    let x = String::from_utf8_lossy(&r.body).into_owned();
    for p in [
        "getetag",
        "getcontentlength",
        "getlastmodified",
        "resourcetype",
        "getcontenttype",
        "supportedlock",
    ] {
        assert!(x.contains(p), "PROPFIND answers {p}");
    }
    assert!(x.contains("/dav/personal-nova/notes.txt"));
    // an unbounded walk is refused, not served
    assert_eq!(
        call(
            &s,
            "PROPFIND",
            &format!("{SP}/"),
            &[("Depth", "infinity")],
            b""
        )
        .status,
        403
    );
}

fn quota_body() -> &'static [u8] {
    br#"<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:quota-used-bytes/><d:quota-available-bytes/></d:prop></d:propfind>"#
}

#[test]
fn quota_properties_follow_the_space_quota() {
    let s = start(Some(1000));
    assert_eq!(
        call(&s, "PUT", &format!("{SP}/a.bin"), &[], &[7_u8; 100]).status,
        201
    );
    let r = call(
        &s,
        "PROPFIND",
        &format!("{SP}/"),
        &[("Depth", "0")],
        quota_body(),
    );
    assert_eq!(r.status, 207);
    let x = String::from_utf8_lossy(&r.body).into_owned();
    assert!(
        x.contains("<D:quota-used-bytes>100</D:quota-used-bytes>"),
        "{x}"
    );
    assert!(
        x.contains("<D:quota-available-bytes>900</D:quota-available-bytes>"),
        "{x}"
    );
}

#[test]
fn quota_without_a_limit_reports_used_and_no_available_figure() {
    let s = start(None);
    assert_eq!(
        call(&s, "PUT", &format!("{SP}/a.bin"), &[], &[7_u8; 40]).status,
        201
    );
    let r = call(
        &s,
        "PROPFIND",
        &format!("{SP}/"),
        &[("Depth", "0")],
        quota_body(),
    );
    let x = String::from_utf8_lossy(&r.body).into_owned();
    assert!(
        x.contains("<D:quota-used-bytes>40</D:quota-used-bytes>"),
        "{x}"
    );
    assert!(!x.contains("<D:quota-available-bytes>"), "{x}");
}
