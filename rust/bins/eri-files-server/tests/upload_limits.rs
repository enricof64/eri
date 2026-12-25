// SPDX-License-Identifier: MPL-2.0
//! Resumable uploads under pressure: reserved quota, caps on open uploads, one PATCH at a time, a hash that is checked or refused,
//! and expiry that takes the declaration and the bytes together. Over real HTTP against the real router.

use eri_files_core::httpc;
use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use serde_json::{Value, json};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

struct Srv {
    base: String,
    tok: String,
    dir: PathBuf,
    store: Arc<Store>,
    app: Arc<App>,
    _rt: tokio::runtime::Runtime,
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn start(extra: &[(&str, &str)], quota: Option<u64>) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-upl-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let map = dir.join("identity.json");
    std::fs::write(&map, r#"{"alice@example.com":"alice"}"#).unwrap();
    let mapp = map.display().to_string();
    let mut env = vec![
        ("ERI_FILES_IDENTITY_MAP_FILE", mapp.as_str()),
        ("ERI_FILES_VOLUMES", vol.as_str()),
        ("ERI_FILES_RESERVE_MB", "0"),
    ];
    env.extend_from_slice(extra);
    let cfg = Config::from_source(&env[..]).unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    store
        .add_space("personal-alice", "personal", "alice", "main", quota)
        .unwrap();
    let tok = eri_files_server::auth::new_token().unwrap();
    store.add_device("phone", "alice", &tok).unwrap();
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
        tok,
        dir,
        store,
        app,
        _rt: rt,
    }
}

fn call(s: &Srv, method: &str, path: &str, hdr: &[(&str, &str)], body: &[u8]) -> (u16, Value) {
    try_call(s, method, path, hdr, body).unwrap()
}

/// `Err` when the transport failed (a server that refuses early may close while a big body is still being sent).
fn try_call(
    s: &Srv,
    method: &str,
    path: &str,
    hdr: &[(&str, &str)],
    body: &[u8],
) -> Result<(u16, Value), String> {
    let auth = format!("Bearer {}", s.tok);
    let mut h = vec![("Authorization", auth.as_str())];
    h.extend_from_slice(hdr);
    let r = httpc::request(
        method,
        &format!("{}{path}", s.base),
        &h,
        body,
        Duration::from_secs(30),
        1 << 20,
    )?;
    Ok((
        r.status,
        serde_json::from_slice(&r.body).unwrap_or(Value::Null),
    ))
}

fn open(s: &Srv, name: &str, size: u64) -> (u16, Value) {
    call(
        s,
        "POST",
        "/v1/files/personal-alice/uploads",
        &[("Content-Type", "application/json")],
        json!({"path": name, "size": size}).to_string().as_bytes(),
    )
}

fn up(id: &str) -> String {
    format!("/v1/files/personal-alice/uploads/{id}")
}

fn id_of(v: &Value) -> String {
    v["id"].as_str().unwrap().to_owned()
}

fn tmp_files(s: &Srv) -> Vec<String> {
    let mut v: Vec<String> = std::fs::read_dir(s.dir.join("vol/.eri/tmp"))
        .map(|rd| {
            rd.flatten()
                .map(|e| e.file_name().to_string_lossy().into_owned())
                .filter(|n| n.starts_with("upl-"))
                .collect()
        })
        .unwrap_or_default();
    v.sort();
    v
}

fn age(path: &std::path::Path, hours: u64) {
    let t = std::time::SystemTime::now() - Duration::from_secs(hours * 3600);
    std::fs::OpenOptions::new()
        .write(true)
        .open(path)
        .unwrap()
        .set_modified(t)
        .unwrap();
}

#[test]
fn open_uploads_reserve_the_quota_so_parallel_uploads_cannot_jointly_exceed_it() {
    let s = start(&[], Some(1000));
    let (st, a) = open(&s, "a.bin", 600);
    assert_eq!(st, 201, "{a}");
    let (st, b) = open(&s, "b.bin", 600);
    assert_eq!(st, 507, "{b}");
    assert_eq!(b["error"]["code"], "quota");
    // a smaller one still fits next to the first
    assert_eq!(open(&s, "c.bin", 400).0, 201);
    // cancelling the first gives the room back
    assert_eq!(call(&s, "DELETE", &up(&id_of(&a)), &[], b"").0, 204);
    assert_eq!(open(&s, "d.bin", 600).0, 201);
}

#[test]
fn the_number_of_open_uploads_is_capped_per_person_and_for_the_server() {
    let s = start(&[("ERI_FILES_MAX_OPEN_UPLOADS_PER_PERSON", "2")], None);
    assert_eq!(open(&s, "1", 10).0, 201);
    assert_eq!(open(&s, "2", 10).0, 201);
    let (st, v) = open(&s, "3", 10);
    assert_eq!(st, 429, "{v}");
    assert_eq!(v["error"]["code"], "too_many_uploads");
    let g = start(&[("ERI_FILES_MAX_OPEN_UPLOADS", "1")], None);
    assert_eq!(open(&g, "1", 10).0, 201);
    assert_eq!(open(&g, "2", 10).0, 429);
}

