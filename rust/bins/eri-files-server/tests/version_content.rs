// SPDX-License-Identifier: MPL-2.0
#![allow(dead_code)]
//! Downloading the content of an earlier version over real HTTP: roles, Range, hash, purged versions, other spaces.

use eri_files_core::httpc;
use eri_files_core::members::Role;
use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use serde_json::Value;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

struct Srv {
    base: String,
    store: Arc<Store>,
    dir: PathBuf,
    alice: String,
    bob: String,
    carol: String,
    _rt: tokio::runtime::Runtime,
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn start(sharing: bool) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-fs-{}-{}",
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
    if sharing {
        env.push(("ERI_FILES_FOLDER_SHARING", "1"));
    }
    let cfg = Config::from_source(&env[..]).unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    for (n, scope) in [("personal-alice", "alice"), ("personal-bob", "bob")] {
        store.add_space(n, "personal", scope, "main", None).unwrap();
    }
    store
        .add_space("archive-alice", "personal", "alice", "main", None)
        .unwrap();
    let tok = |name: &str, scope: &str| {
        let t = eri_files_server::auth::new_token().unwrap();
        store.add_device(name, scope, &t).unwrap();
        t
    };
    let (alice, bob, carol) = (
        tok("alice-phone", "alice"),
        tok("bob-phone", "bob"),
        tok("carol-phone", "carol"),
    );
    let app = Arc::new(App::new(store.clone(), cfg, Default::default()));
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(4)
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
        base: format!("http://{addr}"),
        store,
        dir,
        alice,
        bob,
        carol,
        _rt: rt,
    }
}

fn call_h(
    s: &Srv,
    tok: &str,
    method: &str,
    path: &str,
    body: &[u8],
    extra: &[(&str, &str)],
) -> httpc::Resp {
    let auth = format!("Bearer {tok}");
    let mut h = vec![
        ("Authorization", auth.as_str()),
        ("Content-Type", "application/json"),
    ];
    h.extend_from_slice(extra);
    httpc::request(
        method,
        &format!("{}{path}", s.base),
        &h,
        body,
        Duration::from_secs(30),
        32 * 1024 * 1024,
    )
    .unwrap()
}
fn call(s: &Srv, tok: &str, method: &str, path: &str, body: &[u8]) -> httpc::Resp {
    call_h(s, tok, method, path, body, &[])
}
fn get(s: &Srv, tok: &str, path: &str) -> httpc::Resp {
    call(s, tok, "GET", path, b"")
}
fn json_of(r: &httpc::Resp) -> Value {
    serde_json::from_slice(&r.body).unwrap_or_default()
}
fn rel(p: &str) -> Vec<String> {
    p.split('/')
        .filter(|c| !c.is_empty())
        .map(str::to_owned)
        .collect()
}
fn put_file(s: &Srv, path: &str, data: &[u8]) -> [u8; 16] {
    let sp = s.store.space("personal-alice").unwrap();
    let st = s.store.stage_path(&sp);
    std::fs::write(&st, data).unwrap();
    s.store
        .commit_put(
            &sp,
            &rel(path),
            &st,
            &Put::new(&Base::Any, &Actor::new("test")),
        )
        .unwrap()
        .uid
}
fn mkdir(s: &Srv, path: &str) -> [u8; 16] {
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .commit_mkdir(&sp, &rel(path), &Actor::new("test"))
        .unwrap()
        .uid
}
fn uid_str(u: &[u8; 16]) -> String {
    let h = eri_files_core::model::hex(u);
    format!(
        "{}-{}-{}-{}-{}",
        &h[..8],
        &h[8..12],
        &h[12..16],
        &h[16..20],
        &h[20..]
    )
}
fn grant(s: &Srv, folder: &[u8; 16], who: &str, role: Role) {
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .set_folder_member(sp.id, "alice", folder, who, role, "alice")
        .unwrap();
}

const SP: &str = "/v1/files/personal-alice";

