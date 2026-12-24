// SPDX-License-Identifier: MPL-2.0
//! A resumable upload may carry the modification time the file keeps (`mtime_ns`): what an import needs to keep the dates of the
//! source. Over real HTTP, against the real router.

use eri_files_core::httpc;
use eri_files_core::{Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use serde_json::{Value, json};
use std::sync::Arc;
use std::time::Duration;

fn start() -> (String, String, std::path::PathBuf, tokio::runtime::Runtime) {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-mtime-{}-{}",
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
    let t = eri_files_server::auth::new_token().unwrap();
    store.add_device("phone", "alice", &t).unwrap();
    let app = Arc::new(App::new(store, cfg, Default::default()));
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
    (format!("http://{addr}"), t, dir, rt)
}

fn call(base: &str, tok: &str, method: &str, path: &str, body: Option<Value>) -> (u16, Value) {
    let auth = format!("Bearer {tok}");
    let b = body.map(|v| v.to_string().into_bytes()).unwrap_or_default();
    let r = httpc::request(
        method,
        &format!("{base}{path}"),
        &[
            ("Authorization", &auth),
            ("Content-Type", "application/json"),
        ],
        &b,
        Duration::from_secs(10),
        1 << 20,
    )
    .unwrap();
    (
        r.status,
        serde_json::from_slice(&r.body).unwrap_or(Value::Null),
    )
}

#[test]
fn an_upload_keeps_the_given_time_and_a_bad_one_is_refused() {
    let (base, tok, dir, _rt) = start();
    let want: i64 = 1_500_000_000;
    let (st, v) = call(
        &base,
        &tok,
        "POST",
        "/v1/files/personal-alice/uploads",
        Some(json!({"path": "a.txt", "size": 5, "mtime_ns": want * 1_000_000_000})),
    );
    assert_eq!(st, 201, "{v}");
    let id = v["id"].as_str().unwrap().to_owned();
    let up = format!("/v1/files/personal-alice/uploads/{id}");
    let auth = format!("Bearer {tok}");
    let r = httpc::request(
        "PATCH",
        &format!("{base}{up}"),
        &[("Authorization", &auth), ("Upload-Offset", "0")],
        b"hello",
        Duration::from_secs(10),
        1 << 20,
    )
    .unwrap();
    assert!(r.status == 204 || r.status == 200);
    let (st, item) = call(&base, &tok, "POST", &format!("{up}/commit"), None);
    assert_eq!(st, 200, "{item}");
    assert_eq!(item["mtime"], want);
    let md = std::fs::metadata(dir.join("vol/spaces/personal-alice/a.txt")).unwrap();
    assert_eq!(
        md.modified()
            .unwrap()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64,
        want
    );
    // an upload without the field keeps the commit time (not 2017)
    let (st, v) = call(
        &base,
        &tok,
        "POST",
        "/v1/files/personal-alice/uploads",
        Some(json!({"path": "b.txt", "size": 0})),
    );
    assert_eq!(st, 201);
    let id = v["id"].as_str().unwrap().to_owned();
    let (st, item) = call(
        &base,
        &tok,
        "POST",
        &format!("/v1/files/personal-alice/uploads/{id}/commit"),
        None,
    );
    assert_eq!(st, 200);
    assert!(item["mtime"].as_i64().unwrap() > 1_700_000_000);
    // a negative time, or one far in the future, is a 400 before any byte is sent
    for bad in [json!(-5), json!(i64::MAX), json!("yesterday")] {
        let (st, _) = call(
            &base,
            &tok,
            "POST",
            "/v1/files/personal-alice/uploads",
            Some(json!({"path": "c.txt", "size": 1, "mtime_ns": bad})),
        );
        assert_eq!(st, 400);
    }
    let _ = std::fs::remove_dir_all(dir);
}