#[test]
fn a_hash_that_is_not_a_blake3_is_refused_at_the_open() {
    let s = start(&[], None);
    for bad in [json!("zz"), json!("abcd"), json!(12), json!("0".repeat(63))] {
        let (st, v) = call(
            &s,
            "POST",
            "/v1/files/personal-alice/uploads",
            &[("Content-Type", "application/json")],
            json!({"path": "h.bin", "size": 3, "hash": bad})
                .to_string()
                .as_bytes(),
        );
        assert_eq!(st, 400, "{bad} {v}");
    }
    let ok = blake3::hash(b"abc").to_hex().to_string();
    let (st, _) = call(
        &s,
        "POST",
        "/v1/files/personal-alice/uploads",
        &[("Content-Type", "application/json")],
        json!({"path": "h.bin", "size": 3, "hash": ok})
            .to_string()
            .as_bytes(),
    );
    assert_eq!(st, 201);
}

#[test]
fn two_patches_at_the_same_offset_never_interleave() {
    let s = start(&[], None);
    let n = 8 * 1024 * 1024;
    let chunk = vec![7_u8; n / 2];
    let (st, v) = open(&s, "big.bin", n as u64);
    assert_eq!(st, 201);
    let id = id_of(&v);
    let results: Vec<u16> = std::thread::scope(|sc| {
        let hs: Vec<_> = (0..2)
            .map(|_| {
                let (s, id, chunk) = (&s, &id, &chunk);
                sc.spawn(move || {
                    // the loser may be refused while its body is still being sent: a closed connection is a refusal too
                    try_call(s, "PATCH", &up(id), &[("Upload-Offset", "0")], chunk)
                        .map_or(409, |r| r.0)
                })
            })
            .collect();
        hs.into_iter().map(|h| h.join().unwrap()).collect()
    });
    assert_eq!(
        results.iter().filter(|c| **c == 204).count(),
        1,
        "exactly one wins: {results:?}"
    );
    assert!(results.contains(&409), "{results:?}");
    let data = s.dir.join(format!("vol/.eri/tmp/upl-{id}"));
    assert_eq!(std::fs::metadata(data).unwrap().len(), (n / 2) as u64);
}

#[test]
fn a_transfer_that_goes_on_keeps_its_declaration_and_an_idle_one_loses_both_files() {
    let s = start(&[], None);
    let (_, v) = open(&s, "slow.bin", 10);
    let id = id_of(&v);
    let tmp = s.dir.join("vol/.eri/tmp");
    let (data, meta) = (
        tmp.join(format!("upl-{id}")),
        tmp.join(format!("upl-{id}.json")),
    );
    // the declaration is 25 hours old, the data was touched just now: the upload is alive
    age(&meta, 25);
    assert_eq!(call(&s, "HEAD", &up(&id), &[], b"").0, 204);
    assert_eq!(
        call(&s, "PATCH", &up(&id), &[("Upload-Offset", "0")], b"hello").0,
        204
    );
    assert_eq!(
        eri_files_server::uploads::sweep(&s.store, &s.app.uploads),
        0
    );
    assert!(meta.exists() && data.exists());
    // both idle for 25 hours: the sweep removes both together
    age(&meta, 25);
    age(&data, 25);
    assert_eq!(
        eri_files_server::uploads::sweep(&s.store, &s.app.uploads),
        1
    );
    assert!(tmp_files(&s).is_empty(), "{:?}", tmp_files(&s));
    // resuming it is a clean 404, on every verb
    assert_eq!(call(&s, "HEAD", &up(&id), &[], b"").0, 404);
    assert_eq!(
        call(&s, "PATCH", &up(&id), &[("Upload-Offset", "5")], b"world").0,
        404
    );
    assert_eq!(
        call(&s, "POST", &format!("{}/commit", up(&id)), &[], b"").0,
        404
    );
    // an expired one that no sweep has reached yet is refused and removed by the request itself
    let (_, v) = open(&s, "late.bin", 10);
    let id = id_of(&v);
    for f in [format!("upl-{id}"), format!("upl-{id}.json")] {
        age(&tmp.join(f), 30);
    }
    assert_eq!(call(&s, "HEAD", &up(&id), &[], b"").0, 404);
    assert!(tmp_files(&s).is_empty());
    // a lone old data file (its declaration lost) is swept too
    std::fs::write(tmp.join("upl-orphan"), b"x").unwrap();
    age(&tmp.join("upl-orphan"), 30);
    assert_eq!(
        eri_files_server::uploads::sweep(&s.store, &s.app.uploads),
        1
    );
    assert!(tmp_files(&s).is_empty());
}

#[test]
fn the_room_is_checked_again_when_the_bytes_arrive() {
    let s = start(&[], Some(1000));
    let (st, v) = open(&s, "late.bin", 500);
    assert_eq!(st, 201);
    let id = id_of(&v);
    // somebody fills the space behind the reservation (a direct write, as a scan or an old client would)
    let sp = s.store.space("personal-alice").unwrap();
    let staged = s.store.stage_path(&sp);
    std::fs::write(&staged, vec![1_u8; 700]).unwrap();
    s.store
        .commit_put(
            &sp,
            &["x.bin".to_owned()],
            &staged,
            &Put::new(&Base::Any, &Actor::new("t")),
        )
        .unwrap();
    let (st, v) = call(
        &s,
        "PATCH",
        &up(&id),
        &[("Upload-Offset", "0")],
        &[2_u8; 100],
    );
    assert_eq!(st, 507, "{v}");
}