fn item_id(s: &Srv, path: &str) -> String {
    let sp = s.store.space("personal-alice").unwrap();
    uid_str(&s.store.lookup(sp.id, &rel(path)).unwrap().unwrap().uid)
}
/// (version id, hash hex, rev) of the versions of a file, newest first.
fn versions_of(s: &Srv, path: &str) -> Vec<(i64, String, i64)> {
    let r = get(
        s,
        &s.alice,
        &format!("{SP}/items/{}/versions", item_id(s, path)),
    );
    assert_eq!(r.status, 200);
    json_of(&r)["versions"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| {
            (
                v["id"].as_i64().unwrap(),
                v["hash"].as_str().unwrap_or("").to_owned(),
                v["rev"].as_i64().unwrap(),
            )
        })
        .collect()
}
fn hdr(r: &httpc::Resp, name: &str) -> Option<String> {
    r.headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case(name))
        .map(|(_, v)| v.clone())
}

#[test]
fn an_old_version_downloads_with_the_recorded_hash_and_the_etag_it_had() {
    let s = start(true);
    put_file(&s, "a.txt", b"first content");
    let sp = s.store.space("personal-alice").unwrap();
    let old_etag = s
        .store
        .lookup(sp.id, &rel("a.txt"))
        .unwrap()
        .unwrap()
        .etag();
    put_file(&s, "a.txt", b"second, longer content");
    let v = versions_of(&s, "a.txt");
    assert_eq!(v.len(), 1);
    let r = get(&s, &s.alice, &format!("{SP}/versions/{}/content", v[0].0));
    assert_eq!(r.status, 200);
    assert_eq!(r.body, b"first content");
    // the hash the index recorded is the BLAKE3 of the bytes, and the list and the header say the same
    let h = blake3::hash(&r.body).to_hex().to_string();
    assert_eq!(v[0].1, h);
    assert_eq!(hdr(&r, "x-content-hash").as_deref(), Some(h.as_str()));
    // the ETag is the one the item had while this content was current
    assert_eq!(hdr(&r, "etag").unwrap(), format!("\"{old_etag}\""));
    // the current content is untouched
    let cur = get(
        &s,
        &s.alice,
        &format!("{SP}/items/{}/content", item_id(&s, "a.txt")),
    );
    assert_eq!(cur.body, b"second, longer content");
}

#[test]
fn range_works_like_the_current_content_route() {
    let s = start(true);
    put_file(&s, "r.bin", b"0123456789");
    put_file(&s, "r.bin", b"new");
    let vid = versions_of(&s, "r.bin")[0].0;
    let url = format!("{SP}/versions/{vid}/content");
    let r = call_h(&s, &s.alice, "GET", &url, b"", &[("Range", "bytes=2-5")]);
    assert_eq!((r.status, r.body.as_slice()), (206, b"2345".as_slice()));
    assert_eq!(hdr(&r, "content-range").as_deref(), Some("bytes 2-5/10"));
    let r = call_h(&s, &s.alice, "GET", &url, b"", &[("Range", "bytes=-3")]);
    assert_eq!((r.status, r.body.as_slice()), (206, b"789".as_slice()));
    let r = call_h(&s, &s.alice, "GET", &url, b"", &[("Range", "bytes=7-")]);
    assert_eq!((r.status, r.body.as_slice()), (206, b"789".as_slice()));
    let r = call_h(&s, &s.alice, "GET", &url, b"", &[("Range", "bytes=50-60")]);
    assert_eq!(r.status, 416);
}

