// SPDX-License-Identifier: MPL-2.0
//! The C ABI driven in the order the Swift wrapper will call it (open, refresh, children of the root, fetch,
//! changes since an anchor, close) against a REAL eri-files-server running in this process, with invented data.
//! The exports are called as C would: with C strings in, JSON strings out, freed with `eri_fs_free_string`.

use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use eri_files_sync_ffi::*;
use serde_json::{Value, json};
use std::ffi::{CStr, CString};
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

/// Call an export that returns a JSON string, parse it and free it, as the Swift wrapper does.
fn call(p: *mut std::ffi::c_char) -> (Value, String) {
    assert!(!p.is_null());
    // SAFETY: `p` was just returned by the library, and is freed exactly once below.
    let text = unsafe { CStr::from_ptr(p) }.to_str().unwrap().to_owned();
    // SAFETY: as above.
    unsafe { eri_fs_free_string(p) };
    (serde_json::from_str(&text).unwrap(), text)
}
fn c(s: &str) -> CString {
    CString::new(s).unwrap()
}
fn ok(v: &Value) -> &Value {
    assert_eq!(v["ok"], json!(true), "{v}");
    v
}
fn open(srv: &Srv, index: &std::path::Path) -> (u64, String) {
    let cfg = json!({"server": srv.base, "space": "personal-alice", "token": srv.token,
        "index_path": index.display().to_string()});
    // SAFETY: a valid NUL-terminated string.
    let (v, text) = call(unsafe { eri_fs_open(c(&cfg.to_string()).as_ptr()) });
    (ok(&v)["handle"].as_u64().unwrap(), text)
}

