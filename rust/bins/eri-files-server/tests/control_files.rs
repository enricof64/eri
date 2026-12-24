// SPDX-License-Identifier: MPL-2.0
//! `.eri-*` names at the root of a space are ERI's own control files (the filing policy, SPEC §999.2). Everyone who can read the space
//! reads them; only whoever MANAGES the space (its owner) creates, replaces, moves or deletes them, through content PUT, ops, uploads
//! and WebDAV alike. A `write` member keeps every other write. Every name is invented.

use eri_files_core::httpc;
use eri_files_core::{Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use serde_json::{Value, json};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

struct Srv {
    base: String,
    dir: PathBuf,
    alice: String,
    bob: String,
    _rt: tokio::runtime::Runtime,
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn start() -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-ctl-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let env = [
        ("ERI_FILES_VOLUMES", vol.as_str()),
        ("ERI_FILES_RESERVE_MB", "0"),
    ];
    let cfg = Config::from_source(&env[..]).unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    store
        .add_space("personal-alice", "personal", "alice", "main", None)
        .unwrap();
    let tok = |name: &str, scope: &str| {
        let t = eri_files_server::auth::new_token().unwrap();
        store.add_device(name, scope, &t).unwrap();
        t
    };
    let (alice, bob) = (tok("alice-phone", "alice"), tok("bob-phone", "bob"));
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
    Srv {
        base: format!("http://{addr}"),
        dir,
        alice,
        bob,
        _rt: rt,
    }
}

fn call(
    s: &Srv,
    tok: &str,
    method: &str,
    path: &str,
    body: &[u8],
    extra: &[(&str, &str)],
) -> httpc::Resp {
    let auth = format!("Bearer {tok}");
    let mut h = vec![("Authorization", auth.as_str())];
    h.extend_from_slice(extra);
    httpc::request(
        method,
        &format!("{}{path}", s.base),
        &h,
        body,
        Duration::from_secs(30),
        1 << 20,
    )
    .unwrap()
}

fn ops(s: &Srv, tok: &str, o: Value) -> Value {
    let r = call(
        s,
        tok,
        "POST",
        "/v1/files/personal-alice/ops",
        json!({"ops": [o]}).to_string().as_bytes(),
        &[("Content-Type", "application/json")],
    );
    let v: Value = serde_json::from_slice(&r.body).unwrap_or_default();
    v["results"][0].clone()
}

fn put(s: &Srv, tok: &str, name: &str, data: &[u8]) -> u16 {
    call(
        s,
        tok,
        "PUT",
        &format!("/v1/files/personal-alice/content?path={name}"),
        data,
        &[],
    )
    .status
}

#[test]
fn only_the_owner_writes_eri_control_files_a_write_member_keeps_every_other_write() {
    let s = start();
    // alice (the owner) gives bob write access to her space
    let r = call(
        &s,
        &s.alice,
        "PUT",
        "/v1/files/personal-alice/members/bob",
        br#"{"role":"write"}"#,
        &[("Content-Type", "application/json")],
    );
    assert!(r.status < 300, "member added: {}", r.status);

    assert_eq!(
        put(&s, &s.bob, "Notes.txt", b"hello"),
        200,
        "an ordinary write still works for a write member"
    );
    assert_eq!(
        put(&s, &s.bob, ".eri-filing.json", b"{}"),
        403,
        "a write member cannot create the policy"
    );
    assert!(
        put(&s, &s.alice, ".eri-filing.json", b"{\"schema\":1}") < 300,
        "the owner can"
    );
    assert_eq!(
        put(&s, &s.bob, ".eri-filing.json", b"{\"schema\":2}"),
        403,
        "nor replace it"
    );

    // every reader reads it
    let g = call(
        &s,
        &s.bob,
        "GET",
        "/v1/files/personal-alice/content?path=.eri-filing.json",
        b"",
        &[],
    );
    assert_eq!(g.status, 200);
    assert_eq!(g.body, b"{\"schema\":1}");

    // ops: move it away, delete it, move something onto the reserved name, mkdir one
    for o in [
        json!({"op": "delete", "path": ".eri-filing.json"}),
        json!({"op": "move", "from": ".eri-filing.json", "to": "stolen.json"}),
        json!({"op": "move", "from": "Notes.txt", "to": ".eri-filing.json"}),
        json!({"op": "mkdir", "path": ".eri-evil"}),
    ] {
        let r = ops(&s, &s.bob, o.clone());
        assert_eq!(r["status"], 403, "{o}: {r}");
    }
    // a nested name is an ordinary file, and a normal move still works
    let r = ops(&s, &s.bob, json!({"op": "mkdir", "path": "Sub"}));
    assert_eq!(r["ok"], true, "{r}");
    let r = ops(
        &s,
        &s.bob,
        json!({"op": "move", "from": "Notes.txt", "to": "Sub/.eri-note.txt"}),
    );
    assert_eq!(
        r["ok"], true,
        "only a ROOT-level .eri- name is reserved: {r}"
    );

    // uploads
    let r = call(
        &s,
        &s.bob,
        "POST",
        "/v1/files/personal-alice/uploads",
        json!({"path": ".eri-big.bin", "size": 3})
            .to_string()
            .as_bytes(),
        &[("Content-Type", "application/json")],
    );
    assert_eq!(
        r.status, 403,
        "an upload to a reserved name is refused at once"
    );

    // the owner can still move or delete it
    let r = ops(
        &s,
        &s.alice,
        json!({"op": "delete", "path": ".eri-filing.json"}),
    );
    assert_eq!(r["ok"], true, "{r}");
}