#[test]
fn the_role_on_the_item_decides_and_outsiders_see_a_plain_404() {
    let s = start(true);
    let pics = mkdir(&s, "Pics");
    mkdir(&s, "Work");
    put_file(&s, "Pics/p.txt", b"p1");
    put_file(&s, "Pics/p.txt", b"p2");
    put_file(&s, "Work/w.txt", b"w1");
    put_file(&s, "Work/w.txt", b"w2");
    grant(&s, &pics, "bob", Role::Read);
    let pv = versions_of(&s, "Pics/p.txt")[0].0;
    let wv = versions_of(&s, "Work/w.txt")[0].0;
    // a reader of the granted folder reads its versions
    let r = get(&s, &s.bob, &format!("{SP}/versions/{pv}/content"));
    assert_eq!((r.status, r.body.as_slice()), (200, b"p1".as_slice()));
    // outside the grant, and a stranger: the same answer as for an id that does not exist
    let missing = get(&s, &s.bob, &format!("{SP}/versions/99999/content"));
    let r = get(&s, &s.bob, &format!("{SP}/versions/{wv}/content"));
    assert_eq!(r.status, 404);
    assert_eq!(r.body, missing.body);
    // a stranger does not even see the space
    for vid in [pv, wv] {
        assert_eq!(
            get(&s, &s.carol, &format!("{SP}/versions/{vid}/content")).status,
            404
        );
    }
    assert_eq!(missing.status, 404);
    // a reader of the whole space
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .set_member(sp.id, "alice", "bob", Role::Read, "alice")
        .unwrap();
    assert_eq!(
        get(&s, &s.bob, &format!("{SP}/versions/{wv}/content")).status,
        200
    );
}

#[test]
fn a_version_of_another_space_is_not_reachable_through_this_one() {
    let s = start(false);
    put_file(&s, "a.txt", b"one");
    put_file(&s, "a.txt", b"two");
    let vid = versions_of(&s, "a.txt")[0].0;
    assert_eq!(
        get(&s, &s.alice, &format!("{SP}/versions/{vid}/content")).status,
        200
    );
    // the same person, another of their spaces
    let r = get(
        &s,
        &s.alice,
        &format!("/v1/files/archive-alice/versions/{vid}/content"),
    );
    assert_eq!(r.status, 404);
    // and another person's space
    let r = get(
        &s,
        &s.bob,
        &format!("/v1/files/personal-bob/versions/{vid}/content"),
    );
    assert_eq!(r.status, 404);
}

#[test]
fn a_purged_or_deleted_version_is_404_and_a_missing_file_is_not_a_crash() {
    let s = start(false);
    put_file(&s, "a.txt", b"one");
    put_file(&s, "a.txt", b"two");
    put_file(&s, "b.txt", b"one");
    put_file(&s, "b.txt", b"two");
    let va = versions_of(&s, "a.txt")[0].0;
    let vb = versions_of(&s, "b.txt")[0].0;
    // deleted item: in the trash, its versions are not served
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .commit_delete(&sp, &rel("a.txt"), &Base::Any, &Actor::new("t"))
        .unwrap();
    assert_eq!(
        get(&s, &s.alice, &format!("{SP}/versions/{va}/content")).status,
        404
    );
    // purged for good: the row is gone with the entry
    let tid = s.store.trash_list(sp.id).unwrap()[0].0;
    assert_eq!(
        call(&s, &s.alice, "DELETE", &format!("{SP}/trash/{tid}"), b"").status,
        200
    );
    assert_eq!(
        get(&s, &s.alice, &format!("{SP}/versions/{va}/content")).status,
        404
    );
    // the bytes vanished from disk under a live row: 404, not a 500
    fn walk(d: &std::path::Path, out: &mut Vec<PathBuf>) {
        for e in std::fs::read_dir(d).into_iter().flatten().flatten() {
            if e.path().is_dir() {
                walk(&e.path(), out);
            } else {
                out.push(e.path());
            }
        }
    }
    let mut files = Vec::new();
    walk(&s.dir.join("vol/.eri/versions"), &mut files);
    assert_eq!(files.len(), 1);
    std::fs::remove_file(&files[0]).unwrap();
    assert_eq!(
        get(&s, &s.alice, &format!("{SP}/versions/{vb}/content")).status,
        404
    );
    // an id that is not a number
    assert_eq!(
        get(&s, &s.alice, &format!("{SP}/versions/abc/content")).status,
        400
    );
}
