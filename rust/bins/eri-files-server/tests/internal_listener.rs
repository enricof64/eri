// SPDX-License-Identifier: MPL-2.0
//! The internal listener (the web page's door): the identity header counts only where the operator said, and a person sees
//! only the spaces of their own scope plus the shared one. Invented names throughout.

use eri_files_core::httpc;
use eri_files_core::{Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

const SECRET: &str = "not-a-real-secret-test-value-xxxx";

struct Srv {
    base: String,
    dir: PathBuf,
    _rt: tokio::runtime::Runtime,
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn start(trusted: bool, extra: &[(&str, &str)]) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-internal-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let map = dir.join("identity.json");
    // the key has capitals on purpose: the header is lower-cased, the map must be read the same way
    std::fs::write(
        &map,
        r#"{"Nova@example.org":"nova","luna@example.org":"luna"}"#,
    )
    .unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let mapp = map.display().to_string();
    let mut src: Vec<(&str, &str)> = vec![
        ("ERI_FILES_VOLUMES", vol.as_str()),
        ("ERI_FILES_RESERVE_MB", "0"),
        ("ERI_FILES_IDENTITY_MAP_FILE", mapp.as_str()),
        ("ERI_FILES_IDENTITY_SHARED_SCOPES", "family"),
    ];
    src.extend_from_slice(extra);
    let cfg = Config::from_source(&src[..]).unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    for (n, scope) in [
        ("nova-home", "nova"),
        ("luna-agency", "luna"),
        ("family-house", "family"),
    ] {
        store.add_space(n, "personal", scope, "main", None).unwrap();
    }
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
        let _ = axum::serve(
            l,
            router(app, trusted).into_make_service_with_connect_info::<std::net::SocketAddr>(),
        )
        .await;
    });
    Srv {
        base: format!("http://{addr}"),
        dir,
        _rt: rt,
    }
}

fn spaces(s: &Srv, h: &[(&str, &str)]) -> (u16, Vec<String>) {
    let r = httpc::request(
        "GET",
        &format!("{}/v1/files/spaces", s.base),
        h,
        b"",
        Duration::from_secs(30),
        1 << 20,
    )
    .unwrap();
    let v: serde_json::Value = serde_json::from_slice(&r.body).unwrap_or_default();
    let mut n: Vec<String> = v["spaces"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|i| i["name"].as_str().map(str::to_owned))
                .collect()
        })
        .unwrap_or_default();
    n.sort();
    (r.status, n)
}

#[test]
fn each_person_sees_own_and_shared_spaces_only() {
    let s = start(true, &[]);
    let (st, n) = spaces(&s, &[("X-Eri-User", "nova@example.org")]);
    assert_eq!(st, 200);
    assert_eq!(n, ["family-house", "nova-home"]);
    let (st, n) = spaces(&s, &[("X-Eri-User", "LUNA@example.org")]);
    assert_eq!(st, 200);
    assert_eq!(
        n,
        ["family-house", "luna-agency"],
        "the other person's space never shows"
    );
    let (st, _) = spaces(&s, &[("X-Eri-User", "mallory@example.org")]);
    assert_eq!(st, 401, "an e-mail that is not in the map gets nothing");
}

#[test]
fn identity_header_is_ignored_on_the_main_listener() {
    let s = start(false, &[]);
    let (st, _) = spaces(&s, &[("X-Eri-User", "nova@example.org")]);
    assert_eq!(st, 401);
}

#[test]
fn shared_secret_is_required_when_configured() {
    let s = start(true, &[("ERI_FILES_INTERNAL_SECRET", SECRET)]);
    let id = ("X-Eri-User", "nova@example.org");
    assert_eq!(spaces(&s, &[id]).0, 401, "no secret");
    assert_eq!(spaces(&s, &[id, ("X-Eri-Proxy-Secret", "wrong")]).0, 401);
    let (st, n) = spaces(&s, &[id, ("X-Eri-Proxy-Secret", SECRET)]);
    assert_eq!(st, 200);
    assert_eq!(n, ["family-house", "nova-home"]);
}

#[test]
fn peer_allow_list_withdraws_trust_from_other_addresses() {
    let id = ("X-Eri-User", "nova@example.org");
    let off = start(true, &[("ERI_FILES_INTERNAL_PEERS", "192.0.2.0/24")]);
    assert_eq!(spaces(&off, &[id]).0, 401, "the test client is 127.0.0.1");
    let on = start(true, &[("ERI_FILES_INTERNAL_PEERS", "127.0.0.0/8")]);
    assert_eq!(spaces(&on, &[id]).0, 200);
}