#[test]
fn the_swift_call_order_end_to_end() {
    let srv = start();
    srv.put("Docs/a.txt", b"alpha");
    srv.put("b.txt", b"bravo bravo");
    assert_eq!(eri_fs_abi_version(), ABI_VERSION);
    let idx = srv.dir.join("domain-personal-alice").join("index.sqlite");
    let (h, open_text) = open(&srv, &idx);
    let mut all = open_text;

    let (v, t) = call(eri_fs_refresh(h));
    all += &t;
    assert_eq!(ok(&v)["full"], json!(true));
    let anchor = v["anchor"].as_i64().unwrap();
    assert!(anchor > 0);

    // the root container, then its children (a page at a time)
    // SAFETY (all calls below): valid NUL-terminated strings.
    let (v, t) = call(unsafe { eri_fs_item(h, c("root").as_ptr()) });
    all += &t;
    assert_eq!(ok(&v)["item"]["is_dir"], json!(true));
    assert_eq!(v["item"]["parent"], Value::Null);
    let (v, t) = call(unsafe { eri_fs_children(h, c("root").as_ptr(), 0, 1) });
    all += &t;
    assert_eq!(ok(&v)["total"], json!(2));
    assert_eq!(v["items"].as_array().unwrap().len(), 1);
    let (v, t) = call(unsafe { eri_fs_children(h, c("root").as_ptr(), 1, 10) });
    all += &t;
    let second = v["items"][0].clone();
    assert_eq!(second["name"], json!("b.txt"));
    assert_eq!(second["size"], json!(11));

    // fetch: bytes and hash
    let dest = srv.dir.join("b.txt");
    let id = second["id"].as_str().unwrap();
    let (v, t) =
        call(unsafe { eri_fs_fetch(h, c(id).as_ptr(), c(dest.to_str().unwrap()).as_ptr()) });
    all += &t;
    assert_eq!(ok(&v)["size"], json!(11));
    assert_eq!(v["hash"], second["hash"]);
    assert_eq!(std::fs::read(&dest).unwrap(), b"bravo bravo");

    // another device writes; refresh; the anchor answers exactly that change
    srv.put("c.txt", b"new");
    let (v, _) = call(eri_fs_refresh(h));
    assert_eq!(ok(&v)["full"], json!(false));
    let (v, t) = call(eri_fs_changes_since(h, anchor));
    all += &t;
    assert_eq!(ok(&v)["expired"], json!(false));
    assert_eq!(v["changes"].as_array().unwrap().len(), 1);
    assert_eq!(v["changes"][0]["kind"], json!("upsert"));
    let (v, _) = call(eri_fs_current_anchor(h));
    assert_eq!(
        v["anchor"],
        ok(&call(eri_fs_changes_since(h, anchor)).0)["anchor"]
    );

    // an anchor from the future (or lost) is "expired": the system must enumerate again
    let (v, _) = call(eri_fs_changes_since(h, 1_000_000));
    assert_eq!(ok(&v)["expired"], json!(true));

    // a folder has no content; an unknown item is not found
    let docs = call(unsafe { eri_fs_children(h, c("root").as_ptr(), 0, 10) }).0["items"][0]["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let (v, _) = call(unsafe { eri_fs_fetch(h, c(&docs).as_ptr(), c("/nonexistent/x").as_ptr()) });
    assert_eq!(v["error"]["code"], json!("not_a_file"));
    let (v, _) = call(unsafe { eri_fs_item(h, c("no-such-id").as_ptr()) });
    assert_eq!(v["error"]["code"], json!("not_found"));

    // the token never leaves
    assert!(!all.contains(&srv.token), "token leaked in output");

    // close, then the handle is dead (an error, not undefined behaviour); closing twice is fine
    ok(&call(eri_fs_close(h)).0);
    assert_eq!(
        call(eri_fs_current_anchor(h)).0["error"]["code"],
        json!("bad_handle")
    );
    ok(&call(eri_fs_close(h)).0);
}

#[test]
fn bad_input_is_an_error_never_a_crash() {
    // SAFETY: null is part of the contract (an error), the others are valid strings.
    unsafe {
        assert_eq!(
            call(eri_fs_open(std::ptr::null())).0["error"]["code"],
            json!("bad_argument")
        );
        assert_eq!(
            call(eri_fs_open(c("not json").as_ptr())).0["error"]["code"],
            json!("bad_config")
        );
        assert_eq!(
            call(eri_fs_open(c("{}").as_ptr())).0["error"]["code"],
            json!("bad_config")
        );
        let bad = [0xffu8, 0];
        assert_eq!(
            call(eri_fs_open(bad.as_ptr().cast())).0["error"]["code"],
            json!("bad_argument")
        );
        assert_eq!(
            call(eri_fs_item(999_999, c("root").as_ptr())).0["error"]["code"],
            json!("bad_handle")
        );
        assert_eq!(
            call(eri_fs_item(1, std::ptr::null())).0["error"]["code"],
            json!("bad_handle")
        );
        eri_fs_free_string(std::ptr::null_mut());
    }
}

#[test]
fn a_dead_server_is_offline_and_the_token_stays_secret() {
    let dir = tmpdir("dead");
    let token = "erif_SECRET_TOKEN_VALUE";
    let cfg = json!({"server": "http://127.0.0.1:1", "space": "x", "token": token,
        "index_path": dir.join("i.sqlite").display().to_string()});
    // SAFETY: valid string.
    let (v, t) = call(unsafe { eri_fs_open(c(&cfg.to_string()).as_ptr()) });
    let h = ok(&v)["handle"].as_u64().unwrap();
    let (v, t2) = call(eri_fs_refresh(h));
    assert!(
        matches!(v["error"]["code"].as_str(), Some("offline" | "transport")),
        "{v}"
    );
    assert!(!t.contains(token) && !t2.contains(token));
    call(eri_fs_close(h));
    let _ = std::fs::remove_dir_all(dir);
}

/// Every `extern "C"` function of the library is declared in the header, and the header declares nothing else.
#[test]
fn the_header_and_the_exports_agree() {
    let lib = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/src/lib.rs")).unwrap();
    let header = std::fs::read_to_string(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/include/eri_files_sync.h"
    ))
    .unwrap();
    let mut exports: Vec<String> = lib
        .lines()
        .filter(|l| l.contains("extern \"C\" fn "))
        .map(|l| {
            let rest = l.split("extern \"C\" fn ").nth(1).unwrap();
            rest.split('(').next().unwrap().to_owned()
        })
        .collect();
    exports.sort();
    let mut declared: Vec<String> = header
        .lines()
        .filter(|l| {
            !l.starts_with(' ') && !l.starts_with('/') && l.contains("eri_fs_") && l.contains('(')
        })
        .map(|l| {
            let before = l.split('(').next().unwrap();
            before.rsplit(['*', ' ']).next().unwrap().to_owned()
        })
        .collect();
    declared.sort();
    assert_eq!(exports, declared);
    assert_eq!(exports.len(), 10);
}
